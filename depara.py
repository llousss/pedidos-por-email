"""Traduz o que o e-mail diz para os códigos do ERP, usando o histórico de programações.

Só faz SELECT. Ordem de confiança de cada sugestão:
    1. de-para aprendido (o que o operador já confirmou na tela, guardado no SQLite local);
    2. CNPJ que veio no documento;
    3. histórico de programações do mesmo cliente (tomador; últimos MESES_HISTORICO meses);
    4. cadastro geral (CLIENTES/PRODUTOS) por semelhança de nome.

Cada campo resolvido vem como {'valor', 'rotulo', 'confianca': alta|media|baixa, 'origem',
'candidatos': [...]}. Só 'alta' dispensa conferência; o resto aparece destacado na tela.
"""
import os
import re
from difflib import SequenceMatcher

from extratores.modelo import normalizar, normalizar_cidade

MESES_HISTORICO = 18
# Referência (OT/transporte) repetida só conta como "já cadastrada" se a PC for recente: os
# clientes reaproveitam números com o tempo, e uma PC antiga com o mesmo número é outra carga.
DIAS_REF_REPETIDA = 60
COD_FILIAL = 1
# PV (programação de veículo, PROGRAMACAO_VEICULO) ligada à PC, se já existir e não estiver cancelada.
_PV_DA_PC = """OUTER APPLY (SELECT TOP 1 l.COD_PV, l.PLACA FROM PROGRAMACAO_VEICULO l WITH (NOLOCK)
                              WHERE l.FILIAL_PC = p.COD_FILIAL AND l.COD_PC = p.CODIGO AND l.SITUACAO <> 'C'
                              ORDER BY l.COD_PV DESC) pv"""


def pcs_desde(conn, cod_tomadores, desde):
    """Itens das PCs não canceladas destes tomadores incluídas desde `desde` (AAAA-MM-DD) que têm REF_PEDIDO: CODIGO,
    COD_TOMADOR, REF_PEDIDO, INCLUIDO_EM e COLETA_EM (AAAA-MM-DD) e a PV (COD_PV) — base de programacao.ja_no_erp.
    Só leitura, uma consulta para todas as cargas pendentes da lista (a ja_cadastrada é uma por referência)."""
    cod_tomadores = sorted({int(c) for c in cod_tomadores if c not in (None, '')})
    if not cod_tomadores:
        return []
    marcas = ','.join('?' * len(cod_tomadores))
    cur = conn.cursor()
    try:
        cur.execute(f"""SELECT p.CODIGO, p.COD_TOMADOR, i.REF_PEDIDO, CONVERT(varchar(10), p.INCLUIDO_EM, 120) AS INCLUIDO_EM,
                               CONVERT(varchar(10), p.COLETA_EM, 120) AS COLETA_EM, pv.COD_PV AS PV
                          FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                          JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO
                          {_PV_DA_PC}
                         WHERE p.COD_FILIAL = ? AND p.SITUACAO <> 'C' AND p.INCLUIDO_EM >= ? AND p.COD_TOMADOR IN ({marcas})
                           AND i.REF_PEDIDO IS NOT NULL AND LTRIM(RTRIM(i.REF_PEDIDO)) <> ''""", COD_FILIAL, desde, *cod_tomadores)
        colunas = [c[0] for c in cur.description]
        return [dict(zip(colunas, r)) for r in cur.fetchall()]
    finally:
        cur.close()


# Colunas da PROGRAMACAO_CARGA copiadas da última programação parecida do mesmo remetente (padrão de cada
# cliente: contato, tipo de carga, flags). Nada de placa, valores, documentos ou datas.
COLUNAS_MODELO_PRC = (
    'COD_PADRAO', 'COD_TIPO_CARGA', 'CONTATO', 'FONE_CONTATO', 'OPCAO_01', 'ALOCADO', 'OPCAO_02', 'OPCAO_03', 'OPCAO_04',
    'OPCAO_05', 'OPCAO_06', 'OPCAO_07', 'OPCAO_08', 'OPCAO_09', 'OPCAO_10', 'OPCAO_11', 'OPCAO_12', 'OPCAO_13',
    'OPCAO_14', 'OPCAO_15', 'OPCAO_16', 'OPCAO_17', 'OPCAO_18', 'OPCAO_19', 'OPCAO_20', 'OPCAO_21',
)  # TIPO_OPERACAO não entra: vem da regra em remetentes.json ou da escolha do operador
PADRAO_PRC = {  # remetente novo, sem histórico: o que o ERP mais usa na filial 1
    'COD_PADRAO': 1, 'COD_TIPO_CARGA': 7, 'OPCAO_01': 'N', 'ALOCADO': 'S', 'OPCAO_02': 'N', 'OPCAO_03': 'N',
    'OPCAO_04': 'N', 'OPCAO_05': 'N', 'OPCAO_06': 'N', 'OPCAO_07': 'N', 'OPCAO_08': 'N', 'OPCAO_09': 'N',
    'OPCAO_10': 'N', 'OPCAO_11': 'N', 'OPCAO_12': '100%', 'OPCAO_13': 'N', 'OPCAO_14': 'N', 'OPCAO_15': 'N',
    'OPCAO_16': 'N', 'OPCAO_17': 'N', 'OPCAO_18': 'N', 'OPCAO_19': 'N', 'OPCAO_20': 'N', 'OPCAO_21': 'N',
}

_PALAVRAS_VAZIAS = {'LTDA', 'S/A', 'SA', 'S', 'A', 'DO', 'DA', 'DE', 'DOS', 'DAS', 'E', 'IND', 'COM',
                    'INDUSTRIA', 'COMERCIO', 'BRASIL', 'BRAZIL', 'EIRELI', 'ME', 'EPP', 'CIA'}


# Palavras que não identificam um terminal ("Armazém Kappa", "DC Porto Phi", "Sigmalog Rua da Barra").
_PALAVRAS_TERMINAL = _PALAVRAS_VAZIAS | {'ARMAZEM', 'ARMAZENS', 'TERMINAL', 'DEPOSITO', 'CD', 'DC', 'LOGISTICA',
                                          'TRANSPORTES', 'TRANSPORTE', 'TRANSPORTADORA', 'TRANSP', 'RUA', 'AV',
                                          'AVENIDA', 'ROD', 'RODOVIA', 'KM', 'UNIDADE', 'PLANTA', 'FABRICA',
                                          # comuns em razão social: "EQUIPAMENTOS" levou ZETA para a OMEGA
                                          'EQUIPAMENTOS', 'ENGENHARIA', 'SOLUCOES', 'SERVICOS', 'PRODUTOS',
                                          'INDUSTRIAL', 'INDUSTRIAS', 'COMERCIAL', 'PARTICIPACOES', 'SOCIEDADE',
                                          'GRUPO', 'EMPRESA', 'QUIMICA', 'QUIMICOS', 'INSTRUMENTOS'}
# Nome de armazém/operador logístico: coleta ali vai no TERMINAL_COLETA (a carga é do próprio cliente).
_PALAVRAS_LOGISTICA = {'ARMAZEM', 'ARMAZENS', 'TERMINAL', 'DEPOSITO', 'CD', 'DC', 'LOGISTICA', 'TRANSPORTES',
                       'TRANSPORTE', 'TRANSPORTADORA', 'TRANSP', 'REDEX', 'PORTO', 'ARMAZENAGEM',
                       'TRANSPX', 'TRANSPXLOG'}  # armazém da própria TranspX
def _raiz_cnpj(cnpj):
    """8 primeiros dígitos do CNPJ (o grupo): Beta SBC e Beta Embu têm a mesma raiz."""
    digitos = ''.join(ch for ch in str(cnpj or '') if ch.isdigit())
    return digitos[:8] if len(digitos) == 14 else None


