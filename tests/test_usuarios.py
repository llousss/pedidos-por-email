"""usuarios.py json: o contrato que o painel do servidor usa para criar/alterar/remover operadores."""
import json
import os
import subprocess
import sys
import tempfile

PASTA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pedido(banco, **pedido):
    r = subprocess.run([sys.executable, 'usuarios.py', 'json'], cwd=PASTA, input=json.dumps(pedido), capture_output=True,
                       text=True, encoding='utf-8', env={**os.environ, 'BANCO_LOCAL': banco}, timeout=60)
    return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])


def test_ciclo_completo_pelo_painel():
    banco = os.path.join(tempfile.mkdtemp(), 'u.db')
    codigo, r = _pedido(banco, acao='criar', login='maria', nome='Maria Silva', senha='segredo123')
    assert codigo == 0 and r['usuarios'] == [{'login': 'MARIA', 'nome': 'Maria Silva', 'ativo': 1, 'criado_em': r['usuarios'][0]['criado_em']}]
    assert 'senha' not in json.dumps(r) and 'hash' not in json.dumps(r)
    assert _pedido(banco, acao='criar', login='MARIA', senha='outra1234')[1] == {'ok': False, 'erro': 'O usuário MARIA já existe.'}
    assert _pedido(banco, acao='senha', login='MARIA', senha='curta')[0] == 2
    assert _pedido(banco, acao='alterar', login='MARIA', nome='Maria S.')[1]['usuarios'][0]['nome'] == 'Maria S.'
    assert _pedido(banco, acao='desativar', login='MARIA')[1]['usuarios'][0]['ativo'] == 0
    assert _pedido(banco, acao='ativar', login='MARIA')[1]['usuarios'][0]['ativo'] == 1
    assert _pedido(banco, acao='remover', login='MARIA')[1]['usuarios'] == []
    assert not _pedido(banco, acao='senha', login='NINGUEM', senha='segredo123')[1]['ok']
    assert not _pedido(banco, acao='criar', login='com espaco', senha='segredo123')[1]['ok']


def test_sessao_cai_quando_a_senha_muda_ou_desativa(monkeypatch):
    import app as modulo
    from werkzeug.security import generate_password_hash
    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 's.db')))
    modulo.DB.salvar_usuario('PEDRO', 'Pedro', generate_password_hash('segredo123'))
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'PEDRO', 'senha': 'segredo123'})
    assert c.get('/api/fila').status_code == 200
    modulo.DB.salvar_usuario('PEDRO', 'Pedro', generate_password_hash('nova-senha-1'))  # trocada no painel
    assert c.get('/api/fila').status_code == 401
    c.post('/login', data={'login': 'PEDRO', 'senha': 'nova-senha-1'})
    assert c.get('/api/fila').status_code == 200
    modulo.DB.salvar_usuario('PEDRO', 'Pedro', modulo.DB.usuario('PEDRO')['senha_hash'], ativo=False)
    assert c.get('/api/fila').status_code == 401
