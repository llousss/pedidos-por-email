"""Entrada de e-mail, de-para (sem banco), montagem das linhas e gravação com conexão falsa."""
import os
import sys
from datetime import datetime

import pyodbc
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depara  # noqa: E402
import entrada  # noqa: E402
import programacao  # noqa: E402

EML_GRUPO = b"""From: "'Fulano, Beltrano' via Operacional" <operacional@transportadora.example>
X-Original-Sender: beltrano.fulano@gama.example
Authentication-Results: mx.google.com; dkim=pass header.i=@transportadora.example; spf=pass; dmarc=pass
Subject: Reserva de veiculo - Entrega 05/10/2026
Date: Wed, 30 Sep 2026 15:02:00 -0300
Message-ID: <abc@exemplo>
Content-Type: text/plain; charset=utf-8

Reservar um veiculo carreta para coleta em Atibaia no dia 02/10/2026.
"""


def test_eml_do_grupo_usa_o_remetente_original():
    msg = entrada.de_eml(EML_GRUPO, origem='gmail', dominios_internos=('transportadora.example',))
    assert msg.remetente == 'beltrano.fulano@gama.example'
    assert msg.dominio == 'gama.example'
    assert msg.autenticado is True
    assert msg.message_id == '<abc@exemplo>'
    assert 'carreta' in msg.corpo


def test_autenticacao():
    assert entrada.autenticacao_ok(['mx.google.com; dkim=pass; spf=pass; dmarc=pass']) is True
    assert entrada.autenticacao_ok(['mx.google.com; spf=fail; dmarc=fail']) is False
    assert entrada.autenticacao_ok([]) is None


def test_encaminhado_pula_endereco_interno():
    corpo = ("De: 'Fulano' via Operacional <operacional@transportadora.example>\n...\n"
             "De: Canal, Ciclano <ciclano@gama.example>\nEnviado: ...")
    assert entrada.remetente_encaminhado(corpo, ('transportadora.example',)) == ('Canal, Ciclano', 'ciclano@gama.example')


def test_html_para_texto():
    assert entrada.html_para_texto('<p>OT nr : 1<br>Cliente: X</p><style>x{}</style>') == 'OT nr : 1\nCliente: X'


def test_semelhanca_de_nomes():
    assert depara.semelhanca('MURAL-PINTURAS DO BRASIL IND E', 'MURAL PINTURAS DO BRASIL IND E COM LTDA') >= 0.85
    assert depara.semelhanca('HEXA LTDA', 'POLIX COMPOSITES BRAZIL LTDA') < 0.5
    assert depara.formatar_cnpj('12345678000201') == '12.345.678/0002-01'


class ResolvedorFalso:
    def dados_linha(self, cod_linha):
        return {'COD_LINHA': cod_linha, 'COD_REGIAO': 9, 'PONTO_INICIO': 'JAC', 'PONTO_FIM': 'SPA', 'DISTANCIA_KM': 126}

    def modelo_prc(self, cod_tomador, cod_linha=None, cod_remetente=None):
        return {'COD_PADRAO': 1, 'COD_TIPO_CARGA': 1, 'CONTATO': '148', 'ALOCADO': 'S'}, True

    def cliente(self, codigo):
        return {'COD_CLIENTE': codigo, 'COD_MUNICIPIO': 6869 if codigo == 1101 else 2940}

    def modelo_ipr(self, cod_remetente, cod_produto):
        return {'ESPECIE_VOLUME': 'PALLET', 'NATUREZA': 'DIVERSOS', 'CUBAGEM': 'N'}

    def ja_cadastrada(self, cod_remetente, ref):
        return []


def _sug(valor):
    return {'valor': valor, 'rotulo': str(valor), 'confianca': 'alta', 'origem': 'teste', 'candidatos': []}


def _proposta(**extra):
    p = {'cod_remetente': _sug(1101), 'cod_linha': _sug('jacspa'), 'cod_frota': _sug(5),
         'coleta_data': '2026-10-01', 'coleta_hora': '07:30', 'entrega_data': '2026-10-02', 'entrega_hora': None,
         'observacoes': 'SIM 33/1090', 'ref_cliente': '5432730',
         'itens': [{'cod_destinatario': _sug(15899), 'cod_produto': _sug(177), 'especie_volume': None, 'qtd_volumes': 6, 'peso_bruto': 6000.0,
                    'ref_pedido': '5432730'}]}
    p.update(extra)
    return p


