"""Programação de carga por e-mail -> ERP (PROGRAMACAO_CARGA/ITEM_PROG_CARGA).

Fluxo: e-mail chega na caixa de programação -> extração (layout fixo ou IA) -> de-para pelo
histórico -> operador confere na tela e clica Cadastrar -> INSERT na PROGRAMACAO_CARGA/ITEM_PROG_CARGA.

Rede local: Waitress em 0.0.0.0, porta fixa PORTA (padrão 8000). Sem variante ERP web.
"""
import functools
import gzip
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import pyodbc
from flask import (Flask, Response, abort, g, jsonify, redirect, render_template, request, session,
                   url_for)
from flask.sessions import SecureCookieSessionInterface
from itsdangerous import BadSignature
from werkzeug.security import check_password_hash

import captura_gmail
import configuracao
import depara
import entrada
import ia_extracao as ia
import mapa
import ordem_coleta
import programacao
import relatorio_mapa
import sessoes_ativas
import sugestao
import tela
import veiculo as vei
from armazenamento import Armazenamento
from depara import Resolvedor
from processamento import Processador, carregar_config, remetente_por_id

if getattr(sys, 'frozen', False):
    pasta_recursos = sys._MEIPASS
    base_dir = os.path.dirname(sys.executable)
else:
    pasta_recursos = base_dir = os.path.dirname(os.path.abspath(__file__))

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
log = logging.getLogger('pedidos-email')

# Variáveis do processo > .env desta pasta > comum.env comum (ver configuracao.py). Só caminhos no log.
arquivos_config = configuracao.carregar(base_dir)
log.info('Configuração: %s', ', '.join(arquivos_config) or 'nenhum arquivo (só variáveis do processo)')
ia.configurar(base_dir)
mapa.configurar_osrm(os.environ.get('OSRM_VAGAS'))  # depois do .env (no import do mapa ele ainda não foi lido)

PORTA = int(os.environ.get('PORT') or os.environ.get('PORTA') or 8000)  # PORT: o serviço do servidor define
# Simulação (padrão): "Cadastrar" só mostra o que seria gravado. Para gravar de verdade: MODO_SIMULACAO=0.
SIMULACAO = (os.environ.get('MODO_SIMULACAO') or '1').strip().lower() not in ('0', 'nao', 'não', 'false', 'n')
BANCO = os.environ.get('DB_DATABASE', 'ERP')
BANCO_TESTE = BANCO.lower().endswith('_teste')
# Trava: gravar de verdade num banco que não é de teste exige GRAVAR_EM_PRODUCAO=1 (evita .env trocado).
if not SIMULACAO and not BANCO_TESTE and (os.environ.get('GRAVAR_EM_PRODUCAO') or '').strip() != '1':
    raise SystemExit(f'MODO_SIMULACAO=0 com o banco {BANCO}: para gravar em produção, coloque GRAVAR_EM_PRODUCAO=1 no .env.')
log.info('Banco: %s%s', BANCO, ' (simulação: nada é gravado)' if SIMULACAO else ' — GRAVAÇÃO LIGADA')
CFG = carregar_config(base_dir)
DB = Armazenamento(os.environ.get('BANCO_LOCAL') or os.path.join(base_dir, 'prog_carga.db'))



def _segredo_sessao():
    """SECRET_KEY do .env; sem ela, uma chave aleatória criada uma vez e guardada no banco local."""
    if os.environ.get('SECRET_KEY'):
        return os.environ['SECRET_KEY']
    chave = DB.estado('secret_key')
    if not chave:
        chave = secrets.token_hex(32)
        DB.estado('secret_key', chave)
    return chave


app = Flask(__name__, template_folder=os.path.join(pasta_recursos, 'templates'),
            static_folder=os.path.join(pasta_recursos, 'static'))
