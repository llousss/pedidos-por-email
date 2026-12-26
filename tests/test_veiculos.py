"""Placa, motorista e PV (PROGRAMACAO_VEICULO): conferência no ERP, linhas da PV, ordem da gravação e a tela Veículos."""
import json
import os
import sys
import tempfile
from datetime import date, datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import programacao  # noqa: E402
import tela  # noqa: E402
import veiculo as vei  # noqa: E402
from entrada import Mensagem  # noqa: E402
from test_fluxo import ConexaoFalsa, CursorFalso, ResolvedorFalso, _proposta, _sug  # noqa: E402

HOJE = date(2026, 10, 8)
VEICULOS = {
    'ABC1D23': {'COD_VEICULO': 'ABC1D23', 'SITUACAO': '1', 'CATEGORIA_VEICULO': '2', 'COD_FROTA': 5, 'FROTA': 'CAMINHAO TRUCK', 'PLACA_CARRETA': None, 'COD_MOTORISTA': 84},
    'CAV1A11': {'COD_VEICULO': 'CAV1A11', 'SITUACAO': '1', 'CATEGORIA_VEICULO': '1', 'COD_FROTA': 4, 'FROTA': 'CAVALO MECANICO', 'PLACA_CARRETA': 'DEF4G56', 'COD_MOTORISTA': 85},
    'DEF4G56': {'COD_VEICULO': 'DEF4G56', 'SITUACAO': '1', 'CATEGORIA_VEICULO': '7', 'COD_FROTA': 26, 'FROTA': 'CARRETA', 'PLACA_CARRETA': None, 'COD_MOTORISTA': None},
    'SEM0M00': {'COD_VEICULO': 'SEM0M00', 'SITUACAO': '1', 'CATEGORIA_VEICULO': '2', 'COD_FROTA': 5, 'FROTA': 'CAMINHAO TRUCK', 'PLACA_CARRETA': None, 'COD_MOTORISTA': None},
    'INA3T33': {'COD_VEICULO': 'INA3T33', 'SITUACAO': '3', 'CATEGORIA_VEICULO': '2', 'COD_FROTA': 5, 'FROTA': 'CAMINHAO TRUCK', 'PLACA_CARRETA': None, 'COD_MOTORISTA': 84},
    'BAI2X22': {'COD_VEICULO': 'BAI2X22', 'SITUACAO': '2', 'CATEGORIA_VEICULO': '2', 'COD_FROTA': 5, 'FROTA': 'CAMINHAO TRUCK', 'PLACA_CARRETA': None, 'COD_MOTORISTA': 84},
}
# 84 com CNH longe de vencer: os testes das rotas (fixture tela_veiculos) conferem contra a data de hoje, não o HOJE
MOTORISTAS = {
    84: {'COD_MOTORISTA': 84, 'NOME_MOTORISTA': 'JOAO SILVA', 'FONE_CELULAR': '(019) 99123-4567', 'SITUACAO': 'A', 'VALIDADE_CNH': datetime(2099, 12, 31)},
    85: {'COD_MOTORISTA': 85, 'NOME_MOTORISTA': 'PEDRO SEM CEL', 'FONE_CELULAR': '', 'SITUACAO': 'A', 'VALIDADE_CNH': datetime(2026, 11, 5)},
    86: {'COD_MOTORISTA': 86, 'NOME_MOTORISTA': 'ANTIGO', 'FONE_CELULAR': '11999998888', 'SITUACAO': 'I', 'VALIDADE_CNH': None},
    87: {'COD_MOTORISTA': 87, 'NOME_MOTORISTA': 'CNH VENCIDA', 'FONE_CELULAR': '19991112222', 'SITUACAO': 'A', 'VALIDADE_CNH': datetime(2026, 9, 1)},
}


class CursorTabela:
    """Responde as consultas do veiculo.py pelo texto do SQL, com as tabelas acima."""
    def __init__(self, conn):
        self.conn, self.description, self._linhas = conn, None, []

    def execute(self, sql, *params):
        self.conn.consultas.append(sql)
        linhas = []
        if 'FROM VEICULOS v' in sql:
            linhas = [VEICULOS[params[-1]]] if params[-1] in VEICULOS else []
        elif 'FROM MOTORISTAS' in sql:
            linhas = [MOTORISTAS[params[0]]] if params[0] in MOTORISTAS else []
        elif 'FROM CURSOS_REALIZADOS' in sql:  # validade do MOPP (COD_MOTORISTA) ou do checklist GR (COD_VEICULO)
            coluna = 'COD_MOTORISTA' if 'WHERE COD_MOTORISTA' in sql else 'COD_VEICULO'
            linhas = [{'VALIDO_ATE': self.conn.cursos.get((coluna, params[0]))}]
        elif 'FROM PROGRAMACAO_VEICULO' in sql:
            linhas = self.conn.pvs_abertas
        elif 'COLETA_EM, INCLUIDO_EM FROM PROGRAMACAO_CARGA' in sql:
            linhas = [{'COLETA_EM': datetime(2026, 10, 9, 7, 0), 'INCLUIDO_EM': datetime(2026, 10, 8, 10, 0)}]
        colunas = list(linhas[0]) if linhas else ['X']
        self.description = [(c,) for c in colunas]
        self._linhas = [tuple(linha[c] for c in colunas) for linha in linhas]

    def fetchall(self):
        return self._linhas

    def close(self):
        pass


class ConexaoTabela:
    def __init__(self, pvs_abertas=(), cursos=None):
        self.consultas, self.pvs_abertas, self.cursos = [], list(pvs_abertas), dict(cursos or {})

    def cursor(self):
        return CursorTabela(self)

    def close(self):
        pass

    def rollback(self):
        pass


CONTEXTO = {'cod_frota': 5, 'frota_pedida': 'CAMINHAO TRUCK', 'coleta_data': '2026-10-09', 'coleta_hora': '07:00', 'cod_tomador': 1101}


