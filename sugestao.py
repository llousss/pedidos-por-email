"""Encaixe de veículos: quais placas servem para uma carga, em ordem e com o motivo de cada nota.

Só faz SELECT; quem grava é a tela Veículos de sempre (POST /api/carga/<id>/veiculo). Regras combinadas com a
operação (21/10/2026):
    - aceita troca de tipo que faça sentido (COMPATIVEIS, tirado das PVs de 180 dias); troca de porte perde pontos;
    - terceiros (VEICULOS.TIPO_VINCULO = 'T', terceiro/spot) só com "Incluir terceiros";
    - pickups (frotas 1, 20 e 33) ficam fora: são outra operação;
    - CNH, MOPP (curso 51, só carga perigosa) e checklist GR (cursos 202/219) vencidos aparecem, mas bloqueados;
    - quando o veículo fica livre: chegada no destino, janela de recebimento do cliente e descarga mediana dele
      (CT-e de 180 dias), 2 h quando não há histórico;
    - a base (BASES) só aparece, não pontua.

A parte que pontua (ranquear e o que ela chama) é pura: recebe os dados já lidos e a hora de agora.
"""
import math
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

from depara import COD_FILIAL
from veiculo import CURSO_MOPP, CURSOS_CHECKLIST, _linhas, _texto, celular, onu_da_carga

PICKUPS = {1, 20, 33}
# Fora do encaixe: pickups e o que não leva carga (moto, empilhadeira, carro, fiorino, saveiro, gerador).
FORA_DO_ENCAIXE = PICKUPS | {10, 11, 14, 16, 18, 31}
TIPOS_REBOQUE = ('3', '7')
CAVALOS = {4, 7, 15, 28}
# Frota pedida -> (mesmo serviço, troca de porte). Sem entrada: só a mesma frota (refrigerado, silo, caçamba...).
COMPATIVEIS = {
    4: (CAVALOS, {5}), 26: (CAVALOS, {5}),
    7: (CAVALOS, set()), 15: (CAVALOS, set()), 28: (CAVALOS, set()),
    5: ({5, 32}, {4, 15, 3, 17}), 32: ({5, 32}, {4, 15}), 6: ({6}, {5, 3, 17}),
    3: ({3, 17}, {5}), 17: ({3, 17}, {5}),
}
PESOS = {'disponibilidade': 35, 'proximidade': 25, 'afinidade': 25, 'capacidade': 10, 'rodizio': 5}
PERDA_TROCA_PORTE = 10
VELOCIDADE_KMH = 55
FATOR_ESTRADA = 1.25           # linha reta -> estrada
DESCARGA_PADRAO_MIN = 120
MIN_DESCARGAS = 10             # abaixo disso a mediana do cliente não vale
ATRASO_MAXIMO = timedelta(hours=4)
SEM_SINAL = timedelta(hours=2)
POSICAO_VELHA = timedelta(hours=24)  # mais velha que isso não conta para a distância
PV_ESQUECIDA = timedelta(hours=12)  # PV ainda 'D' sem status no painel e com a entrega já passada: viagem acabou
FIM = ('08', '09', '10')       # status do painel: entregue, retorno à base, disponível


def _int(valor):
    try:
        return int(valor) if valor not in (None, '') else None
    except (TypeError, ValueError):
        return None


def _coord(lat, lon):
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not lat or not lon or abs(lat) > 90 or abs(lon) > 180:
        return None
    return lat, lon


