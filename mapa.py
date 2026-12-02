"""Mapa da frota: posição real de cada veículo, status da viagem, rastro e cercas (fase 2 do Encaixe).

Só faz SELECT. A frota e as PVs são as mesmas leituras do Encaixe (sugestao.carregar_frota/carregar_pvs, guardadas
em memória no app); aqui elas viram o que o mapa desenha. Decisões combinadas com a operação (21/10/2026): o mapa é para todos os
usuários do sistema e tem um modo TV (tela cheia, sem menus) para o telão.
"""
import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import timedelta

import sugestao
from veiculo import _linhas, _texto

# Status do painel de entregas (VW_PAINEL_ENTREGAS) -> cor do mapa. Sem status no painel e PV ativa: pela coleta.
STATUS_PAINEL = {'01': 'atraso', '02': 'agendado', '03': 'carregar', '04': 'carregar', '05': 'viagem', '06': 'descarga'}
ROTULOS = {'livre': 'Livre', 'agendado': 'Livre, com PV agendada', 'carregar': 'Indo carregar / carregando',
           'viagem': 'Em viagem carregado', 'descarga': 'Na descarga', 'atraso': 'Viagem atrasada',
           'manutencao': 'Em manutenção'}
# Já saiu da coleta: a rota vai direto ao destino. Nos outros (agendado, indo carregar), passa antes na coleta.
CARREGADO = {'viagem', 'descarga', 'atraso'}
# Qual PV aberta é "a atual" quando a placa tem mais de uma: a que está mais adiantada.
_ORDEM = {'descarga': 0, 'viagem': 1, 'atraso': 2, 'carregar': 3, None: 4, 'agendado': 5}
MAX_PONTOS_RASTRO = 500
PARADA_MINIMA = timedelta(minutes=15)
# OSRM público (decisão 4 do plano: público por enquanto, com cache e limite): no máximo OSRM_VAGAS consultas ao mesmo
# tempo, cada uma até OSRM_TIMEOUT s. Quem chega com as vagas ocupadas espera até OSRM_ESPERA s e fica com a linha reta.
# Assim as 8 threads do Waitress nunca ficam todas presas no OSRM (antes: sem limite e 8 s de espera).
OSRM_TIMEOUT = 3
OSRM_ESPERA = 1.0
OSRM_VAGAS = 2
_vagas_osrm = threading.BoundedSemaphore(OSRM_VAGAS)


def configurar_osrm(vagas):
    """OSRM_VAGAS do .env/comum.env: o app chama depois do configuracao.carregar (no import deste módulo o .env
    ainda não foi lido). Valor inválido fica no padrão."""
    global OSRM_VAGAS, _vagas_osrm
    try:
        OSRM_VAGAS = max(1, int(vagas or 2))
    except (TypeError, ValueError):
        OSRM_VAGAS = 2
    _vagas_osrm = threading.BoundedSemaphore(OSRM_VAGAS)


class OsrmOcupado(Exception):
    """As vagas do OSRM estavam todas em uso: o pedido fica com a linha reta, e isso não é guardado no cache."""


class _Leitura:
    """Uma leitura em andamento: quem pede a mesma chave enquanto ela roda espera e fica com o mesmo resultado."""
    __slots__ = ('pronta', 'valor', 'erro')

    def __init__(self):
        self.pronta = threading.Event()
        self.valor = None
        self.erro = None