def _conferir(escolha, contexto=None, conn=None):
    return vei.conferir(conn or ConexaoTabela(), escolha, {**CONTEXTO, **(contexto or {})}, hoje=HOJE)


# ---------------------------------------------------------------------------------- busca de placa e motorista
class ConexaoBusca:
    """Guarda a consulta e devolve as linhas prontas (a busca é toda no SQL)."""
    def __init__(self, linhas):
        self.linhas, self.consultas = linhas, []

    def cursor(self):
        conn = self

        class Cursor:
            description = None

            def execute(self, sql, *params):
                conn.consultas.append((sql, params))
                self.description = [(c,) for c in (conn.linhas[0] if conn.linhas else {'X': 0})]

            def fetchall(self):
                return [tuple(linha.values()) for linha in conn.linhas]

            def close(self):
                pass
        return Cursor()


def test_busca_de_placa_por_parte_da_placa_ou_nome_do_motorista():
    conn = ConexaoBusca([{'COD_VEICULO': 'TSA7G65 ', 'FROTA': 'CAMINHAO TRUCK', 'NOME_MOTORISTA': 'CARLOS PEREIRA', 'REBOQUE': 0}])
    assert vei.buscar_placas(conn, '7g6') == [{'valor': 'TSA7G65', 'rotulo': 'TSA7G65', 'detalhe': 'TRUCK · CARLOS PEREIRA'}]
    sql, params = conn.consultas[-1]
    assert sql.count('?') == len(params) and '%7G6%' in params and 'NOME_MOTORISTA LIKE' not in sql  # "7g6" não é nome
    vei.buscar_placas(conn, 'pereira')
    sql, params = conn.consultas[-1]
    assert sql.count('?') == len(params) and '%PEREIRA%' in params and '%pereira%' in params
    vei.buscar_carretas(conn, 'pereira')
    assert 'NOME_MOTORISTA LIKE' not in conn.consultas[-1][0]  # carreta: só pela placa
    assert vei.buscar_placas(conn, '1') == [] and len(conn.consultas) == 3  # menos de 2 caracteres de placa: nem consulta
    vei.buscar_placas(conn, '10%')
    assert '%10%' in conn.consultas[-1][1]  # o % digitado não vira curinga (limpar_placa tira)


def test_busca_de_motorista_traz_o_veiculo_fixo():
    conn = ConexaoBusca([{'COD_MOTORISTA': 301, 'NOME_MOTORISTA': 'DAVID TESTE ', 'COD_VEICULO': 'TSB7065'},
                         {'COD_MOTORISTA': 302, 'NOME_MOTORISTA': 'DAVID MOREIRA', 'COD_VEICULO': None}])
    r = vei.buscar_motoristas(conn, 'david')
    assert [(m['valor'], m['nome'], m['placa'], m['detalhe']) for m in r] == [
        (301, 'DAVID TESTE', 'TSB7065', 'veículo TSB7065'), (302, 'DAVID MOREIRA', None, 'sem veículo fixo')]
    sql, params = conn.consultas[-1]
    assert sql.count('?') == len(params) and '%david%' in params and "x.CATEGORIA_VEICULO, '') NOT IN" in sql  # carreta não conta
    vei.buscar_motoristas(conn, '7065')  # número: código do motorista ou pedaço da placa
    assert conn.consultas[-1][1][-2:] == (7065, '%7065%')
    assert vei._like('50%_[x') == '%50[%][_][[]x%'


# ---------------------------------------------------------------------------------- conferência
def test_celular_como_o_bot_monta():
    assert vei.celular('019991234567') == ('5519991234567', True)
    assert vei.celular('(19) 99123-4567') == ('5519991234567', True)
    assert vei.celular('5519991234567') == ('5519991234567', True)
    assert vei.celular('1234')[1] is False and vei.celular(None) == ('', False)
    assert vei.celular('(11) 3456-7890')[1] is False  # fixo: o bot tentaria e a mensagem não sai
    assert vei.mascarar('5519991234567') == '(19) 9····-4567'


def test_veiculo_ativo_com_motorista_fixo():
    r = _conferir({'placa': 'abc-1d23', 'cod_motorista': 84, 'whatsapp': True})
    assert r['placa'] == 'ABC1D23' and r['erros'] == [] and r['erros_whatsapp'] == []
    assert r['motorista'] == 'JOAO SILVA' and r['celular'] == '(19) 9····-4567'
    assert r['whatsapp'] is True and r['avisos'] == []


def test_so_veiculo_ativo_gera_pv():
    inativo = _conferir({'placa': 'INA3T33', 'cod_motorista': 84})
    assert any('inativo no ERP: ative o veículo no ERP' in e for e in inativo['erros'])
    baixado = _conferir({'placa': 'BAI2X22', 'cod_motorista': 84})
    assert any('baixado no ERP' in e for e in baixado['erros'])
    nao_existe = _conferir({'placa': 'XXX9X99', 'cod_motorista': 84})
    assert nao_existe['erros'] == ['Placa XXX9X99 não está cadastrada no ERP.']
    assert any('Motorista ANTIGO está inativo' in e for e in _conferir({'placa': 'ABC1D23', 'cod_motorista': 86})['erros'])


def test_sem_motorista_fixo_pede_para_escolher():
    r = _conferir({'placa': 'SEM0M00', 'cod_motorista': None})
    assert r['erros'] == ['O veículo não tem motorista fixo: escolha o motorista.']


def test_whatsapp_so_com_celular_e_coleta_com_hora():
    sem_celular = _conferir({'placa': 'CAV1A11', 'placa_carreta': 'DEF4G56', 'cod_motorista': 85, 'whatsapp': True})
    assert sem_celular['erros'] == [] and sem_celular['whatsapp'] is False
    assert sem_celular['erros_whatsapp'] == ['PEDRO SEM CEL não tem celular válido no cadastro de motorista.']
    sem_hora = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84, 'whatsapp': True}, {'coleta_hora': None})
    assert sem_hora['whatsapp'] is False and 'sem data e hora' in sem_hora['erros_whatsapp'][0]


