"""Desempenho do mapa (F5): cache curto compartilhado (/api/mapa/coletas, /rastro, rotas) e o limite do OSRM."""
import os
import sys
import tempfile
import threading
import time

import pyodbc
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mapa  # noqa: E402
import sugestao as sg  # noqa: E402
from test_mapa import _linha_veiculos  # noqa: E402
from test_mapa_tv import TOKEN  # noqa: E402


# ---- mapa.CacheCurto
class _EventoContado(threading.Event):
    """Evento que anota quem já está esperando nele (para o teste não depender de um sleep)."""
    def __init__(self):
        super().__init__()
        self.esperando = []

    def wait(self, timeout=None):
        self.esperando.append(1)
        return super().wait(timeout)


class _LeituraContada(mapa._Leitura):
    __slots__ = ()

    def __init__(self):
        super().__init__()
        self.pronta = _EventoContado()


def _esperar_na_fila(cache, quantos, chave='a', limite=10):
    """Espera os outros pedidos chegarem e ficarem esperando a leitura em andamento (antes era sleep(0.1): numa máquina
    lenta uma thread que chegasse depois da leitura terminar faria uma leitura nova e o teste falharia à toa)."""
    fim = time.monotonic() + limite
    while time.monotonic() < fim:
        leitura = cache._lendo.get(chave)
        if leitura is not None and len(leitura.pronta.esperando) >= quantos:
            return
        time.sleep(0.005)
    raise AssertionError(f'os {quantos} pedidos não chegaram a esperar a leitura em {limite} s')


def test_cache_guarda_ate_vencer_e_invalidar_descarta(monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(mapa.time, 'monotonic', lambda: agora[0])
    cache, lidas = mapa.CacheCurto(), []
    ler = lambda: lidas.append(1) or len(lidas)  # noqa: E731
    assert cache.obter('a', 60, ler) == 1
    assert cache.obter('a', 60, ler) == 1 and len(lidas) == 1
    agora[0] += 61
    assert cache.obter('a', 60, ler) == 2  # venceu: lê de novo
    cache.invalidar()
    assert cache.obter('a', 60, ler) == 3


def test_cache_nao_guarda_erro_nem_o_que_a_validade_recusa():
    cache, lidas = mapa.CacheCurto(), []

    def falha():
        lidas.append('x')
        raise pyodbc.Error('ERP fora')
    for _ in range(2):
        with pytest.raises(pyodbc.Error):
            cache.obter('a', 60, falha)
    assert len(lidas) == 2  # o erro não ficou guardado
    assert cache.obter('b', lambda v: 0 if v is None else 60, lambda: lidas.append('n')) is None
    cache.obter('b', lambda v: 0 if v is None else 60, lambda: lidas.append('n'))
    assert lidas.count('n') == 2  # validade 0: não guarda


def test_cache_leitura_de_antes_da_gravacao_nao_fica_guardada():
    cache, lidas = mapa.CacheCurto(), []

    def ler_e_alguem_grava():
        lidas.append(1)
        if len(lidas) == 1:
            cache.invalidar()  # outra thread gravou enquanto esta lia
        return len(lidas)
    assert cache.obter('a', 60, ler_e_alguem_grava) == 1
    assert cache.obter('a', 60, ler_e_alguem_grava) == 2  # a 1ª leitura não foi guardada
    assert cache.obter('a', 60, ler_e_alguem_grava) == 2


def test_cache_uma_leitura_por_chave_ao_mesmo_tempo(monkeypatch):
    monkeypatch.setattr(mapa, '_Leitura', _LeituraContada)
    cache, lidas = mapa.CacheCurto(), []
    liberar = threading.Event()

    def lenta():
        lidas.append(1)
        liberar.wait(10)
        return 'frota'
    resultados = []
    threads = [threading.Thread(target=lambda: resultados.append(cache.obter('a', 60, lenta))) for _ in range(4)]
    for t in threads:
        t.start()
    _esperar_na_fila(cache, 3)
    liberar.set()
    for t in threads:
        t.join(3)
    assert resultados == ['frota'] * 4 and len(lidas) == 1  # quem chegou durante a leitura esperou por ela



def test_cache_quem_esperou_fica_com_o_erro_e_com_o_que_nao_e_guardado(monkeypatch):
    # ERP fora: os pedidos que chegaram durante a leitura não vão ao ERP um atrás do outro (threads presas)
    monkeypatch.setattr(mapa, '_Leitura', _LeituraContada)
    for resultado in ('erro', 'nao_guarda'):
        cache, lidas = mapa.CacheCurto(), []
        liberar = threading.Event()

        def lenta():
            lidas.append(1)
            liberar.wait(10)
            if resultado == 'erro':
                raise pyodbc.Error('ERP fora')
            return 'parcial'
        saidas = []

        def pedir():
            try:
                saidas.append(cache.obter('a', lambda v: 0, lenta))
            except pyodbc.Error:
                saidas.append('erro')
        threads = [threading.Thread(target=pedir) for _ in range(4)]
        for t in threads:
            t.start()
        _esperar_na_fila(cache, 3)
        liberar.set()
        for t in threads:
            t.join(3)
        assert len(lidas) == 1 and saidas == (['erro'] if resultado == 'erro' else ['parcial']) * 4
        liberar.clear()
        assert cache.obter('a', 60, lambda: 'nova') == 'nova'  # nada ficou guardado nem preso


def test_cache_invalidar_durante_a_leitura_quem_chega_depois_le_de_novo():
    cache = mapa.CacheCurto()
    lendo, liberar = threading.Event(), threading.Event()

    def antiga():
        lendo.set()
        liberar.wait(2)
        return 'antes da gravação'
    t = threading.Thread(target=lambda: cache.obter('a', 60, antiga))
    t.start()
    lendo.wait(2)
    cache.invalidar()  # gravou enquanto a 1ª leitura rodava
    assert cache.obter('a', 60, lambda: 'depois da gravação') == 'depois da gravação'  # não esperou a antiga
    liberar.set()
    t.join(3)
    assert cache.obter('a', 60, lambda: 'outra') == 'depois da gravação'  # a antiga não sobrescreveu


def test_osrm_vagas_vem_da_configuracao():
    original = (mapa.OSRM_VAGAS, mapa._vagas_osrm)
    try:
        mapa.configurar_osrm('4')
        assert mapa.OSRM_VAGAS == 4
        mapa.configurar_osrm('abc')
        assert mapa.OSRM_VAGAS == 2
    finally:
        mapa.OSRM_VAGAS, mapa._vagas_osrm = original


# ---- /api/mapa/coletas
@pytest.fixture
def app_coletas(monkeypatch):
    import app as modulo
    from armazenamento import Armazenamento
    from werkzeug.security import generate_password_hash
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db')))
    modulo.DB.salvar_usuario('ANA', 'Ana', generate_password_hash('segredo123'))
    monkeypatch.setenv('MAPA_TV_TOKEN', TOKEN)
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: type('C', (), {'close': lambda self: None})())
    monkeypatch.setattr(sg, 'PICKUPS', set())
    monkeypatch.setattr(mapa, 'coordenadas_clientes', lambda conn, codigos: {})
    leituras = []
    estado = {'placa': None, 'erp_ok': True}

    def linhas_veiculos(periodo, pedidas=None):
        leituras.append(list(pedidas or []))
        return ([{'id': i, 'proposta': {}} for i in (1, 5)],
                [_linha_veiculos(1, placa=estado['placa']), _linha_veiculos(5, placa='ABC1D23')], estado['erp_ok'])
    monkeypatch.setattr(modulo, '_linhas_veiculos', linhas_veiculos)
    modulo.DB.auditar('ANA', 'veiculo', 1, 5, {'placa': 'ABC1D23'})
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    return modulo, c, leituras, estado