# ----------------------------------------------------------------------------------------------
# Leitura no ERP
# ----------------------------------------------------------------------------------------------
def carregar_frota(conn):
    """Cavalos e caminhões ativos (sem reboques e sem o que fica fora do encaixe), com motorista fixo,
    lotação (a da carreta, quando tem), última posição do rastreador, MOPP, checklist GR e manutenção."""
    fora = ','.join('?' * len(FORA_DO_ENCAIXE))
    linhas = _linhas(conn, f"""
        SELECT v.COD_VEICULO, v.CATEGORIA_VEICULO, v.COD_FROTA, f.DESCRICAO AS FROTA, v.TIPO_VINCULO, v.PLACA_CARRETA, v.COD_MOTORISTA,
               ISNULL(v.NUM_EIXOS, 0) + ISNULL(c.NUM_EIXOS, 0) AS EIXOS,
               COALESCE(NULLIF(c.LOTACAO, 0), NULLIF(v.LOTACAO, 0)) AS LOTACAO, b.DESCRICAO AS BASE,
               m.NOME_MOTORISTA, m.SITUACAO AS MOT_SITUACAO, m.VALIDADE_CNH, m.FONE_CELULAR,
               r.GEO_LAT, r.GEO_LON, r.REGISTRADO_EM, r.VELOCIDADE, r.IGNICAO, r.CIDADE, v.RASTREADOR_LAT, v.RASTREADOR_LON,
               (SELECT MAX(l.VALIDO_ATE) FROM CURSOS_REALIZADOS l WITH (NOLOCK)
                 WHERE l.COD_VEICULO = v.COD_VEICULO AND l.COD_CURSO IN (?, ?)) AS CHECKLIST,
               (SELECT MAX(l.VALIDO_ATE) FROM CURSOS_REALIZADOS l WITH (NOLOCK)
                 WHERE l.COD_MOTORISTA = v.COD_MOTORISTA AND l.COD_CURSO = ?) AS MOPP,
               CASE WHEN EXISTS (SELECT 1 FROM ORDENS_SERVICO o WITH (NOLOCK) WHERE o.COD_VEICULO = v.COD_VEICULO AND o.SITUACAO = 'A')
                    THEN 1 ELSE 0 END AS MANUTENCAO
          FROM VEICULOS v WITH (NOLOCK)
          LEFT JOIN TIPOS_FROTA f WITH (NOLOCK) ON f.COD_FROTA = v.COD_FROTA AND f.COD_FILIAL = ?
          LEFT JOIN VEICULOS c WITH (NOLOCK) ON c.COD_VEICULO = v.PLACA_CARRETA
          LEFT JOIN BASES b WITH (NOLOCK) ON b.COD_BASE = v.COD_BASE
          LEFT JOIN MOTORISTAS m WITH (NOLOCK) ON m.COD_MOTORISTA = v.COD_MOTORISTA
          LEFT JOIN POSICOES_RASTREADOR r WITH (NOLOCK) ON r.COD_RASTREADOR = v.COD_RASTREADOR
         WHERE v.SITUACAO = '1' AND ISNULL(v.CATEGORIA_VEICULO, '') NOT IN (?, ?)
           AND ISNULL(v.COD_FROTA, 0) NOT IN ({fora})""",
                     *CURSOS_CHECKLIST, CURSO_MOPP, COD_FILIAL, *TIPOS_REBOQUE, *sorted(FORA_DO_ENCAIXE))
    frota = []
    for v in linhas:
        telefone, cel_ok = celular(v['FONE_CELULAR'])  # '55' + DDD + número; o mapa mostra com "Ligar" e "WhatsApp"
        posicao = _coord(v['GEO_LAT'], v['GEO_LON'])
        quando = v['REGISTRADO_EM'] if posicao else None
        if not posicao:  # sem posição do rastreador: a do cadastro do veículo, sem hora
            posicao = _coord(v['RASTREADOR_LAT'], v['RASTREADOR_LON'])
        frota.append({
            'placa': v['COD_VEICULO'].strip(), 'placa_carreta': _texto(v['PLACA_CARRETA']), 'tipo': _texto(v['CATEGORIA_VEICULO']),
            'cod_frota': _int(v['COD_FROTA']), 'frota': _texto(v['FROTA']), 'terceiro': _texto(v['TIPO_VINCULO']) == 'T',
            'eixos': _int(v['EIXOS']) or None, 'lotacao': float(v['LOTACAO']) if v['LOTACAO'] else None,
            'base': _texto(v['BASE']), 'cod_motorista': _int(v['COD_MOTORISTA']), 'motorista': _texto(v['NOME_MOTORISTA']),
            'motorista_ativo': _texto(v['MOT_SITUACAO']) == 'A', 'cnh_vence': v['VALIDADE_CNH'],
            'telefone': telefone or None, 'celular_ok': cel_ok,
            'posicao': posicao, 'posicao_em': quando, 'velocidade': _int(v['VELOCIDADE']),
            'ignicao': None if v['IGNICAO'] is None else bool(v['IGNICAO']), 'cidade': _texto(v['CIDADE']),
            'checklist_vence': v['CHECKLIST'], 'mopp_vence': v['MOPP'], 'manutencao': bool(v['MANUTENCAO']),
        })
    return frota