class CacheCurto:
    """Respostas guardadas por pouco tempo e compartilhadas entre os usuários (cada mapa aberto relê a cada 1-2 min).

    Uma leitura por chave de cada vez: quem pede a mesma chave enquanto ela está sendo lida espera essa leitura e fica
    com o resultado dela (inclusive o erro e o que não é guardado), em vez de ir ao ERP de novo, um atrás do outro.
    invalidar() descarta tudo (uma gravação mudou os dados); a leitura que já estava em andamento nessa hora não é
    guardada (pode ser de antes da gravação) e quem chega depois faz uma leitura nova. Erro (exceção) não é guardado.
    validade: segundos, ou função(valor) -> segundos (0 = não guardar este valor)."""

    def __init__(self, maximo=500):
        self.maximo = maximo
        self._dados = {}    # chave -> (vence em, valor)
        self._lendo = {}    # chave -> _Leitura em andamento
        self._trava = threading.Lock()
        self._geracao = 0

    def _valido(self, chave):
        guardado = self._dados.get(chave)
        return guardado if guardado and guardado[0] > time.monotonic() else None

    def obter(self, chave, validade, ler):
        with self._trava:
            guardado = self._valido(chave)
            if guardado:
                return guardado[1]
            leitura = self._lendo.get(chave)
            dona = leitura is None
            if dona:
                leitura = self._lendo[chave] = _Leitura()
                geracao = self._geracao
        if not dona:  # outro pedido já está lendo esta chave
            leitura.pronta.wait()
            if leitura.erro is not None:
                raise leitura.erro
            return leitura.valor
        try:
            valor = ler()
            segundos = validade(valor) if callable(validade) else validade
        except BaseException as erro:
            with self._trava:
                self._soltar(chave, leitura)
            leitura.erro = erro
            leitura.pronta.set()
            raise
        with self._trava:
            self._soltar(chave, leitura)
            if segundos and geracao == self._geracao:
                if len(self._dados) >= self.maximo:
                    agora = time.monotonic()
                    self._dados = {k: g for k, g in self._dados.items() if g[0] > agora}
                    if len(self._dados) >= self.maximo:
                        self._dados.clear()
                self._dados[chave] = (time.monotonic() + segundos, valor)
        leitura.valor = valor
        leitura.pronta.set()
        return valor

    def _soltar(self, chave, leitura):
        if self._lendo.get(chave) is leitura:  # depois de um invalidar() a chave pode já ter outra leitura
            del self._lendo[chave]

    def invalidar(self):
        with self._trava:
            self._geracao += 1
            self._dados.clear()
            self._lendo.clear()  # quem pedir agora não espera uma leitura que pode ser de antes da gravação


def _iso(dt):
    return dt.isoformat(timespec='minutes') if dt else None


def _ativa(pv, agora):
    return not sugestao.pv_terminada(pv, agora)


def status_do_veiculo(v, pvs, agora):
    """(status, PV atual ou None): manutenção primeiro; depois a PV aberta mais adiantada; sem PV ativa, livre."""
    if v.get('manutencao'):
        return 'manutencao', None
    melhor, status, ordem = None, None, len(_ORDEM)
    for pv in pvs:
        if not _ativa(pv, agora):
            continue
        st = STATUS_PAINEL.get((pv['status'] or '')[:2])
        if not st:  # PV fora do painel: pela coleta
            st = 'agendado' if pv['coleta'] and pv['coleta'] > agora else None
        if _ORDEM[st] < ordem:
            melhor, status, ordem = pv, st, _ORDEM[st]
    if melhor is None:
        return 'livre', None
    return (status or 'viagem'), melhor


def contato(telefone, celular_ok):
    """Telefone do motorista para o painel: {'texto': '(19) 99123-4567', 'tel': '5519991234567', 'whatsapp': bool} ou None.
    telefone: só dígitos, com 55 (veiculo.celular). Fixo (8 dígitos) liga, mas não tem WhatsApp."""
    numero = ''.join(filter(str.isdigit, str(telefone or '')))
    if not numero.startswith('55') or len(numero) not in (12, 13):
        return None
    ddd, resto = numero[2:4], numero[4:]
    return {'texto': f'({ddd}) {resto[:-4]}-{resto[-4:]}', 'tel': numero, 'whatsapp': bool(celular_ok and len(numero) == 13)}


def _pv_resumo(pv):
    return {'codigo': pv['codigo'], 'destino': pv['destino'], 'coleta': _iso(pv['coleta']), 'entrega': _iso(pv['entrega'])}