def test_avisos_para_o_operador_ver():
    r = _conferir({'placa': 'CAV1A11', 'placa_carreta': 'DEF4G56', 'cod_motorista': 85, 'saida_data': '2026-10-09', 'saida_hora': '05:30',
                   'whatsapp': True}, {'cod_tomador': 1201}, conn=ConexaoTabela([{'COD_PV': 201300, 'COD_PC': 204000, 'SAIDA_EM': '2026-10-08 13:00'}]))
    textos = ' | '.join(r['avisos'])
    assert 'pediu CAMINHAO TRUCK; o veículo é CAVALO MECANICO' in textos
    assert 'PV 201300 ainda aberta (saída 08/10 13:00)' in textos
    assert 'CNH de PEDRO SEM CEL vence em 05/11/2026' in textos
    assert 'diferente da coleta (09/10 07:00): o WhatsApp do motorista leva a coleta da PC' in textos
    reboque = _conferir({'placa': 'DEF4G56', 'cod_motorista': 84})
    assert any('placa de carreta/reboque' in a for a in reboque['avisos'])
    beta = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84, 'whatsapp': True}, {'cod_tomador': 1201})
    assert any('vale-pedágio' in a for a in beta['avisos'])


def test_cnh_mopp_e_checklist_vencidos_impedem_a_pv():
    cnh = _conferir({'placa': 'ABC1D23', 'cod_motorista': 87, 'whatsapp': True})
    assert cnh['erros'] == ['CNH de CNH VENCIDA venceu em 01/09/2026: atualize o cadastro do motorista no ERP.']
    assert cnh['whatsapp'] is False
    checklist = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84}, conn=ConexaoTabela(cursos={('COD_VEICULO', 'ABC1D23'): datetime(2026, 10, 1)}))
    assert checklist['erros'] == ['Checklist GR do veículo ABC1D23 venceu em 01/10/2026: atualize no ERP para gerar a PV.']
    perto = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84}, conn=ConexaoTabela(cursos={('COD_VEICULO', 'ABC1D23'): datetime(2026, 10, 11)}))
    assert perto['erros'] == [] and 'Checklist GR do veículo ABC1D23 vence em 11/10/2026.' in perto['avisos']
    # MOPP só em carga com ONU; vence ontem ainda vale (VALIDO_ATE >= hoje - 1, como a aba Cursos/Exames do ERP)
    assert _conferir({'placa': 'ABC1D23', 'cod_motorista': 84})['erros'] == []
    sem_mopp = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84}, {'onu': '1866'})
    assert sem_mopp['erros'] == ['Produto perigoso (ONU 1866): JOAO SILVA não tem MOPP no cadastro do ERP.']
    vencido = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84}, {'onu': '1866'}, conn=ConexaoTabela(cursos={('COD_MOTORISTA', 84): datetime(2026, 3, 1)}))
    assert vencido['erros'] == ['Produto perigoso (ONU 1866): o MOPP de JOAO SILVA venceu em 01/03/2026.']
    ontem = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84}, {'onu': '1866'}, conn=ConexaoTabela(cursos={('COD_MOTORISTA', 84): datetime(2026, 10, 7)}))
    assert ontem['erros'] == []


def test_onu_da_carga():
    assert vei.onu_da_carga(None, {}, {'onu': '1866'}) == '1866'
    assert vei.onu_da_carga(None, {'observacoes': 'SIM 30/1993 entrega doca 2'}, {}) == '1993'
    assert vei.onu_da_carga(None, {'itens': []}, {}) is None


def test_status_do_whatsapp_pelas_marcas_do_bot():
    assert vei.status_whatsapp(None, None, None)['estado'] == 'sem_ok'
    assert vei.status_whatsapp('ok', None, 'P', '2026-10-08 14:30')['texto'] == 'Na fila do WhatsApp desde 14:30'
    assert vei.status_whatsapp('OK', 'ENV Joao/5519991234567', 'E')['estado'] == 'enviado'
    assert vei.status_whatsapp('OK', 'ENV CAN Joao/5519991234567', 'E')['estado'] == 'cancelado'
    assert vei.status_whatsapp('OK', None, 'E')['estado'] == 'falhou'
    # troca de motorista: a marca do envio anterior continua, mas há um envio novo na fila
    assert vei.status_whatsapp('OK', 'ENV Joao/5519991234567', 'P')['estado'] == 'fila'


def test_enviar_whatsapp_de_pv_pronta_so_olha_motorista_e_coleta():
    motorista, motivos = vei.conferir_envio(ConexaoTabela(), 84, CONTEXTO)
    assert motorista['nome'] == 'JOAO SILVA' and motivos == []
    _, motivos = vei.conferir_envio(ConexaoTabela(), 85, {**CONTEXTO, 'coleta_hora': None, 'pv_situacao': 'E'})
    assert len(motivos) == 3 and 'celular' in motivos[0] and 'sem data e hora' in motivos[1] and 'não está mais' in motivos[2]
    assert vei.conferir_envio(ConexaoTabela(), 999, CONTEXTO)[1] == ['A PV está sem motorista (COD_MOT_PV) no ERP.']


# ---------------------------------------------------------------------------------- linhas e gravação
VEICULO = {'placa': 'CAV1A11', 'placa_carreta': 'DEF4G56', 'cod_motorista': 85, 'saida_data': None, 'saida_hora': None, 'whatsapp': False}


