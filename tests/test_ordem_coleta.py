"""Ordem de coleta da PV em PDF (cópia do relatório 743 do ERP): dados, desenho e download."""
import io
import os
import sys
import tempfile
from datetime import datetime
from decimal import Decimal

import pypdf
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ordem_coleta  # noqa: E402

PV = {
    'COD_FILIAL': 1, 'COD_PV': 111436, 'SAIDA_EM': datetime(2026, 10, 13, 12, 54), 'OBSERVACOES': 'Levar EPI completo\r\nPortaria 2',
    'FIL_RAZAO_SOCIAL': 'TRANSPORTADORA EXEMPLO LTDA', 'FIL_ENDERECO': 'R DAS PALMEIRAS', 'FIL_BAIRRO': 'JARDIM EXEMPLO',
    'FIL_CEP': '13.000-000', 'FIL_MUN': 'PEDREIRA', 'FIL_UF': 'SP', 'FIL_CGC': '23.456.789/0001-68', 'FIL_IE': '111111111111',
    'PLACA': 'TSD-1J32', 'PLACA_CARRETA': 'TSE-0149', 'NOME_MOTORISTA': 'PAULO ROBERTO TESTE', 'CNH_REGISTRO': '1234567890',
    'NUM_RG': '12345678', 'CPF_MOTORISTA': '123.456.789-09', 'VALIDADE_CNH': datetime(2027, 5, 16), 'CNH_MUN': 'CAMPINAS', 'CNH_UF': 'SP',
    'REM_COD_CLIENTE': 1301, 'REM_RAZAO_SOCIAL': 'GAMA QUIMICOS DO BRASIL S.A.', 'REM_ENDERECO': 'AV DOS IPES',
    'REM_BAIRRO': 'VILA NOVA', 'REM_MUN': 'ATIBAIA', 'REM_UF': 'SP', 'REM_CNPJ_NUM': '34.567.890/0004-23', 'REM_CPF_NUM': None,
    'REM_INSCRICAO_ESTADUAL': '222222222222', 'REM_OBSERVACOES': 'EMERGÊNCIAS: (11) 3000.0000 – plantão',
    'DES_COD_CLIENTE': 2401, 'DES_RAZAO_SOCIAL': 'AGROIOTA S.A. INDUSTRIAS QUIMICAS', 'DES_ENDERECO': 'AV EXEMPLO 100, BL B',
    'DES_BAIRRO': 'CENTRO', 'DES_MUN': 'VOTORANTIM', 'DES_UF': 'SP', 'DES_CNPJ_NUM': '45.678.901/0001-30', 'DES_CPF_NUM': None,
    'DES_INSCRICAO_ESTADUAL': '333333333333', 'DES_OBSERVACOES': None,
    'COL_COD_CLIENTE': None, 'ENT_COD_CLIENTE': None,
}
ITEM = {'QTD_VOLUMES': 20, 'PESO_BRUTO': Decimal('21200.0000'), 'VALOR_MERCADORIA': Decimal('0'), 'NOTA_FISCAL': None, 'NOTA_EMISSAO': None,
        'REF_PEDIDO': '5434437', 'PRODUTO': 'DIVERSOS'}


def _texto(conteudo):
    return pypdf.PdfReader(io.BytesIO(ordem_coleta.pdf(conteudo))).pages[0].extract_text()


def test_pdf_traz_os_campos_do_relatorio_743():
    texto = _texto({'pv': PV, 'itens': [ITEM]})
    for esperado in ('ORDEM DE COLETA', '111.436', '13/10/2026  12:54:00', 'REFERENCIA CLIENTE CHECKLIST: 1301',
                     'AGROIOTA S.A. INDUSTRIAS QUIMICAS', 'VOTORANTIM - SP', '45.678.901/0001-30 - I.E. 333333333333',
                     'TSD-1J32', 'TSE-0149', 'PAULO ROBERTO TESTE', '16/05/2027', 'CAMPINAS/SP', '21.200,00', 'DIVERSOS',
                     'NUMERO OT: 5434437', 'Levar EPI completo', 'Portaria 2', 'ATENÇÃO MOTORISTAS'):
        assert esperado in texto, esperado
    assert 'EMERGÊNCIAS' in texto  # acentos do latin-1 passam; o travessão (fora do latin-1) vira '?'