def test_linhas_para_gravar():
    prc, iprs = programacao.linhas_para_gravar(_proposta(), ResolvedorFalso(), 'joana', agora=datetime(2026, 10, 1, 9, 0, 33))
    assert prc['COD_LINHA'] == 'JACSPA' and prc['COD_REGIAO'] == '9'
    assert prc['COD_REMETENTE'] == prc['COD_TOMADOR'] == 1101 and prc['MUN_REMETENTE'] == 6869
    assert prc['COLETA_EM'] == datetime(2026, 10, 1, 7, 30)
    assert prc['ENTREGA_EM'] == datetime(2026, 10, 2, 9, 0)  # entrega sem horário: hora do cadastro
    # sem data: data/hora do cadastro (o painel do ERP não mostra PC sem data); entrega igual à coleta
    sem_data = programacao.linhas_para_gravar(_proposta(coleta_data=None, coleta_hora=None, entrega_data=None), ResolvedorFalso(), 'joana',
                                              agora=datetime(2026, 10, 7, 14, 32, 10))[0]
    assert sem_data['COLETA_EM'] == sem_data['ENTREGA_EM'] == datetime(2026, 10, 7, 14, 32)
    assert prc['PLACA'] is None and prc['SITUACAO'] == 'D'
    assert prc['ALOCADO'] == 'N'  # sem PV a PC não fica alocada, mesmo com o modelo copiado dizendo 'S'
    assert prc['INCLUIDO_POR'] == prc['ALTERADO_POR'] == 'JOANA' and prc['INCLUIDO_EM'] == datetime(2026, 10, 1, 9, 0)
    assert prc['CONTATO'] == '148'
    item = iprs[0]
    assert (item['COD_DESTINATARIO'], item['MUN_DESTINO'], item['COD_PRODUTO']) == (15899, 2940, 177)
    assert item['ESPECIE_VOLUME'] == 'PALLET' and item['PESO_BRUTO'] == item['PESO_CALCULO'] == 6000.0
    assert item['REF_PEDIDO'] == '5432730'


def test_pendencias():
    assert programacao.pendencias(_proposta()) == []
    faltando = _proposta(cod_linha={'valor': None})
    faltando['itens'][0]['peso_bruto'] = None
    assert programacao.pendencias(faltando) == ['Linha', 'Peso do item 1']


class CursorFalso:
    def __init__(self, conn):
        self.conn = conn
        self._resultado = None

    def execute(self, sql, *params):
        self.conn.comandos.append((sql, params))
        if sql.startswith('SELECT ISNULL(MAX(CODIGO)'):
            self._resultado = (self.conn.proximo,)
        elif sql.startswith('SELECT ISNULL(MAX(ID_ITEM_PC)'):
            self._resultado = (500,)
        elif sql.startswith('INSERT INTO PROGRAMACAO_CARGA') and self.conn.colidir:
            self.conn.colidir -= 1
            self.conn.proximo += 1
            raise pyodbc.IntegrityError('23000', 'PK')

    def fetchone(self):
        return self._resultado

    def close(self):
        pass