# Local de coleta citado pelo nome que é sempre o mesmo terminal (TERMINAL_COLETA), qualquer que seja o cliente:
# "Ponto de carregamento: Campinas TranspX (7001)" é o armazém operado pela OPL (3101), não a TranspX (8).
TERMINAIS_POR_NOME = {'TRANSPX': 3101, 'TRANSPXLOG': 3101}
# Operador logístico onde o cliente tem uma unidade própria cadastrada: a coleta ali vai com essa unidade no
# remetente e no tomador, e o operador no terminal de coleta (pelo histórico, como sempre). Só para cliente do
# mesmo grupo (CNPJ raiz) da unidade: Beta "Sigmalog Rua das Flores, 100 · Embu" -> remetente e tomador 1202
# (Beta Embu), terminal 3201 (Sigmalog). Outro cliente na Sigmalog segue o caminho normal.
UNIDADES_POR_NOME = {'SIGMALOG': (1202, 'regra: carga na Sigmalog = Beta Embu (1202)')}
# Unidade sem programações próprias usa também o histórico (destinatários, produtos, referência repetida,
# modelo da PC) da unidade principal do cliente, e a principal o dela (a mesma OT pode vir pelas duas).
# unidade -> principal; uma unidade por principal (o filtro é "COD_TOMADOR IN (?, ?)").
HISTORICO_DO_TOMADOR = {1202: 1201}
_PAR_DO_TOMADOR = {**HISTORICO_DO_TOMADOR, **{principal: unidade for unidade, principal in HISTORICO_DO_TOMADOR.items()}}


def variantes_ref(ref):
    """Formas da mesma referência no REF_PEDIDO: 'OT 5460998' também aparece como '5460998', 'OM 24497351' como
    'OM24497351', 'CC 7592-7118' como 'CC7592-7118'."""
    ref = (ref or '').strip()
    saida = [ref]
    junto = re.sub(r'\s+', '', ref)
    nucleo = re.sub(r'^[A-Za-zºª°.:#\s-]+(?=\d)', '', ref)
    for v in (junto, nucleo):
        if v and v not in saida and len(re.sub(r'\D', '', v)) >= 5:
            saida.append(v)
    return saida


def _sugestao(valor, rotulo, confianca, origem, candidatos=None):
    return {'valor': valor, 'rotulo': rotulo, 'confianca': confianca, 'origem': origem,
            'candidatos': candidatos or []}


def vazio(origem='não encontrado', candidatos=None):
    return _sugestao(None, '', 'baixa', origem, candidatos)


def _palavras(nome):
    return [p for p in normalizar(nome).replace('/', ' ').split() if p not in _PALAVRAS_VAZIAS and len(p) > 1]


def semelhanca(a, b):
    """0..1 entre dois nomes de empresa: mistura sequência e palavras em comum (ignora LTDA, S/A...)."""
    pa, pb = _palavras(a), _palavras(b)
    if not pa or not pb:
        return 0.0
    seq = SequenceMatcher(None, ' '.join(pa), ' '.join(pb)).ratio()
    comuns = len(set(pa) & set(pb)) / min(len(set(pa)), len(set(pb)))
    # e-mails costumam truncar o nome ("MURAL-PINTURAS DO BRASIL IND E"): prefixo conta muito
    prefixo = 1.0 if ' '.join(pb).startswith(' '.join(pa)[:12]) or ' '.join(pa).startswith(' '.join(pb)[:12]) else 0.0
    return round(max(seq, 0.6 * comuns + 0.25 * seq + 0.15 * prefixo), 3)


def _chave_produto(descricao):
    return re.sub(r'[^A-Z0-9]', '', normalizar(descricao or ''))


def _mesmo_produto(a, b):
    """Mesma descricaoção sem espaços e pontuação ("POL. A 218 V30" = "POL.A 218 V30"), ou uma é o começo da
    outra (o ERP corta ou omite a embalagem: "PA66 IND FV30 PRETO (NB) 25KG" x "... 25KG 5H4")."""
    ca, cb = _chave_produto(a), _chave_produto(b)
    if not ca or not cb:
        return False
    curta, longa = sorted((ca, cb), key=len)
    return ca == cb or (len(curta) >= 15 and longa.startswith(curta))


def formatar_cnpj(valor):
    d = re.sub(r'\D', '', valor or '')
    if len(d) != 14:
        return None
    return f'{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}'