def test_referencia_e_o_terminal_de_coleta_quando_ha():
    pv = {**PV, 'COL_COD_CLIENTE': 3101, 'COL_RAZAO_SOCIAL': 'OPL LOGISTICA LTDA', 'COL_ENDERECO': 'RUA DAS ACACIAS', 'COL_BAIRRO': 'TIC',
          'COL_MUN': 'CAMPINAS', 'COL_UF': 'SP', 'COL_CNPJ_NUM': '56.789.012/0001-85', 'COL_INSCRICAO_ESTADUAL': '444444444444'}
    texto = _texto({'pv': pv, 'itens': [ITEM]})
    assert 'REFERENCIA CLIENTE CHECKLIST: 3101' in texto and 'OPL LOGISTICA LTDA' in texto


def test_varios_itens_e_pv_sem_item():
    itens = [{**ITEM, 'QTD_VOLUMES': n, 'NOTA_FISCAL': str(25240 + n), 'NOTA_EMISSAO': datetime(2026, 10, 7), 'REF_PEDIDO': '5434653'}
             for n in range(1, 9)]
    texto = _texto({'pv': PV, 'itens': itens})
    assert '25248' in texto and texto.count('07/10/2026') == 8 and 'NUMERO OT: 5434653' in texto
    assert 'ORDEM DE COLETA' in _texto({'pv': PV, 'itens': []})


class _Cursor:
    def __init__(self, respostas):
        self.respostas, self.description, self.parametros = respostas, None, []

    def execute(self, sql, *parametros):
        self.parametros.append(parametros)
        self.linhas = self.respostas.pop(0)
        self.description = [(c,) for c in (self.linhas[0].keys() if self.linhas else ['COD_PV'])]

    def fetchone(self):
        return tuple(self.linhas[0].values()) if self.linhas else None

    def fetchall(self):
        return [tuple(l.values()) for l in self.linhas]

    def close(self):
        pass


class _Conexao:
    def __init__(self, *respostas):
        self.cur = _Cursor(list(respostas))
        self.fechada = False

    def cursor(self):
        return self.cur

    def close(self):
        self.fechada = True


def test_dados_le_pv_e_itens_parametrizado():
    conn = _Conexao([PV], [ITEM])
    d = ordem_coleta.dados(conn, 1, '111436')
    assert d['pv']['COD_PV'] == 111436 and d['itens'][0]['PRODUTO'] == 'DIVERSOS'
    assert conn.cur.parametros == [(1, 111436), (1, 111436)]
    assert "SITUACAO <> 'I'" in ordem_coleta.SQL_PV and 'TERMINAL_COLETA' in ordem_coleta.SQL_PV
    assert ordem_coleta.dados(_Conexao([]), 1, 999) is None


@pytest.fixture
def cliente(monkeypatch):
    import app as modulo
    from werkzeug.security import generate_password_hash

    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(prefix='prog_carga_oc_'), 'oc.db')))
    modulo.DB.salvar_usuario('OC', 'Oc', generate_password_hash('x'))
    c = modulo.app.test_client()
    c.modulo = modulo
    return c


def test_download_pede_login_e_baixa_o_pdf(cliente, monkeypatch):
    conexoes = []
    monkeypatch.setattr(cliente.modulo, 'conectar_erp', lambda: conexoes.append(_Conexao([PV], [ITEM])) or conexoes[-1])
    assert cliente.get('/pv/111436/ordem-coleta.pdf').status_code == 302  # sem login vai para a tela de entrar
    cliente.post('/login', data={'login': 'OC', 'senha': 'x'})
    r = cliente.get('/pv/111436/ordem-coleta.pdf')
    assert r.status_code == 200 and r.mimetype == 'application/pdf' and r.data.startswith(b'%PDF')
    assert 'ordem_coleta_pv_111436.pdf' in r.headers['Content-Disposition'] and conexoes[-1].fechada


def test_download_de_pv_cancelada_ou_inexistente(cliente, monkeypatch):
    monkeypatch.setattr(cliente.modulo, 'conectar_erp', lambda: _Conexao([]))
    cliente.post('/login', data={'login': 'OC', 'senha': 'x'})
    r = cliente.get('/pv/999/ordem-coleta.pdf')
    assert r.status_code == 404 and 'não existe ou foi cancelada' in r.get_json()['erro']
