"""Banco local (SQLite) do sistema: e-mails lidos, propostas, de-para aprendido, usuários e auditoria.

Nada daqui vai para o ERP: o ERP só recebe a programação quando o operador clica em Cadastrar.
"""
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS mensagens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id TEXT NOT NULL UNIQUE,
    origem TEXT NOT NULL,
    gmail_id TEXT,
    remetente TEXT, remetente_nome TEXT, remetente_id TEXT,
    encaminhada_por TEXT,
    assunto TEXT, recebido_em TEXT, corpo TEXT,
    autenticado INTEGER,
    status TEXT NOT NULL,              -- nova | pronta | ignorada | erro | concluida | descartada
    motivo TEXT,                       -- por que foi ignorada / erro
    extrator TEXT, avisos TEXT,
    enviado_por TEXT,                  -- usuário que subiu o arquivo (origem upload)
    criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_mensagens_status ON mensagens (status, recebido_em);
CREATE TABLE IF NOT EXISTS anexos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mensagem_id INTEGER NOT NULL REFERENCES mensagens (id),
    nome TEXT, mime TEXT, conteudo BLOB
);
CREATE TABLE IF NOT EXISTS cargas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mensagem_id INTEGER NOT NULL REFERENCES mensagens (id),
    ordem INTEGER NOT NULL,
    extraido TEXT NOT NULL,            -- JSON do extrator (o que o e-mail diz)
    proposta TEXT NOT NULL,            -- JSON editável na tela
    status TEXT NOT NULL,              -- pendente | cadastrada | descartada
    codigo_prc INTEGER, usuario TEXT, cadastrado_em TEXT,
    atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cargas_mensagem ON cargas (mensagem_id);