def carregar_pvs(conn):
    """{placa: [PVs não canceladas com a coleta nos últimos 20 dias]}, com o destino e o status do painel de
    entregas (VW_PAINEL_ENTREGAS) quando a PV está nele.

    A PV em viagem não fica 'D': com o manifesto ela vai para 'E' (e 'F' depois); no painel de 21/10/2026,
    as 27 PVs "em trânsito" estavam 'E' ou 'F'. Qual ainda está andando decide pv_terminada.
    """
    status = {}
    for s in _linhas(conn, """SELECT CODIGO_PV, MIN(STATUS) AS STATUS, MAX(INI_DESCARGA_DATE) AS INI_DESCARGA
                                FROM VW_PAINEL_ENTREGAS WITH (NOLOCK)
                               WHERE ORIGEM = 'PV' AND FILIAL_PV = ?
                               GROUP BY CODIGO_PV""", COD_FILIAL):
        status[s['CODIGO_PV']] = (_texto(s['STATUS']), s['INI_DESCARGA'])
    pvs = {}
    for l in _linhas(conn, """
            SELECT l.COD_PV, l.SITUACAO, l.PLACA, l.COD_DESTINATARIO, l.COD_TOMADOR, p.COLETA_EM, p.ENTREGA_EM, d.NOME_CURTO, d.GEO_LAT, d.GEO_LON,
                   r.NOME_CURTO AS COLETA_NOME, r.GEO_LAT AS COLETA_LAT, r.GEO_LON AS COLETA_LON
              FROM PROGRAMACAO_VEICULO l WITH (NOLOCK)
              JOIN PROGRAMACAO_CARGA p WITH (NOLOCK) ON p.COD_FILIAL = l.FILIAL_PC AND p.CODIGO = l.COD_PC
              LEFT JOIN CLIENTES d WITH (NOLOCK) ON d.COD_CLIENTE = l.COD_DESTINATARIO
              -- onde carrega: o terminal de coleta, se houver, senão o remetente
              LEFT JOIN CLIENTES r WITH (NOLOCK) ON r.COD_CLIENTE = CASE WHEN ISNULL(l.TERMINAL_COLETA, 0) <> 0 THEN l.TERMINAL_COLETA ELSE l.COD_REMETENTE END
             WHERE l.COD_FILIAL = ? AND l.SITUACAO <> 'C' AND p.COLETA_EM >= DATEADD(day, -20, GETDATE())""", COD_FILIAL):
        st, ini = status.get(l['COD_PV'], (None, None))
        pvs.setdefault((l['PLACA'] or '').strip(), []).append({
            'codigo': l['COD_PV'], 'situacao': _texto(l['SITUACAO']), 'cod_destinatario': _int(l['COD_DESTINATARIO']), 'cod_tomador': _int(l['COD_TOMADOR']),
            'destino': _texto(l['NOME_CURTO']), 'ponto': _coord(l['GEO_LAT'], l['GEO_LON']),
            'coleta_nome': _texto(l['COLETA_NOME']), 'coleta_ponto': _coord(l['COLETA_LAT'], l['COLETA_LON']),
            'coleta': l['COLETA_EM'], 'entrega': l['ENTREGA_EM'], 'status': st, 'ini_descarga': ini})
    return pvs


def carregar_historico(conn):
    """{placa: {'rem': Counter, 'des': Counter, 'tom': Counter, 'ultima': saída mais recente}} das PVs de 180 dias."""
    hist = {}
    for h in _linhas(conn, """SELECT PLACA, COD_REMETENTE, COD_DESTINATARIO, COD_TOMADOR, COUNT(*) AS N, MAX(SAIDA_EM) AS ULTIMA
                                FROM PROGRAMACAO_VEICULO WITH (NOLOCK)
                               WHERE COD_FILIAL = ? AND SITUACAO <> 'C' AND SAIDA_EM >= DATEADD(day, -180, GETDATE())
                               GROUP BY PLACA, COD_REMETENTE, COD_DESTINATARIO, COD_TOMADOR""", COD_FILIAL):
        p = hist.setdefault((h['PLACA'] or '').strip(), {'rem': Counter(), 'des': Counter(), 'tom': Counter(), 'ultima': None})
        for chave, coluna in (('rem', 'COD_REMETENTE'), ('des', 'COD_DESTINATARIO'), ('tom', 'COD_TOMADOR')):
            if h[coluna]:
                p[chave][int(h[coluna])] += h['N']
        if h['ULTIMA'] and (p['ultima'] is None or h['ULTIMA'] > p['ultima']):
            p['ultima'] = h['ULTIMA']
    return hist


