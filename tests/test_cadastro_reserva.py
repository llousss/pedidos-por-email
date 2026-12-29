"""Cadastrar reserva a carga ("Gravando…"): se o ERP cair, a carga precisa voltar para a fila."""
import os
import tempfile

import pyodbc
import pytest

from test_tela import H, ALFA, _msg, _proposta


class Conexao:
    def __init__(self, erro_ao_fechar=None):
        self.erro_ao_fechar, self.fechou = erro_ao_fechar, False

    def close(self):
        self.fechou = True
        if self.erro_ao_fechar:
            raise self.erro_ao_fechar


QUEDA = pyodbc.OperationalError('08S01', 'Communication link failure')


@pytest.fixture(scope='module')
def tela_real():
    """App fora do modo simulação, com banco local próprio. O ERP é sempre falso."""
    import app as modulo
    from armazenamento import Armazenamento
    from werkzeug.security import generate_password_hash
    pasta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    mp = pytest.MonkeyPatch()
    mp.setattr(modulo, 'DB', Armazenamento(os.path.join(pasta.name, 'reserva.db')))
    mp.setattr(modulo, 'SIMULACAO', False)
    mp.setattr(modulo, 'Resolvedor', lambda *a, **k: object())
    mp.setattr(modulo, '_aprender', lambda *a, **k: None)
    modulo.DB.salvar_usuario('RESERVA', 'Reserva', generate_password_hash('x'))
    cliente = modulo.app.test_client()
    cliente.post('/login', data={'login': 'RESERVA', 'senha': 'x'})
    cliente.modulo = modulo
    yield cliente
    mp.undo()
    pasta.cleanup()


@pytest.fixture
def carga(tela_real):
    db = tela_real.modulo.DB
    msg = _msg(ALFA)
    msg.message_id = f'<reserva-{os.urandom(4).hex()}>'
    mensagem_id, _ = db.salvar_mensagem(msg, 'pronta', remetente_id=tela_real.modulo.CFG['remetentes'][0]['id'])
    db.substituir_cargas(mensagem_id, [({'ref_cliente': '1'}, _proposta(ref_cliente='1'))])
    return db.cargas(mensagem_id)[0]['id']


def _cadastrar(tela_real, carga):
    resposta = tela_real.post(f'/api/carga/{carga}/cadastrar', json={}, headers=H)
    return resposta, tela_real.modulo.DB.carga(carga)


def test_erp_fora_do_ar_nao_prende_a_carga(tela_real, carga, monkeypatch):
    def fora():
        raise QUEDA
    monkeypatch.setattr(tela_real.modulo, 'conectar_erp', fora)
    resposta, depois = _cadastrar(tela_real, carga)
    assert depois['status'] == 'pendente'
    assert resposta.status_code == 503 and 'ERP' in resposta.get_json()['erro']


def test_conexao_cai_no_meio_e_o_close_falha(tela_real, carga, monkeypatch):
    def gravar(*a, **k):
        raise QUEDA
    monkeypatch.setattr(tela_real.modulo, 'conectar_erp', lambda: Conexao(QUEDA))
    monkeypatch.setattr(tela_real.modulo.programacao, 'gravar', gravar)
    resposta, depois = _cadastrar(tela_real, carga)
    assert depois['status'] == 'pendente'
    assert resposta.status_code == 500 and 'recusou a gravação' in resposta.get_json()['erro']


def test_gravou_e_o_close_falha_fica_cadastrada(tela_real, carga, monkeypatch):
    """A PC já está no ERP: perder o número aqui faria o operador cadastrar de novo."""
    monkeypatch.setattr(tela_real.modulo, 'conectar_erp', lambda: Conexao(QUEDA))
    monkeypatch.setattr(tela_real.modulo.programacao, 'gravar', lambda *a, **k: (900128, None))
    resposta, depois = _cadastrar(tela_real, carga)
    assert (depois['status'], depois['codigo_prc']) == ('cadastrada', 900128)
    assert resposta.status_code == 200


def test_carga_de_outro_operador_continua_reservada(tela_real, carga, monkeypatch):
    conexao = Conexao()
    monkeypatch.setattr(tela_real.modulo, 'conectar_erp', lambda: conexao)
    monkeypatch.setattr(tela_real.modulo.DB, 'reservar_carga', lambda *a: False)
    tela_real.modulo.DB.atualizar_carga(carga, usuario='ANA')
    resposta, depois = _cadastrar(tela_real, carga)
    assert resposta.status_code == 409 and depois['usuario'] == 'ANA'
    assert conexao.fechou
