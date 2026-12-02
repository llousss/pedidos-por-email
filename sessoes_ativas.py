"""Quem está usando o sistema agora, para a aba "Usuários ativos" do painel do servidor.

Arquivo idêntico em todos os sistemas com login (como o configuracao.py): ao mudar, copiar para os outros.

Guarda só na memória do processo o último acesso de cada usuário logado (por login + IP): nada vai para
disco e reiniciar o sistema zera a lista. A rota GET /_painel/sessoes responde só para quem chama da própria
máquina (o painel, que roda no mesmo servidor); de qualquer outro lugar ela não existe (404). No cadastro do
serviço no painel: "sessoes": {"caminho": "/_painel/sessoes"}.

Uso:
    SESSOES = sessoes_ativas.Sessoes()
    sessoes_ativas.instalar(app, SESSOES)        # registra a rota (endpoint 'painel_sessoes', sem login)
    SESSOES.marcar(login, nome)                  # a cada requisição de quem está logado
    SESSOES.sair(login)                          # no logout
"""
import threading
import time
from datetime import datetime

from flask import abort, jsonify, request

ROTA = '/_painel/sessoes'
ENDPOINT = 'painel_sessoes'
JANELA = 15 * 60  # sem nenhuma requisição nesse tempo, a pessoa sai da lista
_LOCAIS = {'127.0.0.1', '::1', '::ffff:127.0.0.1'}


def _iso(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec='seconds')


class Sessoes:
    def __init__(self, janela=JANELA):
        self.janela = janela
        self._dados = {}
        self._lock = threading.Lock()
        self._limpeza = 0.0

    def marcar(self, login, nome=''):
        """Registra a requisição atual (IP, navegador e página saem do request do Flask)."""
        if not login or request.endpoint in ('static', ENDPOINT):
            return
        ip = request.remote_addr or '?'
        agora = time.time()
        with self._lock:
            if agora - self._limpeza > 60:  # sem o painel lendo a rota, quem saiu também precisa sumir
                self._limpeza = agora
                for chave in [k for k, s in self._dados.items() if agora - s['ultimo'] > self.janela]:
                    del self._dados[chave]
            s = self._dados.get((login, ip))
            if not s or agora - s['ultimo'] > self.janela:
                s = self._dados[(login, ip)] = {'login': login, 'ip': ip, 'inicio': agora}
            s['nome'] = nome or ''
            s['navegador'] = (request.headers.get('User-Agent') or '')[:300]
            s['ultimo'] = agora
            # Chamadas de fundo (/api/...) não dizem em que tela a pessoa está; o caminho vai sem a query string.
            if not request.path.startswith('/api/'):
                s['pagina'] = request.path[:200]

    def sair(self, login):
        ip = request.remote_addr or '?'
        with self._lock:
            self._dados.pop((login, ip), None)

    def listar(self):
        limite = time.time() - self.janela
        with self._lock:
            for chave in [k for k, s in self._dados.items() if s['ultimo'] < limite]:
                del self._dados[chave]
            itens = [dict(s) for s in self._dados.values()]
        for s in itens:
            s['inicio'], s['ultimo'] = _iso(s['inicio']), _iso(s['ultimo'])
        return sorted(itens, key=lambda s: s['ultimo'], reverse=True)


def instalar(app, sessoes):
    def painel_sessoes():
        # Só a própria máquina, e nunca algo repassado por um proxy (que chegaria de 127.0.0.1).
        if request.remote_addr not in _LOCAIS or request.headers.get('X-Forwarded-For'):
            abort(404)
        resp = jsonify(ok=True, janela=sessoes.janela, sessoes=sessoes.listar())
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    app.add_url_rule(ROTA, ENDPOINT, painel_sessoes, methods=['GET'])
