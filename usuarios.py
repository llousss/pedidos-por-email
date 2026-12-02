"""Cadastro de operadores da tela (login = usuário do ERP, que vai no INCLUIDO_POR).

    python usuarios.py criar JOANA "Joana Souza"     (pede a senha duas vezes)
    python usuarios.py senha JOANA
    python usuarios.py desativar JOANA
    python usuarios.py ativar JOANA
    python usuarios.py remover JOANA
    python usuarios.py listar

    python usuarios.py json      (para o painel do servidor: um pedido JSON na entrada, resposta JSON na saída)

Contrato do modo json (o painel chama com o python do .venv, na pasta do sistema):
    entrada: {"acao": "listar" | "criar" | "alterar" | "senha" | "ativar" | "desativar" | "remover",
              "login": "JOANA", "nome": "Joana Souza", "senha": "..."}
    saída:   {"ok": true, "usuarios": [{"login", "nome", "ativo", "criado_em"}]}  ou  {"ok": false, "erro": "..."}
A senha vai pela entrada (nunca na linha de comando, que aparece na lista de processos) e nunca volta.
"""
import getpass
import json
import os
import sys

from werkzeug.security import generate_password_hash

import configuracao
from armazenamento import Armazenamento

base_dir = os.path.dirname(os.path.abspath(__file__))
configuracao.carregar(base_dir)
db = Armazenamento(os.environ.get('BANCO_LOCAL') or os.path.join(base_dir, 'prog_carga.db'))

SENHA_MIN = 8
LOGIN_MAX = 20  # campo INCLUIDO_POR do ERP


class Recusado(Exception):
    pass


def _login(texto):
    login = (texto or '').strip().upper()
    if not login:
        raise Recusado('Informe o login (o mesmo usuário do ERP).')
    if len(login) > LOGIN_MAX or not all(c.isalnum() or c in '._-' for c in login):
        raise Recusado(f'Login inválido: até {LOGIN_MAX} letras/números, sem espaço (é o usuário do ERP).')
    return login


def _hash(senha):
    if len(senha or '') < SENHA_MIN:
        raise Recusado(f'A senha precisa de pelo menos {SENHA_MIN} caracteres.')
    return generate_password_hash(senha)


def executar(acao, login=None, nome=None, senha=None):
    """Uma operação sobre os usuários; levanta Recusado com a mensagem para a tela."""
    if acao == 'listar':
        return
    login = _login(login)
    atual = db.usuario(login)
    nome = (nome or '').strip()[:60] or None
    if acao == 'criar':
        if atual:
            raise Recusado(f'O usuário {login} já existe.')
        db.salvar_usuario(login, nome or login, _hash(senha))
        return
    if not atual:
        raise Recusado(f'O usuário {login} não existe.')
    if acao == 'alterar':
        db.salvar_usuario(login, nome or atual['nome'], atual['senha_hash'], atual['ativo'])
    elif acao == 'senha':
        db.salvar_usuario(login, atual['nome'], _hash(senha), atual['ativo'])
    elif acao in ('ativar', 'desativar'):
        db.salvar_usuario(login, atual['nome'], atual['senha_hash'], acao == 'ativar')
    elif acao == 'remover':
        db.remover_usuario(login)  # o histórico (auditoria, INCLUIDO_POR das PCs) guarda o login como texto
    else:
        raise Recusado(f'Ação desconhecida: {acao}')


def modo_json():
    # UTF-8 nos dois sentidos, independente do código de página do Windows de quem chama.
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        pedido = json.loads(sys.stdin.read() or '{}')
        executar(pedido.get('acao'), pedido.get('login'), pedido.get('nome'), pedido.get('senha'))
        print(json.dumps({'ok': True, 'usuarios': db.usuarios()}, ensure_ascii=False))
    except (Recusado, ValueError) as erro:
        print(json.dumps({'ok': False, 'erro': str(erro)}, ensure_ascii=False))
        sys.exit(2)


def pedir_senha():
    senha = getpass.getpass('Senha: ')
    if getpass.getpass('Repita a senha: ') != senha:
        sys.exit('As senhas não conferem.')
    return senha


def main(args):
    if args[:1] == ['json']:
        return modo_json()
    if not args or args[0] not in ('criar', 'senha', 'desativar', 'ativar', 'remover', 'listar'):
        sys.exit(__doc__)
    acao = args[0]
    if acao == 'listar':
        for u in db.usuarios():
            print(f"{u['login']:<20} {u['nome'] or '':<30} {'ativo' if u['ativo'] else 'desativado'}")
        return
    if len(args) < 2:
        sys.exit(__doc__)
    try:
        executar(acao, args[1], args[2] if len(args) > 2 else None,
                 pedir_senha() if acao in ('criar', 'senha') else None)
    except Recusado as erro:
        sys.exit(str(erro))
    print('Pronto.')


if __name__ == '__main__':
    main(sys.argv[1:])
