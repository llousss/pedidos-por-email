"""Rota /_painel/sessoes (sessoes_ativas.py): o painel do servidor vê quem está logado agora."""
import os
import tempfile


def test_painel_ve_quem_esta_logado(monkeypatch):
    import app as modulo
    from werkzeug.security import generate_password_hash
    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 's.db')))
    modulo.DB.salvar_usuario('PEDRO', 'Pedro Souza', generate_password_hash('segredo123'))
    modulo.SESSOES._dados.clear()
    painel = modulo.app.test_client()
    assert painel.get('/_painel/sessoes').get_json()['sessoes'] == []  # sem login: a rota é só local

    c = modulo.app.test_client()
    c.post('/login', data={'login': 'PEDRO', 'senha': 'segredo123'})
    assert c.get('/', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Edg/130.0'}).status_code == 200
    assert c.get('/api/fila', headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0) Edg/130.0'}).status_code == 200
    [s] = painel.get('/_painel/sessoes').get_json()['sessoes']
    assert (s['login'], s['nome'], s['ip'], s['pagina']) == ('PEDRO', 'Pedro Souza', '127.0.0.1', '/')
    assert 'Edg/130.0' in s['navegador'] and s['inicio'] <= s['ultimo']

    assert painel.get('/_painel/sessoes', environ_base={'REMOTE_ADDR': '203.0.113.5'}).status_code == 404
    assert painel.get('/_painel/sessoes', headers={'X-Forwarded-For': '203.0.113.5'}).status_code == 404

    c.get('/sair')
    assert painel.get('/_painel/sessoes').get_json()['sessoes'] == []