def test_coletas_guardadas_para_todos_e_por_carga_pedida(app_coletas):
    modulo, c, leituras, _ = app_coletas
    c.get('/api/mapa/coletas')
    c.get('/api/mapa/coletas')
    outro = modulo.app.test_client()
    outro.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    outro.get('/api/mapa/coletas')
    assert leituras == [[]]  # 3 pedidos, 1 leitura
    c.get('/api/mapa/coletas?carga=9')
    c.get('/api/mapa/coletas?carga=9')
    c.get('/api/mapa/coletas?carga=8,9')
    assert leituras == [[], [9], [8, 9]]  # a carga pedida é parte da chave


def test_gravacao_descarta_as_coletas_guardadas(app_coletas):
    # "Usar" (POST /api/carga/<id>/veiculo) e qualquer outra gravação: a próxima leitura já traz a placa nova
    modulo, c, leituras, estado = app_coletas
    assert c.get('/api/mapa/coletas').get_json()['coletas'][0]['placa'] is None
    estado['placa'] = 'XYZ9W99'
    assert c.get('/api/mapa/coletas').get_json()['coletas'][0]['placa'] is None  # ainda guardado
    c.post('/api/carga/1/descartar', headers={'X-Requested-With': 'pedidos-email'}, json={})  # qualquer POST, deu certo ou não
    assert c.get('/api/mapa/coletas').get_json()['coletas'][0]['placa'] == 'XYZ9W99'
    assert len(leituras) == 2