def _pc_gravada(**extra):
    agora = datetime(2026, 10, 8, 10, 0)
    prc, iprs = programacao.linhas_para_gravar(_proposta(), ResolvedorFalso(), 'joana', agora, veiculo=VEICULO)
    prc = {**prc, 'CODIGO': 204020, 'COD_REGIAO': '9', 'OPCAO_12': '100%', 'TERMINAL_COLETA': 15000, **extra}
    return prc, [{**i, 'ID_ITEM_PC': 501 + n, 'CODIGO': 204020} for n, i in enumerate(iprs)], agora


def test_pc_com_pv_ja_vai_alocada_e_com_a_placa():
    prc, _, _ = _pc_gravada()
    assert prc['ALOCADO'] == 'S' and prc['PLACA'] == 'CAV1A11'


def test_linhas_da_pv_copiam_a_pc_como_o_erp():
    prc, iprs, agora = _pc_gravada()
    lpr, ilps = programacao.linhas_pv(prc, iprs, VEICULO, 'joana', agora)
    assert (lpr['PLACA'], lpr['PLACA_CARRETA'], lpr['COD_MOT_PV']) == ('CAV1A11', 'DEF4G56', 85)
    assert (lpr['COD_PC'], lpr['FILIAL_PC'], lpr['COD_REMETENTE'], lpr['COD_TOMADOR'], lpr['COD_DESTINATARIO']) == (204020, 1, 1101, 1101, 90411)
    assert lpr['COD_LINHA'] == 'JACSPA' and lpr['COD_REGIAO'] == 9 and lpr['TERMINAL_COLETA'] == 15000 and lpr['OPCAO_12'] == '100%'
    assert lpr['SAIDA_EM'] == lpr['CHEGADA_EM'] == lpr['PREVISAO_CHEGADA'] == datetime(2026, 10, 1, 7, 30)  # sem escolha: a coleta
    assert lpr['SITUACAO'] == 'D' and lpr['OBSERVACOES'] is None and lpr['AVISO_WPP'] is None
    assert lpr['INCLUIDO_POR'] == lpr['ALTERADO_POR'] == 'JOANA' and lpr['CADASTRADO_EM'] == agora and lpr['REF_PEDIDO'] == '5510101'
    assert ilps[0]['CUBAGEM'] == '0' and ilps[0]['QTD_VOLUMES'] == 6 and ilps[0]['PESO_BRUTO'] == 6000.0 and ilps[0]['_ID_ITEM_PC'] == 501
    escolhida, _ = programacao.linhas_pv(prc, iprs, {**VEICULO, 'saida_data': '2026-10-01', 'saida_hora': '05:00', 'whatsapp': True},
                                         'joana', agora)
    assert escolhida['SAIDA_EM'] == datetime(2026, 10, 1, 5, 0) and escolhida['AVISO_WPP'] == 'OK'
    with pytest.raises(ValueError):
        programacao.linhas_pv(prc, iprs, {**VEICULO, 'cod_motorista': None}, 'joana', agora)


class CursorPV(CursorFalso):
    def execute(self, sql, *params):
        if sql.startswith('SELECT ISNULL(MAX(COD_PV)'):
            self.conn.comandos.append((sql, params))
            self._resultado = (201400,)
            return
        if sql.startswith('SELECT ISNULL(MAX(ID_ITEM_PV)'):
            self.conn.comandos.append((sql, params))
            self._resultado = (200600,)
            return
        super().execute(sql, *params)


class ConexaoPV(ConexaoFalsa):
    def cursor(self):
        return CursorPV(self)


def test_gravar_pc_e_pv_numa_transacao_com_o_vinculo_por_ultimo():
    conn = ConexaoPV()
    assert programacao.gravar(conn, _proposta(), ResolvedorFalso(), 'JOANA', veiculo=VEICULO) == (204020, 201400)
    escritas = [c for c in conn.comandos if c[0].startswith(('INSERT', 'UPDATE'))]
    tabelas = [sql.split()[2] if sql.startswith('INSERT') else 'UPDATE ' + sql.split()[1] for sql, _ in escritas]
    # VINCULO_PC_PV depois da PROGRAMACAO_VEICULO: a trigger TRG_AJUSTA_SAIDA_PV não troca a saída escolhida
    assert tabelas == ['PROGRAMACAO_CARGA', 'ITEM_PROG_CARGA', 'PROGRAMACAO_VEICULO', 'ITEM_PROG_VEICULO', 'VINCULO_ITEM_PV', 'VINCULO_PC_PV', 'UPDATE PROGRAMACAO_CARGA']
    assert all('?' in sql and len(params[0] if sql.startswith('INSERT') else params) == sql.count('?') for sql, params in escritas)
    ipd = dict(zip(escritas[4][0].split('(')[1].split(')')[0].split(', '), escritas[4][1][0]))
    assert ipd == {'ID_ITEM_PC': 501, 'ID_DOC': 200601, 'TIPO_DOC': 'V', 'INCLUIDO_EM': ipd['INCLUIDO_EM'], 'ALTERADO_EM': ipd['ALTERADO_EM'],
                   'INCLUIDO_POR': 'JOANA', 'ALTERADO_POR': 'JOANA'}
    dpr = dict(zip(escritas[5][0].split('(')[1].split(')')[0].split(', '), escritas[5][1][0]))
    assert (dpr['TIPO_DOC'], dpr['TIPO_PROG'], dpr['COD_DOC'], dpr['COD_PROG'], dpr['ORIGEM_VINCULO']) == ('V', 'C', 201400, 204020, 'PEDIDOS-POR-EMAIL')
    assert conn.commits == 1 and conn.rollbacks == 0