app.config.update(
    MAX_CONTENT_LENGTH=15 * 1024 * 1024,
    SECRET_KEY=_segredo_sessao(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict',
    PERMANENT_SESSION_LIFETIME=12 * 3600,
)
# A TV da parede (sessão de TV, ver "Mapa da frota"): 30 dias, renovados a cada leitura da frota. A dos usuários continua
# PERMANENT_SESSION_LIFETIME (12 h).
VIDA_SESSAO_TV = timedelta(days=30)


class _SessaoComTV(SecureCookieSessionInterface):
    """Cookie assinado de sempre; só a validade muda para a sessão de TV. O cookie é conferido com a validade da TV e,
    se não for de TV, com a dos usuários (o carimbo de quando foi assinado vai dentro do próprio cookie)."""

    def open_session(self, app, request):
        serializador = self.get_signing_serializer(app)
        if serializador is None:
            return None
        valor = request.cookies.get(self.get_cookie_name(app))
        if not valor:
            return self.session_class()
        try:
            dados, assinado_em = serializador.loads(valor, max_age=int(VIDA_SESSAO_TV.total_seconds()), return_timestamp=True)
        except BadSignature:
            return self.session_class()
        if not dados.get('tv') and datetime.now(timezone.utc) - assinado_em > app.permanent_session_lifetime:
            return self.session_class()
        return self.session_class(dados)

    def get_expiration_time(self, app, session):
        if session.permanent and session.get('tv'):
            return datetime.now(timezone.utc) + VIDA_SESSAO_TV
        return super().get_expiration_time(app, session)


app.session_interface = _SessaoComTV()
# Quem está usando agora, para a aba "Usuários ativos" do painel do servidor (só na memória).
SESSOES = sessoes_ativas.Sessoes()
sessoes_ativas.instalar(app, SESSOES)


def conectar_erp():
    driver = os.environ.get('DB_DRIVER', '{ODBC Driver 17 for SQL Server}')
    server = os.environ.get('DB_SERVER', 'localhost')
    database = os.environ.get('DB_DATABASE', 'ERP')
    uid = os.environ.get('DB_USERNAME', 'sa')
    pwd = os.environ.get('DB_PASSWORD', '')
    conn_str = f"DRIVER={driver};SERVER={server};DATABASE={database};UID={uid};PWD={pwd}"
    return pyodbc.connect(conn_str, timeout=10, autocommit=False)


PROCESSADOR = Processador(DB, CFG, conectar_erp)


# ----------------------------------------------------------------------------------------------
# Autenticação
# ----------------------------------------------------------------------------------------------
def _marca_senha(usuario):
    # Muda quando a senha muda: a sessão aberta antes da troca deixa de valer.
    return hashlib.sha256(usuario['senha_hash'].encode()).hexdigest()[:16]


def usuario_atual():
    return session.get('usuario')


def _endereco_de_volta():
    """Caminho + query da tela pedida, para voltar a ela depois do login (o ?tv=1 da TV não se perde). O token da TV
    nunca vai junto (não fica no endereço do login, no histórico nem no Referer)."""
    resto = [(k, v) for k, v in request.args.items(multi=True) if k != 'token']
    return request.path + (f'?{urlencode(resto)}' if resto else '')


def _sem_login():
    """A resposta de quem não está logado: 401 nas APIs, a tela de login nas páginas."""
    if request.path.startswith('/api/'):
        return jsonify(erro='Sessão expirada, entre de novo.'), 401
    return redirect(url_for('login', proximo=_endereco_de_volta()))


def login_obrigatorio(funcao):
    @functools.wraps(funcao)
    def interno(*args, **kwargs):
        cadastro = DB.usuario(usuario_atual()) if usuario_atual() else None
        if usuario_atual() and not (cadastro and cadastro['ativo'] and session.get('marca') == _marca_senha(cadastro)):
            session.clear()  # desativado, removido ou com a senha trocada (pelo painel do servidor) sai na hora
        if not usuario_atual():
            return _sem_login()
        if request.method == 'POST' and request.headers.get('X-Requested-With') != 'pedidos-email':
            abort(403)  # CSRF: só o JavaScript da própria página manda este cabeçalho
        SESSOES.marcar(usuario_atual(), session.get('nome'))
        return funcao(*args, **kwargs)
    return interno


# ---- TV da parede: acesso por token fixo (MAPA_TV_TOKEN), só leitura, só o /mapa?tv=1 e as leituras que ele faz.
# /mapa?tv=1&token=... confere o token e abre uma "sessão de TV" (session['tv'], sem 'usuario'): o login_obrigatorio
# continua recusando essa sessão em todo o resto; só as rotas com @login_ou_tv a aceitam, e só em GET.
TOKEN_TV_MINIMO = 24  # token curto (ou ausente) = acesso por token desligado


def _token_tv():
    """O MAPA_TV_TOKEN, ou None se faltar ou for curto demais (aí tudo exige login, como antes)."""
    token = (os.environ.get('MAPA_TV_TOKEN') or '').strip()
    return token if len(token) >= TOKEN_TV_MINIMO else None


def _resumo(texto):
    return hashlib.sha256(texto.encode('utf-8')).digest()


def _marca_tv(token):
    # Vai no cookie no lugar do token: trocar ou apagar o MAPA_TV_TOKEN derruba as TVs já abertas.
    return hashlib.sha256(('tv:' + token).encode('utf-8')).hexdigest()[:32]


def sessao_de_tv():
    marca, token = session.get('tv'), _token_tv()
    return bool(marca and token and not usuario_atual() and hmac.compare_digest(str(marca), _marca_tv(token)))


def login_ou_tv(funcao):
    """As poucas rotas que a TV da parede usa: usuário logado (exatamente o login_obrigatorio) ou sessão de TV válida,
    só em GET. g.tv diz à rota que é a TV (resposta sem dados pessoais)."""
    protegida = login_obrigatorio(funcao)

    @functools.wraps(funcao)
    def interno(*args, **kwargs):
        g.tv = False
        if not usuario_atual() and request.method == 'GET' and sessao_de_tv():
            g.tv = True
            return funcao(*args, **kwargs)
        return protegida(*args, **kwargs)
    return interno


def _entrar_com_token_da_tv():
    """/mapa?...&token=...: token certo abre a sessão de TV; errado (ou acesso por token desligado) responde igual a
    quem não tem login, com o mesmo freio do login. Nos dois casos o token sai do endereço."""
    destino = url_for('tela_mapa', tv=1)
    if usuario_atual():  # quem já está logado neste navegador segue com o próprio login (o token nem é conferido)
        return redirect(destino)
    token = _token_tv()
    if token and hmac.compare_digest(_resumo(request.args.get('token') or ''), _resumo(token)):
        session.clear()
        session.permanent = True
        session['tv'] = _marca_tv(token)
        DB.auditar('TV', 'tv_entrou', detalhe={'ip': request.remote_addr})
        return redirect(destino)
    DB.auditar('TV', 'tv_token_recusado', detalhe={'ip': request.remote_addr})  # nunca o token tentado
    time.sleep(1)  # freia tentativa de token em sequência (igual à senha)
    return redirect(url_for('login', proximo=destino))


if _token_tv():
    log.info('Mapa: acesso da TV por token LIGADO (MAPA_TV_TOKEN)')
elif (os.environ.get('MAPA_TV_TOKEN') or '').strip():
    log.warning('Mapa: MAPA_TV_TOKEN com menos de %s caracteres: acesso da TV por token DESLIGADO', TOKEN_TV_MINIMO)


@app.route('/login', methods=['GET', 'POST'])
def login():
    erro = None
    if request.method == 'POST':
        login_digitado = (request.form.get('login') or '').strip().upper()
        usuario = DB.usuario(login_digitado)
        if usuario and usuario['ativo'] and check_password_hash(usuario['senha_hash'], request.form.get('senha') or ''):
            session.clear()
            session.permanent = True
            session['usuario'] = usuario['login']
            session['nome'] = usuario['nome'] or usuario['login']
            session['marca'] = _marca_senha(usuario)
            DB.auditar(usuario['login'], 'login')
            proximo = request.args.get('proximo') or '/'
            # tab/quebra de linha: o navegador as apaga do endereço ("/\t/x.com" vira "//x.com", outro site) e a quebra
            # de linha no cabeçalho Location dá erro 500
            seguro = (proximo.startswith('/') and not proximo.startswith('//') and '\\' not in proximo
                      and not any(ord(ch) < 32 or ord(ch) == 127 for ch in proximo))
            return redirect(proximo if seguro else '/')
        erro = 'Usuário ou senha incorretos.'
        DB.auditar(login_digitado, 'login_recusado')
        time.sleep(1)  # freia tentativa de senha em sequência
    return render_template('login.html', erro=erro)


@app.route('/sair')
def sair():
    SESSOES.sair(usuario_atual())
    session.clear()
    return redirect(url_for('login'))


def estatico(nome):
    """URL do arquivo de static/ com a data dele (?v=): o navegador baixa de novo quando o arquivo muda."""
    try:
        versao = int(os.path.getmtime(os.path.join(app.static_folder, nome)))
    except OSError:
        versao = 0
    return url_for('static', filename=nome, v=versao)


@app.context_processor
def _contexto_banco():
    return {'banco': BANCO, 'banco_teste': BANCO_TESTE and not SIMULACAO, 'estatico': estatico}


@app.after_request
def cabecalhos_seguranca(resposta):
    _invalidar_cache_do_mapa()
    resposta.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resposta.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    resposta.headers.setdefault('Referrer-Policy', 'same-origin')
    return _comprimir(resposta)


def _invalidar_cache_do_mapa():
    """Qualquer gravação (POST da carga, do e-mail, upload, "Usar"/Desfazer no mapa ou no Encaixe...) descarta as cargas
    guardadas do mapa: a próxima leitura já vem com a placa nova. Gravar é raro (clique de gente); reler sai barato.
    Só quem tem login grava (a sessão de TV e quem está sem login não descartam nada). A leitura de um e-mail em
    segundo plano (Gmail, upload) descarta de novo quando termina (PROCESSADOR.depois_de_processar)."""
    if request.method not in ('GET', 'HEAD', 'OPTIONS') and request.endpoint != 'login' and usuario_atual():
        CACHE_COLETAS.invalidar()


def _comprimir(resposta):
    """gzip no HTML/JSON maiores (a tela de um e-mail com 15 cargas passa de 200 KB; comprimida, ~25 KB)."""
    if (resposta.status_code != 200 or resposta.direct_passthrough or 'Content-Encoding' in resposta.headers
            or resposta.mimetype not in ('text/html', 'application/json')
            or 'gzip' not in (request.headers.get('Accept-Encoding') or '')):
        return resposta
    dados = resposta.get_data()
    if len(dados) < 4096:
        return resposta
    resposta.set_data(gzip.compress(dados, compresslevel=6))
    resposta.headers['Content-Encoding'] = 'gzip'
    resposta.headers['Vary'] = 'Accept-Encoding'
    return resposta


# ----------------------------------------------------------------------------------------------
# Telas
# ----------------------------------------------------------------------------------------------
def _nome_remetente(remetente_id):
    cfg = remetente_por_id(CFG, remetente_id)
    return cfg['nome'] if cfg else None


def _chips_mensagem(m, situacoes):
    """Situação de um e-mail na fila, com o mesmo vocabulário da tela da mensagem."""
    if m['status'] == 'nova':
        return [('cinza', 'Lendo o e-mail…')]
    if m['status'] == 'erro':
        return [('vermelho', 'Erro na leitura')]
    if m['status'] in ('ignorada', 'resposta'):
        return [('cinza', m['motivo'] or 'Ignorada')]
    if m['status'] == 'descartada':
        return [('cinza', 'Não é programação')]
    chips = []
    prontas = situacoes.count('pronta')
    conferir = situacoes.count('conferir') + situacoes.count('falta')
    duplicadas = situacoes.count('duplicada')
    if prontas:
        chips.append(('verde', f'{prontas} pronta{"s" if prontas != 1 else ""}'))
    if conferir:
        chips.append(('amarelo', f'{conferir} conferir'))
    if duplicadas:
        chips.append(('vermelho', f'{duplicadas} ref. já existe'))
    if not chips and not m['cadastradas']:  # cadastradas: o código da PC já aparece ao lado
        chips.append(('cinza', 'Descartada' if m['descartadas'] else 'Sem cargas'))
    return chips


def _e_pickup(cod_frota):
    """Tipo de veículo (COD_FROTA) de pickup: carga de pickup fica fora do Encaixe e do mapa."""
    return str(cod_frota or '').isdigit() and int(cod_frota) in sugestao.PICKUPS


def _linha_fila(m, pendentes):
    situacoes = [tela.situacao({'status': 'pendente', 'proposta': p}) for p in pendentes.get(m['id'], [])]
    return {
        'id': m['id'], 'abas': _abas_mensagem(m, situacoes), 'recebido_em': m['recebido_em'],
        'assunto': m['assunto'] or '(sem assunto)',
        'cliente': _nome_remetente(m['remetente_id']) or m['remetente_nome'] or m['remetente'] or '',
        'chips': [{'classe': c, 'texto': t} for c, t in _chips_mensagem(m, situacoes)],
        'pcs': m['pcs'],
        # cargas pendentes do e-mail que o mapa mostra (fora pickup): o link "Ver no mapa" da linha
        'mapa': [p['_carga_id'] for p in pendentes.get(m['id'], [])
                 if p.get('_carga_id') and not _e_pickup((p.get('cod_frota') or {}).get('valor'))],
    }


def _dados_fila(periodo):
    mensagens = DB.fila(periodo['de'], periodo['ate'])
    no_periodo = {m['id'] for m in mensagens}
    # Quadros e abas contam o mesmo período da lista; o que ficou pendente fora dele vira um aviso.
    pendentes = {k: v for k, v in DB.propostas_pendentes().items() if k in no_periodo}
    resumo = DB.resumo_hoje()
    todas = [tela.situacao({'status': 'pendente', 'proposta': p}) for ps in pendentes.values() for p in ps]
    # Mesma conta nos quadros do topo e nas abas: cargas, não e-mails.
    resumo['prontas'] = todas.count('pronta')
    resumo['conferir'] = todas.count('conferir') + todas.count('falta')
    resumo['repetidas'] = todas.count('duplicada')
    saida = [_linha_fila(m, pendentes) for m in mensagens]
    # A aba Concluídas é por carga (/api/concluidas); aqui vão só o número e o que muda a versão.
    saida = [x for x in saida if x['abas'] != ['concluidas']]
    # Aba Conferir com 0 cargas pode ter e-mails (lendo / erro na leitura): a aba mostra os e-mails.
    resumo['conferir_msgs'] = sum('conferir' in x['abas'] for x in saida)
    fora = DB.pendentes_fora_do_periodo(periodo['de'], periodo['ate'])
    resumo['fora_periodo'] = fora['n']
    resumo['fora_link'] = (f"de={min(fora['desde'], periodo['de'])}&ate={max(fora['ate'], periodo['ate'])}"
                           if fora['n'] else '')
    concluidas = DB.totais_concluidas(periodo['de'], periodo['ate'])
    resumo['concluidas'] = concluidas['cadastradas'] + concluidas['descartadas']
    resumo['concluidas_ultima'] = concluidas['ultima']
    versao = str(hash((tuple(sorted(resumo.items())),
                       tuple((x['id'], tuple(x['abas']), str(x['chips']), tuple(x['pcs']), tuple(x['mapa'])) for x in saida))))
    return {'resumo': resumo, 'mensagens': saida, 'versao': versao}


# Abas da fila, na ordem da tela. Um e-mail com cargas em situações diferentes aparece em cada aba
# correspondente (ex.: uma carga pronta e outra para conferir).
ABAS_FILA = [('conferir', 'Conferir'), ('repetidas', 'Ref. já existe'), ('prontas', 'Prontas'),
             ('concluidas', 'Concluídas'), ('ignoradas', 'Ignoradas')]


def _abas_mensagem(m, situacoes):
    if m['status'] in ('ignorada', 'resposta', 'descartada'):  # descartada = "Não é programação"
        return ['ignoradas']
    abas = []
    if m['status'] in ('erro', 'nova') or 'conferir' in situacoes or 'falta' in situacoes:
        abas.append('conferir')
    if 'duplicada' in situacoes:
        abas.append('repetidas')
    if 'pronta' in situacoes:
        abas.append('prontas')
    return abas or ['concluidas']


@app.route('/')
@login_obrigatorio
def fila():
    periodo = tela.periodo_fila(request.args)
    dados = _dados_fila(periodo)
    grupos = {a: [m for m in dados['mensagens'] if a in m['abas']] for a, _ in ABAS_FILA}
    return render_template(
        'fila.html', abas=ABAS_FILA, grupos=grupos, resumo=dados['resumo'], versao=dados['versao'],
        remetentes=CFG['remetentes'], periodo=periodo, periodos=tela.PERIODOS_FILA,
        gmail={'ligado': captura_gmail.configurada(), 'ultima': DB.estado('gmail:ultima_leitura'),
               'erro': DB.estado('gmail:ultimo_erro')},
        simulacao=SIMULACAO, usuario=session.get('nome'))


@app.get('/api/concluidas')
@login_obrigatorio
def api_concluidas():
    """Aba Concluídas: uma linha por carga cadastrada/descartada no período (pela data do cadastro)."""
    periodo = tela.periodo_fila(request.args)
    try:
        limite = min(max(int(request.args.get('limite') or 500), 1), 3000)
    except ValueError:
        limite = 500
    total = DB.totais_concluidas(periodo['de'], periodo['ate'])
    clientes = {}

    def cliente(c):
        chave = c['remetente_id']
        if chave not in clientes:
            clientes[chave] = _nome_remetente(chave) or c['remetente_nome'] or c['remetente'] or ''
        return clientes[chave]
    itens = [tela.linha_concluida(c, cliente(c)) for c in DB.concluidas(periodo['de'], periodo['ate'], limite)]
    return jsonify(itens=itens, total=total, limite=limite, de=periodo['de'], ate=periodo['ate'],
                   mais=total['cadastradas'] + total['descartadas'] > len(itens))


DIAS_RECENTES = 3  # painel lateral "PCs/PVs recentes"


@app.get('/api/recentes')
@login_obrigatorio
def api_recentes():
    """Painel lateral: PCs/PVs gravadas pelo sistema nos últimos dias (as minhas ou de todos), para copiar."""
    todos = request.args.get('todos') == '1'
    desde = (datetime.now() - timedelta(days=DIAS_RECENTES - 1)).strftime('%Y-%m-%d')
    clientes = {}

    def cliente(c):
        if c['remetente_id'] not in clientes:
            clientes[c['remetente_id']] = _nome_remetente(c['remetente_id']) or c['remetente_nome'] or c['remetente'] or ''
        return clientes[c['remetente_id']]
    itens = [{**tela.linha_concluida(c, cliente(c)), 'pv': c.get('codigo_pv'), 'pv_usuario': c.get('pv_usuario') or '',
              'cadastrado_em': (c.get('cadastrado_em') or '')[:16], 'pv_em': (c.get('pv_em') or '')[:16]}
             for c in DB.recentes(desde, None if todos else usuario_atual())]
    return jsonify(itens=itens, todos=todos, dias=DIAS_RECENTES)


@app.get('/api/buscar-emails')
@login_obrigatorio
def api_buscar_emails():
    """Barra de busca da fila: todo o histórico, sem o filtro de período."""
    texto = (request.args.get('q') or '').strip()[:100]
    if len(texto) < 2:
        return jsonify(mensagens=[], limite=False)
    mensagens = DB.buscar_mensagens(texto, limite=51)
    pendentes = DB.propostas_pendentes()
    return jsonify(mensagens=[_linha_fila(m, pendentes) for m in mensagens[:50]], limite=len(mensagens) > 50)


@app.get('/api/fila')
@login_obrigatorio
def api_fila():
    """JSON pequeno para a fila se atualizar sem recarregar a página."""
    dados = _dados_fila(tela.periodo_fila(request.args))
    ultima = DB.estado('gmail:ultima_leitura')  # fora da versão: muda a cada leitura sem mudar a fila
    if request.args.get('versao') == dados['versao']:
        return jsonify(versao=dados['versao'], igual=True, gmail_ultima=ultima)
    return jsonify({**dados, 'gmail_ultima': ultima})


def _visoes(mensagem):
    cargas = DB.cargas(mensagem['id'])
    # PC que saiu de outra carga deste e-mail não é "ref. já existe" (a Delta repete a solicitação nas coletas)
    deste_email = {int(c['codigo_prc']) for c in cargas if c['status'] == 'cadastrada' and c.get('codigo_prc')}
    visoes = [tela.visao(_sem_irmas(c, deste_email), mensagem['extrator']) for c in cargas]
    return cargas, visoes


def _sem_irmas(carga, deste_email):
    duplicadas = carga['proposta'].get('duplicadas') or []
    if carga['status'] != 'pendente' or not any(int(d['CODIGO']) in deste_email for d in duplicadas):
        return carga
    return {**carga, 'proposta': {**carga['proposta'],
                                  'duplicadas': [d for d in duplicadas if int(d['CODIGO']) not in deste_email]}}


@app.route('/mensagem/<int:mensagem_id>')
@login_obrigatorio
def mensagem(mensagem_id):
    # Tudo vem da proposta salva no banco local: abrir a tela não consulta o ERP.
    dados = DB.mensagem(mensagem_id)
    if not dados:
        abort(404)
    dados['cliente'] = _nome_remetente(dados['remetente_id']) or dados['remetente_nome'] or dados['remetente']
    cargas, visoes = _visoes(dados)
    primeira = next((v for v in visoes if v['abrir']), None)
    for v in visoes:  # abre só a primeira que pede decisão; as outras mostram o "por quê" na linha
        v['abrir'] = v is primeira
    anexos = {a['nome']: a['id'] for a in dados['anexos']}
    documentos = [{'n': c['ordem'], 'cor': v['cor'], 'carga': v, 'anexo_id': anexos.get(d.get('anexo')),
                   'anexo': d.get('anexo'), 'campos': d.get('campos') or []}
                  for c, v in zip(cargas, visoes) if (d := (c.get('extraido') or {}).get('documento'))]
    # Bloco "Veículo (PV)" de cada carga pendente: os mesmos campos da tela Veículos (sem consultar o ERP).
    veiculos = {c['id']: tela.linha_veiculo({**c, 'extrator': dados['extrator'], 'total_mensagem': len(cargas)}, dados['cliente'])
                for c in cargas if c['status'] == 'pendente'}
    descarte = DB.ultima_auditoria(mensagem_id, 'descartou_mensagem') if dados['status'] == 'descartada' else None
    return render_template('mensagem.html', m=dados, visoes=visoes, contadores=tela.contadores(visoes), descarte=descarte,
                           segmentos=tela.segmentar(dados, cargas, visoes), documentos=documentos,
                           remetentes=CFG['remetentes'], tipo_operacao=CFG.get('tipo_operacao', {}).get('valores', []),
                           veiculos=veiculos, volta_veiculos=request.args.get('volta') == 'veiculos',
                           simulacao=SIMULACAO, usuario=session.get('nome'))


@app.get('/api/mensagem/<int:mensagem_id>/contadores')
@login_obrigatorio
def api_contadores(mensagem_id):
    dados = DB.mensagem(mensagem_id)
    if not dados:
        abort(404)
    _, visoes = _visoes(dados)
    return jsonify(status=dados['status'], contadores=tela.contadores(visoes))


_FROTAS = []
_TRAVA_FROTAS = threading.Lock()


def _frotas():
    """Tipos de veículo (TIPOS_FROTA) — lista pequena, consultada só quando alguém vai trocar o veículo."""
    with _TRAVA_FROTAS:
        if not _FROTAS:
            conn = conectar_erp()
            try:
                _FROTAS.extend(depara.listar_frotas(conn))
            finally:
                conn.close()
    return _FROTAS


@app.get('/api/frotas')
@login_obrigatorio
def api_frotas():
    try:
        return jsonify(_frotas())
    except pyodbc.Error:
        log.exception('Não consegui ler a TIPOS_FROTA')
        return jsonify(erro='Não consegui ler a lista de veículos do ERP.'), 503


@app.route('/anexo/<int:anexo_id>')
@login_obrigatorio
def anexo(anexo_id):
    dados = DB.anexo(anexo_id)
    if not dados or dados['mime'] not in entrada.MIMES_ANEXO:
        abort(404)
    if dados['mime'] in entrada.MIMES_PLANILHA:  # planilha: só download
        nome = ''.join(ch for ch in (dados['nome'] or 'planilha.xlsx') if ch.isalnum() or ch in ' ._-')[:120] or 'planilha.xlsx'
        return Response(dados['conteudo'], mimetype=dados['mime'],
                        headers={'Content-Disposition': f'attachment; filename="{nome}"'})
    nome = ''.join(ch for ch in (dados['nome'] or 'anexo.pdf') if ch.isalnum() or ch in ' ._-')[:120] or 'anexo.pdf'
    # Só PDF guardado na chegada, como application/pdf + nosniff. Sem CSP sandbox: com ela o
    # Chrome/Edge bloqueia o visualizador de PDF.
    return Response(dados['conteudo'], mimetype='application/pdf', headers={
        'Content-Disposition': f'inline; filename="{nome}"'})


# ----------------------------------------------------------------------------------------------
# API da tela
# ----------------------------------------------------------------------------------------------
def _carga_pendente(carga_id):
    carga = DB.carga(carga_id)
    if not carga:
        abort(404)
    if carga['status'] != 'pendente':
        return carga, (jsonify(erro=f'Esta carga já está {carga["status"]}.'), 409)
    return carga, None


_CAMPOS_SUGESTAO = {'cod_tomador', 'cod_remetente', 'cod_linha', 'cod_frota', 'terminal_coleta', 'terminal_entrega'}
_CAMPOS_TEXTO = {'coleta_data', 'coleta_hora', 'entrega_data', 'entrega_hora', 'observacoes'}
_CAMPOS_ITEM_SUGESTAO = {'cod_destinatario', 'cod_produto'}
_CAMPOS_ITEM_TEXTO = {'especie_volume', 'qtd_volumes', 'peso_bruto', 'ref_pedido'}


def _sugestao_editada(atual, enviada):
    """Só um valor diferente do sugerido conta como escolha do operador; o mesmo valor mantém a confiança."""
    enviada = enviada or {}
    valor = enviada.get('valor')
    if valor == atual.get('valor') or (valor is not None and str(valor) == str(atual.get('valor'))):
        return atual
    return {**atual, 'valor': valor, 'rotulo': enviada.get('rotulo') or '',
            'confianca': 'alta' if valor not in (None, '') else 'baixa',
            'origem': 'escolhido na tela' if valor not in (None, '') else 'apagado na tela'}


def _aplicar_edicao(proposta, edicao):
    """Aplica só os campos conhecidos (o resto do JSON enviado é ignorado)."""
    for chave in _CAMPOS_SUGESTAO & set(edicao):
        proposta[chave] = _sugestao_editada(proposta.get(chave) or {}, edicao[chave])
        if chave in ('terminal_coleta', 'terminal_entrega'):  # escolheu um terminal ou "sem terminal": está decidido
            proposta[chave] = {**proposta[chave], 'pendente': False}
    tipo_operacao_antes = proposta.get('tipo_operacao') or depara.vazio()
    if 'tipo_operacao' in edicao:
        enviado = edicao['tipo_operacao'] or {}
        valor = programacao.tipo_operacao_valido(enviado.get('valor'), CFG.get('tipo_operacao'))
        proposta['tipo_operacao'] = _sugestao_editada(tipo_operacao_antes, {'valor': valor, 'rotulo': valor or ''})
    for chave in _CAMPOS_TEXTO & set(edicao):
        proposta[chave] = (str(edicao[chave]).strip() or None) if edicao[chave] is not None else None
    for indice, item_edicao in enumerate(edicao.get('itens') or []):
        if indice >= len(proposta['itens']):
            break
        item = proposta['itens'][indice]
        for chave in _CAMPOS_ITEM_SUGESTAO & set(item_edicao):
            item[chave] = _sugestao_editada(item.get(chave, {}), item_edicao[chave])
        for chave in _CAMPOS_ITEM_TEXTO & set(item_edicao):
            valor = item_edicao[chave]
            if chave in ('qtd_volumes', 'peso_bruto'):
                try:
                    valor = float(str(valor).replace(',', '.')) if valor not in (None, '') else None
                except ValueError:
                    valor = None
                if chave == 'qtd_volumes' and valor is not None:
                    valor = int(valor)
            item[chave] = valor if valor not in ('',) else None
    # Sugestão automática (não mexida pelo operador) acompanha a troca de produto/remetente.
    # Mesmo valor sugerido de novo: fica o que já estava (inclusive a confirmação do operador).
    if proposta.get('tipo_operacao') is tipo_operacao_antes and tipo_operacao_antes.get('origem') not in ('escolhido na tela', 'apagado na tela'):
        nova = programacao.sugerir_tipo_operacao(proposta, CFG.get('tipo_operacao'))
        if nova.get('valor') != tipo_operacao_antes.get('valor'):
            proposta['tipo_operacao'] = nova
    return proposta


def _quem(proposta):
    """(tomador, remetente, terminal de coleta): o que, trocado na tela, refaz linha e terminal."""
    return (str(programacao.tomador(proposta).get('valor')), str(proposta['cod_remetente'].get('valor')),
            str((proposta.get('terminal_coleta') or {}).get('valor') or ''))


def _escolhido_na_tela(sugestao):
    return (sugestao or {}).get('origem') in ('escolhido na tela', 'apagado na tela')


def _recalcular_dependentes(carga, antes, proposta):
    """Troca de tomador, remetente ou terminal de coleta na tela: refaz o que depende deles e o operador
    ainda não escolheu.

    Remetente que acompanhava o tomador acompanha a troca; o terminal de coleta some quando o remetente é um
    fornecedor e volta a ser procurado quando o remetente é o próprio cliente (o local de coleta do e-mail
    vira o terminal); a linha sai de novo (do terminal, se houver, senão do remetente, para o destinatário);
    a referência repetida é do tomador.
    """
    tom_antes, rem_antes, _ = antes
    cod_tomador, cod_remetente, _ = _quem(proposta)
    if _quem(proposta) == antes:
        return proposta
    if cod_tomador != tom_antes and cod_remetente == rem_antes == tom_antes and not _escolhido_na_tela(proposta['cod_remetente']):
        proposta['cod_remetente'] = {**programacao.tomador(proposta)}
        cod_remetente = cod_tomador
    extraido = carga.get('extraido') or {}
    mensagem = DB.mensagem(carga['mensagem_id']) or {}
    cfg = remetente_por_id(CFG, mensagem.get('remetente_id')) or {}
    conn = conectar_erp()
    try:
        r = Resolvedor(conn, aprendido=DB.depara, veiculos=CFG.get('veiculos'))
        tem_rem = proposta['cod_remetente'].get('valor') not in (None, '')
        if (cod_tomador, cod_remetente) != (tom_antes, rem_antes) and not _escolhido_na_tela(proposta.get('terminal_coleta')):
            if tem_rem and cod_remetente != cod_tomador:
                proposta['terminal_coleta'] = depara.vazio('coleta no remetente (fornecedor)')
            elif tem_rem:
                local, terminal = r.local_de_coleta(programacao.tomador(proposta), cfg, extraido)
                if (not (terminal.get('valor') or terminal.get('pendente')) and local.get('valor') and str(local['valor']) != cod_tomador
                        and not local.get('tambem_tomador')):  # a unidade da regra (Beta Embu) não é terminal
                    terminal = {**local, 'confianca': 'media'}  # o operador diz que a carga é do cliente
                elif not (terminal.get('valor') or local.get('valor')) and extraido.get('coleta_nome'):
                    terminal = {**depara.vazio(f'"{extraido["coleta_nome"]}": escolha o terminal ou deixe sem',
                                               local.get('candidatos')), 'pendente': True}
                proposta['terminal_coleta'] = terminal
        if not _escolhido_na_tela(proposta.get('cod_linha')):
            primeiro = (extraido.get('itens') or [{}])[0]
            cod_destinatario = proposta['itens'][0]['cod_destinatario'].get('valor') if proposta['itens'] else None
            proposta['cod_linha'] = (r.linha(int(cod_remetente), cod_destinatario, primeiro.get('entrega_cidade'), programacao.tomador(proposta).get('valor'),
                                          terminal_coleta=(proposta.get('terminal_coleta') or {}).get('valor'))
                                  if tem_rem else depara.vazio('escolha o remetente primeiro'))
        if cod_tomador != tom_antes:
            proposta['duplicadas'] = programacao.verificar_duplicadas(proposta, r)
            proposta['parecidas'] = [] if proposta['duplicadas'] else programacao.verificar_parecidas(proposta, r)
    finally:
        conn.close()
    return proposta


def _tomador_de_proposta_antiga(carga):
    """Proposta de antes do tomador: ele era o remetente, a não ser que o operador já tenha posto um
    fornecedor no remetente; aí vale a unidade do cliente que recebe (ou o operador escolhe)."""
    p = carga['proposta']
    cfg = remetente_por_id(CFG, (DB.mensagem(carga['mensagem_id']) or {}).get('remetente_id')) or {}
    unidades = {int(u) for u in cfg.get('cod_remetentes') or []}
    valor = p['cod_remetente'].get('valor')
    if not unidades or valor in (None, '') or int(valor) in unidades:
        return {**p['cod_remetente']}
    destino = p['itens'][0]['cod_destinatario'] if p['itens'] else {}
    if destino.get('valor') and int(destino['valor']) in unidades:
        return {**destino, 'confianca': 'alta', 'origem': 'unidade do cliente que recebe'}
    return depara.vazio('escolha a unidade do cliente (tomador)', [{'valor': u, 'rotulo': str(u)} for u in sorted(unidades)])


def _editar(carga, corpo):
    """Aplica a edição da tela e refaz o que depende do tomador/remetente. ValueError: edição inválida."""
    if 'cod_tomador' not in carga['proposta']:
        carga['proposta']['cod_tomador'] = _tomador_de_proposta_antiga(carga)
    antes = _quem(carga['proposta'])
    proposta = _aplicar_edicao(carga['proposta'], corpo)
    try:
        return _recalcular_dependentes(carga, antes, proposta), None
    except pyodbc.Error:
        log.exception('Falha ao refazer linha/terminal da carga %s', carga['id'])
        return proposta, 'Não consegui consultar o ERP para refazer a linha e o terminal: confira os dois.'


@app.post('/api/carga/<int:carga_id>')
@login_obrigatorio
def salvar_carga(carga_id):
    carga, erro = _carga_pendente(carga_id)
    if erro:
        return erro
    try:
        proposta, aviso = _editar(carga, request.get_json(force=True) or {})
    except ValueError as erro_valor:
        return jsonify(erro=str(erro_valor)), 422
    DB.atualizar_carga(carga_id, proposta=proposta)
    return _resposta_carga(carga_id, **({'aviso': aviso} if aviso else {}))


def _resposta_carga(carga_id, **extra):
    """A carga como a tela mostra (mesma estrutura do template) + os contadores do e-mail."""
    carga = DB.carga(carga_id)
    mensagem_atual = DB.mensagem(carga['mensagem_id'])
    _, visoes = _visoes(mensagem_atual)
    visao = next(v for v in visoes if v['id'] == carga_id)
    return jsonify(ok=True, carga=visao, contadores=tela.contadores(visoes), status_mensagem=mensagem_atual['status'], **extra)


@app.post('/api/carga/<int:carga_id>/confirmar')
@login_obrigatorio
def confirmar(carga_id):
    """Operador conferiu a sugestão e manteve o valor (selo "confirmar" ou atalho C)."""
    carga, erro = _carga_pendente(carga_id)
    if erro:
        return erro
    campos = (request.get_json(silent=True) or {}).get('campos')
    if campos != 'todos' and not (isinstance(campos, list) and all(isinstance(c, str) for c in campos)):
        return jsonify(erro='Campos inválidos.'), 422
    mudou = programacao.confirmar(carga['proposta'], campos)
    if mudou:
        DB.atualizar_carga(carga_id, proposta=carga['proposta'])
        DB.auditar(usuario_atual(), 'confirmou', carga['mensagem_id'], carga_id, ', '.join(mudou))
    return _resposta_carga(carga_id)


@app.post('/api/mensagem/<int:mensagem_id>/confirmar-tipo-operacao')
@login_obrigatorio
def confirmar_tipo_operacao(mensagem_id):
    """Botão do topo: confirma o TIPO_OPERACAO sugerido pela regra em todas as cargas pendentes com aquele valor."""
    dados = DB.mensagem(mensagem_id)
    if not dados:
        abort(404)
    valor = (request.get_json(silent=True) or {}).get('valor')
    confirmadas = []
    for carga in DB.cargas(mensagem_id):
        if carga['status'] == 'pendente' and (carga['proposta'].get('tipo_operacao') or {}).get('valor') == valor:
            if programacao.confirmar(carga['proposta'], ['tipo_operacao']):
                DB.atualizar_carga(carga['id'], proposta=carga['proposta'])
                confirmadas.append(carga['id'])
    DB.auditar(usuario_atual(), 'confirmou_tipo_operacao', mensagem_id, detalhe=f'{valor}: {len(confirmadas)} cargas')
    _, visoes = _visoes(dados)
    return jsonify(ok=True, cargas=[v for v in visoes if v['id'] in confirmadas], contadores=tela.contadores(visoes))


def _aprender(proposta, extraido, usuario):
    """Guarda as escolhas confirmadas para o próximo e-mail igual sair sozinho (no tomador: o cliente)."""
    cod_tomador, cod_remetente = programacao.tomador(proposta)['valor'], proposta['cod_remetente']['valor']
    # Unidade que usa o histórico da principal (Beta Embu -> Beta SBC): o de-para fica na principal,
    # onde a próxima leitura procura (ela começa pelo tomador do e-mail).
    principal = Resolvedor.tomador_do_historico(cod_tomador)
    for item, item_email in zip(proposta['itens'], extraido.get('itens') or []):
        if item['cod_destinatario'].get('valor') and item_email.get('destinatario_nome'):
            chave = f"{depara.normalizar(item_email['destinatario_nome'])}|{depara.normalizar(item_email.get('destinatario_cidade'))}"
            DB.aprender('destinatario', principal, chave, item['cod_destinatario']['valor'], usuario)
        if item['cod_produto'].get('valor'):
            if item_email.get('material_codigo'):
                DB.aprender('produto', principal, f"COD:{item_email['material_codigo']}", item['cod_produto']['valor'], usuario)
            elif item_email.get('material_descricao'):
                DB.aprender('produto', principal, f"DESC:{depara.normalizar(item_email['material_descricao'])}",
                            item['cod_produto']['valor'], usuario)
    if proposta['cod_linha'].get('valor') and proposta['itens'] and proposta['itens'][0]['cod_destinatario'].get('valor'):
        dono, chave = Resolvedor.chave_linha(cod_remetente, proposta['itens'][0]['cod_destinatario']['valor'], cod_tomador,
                                             (proposta.get('terminal_coleta') or {}).get('valor'))
        DB.aprender('linha', dono, chave, proposta['cod_linha']['valor'], usuario)
    # Local de coleta do e-mail: quem é o remetente (o cliente ou o fornecedor) e o terminal (ou "sem").
    coleta = extraido.get('coleta_nome')
    if coleta:
        chave = f"{depara.normalizar(coleta)}|{depara.normalizar(extraido.get('coleta_cidade'))}"
        # remetente = o próprio tomador é guardado como "o cliente" (a principal), não como fornecedor
        DB.aprender('remetente', principal, chave, principal if str(cod_remetente) == str(cod_tomador) else cod_remetente, usuario)
        if proposta.get('terminal_coleta') is not None:
            DB.aprender('terminal_coleta', principal, chave, str((proposta.get('terminal_coleta') or {}).get('valor') or ''), usuario)
    nome_entrega, cidade_entrega, _ = programacao.terminal_de_entrega(extraido)
    if nome_entrega and proposta.get('terminal_entrega') is not None:
        DB.aprender('terminal_entrega', cod_tomador, f'{depara.normalizar(nome_entrega)}|{depara.normalizar(cidade_entrega)}',
                    str((proposta.get('terminal_entrega') or {}).get('valor') or ''), usuario)


@app.post('/api/carga/<int:carga_id>/cadastrar')
@login_obrigatorio
def cadastrar(carga_id):
    carga, erro = _carga_pendente(carga_id)
    if erro:
        return erro
    corpo = request.get_json(force=True) or {}
    try:
        proposta, aviso = _editar(carga, corpo)
        aceitas = {int(c) for c in corpo.get('aceitar_duplicadas') or []}
    except (TypeError, ValueError) as erro_valor:
        return jsonify(erro=str(erro_valor)), 422
    DB.atualizar_carga(carga_id, proposta=proposta)
    if aviso:
        return jsonify(erro=aviso), 503
    # Referência repetida não bloqueia (documento antigo pode repetir), mas o operador precisa ter
    # visto e aceitado cada PC que já tem essa referência. As PCs que saíram de outras cargas deste
    # mesmo e-mail não contam: a Delta repete a solicitação em todas as coletas da planilha.
    irmas = _pcs_do_mesmo_email(carga)
    nao_vistas = [d['CODIGO'] for d in proposta.get('duplicadas') or [] if int(d['CODIGO']) not in aceitas | irmas]
    if nao_vistas:
        return jsonify(erro='A referência já existe no ERP (PC ' + ', '.join(map(str, nao_vistas)) +
                            '). Confira e marque "é outra carga" para cadastrar mesmo assim.', duplicadas=nao_vistas), 409
    faltas = programacao.pendencias(proposta)
    if faltas:
        return jsonify(erro='Falta preencher: ' + ', '.join(faltas), pendencias=faltas), 422
    usuario = usuario_atual()
    # Conecta antes de reservar: com o ERP fora do ar, a carga nem chega a ficar "Gravando…".
    conn, erro = _conectar_ou_503()
    if erro:
        return erro
    if not SIMULACAO and not DB.reservar_carga(carga_id, usuario):
        _fechar(conn)
        return jsonify(erro='Outra pessoa está cadastrando esta carga agora. Atualize a página.'), 409
    codigo = cod_pv = None
    try:
        resolvedor = Resolvedor(conn, aprendido=DB.depara, veiculos=CFG.get('veiculos'))
        # Com placa, a PV vai junto: confere de novo no ERP e, se algo impede, não grava nada.
        veiculo = _veiculo_conferido(conn, carga) if (proposta.get('veiculo') or {}).get('placa') else None
        if veiculo:
            proposta['veiculo'] = veiculo
        if SIMULACAO:
            duplicadas = programacao.verificar_duplicadas(proposta, resolvedor)
            prc, iprs = programacao.linhas_para_gravar(proposta, resolvedor, usuario, veiculo=veiculo)
            extra = {}
            if veiculo:
                lpr, ilps = programacao.linhas_pv({**prc, 'CODIGO': '(número da PC)'},
                                                  [{**i, 'ID_ITEM_PC': '(próximo)'} for i in iprs], veiculo, usuario,
                                                  prc['INCLUIDO_EM'])
                extra = {'PROGRAMACAO_VEICULO': _para_json(lpr), 'ITEM_PROG_VEICULO': [_para_json({k: v for k, v in i.items() if k != '_ID_ITEM_PC'}) for i in ilps]}
            DB.auditar(usuario, 'simulou', carga['mensagem_id'], carga_id, {'PROGRAMACAO_CARGA': prc, 'ITEM_PROG_CARGA': iprs, **extra})
            return _resposta_carga(
                carga_id, simulacao=True, duplicadas=[d for d in duplicadas if int(d['CODIGO']) not in aceitas | irmas],
                PROGRAMACAO_CARGA=_para_json(prc), ITEM_PROG_CARGA=[_para_json(i) for i in iprs], **extra)
        codigo, cod_pv = programacao.gravar(conn, proposta, resolvedor, usuario, aceitas | irmas, veiculo=veiculo)
    except ValueError as erro_validacao:
        return jsonify(erro=str(erro_validacao)), 409
    except Exception as erro_banco:
        log.exception('Falha ao cadastrar a carga %s', carga_id)
        DB.auditar(usuario, 'erro_cadastro', carga['mensagem_id'], carga_id, str(erro_banco)[:500])
        return jsonify(erro=f'O ERP recusou a gravação: {erro_banco}'), 500
    finally:
        if not SIMULACAO and codigo is None:
            DB.atualizar_carga(carga_id, status='pendente')  # não gravou: libera a reserva
        _fechar(conn)
    programacao.confirmar_tudo(proposta)
    agora_iso = datetime.now().isoformat(timespec='seconds')
    DB.atualizar_carga(carga_id, proposta=proposta, status='cadastrada', codigo_prc=codigo, usuario=usuario,
                       cadastrado_em=agora_iso, **({'codigo_pv': cod_pv, 'pv_usuario': usuario, 'pv_em': agora_iso} if cod_pv else {}))
    _aprender(proposta, carga['extraido'], usuario)
    DB.auditar(usuario, 'cadastrou', carga['mensagem_id'], carga_id,
               {'codigo': codigo, 'codigo_pv': cod_pv, 'proposta': proposta, 'aceitou_ref_repetida': sorted(aceitas)})
    DB.fechar_mensagem_se_concluida(carga['mensagem_id'])
    return _resposta_carga(carga_id, codigo=codigo, codigo_pv=cod_pv,
                           whatsapp=bool(cod_pv and (proposta.get('veiculo') or {}).get('whatsapp')))


def _pcs_do_mesmo_email(carga):
    """CODIGOs das PCs cadastradas por aqui a partir das outras cargas do mesmo e-mail."""
    return {int(c['codigo_prc']) for c in DB.cargas(carga['mensagem_id'])
            if c['id'] != carga['id'] and c['status'] == 'cadastrada' and c.get('codigo_prc')}


def _para_json(linha):
    return {k: (v.isoformat(sep=' ', timespec='minutes') if isinstance(v, datetime) else v) for k, v in linha.items()}


# ----------------------------------------------------------------------------------------------
# Veículo (placa, motorista, saída) e PV
# ----------------------------------------------------------------------------------------------
_TRAVA_PV = threading.Lock()  # um "Gerar PV"/"Enviar WhatsApp" por vez (o ERP ainda confere tudo na transação)


def _escolha(veiculo):
    """Campos que o operador escolheu (o resto do veículo guardado é resultado da conferência)."""
    return {k: veiculo.get(k) for k in ('placa', 'placa_carreta', 'cod_motorista', 'saida_data', 'saida_hora', 'whatsapp', 'motorista_fixo')}


def _contexto(conn, carga, pv_situacao=None):
    p = carga['proposta']
    coleta_data, coleta_hora = p.get('coleta_data'), p.get('coleta_hora')
    if carga.get('codigo_prc'):  # PC já gravada: vale a coleta como está agora no ERP
        data, hora, hora_do_cadastro = vei.coleta_da_pc(conn, carga['codigo_prc'])
        # Mesma hora da inclusão: só é hora de verdade se a proposta já tinha essa hora nesse dia.
        sem_hora = hora_do_cadastro and not (coleta_hora and coleta_data == data and coleta_hora == hora)
        coleta_data, coleta_hora = data, None if sem_hora else hora
    cod_frota = p.get('cod_frota') or {}
    return {'cod_frota': cod_frota.get('valor'), 'frota_pedida': tela._partes_rotulo(cod_frota.get('rotulo'))[1] or cod_frota.get('rotulo'),
            'coleta_data': coleta_data, 'coleta_hora': coleta_hora, 'cod_tomador': programacao.tomador(p).get('valor'),
            'codigo_prc': carga.get('codigo_prc'), 'pv_situacao': pv_situacao,
            'onu': vei.onu_da_carga(conn, p, carga.get('extraido'))}  # produto perigoso: o motorista precisa de MOPP


def _veiculo_conferido(conn, carga):
    """Confere de novo o veículo guardado; ValueError (nada é gravado) se algo impede a PV ou o WhatsApp pedido."""
    guardado = carga['proposta'].get('veiculo') or {}
    conferido = vei.conferir(conn, _escolha(guardado), _contexto(conn, carga))
    if conferido['erros']:
        raise ValueError('Nada foi gravado. ' + ' '.join(conferido['erros']))
    if guardado.get('whatsapp') and not conferido['whatsapp']:
        raise ValueError('Nada foi gravado: o WhatsApp não pode ser enviado. ' + ' '.join(conferido['erros_whatsapp'])
                         + ' Desmarque o WhatsApp para gerar a PV sem enviar.')
    return conferido


def _erp_da_carga(conn, carga):
    if not carga.get('codigo_prc'):
        return None
    return vei.situacao_das_pcs(conn, [carga['codigo_prc']]).get(carga['codigo_prc'], {'pc_situacao': None, 'pv': None})


def _resposta_veiculo(carga_id, conn=None, **extra):
    carga = DB.carga(carga_id)
    mensagem_atual = DB.mensagem(carga['mensagem_id'])
    cliente = _nome_remetente(mensagem_atual['remetente_id']) or mensagem_atual['remetente_nome'] or mensagem_atual['remetente'] or ''
    carga = {**carga, 'extrator': mensagem_atual['extrator'], 'total_mensagem': len(DB.cargas(carga['mensagem_id']))}
    erp = None
    if carga.get('codigo_prc'):
        proprio = conn is None
        try:
            conn = conn or conectar_erp()
            erp = _erp_da_carga(conn, carga)
        except pyodbc.Error:
            log.exception('Não consegui ler a PV da PC %s', carga.get('codigo_prc'))
        finally:
            if proprio and conn is not None:
                conn.close()
    return jsonify(ok=True, linha=tela.linha_veiculo(carga, cliente, erp), **extra)


def _conectar_ou_503():
    """(conexão, None) ou (None, resposta 503) quando o ERP não responde."""
    try:
        return conectar_erp(), None
    except pyodbc.Error:
        log.exception('Não consegui conectar no ERP')
        return None, (jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503)


def _fechar(conn):
    """Fecha sem levantar: com a conexão caída o close() falha e esconderia o resultado do cadastro."""
    try:
        conn.close()
    except pyodbc.Error:
        log.warning('A conexão com o ERP já tinha caído ao fechar', exc_info=True)


def _carga_para_veiculo(carga_id):
    carga = DB.carga(carga_id)
    if not carga:
        abort(404)
    if carga['status'] == 'pendente' or (carga['status'] == 'cadastrada' and not carga.get('codigo_pv')):
        return carga, None
    if carga['status'] == 'cadastrada':
        return carga, (jsonify(erro=f"A carga já tem a PV {carga['codigo_pv']}: mudanças na PV são feitas no ERP."), 409)
    return carga, (jsonify(erro=f'Esta carga está {carga["status"]}.'), 409)


@app.route('/veiculos')
@login_obrigatorio
def veiculos():
    return render_template('veiculos.html', periodo=tela.periodo_fila(request.args), periodos=tela.PERIODOS_FILA,
                           simulacao=SIMULACAO, usuario=session.get('nome'), pickups=sorted(sugestao.PICKUPS))


@app.get('/api/veiculos')
@login_obrigatorio
def api_veiculos():
    """Tela Veículos: uma linha por carga (pendentes e PCs do período), com a PV de cada PC no ERP."""
    periodo = tela.periodo_fila(request.args)
    pedida = request.args.get('carga', type=int)  # link da tela do e-mail: vem mesmo fora do período
    _, linhas, erp_ok = _linhas_veiculos(periodo, pedida)
    # Os quadros e filtros são contados na tela (static/app.js, resumir), a partir das linhas.
    return jsonify(linhas=linhas, erp_ok=erp_ok, de=periodo['de'], ate=periodo['ate'])


def _linhas_veiculos(periodo, pedida=None):
    """(cargas, linhas da tela Veículos em ordem de coleta, ERP respondeu?) — também a base do mapa.
    pedida: id (ou lista de ids) de carga que vem mesmo fora do período."""
    cargas = DB.cargas_veiculos(periodo['de'], periodo['ate'], carga_id=pedida)
    pedidas = set(pedida) if isinstance(pedida, (list, tuple, set, frozenset)) else {pedida}
    erp, erp_ok = {}, True
    codigos = [c['codigo_prc'] for c in cargas if c['status'] == 'cadastrada' and c.get('codigo_prc')]
    if codigos:
        try:
            conn = conectar_erp()
            try:
                erp = vei.situacao_das_pcs(conn, codigos)
            finally:
                conn.close()
        except pyodbc.Error:
            log.exception('Não consegui ler as PVs no ERP')
            erp_ok = False
    clientes = {}

    def cliente(c):
        if c['remetente_id'] not in clientes:
            clientes[c['remetente_id']] = _nome_remetente(c['remetente_id']) or c['remetente_nome'] or c['remetente'] or ''
        return clientes[c['remetente_id']]
    linhas = []
    for c in cargas:
        if c['status'] == 'cadastrada' and c.get('codigo_prc'):
            info = erp.get(c['codigo_prc'], {'pc_situacao': None, 'pv': None}) if erp_ok else None
        else:
            info = None
        linha = tela.linha_veiculo(c, cliente(c), info)
        # De antes do período só fica a PC que continua esperando veículo (PV feita no ERP sai).
        if c.get('fora_periodo') and linha['etapa'] != 'pc' and c['id'] not in pedidas:
            continue
        linha['fora_periodo'] = bool(c.get('fora_periodo'))
        linhas.append(linha)
    linhas.sort(key=lambda l: (l['coleta']['data'] or '9999', l['coleta']['hora'] or '99:99', l['id']))
    return cargas, linhas, erp_ok


ORIGENS_RANKING = ('encaixe', 'mapa')  # de que tela veio o "Usar" (quem não manda é o Encaixe, que existia antes)
_TRAVA_VEICULO = threading.Lock()  # 'esperada': a conferência da placa de agora e a gravação vão juntas


def _placa_mudou(carga_id, corpo):
    """Resposta 409 se o corpo traz 'esperada' (a placa que a tela mostrava) e a carga já está com outra; senão None.
    Lê a carga de novo: entre o clique e a gravação o ERP é consultado e outra pessoa pode ter gravado."""
    if 'esperada' not in corpo:
        return None
    agora_placa = vei.limpar_placa((((DB.carga(carga_id) or {}).get('proposta') or {}).get('veiculo') or {}).get('placa')) or None
    if vei.limpar_placa(corpo['esperada']) == (agora_placa or ''):
        return None
    return jsonify(erro=(f'Esta carga já está com a placa {agora_placa} (mudou em outra tela). Nada foi gravado.' if agora_placa
                         else 'Esta carga ficou sem veículo em outra tela. Nada foi gravado.'), placa_atual=agora_placa), 409


@app.post('/api/carga/<int:carga_id>/veiculo')
@login_obrigatorio
def salvar_veiculo(carga_id):
    """Placa, carreta, motorista, saída e WhatsApp escolhidos na tela Veículos (conferidos no ERP).

    Trocar a placa traz a carreta e o motorista fixo do veículo novo; placa vazia tira o veículo da carga.
    'esperada' (opcional, o mapa manda): a placa que a tela mostrava (None = sem veículo). Se a carga mudou em outra
    tela nesse meio tempo, não grava nada e responde 409 com a placa de agora (não pisa na escolha de outra pessoa).
    """
    carga, erro = _carga_para_veiculo(carga_id)
    if erro:
        return erro
    corpo = request.get_json(force=True) or {}
    proposta = carga['proposta']
    atual = proposta.get('veiculo') or {}
    mudou = _placa_mudou(carga_id, corpo)  # antes de ir ao ERP (resposta rápida) e de novo na hora de gravar
    if mudou:
        return mudou
    placa = vei.limpar_placa(corpo['placa'] if 'placa' in corpo else atual.get('placa'))
    if not placa:
        with _TRAVA_VEICULO:
            mudou = _placa_mudou(carga_id, corpo)
            if mudou:
                return mudou
            if proposta.pop('veiculo', None) is not None:
                DB.atualizar_carga(carga_id, proposta=proposta)
                DB.auditar(usuario_atual(), 'tirou_veiculo', carga['mensagem_id'], carga_id)
        return _resposta_veiculo(carga_id)
    saida = corpo.get('saida') if 'saida' in corpo else (
        f"{atual['saida_data']}T{atual['saida_hora']}" if atual.get('saida_data') and atual.get('saida_hora') else '')
    saida_data, _, saida_hora = (saida or '').partition('T')
    conn, erro = _conectar_ou_503()
    if erro:
        return erro
    try:
        cadastro = vei.consultar_veiculo(conn, placa) or {}
        mesma = placa == atual.get('placa')
        placa_carreta = corpo['placa_carreta'] if 'placa_carreta' in corpo else (atual.get('placa_carreta') if mesma else cadastro.get('placa_carreta'))
        cod_motorista = corpo['cod_motorista'] if 'cod_motorista' in corpo else (atual.get('cod_motorista') if mesma else cadastro.get('cod_motorista'))
        try:
            cod_motorista = int(cod_motorista) if cod_motorista not in (None, '') else None
        except (TypeError, ValueError):
            return jsonify(erro='Motorista inválido.'), 422
        escolha = {'placa': placa, 'placa_carreta': placa_carreta, 'cod_motorista': cod_motorista, 'saida_data': saida_data or None,
                   'saida_hora': (saida_hora or '')[:5] or None, 'motorista_fixo': cadastro.get('cod_motorista'),
                   'whatsapp': bool(corpo['whatsapp'] if 'whatsapp' in corpo else atual.get('whatsapp'))}
        conferido = vei.conferir(conn, escolha, _contexto(conn, carga))
        proposta['veiculo'] = conferido
        with _TRAVA_VEICULO:
            mudou = _placa_mudou(carga_id, corpo)
            if mudou:
                return mudou
            DB.atualizar_carga(carga_id, proposta=proposta)
        DB.auditar(usuario_atual(), 'veiculo', carga['mensagem_id'], carga_id, _escolha(conferido))
        if isinstance(corpo.get('encaixe'), dict):  # veio do ranking (Encaixe ou mapa): guarda em que posição estava
            e = corpo['encaixe']
            DB.auditar(usuario_atual(), 'encaixe_usou', carga['mensagem_id'], carga_id, {
                'placa': placa, 'origem': e.get('origem') if e.get('origem') in ORIGENS_RANKING else 'encaixe',
                'posicao': e.get('posicao') if isinstance(e.get('posicao'), int) else None,
                'nota': e.get('nota') if isinstance(e.get('nota'), int) else None,
                # segundos entre abrir a carga na tela e confirmar (relatório de uso do mapa); valor estranho não entra
                'segundos': relatorio_mapa.segundos_ate_escolher(e.get('aberta_ha')),
                'primeiras': [vei.limpar_placa(x) for x in (e.get('primeiras') or [])[:TOP_RANKING] if isinstance(x, str)]})
        aviso = None
        if escolha['whatsapp'] and not conferido['whatsapp']:
            aviso = 'WhatsApp não marcado: ' + ' '.join(conferido['erros_whatsapp'] or conferido['erros'])
        return _resposta_veiculo(carga_id, conn, aviso=aviso)
    except pyodbc.Error:
        log.exception('Falha ao conferir o veículo da carga %s', carga_id)
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    finally:
        conn.close()


# ----------------------------------------------------------------------------------------------
# Encaixe: ranking da frota para a carga (sugestao.py). Só lê o ERP; "Usar" grava pela rota acima.
# ----------------------------------------------------------------------------------------------
MEMORIA = sugestao.Memoria()
# (chave, validade em segundos, leitura): a frota e as PVs mudam o tempo todo; histórico e janelas, devagar.
_LEITURAS_ENCAIXE = (('frota', 120, sugestao.carregar_frota), ('pvs', 120, sugestao.carregar_pvs),
                     ('historico', 3600, sugestao.carregar_historico), ('janelas', 12 * 3600, sugestao.carregar_janelas))


def _lido_no_erp(funcao):
    def ler():
        conn = conectar_erp()
        try:
            return funcao(conn)
        except pyodbc.Error:
            log.exception('Encaixe: falha ao ler %s', funcao.__name__)
            raise
        finally:
            conn.close()
    return ler


def _leituras_da_frota(chaves=None):
    """{chave: (dados, lido em)} das leituras guardadas (Encaixe e mapa). Todas ao mesmo tempo: na primeira vez
    o usuário espera só a mais lenta (o painel de entregas). pyodbc.Error se o ERP não responde."""
    leituras = [x for x in _LEITURAS_ENCAIXE if not chaves or x[0] in chaves]
    with ThreadPoolExecutor(len(leituras)) as grupo:
        pedidos = {chave: grupo.submit(MEMORIA.obter, chave, validade, _lido_no_erp(ler))
                   for chave, validade, ler in leituras}
        return {chave: f.result() for chave, f in pedidos.items()}


def _hora_da_coleta(contexto):
    """(datetime da coleta, aviso): sem hora, conta 08:00 e avisa; sem data, None."""
    data, hora = contexto.get('coleta_data'), contexto.get('coleta_hora')
    if not data:
        return None, 'A carga está sem data de coleta: a ordem é por quem fica livre primeiro.'
    try:
        if hora and not str(hora).startswith('00:00'):
            return datetime.strptime(f'{data} {str(hora)[:5]}', '%Y-%m-%d %H:%M'), None
        return datetime.strptime(f'{data} 08:00', '%Y-%m-%d %H:%M'), 'A coleta está sem hora: contei 08:00.'
    except ValueError:
        return None, 'A data da coleta não é válida: a ordem é por quem fica livre primeiro.'


@app.route('/encaixe')
@login_obrigatorio
def encaixe():
    return render_template('encaixe.html', periodo=tela.periodo_fila(request.args), periodos=tela.PERIODOS_FILA,
                           simulacao=SIMULACAO, usuario=session.get('nome'), pickups=sorted(sugestao.PICKUPS))


@app.get('/api/carga/<int:carga_id>/sugestoes')
@login_obrigatorio
def sugestoes(carga_id):
    """Ranking dos veículos para a carga: candidatos, bloqueados (CNH, MOPP, checklist) e descartados."""
    carga, erro = _carga_para_veiculo(carga_id)
    if erro:
        return erro
    proposta = carga['proposta']
    pedido = str((proposta.get('cod_frota') or {}).get('valor') or '')
    pedido = int(pedido) if pedido.isdigit() else None
    if pedido in sugestao.PICKUPS:
        return jsonify(erro='Pickups ficam fora do Encaixe por enquanto (outra operação).'), 409
    try:
        dados = _leituras_da_frota()
        conn = conectar_erp()
        try:
            contexto = _contexto(conn, carga)
            coleta, aviso_coleta = _hora_da_coleta(contexto)
            info = sugestao.dados_da_carga(conn, proposta, carga.get('extraido'), coleta, onu=contexto['onu'])
        finally:
            conn.close()
    except pyodbc.Error:
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    info['frota_pedida'] = contexto.get('frota_pedida')
    agora = datetime.now()
    r = sugestao.ranquear(info, dados['frota'][0], dados['pvs'][0], dados['historico'][0], dados['janelas'][0], agora,
                          terceiros=request.args.get('terceiros') == '1')
    avisos = [a for a in (aviso_coleta,) if a]
    if not info['local_ponto']:
        avisos.append('O local de coleta não tem latitude e longitude no ERP: a distância não conta na nota.')
    if not pedido:
        avisos.append('O e-mail não disse o tipo de veículo: entram todos em que a carga cabe.')
    if info['onu']:
        avisos.append(f"Produto perigoso (ONU {info['onu']}): o motorista precisa de MOPP válido.")
    return jsonify(
        carga={'id': carga_id, 'local': info['local_nome'], 'peso': info['peso'], 'onu': info['onu'],
               'pedido': info['frota_pedida'], 'coleta': coleta.isoformat(timespec='minutes') if coleta else None},
        frota_em=dados['frota'][1].isoformat(timespec='seconds'),
        avisos=avisos, **r)


# ----------------------------------------------------------------------------------------------
# Mapa da frota (mapa.py): para todos os usuários; ?tv=1 é o modo telão (tela cheia, sem menus).
# ----------------------------------------------------------------------------------------------
# Fundo do mapa: OpenStreetMap (a Carto passou a exigir chave em 10/2026). Trocar de provedor é mudar estas
# variáveis no .env; sem MAPA_TILES_ESCURO, o tema escuro escurece o mesmo fundo no navegador.
MAPA_TILES = {
    'claro': os.environ.get('MAPA_TILES_CLARO') or 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    'escuro': os.environ.get('MAPA_TILES_ESCURO') or '',
    'atribuicao': os.environ.get('MAPA_ATRIBUICAO') or '&copy; colaboradores do OpenStreetMap',
}


@app.route('/mapa')
def tela_mapa():
    if 'token' in request.args:  # TV da parede: /mapa?tv=1&token=...
        return _entrar_com_token_da_tv()
    return _tela_mapa()


@login_ou_tv
def _tela_mapa():
    if g.tv and request.args.get('tv') != '1':  # a sessão de TV só abre o modo TV
        return redirect(url_for('tela_mapa', tv=1))
    tv = g.tv or request.args.get('tv') == '1'
    hoje = datetime.now().date().isoformat()
    if session.get('mapa_auditado') != hoje:  # uma vez por dia por sessão: quem usa o mapa, sem lotar a auditoria
        session['mapa_auditado'] = hoje
        DB.auditar(usuario_atual() or 'TV', 'abriu_mapa', detalhe={'tv': tv})
    # a TV usa o período padrão dos e-mails (a sessão de TV não escolhe período: ver api_mapa_coletas)
    periodo = tela.periodo_fila({} if g.tv else request.args)
    return render_template('mapa.html', tv=tv, periodo=periodo, simulacao=SIMULACAO,
                           usuario=None if tv else session.get('nome'), tiles=MAPA_TILES, pickups=sorted(sugestao.PICKUPS))


# O que a TV recebe de cada veículo e de cada carga: sem nome nem telefone de motorista e sem quem pôs a placa
# (lista do que pode, não do que não pode: campo novo na leitura da frota não vai para a parede sem alguém decidir).
# Bloqueios e avisos (CNH, MOPP, checklist: datas do motorista) não vão: a TV não mostra "Pedem atenção".
CAMPOS_VEICULO_TV = ('placa', 'placa_carreta', 'frota', 'cod_frota', 'base', 'terceiro', 'lat', 'lon', 'posicao_em', 'sem_posicao',
                     'velocidade', 'ignicao', 'cidade', 'sem_sinal', 'status', 'status_texto', 'livre', 'livre_em')
CAMPOS_PV_TV = ('codigo', 'destino', 'entrega', 'coleta', 'coleta_nome', 'carregado')
CAMPOS_COLETA_TV = ('id', 'cliente', 'destino', 'cidade', 'peso', 'pedido', 'coleta', 'etapa', 'placa', 'local', 'lat', 'lon')


def _veiculo_para_tv(v):
    saida = {k: v.get(k) for k in CAMPOS_VEICULO_TV}
    saida['pv'] = {k: v['pv'].get(k) for k in CAMPOS_PV_TV} if v.get('pv') else None
    saida.update(motorista=None, contato=None, proximas=[])
    return saida


@app.get('/api/mapa/frota')
@login_ou_tv
def api_mapa_frota():
    """Veículos com posição, status da viagem, PV atual e quando ficam livres (leituras guardadas por 2 min).
    Sessão de TV ou ?tv=1 (telão de quem está logado): sem dados pessoais (_veiculo_para_tv)."""
    try:
        dados = _leituras_da_frota(('frota', 'pvs', 'janelas'))
    except pyodbc.Error:
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    veiculos = mapa.frota_no_mapa(dados['frota'][0], dados['pvs'][0], dados['janelas'][0], datetime.now())
    if g.tv or request.args.get('tv') == '1':
        veiculos = [_veiculo_para_tv(v) for v in veiculos]
    return jsonify(veiculos=veiculos, lida_em=dados['frota'][1].isoformat(timespec='seconds'))


@app.get('/api/mapa/coletas')
@login_ou_tv
def api_mapa_coletas():
    """Cargas sem veículo do período (as mesmas do Encaixe) no local de coleta. A que tem o local sem latitude e
    longitude no ERP vem com lat/lon None (o painel lista, o mapa não desenha); sem_local conta essas.
    ?carga=N (ou N,M,...): essas cargas vêm mesmo de fora do período (link "Ver no mapa" de outra tela, como no
    Veículos/Encaixe; a lista é a do #cargas-1,2 de um e-mail achado na busca da fila, de qualquer data).
    Sessão de TV: período padrão, sem ?carga= e só os CAMPOS_COLETA_TV (?tv=1 de quem está logado: só os campos)."""
    periodo = tela.periodo_fila({} if g.tv else request.args)
    # a carga aberta no mapa (ou as do link #carga-N / #cargas-1,2): só números, no máximo 60
    pedidas = [] if g.tv else sorted({int(x) for x in (request.args.get('carga') or '').split(',')[:60]
                                      if x.isascii() and x.isdigit() and len(x) <= 9})
    try:  # a versão completa fica guardada para todos; o recorte da TV é feito depois, a cada pedido
        r = CACHE_COLETAS.obter((periodo['de'], periodo['ate'], tuple(pedidas)),
                                lambda r: VALIDADE_COLETAS if r['completo'] else 0, lambda: _coletas_do_mapa(periodo, pedidas))
    except pyodbc.Error:
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    coletas = r['coletas']
    if g.tv or request.args.get('tv') == '1':
        coletas = [{k: c[k] for k in CAMPOS_COLETA_TV} for c in coletas]
    return jsonify(coletas=coletas, sem_local=r['sem_local'], ja_no_erp=r.get('ja_no_erp', 0), de=periodo['de'], ate=periodo['ate'])


# Cache curto do mapa (mapa.CacheCurto), compartilhado entre os usuários: as cargas sem veículo (por período + ?carga=;
# descartadas a cada gravação, _invalidar_cache_do_mapa), o rastro (placa + horas) e as rotas do OSRM.
CACHE_COLETAS = mapa.CacheCurto(maximo=200)
VALIDADE_COLETAS = 90
CACHE_RASTRO = mapa.CacheCurto(maximo=300)
VALIDADE_RASTRO = 60
CACHE_ROTAS = mapa.CacheCurto(maximo=2000)
VALIDADE_ROTA = 1800          # mesma viagem, mesmos pontos (arredondados a ~1 km): uma consulta a cada 30 min
VALIDADE_ROTA_FALHOU = 60     # o OSRM não respondeu: linha reta por 1 min, depois tenta de novo
# e-mail lido em segundo plano (Gmail, upload, retomada): as cargas novas aparecem na leitura seguinte do mapa
PROCESSADOR.depois_de_processar = CACHE_COLETAS.invalidar


def _coletas_do_mapa(periodo, pedidas):
    """Cargas sem veículo do período (e as pedidas) no local de coleta, completas (com quem pôs a placa).
    completo=False quando o ERP não respondeu a situação das PCs (aí não vai para o cache). pyodbc.Error sobe."""
    cargas, linhas, erp_ok = _linhas_veiculos(periodo, pedidas)
    por_id = {c['id']: c for c in cargas}
    abertas = [l for l in linhas if l['etapa'] in ('pendente', 'pc') and not _e_pickup(l.get('cod_frota'))]
    conn = conectar_erp()
    try:
        ja = _ja_no_erp(conn, [por_id[l['id']] for l in abertas])
        abertas = [l for l in abertas if l['id'] not in ja]
        locais = {l['id']: mapa.local_de_coleta(por_id[l['id']]['proposta']) for l in abertas}
        clientes = mapa.coordenadas_clientes(conn, locais.values())
    finally:
        conn.close()
    # Quem pôs a placa e quando (a carga aberta no mapa que recebeu placa em outra tela diz "por Fulano, às HH:MM")
    quem = DB.ultimas_por_carga([l['id'] for l in abertas if l['veiculo']['placa']], 'veiculo')
    coletas, sem_local = [], 0
    for l in abertas:
        local = clientes.get(locais[l['id']]) or {}
        ponto = local.get('ponto')
        if not ponto:
            sem_local += 1
        coletas.append({**_linha_da_coleta(l, quem.get(l['id'])), 'local': local.get('nome') or '',
                        'lat': ponto[0] if ponto else None, 'lon': ponto[1] if ponto else None})
    return {'coletas': coletas, 'sem_local': sem_local, 'ja_no_erp': len(ja), 'completo': erp_ok}


def _ja_no_erp(conn, cargas):
    """{carga_id: PC} das cargas pendentes daqui que já foram cadastradas direto no ERP (programacao.ja_no_erp):
    o e-mail ficou 'pendente' no sistema, mas a carga já tem PC (quase sempre com PV) e não está mais para programar."""
    pendentes = [c for c in cargas if c.get('status') == 'pendente']
    if not pendentes:
        return {}
    tomadores, datas = set(), []
    for c in pendentes:
        try:
            tomadores |= set(depara.Resolvedor._tomadores(programacao.tomador(c['proposta'])['valor']))
        except (TypeError, ValueError):
            continue
        datas.append((c.get('recebido_em') or c.get('criado_em') or '')[:10])
    datas = [d for d in datas if len(d) == 10]
    if not tomadores or not datas:
        return {}
    desde = (datetime.fromisoformat(min(datas)) - timedelta(days=programacao.DIAS_ANTES_MESMA_COLETA)).date().isoformat()
    pcs = depara.pcs_desde(conn, tomadores, desde)
    return programacao.ja_no_erp(pendentes, pcs, DB.pcs_com_carga(p['CODIGO'] for p in pcs))


def _linha_da_coleta(l, auditoria=None):
    """O que o mapa precisa da linha da tela Veículos: o resumo da carga e o próximo passo (Cadastrar PC / Gerar PV,
    o mesmo do Encaixe). auditoria: o último registro 'veiculo' da carga (quem pôs a placa e quando)."""
    placa = l['veiculo']['placa']
    por = None
    if placa and auditoria:
        try:
            detalhe = json.loads(auditoria['detalhe'] or '{}')
        except ValueError:
            detalhe = {}
        if vei.limpar_placa(detalhe.get('placa')) == placa:  # o registro é desta placa (não de uma escolha anterior)
            por = {'nome': auditoria['nome'], 'quando': auditoria['quando']}
    return {'id': l['id'], 'mensagem_id': l['mensagem_id'], 'ref': l.get('ref'), 'cliente': l['cliente'],
            'destino': l['destino'], 'cidade': l['cidade'], 'peso': l['peso'], 'pedido': l['pedido'], 'coleta': l['coleta'],
            'pc': l['pc'], 'etapa': l['etapa'], 'situacao': l.get('situacao'), 'placa': placa, 'motorista': l['veiculo'].get('motorista'),
            'placa_por': por, 'acao': l['acao'], 'acao_texto': l['acao_texto'], 'erros': l['erros'], 'avisos': l['avisos']}


TOP_RANKING = 8  # o mapa mostra os 8 primeiros de cada carga; "Procurar carga" lista as cargas em que a placa fica entre eles
_INFO_CARGAS = {}  # carga_id -> (instante, assinatura, info para o ranking): muda pouco, evita ler o ERP por carga
VALIDADE_INFO_CARGA = 600


def _info_da_carga(conn, carga):
    """sugestao.dados_da_carga da carga (tipo, peso, local, ONU, coleta), guardado 10 min enquanto a carga não muda."""
    assinatura = (carga.get('atualizado_em'), carga.get('codigo_prc'))
    guardado = _INFO_CARGAS.get(carga['id'])
    if guardado and guardado[1] == assinatura and time.monotonic() - guardado[0] < VALIDADE_INFO_CARGA:
        return guardado[2]
    contexto = _contexto(conn, carga)
    coleta, _ = _hora_da_coleta(contexto)
    info = sugestao.dados_da_carga(conn, carga['proposta'], carga.get('extraido'), coleta, onu=contexto['onu'])
    info['frota_pedida'] = contexto.get('frota_pedida')
    if len(_INFO_CARGAS) > 2000:  # cargas que já saíram da lista
        _INFO_CARGAS.clear()
    _INFO_CARGAS[carga['id']] = (time.monotonic(), assinatura, info)
    return info


def _coleta_no_periodo(data, hoje, dias, vencidas):
    """Mesma regra da fila do mapa (coletaNoPeriodo em mapa.js): sem data entra; vencida só se pedida."""
    if not data:
        return True
    if data < hoje.isoformat():
        return vencidas
    return data <= (hoje + timedelta(days=dias - 1)).isoformat()


def posicao_no_ranking(info, v, frota, pvs, hist, janelas, agora, limite=TOP_RANKING):
    """(candidato, posição) da placa v no ranking da carga, ou (None, None) se ela não serve, está bloqueada ou fica
    depois da posição `limite`. Mesma ordem do sugestao.ranquear, mas para de contar quando já passou do limite."""
    meu = sugestao.avaliar(info, v, pvs.get(v['placa']) or [], hist, janelas, agora)
    if 'descartado' in meu or meu['bloqueios']:
        return None, None
    chave = (lambda c: (-c['nota'], c['km'] if c['km'] is not None else 9999, c['placa']))
    minha, na_frente = chave(meu), 0
    for x in frota:
        if x['placa'] == v['placa']:
            continue
        r = sugestao.avaliar(info, x, pvs.get(x['placa']) or [], hist, janelas, agora)
        if 'descartado' in r or r['bloqueios'] or chave(r) >= minha:
            continue
        na_frente += 1
        if na_frente >= limite:
            return None, None
    return meu, na_frente + 1


@app.get('/api/mapa/veiculo/<placa>/cargas')
@login_obrigatorio
def api_mapa_cargas_do_veiculo(placa):
    """'Procurar carga para este veículo': as cargas sem veículo do período em que a placa fica entre as 8 primeiras do
    ranking, pela posição dela. Usa a frota guardada (MEMORIA) e só ranqueia quem passa na frente desta placa.
    ?dias= janela dos e-mails (igual às outras telas); ?coleta_dias=1|3|7 período da coleta; ?vencidas=1; ?terceiros=1."""
    inicio = time.perf_counter()
    placa = vei.limpar_placa(placa)
    periodo = tela.periodo_fila(request.args)
    dias = min(max(request.args.get('coleta_dias', 7, type=int), 1), 31)
    try:
        dados = _leituras_da_frota()
    except pyodbc.Error:
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    frota, pvs, hist, janelas = (dados[k][0] for k in ('frota', 'pvs', 'historico', 'janelas'))
    v = next((x for x in frota if x['placa'] == placa), None)
    if not v:
        return jsonify(erro=f'{placa} não entra no ranking (inativo, reboque, pickup ou fora do Encaixe).'), 404
    # terceiro só concorre com terceiros quando a tela os mostra; procurando carga PARA um terceiro, eles entram
    terceiros = request.args.get('terceiros') == '1' or v['terceiro']
    concorrentes = [x for x in frota if terceiros or not x['terceiro']]
    cargas, linhas, _ = _linhas_veiculos(periodo)
    por_id = {c['id']: c for c in cargas}
    hoje, vencidas = datetime.now().date(), request.args.get('vencidas') == '1'
    abertas = [l for l in linhas if l['etapa'] in ('pendente', 'pc') and not l['veiculo']['placa'] and not _e_pickup(l.get('cod_frota'))
               and _coleta_no_periodo(l['coleta']['data'], hoje, dias, vencidas)]
    try:
        conn = conectar_erp()
        try:
            ja = _ja_no_erp(conn, [por_id[l['id']] for l in abertas])
            abertas = [l for l in abertas if l['id'] not in ja]
            infos = {l['id']: _info_da_carga(conn, por_id[l['id']]) for l in abertas}
        finally:
            conn.close()
    except pyodbc.Error:
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    agora = datetime.now()
    achadas, fora = [], 0
    for l in abertas:
        k, posicao = posicao_no_ranking(infos[l['id']], v, concorrentes, pvs, hist, janelas, agora)
        if k is None:
            fora += 1
            continue
        achadas.append({'id': l['id'], 'posicao': posicao, 'nota': k['nota'], 'km': k['km'], 'tempo_min': k['tempo_min'],
                        'livre': k['livre'], 'avisos': k['avisos'], 'cliente': l['cliente'], 'destino': l['destino'],
                        'coleta': l['coleta'], 'pc': l['pc'], 'local': infos[l['id']]['local_nome'] or ''})
    achadas.sort(key=lambda a: (a['posicao'], -a['nota'], a['coleta']['data'] or '9999', a['coleta']['hora'] or '99:99'))
    ms = round((time.perf_counter() - inicio) * 1000)
    log.info('Mapa: cargas para %s: %s de %s cargas em %s ms', placa, len(achadas), len(abertas), ms)
    return jsonify(placa=placa, cargas=achadas, avaliadas=len(abertas), fora_do_top=fora, top=TOP_RANKING,
                   frota_em=dados['frota'][1].isoformat(timespec='seconds'), ms=ms)


OSRM_URL = os.environ.get('OSRM_URL') or 'https://router.project-osrm.org'


@app.get('/api/mapa/rota/<placa>')
@login_obrigatorio
def api_mapa_rota(placa):
    """O que falta da viagem atual do veículo, por estrada: posição -> coleta (se ainda não carregou) -> destino.
    Sem resposta do OSRM, devolve só os pontos (o mapa liga em linha reta e avisa)."""
    placa = vei.limpar_placa(placa)
    try:
        dados = _leituras_da_frota(('frota', 'pvs'))
    except pyodbc.Error:
        return jsonify(erro='Não consegui consultar o ERP agora. Tente de novo em instantes.'), 503
    v = next((x for x in dados['frota'][0] if x['placa'] == placa), None)
    if not v or not v['posicao']:
        return jsonify(pontos=[], rota=None)
    status, pv = mapa.status_do_veiculo(v, dados['pvs'][0].get(placa) or [], datetime.now())
    if not pv:
        return jsonify(pontos=[], rota=None)
    pontos = mapa.paradas_da_viagem(v, pv, status)
    coords = [p[2] for p in pontos]
    rota, aproximada = _rota_guardada(coords) if len(coords) > 1 else (None, None)
    return jsonify(pontos=[{'tipo': t, 'rotulo': r, 'lat': c[0], 'lon': c[1]} for t, r, c in pontos], rota=rota,
                   aproximada=aproximada)


def _rota_guardada(coords):
    """(rota do OSRM ou None, por que ficou aproximada: None | 'ocupado' | 'sem_resposta'). Guardada pelos pontos
    arredondados a ~1 km; a falta de vaga no OSRM (mapa.OsrmOcupado) não é guardada."""
    chave = ';'.join(f'{a:.2f},{b:.2f}' for a, b in coords)
    try:
        rota = CACHE_ROTAS.obter(chave, lambda r: VALIDADE_ROTA if r else VALIDADE_ROTA_FALHOU,
                                 lambda: mapa.rota_por_estrada(coords, OSRM_URL))
    except mapa.OsrmOcupado:
        return None, 'ocupado'
    return rota, (None if rota else 'sem_resposta')


def _ponto_da_url(nome):
    """'lat,lon' do parâmetro; None se faltar, não for número ou cair fora do Brasil."""
    try:
        lat, lon = (float(x) for x in (request.args.get(nome) or '').split(','))
    except ValueError:
        return None
    return (lat, lon) if -34 <= lat <= 6 and -74 <= lon <= -34 else None


@app.get('/api/mapa/trecho')
@login_obrigatorio
def api_mapa_trecho():
    """Por estrada de ?de=lat,lon a ?para=lat,lon: o candidato escolhido no mapa até a coleta da carga.
    Tempo no mesmo passo do ranking (sugestao.VELOCIDADE_KMH), não no de carro do OSRM. Sem OSRM: rota None."""
    de, para = _ponto_da_url('de'), _ponto_da_url('para')
    if not de or not para:
        return jsonify(erro='Pontos inválidos.'), 400
    rota, aproximada = _rota_guardada([de, para])
    if rota:
        rota = {**rota, 'minutos': round(rota['km'] / sugestao.VELOCIDADE_KMH * 60)}
    return jsonify(rota=rota, aproximada=aproximada)


@app.get('/api/mapa/rastro/<placa>')
@login_obrigatorio
def api_mapa_rastro(placa):
    """Trajeto das últimas N horas (2, 6, 24...) com as paradas acima de 15 min (guardado 1 min por placa e horas)."""
    horas = min(max(request.args.get('horas', 6, type=int), 1), 48)
    placa = vei.limpar_placa(placa)

    def rastro(conn):
        return mapa.rastro(conn, placa, horas)
    try:
        r = CACHE_RASTRO.obter((placa, horas), VALIDADE_RASTRO, _lido_no_erp(rastro))
    except pyodbc.Error:  # o _lido_no_erp já registrou no log
        return jsonify(erro='Não consegui ler o rastro agora.'), 503
    return jsonify(placa=placa, horas=horas, **r)


@app.get('/api/mapa/cercas')
@login_obrigatorio
def api_mapa_cercas():
    try:
        cercas, _ = MEMORIA.obter('cercas', 3600, _lido_no_erp(mapa.carregar_cercas))
    except pyodbc.Error:
        return jsonify(erro='Não consegui ler as cercas agora.'), 503
    return jsonify(cercas=cercas)


@app.get('/relatorios/mapa')
@login_obrigatorio  # a sessão da TV não tem 'usuario': vai para o login como qualquer um sem login
def relatorio_uso_mapa():
    """Uso do mapa: acessos, escolhas de veículo por tela, posição no ranking e tempo até escolher (só o SQLite)."""
    dias = relatorio_mapa.dias_do_periodo(request.args.get('dias'))
    acessos, movimentos = relatorio_mapa.ler(DB, relatorio_mapa.inicio_do_periodo(dias))
    return render_template('relatorio_mapa.html', r=relatorio_mapa.resumir(acessos, movimentos, dias),
                           simulacao=SIMULACAO, usuario=session.get('nome'))


@app.post('/api/carga/<int:carga_id>/gerar-pv')
@login_obrigatorio
def gerar_pv(carga_id):
    """PV para a PC cadastrada antes sem placa (lê a PC como está agora no ERP)."""
    carga, erro = _carga_para_veiculo(carga_id)
    if erro:
        return erro
    if carga['status'] != 'cadastrada' or not carga.get('codigo_prc'):
        return jsonify(erro='Cadastre a PC primeiro: com a placa preenchida, a PV vai junto.'), 409
    if not (carga['proposta'].get('veiculo') or {}).get('placa'):
        return jsonify(erro='Informe a placa para gerar a PV.'), 422
    usuario = usuario_atual()
    conn, erro = _conectar_ou_503()
    if erro:
        return erro
    with _TRAVA_PV:
        try:
            veiculo = _veiculo_conferido(conn, carga)
            if SIMULACAO:
                cur = conn.cursor()
                try:
                    prc, iprs = programacao.pc_para_pv(cur, carga['codigo_prc'])
                finally:
                    cur.close()
                    conn.rollback()
                agora = datetime.now().replace(second=0, microsecond=0)
                lpr, ilps = programacao.linhas_pv(prc, iprs, veiculo, usuario, agora)
                DB.auditar(usuario, 'simulou_pv', carga['mensagem_id'], carga_id, {'PROGRAMACAO_VEICULO': lpr})
                return _resposta_veiculo(carga_id, conn, simulacao=True, PROGRAMACAO_VEICULO=_para_json(lpr),
                                         ITEM_PROG_VEICULO=[_para_json({k: v for k, v in i.items() if k != '_ID_ITEM_PC'}) for i in ilps])
            cod_pv = programacao.gerar_pv(conn, carga['codigo_prc'], veiculo, usuario)
        except ValueError as erro_validacao:
            return jsonify(erro=str(erro_validacao)), 409
        except Exception as erro_banco:
            log.exception('Falha ao gerar a PV da carga %s', carga_id)
            DB.auditar(usuario, 'erro_pv', carga['mensagem_id'], carga_id, str(erro_banco)[:500])
            return jsonify(erro=f'O ERP recusou a gravação da PV: {erro_banco}'), 500
        finally:
            conn.close()
        proposta = carga['proposta']
        proposta['veiculo'] = veiculo
        DB.atualizar_carga(carga_id, proposta=proposta, codigo_pv=cod_pv, pv_usuario=usuario,
                           pv_em=datetime.now().isoformat(timespec='seconds'))
        DB.auditar(usuario, 'gerou_pv', carga['mensagem_id'], carga_id, {'codigo_pv': cod_pv, 'veiculo': _escolha(veiculo)})
    return _resposta_veiculo(carga_id, codigo_pv=cod_pv, whatsapp=bool(veiculo.get('whatsapp')))


@app.get('/pv/<int:cod_pv>/ordem-coleta.pdf')
@login_obrigatorio
def ordem_coleta_pdf(cod_pv):
    """Ordem de coleta da PV em PDF (cópia do relatório 743 do ERP), para baixar depois de gerar a PV."""
    conn, erro = _conectar_ou_503()
    if erro:
        return erro
    try:
        conteudo = ordem_coleta.dados(conn, depara.COD_FILIAL, cod_pv)
    except pyodbc.Error:
        log.exception('Falha ao ler a PV %s para a ordem de coleta', cod_pv)
        return jsonify(erro='Não consegui ler a PV no ERP agora. Tente de novo em instantes.'), 503
    finally:
        conn.close()
    if not conteudo:
        return jsonify(erro=f'A PV {cod_pv} não existe ou foi cancelada no ERP.'), 404
    return Response(ordem_coleta.pdf(conteudo), mimetype='application/pdf', headers={
        'Content-Disposition': f'attachment; filename="{ordem_coleta.nome_arquivo(cod_pv)}"', 'Cache-Control': 'no-store'})


@app.post('/api/carga/<int:carga_id>/whatsapp')
@login_obrigatorio
def enviar_whatsapp(carga_id):
    """Marca AVISO_WPP = 'OK' numa PV que ainda não tinha: a trigger põe na fila do bot do WhatsApp."""
    carga = DB.carga(carga_id)
    if not carga:
        abort(404)
    if carga['status'] != 'cadastrada' or not carga.get('codigo_prc'):
        return jsonify(erro='Esta carga ainda não tem PC no ERP.'), 409
    usuario = usuario_atual()
    conn, erro = _conectar_ou_503()
    if erro:
        return erro
    with _TRAVA_PV:
        try:
            pv = (_erp_da_carga(conn, carga) or {}).get('pv')
            if not pv:
                return jsonify(erro='Esta PC não tem PV no ERP.'), 409
            if pv['whatsapp']['estado'] != 'sem_ok':
                return jsonify(erro=f"O WhatsApp desta PV já foi marcado ({pv['whatsapp']['texto'].lower()})."), 409
            motorista, motivos = vei.conferir_envio(conn, pv['cod_motorista'], _contexto(conn, carga, pv['situacao']))
            if motivos:
                return jsonify(erro='O WhatsApp não pode ser enviado. ' + ' '.join(motivos)), 409
            if SIMULACAO:
                DB.auditar(usuario, 'simulou_whatsapp', carga['mensagem_id'], carga_id, {'codigo_pv': pv['codigo']})
                return _resposta_veiculo(carga_id, conn, simulacao=True,
                                         aviso=f"Simulação: a PV {pv['codigo']} ficaria com AVISO_WPP = 'OK' (nada foi gravado).")
            if not programacao.marcar_whatsapp(conn, pv['codigo'], usuario):
                return jsonify(erro='A PV mudou no ERP (já tem OK ou não está mais cadastrada). Atualize a tela.'), 409
            DB.auditar(usuario, 'whatsapp', carga['mensagem_id'], carga_id, {'codigo_pv': pv['codigo']})
            return _resposta_veiculo(carga_id, conn, aviso=f"PV {pv['codigo']}: WhatsApp na fila para {motorista['nome']}.")
        except pyodbc.Error as erro_banco:
            log.exception('Falha ao marcar o WhatsApp da carga %s', carga_id)
            return jsonify(erro=f'O ERP recusou a gravação: {erro_banco}'), 500
        finally:
            conn.close()


@app.post('/api/carga/<int:carga_id>/descartar')
@login_obrigatorio
def descartar(carga_id):
    carga, erro = _carga_pendente(carga_id)
    if erro:
        return erro
    motivo = ((request.get_json(silent=True) or {}).get('motivo') or '').strip()[:200]
    DB.atualizar_carga(carga_id, status='descartada', usuario=usuario_atual())
    DB.auditar(usuario_atual(), 'descartou', carga['mensagem_id'], carga_id, motivo or None)
    DB.fechar_mensagem_se_concluida(carga['mensagem_id'])
    return _resposta_carga(carga_id)


def _recuperar_anexos(dados):
    """Busca de novo no Gmail os anexos que a versão antiga descartava (ex.: planilha .xls)."""
    if dados.get('origem') != 'gmail' or not dados.get('gmail_id') or not captura_gmail.configurada():
        return []
    try:
        anexos = captura_gmail.anexos(dados['gmail_id'], tuple(CFG['dominios_internos']))
    except Exception:
        log.exception('Não consegui buscar os anexos da mensagem %s no Gmail', dados['id'])
        return []
    novos = DB.completar_anexos(dados['id'], anexos)
    if novos:
        log.info('Mensagem %s: anexos recuperados do Gmail: %s', dados['id'], ', '.join(novos))
    return novos


def recuperar_anexos_recentes(dias):
    """python app.py recuperar-anexos [dias]: completa os anexos e relê as mensagens que ganharam algum.

    Mensagem com carga já cadastrada não é relida (a releitura recriaria as pendentes ao lado dela).
    """
    if not captura_gmail.configurada():
        print('Gmail desligado nesta instância (GMAIL_USUARIO vazio ou GMAIL_DESLIGADO=1).')
        return
    desde = (datetime.now() - timedelta(days=dias)).strftime('%Y-%m-%d')
    for dados in DB.mensagens_gmail_desde(desde):
        novos = _recuperar_anexos(DB.mensagem(dados['id']))
        if not novos:
            continue
        if dados['cadastradas']:
            print(f'mensagem {dados["id"]}: anexos {novos} guardados; já tem PC cadastrada, use "Ler de novo" se precisar.')
            continue
        PROCESSADOR.processar(dados['id'])
        DB.auditar('sistema', 'reprocessou', dados['id'], detalhe='anexos recuperados do Gmail: ' + ', '.join(novos))
        print(f'mensagem {dados["id"]} ({(dados["assunto"] or "")[:60]}): anexos {novos} recuperados e e-mail relido '
              f'-> {DB.mensagem(dados["id"])["status"]}')


@app.post('/api/mensagem/<int:mensagem_id>/reprocessar')
@login_obrigatorio
def reprocessar(mensagem_id):
    dados = DB.mensagem(mensagem_id)
    if not dados:
        abort(404)
    remetente_id = (request.get_json(silent=True) or {}).get('remetente_id') or dados['remetente_id']
    if not remetente_por_id(CFG, remetente_id):
        return jsonify(erro='Escolha o cliente (remetente) desta mensagem.'), 422
    if _recuperar_anexos(dados):
        dados = DB.mensagem(mensagem_id)
    if not dados['corpo'] and not dados['anexos']:
        return jsonify(erro='Esta mensagem foi ignorada na chegada e o conteúdo não foi guardado. '
                            'Salve o e-mail (.eml) e envie pela tela.'), 422
    if dados['status'] == 'descartada':  # senão as descartadas ficariam ao lado das cargas lidas de novo
        DB.restaurar_cargas(mensagem_id, _descartadas_pelo_email(mensagem_id))
    PROCESSADOR.processar(mensagem_id, remetente_id=remetente_id)
    DB.auditar(usuario_atual(), 'reprocessou', mensagem_id)
    return jsonify(ok=True)


@app.post('/api/remontar')
@login_obrigatorio
def remontar():
    """Refaz o de-para de todas as cargas pendentes consultando o ERP de novo (sem IA)."""
    try:
        remontadas, falhas = PROCESSADOR.remontar_pendentes()
    except pyodbc.Error:
        log.exception('Falha ao remontar as propostas')
        return jsonify(erro='Não consegui consultar o ERP. Tente de novo em instantes.'), 503
    DB.auditar(usuario_atual(), 'remontou propostas', detalhe=f'{remontadas} cargas, {len(falhas)} falhas')
    return jsonify(remontadas=remontadas, falhas=len(falhas))


@app.post('/api/mensagem/<int:mensagem_id>/descartar')
@login_obrigatorio
def descartar_mensagem(mensagem_id):
    if not DB.mensagem(mensagem_id):
        abort(404)
    descartadas = []
    for carga in DB.cargas(mensagem_id):
        if carga['status'] == 'pendente':
            DB.atualizar_carga(carga['id'], status='descartada', usuario=usuario_atual())
            descartadas.append(carga['id'])
    DB.atualizar_mensagem(mensagem_id, status='descartada')
    # As cargas descartadas aqui ficam registradas: o "Voltar para conferência" traz só elas de volta.
    DB.auditar(usuario_atual(), 'descartou_mensagem', mensagem_id, detalhe={'cargas': descartadas})
    return jsonify(ok=True)


def _descartadas_pelo_email(mensagem_id):
    """Cargas que o "Não é programação" descartou (registro de antes da lista: todas as descartadas)."""
    registro = DB.ultima_auditoria(mensagem_id, 'descartou_mensagem')
    try:
        return json.loads(registro['detalhe'])['cargas']
    except (TypeError, ValueError, KeyError):
        return None


@app.post('/api/mensagem/<int:mensagem_id>/restaurar')
@login_obrigatorio
def restaurar_mensagem(mensagem_id):
    """Desfaz o "Não é programação": as cargas voltam para a conferência como estavam (sem ler de novo)."""
    dados = DB.mensagem(mensagem_id)
    if not dados:
        abort(404)
    if dados['status'] != 'descartada':
        return jsonify(erro='Este e-mail não está marcado como "não é programação".'), 409
    voltaram = DB.restaurar_cargas(mensagem_id, _descartadas_pelo_email(mensagem_id))
    if not voltaram:
        return jsonify(erro='Este e-mail não tinha cargas para voltar: use "Ler de novo".'), 409
    DB.auditar(usuario_atual(), 'restaurou_mensagem', mensagem_id, detalhe=f'{voltaram} carga(s)')
    return jsonify(ok=True, cargas=voltaram)


@app.post('/api/carga/<int:carga_id>/restaurar')
@login_obrigatorio
def restaurar_carga(carga_id):
    """Desfaz o "Descartar carga": volta para a conferência como estava."""
    carga = DB.carga(carga_id)
    if not carga:
        abort(404)
    if carga['status'] != 'descartada' or not DB.restaurar_cargas(carga['mensagem_id'], [carga_id]):
        return jsonify(erro=f'Esta carga já está {carga["status"]}.'), 409
    DB.auditar(usuario_atual(), 'restaurou', carga['mensagem_id'], carga_id)
    return jsonify(ok=True)


@app.post('/api/upload')
@login_obrigatorio
def upload():
    arquivo = request.files.get('arquivo')
    if not arquivo or not arquivo.filename:
        return jsonify(erro='Escolha um arquivo .eml ou .pdf.'), 422
    try:
        mensagem_id, criada = PROCESSADOR.receber_arquivo(
            arquivo.filename, arquivo.read(), usuario_atual(), request.form.get('remetente_id') or None)
    except ValueError as erro:
        return jsonify(erro=str(erro)), 422
    DB.auditar(usuario_atual(), 'enviou_arquivo', mensagem_id, detalhe=arquivo.filename[:200])
    return jsonify(ok=True, id=mensagem_id, nova=criada)


@app.get('/api/buscar/<tipo>')
@login_obrigatorio
def buscar(tipo):
    funcoes = {'cliente': depara.buscar_clientes, 'produto': depara.buscar_produtos, 'linha': depara.buscar_linhas,
               'motorista': vei.buscar_motoristas, 'placa': vei.buscar_placas, 'carreta': vei.buscar_carretas}
    termo = (request.args.get('q') or '').strip()
    if tipo not in funcoes:
        abort(404)
    if len(termo) < 2:
        return jsonify([])
    conn = conectar_erp()
    try:
        return jsonify(funcoes[tipo](conn, termo))
    finally:
        conn.close()


@app.get('/favicon.ico')  # pedido automático do navegador (ex.: na aba do PDF do anexo)
def favicon():
    return app.send_static_file('logo.svg')


@app.get('/saude')
def saude():
    return jsonify(ok=True, gmail=captura_gmail.configurada())


def iniciar_captura():
    PROCESSADOR.retomar_interrompidas()
    if captura_gmail.configurada():
        captura_gmail.iniciar(PROCESSADOR)
        log.info('Captura do Gmail ligada para %s', os.environ.get('GMAIL_USUARIO'))
    else:
        log.info('Captura do Gmail desligada (GMAIL_USUARIO vazio): só envio de arquivo pela tela.')


if __name__ == '__main__':
    if sys.argv[1:] == ['remontar']:  # python app.py remontar  (refaz as propostas pendentes e sai)
        feitas, erros = PROCESSADOR.remontar_pendentes()
        print(f'{feitas} carga(s) pendente(s) remontada(s) com o banco {os.environ.get("DB_DATABASE")}.')
        for mensagem_id, motivo in erros:
            print(f'  mensagem {mensagem_id}: {motivo}')
        raise SystemExit(0)
    if sys.argv[1:2] == ['recuperar-anexos']:  # python app.py recuperar-anexos [dias=5]
        recuperar_anexos_recentes(int(sys.argv[2]) if len(sys.argv) > 2 else 5)
        raise SystemExit(0)
    from waitress import serve
    iniciar_captura()
    log.info('Programação de carga em http://0.0.0.0:%s', PORTA)
    serve(app, host='0.0.0.0', port=PORTA, threads=8)