_SQL_JANELAS = """
    WITH d AS (SELECT {chave} AS K, DATEPART(hour, {che}) * 60 + DATEPART(minute, {che}) AS HORA,
                      DATEDIFF(minute, {che}, {sai}) AS DUR,
                      CASE WHEN DATEPART(weekday, {che}) IN (1, 7) THEN 1 ELSE 0 END AS FDS
                 FROM CONHECIMENTOS WITH (NOLOCK)
                WHERE COD_FILIAL = ? AND EMITIDO_EM >= DATEADD(day, -180, GETDATE()) AND {chave} IS NOT NULL
                  AND {sai} > {che} AND DATEDIFF(minute, {che}, {sai}) BETWEEN 5 AND 2880)
    SELECT DISTINCT K, COUNT(*) OVER (PARTITION BY K) AS N,
           PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY DUR) OVER (PARTITION BY K) AS MEDIANA,
           PERCENTILE_CONT(0.8) WITHIN GROUP (ORDER BY DUR) OVER (PARTITION BY K) AS P80,
           PERCENTILE_CONT(0.05) WITHIN GROUP (ORDER BY HORA) OVER (PARTITION BY K) AS ABRE,
           PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY HORA) OVER (PARTITION BY K) AS FECHA,
           SUM(FDS) OVER (PARTITION BY K) AS FDS
      FROM d"""


def carregar_janelas(conn):
    """Do CT-e (CONHECIMENTOS) de 180 dias: por destinatário e por tomador (COD_PAGADOR), quanto a descarga leva e em que horário
    o cliente recebe; por remetente, em que horário ele carrega. {'des'|'tom'|'rem': {código: janela}}."""
    saida = {}
    for nome, chave, che, sai in (('des', 'COD_DESTINATARIO', 'DESCARGA_CHEGADA', 'DESCARGA_SAIDA'), ('tom', 'COD_PAGADOR', 'DESCARGA_CHEGADA', 'DESCARGA_SAIDA'),
                                  ('rem', 'COD_REMETENTE', 'CARREGAMENTO_CHEGADA', 'CARREGAMENTO_SAIDA')):
        saida[nome] = {int(j['K']): {'n': j['N'], 'mediana': int(j['MEDIANA']), 'p80': int(j['P80']),
                                     'abre': int(j['ABRE']), 'fecha': int(j['FECHA']), 'fds': (j['FDS'] or 0) >= 3}
                       for j in _linhas(conn, _SQL_JANELAS.format(chave=chave, che=che, sai=sai), COD_FILIAL)}
    return saida


def dados_da_carga(conn, proposta, extraido, coleta, onu=...):
    """O que o ranking precisa saber da carga: tipo pedido, peso, onde coleta (terminal ou remetente), destino,
    tomador e se é produto perigoso (onu: já descoberto pelo contexto da PV; sem ele, veiculo.onu_da_carga)."""
    def valor(campo):
        return _int((proposta.get(campo) or {}).get('valor'))
    itens = proposta.get('itens') or []
    peso = sum(float(i.get('peso_bruto') or 0) for i in itens) or None
    cod_destinatario = _int(((itens[0] if itens else {}).get('cod_destinatario') or {}).get('valor'))
    cod_tomador = valor('cod_tomador') or valor('cod_remetente')
    local = valor('terminal_coleta') or valor('cod_remetente')  # terminal de coleta é onde o veículo carrega
    clientes = {c: None for c in (local, cod_destinatario) if c}
    if clientes:
        marcas = ','.join('?' * len(clientes))
        for c in _linhas(conn, f"SELECT COD_CLIENTE, NOME_CURTO, GEO_LAT, GEO_LON FROM CLIENTES WITH (NOLOCK) WHERE COD_CLIENTE IN ({marcas})",
                         *clientes):
            clientes[int(c['COD_CLIENTE'])] = {'nome': _texto(c['NOME_CURTO']), 'ponto': _coord(c['GEO_LAT'], c['GEO_LON'])}
    if onu is ...:
        onu = onu_da_carga(conn, proposta, extraido)
    rem = clientes.get(local) or {}
    return {'cod_frota': valor('cod_frota'), 'peso': peso, 'local': local, 'local_nome': rem.get('nome'),
            'local_ponto': rem.get('ponto'), 'cod_destinatario': cod_destinatario, 'cod_tomador': cod_tomador, 'coleta': coleta, 'onu': onu}