def frota_no_mapa(frota, pvs, janelas, agora):
    """Um item por veículo: onde está, como está, para onde vai e quando fica livre.

    Veículo sem nenhuma posição (nem do rastreador, nem do cadastro) vem com lat/lon None e sem_posicao: o mapa não
    o desenha, mas conta e lista, para ele não sumir da tela sem ninguém saber."""
    saida = []
    for v in frota:
        lista = pvs.get(v['placa']) or []
        status, atual = status_do_veiculo(v, lista, agora)
        prev = sugestao.previsao(v, lista, agora, janelas)
        bloqueios, avisos = sugestao.bloqueios_e_avisos(v, {}, agora)
        sem_posicao = not v['posicao']
        sem_sinal = not sem_posicao and (not v['posicao_em'] or agora - v['posicao_em'] > sugestao.SEM_SINAL)
        saida.append({
            'placa': v['placa'], 'placa_carreta': v['placa_carreta'], 'frota': v['frota'], 'cod_frota': v['cod_frota'], 'base': v['base'],
            'terceiro': v['terceiro'], 'motorista': v['motorista'], 'cod_motorista': v['cod_motorista'],
            'lat': None if sem_posicao else v['posicao'][0], 'lon': None if sem_posicao else v['posicao'][1],
            'posicao_em': _iso(v['posicao_em']), 'sem_posicao': sem_posicao,
            'velocidade': v['velocidade'], 'ignicao': v['ignicao'], 'cidade': v['cidade'], 'sem_sinal': sem_sinal,
            'status': status, 'status_texto': ROTULOS[status],
            'pv': {'codigo': atual['codigo'], 'destino': atual['destino'], 'entrega': _iso(atual['entrega']),
                   'coleta': _iso(atual['coleta']), 'ponto': list(atual['ponto']) if atual['ponto'] else None,
                   'coleta_nome': atual.get('coleta_nome'),
                   'coleta_ponto': list(atual['coleta_ponto']) if atual.get('coleta_ponto') else None,
                   'carregado': status in CARREGADO} if atual else None,
            'pvs_abertas': sum(1 for pv in lista if _ativa(pv, agora)),
            # as outras PVs abertas (a atual fica em 'pv'), na ordem da coleta: "próximas PVs" no painel do veículo
            'proximas': [_pv_resumo(pv) for pv in sorted((p for p in lista if _ativa(p, agora) and p is not atual),
                                                         key=lambda p: p['coleta'] or agora)],
            'contato': contato(v.get('telefone'), v.get('celular_ok')),
            'livre': prev['texto'], 'livre_em': _iso(prev['livre_em']),
            'bloqueios': bloqueios, 'avisos': [a for a in avisos if not a.startswith(('Sem sinal', 'Só a posição', 'Sem posição'))],
        })
    return saida


def paradas_da_viagem(v, pv, status):
    """[(tipo, rótulo, (lat, lon))] do trajeto que falta: posição atual, a coleta (se ainda não carregou) e o destino."""
    pontos = [('veiculo', v['placa'], v['posicao'])]
    if status not in CARREGADO and pv.get('coleta_ponto'):
        pontos.append(('coleta', f"Coleta: {pv.get('coleta_nome') or 'remetente'}", pv['coleta_ponto']))
    if pv.get('ponto'):
        pontos.append(('destino', f"Destino: {pv.get('destino') or 'destinatário'}", pv['ponto']))
    return pontos