CREATE INDEX IF NOT EXISTS ix_cargas_status ON cargas (status);
CREATE TABLE IF NOT EXISTS depara (
    tipo TEXT NOT NULL, cod_remetente INTEGER NOT NULL, chave TEXT NOT NULL,
    valor TEXT NOT NULL, usuario TEXT, atualizado_em TEXT NOT NULL,
    PRIMARY KEY (tipo, cod_remetente, chave)
);
CREATE TABLE IF NOT EXISTS usuarios (
    login TEXT PRIMARY KEY,            -- mesmo login do ERP (vai no INCLUIDO_POR)
    nome TEXT, senha_hash TEXT NOT NULL, ativo INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quando TEXT NOT NULL, usuario TEXT, acao TEXT NOT NULL,
    mensagem_id INTEGER, carga_id INTEGER, detalhe TEXT
);
CREATE INDEX IF NOT EXISTS ix_auditoria_carga ON auditoria (carga_id, acao);
CREATE INDEX IF NOT EXISTS ix_auditoria_acao ON auditoria (acao, quando);  -- relatório de uso do mapa (por período)
CREATE TABLE IF NOT EXISTS estado (chave TEXT PRIMARY KEY, valor TEXT);
"""


def assunto_sem_prefixo(assunto):
    """'RE: ENC: Coleta 05/10' -> 'COLETA 05/10' (para achar a conversa pelo assunto)."""
    texto = re.sub(r'^(\s*((re|res|fw|fwd|enc|tr|aw|wg)\s*:|\[external\])\s*)+', '', assunto or '', flags=re.I)
    return re.sub(r'\s+', ' ', texto).strip().upper()


def agora():
    return datetime.now().isoformat(timespec='seconds')


class Armazenamento:
    def __init__(self, caminho):
        self.caminho = caminho
        self._lock = threading.RLock()
        with self.conexao() as db:
            db.executescript(_ESQUEMA)
            colunas = {l['name'] for l in db.execute('PRAGMA table_info(mensagens)')}
            for coluna, tipo in (('referencias', 'TEXT'), ('conversa_de', 'INTEGER')):
                if coluna not in colunas:  # bancos criados antes: acrescenta sem perder nada
                    db.execute(f'ALTER TABLE mensagens ADD COLUMN {coluna} {tipo}')
            colunas = {l['name'] for l in db.execute('PRAGMA table_info(cargas)')}
            # PV (PROGRAMACAO_VEICULO) gravada por este sistema: no cadastro junto com a PC ou depois, pelo "Gerar PV".
            for coluna, tipo in (('codigo_pv', 'INTEGER'), ('pv_usuario', 'TEXT'), ('pv_em', 'TEXT')):
                if coluna not in colunas:
                    db.execute(f'ALTER TABLE cargas ADD COLUMN {coluna} {tipo}')

    @contextmanager
    def conexao(self):
        with self._lock:
            db = sqlite3.connect(self.caminho, timeout=30)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys = ON')
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise
            finally:
                db.close()

    # -- mensagens ---------------------------------------------------------------------------
    def existe(self, message_id):
        with self.conexao() as db:
            return db.execute('SELECT id FROM mensagens WHERE message_id = ?', (message_id,)).fetchone() is not None

    def salvar_mensagem(self, msg, status, remetente_id=None, motivo=None, gmail_id=None, enviado_por=None):
        """Grava a mensagem e os anexos; devolve o id (ou o id existente, se já estava lá)."""
        with self.conexao() as db:
            linha = db.execute('SELECT id FROM mensagens WHERE message_id = ?', (msg.message_id,)).fetchone()
            if linha:
                return linha['id'], False
            cur = db.execute(
                """INSERT INTO mensagens (message_id, origem, gmail_id, remetente, remetente_nome, remetente_id,
                       encaminhada_por, assunto, recebido_em, corpo, autenticado, status, motivo, enviado_por,
                       referencias, criado_em, atualizado_em)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (msg.message_id, msg.origem, gmail_id, msg.remetente, msg.remetente_nome, remetente_id,
                 msg.encaminhada_por, msg.assunto, msg.data.isoformat(timespec='seconds'), msg.corpo,
                 None if msg.autenticado is None else int(msg.autenticado), status, motivo, enviado_por,
                 json.dumps(getattr(msg, 'referencias', []) or []), agora(), agora()))
            for nome, mime, dados in msg.anexos:
                db.execute('INSERT INTO anexos (mensagem_id, nome, mime, conteudo) VALUES (?, ?, ?, ?)',
                           (cur.lastrowid, nome, mime, dados))
            return cur.lastrowid, True

    def atualizar_mensagem(self, mensagem_id, **campos):
        campos['atualizado_em'] = agora()
        if 'avisos' in campos and not isinstance(campos['avisos'], str):
            campos['avisos'] = json.dumps(campos['avisos'], ensure_ascii=False)
        nomes = ', '.join(f'{k} = ?' for k in campos)
        with self.conexao() as db:
            db.execute(f'UPDATE mensagens SET {nomes} WHERE id = ?', (*campos.values(), mensagem_id))

    def mensagem(self, mensagem_id):
        with self.conexao() as db:
            linha = db.execute('SELECT * FROM mensagens WHERE id = ?', (mensagem_id,)).fetchone()
            if not linha:
                return None
            dados = dict(linha)
            dados['avisos'] = json.loads(dados['avisos']) if dados['avisos'] else []
            dados['anexos'] = [dict(a) for a in db.execute(
                'SELECT id, nome, mime, length(conteudo) AS tamanho FROM anexos WHERE mensagem_id = ?', (mensagem_id,))]
            return dados

    def anexos_completos(self, mensagem_id):
        with self.conexao() as db:
            return [(a['nome'], a['mime'], a['conteudo']) for a in db.execute(
                'SELECT nome, mime, conteudo FROM anexos WHERE mensagem_id = ?', (mensagem_id,))]

    def completar_anexos(self, mensagem_id, anexos):
        """Guarda os anexos que ainda não estão na mensagem (mesmo nome e tamanho); devolve os nomes novos."""
        novos = []
        with self.conexao() as db:
            existentes = {(a['nome'], a['tamanho']) for a in db.execute(
                'SELECT nome, length(conteudo) AS tamanho FROM anexos WHERE mensagem_id = ?', (mensagem_id,))}
            for nome, mime, dados in anexos:
                if (nome, len(dados)) not in existentes:
                    db.execute('INSERT INTO anexos (mensagem_id, nome, mime, conteudo) VALUES (?, ?, ?, ?)',
                               (mensagem_id, nome, mime, dados))
                    existentes.add((nome, len(dados)))
                    novos.append(nome)
        return novos

    def mensagens_gmail_desde(self, data):
        """Mensagens do Gmail recebidas desde `data` (AAAA-MM-DD), com quantas cargas já foram cadastradas."""
        with self.conexao() as db:
            return [dict(l) for l in db.execute(
                """SELECT m.id, m.gmail_id, m.status, m.assunto,
                          (SELECT COUNT(*) FROM cargas c WHERE c.mensagem_id = m.id AND c.status = 'cadastrada') AS cadastradas
                   FROM mensagens m
                   WHERE m.origem = 'gmail' AND m.gmail_id IS NOT NULL AND date(m.recebido_em) >= ?
                     AND m.remetente_id IS NOT NULL AND m.status NOT IN ('descartada', 'concluida')
                   ORDER BY m.id""", (data,))]

    def anexo(self, anexo_id):
        with self.conexao() as db:
            linha = db.execute('SELECT * FROM anexos WHERE id = ?', (anexo_id,)).fetchone()
            return dict(linha) if linha else None

    def mensagens_por_status(self, status):
        with self.conexao() as db:
            return [dict(l) for l in db.execute('SELECT * FROM mensagens WHERE status = ? ORDER BY id', (status,))]

    def fila(self, de, ate):
        """Mensagens recebidas entre as datas `de` e `ate` (AAAA-MM-DD, inclusive) com o resumo das
        cargas, mais recentes primeiro. O que ainda pede ação fora do período não entra aqui: a
        tela avisa pelo `pendentes_fora_do_periodo`."""
        return self._linhas_fila('date(COALESCE(m.recebido_em, m.criado_em)) BETWEEN ? AND ?', (de, ate))

    def buscar_mensagens(self, texto, limite=50):
        """Busca em todo o histórico: cada palavra precisa aparecer no assunto, remetente, corpo ou
        nas cargas (ref./OT, destino, produto, código da PC). Mais recentes primeiro."""
        termos = [t for t in (texto or '').split() if t][:6]
        if not termos:
            return []
        filtro, params = [], []
        for termo in termos:
            like = '%' + termo.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            filtro.append("""(m.assunto LIKE ? ESCAPE '\\' OR m.remetente LIKE ? ESCAPE '\\'
                              OR m.remetente_nome LIKE ? ESCAPE '\\' OR m.corpo LIKE ? ESCAPE '\\'
                              OR EXISTS (SELECT 1 FROM cargas b WHERE b.mensagem_id = m.id
                                         AND (b.extraido LIKE ? ESCAPE '\\' OR b.proposta LIKE ? ESCAPE '\\'
                                              OR CAST(b.codigo_prc AS TEXT) = ?)))""")
            params += [like] * 6 + [termo]
        return self._linhas_fila(' AND '.join(filtro), params, limite)

    def _linhas_fila(self, where, params, limite=None):
        with self.conexao() as db:
            linhas = db.execute(
                f"""SELECT m.id, m.remetente, m.remetente_nome, m.remetente_id, m.assunto, m.recebido_em,
                          m.status, m.motivo, m.extrator, m.origem, m.autenticado, m.encaminhada_por,
                          SUM(CASE WHEN c.status = 'pendente' THEN 1 ELSE 0 END) AS pendentes,
                          SUM(CASE WHEN c.status = 'cadastrada' THEN 1 ELSE 0 END) AS cadastradas,
                          SUM(CASE WHEN c.status = 'descartada' THEN 1 ELSE 0 END) AS descartadas,
                          GROUP_CONCAT(CASE WHEN c.status = 'cadastrada' THEN c.codigo_prc END) AS pcs,
                          COUNT(c.id) AS total
                     FROM mensagens m LEFT JOIN cargas c ON c.mensagem_id = m.id
                    WHERE {where}
                    GROUP BY m.id ORDER BY m.recebido_em DESC, m.id DESC{' LIMIT ' + str(int(limite)) if limite else ''}""",
                tuple(params))
            saida = []
            for l in linhas:
                m = dict(l)
                m['pcs'] = sorted({int(c) for c in (m['pcs'] or '').split(',') if c.strip()})
                saida.append(m)
            return saida

    def pendentes_fora_do_periodo(self, de, ate):
        """E-mails que ainda pedem ação (lendo, erro ou com carga pendente) recebidos fora de `de`..`ate`."""
        with self.conexao() as db:
            linha = db.execute(
                """SELECT COUNT(*) AS n, MIN(date(COALESCE(m.recebido_em, m.criado_em))) AS desde,
                          MAX(date(COALESCE(m.recebido_em, m.criado_em))) AS ate
                     FROM mensagens m
                    WHERE date(COALESCE(m.recebido_em, m.criado_em)) NOT BETWEEN ? AND ?
                      AND (m.status IN ('nova', 'erro')
                           OR (m.status = 'pronta' AND EXISTS (SELECT 1 FROM cargas c
                                                               WHERE c.mensagem_id = m.id AND c.status = 'pendente')))""",
                (de, ate)).fetchone()
            return dict(linha)

    # -- cargas ------------------------------------------------------------------------------
    def conversa(self, mensagem_id, remetente_id, referencias, assunto_base, dias=20):
        """Mensagens anteriores da mesma conversa que já viraram carga.

        Pela cadeia de e-mails (In-Reply-To/References) e, se o cliente não manda esses cabeçalhos,
        pelo mesmo cliente + mesmo assunto sem "RE:/ENC:" nos últimos `dias`.
        """
        with self.conexao() as db:
            achadas = []
            if referencias:
                marcas = ','.join('?' * len(referencias))
                achadas = [l['id'] for l in db.execute(
                    f'SELECT id FROM mensagens WHERE message_id IN ({marcas}) AND id <> ?', (*referencias, mensagem_id))]
            if not achadas and assunto_base:
                for l in db.execute(
                        "SELECT id, assunto FROM mensagens WHERE remetente_id = ? AND id < ? "
                        "AND recebido_em >= datetime('now', 'localtime', ?)", (remetente_id, mensagem_id, f'-{int(dias)} days')):
                    if assunto_sem_prefixo(l['assunto']) == assunto_base:
                        achadas.append(l['id'])
            if not achadas:
                return []
            marcas = ','.join('?' * len(achadas))
            com_carga = [l['mensagem_id'] for l in db.execute(
                f'SELECT DISTINCT mensagem_id FROM cargas WHERE mensagem_id IN ({marcas})', achadas)]
            # a própria conversa pode ter respostas anteriores sem carga que apontam para a original
            for l in db.execute(f'SELECT conversa_de FROM mensagens WHERE id IN ({marcas}) AND conversa_de IS NOT NULL', achadas):
                com_carga.append(l['conversa_de'])
            return sorted(set(com_carga))

    def extraidos_da_conversa(self, ids):
        if not ids:
            return []
        with self.conexao() as db:
            marcas = ','.join('?' * len(ids))
            return [json.loads(l['extraido']) for l in db.execute(
                f'SELECT extraido FROM cargas WHERE mensagem_id IN ({marcas})', ids)]

    def substituir_cargas(self, mensagem_id, cargas):
        """cargas: [(extraido, proposta)]. Só apaga as pendentes (cadastradas ficam como estão)."""
        with self.conexao() as db:
            db.execute("DELETE FROM cargas WHERE mensagem_id = ? AND status = 'pendente'", (mensagem_id,))
            for ordem, (extraido, proposta) in enumerate(cargas, 1):
                db.execute(
                    "INSERT INTO cargas (mensagem_id, ordem, extraido, proposta, status, atualizado_em) "
                    "VALUES (?, ?, ?, ?, 'pendente', ?)",
                    (mensagem_id, ordem, json.dumps(extraido, ensure_ascii=False),
                     json.dumps(proposta, ensure_ascii=False, default=str), agora()))

    def cargas(self, mensagem_id):
        with self.conexao() as db:
            return [self._carga(l) for l in db.execute(
                'SELECT * FROM cargas WHERE mensagem_id = ? ORDER BY ordem', (mensagem_id,))]

    def pcs_com_carga(self, codigos):
        """{CODIGO: mensagem_id} dos CODIGOs de PC que saíram de uma carga daqui (cargas.codigo_prc)."""
        codigos = sorted({int(c) for c in codigos})
        achados = {}
        with self.conexao() as db:
            for inicio in range(0, len(codigos), 500):
                parte = codigos[inicio:inicio + 500]
                achados.update({int(l[0]): l[1] for l in db.execute(
                    'SELECT codigo_prc, mensagem_id FROM cargas WHERE codigo_prc IN ({})'.format(','.join('?' * len(parte))), parte)})
        return achados

    def carga(self, carga_id):
        with self.conexao() as db:
            linha = db.execute('SELECT * FROM cargas WHERE id = ?', (carga_id,)).fetchone()
            return self._carga(linha) if linha else None

    @staticmethod
    def _carga(linha):
        dados = dict(linha)
        dados['extraido'] = json.loads(dados['extraido'])
        dados['proposta'] = json.loads(dados['proposta'])
        return dados

    # Concluída = saiu da fila: cadastrada no ERP ou descartada (o descarte não grava
    # cadastrado_em, então "quando" cai no atualizado_em). E-mail inteiro marcado "Não é
    # programação" fica de fora: vai para Ignoradas.
    _QUANDO = "COALESCE(c.cadastrado_em, c.atualizado_em)"
    _CONCLUIDAS = f"""FROM cargas c JOIN mensagens m ON m.id = c.mensagem_id
                      WHERE c.status IN ('cadastrada', 'descartada', 'gravando') AND m.status <> 'descartada'
                        AND date({_QUANDO}) BETWEEN ? AND ?"""

    def recentes(self, desde, usuario=None, limite=60):
        """PCs gravadas por aqui desde `desde` (pelo cadastro da PC ou da PV, o mais novo), mais novas
        primeiro. Com usuario: só as que ele cadastrou ou a que ele gerou a PV."""
        quem, params = '', [desde]
        if usuario:
            quem, params = ' AND (c.usuario = ? OR c.pv_usuario = ?)', [desde, usuario, usuario]
        with self.conexao() as db:
            linhas = db.execute(
                f"""SELECT * FROM (
                      SELECT c.*, MAX(COALESCE(c.cadastrado_em, ''), COALESCE(c.pv_em, '')) AS quando,
                             m.remetente_id, m.remetente_nome, m.remetente, m.assunto, m.recebido_em, m.extrator,
                             (SELECT COUNT(*) FROM cargas t WHERE t.mensagem_id = c.mensagem_id) AS total_mensagem
                        FROM cargas c JOIN mensagens m ON m.id = c.mensagem_id
                       WHERE c.status = 'cadastrada' AND c.codigo_prc IS NOT NULL)
                     WHERE quando >= ?{quem.replace('c.', '')} ORDER BY quando DESC LIMIT ?""",
                (*params, int(limite)))
            return [self._carga(l) for l in linhas]

    def concluidas(self, de, ate, limite=500):
        """Cargas concluídas no período (pela data do cadastro/descarte), mais recentes primeiro."""
        with self.conexao() as db:
            linhas = db.execute(
                f"""SELECT c.*, {self._QUANDO} AS quando, m.remetente_id, m.remetente_nome, m.remetente,
                           m.assunto, m.recebido_em, m.extrator,
                           (SELECT COUNT(*) FROM cargas t WHERE t.mensagem_id = c.mensagem_id) AS total_mensagem,
                           (SELECT a.detalhe FROM auditoria a WHERE a.carga_id = c.id AND a.acao = 'descartou'
                             ORDER BY a.id DESC LIMIT 1) AS motivo
                    {self._CONCLUIDAS}
                    ORDER BY quando DESC, c.mensagem_id, c.ordem LIMIT ?""", (de, ate, int(limite)))
            return [self._carga(l) for l in linhas]

    def totais_concluidas(self, de, ate):
        """{'cadastradas', 'descartadas', 'mensagens', 'por_usuario': {login: PCs}, 'ultima'} do período."""
        with self.conexao() as db:
            linhas = db.execute(f"""SELECT c.status, c.usuario, COUNT(*) AS n, COUNT(DISTINCT c.mensagem_id) AS msgs,
                                           MAX(c.atualizado_em) AS ultima
                                    {self._CONCLUIDAS} GROUP BY c.status, c.usuario""", (de, ate)).fetchall()
            mensagens = db.execute(f'SELECT COUNT(DISTINCT c.mensagem_id) {self._CONCLUIDAS}', (de, ate)).fetchone()[0]
        total = {'cadastradas': 0, 'descartadas': 0, 'mensagens': mensagens, 'por_usuario': {}, 'ultima': ''}
        for l in linhas:
            if l['status'] == 'cadastrada':
                total['cadastradas'] += l['n']
                total['por_usuario'][l['usuario'] or '?'] = total['por_usuario'].get(l['usuario'] or '?', 0) + l['n']
            elif l['status'] == 'descartada':
                total['descartadas'] += l['n']
            total['ultima'] = max(total['ultima'], l['ultima'] or '')
        return total

    def cargas_veiculos(self, de, ate, dias_sem_pv=30, carga_id=None):
        """Tela Veículos: cargas pendentes de e-mails recebidos no período, cargas cadastradas no período
        (com ou sem PV) e, de antes do período, as PCs ainda sem PV gravada por aqui dos últimos
        `dias_sem_pv` dias (campo 'fora_periodo' = 1; quem chama tira as que já ganharam PV no ERP).
        `carga_id`: a carga do link (#carga-N) vem mesmo fora do período; uma lista de ids vale para todas
        (as cargas de um e-mail no link "Ver no mapa (N)" da busca da fila, #cargas-1,2)."""
        pedidas = carga_id if isinstance(carga_id, (list, tuple, set, frozenset)) else [carga_id]
        ids = sorted({int(x) for x in pedidas if x})[:60] or [0]
        with self.conexao() as db:
            linhas = db.execute(
                """SELECT c.*, m.remetente_id, m.remetente_nome, m.remetente, m.assunto, m.extrator, m.recebido_em,
                          (SELECT COUNT(*) FROM cargas t WHERE t.mensagem_id = c.mensagem_id) AS total_mensagem,
                          CASE WHEN c.status = 'cadastrada'
                                    AND date(COALESCE(c.cadastrado_em, c.atualizado_em)) NOT BETWEEN ? AND ?
                               THEN 1 ELSE 0 END AS fora_periodo
                     FROM cargas c JOIN mensagens m ON m.id = c.mensagem_id
                    WHERE m.status NOT IN ('descartada', 'ignorada', 'resposta')
                      AND ((c.status = 'pendente' AND date(COALESCE(m.recebido_em, m.criado_em)) BETWEEN ? AND ?)
                           OR (c.status IN ('cadastrada', 'gravando')
                               AND date(COALESCE(c.cadastrado_em, c.atualizado_em)) BETWEEN ? AND ?)
                           OR (c.status = 'cadastrada' AND c.codigo_pv IS NULL AND c.codigo_prc IS NOT NULL
                               AND date(COALESCE(c.cadastrado_em, c.atualizado_em)) >= date('now', 'localtime', ?))
                           OR (c.id IN ({}) AND c.status IN ('pendente', 'cadastrada', 'gravando')))
                    ORDER BY c.id""".format(','.join('?' * len(ids))),
                (de, ate, de, ate, de, ate, f'-{int(dias_sem_pv)} days', *ids))
            return [self._carga(l) for l in linhas]

    def propostas_pendentes(self):
        """{mensagem_id: [proposta]} das cargas pendentes (para contar prontas x conferir na fila). Cada proposta leva
        o id da carga em '_carga_id' (o link "Ver no mapa" da linha do e-mail)."""
        saida = {}
        with self.conexao() as db:
            for linha in db.execute("SELECT id, mensagem_id, proposta FROM cargas WHERE status = 'pendente' ORDER BY ordem, id"):
                proposta = json.loads(linha['proposta'])
                proposta['_carga_id'] = linha['id']
                saida.setdefault(linha['mensagem_id'], []).append(proposta)
        return saida

    def atualizar_carga(self, carga_id, **campos):
        if 'proposta' in campos:
            campos['proposta'] = json.dumps(campos['proposta'], ensure_ascii=False, default=str)
        campos['atualizado_em'] = agora()
        nomes = ', '.join(f'{k} = ?' for k in campos)
        with self.conexao() as db:
            db.execute(f'UPDATE cargas SET {nomes} WHERE id = ?', (*campos.values(), carga_id))

    def trocar_proposta_pendente(self, carga_id, proposta):
        """Troca a proposta só se a carga ainda está pendente (não atropela um cadastro em andamento)."""
        with self.conexao() as db:
            cur = db.execute("UPDATE cargas SET proposta = ?, atualizado_em = ? WHERE id = ? AND status = 'pendente'",
                             (json.dumps(proposta, ensure_ascii=False, default=str), agora(), carga_id))
            return cur.rowcount == 1

    def reservar_carga(self, carga_id, usuario):
        """Passa a carga de 'pendente' para 'gravando' de forma atômica. False se outro pedido já pegou."""
        with self.conexao() as db:
            cur = db.execute("UPDATE cargas SET status = 'gravando', usuario = ?, atualizado_em = ? "
                             "WHERE id = ? AND status = 'pendente'", (usuario, agora(), carga_id))
            return cur.rowcount == 1

    def restaurar_cargas(self, mensagem_id, ids=None):
        """Descartadas voltam para a conferência (como estavam). ids=None: todas as descartadas do e-mail.
        Devolve quantas voltaram; o e-mail volta a 'pronta' se ganhou alguma pendente."""
        with self.conexao() as db:
            filtro, params = '', []
            if ids is not None:
                if not ids:
                    return 0
                filtro = f" AND id IN ({', '.join('?' * len(ids))})"
                params = [int(i) for i in ids]
            n = db.execute(f"UPDATE cargas SET status = 'pendente', usuario = NULL, atualizado_em = ? "
                           f"WHERE mensagem_id = ? AND status = 'descartada'{filtro}",
                           (agora(), mensagem_id, *params)).rowcount
            if n:
                db.execute("UPDATE mensagens SET status = 'pronta', atualizado_em = ? "
                           "WHERE id = ? AND status IN ('concluida', 'descartada')", (agora(), mensagem_id))
            return n

    def ultima_auditoria(self, mensagem_id, acao):
        """(quando, usuario, detalhe) da última vez que a ação foi feita no e-mail, ou None."""
        with self.conexao() as db:
            linha = db.execute('SELECT quando, usuario, detalhe FROM auditoria WHERE mensagem_id = ? AND acao = ? '
                               'ORDER BY id DESC LIMIT 1', (mensagem_id, acao)).fetchone()
            return dict(linha) if linha else None

    def ultimas_por_carga(self, carga_ids, acao):
        """{carga_id: {'quando', 'usuario', 'nome', 'detalhe'}} da última vez que a ação foi feita em cada carga
        (o mapa: "recebeu a placa X, por Fulano, às HH:MM")."""
        ids = sorted({int(i) for i in carga_ids if i})
        if not ids:
            return {}
        saida = {}
        with self.conexao() as db:
            marcas = ','.join('?' * len(ids))
            for linha in db.execute(
                    f"""SELECT a.carga_id, a.quando, a.usuario, a.detalhe, u.nome
                          FROM auditoria a LEFT JOIN usuarios u ON u.login = a.usuario
                         WHERE a.acao = ? AND a.carga_id IN ({marcas})
                         ORDER BY a.id""", (acao, *ids)):
                saida[linha['carga_id']] = {'quando': linha['quando'], 'usuario': linha['usuario'],
                                            'nome': linha['nome'] or linha['usuario'], 'detalhe': linha['detalhe']}
        return saida

    def fechar_mensagem_se_concluida(self, mensagem_id):
        with self.conexao() as db:
            pendentes = db.execute("SELECT COUNT(*) FROM cargas WHERE mensagem_id = ? AND status = 'pendente'",
                                   (mensagem_id,)).fetchone()[0]
            if pendentes == 0:
                db.execute("UPDATE mensagens SET status = 'concluida', atualizado_em = ? "
                           "WHERE id = ? AND status = 'pronta'", (agora(), mensagem_id))

    def resumo_hoje(self):
        with self.conexao() as db:
            return dict(db.execute(
                """SELECT
                     (SELECT COUNT(*) FROM cargas WHERE status = 'pendente') AS pendentes,
                     (SELECT COUNT(*) FROM cargas WHERE status = 'cadastrada' AND cadastrado_em >= date('now', 'localtime')) AS cadastradas_hoje,
                     (SELECT COUNT(*) FROM mensagens WHERE status = 'erro') AS erros,
                     (SELECT COUNT(*) FROM mensagens WHERE status = 'ignorada' AND criado_em >= date('now', 'localtime')) AS ignoradas_hoje
                """).fetchone())

    # -- de-para aprendido -------------------------------------------------------------------
    def depara(self, tipo, cod_remetente, chave):
        with self.conexao() as db:
            linha = db.execute('SELECT valor FROM depara WHERE tipo = ? AND cod_remetente = ? AND chave = ?',
                               (tipo, int(cod_remetente or 0), chave)).fetchone()
            return linha['valor'] if linha else None

    def aprender(self, tipo, cod_remetente, chave, valor, usuario):
        """valor '' só faz sentido para terminal ("confirmado: sem terminal")."""
        if not chave or valor is None or (valor == '' and tipo not in ('terminal_coleta', 'terminal_entrega')):
            return
        with self.conexao() as db:
            db.execute(
                """INSERT INTO depara (tipo, cod_remetente, chave, valor, usuario, atualizado_em) VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (tipo, cod_remetente, chave) DO UPDATE SET valor = excluded.valor,
                       usuario = excluded.usuario, atualizado_em = excluded.atualizado_em""",
                (tipo, int(cod_remetente), chave, str(valor), usuario, agora()))

    # -- usuários ----------------------------------------------------------------------------
    def usuario(self, login):
        with self.conexao() as db:
            linha = db.execute('SELECT * FROM usuarios WHERE login = ?', ((login or '').upper(),)).fetchone()
            return dict(linha) if linha else None

    def salvar_usuario(self, login, nome, senha_hash, ativo=True):
        with self.conexao() as db:
            db.execute(
                """INSERT INTO usuarios (login, nome, senha_hash, ativo, criado_em) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (login) DO UPDATE SET nome = excluded.nome, senha_hash = excluded.senha_hash,
                       ativo = excluded.ativo""",
                (login.upper(), nome, senha_hash, int(ativo), agora()))

    def remover_usuario(self, login):
        with self.conexao() as db:
            db.execute('DELETE FROM usuarios WHERE login = ?', ((login or '').upper(),))

    def usuarios(self):
        with self.conexao() as db:
            return [dict(l) for l in db.execute('SELECT login, nome, ativo, criado_em FROM usuarios ORDER BY login')]

    # -- auditoria / estado ------------------------------------------------------------------
    def auditar(self, usuario, acao, mensagem_id=None, carga_id=None, detalhe=None):
        with self.conexao() as db:
            db.execute('INSERT INTO auditoria (quando, usuario, acao, mensagem_id, carga_id, detalhe) '
                       'VALUES (?, ?, ?, ?, ?, ?)',
                       (agora(), usuario, acao, mensagem_id, carga_id,
                        detalhe if isinstance(detalhe, (str, type(None))) else json.dumps(detalhe, ensure_ascii=False, default=str)))

    def estado(self, chave, valor=None):
        with self.conexao() as db:
            if valor is None:
                linha = db.execute('SELECT valor FROM estado WHERE chave = ?', (chave,)).fetchone()
                return linha['valor'] if linha else None
            db.execute('INSERT INTO estado (chave, valor) VALUES (?, ?) ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor',
                       (chave, str(valor)))