class CursorPC:
    """pc_para_pv: PC travada, PV existente e itens, pelo texto do SQL."""
    def __init__(self, conn):
        self.conn, self.description, self._linhas, self._um = conn, None, [], None

    def execute(self, sql, *params):
        self.conn.comandos.append((sql, params))
        linhas = []
        if sql.startswith('SELECT ISNULL(MAX(COD_PV)'):
            self._um = (201401,)
            return
        if sql.startswith('SELECT ISNULL(MAX(ID_ITEM_PV)'):
            self._um = (200700,)
            return
        if 'FROM PROGRAMACAO_CARGA WITH (UPDLOCK' in sql:
            linhas = [self.conn.pc]
        elif 'FROM PROGRAMACAO_VEICULO WITH (UPDLOCK' in sql:
            self._um = self.conn.pv_existente
            return
        elif 'FROM ITEM_PROG_CARGA' in sql:
            linhas = self.conn.itens
        colunas = list(linhas[0]) if linhas else ['X']
        self.description = [(c,) for c in colunas]
        self._linhas = [tuple(linha[c] for c in colunas) for linha in linhas]

    def fetchall(self):
        return self._linhas

    def fetchone(self):
        return self._um

    def close(self):
        pass


class ConexaoPC(ConexaoFalsa):
    def __init__(self, situacao='D', pv_existente=None):
        super().__init__()
        self.pc = {'COD_FILIAL': 1, 'CODIGO': 204200, 'COD_PADRAO': 1, 'COD_LINHA': 'JACSPA', 'COD_TOMADOR': 1101, 'COD_REMETENTE': 1101,
                   'COD_REGIAO': '9         ', 'OPCAO_02': 'N', 'OPCAO_08': 'N', 'OPCAO_15': 'N', 'OPCAO_12': '100%', 'TERMINAL_COLETA': None,
                   'TERMINAL_ENTREGA': None, 'COLETA_EM': datetime(2026, 10, 9, 7, 0), 'SITUACAO': situacao}
        self.pv_existente = pv_existente
        self.itens = [{'ID_ITEM_PC': 600, 'COD_DESTINATARIO': 90411, 'COD_PRODUTO': 177, 'QTD_VOLUMES': 6, 'PESO_BRUTO': 6000.0, 'VALOR_MERCADORIA': 0, 'ESPECIE_VOLUME': 'PALLET',
                       'LARGURA': 0, 'ALTURA': 0, 'PROFUNDIDADE': 0, 'PESO_CUBADO': 0, 'PESO_CALCULO': 6000.0, 'CAMPO_ZERO_45': 0, 'EMPILHAMENTO_MAX': 0,
                       'NATUREZA': 'DIVERSOS', 'REF_PEDIDO': '5510101'}]

    def cursor(self):
        return CursorPC(self)


def test_gerar_pv_para_pc_ja_cadastrada():
    conn = ConexaoPC()
    assert programacao.gerar_pv(conn, 204200, VEICULO, 'JOANA') == 201401
    inserts = [sql.split()[2] for sql, _ in conn.comandos if sql.startswith('INSERT')]
    assert inserts == ['PROGRAMACAO_VEICULO', 'ITEM_PROG_VEICULO', 'VINCULO_ITEM_PV', 'VINCULO_PC_PV'] and conn.commits == 1
    lpr = next(params[0] for sql, params in conn.comandos if sql.startswith('INSERT INTO PROGRAMACAO_VEICULO'))
    assert datetime(2026, 10, 9, 7, 0) in lpr  # saída = coleta da PC como está no ERP


def test_gerar_pv_recusa_pc_cancelada_ou_que_ja_tem_pv():
    with pytest.raises(ValueError, match='não está mais cadastrada'):
        programacao.gerar_pv(ConexaoPC(situacao='C'), 204200, VEICULO, 'JOANA')
    conn = ConexaoPC(pv_existente=(201350,))
    with pytest.raises(ValueError, match='já tem a PV 201350'):
        programacao.gerar_pv(conn, 204200, VEICULO, 'JOANA')
    assert conn.rollbacks == 1 and not [c for c in conn.comandos if c[0].startswith('INSERT')]


# ---------------------------------------------------------------------------------- tela
def _carga(proposta, status='pendente', **extra):
    return {'id': 7, 'mensagem_id': 3, 'ordem': 1, 'status': status, 'proposta': proposta, 'extraido': {},
            'extrator': 'alfa_ot', 'codigo_prc': None, 'codigo_pv': None, 'usuario': None, 'cadastrado_em': None, **extra}


def test_linha_da_tela_veiculos_diz_o_que_o_cadastro_faz():
    assert tela.linha_veiculo(_carga(_proposta()), 'Alfa')['acao_texto'] == 'Só a PC'
    com_placa = _conferir({'placa': 'ABC1D23', 'cod_motorista': 84, 'whatsapp': True})
    linha = tela.linha_veiculo(_carga(_proposta(veiculo=com_placa)), 'Alfa')
    assert (linha['acao'], linha['acao_texto'], linha['grupos']) == ('cadastrar', 'PC + PV + WhatsApp', ['complaca'])
    errado = tela.linha_veiculo(_carga(_proposta(veiculo=_conferir({'placa': 'INA3T33', 'cod_motorista': 84}))), 'Alfa')
    assert errado['acao'] == 'corrigir' and 'atencao' in errado['grupos']
    sem_pv = tela.linha_veiculo(_carga(_proposta(), 'cadastrada', codigo_prc=204200), 'Alfa', {'pc_situacao': 'D', 'pv': None})
    assert (sem_pv['etapa'], sem_pv['acao'], sem_pv['grupos']) == ('pc', 'aguardando', ['semplaca', 'pcsempv'])
    pronta_pv = tela.linha_veiculo(_carga(_proposta(veiculo=com_placa), 'cadastrada', codigo_prc=204200), 'Alfa',
                                   {'pc_situacao': 'D', 'pv': None})
    assert pronta_pv['acao'] == 'gerar_pv'
    pv = {'codigo': 201401, 'situacao': 'D', 'placa': 'ABC1D23', 'placa_carreta': None, 'cod_motorista': 84, 'motorista': 'JOAO SILVA',
          'saida': '2026-10-09 07:00', 'usuario': 'JOANA', 'whatsapp': vei.status_whatsapp(None, None, None)}
    com_pv = tela.linha_veiculo(_carga(_proposta(), 'cadastrada', codigo_prc=204200, codigo_pv=201401), 'Alfa',
                                {'pc_situacao': 'D', 'pv': pv})
    assert (com_pv['etapa'], com_pv['acao'], com_pv['pv_daqui']) == ('pv', 'whatsapp', True)
    cancelada = tela.linha_veiculo(_carga(_proposta(), 'cadastrada', codigo_prc=204200), 'Alfa', {'pc_situacao': 'C', 'pv': None})
    assert cancelada['etapa'] == 'pc_fechada' and cancelada['acao_texto'] == 'PC cancelada no ERP'