def rota_por_estrada(pontos, base_url, timeout=None, espera=None):
    """Trajeto por estrada pelo OSRM (OSRM_URL troca o servidor): {'linha': [[lat, lon]...], 'km',
    'pernas': [km de cada trecho]} ou None se o OSRM não responder (o mapa desenha em linha reta e avisa "rota
    aproximada"). Padrões: timeout OSRM_TIMEOUT e espera por vaga OSRM_ESPERA; OsrmOcupado se não houve vaga."""
    coords = ';'.join(f'{lon:.5f},{lat:.5f}' for lat, lon in pontos)
    pedido = urllib.request.Request(f"{base_url.rstrip('/')}/route/v1/driving/{coords}?overview=full&geometries=geojson",
                                    headers={'User-Agent': 'PedidosPorEmail/1.0'})
    vagas = _vagas_osrm  # a mesma que foi pega é a devolvida (configurar_osrm pode trocar o semáforo)
    if not vagas.acquire(timeout=OSRM_ESPERA if espera is None else espera):
        raise OsrmOcupado()
    try:
        with urllib.request.urlopen(pedido, timeout=OSRM_TIMEOUT if timeout is None else timeout) as resposta:
            dados = json.load(resposta)
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        vagas.release()
    if not isinstance(dados, dict) or dados.get('code') != 'Ok' or not dados.get('routes'):
        return None
    rota = dados['routes'][0]
    linha = [[lat, lon] for lon, lat in rota['geometry']['coordinates']]
    passo = max(1, len(linha) // 800)  # o suficiente para desenhar; trajetos longos vêm com milhares de pontos
    linha = linha[::passo] + ([linha[-1]] if (len(linha) - 1) % passo else [])
    return {'linha': linha, 'km': round(rota['distance'] / 1000), 'pernas': [round(p['distance'] / 1000) for p in rota['legs']]}


def rastro(conn, placa, horas):
    """Posições do rastreador das últimas `horas` (POSICOES_RASTREADOR), reduzidas para o mapa, e as paradas acima de 15 min."""
    pontos = _linhas(conn, """SELECT REGISTRADO_EM, GEO_LAT, GEO_LON, VELOCIDADE, IGNICAO, REFERENCIA_GPS
                                FROM POSICOES_RASTREADOR WITH (NOLOCK)
                               WHERE COD_VEICULO = ? AND REGISTRADO_EM >= DATEADD(hour, ?, GETDATE())
                               ORDER BY REGISTRADO_EM""", placa, -int(horas))
    pontos = [p for p in pontos if sugestao._coord(p['GEO_LAT'], p['GEO_LON'])]
    return {'pontos': reduzir(pontos), 'paradas': paradas(pontos)}


def reduzir(pontos, maximo=MAX_PONTOS_RASTRO):
    """[[lat, lon], ...] com no máximo `maximo` pontos (um a cada n, sempre com o último)."""
    if not pontos:
        return []
    passo = max(1, -(-len(pontos) // maximo))
    escolhidos = pontos[::passo]
    if escolhidos[-1] is not pontos[-1]:
        escolhidos.append(pontos[-1])
    return [[float(p['GEO_LAT']), float(p['GEO_LON'])] for p in escolhidos]


def paradas(pontos):
    """Trechos parado (velocidade 0) de 15 min ou mais: onde, de quando a quando e quanto tempo."""
    saida, inicio = [], None
    for i, p in enumerate(pontos + [None]):
        parado = p is not None and not (p['VELOCIDADE'] or 0)
        if parado and inicio is None:
            inicio = i
        elif not parado and inicio is not None:
            primeiro, ultimo = pontos[inicio], pontos[i - 1]
            if ultimo['REGISTRADO_EM'] - primeiro['REGISTRADO_EM'] >= PARADA_MINIMA:
                saida.append({'lat': float(primeiro['GEO_LAT']), 'lon': float(primeiro['GEO_LON']),
                              'de': _iso(primeiro['REGISTRADO_EM']), 'ate': _iso(ultimo['REGISTRADO_EM']),
                              'minutos': int((ultimo['REGISTRADO_EM'] - primeiro['REGISTRADO_EM']).total_seconds() // 60),
                              'onde': _texto(primeiro['REFERENCIA_GPS'])})
            inicio = None
    return saida


def carregar_cercas(conn):
    """Cercas dos clientes e do pátio (CERCA + CERCA_PONTO): círculo (raio em metros) ou polígono."""
    pontos = {}
    for p in _linhas(conn, "SELECT CERCA_ID, LATITUDE, LONGITUDE FROM CERCA_PONTO WITH (NOLOCK) ORDER BY CERCA_ID, ORDEM"):
        if sugestao._coord(p['LATITUDE'], p['LONGITUDE']):
            pontos.setdefault(p['CERCA_ID'], []).append([float(p['LATITUDE']), float(p['LONGITUDE'])])
    cercas = []
    for c in _linhas(conn, "SELECT ID, NOME, RAIO, LATITUDE, LONGITUDE, GRUPO_ID, COD_CLIENTE FROM CERCA WITH (NOLOCK)"):
        centro = sugestao._coord(c['LATITUDE'], c['LONGITUDE'])
        poligono = pontos.get(c['ID']) if len(pontos.get(c['ID']) or []) >= 3 else None
        if not centro and not poligono:
            continue
        cercas.append({'id': c['ID'], 'nome': _texto(c['NOME']), 'raio': int(c['RAIO'] or 0),
                       'centro': list(centro) if centro else None, 'poligono': poligono,
                       'patio': c['GRUPO_ID'] == 3, 'cliente': c['COD_CLIENTE']})
    return cercas


def coordenadas_clientes(conn, codigos):
    """{COD_CLIENTE: {'nome', 'ponto'}} dos clientes pedidos (local de coleta das cargas sem veículo)."""
    codigos = sorted({int(c) for c in codigos if c})
    saida = {}
    for inicio in range(0, len(codigos), 400):
        parte = codigos[inicio:inicio + 400]
        marcas = ','.join('?' * len(parte))
        for c in _linhas(conn, f"SELECT COD_CLIENTE, NOME_CURTO, GEO_LAT, GEO_LON FROM CLIENTES WITH (NOLOCK) WHERE COD_CLIENTE IN ({marcas})", *parte):
            saida[int(c['COD_CLIENTE'])] = {'nome': _texto(c['NOME_CURTO']), 'ponto': sugestao._coord(c['GEO_LAT'], c['GEO_LON'])}
    return saida


def local_de_coleta(proposta):
    """Onde o veículo carrega: o terminal de coleta, se houver, senão o remetente."""
    for campo in ('terminal_coleta', 'cod_remetente'):
        valor = str((proposta.get(campo) or {}).get('valor') or '')
        if valor.isdigit():
            return int(valor)
    return None
