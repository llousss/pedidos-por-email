"""TV da parede (F4): acesso ao /mapa?tv=1 por token fixo (MAPA_TV_TOKEN), só leitura e sem dados pessoais."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mapa  # noqa: E402
import sugestao as sg  # noqa: E402
from test_sugestao import JANELAS, _veiculo  # noqa: E402

TOKEN = 'token-de-teste-da-tv-0123456789abcdef'


@pytest.fixture
def modulo(monkeypatch):
    import app as modulo
    from armazenamento import Armazenamento
    from werkzeug.security import generate_password_hash
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db')))
    modulo.DB.salvar_usuario('ANA', 'Ana', generate_password_hash('segredo123'))
    monkeypatch.setenv('MAPA_TV_TOKEN', TOKEN)
    freios = []
    monkeypatch.setattr(modulo.time, 'sleep', lambda s: freios.append(s))
    modulo.freios = freios
    agora = datetime.now()
    frota = [_veiculo(telefone='5519991234567', celular_ok=True, posicao_em=agora),
             _veiculo('INA1T00', motorista='MARIA INATIVA', motorista_ativo=False, posicao_em=agora)]
    monkeypatch.setattr(modulo, '_leituras_da_frota', lambda chaves=None: {
        'frota': (frota, agora), 'pvs': ({}, agora), 'janelas': (JANELAS, agora)})
    return modulo


def _tv(modulo):
    """Cliente com a sessão de TV aberta pelo token."""
    c = modulo.app.test_client()
    r = c.get(f'/mapa?tv=1&token={TOKEN}')
    assert r.status_code == 302 and r.headers['Location'] == '/mapa?tv=1'  # o token sai do enderecoço
    return c


def _auditoria(modulo, acao):
    with modulo.DB.conexao() as db:
        return [dict(l) for l in db.execute('SELECT usuario, detalhe FROM auditoria WHERE acao = ?', (acao,)).fetchall()]


def test_token_certo_abre_so_o_modo_tv(modulo):
    c = _tv(modulo)
    assert c.get('/mapa?tv=1').status_code == 200
    r = c.get('/mapa')  # sem ?tv=1: a sessão de TV só abre o modo TV
    assert r.status_code == 302 and r.headers['Location'] == '/mapa?tv=1'
    assert c.get('/api/mapa/frota').status_code == 200
    assert _auditoria(modulo, 'tv_entrou')[0]['usuario'] == 'TV'
    assert TOKEN not in json.dumps(_auditoria(modulo, 'tv_entrou'))
    # a sessão da TV dura 30 dias (a dos usuários continua 12 h)
    validade = c.get_cookie('session').expires
    assert validade - datetime.now(validade.tzinfo) > timedelta(days=29)


def test_token_errado_responde_igual_a_sem_login(modulo):
    sem_login = modulo.app.test_client().get('/mapa?tv=1')
    c = modulo.app.test_client()
    errado = c.get('/mapa?tv=1&token=' + 'x' * len(TOKEN))
    assert (errado.status_code, errado.headers['Location']) == (sem_login.status_code, sem_login.headers['Location'])
    assert 'token' not in errado.headers['Location'] and 'tv%3D1' in errado.headers['Location']
    assert modulo.freios == [1]  # o mesmo freio do login
    recusas = _auditoria(modulo, 'tv_token_recusado')
    assert len(recusas) == 1 and 'xxxx' not in json.dumps(recusas)  # o token tentado nunca é gravado
    assert c.get('/api/mapa/frota').status_code == 401  # nada foi liberado


@pytest.mark.parametrize('valor', ['', 'curto-demais-123456789'])
def test_sem_token_no_env_o_acesso_por_token_fica_desligado(modulo, monkeypatch, valor):
    monkeypatch.setenv('MAPA_TV_TOKEN', valor)
    c = modulo.app.test_client()
    r = c.get(f'/mapa?tv=1&token={valor}')
    assert r.status_code == 302 and r.headers['Location'].startswith('/login')
    assert c.get('/api/mapa/frota').status_code == 401
    assert c.get('/mapa?tv=1').headers['Location'].startswith('/login')
    assert len(_auditoria(modulo, 'tv_token_recusado')) == 1


def test_trocar_o_token_derruba_a_tv_aberta(modulo, monkeypatch):
    c = _tv(modulo)
    monkeypatch.setenv('MAPA_TV_TOKEN', TOKEN + '-novo')
    assert c.get('/api/mapa/frota').status_code == 401
    monkeypatch.delenv('MAPA_TV_TOKEN')
    assert c.get('/api/mapa/frota').status_code == 401


def test_sessao_de_tv_nao_abre_o_resto(modulo):
    c = _tv(modulo)
    post = {'headers': {'X-Requested-With': 'pedidos-email'}, 'json': {'placa': 'ABC1D23'}}
    assert c.post('/api/carga/1/veiculo', **post).status_code == 401
    assert c.post('/api/carga/1/gerar-pv', **post).status_code == 401
    for rota in ('/api/carga/1/sugestoes', '/api/mapa/rastro/ABC1D23', '/api/mapa/rota/ABC1D23', '/api/mapa/trecho?de=-23,-47&para=-23,-46',
                 '/api/mapa/cercas', '/api/mapa/veiculo/ABC1D23/cargas', '/api/recentes', '/api/fila', '/api/veiculos', '/api/frotas'):
        assert c.get(rota).status_code == 401, rota
    for tela in ('/', '/encaixe', '/veiculos', '/mensagem/1', '/pv/1/ordem-coleta.pdf'):
        r = c.get(tela)
        assert r.status_code == 302 and r.headers['Location'].startswith('/login'), tela
    # leitura da TV com POST também não (a TV só lê)
    assert c.post('/api/mapa/frota', headers={'X-Requested-With': 'pedidos-email'}).status_code in (401, 405)


def test_tv_recebe_a_frota_sem_dados_pessoais(modulo):
    c = _tv(modulo)
    r = c.get('/api/mapa/frota')
    texto = r.get_data(as_text=True)
    for pessoal in ('JOAO', 'MARIA', '99123', '5519991234567', 'cod_motorista'):
        assert pessoal not in texto, pessoal
    v = {x['placa']: x for x in r.get_json()['veiculos']}
    assert v['ABC1D23']['motorista'] is None and v['ABC1D23']['contato'] is None and v['ABC1D23']['status'] == 'livre'
    # bloqueios e avisos (CNH, MOPP, checklist: datas do motorista) não vão para a TV, que não mostra "Pedem atenção"
    assert all('bloqueios' not in x and 'avisos' not in x for x in v.values())
    assert 'inativo' not in texto and 'CNH' not in texto
    # quem está logado continua recebendo motorista e celular (fora do ?tv=1)
    u = modulo.app.test_client()
    u.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    logado = {x['placa']: x for x in u.get('/api/mapa/frota').get_json()['veiculos']}
    assert logado['ABC1D23']['motorista'] == 'JOAO SILVA' and logado['ABC1D23']['contato']['tel'] == '5519991234567'
    assert 'JOAO' not in u.get('/api/mapa/frota?tv=1').get_data(as_text=True)  # telão de quem está logado: igual à TV


def test_tv_recebe_as_coletas_sem_motorista_nem_quem_pos_a_placa(modulo, monkeypatch):
    from test_mapa import _linha_veiculos
    pedidos = []

    def linhas_veiculos(periodo, pedidas=None):
        pedidos.append((periodo['dias'], pedidas))
        return [{'id': i, 'proposta': {}} for i in (1, 5)], [_linha_veiculos(1), _linha_veiculos(5, placa='ABC1D23')], True
    monkeypatch.setattr(modulo, '_linhas_veiculos', linhas_veiculos)
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: type('C', (), {'close': lambda self: None})())
    monkeypatch.setattr(sg, 'PICKUPS', set())
    monkeypatch.setattr(mapa, 'coordenadas_clientes', lambda conn, codigos: {})
    modulo.DB.auditar('ANA', 'veiculo', 1, 5, {'placa': 'ABC1D23'})
    c = _tv(modulo)
    r = c.get('/api/mapa/coletas?dias=300&carga=99')
    texto = r.get_data(as_text=True)
    assert r.status_code == 200 and 'JOAO' not in texto and 'Ana' not in texto and 'placa_por' not in texto
    assert {x['id'] for x in r.get_json()['coletas']} == {1, 5}
    assert pedidos == [(modulo.tela.PERIODO_PADRAO, [])]  # a TV não escolhe período nem pede carga fora dele


def test_tv_por_cookie_antigo(modulo, monkeypatch):
    """A sessão de TV vale 30 dias desde a última leitura; a de usuário continua valendo só 12 h."""
    import itsdangerous.timed as timed
    import time as relogio
    serializador = modulo.app.session_interface.get_signing_serializer(modulo.app)

    def cookie(dados, horas_atras):
        with monkeypatch.context() as m:
            m.setattr(timed.TimestampSigner, 'get_timestamp', lambda self: int(relogio.time() - horas_atras * 3600))
            return serializador.dumps(dados)
    usuario = modulo.DB.usuario('ANA')
    de_usuario = {'usuario': 'ANA', 'nome': 'Ana', 'marca': modulo._marca_senha(usuario), '_permanent': True}
    de_tv = {'tv': modulo._marca_tv(TOKEN), '_permanent': True}
    for dados, horas, esperado in ((de_usuario, 1, 200), (de_usuario, 13, 401), (de_tv, 13, 200), (de_tv, 24 * 29, 200),
                                   (de_tv, 24 * 31, 401)):
        c = modulo.app.test_client()
        c.set_cookie('session', cookie(dados, horas))
        assert c.get('/api/mapa/frota').status_code == esperado, (dados, horas)


def test_logado_com_token_segue_com_o_proprio_login(modulo):
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    r = c.get('/mapa?tv=1&token=qualquer-coisa')
    assert r.status_code == 302 and r.headers['Location'] == '/mapa?tv=1' and modulo.freios == []
    assert c.get('/api/fila').status_code != 401  # continua logado (não virou sessão de TV)


def test_login_volta_para_a_tela_com_a_query(modulo):
    r = modulo.app.test_client().get('/mapa?tv=1&base=CAMPINAS')
    assert r.headers['Location'] == '/login?proximo=/mapa?tv%3D1%26base%3DCAMPINAS'


@pytest.mark.parametrize('proximo, destino', [
    ('/mapa?tv=1&base=CAMPINAS', '/mapa?tv=1&base=CAMPINAS'),
    ('/\t/outro-site.com', '/'),  # o navegador apaga o tab: "//outro-site.com" seria outro site
    ('/\n/outro-site.com', '/'),  # quebra de linha no Location dava erro 500
    ('//outro-site.com', '/'),
    ('/\\outro-site.com', '/'),
])
def test_login_so_volta_para_endereco_do_proprio_sistema(modulo, proximo, destino):
    r = modulo.app.test_client().post('/login', query_string={'proximo': proximo}, data={'login': 'ANA', 'senha': 'segredo123'})
    assert r.status_code == 302 and r.headers['Location'] == destino