class Resolvedor:
    """Um por processamento de e-mail: guarda em memória o histórico consultado de cada remetente."""

    def __init__(self, conn, aprendido=None, veiculos=None):
        self.conn = conn
        self.aprendido = aprendido or (lambda tipo, cod_remetente, chave: None)
        self.veiculos = {normalizar(k): v for k, v in (veiculos or {}).items()}
        self._cache = {}

    # -- utilidades --------------------------------------------------------------------------
    def _linhas(self, sql, *params):
        cur = self.conn.cursor()
        try:
            cur.execute(sql, params)
            colunas = [c[0] for c in cur.description]
            return [dict(zip(colunas, linha)) for linha in cur.fetchall()]
        finally:
            cur.close()

    def _memo(self, chave, funcao):
        if chave not in self._cache:
            self._cache[chave] = funcao()
        return self._cache[chave]

    def cliente(self, codigo):
        if not codigo:
            return None
        def buscar():
            linhas = self._linhas(
                "SELECT c.COD_CLIENTE, c.RAZAO_SOCIAL, c.NOME_CURTO, c.CNPJ_NUM, c.COD_MUNICIPIO, m.DESCRICAO AS CIDADE, m.ESTADO "
                "FROM CLIENTES c LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO WHERE c.COD_CLIENTE = ?", int(codigo))
            return linhas[0] if linhas else None
        return self._memo(('cliente', int(codigo)), buscar)

    @staticmethod
    def rotulo_cliente(c):
        if not c:
            return ''
        return f"{c['COD_CLIENTE']} · {(c['RAZAO_SOCIAL'] or '').strip()} — {(c['CIDADE'] or '').strip()}/{c['ESTADO'] or ''}"

    # -- tomador / remetente -----------------------------------------------------------------
    def tomador(self, cfg, carga):
        """Tomador (unidade do cliente do e-mail, entre os cod_remetentes): pelo CNPJ do local de coleta; senão pela
        cidade da coleta; senão o padrão. O remetente é o mesmo, a não ser que a coleta seja num fornecedor
        (local_de_coleta)."""
        candidatos = [int(c) for c in cfg.get('cod_remetentes') or []]
        cnpj = formatar_cnpj(carga.get('coleta_cnpj'))
        if cnpj:
            achados = self._linhas("SELECT COD_CLIENTE FROM CLIENTES WHERE CNPJ_NUM = ?", cnpj)
            for a in achados:
                if not candidatos or a['COD_CLIENTE'] in candidatos:
                    c = self.cliente(a['COD_CLIENTE'])
                    return _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), 'alta', 'CNPJ da coleta')
        cidade = normalizar_cidade(carga.get('coleta_cidade'))
        opcoes = [self.cliente(c) for c in candidatos]
        opcoes = [c for c in opcoes if c]
        if cidade:
            for c in opcoes:
                if normalizar_cidade(c['CIDADE']) == cidade:
                    return _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), 'alta', 'cidade da coleta',
                                     [self._cand(o) for o in opcoes])
        if len(opcoes) == 1:
            return _sugestao(opcoes[0]['COD_CLIENTE'], self.rotulo_cliente(opcoes[0]), 'alta', 'remetente do e-mail')
        if opcoes:
            return _sugestao(opcoes[0]['COD_CLIENTE'], self.rotulo_cliente(opcoes[0]), 'media',
                             'padrão do cliente', [self._cand(o) for o in opcoes])
        return vazio('remetente sem código configurado')

    def _cand(self, c, extra=''):
        return {'valor': c['COD_CLIENTE'], 'rotulo': self.rotulo_cliente(c) + extra}

    # -- destinatário ------------------------------------------------------------------------
    def _historico_destinos(self, cod_tomador):
        return self._memo(('destinos', cod_tomador), lambda: self._linhas(
            f"""SELECT i.COD_DESTINATARIO, c.RAZAO_SOCIAL, c.NOME_CURTO, c.CNPJ_NUM, c.COD_MUNICIPIO, m.DESCRICAO AS CIDADE, m.ESTADO, COUNT(*) AS N
                  FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                  JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO
                  JOIN CLIENTES c ON c.COD_CLIENTE = i.COD_DESTINATARIO
                  LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO
                 WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND p.SITUACAO <> 'C'
                   AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                 GROUP BY i.COD_DESTINATARIO, c.RAZAO_SOCIAL, c.NOME_CURTO, c.CNPJ_NUM, c.COD_MUNICIPIO, m.DESCRICAO, m.ESTADO""",
            COD_FILIAL, *self._tomadores(cod_tomador)))

    def destinatario(self, cod_tomador, item):
        nome, cidade = item.get('destinatario_nome'), normalizar_cidade(item.get('destinatario_cidade'))
        chave = f'{normalizar(nome)}|{normalizar(item.get("destinatario_cidade"))}'
        aprendido = self.aprendido('destinatario', cod_tomador, chave)
        if aprendido and self.cliente(aprendido):
            return _sugestao(int(aprendido), self.rotulo_cliente(self.cliente(aprendido)), 'alta', 'já confirmado antes')

        cnpj = formatar_cnpj(item.get('destinatario_cnpj'))
        if cnpj:
            achados = self._linhas("SELECT COD_CLIENTE FROM CLIENTES WHERE CNPJ_NUM = ? AND (SITUACAO IS NULL OR SITUACAO <> 'I')", cnpj)
            if len(achados) == 1:
                c = self.cliente(achados[0]['COD_CLIENTE'])
                return _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), 'alta', 'CNPJ')

        if not nome:
            return vazio('sem destinatário no e-mail')
        def ajuste_cidade(cidade_cadastro):
            """+0.15 na mesma cidade; -0.3 em outra (PIPLAST/Vinhedo não é PCM/Itabira, mesmo com
            "COMPONENTES PLASTICOS" em comum). Sem cidade num dos lados, não mexe."""
            if not cidade or not cidade_cadastro:
                return 0
            return 0.15 if normalizar_cidade(cidade_cadastro) == cidade else -0.3

        pontuados = []
        distintivas = {p for p in _palavras(nome) if len(p) >= 4}
        for h in self._historico_destinos(cod_tomador):
            nota = max(semelhanca(nome, h['RAZAO_SOCIAL']), semelhanca(nome, h['NOME_CURTO']))
            if distintivas & set(_palavras(f"{h['RAZAO_SOCIAL']} {h['NOME_CURTO']}")):
                nota += 0.25  # "Tintanu/Delta - SBC" x "TINTANU COATINGS S.A.": a palavra rara decide
            nota += ajuste_cidade(h['CIDADE'])
            pontuados.append((nota, h['N'], h))
        pontuados.sort(key=lambda x: (x[0], x[1]), reverse=True)
        candidatos = [{'valor': h['COD_DESTINATARIO'], 'rotulo': self.rotulo_cliente(
            {**h, 'COD_CLIENTE': h['COD_DESTINATARIO']}) + f' ({n}x)'} for _, n, h in pontuados[:5] if _ >= 0.45]
        if pontuados and pontuados[0][0] >= 0.7:
            nota, n, h = pontuados[0]
            segunda = pontuados[1][0] if len(pontuados) > 1 else 0
            confianca = ('alta' if nota >= 0.85 and nota - segunda >= 0.1 and ajuste_cidade(h['CIDADE']) >= 0
                         else 'media')
            return _sugestao(h['COD_DESTINATARIO'], self.rotulo_cliente({**h, 'COD_CLIENTE': h['COD_DESTINATARIO']}),
                             confianca, f'histórico ({n} programações)', candidatos)

        # Cliente novo para este remetente: busca no cadastro geral pela palavra mais longa (os que também
        # têm a segunda palavra vêm primeiro, para o certo não ficar fora do TOP).
        palavras = sorted(_palavras(nome), key=len, reverse=True)[:2]
        if palavras:
            segunda = f'%{palavras[1]}%' if len(palavras) > 1 else f'%{palavras[0]}%'
            gerais = self._linhas(
                "SELECT TOP 60 c.COD_CLIENTE, c.RAZAO_SOCIAL, c.NOME_CURTO, c.CNPJ_NUM, c.COD_MUNICIPIO, m.DESCRICAO AS CIDADE, m.ESTADO "
                "FROM CLIENTES c LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO "
                "WHERE (c.RAZAO_SOCIAL LIKE ? OR c.NOME_CURTO LIKE ?) AND (c.SITUACAO IS NULL OR c.SITUACAO <> 'I') "
                "ORDER BY CASE WHEN c.RAZAO_SOCIAL LIKE ? OR c.NOME_CURTO LIKE ? THEN 0 ELSE 1 END, c.COD_CLIENTE DESC",
                f'%{palavras[0]}%', f'%{palavras[0]}%', segunda, segunda)
            notas = []
            for c in gerais:
                nota = max(semelhanca(nome, c['RAZAO_SOCIAL']), semelhanca(nome, c['NOME_CURTO']))
                nota += ajuste_cidade(c['CIDADE'])
                notas.append((nota, c))
            notas.sort(key=lambda x: x[0], reverse=True)
            candidatos += [self._cand(c) for nota, c in notas[:5] if nota >= 0.45]
            if notas and notas[0][0] >= 0.9:
                c = notas[0][1]
                return _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), 'media', 'cadastro de clientes', candidatos)
        return vazio('cliente não achado — escolha na lista', candidatos)

    # -- produto -----------------------------------------------------------------------------
    def _historico_produtos(self, cod_tomador):
        return self._memo(('produtos', cod_tomador), lambda: self._linhas(
            f"""SELECT i.COD_PRODUTO, pr.DESCRICAO, COUNT(*) AS N
                  FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                  JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO
                  JOIN PRODUTOS pr ON pr.COD_PRODUTO = i.COD_PRODUTO
                 WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND p.SITUACAO <> 'C'
                   AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                 GROUP BY i.COD_PRODUTO, pr.DESCRICAO ORDER BY COUNT(*) DESC""", COD_FILIAL, *self._tomadores(cod_tomador)))

    def _produto_no_cadastro(self, descricao):
        """Produtos do cadastro geral (PRODUTOS) com a mesma descricaoção (ver _mesmo_produto)."""
        termos = [t for t in re.split(r'[^A-Z0-9]+', normalizar(descricao)) if t][:3]
        if not termos:
            return []
        linhas = self._linhas("SELECT TOP 200 COD_PRODUTO, DESCRICAO FROM PRODUTOS WHERE DESCRICAO LIKE ? ORDER BY COD_PRODUTO DESC",
                              '%' + '%'.join(termos) + '%')
        return [p for p in linhas if _mesmo_produto(descricao, p['DESCRICAO'])]

    def produto(self, cod_tomador, item, generico=None):
        """generico: COD_PRODUTO que o cliente usa quando o material não está cadastrado (Delta: 18 DIVERSOS).
        Com ele, um nome só parecido não é sugerido: "POL.A 218 V40 BK 21N" não é o "POL.A 218 V30 BK 34NG"."""
        codigo, descricao = item.get('material_codigo'), item.get('material_descricao')
        for chave in (f'COD:{codigo}' if codigo else None, f'DESC:{normalizar(descricao)}' if descricao else None):
            aprendido = chave and self.aprendido('produto', cod_tomador, chave)
            if aprendido:
                linhas = self._linhas("SELECT COD_PRODUTO, DESCRICAO FROM PRODUTOS WHERE COD_PRODUTO = ?", int(aprendido))
                if linhas:
                    return _sugestao(linhas[0]['COD_PRODUTO'], f"{linhas[0]['COD_PRODUTO']} · {linhas[0]['DESCRICAO']}",
                                     'alta', 'já confirmado antes')
        historico = self._historico_produtos(cod_tomador)
        total = sum(h['N'] for h in historico) or 1
        pontuados = sorted(((semelhanca(descricao or '', h['DESCRICAO']), h) for h in historico),
                           key=lambda x: (x[0], x[1]['N']), reverse=True)
        candidatos = [{'valor': h['COD_PRODUTO'], 'rotulo': f"{h['COD_PRODUTO']} · {h['DESCRICAO']} ({h['N']}x)"}
                      for _, h in (pontuados[:6] if descricao else [(0, h) for h in historico[:6]])]
        if descricao:
            iguais = [h for h in historico if _mesmo_produto(descricao, h['DESCRICAO'])]  # já vem do mais usado
            if iguais:
                h = iguais[0]
                return _sugestao(h['COD_PRODUTO'], f"{h['COD_PRODUTO']} · {h['DESCRICAO']}", 'alta',
                                 f'histórico (mesmo produto, {h["N"]}x)', candidatos)
            no_cadastro = self._produto_no_cadastro(descricao)
            if no_cadastro:
                p = no_cadastro[0]
                extras = [{'valor': c['COD_PRODUTO'], 'rotulo': f"{c['COD_PRODUTO']} · {c['DESCRICAO']}"} for c in no_cadastro[:3]]
                return _sugestao(p['COD_PRODUTO'], f"{p['COD_PRODUTO']} · {p['DESCRICAO']}", 'media',
                                 'cadastro de produtos (mesma descricaoção)', extras + candidatos)
        if generico:
            g = next((h for h in historico if int(h['COD_PRODUTO']) == int(generico)), None)
            if g is None:
                g = (self._linhas("SELECT COD_PRODUTO, DESCRICAO FROM PRODUTOS WHERE COD_PRODUTO = ?", int(generico)) or [None])[0]
            if g:
                return _sugestao(g['COD_PRODUTO'], f"{g['COD_PRODUTO']} · {g['DESCRICAO']}", 'media',
                                 'produto genérico do cliente (material sem cadastro no ERP)', candidatos)
        if pontuados and pontuados[0][0] >= 0.75:
            h = pontuados[0][1]
            return _sugestao(h['COD_PRODUTO'], f"{h['COD_PRODUTO']} · {h['DESCRICAO']}", 'media', 'histórico (nome parecido)', candidatos)
        if historico and historico[0]['N'] / total >= 0.6:
            # Remetente que quase sempre usa o mesmo produto genérico (ex.: 18 DIVERSOS na Gama).
            h = historico[0]
            return _sugestao(h['COD_PRODUTO'], f"{h['COD_PRODUTO']} · {h['DESCRICAO']}", 'media',
                             f'produto mais usado ({round(100 * h["N"] / total)}%)', candidatos)
        return vazio('produto não achado — escolha na lista', candidatos)

    # -- linha / rota ------------------------------------------------------------------------
    @staticmethod
    def chave_linha(cod_remetente, cod_destinatario, cod_tomador=None, terminal_coleta=None):
        """(dono, chave) da linha no de-para aprendido. Coleta no próprio cliente: a chave de sempre (o
        destinatário, no remetente); coleta num fornecedor: "fornecedor>destinatário", no tomador; coleta num
        terminal: "T<terminal>>destinatário", no tomador (a linha sai da cidade do terminal)."""
        if terminal_coleta:
            return int(cod_tomador or cod_remetente), f'T{terminal_coleta}>{cod_destinatario}'
        if cod_tomador and cod_remetente and int(cod_remetente) != int(cod_tomador):
            return int(cod_tomador), f'{cod_remetente}>{cod_destinatario}'
        return cod_remetente, str(cod_destinatario)

    def linha(self, cod_remetente, cod_destinatario, cidade_entrega=None, cod_tomador=None, terminal_coleta=None):
        """Linha mais usada saindo de onde a carga é coletada (o terminal de coleta, se houver; senão o
        remetente) para o destinatário; senão para a cidade de entrega; senão a linha do ERP entre o
        ponto da cidade da coleta e o da cidade de entrega (fornecedor ou terminal sem histórico).

        No ERP, PC com TERMINAL_COLETA sai da cidade do terminal, mesmo com o remetente em outra cidade:
        OPL (Campinas) -> CAM, Kappa (Jacareí) -> JAC, Beta em Embu (1202) -> EMB."""
        if not cod_remetente:
            return vazio('sem remetente')
        coleta, coluna = (int(terminal_coleta), 'p.TERMINAL_COLETA') if terminal_coleta else (cod_remetente, 'p.COD_REMETENTE')
        dono, chave = self.chave_linha(cod_remetente, cod_destinatario, cod_tomador, terminal_coleta)
        aprendido = cod_destinatario and self.aprendido('linha', dono, chave)
        if aprendido:
            dados = self.dados_linha(aprendido)
            if dados:
                return _sugestao(dados['COD_LINHA'], self.rotulo_linha(dados), 'alta', 'já confirmado antes')
        # Com terminal, só as linhas que saem do ponto da cidade dele (PCs antigas com o terminal e a linha
        # saindo do remetente, como Beta na Sigmalog com SBC..., não contam).
        juncao, ponto = '', ()
        terminal = self.cliente(terminal_coleta) if terminal_coleta else None
        inicio = terminal and terminal.get('COD_MUNICIPIO') and self._ponto('PONTO_INICIO', terminal['COD_MUNICIPIO'])
        if inicio:
            juncao = ('JOIN LINHAS l WITH (NOLOCK) ON l.COD_FILIAL = p.COD_FILIAL AND l.COD_LINHA = p.COD_LINHA '
                      'AND RTRIM(UPPER(l.PONTO_INICIO)) = ?')
            ponto = (inicio.strip().upper(),)
        historico = []
        if cod_destinatario:
            historico = self._linhas(
                f"""SELECT UPPER(p.COD_LINHA) AS COD_LINHA, COUNT(*) AS N FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                      JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO {juncao}
                     WHERE p.COD_FILIAL = ? AND {coluna} = ? AND i.COD_DESTINATARIO = ? AND p.SITUACAO <> 'C'
                       AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                     GROUP BY UPPER(p.COD_LINHA) ORDER BY COUNT(*) DESC""", *ponto, COD_FILIAL, coleta, int(cod_destinatario))
        origem = 'histórico do destinatário'
        mun = None
        if not historico and (cidade_entrega or cod_destinatario):
            if cidade_entrega:
                achado = self._linhas("SELECT TOP 1 COD_MUNICIPIO FROM MUNICIPIOS WHERE DESCRICAO = ?", normalizar(cidade_entrega))
                mun = achado[0]['COD_MUNICIPIO'] if achado else None
            if mun is None and cod_destinatario and self.cliente(cod_destinatario):
                mun = self.cliente(cod_destinatario)['COD_MUNICIPIO']
            if mun:
                historico = self._linhas(
                    f"""SELECT UPPER(p.COD_LINHA) AS COD_LINHA, COUNT(*) AS N FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                          JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO {juncao}
                         WHERE p.COD_FILIAL = ? AND {coluna} = ? AND i.MUN_DESTINO = ? AND p.SITUACAO <> 'C'
                           AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                         GROUP BY UPPER(p.COD_LINHA) ORDER BY COUNT(*) DESC""", *ponto, COD_FILIAL, coleta, mun)
                origem = 'histórico da cidade'
        candidatos = []
        for h in historico[:5]:
            dados = self.dados_linha(h['COD_LINHA'])
            if dados:
                candidatos.append({'valor': dados['COD_LINHA'], 'rotulo': self.rotulo_linha(dados) + f" ({h['N']}x)"})
        if not candidatos:
            if mun is None and cod_destinatario and self.cliente(cod_destinatario):
                mun = self.cliente(cod_destinatario)['COD_MUNICIPIO']
            return self._linha_pelas_cidades(coleta, mun) or vazio('sem linha no histórico — escolha na lista')
        total = sum(h['N'] for h in historico)
        topo = historico[0]
        confianca = 'alta' if origem.endswith('destinatário') and topo['N'] / total >= 0.8 and topo['N'] >= 2 else 'media'
        if terminal_coleta:
            origem += ' saindo do terminal de coleta'
        return _sugestao(candidatos[0]['valor'], candidatos[0]['rotulo'].rsplit(' (', 1)[0], confianca,
                         f"{origem} ({topo['N']} de {total})", candidatos)

    def _ponto(self, coluna, mun):
        """Ponto de linha (PONTO_INICIO/PONTO_FIM) que o ERP mais usa para a cidade: de onde saem as PCs de
        remetentes dela (PONTO_INICIO) ou aonde chegam as entregas nela (PONTO_FIM)."""
        assert coluna in ('PONTO_INICIO', 'PONTO_FIM')
        filtro = 'p.MUN_REMETENTE = ?' if coluna == 'PONTO_INICIO' else 'i.MUN_DESTINO = ?'
        return self._memo(('ponto', coluna, mun), lambda: (self._linhas(
            f"""SELECT TOP 1 l.{coluna} AS PONTO, COUNT(*) AS N FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                  JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO
                  JOIN LINHAS l ON l.COD_FILIAL = p.COD_FILIAL AND l.COD_LINHA = p.COD_LINHA
                 WHERE p.COD_FILIAL = ? AND {filtro} AND p.SITUACAO <> 'C'
                   AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                 GROUP BY l.{coluna} ORDER BY COUNT(*) DESC""", COD_FILIAL, mun) or [{}])[0].get('PONTO'))

    def _linha_pelas_cidades(self, cod_remetente, mun_destino):
        """Coleta sem histórico para o destino (fornecedor novo, terminal novo): a linha do ponto da cidade da
        coleta para o ponto da cidade de entrega, se existir no ERP (Zeta Leme -> Alfa Jacareí:
        LEM -> JAC; Beta em Embu -> Rio Claro: EMB -> RCL)."""
        remetente = self.cliente(cod_remetente)
        if not (remetente and remetente.get('COD_MUNICIPIO') and mun_destino):
            return None
        inicio, fim = self._ponto('PONTO_INICIO', remetente['COD_MUNICIPIO']), self._ponto('PONTO_FIM', mun_destino)
        if not (inicio and fim):
            return None
        linhas = self._linhas("SELECT COD_LINHA, PONTO_INICIO, PONTO_FIM, COD_REGIAO, DISTANCIA_KM, SITUACAO FROM LINHAS "
                              "WHERE COD_FILIAL = ? AND PONTO_INICIO = ? AND PONTO_FIM = ? AND (SITUACAO IS NULL OR SITUACAO = 'A') "
                              "ORDER BY COD_LINHA", COD_FILIAL, inicio, fim)
        if not linhas:
            return None
        return _sugestao(linhas[0]['COD_LINHA'], self.rotulo_linha(linhas[0]), 'media',
                         f'linha entre as cidades ({inicio.strip()} → {fim.strip()})',
                         [{'valor': d['COD_LINHA'], 'rotulo': self.rotulo_linha(d)} for d in linhas[:5]])

    def dados_linha(self, cod_linha):
        if not cod_linha:
            return None
        def buscar():
            linhas = self._linhas("SELECT COD_LINHA, PONTO_INICIO, PONTO_FIM, COD_REGIAO, DISTANCIA_KM, SITUACAO FROM LINHAS "
                                  "WHERE COD_LINHA = ? AND COD_FILIAL = ?", str(cod_linha).upper(), COD_FILIAL)
            return linhas[0] if linhas else None
        return self._memo(('linha', str(cod_linha).upper()), buscar)

    @staticmethod
    def rotulo_linha(d):
        km = f" · {d['DISTANCIA_KM']} km" if d.get('DISTANCIA_KM') else ''
        return f"{d['COD_LINHA']} ({(d['PONTO_INICIO'] or '').strip()} → {(d['PONTO_FIM'] or '').strip()}){km}"

    # -- veículo, modelos ----------------------------------------------------------------------
    def frota(self, tipo_veiculo):
        codigo = self.veiculos.get(normalizar(tipo_veiculo)) if tipo_veiculo else None
        if codigo is None:
            return vazio('veículo não informado' if not tipo_veiculo else f'"{tipo_veiculo}" sem código')
        linhas = self._memo(('frota', codigo), lambda: self._linhas(
            "SELECT COD_FROTA, DESCRICAO FROM TIPOS_FROTA WHERE COD_FROTA = ? AND COD_FILIAL = ?", codigo, COD_FILIAL))
        rotulo = f"{codigo} · {linhas[0]['DESCRICAO'].strip()}" if linhas and linhas[0]['DESCRICAO'] else str(codigo)
        return _sugestao(codigo, rotulo, 'alta', f'"{tipo_veiculo}" no e-mail')

    def modelo_prc(self, cod_tomador, cod_linha=None, cod_remetente=None):
        """Colunas padrão copiadas da última programação do cliente (tomador), de preferência do mesmo
        remetente e na mesma linha."""
        colunas = ', '.join(COLUNAS_MODELO_PRC)
        linhas = self._linhas(
            f"""SELECT TOP 1 {colunas} FROM PROGRAMACAO_CARGA WITH (NOLOCK)
                 WHERE COD_FILIAL = ? AND COD_TOMADOR IN (?, ?) AND SITUACAO <> 'C'
                 ORDER BY CASE WHEN COD_REMETENTE = ? THEN 0 ELSE 1 END, CASE WHEN UPPER(COD_LINHA) = ? THEN 0 ELSE 1 END,
                          CODIGO DESC""",
            COD_FILIAL, *self._tomadores(cod_tomador), cod_remetente or cod_tomador, (cod_linha or '').upper())
        if not linhas:
            return dict(PADRAO_PRC), False
        return {k: v for k, v in linhas[0].items() if v is not None}, True

    def modelo_ipr(self, cod_tomador, cod_produto):
        linhas = self._linhas(
            """SELECT TOP 1 i.ESPECIE_VOLUME, i.NATUREZA, i.CUBAGEM FROM ITEM_PROG_CARGA i WITH (NOLOCK)
                 JOIN PROGRAMACAO_CARGA p WITH (NOLOCK) ON p.COD_FILIAL = i.COD_FILIAL AND p.CODIGO = i.CODIGO
                WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND i.COD_PRODUTO = ? ORDER BY i.ID_ITEM_PC DESC""",
            COD_FILIAL, *self._tomadores(cod_tomador), cod_produto)
        if linhas:
            return linhas[0]
        prod = self._linhas("SELECT ESPECIE_VOLUME, NATUREZA FROM PRODUTOS WHERE COD_PRODUTO = ?", cod_produto)
        return {**(prod[0] if prod else {}), 'CUBAGEM': 'N'}

    def ja_cadastrada(self, cod_tomador, ref):
        """Programações (não canceladas) do remetente, dos últimos DIAS_REF_REPETIDA dias (padrão 60,
        muda pelo .env), que já têm esta referência no REF_PEDIDO."""
        if not ref or not cod_tomador:
            return []
        dias = int(os.environ.get('DIAS_REF_REPETIDA') or DIAS_REF_REPETIDA)
        variantes = variantes_ref(ref)
        condicoes = ' OR '.join(['(i.REF_PEDIDO = ? OR i.REF_PEDIDO LIKE ? OR i.REF_PEDIDO LIKE ? OR i.REF_PEDIDO LIKE ?)'] * len(variantes))
        parametros = [p for v in variantes for p in (v, f'{v}/%', f'%/{v}', f'%/{v}/%')]
        return self._linhas(
            f"""SELECT DISTINCT p.CODIGO, p.SITUACAO, p.INCLUIDO_POR, CONVERT(varchar(16), p.INCLUIDO_EM, 120) AS INCLUIDO_EM,
                       pv.COD_PV AS PV, pv.PLACA AS PLACA_PV
                 FROM ITEM_PROG_CARGA i WITH (NOLOCK)
                 JOIN PROGRAMACAO_CARGA p WITH (NOLOCK) ON p.COD_FILIAL = i.COD_FILIAL AND p.CODIGO = i.CODIGO
                 {_PV_DA_PC}
                WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND p.SITUACAO <> 'C'
                  AND p.INCLUIDO_EM >= DATEADD(DAY, ?, GETDATE())
                  AND ({condicoes})""",
            COD_FILIAL, *self._tomadores(cod_tomador), -dias, *parametros)

    # -- terminais (TERMINAL_COLETA / TERMINAL_ENTREGA: código de cliente) ---------------------------------------
    def _historico_terminais(self, cod_tomador, coluna):
        assert coluna in ('TERMINAL_COLETA', 'TERMINAL_ENTREGA')
        return self._memo(('terminais', coluna, cod_tomador), lambda: self._linhas(
            f"""SELECT p.{coluna} AS COD, c.RAZAO_SOCIAL, c.NOME_CURTO, c.COD_MUNICIPIO, m.DESCRICAO AS CIDADE, m.ESTADO, COUNT(*) AS N
                  FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                  JOIN CLIENTES c ON c.COD_CLIENTE = p.{coluna}
                  LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO
                 WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND p.SITUACAO <> 'C' AND p.{coluna} IS NOT NULL
                   AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                 GROUP BY p.{coluna}, c.RAZAO_SOCIAL, c.NOME_CURTO, c.COD_MUNICIPIO, m.DESCRICAO, m.ESTADO
                 ORDER BY COUNT(*) DESC""", COD_FILIAL, *self._tomadores(cod_tomador)))

    def _historico_remetentes(self, cod_tomador):
        """Fornecedores do cliente: remetentes diferentes do tomador nas PCs dele (coleta no fornecedor)."""
        return self._memo(('remetentes', cod_tomador), lambda: self._linhas(
            f"""SELECT p.COD_REMETENTE AS COD, c.RAZAO_SOCIAL, c.NOME_CURTO, c.COD_MUNICIPIO, m.DESCRICAO AS CIDADE, m.ESTADO, COUNT(*) AS N
                  FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                  JOIN CLIENTES c ON c.COD_CLIENTE = p.COD_REMETENTE
                  LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO
                 WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND p.COD_REMETENTE <> p.COD_TOMADOR AND p.SITUACAO <> 'C'
                   AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                 GROUP BY p.COD_REMETENTE, c.RAZAO_SOCIAL, c.NOME_CURTO, c.COD_MUNICIPIO, m.DESCRICAO, m.ESTADO
                 ORDER BY COUNT(*) DESC""", COD_FILIAL, *self._tomadores(cod_tomador)))

    @staticmethod
    def _distintivas(nome, cidade):
        palavras_cidade = set(normalizar(cidade).split()) if cidade else set()
        return {p for p in _palavras(nome) if len(p) >= 4 and p not in _PALAVRAS_TERMINAL
                and p not in palavras_cidade and not p.isdigit()}

    @staticmethod
    def _nota(nome, cidade_n, distintivas, h, outra_cidade=0.0):
        nota = max(semelhanca(nome, h['RAZAO_SOCIAL']), semelhanca(nome, h['NOME_CURTO'] or ''))
        if distintivas & set(_palavras(f"{h['RAZAO_SOCIAL']} {h['NOME_CURTO'] or ''}")):
            nota += 0.35  # "Armazém Kappa" x "KAPPA ARMAZENS GERAIS LTDA": a palavra rara decide
        if cidade_n and normalizar_cidade(h['CIDADE']) == cidade_n:
            nota += 0.1
        elif cidade_n and h.get('CIDADE'):
            nota -= outra_cidade  # "CORREIAS TAURUS" Louveira x "UPSILON ... CORREIAS" Cosmópolis
        return nota

    @staticmethod
    def _logistica(*nomes):
        """Nome de armazém/operador logístico (TERMINAL_COLETA), não de fornecedor (remetente)."""
        palavras = set(normalizar(' '.join(n or '' for n in nomes)).replace('/', ' ').split())
        return bool(palavras & _PALAVRAS_LOGISTICA) or any(p.endswith('LOG') and len(p) > 4 for p in palavras)

    def _cadastro_geral(self, nome, cidade_n, distintivas):
        """[(nota, cliente)] do CLIENTES pela palavra mais rara do nome (com bônus para a mesma cidade)."""
        if not distintivas:
            return []
        # As duas palavras mais longas juntas (achar "CORREIAS TAURUS" e não qualquer "CORREIAS"); sem
        # resultado, só a mais longa.
        palavras = sorted(distintivas, key=lambda p: (-len(p), p))[:2]
        gerais = []
        for grupo in ([palavras, palavras[:1]] if len(palavras) > 1 else [palavras]):
            filtro = ' AND '.join(['(c.RAZAO_SOCIAL LIKE ? OR c.NOME_CURTO LIKE ?)'] * len(grupo))
            gerais = self._linhas(
                "SELECT TOP 30 c.COD_CLIENTE, c.RAZAO_SOCIAL, c.NOME_CURTO, c.COD_MUNICIPIO, m.DESCRICAO AS CIDADE, m.ESTADO "
                "FROM CLIENTES c LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO "
                f"WHERE {filtro} AND (c.SITUACAO IS NULL OR c.SITUACAO <> 'I')",
                *[f'%{p}%' for p in grupo for _ in (1, 2)])
            if gerais:
                break
        return sorted(((max(semelhanca(nome, c['RAZAO_SOCIAL']), semelhanca(nome, c['NOME_CURTO'] or ''))
                        + (0.2 if cidade_n and normalizar_cidade(c['CIDADE']) == cidade_n else 0), c) for c in gerais),
                      key=lambda x: x[0], reverse=True)

    def _terminal(self, tipo, cod_tomador, nome, cidade):
        """Terminal de entrega pelo nome do local no e-mail: aprendido > histórico do cliente > cadastro geral.

        Sem acerto, volta vazio com 'pendente': o e-mail fala de um local que pede decisão do operador
        (escolher o terminal ou deixar sem).
        """
        aprendido = self.aprendido(tipo, cod_tomador, f'{normalizar(nome)}|{normalizar(cidade)}')
        if aprendido == '':
            return vazio('já confirmado antes: sem terminal')
        if aprendido and self.cliente(aprendido):
            return _sugestao(int(aprendido), self.rotulo_cliente(self.cliente(aprendido)), 'alta', 'já confirmado antes')
        cidade_n = normalizar_cidade(cidade)
        distintivas = self._distintivas(nome, cidade)
        historico = self._historico_terminais(cod_tomador, tipo.upper())
        rotulo = lambda h: self.rotulo_cliente({**h, 'COD_CLIENTE': h['COD']})
        candidatos = [{'valor': h['COD'], 'rotulo': rotulo(h) + f" ({h['N']}x)"} for h in historico[:6]]
        pontuados = sorted(((self._nota(nome, cidade_n, distintivas, h), h) for h in historico),
                           key=lambda x: (x[0], x[1]['N']), reverse=True)
        if pontuados and pontuados[0][0] >= 0.7:
            nota, h = pontuados[0]
            return _sugestao(h['COD'], rotulo(h), 'alta' if nota >= 0.9 else 'media',
                             f"histórico ({h['N']} programações)", candidatos)
        notas = self._cadastro_geral(nome, cidade_n, distintivas)
        candidatos = [self._cand(c) for nota, c in notas[:5] if nota >= 0.45] + candidatos
        # Pelo cadastro geral, só com a cidade batendo também (evita "UPX SECA" -> qualquer "SECA").
        if notas and notas[0][0] >= 0.75 and (not cidade_n or normalizar_cidade(notas[0][1]['CIDADE']) == cidade_n):
            c = notas[0][1]
            return _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), 'media', 'cadastro de clientes', candidatos)
        mesma = [h for h in historico if cidade_n and normalizar_cidade(h['CIDADE']) == cidade_n]
        if mesma:
            h = mesma[0]
            return _sugestao(h['COD'], rotulo(h), 'media', f"terminal do histórico na mesma cidade ({h['N']}x)", candidatos)
        sugestao = vazio(f'"{nome}" não achado: escolha o terminal ou deixe sem', candidatos)
        sugestao['pendente'] = True
        return sugestao

    def _nome_do_cliente(self, tomador, cfg, nome):
        """O local de coleta é uma unidade do próprio cliente (CNPJ, marca do e-mail, razão social ou apelido)."""
        cliente = self.cliente(tomador.get('valor')) or {}
        proprios = [cliente.get('RAZAO_SOCIAL') or '', cliente.get('NOME_CURTO') or ''] + list((cfg or {}).get('apelidos') or [])
        marcas = {p for p in _palavras((cfg or {}).get('nome') or '') if len(p) >= 4}
        return bool(tomador.get('origem') == 'CNPJ da coleta' or marcas & set(_palavras(nome))
                    or any(semelhanca(nome, p) >= 0.6 for p in proprios if p))

    def tomador_que_recebe(self, tomador, cfg, carga, destino, remetente=None):
        """Compra do cliente num fornecedor (coleta fora das unidades dele, entrega numa delas): no ERP o
        tomador é a unidade que recebe (COD_TOMADOR = COD_DESTINATARIO em 99% dessas PCs).

        Sem `remetente` (antes de procurar o local de coleta): só troca se o e-mail não fixou a unidade e o
        local de coleta não é o próprio cliente (transferência entre unidades fica como está). Com o
        remetente achado: troca se ele é um fornecedor (não é uma unidade do cliente).
        """
        unidades = {int(u) for u in (cfg or {}).get('cod_remetentes') or []}
        if not destino or int(destino) not in unidades:
            return tomador
        if int(destino) == tomador.get('valor') and (remetente is None or tomador.get('confianca') == 'alta'):
            return tomador  # já é quem recebe (com fornecedor achado, passa a 'alta' abaixo)
        if remetente is None:
            nome = carga.get('coleta_nome')
            if tomador.get('confianca') == 'alta' or not nome or self._nome_do_cliente(tomador, cfg, nome):
                return tomador
        elif not remetente or int(remetente) in unidades:
            return tomador
        recebe = self.cliente(destino)
        if not recebe:
            return tomador
        return _sugestao(recebe['COD_CLIENTE'], self.rotulo_cliente(recebe), 'alta', 'unidade do cliente que recebe',
                         tomador.get('candidatos'))

    def local_de_coleta(self, tomador, cfg, carga):
        """(remetente, TERMINAL_COLETA) pelo local de coleta do e-mail; com a regra UNIDADES_POR_NOME, o remetente é a
        unidade do cliente no operador (marcada 'tambem_tomador': o montar põe ela também no tomador)."""
        remetente, terminal = self._local_de_coleta(tomador, cfg, carga)
        regra = self._unidade_por_nome(tomador.get('valor'), carga.get('coleta_nome'))
        if not regra:
            return remetente, terminal
        codigo, origem = regra
        if not terminal.get('valor') and remetente.get('valor') not in (None, '', tomador.get('valor'), codigo):
            terminal = {**remetente}  # o operador entrou como fornecedor: ele é o terminal
        return {**_sugestao(codigo, self.rotulo_cliente(self.cliente(codigo)), 'alta', origem), 'tambem_tomador': True}, terminal

    def _unidade_por_nome(self, cod_tomador, nome):
        """(unidade, origem) da regra UNIDADES_POR_NOME, se o local cita o operador e o cliente é do grupo."""
        palavras = re.split(r'[^A-Z0-9]+', normalizar(nome).upper())
        regra = next((UNIDADES_POR_NOME[p] for p in palavras if p in UNIDADES_POR_NOME), None)
        if not (regra and cod_tomador and self.cliente(regra[0]) and self.cliente(cod_tomador)):
            return None
        raiz = _raiz_cnpj(self.cliente(regra[0]).get('CNPJ_NUM'))
        return regra if raiz and raiz == _raiz_cnpj(self.cliente(cod_tomador).get('CNPJ_NUM')) else None

    @staticmethod
    def tomador_do_historico(cod_tomador):
        """Tomador cujo histórico (e de-para aprendido) vale para este: a unidade principal do cliente."""
        return HISTORICO_DO_TOMADOR.get(int(cod_tomador), int(cod_tomador)) if cod_tomador not in (None, '') else cod_tomador

    @staticmethod
    def _tomadores(cod_tomador):
        """Os dois códigos do filtro "COD_TOMADOR IN (?, ?)": o tomador e o par dele (Beta SBC <-> Beta
        Embu); sem par, o mesmo código duas vezes."""
        return int(cod_tomador), _PAR_DO_TOMADOR.get(int(cod_tomador), int(cod_tomador))

    def _local_de_coleta(self, tomador, cfg, carga):
        """(remetente, TERMINAL_COLETA) pelo local de coleta do e-mail.

        No ERP, coleta num fornecedor do cliente vai com o fornecedor no remetente e o cliente só no
        tomador (Zeta Leme -> Alfa Jacareí: COD_REMETENTE 2101, COD_TOMADOR 1101, linha LEMJAC, sem TERMINAL_COLETA).
        O TERMINAL_COLETA é o armazém/operador onde está a carga do próprio cliente (OPL, Kappa), com remetente =
        tomador. Ordem: unidade do cliente > aprendido > CNPJ > histórico do cliente (fornecedores e
        terminais, o que bate melhor com o nome) > mesma cidade do cliente > cadastro geral. Sem acerto,
        o remetente fica vazio para o operador escolher (ou o terminal, se o nome é de armazém).
        """
        cod_tomador = tomador.get('valor')
        nome, cidade = carga.get('coleta_nome'), carga.get('coleta_cidade')
        if not cod_tomador:
            return tomador, vazio('sem remetente')
        if not nome:
            return tomador, vazio('sem local de coleta no e-mail')
        cliente = self.cliente(cod_tomador) or {}
        if self._nome_do_cliente(tomador, cfg, nome):
            return tomador, vazio('coleta no próprio cliente')
        fixo = next((TERMINAIS_POR_NOME[p] for p in normalizar(nome).replace('/', ' ').replace('(', ' ').split()
                     if p in TERMINAIS_POR_NOME), None)
        if fixo and self.cliente(fixo):
            return tomador, _sugestao(fixo, self.rotulo_cliente(self.cliente(fixo)), 'alta', 'regra: armazém TranspX = OPL')

        def fornecedor(c, confianca, origem, candidatos=None):
            return (_sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), confianca, origem, candidatos),
                    vazio('coleta no remetente (fornecedor)'))

        def terminal(c, confianca, origem, candidatos=None):
            return tomador, _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), confianca, origem, candidatos)

        # Aprendido: remetente e terminal são guardados juntos. Terminal aprendido sem o remetente é de antes
        # da separação (o fornecedor ia no terminal: OMEGA na PC 114412) e não vale sozinho.
        chave = f'{normalizar(nome)}|{normalizar(cidade)}'
        rem_aprendido, ter_aprendido = self.aprendido('remetente', cod_tomador, chave), self.aprendido('terminal_coleta', cod_tomador, chave)
        if rem_aprendido and self.cliente(rem_aprendido):
            if int(rem_aprendido) != int(cod_tomador):
                return fornecedor(self.cliente(rem_aprendido), 'alta', 'já confirmado antes')
            if ter_aprendido and self.cliente(ter_aprendido):
                return terminal(self.cliente(ter_aprendido), 'alta', 'já confirmado antes')
            if ter_aprendido == '':
                return tomador, vazio('já confirmado antes: coleta no próprio cliente')

        hist_rem, hist_ter = self._historico_remetentes(cod_tomador), self._historico_terminais(cod_tomador, 'TERMINAL_COLETA')
        cnpj = formatar_cnpj(carga.get('coleta_cnpj'))
        if cnpj:
            achados = self._linhas("SELECT COD_CLIENTE FROM CLIENTES WHERE CNPJ_NUM = ? AND (SITUACAO IS NULL OR SITUACAO <> 'I')", cnpj)
            if len(achados) == 1 and achados[0]['COD_CLIENTE'] != cod_tomador and self.cliente(achados[0]['COD_CLIENTE']):
                c = self.cliente(achados[0]['COD_CLIENTE'])
                usos_ter = next((h['N'] for h in hist_ter if h['COD'] == c['COD_CLIENTE']), 0)
                usos_rem = next((h['N'] for h in hist_rem if h['COD'] == c['COD_CLIENTE']), 0)
                if usos_ter > usos_rem or (not usos_rem and self._logistica(c['RAZAO_SOCIAL'], c.get('NOME_CURTO'))):
                    return terminal(c, 'alta', 'CNPJ da coleta')
                return fornecedor(c, 'alta', 'CNPJ da coleta')

        cidade_n = normalizar_cidade(cidade)
        distintivas = self._distintivas(nome, cidade)
        rotulo = lambda h: self.rotulo_cliente({**h, 'COD_CLIENTE': h['COD']})
        # O mesmo cliente nas duas listas (fornecedor e terminal): vale o papel em que ele aparece mais.
        pontuados = sorted(((self._nota(nome, cidade_n, distintivas, h, outra_cidade=0.2), h['N'], papel, h)
                            for papel, hist in (('remetente', hist_rem), ('terminal_coleta', hist_ter)) for h in hist),
                           key=lambda x: (x[0], x[1]), reverse=True)
        cands_rem = [{'valor': h['COD'], 'rotulo': rotulo(h) + f" ({h['N']}x)"}
                     for nota, _, papel, h in pontuados if papel == 'remetente' and nota >= 0.45][:5]
        cands_ter = [{'valor': h['COD'], 'rotulo': rotulo(h) + f" ({h['N']}x)"} for h in hist_ter[:6]]
        if pontuados and pontuados[0][0] >= 0.7:
            nota, _, papel, h = pontuados[0]
            c, confianca, origem = {**h, 'COD_CLIENTE': h['COD']}, 'alta' if nota >= 0.9 else 'media', f"histórico ({h['N']} programações)"
            if papel == 'remetente' and self._logistica(h['RAZAO_SOCIAL'], h['NOME_CURTO']):
                return terminal(c, 'media', origem, cands_ter)  # transportadora/armazém: a carga é do cliente
            return fornecedor(c, confianca, origem, cands_rem) if papel == 'remetente' else terminal(c, confianca, origem, cands_ter)
        if cliente.get('CIDADE') and cidade_n and normalizar_cidade(cliente['CIDADE']) == cidade_n:
            return tomador, vazio('coleta na unidade do cliente')
        notas = self._cadastro_geral(nome, cidade_n, distintivas)
        cands_gerais = [self._cand(c) for nota, c in notas[:5] if nota >= 0.45]
        # Pelo cadastro geral, só com a cidade batendo também (evita "UPX SECA" -> qualquer "SECA").
        if notas and notas[0][0] >= 0.75 and (not cidade_n or normalizar_cidade(notas[0][1]['CIDADE']) == cidade_n):
            c = notas[0][1]
            if self._logistica(nome, c['RAZAO_SOCIAL'], c.get('NOME_CURTO')):
                return terminal(c, 'media', 'cadastro de clientes', cands_gerais + cands_ter)
            return fornecedor(c, 'media', 'cadastro de clientes', cands_gerais + cands_rem)
        mesma = [h for h in hist_ter if cidade_n and normalizar_cidade(h['CIDADE']) == cidade_n]
        if mesma:  # "Campinas TranspX (7001)": o terminal do cliente naquela cidade
            h = mesma[0]
            return terminal({**h, 'COD_CLIENTE': h['COD']}, 'media', f"terminal do histórico na mesma cidade ({h['N']}x)",
                            cands_gerais + cands_ter)
        if self._logistica(nome):
            sugestao = vazio(f'"{nome}" não achado: escolha o terminal ou deixe sem', cands_gerais + cands_ter)
            sugestao['pendente'] = True
            return tomador, sugestao
        proprio = [self._cand(cliente, ' (o próprio cliente: coleta em terminal)')] if cliente else []
        return (vazio(f'coleta em "{nome}": escolha o remetente (fornecedor)', cands_gerais + cands_rem + proprio),
                vazio('coleta no remetente (fornecedor)'))

    def terminal_entrega(self, cod_tomador, nome, cidade, cod_destinatario=None, destinatario_nome=None):
        """TERMINAL_ENTREGA: onde o veículo descarrega quando não é o destinatário (redespacho, REDEX, armazém)."""
        if nome:
            if destinatario_nome and semelhanca(nome, destinatario_nome) >= 0.8:
                return vazio('entrega no próprio destinatário')
            return self._terminal('terminal_entrega', cod_tomador, nome, cidade)
        if cod_destinatario:  # sem local no e-mail: o padrão do destinatário (ex.: exportação sempre pelo REDEX)
            historico = self._linhas(
                f"""SELECT p.TERMINAL_ENTREGA AS COD, COUNT(*) AS N FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                      JOIN ITEM_PROG_CARGA i WITH (NOLOCK) ON i.COD_FILIAL = p.COD_FILIAL AND i.CODIGO = p.CODIGO
                     WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND i.COD_DESTINATARIO = ? AND p.SITUACAO <> 'C'
                       AND p.INCLUIDO_EM >= DATEADD(MONTH, -{MESES_HISTORICO}, GETDATE())
                     GROUP BY p.TERMINAL_ENTREGA ORDER BY COUNT(*) DESC""", COD_FILIAL, *self._tomadores(cod_tomador), int(cod_destinatario))
            total = sum(h['N'] for h in historico)
            if historico and historico[0]['COD'] and historico[0]['N'] >= 2 and historico[0]['N'] / total >= 0.6:
                c = self.cliente(historico[0]['COD'])
                if c:
                    return _sugestao(c['COD_CLIENTE'], self.rotulo_cliente(c), 'media',
                                     f"histórico do destinatário ({historico[0]['N']} de {total})")
        return vazio('sem terminal no e-mail')

    def parecidas(self, cod_tomador, cod_destinatario, peso_kg, dias=10):
        """Programações recentes do mesmo remetente e destinatário com peso parecido (±2%).

        Para e-mails sem referência (OT): só avisa, não bloqueia — o mesmo cliente pode pedir
        duas cargas iguais na semana.
        """
        if not (cod_tomador and cod_destinatario and peso_kg):
            return []
        return self._linhas(
            f"""SELECT DISTINCT p.CODIGO, p.SITUACAO, p.INCLUIDO_POR, CONVERT(varchar(16), p.INCLUIDO_EM, 120) AS INCLUIDO_EM,
                       pv.COD_PV AS PV, pv.PLACA AS PLACA_PV
                 FROM ITEM_PROG_CARGA i WITH (NOLOCK)
                 JOIN PROGRAMACAO_CARGA p WITH (NOLOCK) ON p.COD_FILIAL = i.COD_FILIAL AND p.CODIGO = i.CODIGO
                 {_PV_DA_PC}
                WHERE p.COD_FILIAL = ? AND p.COD_TOMADOR IN (?, ?) AND i.COD_DESTINATARIO = ? AND p.SITUACAO <> 'C'
                  AND p.INCLUIDO_EM >= DATEADD(DAY, ?, GETDATE()) AND ABS(i.PESO_BRUTO - ?) <= ?""",
            COD_FILIAL, *self._tomadores(cod_tomador), int(cod_destinatario), -int(dias), float(peso_kg), float(peso_kg) * 0.02)