class Memoria:
    """Guarda o que é caro de ler no ERP por um tempo, para todos os usuários.

    Vencido, devolve o que tem e lê de novo em segundo plano (o painel de entregas leva alguns segundos);
    só a primeira leitura faz o usuário esperar. ler(): função sem argumentos que abre e fecha a conexão.
    """

    def __init__(self):
        self._dados, self._lendo, self._trava = {}, set(), threading.Lock()

    def _ler(self, chave, ler):
        try:
            valor = ler()
            with self._trava:
                self._dados[chave] = (time.monotonic(), valor, datetime.now())
        finally:
            with self._trava:
                self._lendo.discard(chave)

    def obter(self, chave, validade_s, ler):
        """(valor, quando foi lido)."""
        with self._trava:
            guardado = self._dados.get(chave)
            vencido = not guardado or time.monotonic() - guardado[0] >= validade_s
            if guardado and vencido and chave not in self._lendo:
                self._lendo.add(chave)
                threading.Thread(target=self._ler, args=(chave, ler), daemon=True).start()
            if guardado:
                return guardado[1], guardado[2]
        self._ler(chave, ler)  # primeira vez: espera (duas pessoas ao mesmo tempo leem duas vezes, sem problema)
        with self._trava:
            guardado = self._dados[chave]
            return guardado[1], guardado[2]


# ----------------------------------------------------------------------------------------------
# Previsão e nota (sem banco)
# ----------------------------------------------------------------------------------------------
def km_estrada(a, b):
    """Distância por estrada estimada: linha reta (haversine) x FATOR_ESTRADA."""
    if not a or not b:
        return None
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h)) * FATOR_ESTRADA


def _viagem(km):
    return timedelta(hours=(km or 0) / VELOCIDADE_KMH)


def compatibilidade(pedido, veiculo):
    """'mesmo' (o tipo pedido ou o mesmo serviço), 'porte' (troca que faz sentido, perde pontos) ou None."""
    if not pedido:
        return 'mesmo'  # sem tipo pedido: a lotação decide
    if not veiculo:
        return None
    mesmo, porte = COMPATIVEIS.get(pedido, ({pedido}, set()))
    if veiculo in mesmo or veiculo == pedido:
        return 'mesmo'
    return 'porte' if veiculo in porte else None


def _hm(minutos):
    return f'{minutos // 60:02d}:{minutos % 60:02d}'


def _quando(dt, agora):
    if dt <= agora + timedelta(minutes=5):
        return 'agora'
    dia = {0: 'hoje', 1: 'amanhã'}.get((dt.date() - agora.date()).days, dt.strftime('%d/%m'))
    return f"{dia} {dt:%H:%M}"


def _duracao(m):
    return f'{m // 60}h{m % 60:02d}'


def inicio_da_descarga(chegada, janela):
    """Chegada fora do horário em que o cliente costuma receber passa para a abertura do próximo dia dele."""
    if not janela or janela['n'] < MIN_DESCARGAS:
        return chegada
    dia = chegada.replace(hour=0, minute=0, second=0, microsecond=0)
    for _ in range(8):
        # A janela é das chegadas de costume (5% a 95%): uma hora de tolerância depois do fim.
        abre, fecha = dia + timedelta(minutes=janela['abre']), dia + timedelta(minutes=janela['fecha'] + 60)
        if janela['fds'] or dia.weekday() < 5:
            if chegada <= fecha:
                return max(chegada, abre)
        dia += timedelta(days=1)
    return chegada