# ---------------------------------------------------------------------------------- endpoints
H = {'X-Requested-With': 'pedidos-email'}


@pytest.fixture
def tela_veiculos(monkeypatch):
    import app as modulo
    from werkzeug.security import generate_password_hash

    from armazenamento import Armazenamento
    # banco local próprio: o de outro arquivo de teste pode já ter sido apagado quando este roda
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(prefix='prog_carga_veiculos_'), 'veiculos.db')))
    modulo.DB.salvar_usuario('VEIC', 'Veic', generate_password_hash('x'))
    mensagem_id, _ = modulo.DB.salvar_mensagem(
        Mensagem(message_id=f'<veic-{datetime.now().timestamp()}>', remetente='x@alfa.example', remetente_nome='X',
                 assunto='Coleta', data=datetime.now(), corpo='OT 5510101', anexos=[]),
        'pronta', remetente_id=modulo.CFG['remetentes'][0]['id'])
    modulo.DB.substituir_cargas(mensagem_id, [({'ref_cliente': '5510101'}, _proposta())])
    # a carga de _proposta é produto perigoso (SIM 33/1090): os motoristas da tela têm MOPP válido (longe de vencer:
    # a rota confere contra a data de hoje)
    mopp = {('COD_MOTORISTA', 84): datetime(2099, 12, 31), ('COD_MOTORISTA', 85): datetime(2099, 12, 31)}
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: ConexaoTabela(cursos=mopp))
    monkeypatch.setattr(modulo, 'Resolvedor', lambda conn, **kw: ResolvedorFalso())
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'VEIC', 'senha': 'x'})
    c.carga_id = modulo.DB.cargas(mensagem_id)[0]['id']
    return c


def test_salvar_placa_traz_carreta_e_motorista_fixo(tela_veiculos):
    c = tela_veiculos
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'cav-1a11'}, headers=H).get_json()
    v = r['linha']['veiculo']
    assert (v['placa'], v['placa_carreta'], v['cod_motorista'], v['motorista']) == ('CAV1A11', 'DEF4G56', 85, 'PEDRO SEM CEL')
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'whatsapp': True}, headers=H).get_json()
    assert r['linha']['veiculo']['whatsapp'] is False and 'celular' in r['aviso']
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'cod_motorista': 84, 'whatsapp': True}, headers=H).get_json()
    assert r['linha']['veiculo']['whatsapp'] is True and r['linha']['acao_texto'] == 'PC + PV + WhatsApp'
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': ''}, headers=H).get_json()
    assert r['linha']['veiculo']['placa'] is None and r['linha']['acao_texto'] == 'Só a PC'


def test_cadastrar_com_placa_simula_tambem_a_pv(tela_veiculos):
    c = tela_veiculos
    c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'ABC1D23', 'saida': '2026-10-01T06:00'}, headers=H)
    r = c.post(f'/api/carga/{c.carga_id}/cadastrar', json={}, headers=H).get_json()
    assert r['simulacao'] and r['PROGRAMACAO_CARGA']['ALOCADO'] == 'S' and r['PROGRAMACAO_CARGA']['PLACA'] == 'ABC1D23'
    assert r['PROGRAMACAO_VEICULO']['PLACA'] == 'ABC1D23' and r['PROGRAMACAO_VEICULO']['COD_MOT_PV'] == 84 and r['PROGRAMACAO_VEICULO']['SAIDA_EM'] == '2026-10-01 06:00'
    assert r['PROGRAMACAO_VEICULO']['AVISO_WPP'] is None and r['ITEM_PROG_VEICULO'][0]['CUBAGEM'] == '0'


def test_cadastrar_com_veiculo_inativo_nao_grava_nada(tela_veiculos):
    c = tela_veiculos
    c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'INA3T33'}, headers=H)
    r = c.post(f'/api/carga/{c.carga_id}/cadastrar', json={}, headers=H)
    assert r.status_code == 409 and r.get_json()['erro'].startswith('Nada foi gravado.')


def test_tela_do_email_traz_o_bloco_do_veiculo_e_volta_para_veiculos(tela_veiculos):
    import app as modulo
    c = tela_veiculos
    mensagem_id = modulo.DB.carga(c.carga_id)['mensagem_id']
    html = c.get(f'/mensagem/{mensagem_id}?volta=veiculos').get_data(as_text=True)
    assert f'data-bloco-veiculo="{c.carga_id}"' in html and 'id="dados-veiculos-msg"' in html
    assert 'data-voltar-veiculos>← Veículos' in html
    assert 'data-voltar-veiculos' not in c.get(f'/mensagem/{mensagem_id}').get_data(as_text=True)


def test_carga_do_link_vem_mesmo_fora_do_periodo(tela_veiculos):
    import app as modulo
    c = tela_veiculos
    modulo.DB.atualizar_mensagem(modulo.DB.carga(c.carga_id)['mensagem_id'], recebido_em='2026-01-05T08:00:00')
    assert c.carga_id not in {l['id'] for l in c.get('/api/veiculos').get_json()['linhas']}
    assert c.carga_id in {l['id'] for l in c.get(f'/api/veiculos?carga={c.carga_id}').get_json()['linhas']}