# ----------------------------------------------------------------------------------------------
# Buscas da tela (autocomplete)
# ----------------------------------------------------------------------------------------------
def buscar_clientes(conn, termo):
    termo = (termo or '').strip()
    cur = conn.cursor()
    try:
        if termo.isdigit():
            cur.execute("SELECT TOP 15 c.COD_CLIENTE, c.RAZAO_SOCIAL, m.DESCRICAO, m.ESTADO FROM CLIENTES c "
                        "LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO WHERE c.COD_CLIENTE = ? OR c.CNPJ_NUM LIKE ?",
                        int(termo), f'%{termo}%')
        else:
            cur.execute("SELECT TOP 15 c.COD_CLIENTE, c.RAZAO_SOCIAL, m.DESCRICAO, m.ESTADO FROM CLIENTES c "
                        "LEFT JOIN MUNICIPIOS m ON m.COD_MUNICIPIO = c.COD_MUNICIPIO "
                        "WHERE (c.RAZAO_SOCIAL LIKE ? OR c.NOME_CURTO LIKE ?) AND (c.SITUACAO IS NULL OR c.SITUACAO <> 'I') "
                        "ORDER BY c.RAZAO_SOCIAL", f'%{termo}%', f'%{termo}%')
        return [{'valor': r[0], 'rotulo': f"{r[0]} · {(r[1] or '').strip()} — {(r[2] or '').strip()}/{r[3] or ''}"}
                for r in cur.fetchall()]
    finally:
        cur.close()