def descarga(cod_destinatario, cod_tomador, janelas):
    """(minutos da descarga, de onde veio): mediana do destinatário, senão do tomador, senão o padrão."""
    for nome, codigo, origem in (('des', cod_destinatario, 'cliente'), ('tom', cod_tomador, 'tomador')):
        j = (janelas.get(nome) or {}).get(codigo) if codigo else None
        if j and j['n'] >= MIN_DESCARGAS:
            return j['mediana'], origem
    return DESCARGA_PADRAO_MIN, 'padrão'


def pv_terminada(pv, agora):
    """A viagem da PV já acabou: entregue no painel (08, 09, 10); ou fora do painel e já manifestada ('E'/'F', o
    painel mostra as que estão andando); ou ainda 'D', fora do painel, com a entrega passada há mais de 12 h."""
    if (pv['status'] or '')[:2] in FIM:
        return True
    if pv['status']:
        return False
    if (pv.get('situacao') or 'D') != 'D':
        return True
    return bool(pv['entrega'] and pv['entrega'] < agora - PV_ESQUECIDA)


def previsao(veiculo, pvs, agora, janelas, coleta=None):
    """Quando o veículo fica livre e onde: as PVs abertas em ordem de coleta, cada uma com chegada no destino,
    janela de recebimento e descarga do cliente. PV com coleta depois da nova coleta não entra na conta
    (vira aviso de conflito se for no mesmo dia)."""
    t, ponto, texto, onde = agora, veiculo['posicao'], 'Livre agora', veiculo.get('cidade')
    conflitos, atrasada, em_viagem = [], False, False
    for pv in sorted(pvs, key=lambda p: p['coleta'] or agora):
        codigo_status = (pv['status'] or '')[:2]
        if pv_terminada(pv, agora):
            continue
        if coleta and pv['coleta'] and pv['coleta'] > coleta:
            if pv['coleta'] < coleta + timedelta(hours=24):
                conflitos.append(pv)
            continue
        em_viagem = True
        atrasada = atrasada or codigo_status == '01'
        destino = pv['ponto'] or ponto
        chegada = t + _viagem(km_estrada(ponto, destino))
        if pv['entrega'] and pv['entrega'] > chegada:
            chegada = pv['entrega']
        janela = (janelas.get('des') or {}).get(pv['cod_destinatario'])
        if codigo_status == '06' and pv['ini_descarga']:
            inicio = pv['ini_descarga']
        else:
            inicio = inicio_da_descarga(chegada, janela)
        minutos, origem = descarga(pv['cod_destinatario'], pv['cod_tomador'], janelas)
        t = max(inicio + timedelta(minutes=minutos), agora)
        ponto, onde = destino, pv['destino'] or onde
        texto = f"Livre {_quando(t, agora)} · descarga em {pv['destino'] or 'cliente sem nome'}"
        if inicio > chegada + timedelta(minutes=30):
            texto += f" (recebe {_hm(janela['abre'])}–{_hm(janela['fecha'])})"
        texto += f", {_duracao(minutos)}" + ('' if origem == 'cliente' else f' ({origem})')
    return {'livre_em': t, 'ponto': ponto, 'onde': onde, 'texto': texto, 'em_viagem': em_viagem,
            'atrasada': atrasada, 'conflitos': conflitos}


def _data(d):
    return d.strftime('%d/%m/%Y') if d else ''


