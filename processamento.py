"""Do e-mail à proposta: identifica o remetente, extrai as cargas e monta o de-para.

Regras de segurança aplicadas aqui:
- só remetentes da lista (remetentes.json) são extraídos; o resto fica registrado só com
  remetente/assunto (sem corpo nem anexos) como "ignorado";
- e-mail do Gmail que falhou SPF/DKIM/DMARC é ignorado (possível falsificação);
- nada é gravado no ERP aqui: o resultado vira proposta pendente para a tela.
"""
import json
import re
import logging
import os
import threading
from datetime import datetime

import entrada
import extratores
import programacao
from armazenamento import assunto_sem_prefixo
from depara import Resolvedor
from extratores.modelo import normalizar
from entrada import Mensagem

log = logging.getLogger(__name__)


def carregar_config(base_dir):
    with open(os.path.join(base_dir, 'remetentes.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.setdefault('dominios_internos', [])
    cfg.setdefault('exigir_autenticacao', True)
    return cfg


def filtro_assunto(cfg, remetente, assunto):
    """Nome da regra de "nunca é programação" que bate com o assunto, ou None."""
    for regra in (cfg.get('nunca_programacao') or {}).get('regras', []):
        if regra.get('remetentes') and remetente['id'] not in regra['remetentes']:
            continue
        if re.search(regra['assunto'], assunto or '', re.I):
            return regra['nome']
    return None


# Uma PC por veículo: OTs do mesmo e-mail para o mesmo destinatário, no mesmo dia/hora de coleta e no
# mesmo local, viram uma programação com um item por produto (como o operacional já cadastrava, ex.: PC
# 114319 com as OTs 5434439 e 5434460). Acima disso não cabe num veículo: ficam separadas.
PESO_MAX_MESMO_VEICULO = 33000


def _mesmo_veiculo(a, b):
    def igual_ou_vazio(x, y):
        return not x or not y or normalizar(x) == normalizar(y)
    da, db = (a.get('itens') or [{}])[0], (b.get('itens') or [{}])[0]
    return (bool(da.get('destinatario_nome')) and normalizar(da.get('destinatario_nome')) == normalizar(db.get('destinatario_nome'))
            and igual_ou_vazio(da.get('destinatario_cidade'), db.get('destinatario_cidade'))
            and a.get('coleta_data') and a.get('coleta_data') == b.get('coleta_data')
            and (a.get('coleta_hora') or '') == (b.get('coleta_hora') or '')
            and igual_ou_vazio(a.get('coleta_nome'), b.get('coleta_nome'))
            and igual_ou_vazio(a.get('tipo_veiculo'), b.get('tipo_veiculo')))


def _peso(carga):
    return sum(float(i.get('peso_kg') or 0) for i in carga.get('itens') or [])


def _destinatario(item):
    return (normalizar(item.get('destinatario_nome')), normalizar(item.get('destinatario_cidade')))


def separar_por_destinatario(cargas):
    """(cargas, [quantas separadas]): uma carga por destinatário, como o ERP grava (nenhuma das PCs dos
    clientes do sistema tem dois destinatários). Itens do mesmo destinatário (vários produtos) seguem juntos.

    Rede de segurança para o leitor que junta tudo numa carga só: e-mail Kappa da Gama com um parágrafo
    por cliente (Vedabem, Termica, Fenix, Pascal) virou uma PC com 4 destinatários, onde eram 4 PCs.
    """
    def mesmo(a, b):  # nome e cidade iguais, ou vazios em um dos lados (item sem cidade não separa)
        return all(not x or not y or x == y for x, y in zip(a, b))

    saida, separadas = [], []
    for carga in cargas:
        grupos = []  # [(nome, cidade), [itens]]
        for item in carga.get('itens') or []:
            quem = _destinatario(item)
            grupo = next((g for g in grupos if mesmo(g[0], quem)), None)
            if grupo is None:
                grupos.append([quem, [item]])
            else:
                grupo[0] = tuple(x or y for x, y in zip(grupo[0], quem))
                grupo[1].append(item)
        if len(grupos) < 2:
            saida.append(carga)
            continue
        separadas.append(len(grupos))
        saida += [{**carga, 'itens': [dict(i) for i in itens]} for _, itens in grupos]
    return saida, separadas


def agrupar_mesmo_veiculo(cargas):
    """(cargas, [refs juntadas]): junta as cargas que vão no mesmo veículo numa só, com vários itens."""
    saida, juntadas = [], []
    for carga in cargas:
        alvo = next((c for c in saida if _mesmo_veiculo(c, carga) and _peso(c) + _peso(carga) <= PESO_MAX_MESMO_VEICULO), None)
        if alvo is None:
            saida.append({**carga, 'itens': [dict(i) for i in carga.get('itens') or []], '_refs': [carga.get('ref_cliente')]})
            continue
        alvo['itens'] += [dict(i) for i in carga.get('itens') or []]
        alvo['_refs'].append(carga.get('ref_cliente'))
        for campo in ('entrega_data', 'entrega_hora', 'tipo_veiculo', 'coleta_nome', 'coleta_cidade', 'coleta_uf',
                      'entrega_terminal_nome', 'entrega_terminal_cidade', 'onu', 'risco'):
            alvo[campo] = alvo.get(campo) or carga.get(campo)
        if carga.get('onu') and carga.get('onu') != alvo.get('onu'):  # segundo produto perigoso
            extra = f"SIM {carga.get('risco') or '??'}/{carga['onu']}"
            alvo['observacao'] = ' | '.join(x for x in (alvo.get('observacao'), extra) if x)
        for campo in ('observacao', 'notas'):
            if carga.get(campo) and carga[campo] not in (alvo.get(campo) or ''):
                alvo[campo] = ' | '.join(x for x in (alvo.get(campo), carga[campo]) if x)
        ta, tb = alvo.get('trecho'), carga.get('trecho')
        if ta and tb:
            alvo['trecho'] = {'inicio': min(ta['inicio'], tb['inicio']), 'fim': max(ta['fim'], tb['fim'])}
        else:
            alvo['trecho'] = ta or tb
    for carga in saida:
        refs = [str(r) for r in dict.fromkeys(carga.pop('_refs')) if r]
        if len(refs) > 1:
            juntas = '/'.join(refs)  # o REF_PEDIDO de cada item leva todas as OTs, como no ERP
            juntadas.append(juntas)
            carga['ref_cliente'] = juntas
            for item in carga['itens']:
                item['ref_cliente'] = juntas
    return saida, juntadas


def chave_carga(carga):
    """O que identifica uma carga para saber se a resposta da conversa repete uma já lida.

    Inclui data/hora e peso: se a resposta muda o horário ou o peso, é alteração e aparece.
    """
    itens = carga.get('itens') or [{}]
    peso = round(sum(float(i.get('peso_kg') or 0) for i in itens) / 100)
    destinos = '|'.join(sorted({normalizar(i.get('destinatario_nome')) for i in itens}))
    # a mesma referência pode ir para vários destinatários (uma carga para cada): a chave leva os dois
    quem = f"{carga['ref_cliente']}>{destinos}" if carga.get('ref_cliente') else destinos
    return (str(quem).strip().upper(), carga.get('coleta_data'), carga.get('coleta_hora'), peso)


def identificar(cfg, msg):
    dominio = msg.dominio
    for remetente in cfg['remetentes']:
        if any(dominio == d or dominio.endswith('.' + d) for d in remetente['dominios']):
            return remetente
    return None


def remetente_por_id(cfg, remetente_id):
    return next((r for r in cfg['remetentes'] if r['id'] == remetente_id), None)


class Processador:
    def __init__(self, armazenamento, cfg, conectar_erp):
        self.db = armazenamento
        self.cfg = cfg
        self.conectar_erp = conectar_erp
        self._em_andamento = set()
        self._lock = threading.Lock()
        # Até N leituras ao mesmo tempo: uma chamada lenta da IA não segura a fila inteira.
        self._vagas = threading.BoundedSemaphore(int(os.environ.get('LEITURAS_SIMULTANEAS') or 3))
        self.depois_de_processar = None  # o app descarta o cache do mapa (as cargas mudaram fora de um POST)

    def _disparar(self, mensagem_id, em_segundo_plano):
        """Processa já ou numa thread (a IA pode levar até 1 min; a tela não fica esperando)."""
        with self._lock:
            if mensagem_id in self._em_andamento:
                return
            self._em_andamento.add(mensagem_id)

        def rodar():
            try:
                with self._vagas:
                    self.processar(mensagem_id)
            finally:
                with self._lock:
                    self._em_andamento.discard(mensagem_id)
                if self.depois_de_processar:
                    try:
                        self.depois_de_processar()
                    except Exception:
                        log.exception('Falha ao avisar o fim da leitura da mensagem %s', mensagem_id)
        if em_segundo_plano:
            threading.Thread(target=rodar, name=f'processa-{mensagem_id}', daemon=True).start()
        else:
            rodar()

    def retomar_interrompidas(self):
        """Na inicialização: volta a ler o que ficou em 'nova' (servidor parou no meio da leitura)."""
        for mensagem in self.db.mensagens_por_status('nova'):
            self._disparar(mensagem['id'], em_segundo_plano=True)

    def receber(self, msg, gmail_id=None, enviado_por=None, remetente_id=None, em_segundo_plano=False):
        """Registra uma mensagem nova e processa (já ou em segundo plano). Devolve (id, criada)."""
        if self.db.existe(msg.message_id):
            linha_id, _ = self.db.salvar_mensagem(msg, 'nova')
            if self.db.mensagem(linha_id)['status'] == 'nova':  # processamento interrompido antes
                self._disparar(linha_id, em_segundo_plano)
            return linha_id, False
        remetente = remetente_por_id(self.cfg, remetente_id) if remetente_id else identificar(self.cfg, msg)

        motivo = None
        if not remetente:
            motivo = f'Remetente fora da lista ({msg.remetente or "desconhecido"})'
        elif msg.origem == 'gmail' and self.cfg['exigir_autenticacao'] and msg.autenticado is False:
            motivo = 'E-mail não passou na verificação SPF/DKIM do Gmail (possível falsificação)'
        if motivo:
            resumo = Mensagem(message_id=msg.message_id, remetente=msg.remetente, remetente_nome=msg.remetente_nome,
                              assunto=msg.assunto, data=msg.data, corpo='', anexos=[], autenticado=msg.autenticado,
                              origem=msg.origem, encaminhada_por=msg.encaminhada_por)
            return self.db.salvar_mensagem(resumo, 'ignorada', motivo=motivo, gmail_id=gmail_id, enviado_por=enviado_por)

        filtrado = filtro_assunto(self.cfg, remetente, msg.assunto)
        if filtrado:  # corpo guardado: o operador pode mandar ler mesmo assim
            return self.db.salvar_mensagem(msg, 'ignorada', remetente_id=remetente['id'], gmail_id=gmail_id,
                                           enviado_por=enviado_por, motivo=f'Assunto que não é programação ({filtrado})')

        mensagem_id, criada = self.db.salvar_mensagem(msg, 'nova', remetente_id=remetente['id'],
                                                      gmail_id=gmail_id, enviado_por=enviado_por)
        self._disparar(mensagem_id, em_segundo_plano)
        return mensagem_id, criada

    def _mensagem_do_banco(self, mensagem_id):
        dados = self.db.mensagem(mensagem_id)
        msg = Mensagem(
            message_id=dados['message_id'], remetente=dados['remetente'] or '',
            remetente_nome=dados['remetente_nome'] or '', assunto=dados['assunto'] or '',
            data=datetime.fromisoformat(dados['recebido_em']), corpo=dados['corpo'] or '',
            anexos=self.db.anexos_completos(mensagem_id), autenticado=dados['autenticado'],
            origem=dados['origem'], encaminhada_por=dados['encaminhada_por'],
            referencias=json.loads(dados.get('referencias') or '[]'))
        return dados, msg

    def processar(self, mensagem_id, remetente_id=None):
        """(Re)extrai a mensagem e substitui as propostas pendentes."""
        dados, msg = self._mensagem_do_banco(mensagem_id)
        remetente = remetente_por_id(self.cfg, remetente_id or dados['remetente_id'])
        if not remetente:
            self.db.atualizar_mensagem(mensagem_id, status='ignorada', motivo='Escolha o remetente para processar')
            return
        try:
            nome, cargas, avisos = extratores.extrair(msg, remetente)
            cargas, separadas = separar_por_destinatario(cargas)
            if separadas:
                avisos.append(f'Carga com {" e ".join(map(str, separadas))} destinatários foi separada em uma carga por '
                              'destinatário (uma PC cada): confira o terminal de entrega e a observação de cada uma.')
            cargas, juntadas = agrupar_mesmo_veiculo(cargas)
            if juntadas:
                avisos.append('Mesmo destinatário e mesmo horário de coleta: ' + ', '.join(f'OTs {j}' for j in juntadas)
                              + ' viraram uma PC só, com um item por produto.')
            conn = self.conectar_erp()
            try:
                resolvedor = Resolvedor(conn, aprendido=self.db.depara, veiculos=self.cfg.get('veiculos'))
                propostas = [(c, programacao.montar(c, remetente, resolvedor, self.cfg.get('tipo_operacao')))
                             for c in cargas]
            finally:
                conn.close()
        except Exception as erro:  # extração ou banco fora do ar: fica visível na tela para reprocessar
            log.exception('Falha ao processar a mensagem %s', mensagem_id)
            self.db.atualizar_mensagem(mensagem_id, status='erro', motivo=str(erro)[:500],
                                       remetente_id=remetente['id'])
            return
        # Resposta numa conversa que já virou programação: só fica o que é novo ou mudou.
        conversa = self.db.conversa(mensagem_id, remetente['id'], msg.referencias, assunto_sem_prefixo(msg.assunto))
        conversa_de = conversa[0] if conversa else None
        if conversa:
            ja_lidas = {chave_carga(c) for c in self.db.extraidos_da_conversa(conversa)}
            propostas = [(c, p) for c, p in propostas if chave_carga(c) not in ja_lidas]
            if propostas:
                avisos.insert(0, f'Resposta numa conversa que já virou programação: {len(propostas)} carga(s) '
                                 f'nova(s) ou alterada(s) — confira com a mensagem original.')
            else:
                self.db.substituir_cargas(mensagem_id, [])
                self.db.atualizar_mensagem(mensagem_id, status='resposta', conversa_de=conversa_de, extrator=nome,
                                           avisos=avisos, remetente_id=remetente['id'],
                                           motivo='Resposta na conversa, sem carga nova')
                return
        self.db.substituir_cargas(mensagem_id, propostas)
        status, motivo = ('pronta', None) if propostas else ('ignorada', avisos[0] if avisos else 'Nenhuma carga encontrada')
        self.db.atualizar_mensagem(mensagem_id, status=status, motivo=motivo, extrator=nome, avisos=avisos,
                                   remetente_id=remetente['id'], conversa_de=conversa_de)

    def remontar_pendentes(self):
        """Refaz o de-para de todas as cargas pendentes a partir do que já foi lido do e-mail.

        Não chama a IA nem relê o e-mail: usa o 'extraido' guardado e consulta o ERP de novo
        (cliente, produto, linha, frota, TIPO_OPERACAO, referência repetida). Serve para quando o banco
        mudou (ex.: teste -> produção) ou um cliente/produto foi cadastrado depois do e-mail chegar.
        Edições feitas na tela nessas cargas são refeitas do zero. Devolve (remontadas, falhas).
        """
        pendentes = {}
        for mensagem in self.db.mensagens_por_status('pronta'):
            cargas = [c for c in self.db.cargas(mensagem['id']) if c['status'] == 'pendente']
            if cargas:
                pendentes[mensagem['id']] = (mensagem, cargas)
        remontadas, falhas = 0, []
        conn = self.conectar_erp()
        try:
            resolvedor = Resolvedor(conn, aprendido=self.db.depara, veiculos=self.cfg.get('veiculos'))
            for mensagem_id, (mensagem, cargas) in pendentes.items():
                remetente = remetente_por_id(self.cfg, mensagem['remetente_id'])
                if not remetente:
                    falhas.append((mensagem_id, 'remetente fora da lista'))
                    continue
                for carga in cargas:
                    try:
                        proposta = programacao.montar(carga['extraido'], remetente, resolvedor, self.cfg.get('tipo_operacao'))
                    except Exception as erro:
                        log.exception('Falha ao remontar a carga %s', carga['id'])
                        falhas.append((mensagem_id, str(erro)[:200]))
                        continue
                    if self.db.trocar_proposta_pendente(carga['id'], proposta):
                        remontadas += 1
        finally:
            conn.close()
        return remontadas, falhas

    def receber_arquivo(self, nome, conteudo, enviado_por, remetente_id=None):
        """Upload na tela: .eml (e-mail salvo) ou .pdf (impressão do e-mail ou documento do cliente)."""
        internos = tuple(self.cfg['dominios_internos'])
        if nome.lower().endswith('.eml'):
            msg = entrada.de_eml(conteudo, origem='upload', dominios_internos=internos)
        elif nome.lower().endswith('.pdf'):
            msg = entrada.de_pdf(nome, conteudo, dominios_internos=internos)
        else:
            raise ValueError('Envie o e-mail salvo (.eml) ou o PDF.')
        if not remetente_id and not identificar(self.cfg, msg):
            raise ValueError('Não reconheci o remetente deste arquivo: escolha o cliente antes de enviar.')
        return self.receber(msg, enviado_por=enviado_por, remetente_id=remetente_id, em_segundo_plano=True)
