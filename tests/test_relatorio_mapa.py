"""Relatório de uso do mapa (F6): /relatorios/mapa lê só a auditoria do SQLite local."""
import json
import os
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import relatorio_mapa as rel  # noqa: E402
from test_mapa_tv import TOKEN, _tv, modulo  # noqa: E402,F401  (fixture da TV)
from test_veiculos import H, tela_veiculos  # noqa: E402,F401  (fixture da tela Veículos)

HOJE = date(2026, 11, 26)


def _mov(i, quando, acao, carga, usuario='ANA', **detalhe):
    return {'id': i, 'quando': quando, 'usuario': usuario, 'acao': acao, 'carga_id': carga, 'nome': None,
            'detalhe': json.dumps(detalhe) if detalhe else None}


def _acesso(quando, usuario='ANA', acao='abriu_mapa', nome=None, **detalhe):
    return {'quando': quando, 'usuario': usuario, 'acao': acao, 'nome': nome, 'detalhe': json.dumps(detalhe)}


def test_periodo_so_aceita_7_30_90():
    assert [rel.dias_do_periodo(v) for v in ('30', 90, 'x', None, '15', '-7')] == [30, 90, 7, 7, 7, 7]
    assert rel.inicio_do_periodo(7, HOJE) == '2026-11-20'  # hoje e os 6 dias anteriores


def test_segundos_ate_escolher_ignora_valor_estranho():
    assert rel.segundos_ate_escolher(42.4) == 42
    assert rel.segundos_ate_escolher(0) == 0
    for ruim in (-1, 2 * 3600 + 1, True, '30', None, float('nan'), [3]):
        assert rel.segundos_ate_escolher(ruim) is None


def test_escolhas_por_origem_posicao_e_tempo():
    movimentos = [
        # carga 1: placa antes do período (não conta) e troca no período pelo mapa (2º do ranking, 40 s)
        _mov(1, '2026-11-10T09:00:00', 'veiculo', 1, placa='AAA1A11'),
        _mov(2, '2026-11-21T09:00:00', 'veiculo', 1, placa='BBB2B22'),
        _mov(3, '2026-11-21T09:00:00', 'encaixe_usou', 1, placa='BBB2B22', origem='mapa', posicao=2, segundos=40),
        # carga 1: só a saída mudou (mesma placa): não é escolha
        _mov(4, '2026-11-21T09:05:00', 'veiculo', 1, placa='BBB2B22'),
        # carga 2: Encaixe, 1º, e desfeita 30 s depois; depois a tela Veículos põe outra placa
        _mov(5, '2026-11-22T10:00:00', 'veiculo', 2, placa='CCC3C33'),
        _mov(6, '2026-11-22T10:00:00', 'encaixe_usou', 2, placa='CCC3C33', posicao=1, segundos=200),  # antigo: sem origem
        _mov(7, '2026-11-22T10:00:30', 'tirou_veiculo', 2),
        _mov(8, '2026-11-22T11:00:00', 'veiculo', 2, usuario='BIA', placa='DDD4D44'),
        # carga 3: mapa, fora do top 8, tempo absurdo gravado à mão (ignorado)
        _mov(9, '2026-11-23T08:00:00', 'veiculo', 3, placa='EEE5E55'),
        _mov(10, '2026-11-23T08:00:00', 'encaixe_usou', 3, placa='EEE5E55', origem='mapa', posicao=12, segundos=99999),
        # carga 4: tirada muito depois: não é "desfeita logo depois"
        _mov(11, '2026-11-24T08:00:00', 'veiculo', 4, placa='FFF6F66'),
        _mov(12, '2026-11-24T09:00:00', 'tirou_veiculo', 4),
    ]
    r = rel.resumir([], movimentos, 7, HOJE)
    e = r['escolhas']
    assert e['total'] == 5 and e['desfeitas'] == 1
    mapa, encaixe, veiculos = e['origens']
    assert (mapa['total'], encaixe['total'], veiculos['total']) == (2, 1, 2)
    assert (mapa['pct'], veiculos['ranking']) == (40, False)
    assert encaixe['desfeitas'] == 1 and mapa['desfeitas'] == 0
    assert {p['rotulo']: p['n'] for p in mapa['posicoes']} == {'1º': 0, '2º': 1, '3º': 0, '4º a 8º': 0, 'Fora dos 8 primeiros': 1}
    assert {p['rotulo']: p['n'] for p in encaixe['posicoes']}['1º'] == 1
    assert (mapa['medidos'], mapa['mediana'], mapa['mediana_texto']) == (1, 40, '40 s')
    assert {t['rotulo']: t['n'] for t in encaixe['tempos']}['1 a 3 min'] == 0  # 200 s = 3 a 10 min
    assert {t['rotulo']: t['n'] for t in encaixe['tempos']}['3 a 10 min'] == 1
    assert [(q['usuario'], q['mapa'], q['encaixe'], q['veiculos']) for q in e['quem']] == [('ANA', 2, 1, 1), ('BIA', 0, 0, 1)]