def bloqueios_e_avisos(v, carga, agora):
    bloqueios, avisos = [], []
    hoje = agora.date()
    if v['cod_motorista'] and not v['motorista_ativo']:
        bloqueios.append(f"Motorista {v['motorista'] or v['cod_motorista']} inativo no ERP")
    if v['cnh_vence']:
        if v['cnh_vence'].date() < hoje:
            bloqueios.append(f"CNH vencida em {_data(v['cnh_vence'])}")
        elif v['cnh_vence'].date() <= hoje + timedelta(days=30):
            avisos.append(f"CNH vence em {_data(v['cnh_vence'])}")
    if carga.get('onu'):
        if not v['cod_motorista']:
            avisos.append('Produto perigoso: confira o MOPP do motorista escolhido')
        elif not v['mopp_vence']:
            bloqueios.append('Motorista sem MOPP no cadastro (carga com ONU ' + carga['onu'] + ')')
        elif v['mopp_vence'].date() < hoje - timedelta(days=1):  # mesma regra do veiculo.conferir
            bloqueios.append(f"MOPP vencido em {_data(v['mopp_vence'])}")
    if v['checklist_vence']:
        if v['checklist_vence'].date() < hoje:
            bloqueios.append(f"Checklist GR vencido em {_data(v['checklist_vence'])}")
        elif v['checklist_vence'].date() <= hoje + timedelta(days=5):
            avisos.append(f"Checklist GR vence em {_data(v['checklist_vence'])}")
    if not v['cod_motorista']:
        avisos.append('Sem motorista fixo: escolha o motorista na hora')
    if not v['posicao']:
        avisos.append('Sem posição do rastreador: a distância não conta')
    elif not v['posicao_em']:
        avisos.append('Só a posição do cadastro, sem hora: a distância não conta')
    elif agora - v['posicao_em'] > SEM_SINAL:
        avisos.append(f"Sem sinal desde {v['posicao_em']:%d/%m %H:%M}"
                      + (': a distância não conta' if agora - v['posicao_em'] > POSICAO_VELHA else ''))
    return bloqueios, avisos