def buscar_produtos(conn, termo):
    termo = (termo or '').strip()
    cur = conn.cursor()
    try:
        cur.execute("SELECT TOP 15 COD_PRODUTO, DESCRICAO FROM PRODUTOS WHERE DESCRICAO LIKE ? OR CAST(COD_PRODUTO AS varchar) = ? "
                    "ORDER BY DESCRICAO", f'%{termo}%', termo)
        return [{'valor': r[0], 'rotulo': f"{r[0]} · {(r[1] or '').strip()}"} for r in cur.fetchall()]
    finally:
        cur.close()


def buscar_linhas(conn, termo):
    termo = (termo or '').strip().upper()
    cur = conn.cursor()
    try:
        cur.execute("SELECT TOP 15 COD_LINHA, PONTO_INICIO, PONTO_FIM, COD_REGIAO, DISTANCIA_KM, SITUACAO FROM LINHAS "
                    "WHERE COD_FILIAL = ? AND (COD_LINHA LIKE ? OR PONTO_FIM LIKE ?) AND (SITUACAO IS NULL OR SITUACAO = 'A') "
                    "ORDER BY COD_LINHA", COD_FILIAL, f'{termo}%', f'{termo}%')
        colunas = [c[0] for c in cur.description]
        return [{'valor': d['COD_LINHA'], 'rotulo': Resolvedor.rotulo_linha(d)}
                for d in (dict(zip(colunas, r)) for r in cur.fetchall())]
    finally:
        cur.close()


def listar_frotas(conn):
    cur = conn.cursor()
    try:
        cur.execute("SELECT COD_FROTA, DESCRICAO FROM TIPOS_FROTA WHERE COD_FILIAL = ? AND DESCRICAO IS NOT NULL AND LTRIM(DESCRICAO) <> '' "
                    "ORDER BY COD_FROTA", COD_FILIAL)
        return [{'valor': r[0], 'rotulo': f"{r[0]} · {r[1].strip()}"} for r in cur.fetchall()]
    finally:
        cur.close()