def test_pagina_e_lista_de_veiculos(tela_veiculos):
    c = tela_veiculos
    assert 'iniciarVeiculos' in c.get('/veiculos').get_data(as_text=True)
    r = c.get('/api/veiculos').get_json()
    linha = next(l for l in r['linhas'] if l['id'] == c.carga_id)
    assert linha['etapa'] == 'pendente' and r['erp_ok']


class _ResolvedorTroca(ResolvedorFalso):
    def __init__(self):
        self.linhas, self.terminais = [], []

    def linha(self, cod_remetente, cod_destinatario, cidade_entrega=None, cod_tomador=None, terminal_coleta=None):
        self.linhas.append((cod_remetente, cod_destinatario, cod_tomador))
        self.terminais.append(terminal_coleta)
        return {'valor': 'LEMJAC', 'rotulo': 'LEMJAC', 'confianca': 'media', 'origem': 'linha entre as cidades', 'candidatos': []}

    def parecidas(self, cod_tomador, cod_destinatario, peso):
        return []


def test_trocar_o_remetente_refaz_linha_e_terminal(tela_veiculos, monkeypatch):
    import app as modulo
    c, r = tela_veiculos, _ResolvedorTroca()
    monkeypatch.setattr(modulo, 'Resolvedor', lambda conn, **kw: r)
    carga = modulo.DB.carga(c.carga_id)
    proposta = {**carga['proposta'], 'terminal_coleta': {'valor': 2201, 'rotulo': 'OMEGA', 'confianca': 'media', 'origem': 'histórico (1 programações)'}}
    modulo.DB.atualizar_carga(c.carga_id, proposta=proposta)
    v = c.post(f'/api/carga/{c.carga_id}', json={'cod_remetente': {'valor': 2101, 'rotulo': '2101 · ZETA'}}, headers=H).get_json()['carga']
    p = modulo.DB.carga(c.carga_id)['proposta']
    assert r.linhas == [(2101, 90411, 1101)] and p['cod_linha']['valor'] == 'LEMJAC'
    assert p['terminal_coleta']['valor'] is None and p['cod_tomador']['valor'] == 1101
    assert next(x for x in v['pares'] if x['chave'] == 'cod_remetente')['principal']  # fornecedor fica à vista
    # Opcional preenchido tem "Limpar": deixa em branco (e é escolha do operador).
    modulo.DB.atualizar_carga(c.carga_id, proposta={**p, 'terminal_coleta': {'valor': 3101, 'rotulo': 'OPL', 'confianca': 'media', 'origem': 'x'}})
    v = c.post(f'/api/carga/{c.carga_id}', json={}, headers=H).get_json()['carga']
    assert next(x for x in v['pares'] if x['chave'] == 'terminal_coleta')['limpavel']
    c.post(f'/api/carga/{c.carga_id}', json={'terminal_coleta': {'valor': None, 'rotulo': ''}}, headers=H)
    terminal_coleta = modulo.DB.carga(c.carga_id)['proposta']['terminal_coleta']
    assert terminal_coleta['valor'] is None and terminal_coleta['origem'] == 'apagado na tela'


def test_proposta_antiga_com_fornecedor_no_remetente_nao_vira_tomador(tela_veiculos, monkeypatch):
    import app as modulo
    c, r = tela_veiculos, _ResolvedorTroca()
    monkeypatch.setattr(modulo, 'Resolvedor', lambda conn, **kw: r)
    carga = modulo.DB.carga(c.carga_id)
    antiga = {k: v for k, v in carga['proposta'].items() if k != 'cod_tomador'}
    antiga['cod_remetente'] = {'valor': 2101, 'rotulo': '2101 · ZETA', 'confianca': 'alta', 'origem': 'escolhido na tela'}
    antiga['itens'][0]['cod_destinatario'] = {'valor': 1101, 'rotulo': '1101 · ALFA', 'confianca': 'alta', 'origem': 'x'}
    modulo.DB.atualizar_carga(c.carga_id, proposta=antiga)
    c.post(f'/api/carga/{c.carga_id}', json={'observacoes': 'x'}, headers=H)
    assert modulo.DB.carga(c.carga_id)['proposta']['cod_tomador']['valor'] == 1101


def test_nao_e_programacao_sem_querer_volta_para_a_conferencia(tela_veiculos):
    import app as modulo
    c = tela_veiculos
    mid = modulo.DB.carga(c.carga_id)['mensagem_id']
    modulo.DB.substituir_cargas(mid, [({'ref_cliente': '1'}, _proposta()), ({'ref_cliente': '2'}, _proposta())])
    primeira, segunda = [x['id'] for x in modulo.DB.cargas(mid)]
    c.post(f'/api/carga/{primeira}/descartar', json={}, headers=H)  # descartada antes, de propósito
    c.post(f'/api/mensagem/{mid}/descartar', json={}, headers=H)
    assert modulo.DB.mensagem(mid)['status'] == 'descartada'
    html = c.get(f'/mensagem/{mid}').get_data(as_text=True)
    assert 'data-restaurar-mensagem' in html and 'data-reprocessar' in html and 'por VEIC' in html
    assert c.post(f'/api/mensagem/{mid}/restaurar', json={}, headers=H).get_json()['cargas'] == 1
    assert modulo.DB.mensagem(mid)['status'] == 'pronta'
    assert {x['id']: x['status'] for x in modulo.DB.cargas(mid)} == {primeira: 'descartada', segunda: 'pendente'}
    assert c.post(f'/api/mensagem/{mid}/restaurar', json={}, headers=H).status_code == 409  # já voltou
    # A carga descartada uma a uma também volta (e o e-mail concluído reabre).
    c.post(f'/api/carga/{segunda}/descartar', json={}, headers=H)
    assert modulo.DB.mensagem(mid)['status'] == 'concluida'
    assert 'data-restaurar-carga' in c.get(f'/mensagem/{mid}').get_data(as_text=True)
    assert c.post(f'/api/carga/{primeira}/restaurar', json={}, headers=H).status_code == 200
    assert modulo.DB.carga(primeira)['status'] == 'pendente' and modulo.DB.mensagem(mid)['status'] == 'pronta'
    assert c.post(f'/api/carga/{primeira}/restaurar', json={}, headers=H).status_code == 409