def avaliar(carga, v, pvs, hist, janelas, agora):
    """Um veículo para a carga: {'descartado': motivo} ou o candidato com a nota e o porquê de cada parte."""
    troca = compatibilidade(carga['cod_frota'], v['cod_frota'])
    if not troca:
        return {'descartado': 'tipo'}
    if v['manutencao']:
        return {'descartado': 'Ordem de serviço de manutenção aberta'}
    peso, lotacao = carga.get('peso'), v.get('lotacao')
    if peso and lotacao and peso > lotacao:
        return {'descartado': f'Carga de {peso / 1000:.1f} t não cabe na lotação de {lotacao / 1000:.1f} t'.replace('.', ',')}
    coleta = carga.get('coleta')
    if coleta and coleta < agora:  # PC antiga ainda sem PV: a coleta é para já
        coleta = agora
    prev = previsao(v, pvs, agora, janelas, coleta)
    km = km_estrada(prev['ponto'], carga.get('local_ponto'))
    posicao_velha = not v['posicao_em'] or agora - v['posicao_em'] > POSICAO_VELHA
    if not prev['em_viagem'] and posicao_velha:
        km = None  # ponto de partida é a posição, e ela não diz onde o veículo está hoje
    chegada = prev['livre_em'] + _viagem(km)
    partes, avisos = {}, []
    # Disponibilidade: folga entre a chegada no local de coleta e a hora da coleta.
    if coleta:
        folga = coleta - chegada
        if folga < -ATRASO_MAXIMO:
            return {'descartado': f"Ocupado: só chega {_quando(chegada, agora)} (coleta {_quando(coleta, agora)})"}
        if folga >= timedelta(hours=1):
            partes['disponibilidade'] = PESOS['disponibilidade']
        elif folga >= timedelta(0):
            partes['disponibilidade'] = 20
        else:
            partes['disponibilidade'] = 5
            horas = -folga.total_seconds() / 3600
            avisos.append(f"Chega ~{horas:.1f} h depois da coleta".replace('.', ','))
        janela_rem = (janelas.get('rem') or {}).get(carga.get('local'))
        if (janela_rem and janela_rem['n'] >= MIN_DESCARGAS and chegada.date() == coleta.date()
                and chegada.hour * 60 + chegada.minute > janela_rem['fecha']):
            partes['disponibilidade'] = min(partes['disponibilidade'], 5)
            avisos.append(f"Chega depois do horário em que o remetente costuma carregar (até {_hm(janela_rem['fecha'])})")
    else:
        espera = chegada - agora
        partes['disponibilidade'] = (35 if espera <= timedelta(hours=2) else 20 if espera <= timedelta(hours=6)
                                     else 5 if espera <= timedelta(hours=12) else 0)
    # Proximidade: até 30 km vale tudo, cai em linha reta até 0 em 400 km.
    partes['proximidade'] = 0 if km is None else round(PESOS['proximidade'] * min(1, max(0, (400 - km) / 370)))
    # Afinidade: a placa já atende esse remetente, destinatário e tomador.
    h = hist.get(v['placa']) or {'rem': Counter(), 'des': Counter(), 'tom': Counter(), 'ultima': None}
    n_rem, n_des, n_tom = h['rem'][carga.get('local') or 0], h['des'][carga.get('cod_destinatario') or 0], h['tom'][carga.get('cod_tomador') or 0]
    partes['afinidade'] = min(PESOS['afinidade'], (15 if n_rem >= 5 else 10 if n_rem else 0)
                              + (5 if n_des else 0) + (5 if n_tom else 0))
    # Capacidade: carga que ocupa bem o veículo; carreta para 2 t perde.
    ocupacao = peso / lotacao if peso and lotacao else None
    if ocupacao is None:
        partes['capacidade'] = 5
        if not lotacao:
            avisos.append('Lotação não cadastrada no veículo')
    else:
        partes['capacidade'] = 10 if ocupacao >= .7 else 6 if ocupacao >= .4 else 2
    # Rodízio: quem saiu há mais tempo.
    parado = (agora - h['ultima']) if h['ultima'] else timedelta(days=30)
    partes['rodizio'] = 5 if parado >= timedelta(hours=48) else 3 if parado >= timedelta(hours=24) else 0
    if troca == 'porte':
        partes['troca'] = -PERDA_TROCA_PORTE
        avisos.insert(0, f"Troca de tipo: o pedido é {carga.get('frota_pedida') or 'outro tipo'}, o veículo é {v['frota'] or 'outro tipo'}")
    if prev['atrasada']:
        avisos.append('A viagem atual está atrasada no painel')
    for pv in prev['conflitos']:
        avisos.append(f"Já tem a PV {pv['codigo']} com coleta {_quando(pv['coleta'], agora)}")
    bloqueios, outros = bloqueios_e_avisos(v, carga, agora)
    return {
        'placa': v['placa'], 'placa_carreta': v['placa_carreta'], 'frota': v['frota'], 'cod_frota': v['cod_frota'], 'base': v['base'],
        'terceiro': v['terceiro'], 'cod_motorista': v['cod_motorista'], 'motorista': v['motorista'], 'eixos': v['eixos'],
        'nota': max(0, sum(partes.values())), 'partes': partes, 'troca': troca == 'porte',
        'livre': prev['texto'], 'livre_em': prev['livre_em'].isoformat(timespec='minutes'), 'em_viagem': prev['em_viagem'],
        'onde': prev['onde'], 'km': round(km) if km is not None else None,
        'partida': list(prev['ponto']) if prev['ponto'] else None,  # de onde sai para a coleta (o mapa liga à coleta)
        'tempo_min': round(_viagem(km).total_seconds() / 60) if km is not None else None,
        'chegada': chegada.isoformat(timespec='minutes'),
        'viagens': {'remetente': n_rem, 'destinatario': n_des, 'tomador': n_tom},
        'ocupacao': round(ocupacao * 100) if ocupacao else None, 'lotacao': lotacao,
        'posicao_em': v['posicao_em'].isoformat(timespec='minutes') if v['posicao_em'] else None,
        'bloqueios': bloqueios, 'avisos': avisos + outros,
    }


def ranquear(carga, frota, pvs, hist, janelas, agora, terceiros=False):
    """Candidatos em ordem de nota, bloqueados (com a nota que teriam) e descartados com o motivo."""
    candidatos, bloqueados, descartados = [], [], []
    por_tipo = escondidos = 0
    for v in frota:
        if v['terceiro'] and not terceiros:
            escondidos += 1
            continue
        r = avaliar(carga, v, pvs.get(v['placa']) or [], hist, janelas, agora)
        if 'descartado' in r:
            if r['descartado'] == 'tipo':
                por_tipo += 1
            else:
                descartados.append({'placa': v['placa'], 'frota': v['frota'], 'motivo': r['descartado']})
        else:
            (bloqueados if r['bloqueios'] else candidatos).append(r)
    ordem = (lambda c: (-c['nota'], c['km'] if c['km'] is not None else 9999, c['placa']))
    candidatos.sort(key=ordem)
    bloqueados.sort(key=ordem)
    descartados.sort(key=lambda d: d['placa'])
    return {'candidatos': candidatos, 'bloqueados': bloqueados, 'descartados': descartados,
            'descartados_tipo': por_tipo, 'terceiros_escondidos': escondidos}