def test_sem_nada_no_periodo():
    r = rel.resumir([], [], 30, HOJE)
    assert r['escolhas']['total'] == 0 and r['escolhas']['origens'][0]['mediana_texto'] == '—'
    assert r['acessos']['pessoas'] == [] and r['tv'] == {'dias': 0, 'entradas': 0, 'recusadas': 0, 'ultima': None, 'ultima_texto': ''}


def test_acessos_por_pessoa_dia_e_tv():
    acessos = [
        _acesso('2026-11-24T08:00:00', nome='Ana', tv=False), _acesso('2026-11-25T08:00:00', nome='Ana', tv=False),
        _acesso('2026-11-25T08:30:00', nome='Ana', tv=False),  # outro navegador no mesmo dia
        _acesso('2026-11-25T09:00:00', usuario='BIA', tv=True),
        _acesso('2026-11-26T04:05:00', usuario='TV', tv=True),
        _acesso('2026-11-26T04:00:00', usuario='TV', acao='tv_entrou'),
        _acesso('2026-11-26T04:01:00', usuario='TV', acao='tv_token_recusado'),
    ]
    r = rel.resumir(acessos, [], 7, HOJE)
    assert [(p['usuario'], p['nome'], p['dias'], p['aberturas']) for p in r['acessos']['pessoas']] == [
        ('ANA', 'Ana', 2, 3), ('BIA', 'BIA', 1, 1)]
    assert r['acessos']['pessoas'][0]['ultimo_texto'] == '25/11 às 08:30'
    assert [(d['rotulo'], d['pessoas'], d['tv']) for d in r['acessos']['dias']] == [
        ('qui 26/11', 0, True), ('qua 25/11', 2, False), ('ter 24/11', 1, False)]
    assert (r['tv']['dias'], r['tv']['entradas'], r['tv']['recusadas']) == (1, 1, 1)


def test_usar_grava_o_tempo_desde_que_a_carga_foi_aberta(tela_veiculos):
    import app as modulo
    c = tela_veiculos
    base = {'posicao': 1, 'nota': 90, 'primeiras': ['ABC1D23']}
    for placa, aberta in (('ABC1D23', 37.6), ('CAV1A11', -5), ('ABC1D23', 10 ** 7), ('CAV1A11', 'muito')):
        r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': placa, 'encaixe': {**base, 'origem': 'mapa', 'aberta_ha': aberta}},
                   headers=H)
        assert r.status_code == 200
    with modulo.DB.conexao() as db:
        usos = [json.loads(l['detalhe']) for l in db.execute(
            "SELECT detalhe FROM auditoria WHERE acao = 'encaixe_usou' AND carga_id = ? ORDER BY id", (c.carga_id,))]
    assert [u['segundos'] for u in usos] == [38, None, None, None]
    # e o relatório lê do banco: 4 trocas de placa pelo mapa, uma com tempo
    acessos, movimentos = rel.ler(modulo.DB, rel.inicio_do_periodo(7))
    r = rel.resumir(acessos, movimentos, 7)
    assert r['escolhas']['origens'][0]['total'] == 4 and r['escolhas']['origens'][0]['medidos'] == 1


def test_indice_da_auditoria_por_acao():
    from armazenamento import Armazenamento
    db = Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db'))
    with db.conexao() as c:
        indices = {l['name'] for l in c.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'auditoria'")}
        plano = ' '.join(l['detail'] for l in c.execute(
            "EXPLAIN QUERY PLAN SELECT quando FROM auditoria WHERE acao = 'abriu_mapa' AND quando >= ?", ('2026-11-01',)))
    assert {'ix_auditoria_carga', 'ix_auditoria_acao'} <= indices and 'ix_auditoria_acao' in plano


def test_relatorio_so_com_login_e_nunca_para_a_tv(modulo):  # noqa: F811
    sem_login = modulo.app.test_client()
    r = sem_login.get('/relatorios/mapa')
    assert r.status_code == 302 and '/login' in r.headers['Location']
    tv = _tv(modulo)
    assert tv.get('/mapa?tv=1').status_code == 200  # a sessão de TV está valendo...
    r = tv.get('/relatorios/mapa?dias=30')
    assert r.status_code == 302 and '/login' in r.headers['Location']  # ...mas não abre o relatório
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    c.get('/mapa')
    r = c.get('/relatorios/mapa?dias=30')
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'Uso do mapa' in html and 'nos últimos 30 dias' in html
    assert 'Ainda sem escolhas pelo mapa nos últimos 30 dias.' in html
    assert '1 dia com a TV mostrando o mapa' in html.replace('<b>', '').replace('</b>', '')
    assert TOKEN not in html