def test_post_sem_login_nao_descarta_as_coletas(app_coletas):
    modulo, c, leituras, _ = app_coletas
    c.get('/api/mapa/coletas')
    anonimo = modulo.app.test_client()
    anonimo.post('/api/carga/1/descartar', headers={'X-Requested-With': 'pedidos-email'}, json={})
    c.get('/api/mapa/coletas')
    assert len(leituras) == 1


def test_email_lido_em_segundo_plano_descarta_as_coletas(app_coletas, monkeypatch):
    # Gmail/upload: a leitura do e-mail termina depois do POST (ou sem POST nenhum)
    modulo, c, leituras, _ = app_coletas
    c.get('/api/mapa/coletas')
    monkeypatch.setattr(modulo.PROCESSADOR, 'processar', lambda mensagem_id: None)
    modulo.PROCESSADOR._disparar(987654, em_segundo_plano=False)
    c.get('/api/mapa/coletas')
    assert len(leituras) == 2


def test_coletas_sem_resposta_do_erp_nao_ficam_guardadas(app_coletas):
    _, c, leituras, estado = app_coletas
    estado['erp_ok'] = False  # a situação das PCs não veio: a leitura serve agora, mas não fica guardada
    c.get('/api/mapa/coletas')
    c.get('/api/mapa/coletas')
    assert len(leituras) == 2


@pytest.mark.parametrize('tv_primeiro', [True, False])
def test_recorte_da_tv_e_feito_depois_do_cache(app_coletas, tv_primeiro):
    modulo, c, leituras, _ = app_coletas
    tv = modulo.app.test_client()
    tv.get(f'/mapa?tv=1&token={TOKEN}')
    pedidos = [lambda: tv.get('/api/mapa/coletas'), lambda: c.get('/api/mapa/coletas')]
    respostas = [p() for p in (pedidos if tv_primeiro else pedidos[::-1])]
    da_tv, do_usuario = (respostas if tv_primeiro else respostas[::-1])
    assert len(leituras) == 1  # a mesma leitura guardada serve aos dois
    assert 'placa_por' not in da_tv.get_data(as_text=True) and 'JOAO' not in da_tv.get_data(as_text=True)
    assert {x['id']: x for x in do_usuario.get_json()['coletas']}[5]['placa_por']['nome'] == 'Ana'


# ---- /api/mapa/rastro
def test_rastro_guardado_por_placa_e_horas(app_coletas, monkeypatch):
    _, c, _, _ = app_coletas
    lidos = []
    monkeypatch.setattr(mapa, 'rastro', lambda conn, placa, horas: lidos.append((placa, horas)) or {'pontos': [], 'paradas': []})
    for _ in range(2):
        assert c.get('/api/mapa/rastro/abc-1d23?horas=6').get_json()['placa'] == 'ABC1D23'
    c.get('/api/mapa/rastro/ABC1D23?horas=24')
    assert lidos == [('ABC1D23', 6), ('ABC1D23', 24)]


# ---- OSRM: concorrência limitada, timeout curto, "rota aproximada"
def test_osrm_ocupado_fica_em_linha_reta_sem_guardar(app_coletas, monkeypatch):
    _, c, _, _ = app_coletas
    monkeypatch.setattr(mapa, '_vagas_osrm', threading.BoundedSemaphore(1))
    monkeypatch.setattr(mapa, 'OSRM_ESPERA', 0.05)
    consultas = []
    monkeypatch.setattr(mapa.urllib.request, 'urlopen', lambda *a, **k: consultas.append(1) or (_ for _ in ()).throw(OSError('fora')))
    url = '/api/mapa/trecho?de=-23.1,-46.9&para=-23.5,-46.7'
    mapa._vagas_osrm.acquire()  # outra consulta usando a única vaga
    try:
        assert c.get(url).get_json() == {'rota': None, 'aproximada': 'ocupado'}
    finally:
        mapa._vagas_osrm.release()
    assert consultas == []
    assert c.get(url).get_json() == {'rota': None, 'aproximada': 'sem_resposta'}  # a falta de vaga não ficou guardada
    assert consultas == [1]
    c.get(url)
    assert consultas == [1]  # o OSRM fora fica guardado por 1 min (linha reta), sem bater de novo


def test_osrm_devolve_a_vaga_mesmo_com_erro():
    vagas = threading.BoundedSemaphore(1)
    original = mapa._vagas_osrm
    mapa._vagas_osrm = vagas
    try:
        assert mapa.rota_por_estrada([(-22.9, -47.0), (-23.5, -46.6)], 'http://127.0.0.1:9', timeout=1) is None
        assert vagas.acquire(timeout=0)  # a vaga voltou
        vagas.release()
    finally:
        mapa._vagas_osrm = original


def test_osrm_com_timeout_curto():
    assert mapa.OSRM_TIMEOUT <= 3 and mapa.OSRM_VAGAS >= 1