class ConexaoFalsa:
    def __init__(self, colidir=0):
        self.comandos, self.commits, self.rollbacks = [], 0, 0
        self.proximo, self.colidir = 114128, colidir

    def cursor(self):
        return CursorFalso(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


def test_gravar_numera_e_insere_numa_transacao():
    conn = ConexaoFalsa()
    assert programacao.gravar(conn, _proposta(), ResolvedorFalso(), 'JOANA') == (114128, None)
    inserts = [c for c in conn.comandos if c[0].startswith('INSERT')]
    assert [i[0].split()[2] for i in inserts] == ['PROGRAMACAO_CARGA', 'ITEM_PROG_CARGA']
    assert all('?' in sql and len(params[0]) == sql.count('?') for sql, params in inserts)  # sempre parametrizado
    assert conn.commits == 1 and conn.rollbacks == 0


def test_gravar_tenta_de_novo_quando_o_numero_colide():
    conn = ConexaoFalsa(colidir=1)
    assert programacao.gravar(conn, _proposta(), ResolvedorFalso(), 'JOANA') == (114129, None)
    assert conn.rollbacks == 1 and conn.commits == 1


def test_gravar_recusa_duplicada():
    class ComDuplicada(ResolvedorFalso):
        def ja_cadastrada(self, cod_remetente, ref):
            return [{'CODIGO': 114099, 'SITUACAO': 'D', 'INCLUIDO_POR': 'JOANA', 'INCLUIDO_EM': '2026-09-30 18:07'}]
    conn = ConexaoFalsa()
    with pytest.raises(ValueError, match='114099'):
        programacao.gravar(conn, _proposta(), ComDuplicada(), 'JOANA')
    assert not [c for c in conn.comandos if c[0].startswith('INSERT')]


def test_x_original_sender_so_vale_vindo_do_grupo_interno():
    falso = EML_GRUPO.replace(b'<operacional@transportadora.example>', b'<alguem@golpe.example>')
    msg = entrada.de_eml(falso, origem='gmail', dominios_internos=('transportadora.example',))
    assert msg.remetente == 'alguem@golpe.example'


def test_charset_desconhecido_nao_derruba_a_leitura():
    bruto = EML_GRUPO.replace(b'charset=utf-8', b'charset=x-inexistente')
    msg = entrada.de_eml(bruto, origem='gmail', dominios_internos=('transportadora.example',))
    assert 'carreta' in msg.corpo


def test_duplicidade_e_conferida_depois_da_trava():
    ordem = []

    class Registrando(ResolvedorFalso):
        def ja_cadastrada(self, cod_remetente, ref):
            ordem.append('checagem')
            return []

    conn = ConexaoFalsa()
    original = conn.cursor

    def cursor():
        cur = original()
        execute = cur.execute

        def registrar(sql, *params):
            if 'UPDLOCK' in sql and 'PROGRAMACAO_CARGA' in sql:
                ordem.append('trava')
            return execute(sql, *params)
        cur.execute = registrar
        return cur
    conn.cursor = cursor
    programacao.gravar(conn, _proposta(), Registrando(), 'JOANA')
    assert ordem == ['trava', 'checagem']


REGRAS_TIPO_OPERACAO = {
    'valores': ['ALFAREV', 'SILICA', 'GAMA1'],
    'regras': [{'cod_remetente': 1101, 'produto_contem': ['PSISIL', 'OMISIL'], 'valor': 'SILICA'},
               {'cod_remetente': 1101, 'valor': 'ALFAREV'}, {'cod_remetente': 1301, 'valor': 'GAMA1'}],
}


def test_tipo_operacao_pela_familia_do_produto():
    proposta = _proposta()
    assert programacao.sugerir_tipo_operacao(proposta, REGRAS_TIPO_OPERACAO)['valor'] == 'ALFAREV'
    proposta['itens'][0]['cod_produto'] = {**_sug(14718), 'rotulo': '14718 · PSISIL 125 GR BB / PACKLESS'}
    sugestao = programacao.sugerir_tipo_operacao(proposta, REGRAS_TIPO_OPERACAO)
    assert (sugestao['valor'], sugestao['confianca']) == ('SILICA', 'media')  # sempre "confira"
    assert programacao.sugerir_tipo_operacao(_proposta(cod_remetente=_sug(1102)), REGRAS_TIPO_OPERACAO)['valor'] is None


def test_tipo_operacao_so_da_lista_e_vai_para_a_programacao_carga():
    assert programacao.tipo_operacao_valido('alfarev', REGRAS_TIPO_OPERACAO) == 'ALFAREV'
    assert programacao.tipo_operacao_valido('', REGRAS_TIPO_OPERACAO) is None
    with pytest.raises(ValueError):
        programacao.tipo_operacao_valido('QUALQUER', REGRAS_TIPO_OPERACAO)
    prc, _ = programacao.linhas_para_gravar(_proposta(tipo_operacao=_sug('SILICA')), ResolvedorFalso(), 'JOANA')
    assert prc['TIPO_OPERACAO'] == 'SILICA'
    prc, _ = programacao.linhas_para_gravar(_proposta(), ResolvedorFalso(), 'JOANA')
    assert prc['TIPO_OPERACAO'] is None
    assert 'TIPO_OPERACAO' in programacao.a_conferir(_proposta(tipo_operacao={**_sug('ALFAREV'), 'confianca': 'media'}))


def test_colunas_de_valor_vao_zeradas_como_no_erp():
    prc, iprs = programacao.linhas_para_gravar(_proposta(), ResolvedorFalso(), 'JOANA')
    assert prc['CAMPO_ZERO_14'] == 0 and prc['CAMPO_ZERO_01'] == 0 and prc['CAMPO_ZERO_42'] == 0
    assert iprs[0]['VALOR_MERCADORIA'] == 0 and iprs[0]['CAMPO_ZERO_46'] == '0'
    assert iprs[0]['PESO_BRUTO'] == 6000.0  # o zero não pisa nos campos preenchidos