def test_painel_de_pcs_recentes(tela_veiculos):
    import app as modulo
    c = tela_veiculos
    agora = datetime.now().isoformat(timespec='seconds')
    modulo.DB.atualizar_carga(c.carga_id, status='cadastrada', codigo_prc=204500, usuario='VEIC', cadastrado_em=agora,
                              codigo_pv=200700, pv_usuario='VEIC', pv_em=agora)
    itens = c.get('/api/recentes').get_json()['itens']
    assert [(i['pc'], i['pv']) for i in itens] == [(204500, 200700)]
    modulo.DB.atualizar_carga(c.carga_id, usuario='OUTRO', pv_usuario='OUTRO')
    assert c.get('/api/recentes').get_json()['itens'] == []  # "Minhas"
    assert len(c.get('/api/recentes?todos=1').get_json()['itens']) == 1
    assert 'id="aba-recentes"' in c.get('/veiculos').get_data(as_text=True)


def test_trocar_o_terminal_de_coleta_refaz_a_linha(tela_veiculos, monkeypatch):
    """Com terminal de coleta a linha sai da cidade dele: trocar o terminal na tela refaz a linha."""
    import app as modulo
    c, r = tela_veiculos, _ResolvedorTroca()
    monkeypatch.setattr(modulo, 'Resolvedor', lambda conn, **kw: r)
    c.post(f'/api/carga/{c.carga_id}', json={'terminal_coleta': {'valor': 1202, 'rotulo': '1202 · BETA EMBU'}}, headers=H)
    p = modulo.DB.carga(c.carga_id)['proposta']
    assert r.terminais == [1202] and p['terminal_coleta']['valor'] == 1202 and p['cod_linha']['valor'] == 'LEMJAC'
    c.post(f'/api/carga/{c.carga_id}', json={'observacoes': 'x'}, headers=H)  # outro campo: não refaz
    assert r.terminais == [1202]


def test_usar_do_mapa_grava_a_origem_e_nao_pisa_em_outra_escolha(tela_veiculos):
    import app as modulo
    c = tela_veiculos

    def usos():
        with modulo.DB.conexao() as db:
            return [json.loads(l['detalhe']) for l in db.execute(
                "SELECT detalhe FROM auditoria WHERE acao = 'encaixe_usou' AND carga_id = ? ORDER BY id", (c.carga_id,))]
    encaixe = {'posicao': 2, 'nota': 81, 'primeiras': ['CAV1A11', 'ABC1D23']}
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'ABC1D23', 'esperada': None,
                                                          'encaixe': {**encaixe, 'origem': 'mapa'}}, headers=H)
    assert r.status_code == 200 and r.get_json()['linha']['veiculo']['placa'] == 'ABC1D23'
    # a tela mostrava a carga sem veículo, mas alguém já pôs uma placa: nada é gravado
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'CAV1A11', 'esperada': None,
                                                          'encaixe': {**encaixe, 'origem': 'mapa'}}, headers=H)
    assert r.status_code == 409 and r.get_json()['placa_atual'] == 'ABC1D23'
    assert modulo.DB.carga(c.carga_id)['proposta']['veiculo']['placa'] == 'ABC1D23'
    # "Desfazer" do mapa: tira a placa só se ainda é a que ele pôs
    assert c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': '', 'esperada': 'CAV1A11'}, headers=H).status_code == 409
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': '', 'esperada': 'abc-1d23'}, headers=H)
    assert r.status_code == 200 and r.get_json()['linha']['veiculo']['placa'] is None
    assert c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': '', 'esperada': 'ABC1D23'}, headers=H).get_json()['erro'].startswith(
        'Esta carga ficou sem veículo')
    # o Encaixe (que não manda origem nem esperada) continua igual
    c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'CAV1A11', 'encaixe': encaixe}, headers=H)
    assert [(u['placa'], u['origem'], u['posicao']) for u in usos()] == [('ABC1D23', 'mapa', 2), ('CAV1A11', 'encaixe', 2)]
    c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'ABC1D23', 'encaixe': {**encaixe, 'origem': '<script>'}}, headers=H)
    assert usos()[-1]['origem'] == 'encaixe'  # origem desconhecida não entra na auditoria


def test_esperada_confere_de_novo_na_hora_de_gravar(tela_veiculos, monkeypatch):
    # duas pessoas confirmam ao mesmo tempo: a 2ª passa na conferência do início, mas enquanto o ERP é consultado
    # a 1ª grava; na hora de gravar a 2ª vê a placa nova e não grava por cima
    import app as modulo
    c = tela_veiculos
    conferir = modulo.vei.conferir

    def conferir_com_outra_gravando(conn, escolha, contexto):
        p = modulo.DB.carga(c.carga_id)['proposta']
        p['veiculo'] = {'placa': 'CAV1A11'}
        modulo.DB.atualizar_carga(c.carga_id, proposta=p)
        return conferir(conn, escolha, contexto)
    monkeypatch.setattr(modulo.vei, 'conferir', conferir_com_outra_gravando)
    r = c.post(f'/api/carga/{c.carga_id}/veiculo', json={'placa': 'ABC1D23', 'esperada': None}, headers=H)
    assert r.status_code == 409 and r.get_json()['placa_atual'] == 'CAV1A11'
    assert modulo.DB.carga(c.carga_id)['proposta']['veiculo']['placa'] == 'CAV1A11'
