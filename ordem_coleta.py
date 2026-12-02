"""Ordem de coleta da PV em PDF: cópia do relatório Crystal 743 do ERP ("Ordem de coleta PV",
Ordem_Coleta_PV.rpt), chamado lá com {PROGRAMACAO_VEICULO.COD_FILIAL}, {PROGRAMACAO_VEICULO.COD_PV}, {PROGRAMACAO_VEICULO.COD_PV}, 'N'.

Os dados vêm do mesmo SQL que o Crystal executa (o ERP registra em LOG_RELATORIOS): PROGRAMACAO_VEICULO + ITEM_PROG_VEICULO,
motorista, veículos, remetente, destinatário, terminais de coleta/entrega e filial. Só leitura.
O layout reproduz o PDF do ERP (A4, posições em pontos). Se o .rpt mudar no ERP, este arquivo
precisa acompanhar.
"""
import os
from datetime import datetime
from decimal import Decimal

from fpdf import FPDF

LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'ordem-coleta-logo.png')

# Papéis de cliente da PV: alias no SQL -> coluna da PROGRAMACAO_VEICULO.
_CLIENTES = {'REM': 'COD_REMETENTE', 'DES': 'COD_DESTINATARIO', 'COL': 'TERMINAL_COLETA', 'ENT': 'TERMINAL_ENTREGA'}
_CAMPOS_CLIENTE = ('COD_CLIENTE', 'RAZAO_SOCIAL', 'ENDERECO', 'BAIRRO', 'CNPJ_NUM', 'CPF_NUM', 'INSCRICAO_ESTADUAL', 'OBSERVACOES')


def _sql_pv():
    colunas = ['L.COD_FILIAL', 'L.COD_PV', 'L.SAIDA_EM', 'L.OBSERVACOES',
               'F.RAZAO_SOCIAL AS FIL_RAZAO_SOCIAL', 'F.ENDERECO AS FIL_ENDERECO', 'F.BAIRRO AS FIL_BAIRRO', 'F.NUM_CEP AS FIL_CEP',
               'FM.DESCRICAO AS FIL_MUN', 'FM.ESTADO AS FIL_UF', 'F.CNPJ_NUM AS FIL_CGC', 'F.INSCRICAO_ESTADUAL AS FIL_IE',
               'V.NUM_PLACA AS PLACA', 'V2.NUM_PLACA AS PLACA_CARRETA',
               'M.NOME_MOTORISTA', 'M.CNH_REGISTRO', 'M.NUM_RG', 'M.CPF_MOTORISTA', 'M.VALIDADE_CNH', 'MC.DESCRICAO AS CNH_MUN', 'MC.ESTADO AS CNH_UF']
    juncoes = ['LEFT JOIN FILIAIS F ON F.COD_FILIAL = L.COD_FILIAL', 'LEFT JOIN MUNICIPIOS FM ON FM.COD_MUNICIPIO = F.COD_MUNICIPIO',
               'LEFT JOIN VEICULOS V ON V.COD_VEICULO = L.PLACA', 'LEFT JOIN VEICULOS V2 ON V2.COD_VEICULO = L.PLACA_CARRETA',
               'LEFT JOIN MOTORISTAS M ON M.COD_MOTORISTA = L.COD_MOT_PV', 'LEFT JOIN MUNICIPIOS MC ON MC.COD_MUNICIPIO = M.CNH_MUNICIPIO']
    for alias, coluna in _CLIENTES.items():
        colunas += [f'{alias}.{c} AS {alias}_{c}' for c in _CAMPOS_CLIENTE]
        colunas += [f'{alias}M.DESCRICAO AS {alias}_MUN', f'{alias}M.ESTADO AS {alias}_UF']
        juncoes += [f'LEFT JOIN CLIENTES {alias} ON {alias}.COD_CLIENTE = L.{coluna}',
                    f'LEFT JOIN MUNICIPIOS {alias}M ON {alias}M.COD_MUNICIPIO = {alias}.COD_MUNICIPIO']
    return (f"SELECT {', '.join(colunas)} FROM PROGRAMACAO_VEICULO L {' '.join(juncoes)} "
            "WHERE L.COD_FILIAL = ? AND L.COD_PV = ? AND L.SITUACAO <> 'I'")


SQL_PV = _sql_pv()
SQL_ITENS = """SELECT I.QTD_VOLUMES, I.PESO_BRUTO, I.VALOR_MERCADORIA, I.NOTA_FISCAL, I.NOTA_EMISSAO, I.REF_PEDIDO, P.DESCRICAO AS PRODUTO
                 FROM ITEM_PROG_VEICULO I LEFT JOIN PRODUTOS P ON P.COD_PRODUTO = I.COD_PRODUTO
                WHERE I.FILIAL_DA_PV = ? AND I.COD_PV = ? ORDER BY I.ID_ITEM_PV"""


def dados(conn, cod_filial, cod_pv):
    """{'pv': {...}, 'itens': [...]} da PV, ou None se ela não existe ou está cancelada (SITUACAO 'I')."""
    cur = conn.cursor()
    try:
        cur.execute(SQL_PV, int(cod_filial), int(cod_pv))
        linha = cur.fetchone()
        if not linha:
            return None
        pv = dict(zip([d[0] for d in cur.description], linha))
        cur.execute(SQL_ITENS, int(cod_filial), int(cod_pv))
        itens = [dict(zip([d[0] for d in cur.description], i)) for i in cur.fetchall()]
        return {'pv': pv, 'itens': itens}
    finally:
        cur.close()


# ------------------------------------------------------------------ formatação

def _s(valor, linhas=False):
    """Texto para as fontes padrão do PDF (latin-1), sem None. Sem linhas, as quebras viram espaço."""
    if valor is None:
        return ''
    texto = str(valor).replace('\r\n', '\n').replace('\r', '\n')
    if not linhas:
        texto = texto.replace('\n', ' ')
    return texto.encode('latin-1', 'replace').decode('latin-1')


def _dinheiro(valor, casas=2):
    if valor is None:
        return ''
    texto = f'{Decimal(valor):,.{casas}f}'
    return texto.replace(',', '#').replace('.', ',').replace('#', '.')


def _data(valor, hora=False):
    if not isinstance(valor, datetime):
        return _s(valor)
    return valor.strftime('%d/%m/%Y  %H:%M:%S' if hora else '%d/%m/%Y')


def _cliente(pv, alias):
    """Campos de um papel (REM, DES, COL, ENT) já formatados; vazio se a PV não tem esse cliente."""
    if not pv.get(f'{alias}_COD_CLIENTE'):
        return None
    campo = lambda c: _s(pv.get(f'{alias}_{c}')).strip()  # noqa: E731
    return {
        'nome': campo('RAZAO_SOCIAL'),
        'endereco': f"{campo('ENDERECO')} - {campo('BAIRRO')} - ",
        'cidade': f"{campo('MUN')} - {campo('UF')}",
        'documento': f"{campo('CNPJ_NUM') or campo('CPF_NUM')} - I.E. {campo('INSCRICAO_ESTADUAL')}",
        'obs': campo('OBSERVACOES'),
    }


# ------------------------------------------------------------------ PDF

class _Folha(FPDF):
    def __init__(self):
        super().__init__(unit='pt', format='A4')
        self.set_auto_page_break(False)
        self.set_margins(0, 0, 0)
        self.c_margin = 0
        self.set_line_width(1)
        self.add_page()

    def caixa(self, x0, y0, x1, y1):
        self.rect(x0, y0, x1 - x0, y1 - y0, round_corners=True, corner_radius=4)

    def texto(self, x, y, texto, tam=8, fonte='Helvetica', estilo='', largura=None, alinhar='L', minimo=6):
        """Escreve com o topo em y. Com largura, diminui a fonte até caber (e corta se nem assim couber)."""
        texto = _s(texto)
        self.set_font(fonte, estilo, tam)
        if largura:
            while tam > minimo and self.get_string_width(texto) > largura:
                tam -= 0.5
                self.set_font(fonte, estilo, tam)
            while texto and self.get_string_width(texto) > largura:
                texto = texto[:-1]
        self.set_xy(x, y)
        self.cell(largura or self.get_string_width(texto) + 1, tam * 1.12, texto, align=alinhar)

    def bloco(self, x, y, largura, altura, texto, tam=7, fonte='Helvetica', estilo=''):
        """Texto com quebra de linha dentro de uma área; o que não cabe fica de fora."""
        texto = _s(texto, linhas=True).strip()
        if not texto:
            return
        self.set_font(fonte, estilo, tam)
        linhas = self.multi_cell(largura, tam * 1.15, texto, dry_run=True, output='LINES')
        cabem = max(int(altura // (tam * 1.15)), 1)
        self.set_xy(x, y)
        self.multi_cell(largura, tam * 1.15, '\n'.join(linhas[:cabem]))


def _parte(f, rotulo, cli, x_rot, x_val, direita, y_nome, y_end, y_doc, y_obs, y_fim):
    """Quadro de remetente/destinatário/coleta/entrega (mesmo desenho do Crystal)."""
    largura = direita - x_val
    f.texto(x_rot, y_nome, rotulo, 8, 'Times')
    f.texto(x_rot, y_end + 1, 'ENDERECOÇO', 8, 'Times')
    f.texto(x_rot + 1, y_doc + 1, 'CNPJ:', 8, 'Times')
    f.texto(x_rot + 1, y_obs, 'Observação: ', 8, 'Times')
    if not cli:
        return
    f.texto(x_val, y_nome, cli['nome'], 10, 'Times', largura=largura, minimo=7)
    f.texto(x_val + 1, y_end, cli['endereco'], 10, 'Times', largura=largura - 1, minimo=7)
    f.texto(x_val + 1, y_end + 12, cli['cidade'], 10, 'Times', largura=largura - 1, minimo=7)
    f.texto(x_val - 1, y_doc, cli['documento'], 10, 'Times', largura=largura, minimo=7)
    f.bloco(x_rot + 44, y_obs + 0.5, direita - x_rot - 44, y_fim - y_obs - 2, cli['obs'], 7)


def pdf(conteudo):
    """Bytes do PDF da ordem de coleta (conteudo = retorno de dados())."""
    pv, itens = conteudo['pv'], conteudo['itens'] or [{}]
    f = _Folha()

    # Filial
    f.caixa(19.1, 18.2, 300.1, 113.2)
    if os.path.exists(LOGO):
        f.image(LOGO, 28.3, 23.8, 114.3, 41)
    f.texto(23, 72, pv.get('FIL_RAZAO_SOCIAL'), 10, 'Times', 'B', largura=274)
    f.texto(23, 86, f"{_s(pv.get('FIL_ENDERECO'))} - {_s(pv.get('FIL_BAIRRO'))} -  CEP:{_s(pv.get('FIL_CEP'))}- "
                    f"{_s(pv.get('FIL_MUN'))} - {_s(pv.get('FIL_UF'))}", 8, 'Times', largura=274)
    f.texto(23, 98, f"C.N.P.J. {_s(pv.get('FIL_CGC'))}", 8, 'Times')
    f.texto(168, 98, f"I.E.{_s(pv.get('FIL_IE'))}", 8, 'Times')

    # Número
    f.caixa(314.6, 18.2, 564.8, 113.2)
    f.texto(314.6, 26, 'ORDEM DE COLETA', 18, 'Times', 'B', largura=250.2, alinhar='C')
    f.caixa(327.4, 56.4, 555.1, 90.7)
    f.line(386.6, 56.7, 386.6, 89.7)
    f.line(470.6, 56.7, 470.6, 89.7)
    for x0, x1, y, titulo in ((327.4, 386.6, 58, 'SÉRIE'), (386.6, 470.6, 59, 'NÚMERO'), (470.6, 555.1, 60, 'COLETA')):
        f.texto(x0, y, titulo, 9, 'Times', 'B', largura=x1 - x0, alinhar='C')
    f.texto(327.4, 77, 'PV', 7, largura=59.2, alinhar='C')
    f.texto(386.6, 77, f"{int(pv['COD_PV']):,}".replace(',', '.'), 7, largura=84, alinhar='C')
    f.texto(470.6, 76, _data(pv.get('SAIDA_EM'), hora=True), 8, largura=84.5, alinhar='C')
    # Código do local de coleta: o terminal de coleta, se houver; senão o remetente.
    referencia = pv.get('COL_COD_CLIENTE') or pv.get('REM_COD_CLIENTE') or ''
    f.texto(328, 98, f'REFERENCIA CLIENTE CHECKLIST: {referencia}', 8, estilo='B')

    # Remetente / destinatário / coleta / entrega
    f.caixa(19.1, 120.9, 300.1, 210.7)
    f.caixa(301.1, 120.9, 576.0, 210.7)
    f.caixa(19.1, 211.7, 300.1, 296.4)
    f.caixa(301.1, 212.4, 576.1, 295.4)
    _parte(f, 'REMETENTE', _cliente(pv, 'REM'), 23, 76, 298, 126, 141, 168, 186, 210)
    _parte(f, 'DESTINATÁRIO', _cliente(pv, 'DES'), 305, 368, 574, 127, 143, 170, 188, 210)
    _parte(f, 'COLETA', _cliente(pv, 'COL'), 25, 74, 298, 217, 232, 258, 274, 296)
    _parte(f, 'ENTREGA', _cliente(pv, 'ENT'), 305, 355, 574, 218, 234, 258, 274, 295)

    # Itens (uma linha por item da PV; o quadro de observação encolhe para caber, até 46 pt de altura)
    linha = 13.5 if len(itens) < 2 else max(min(13.5, 88.7 / (len(itens) - 1)), 9)
    extra = linha * (len(itens) - 1)
    fim_itens = 321.4 + linha * len(itens)
    f.caixa(19.1, 299.9, 575.3, fim_itens)
    for x in (90.3, 289.1, 367.1, 438.4):
        f.line(x, 300.4, x, fim_itens)
    f.line(19.1, 321.4, 575.3, 321.4)
    for x0, x1, titulo in ((19.1, 90.3, 'QTDE VOL.'), (90.3, 289.1, 'ESPECIE DO VOLUME OU MERCADORIA'),
                           (289.1, 367.1, 'PESO KG'), (367.1, 438.4, 'VALOR (R$)')):
        f.texto(x0, 304, titulo, 8, estilo='B', largura=x1 - x0, alinhar='C')
    f.texto(438.4, 301, 'DOCUMENTO FISCAL', 8, estilo='B', largura=136.9, alinhar='C')
    f.texto(462, 311, 'Nº', 6, estilo='B')
    f.texto(522, 311, 'EMISSÃO', 6, estilo='B')
    tam = 8 if linha >= 11 else 7
    for n, item in enumerate(itens):
        y = 322 + linha * n
        qtd_volumes = item.get('QTD_VOLUMES')
        f.texto(19.1, y, '' if qtd_volumes is None else _dinheiro(qtd_volumes, 0), tam, largura=71.2, alinhar='C')
        f.texto(96, y, item.get('PRODUTO'), tam, largura=190)
        f.texto(289.1, y, _dinheiro(item.get('PESO_BRUTO')), tam, largura=78, alinhar='C')
        f.texto(367.1, y, _dinheiro(item.get('VALOR_MERCADORIA')), tam, largura=71.3, alinhar='C')
        f.texto(440, y, item.get('NOTA_FISCAL'), tam, largura=66, alinhar='C')
        f.texto(508, y, _data(item.get('NOTA_EMISSAO')), tam, largura=66, alinhar='C')

    # Veículo e motorista
    y0 = 338.4 + extra
    f.caixa(19.9, y0, 575.3, y0 + 41.3)
    f.line(20.1, y0 + 19.3, 575.3, y0 + 19.3)
    y1, y2 = y0 + 7.6, y0 + 24.6
    for x, rotulo, x_val, valor, largura in (
            (25, 'PLACA:', 70, pv.get('PLACA'), 60), (132, 'PLACA DO REBOQUE :', 232, pv.get('PLACA_CARRETA'), 112),
            (348, 'RG:', 365, pv.get('NUM_RG'), 70), (438, 'CPF:', 459, pv.get('CPF_MOTORISTA'), 110)):
        f.texto(x, y1, rotulo, 8, estilo='B')
        f.texto(x_val, y1, valor, 8, largura=largura)
    cnh_cidade = '/'.join(p for p in (_s(pv.get('CNH_MUN')), _s(pv.get('CNH_UF'))) if p)
    for x, rotulo, x_val, valor, largura in (
            (25, 'MOTORISTA :', 87, pv.get('NOME_MOTORISTA'), 178), (269, 'CNH :', 295, pv.get('CNH_REGISTRO'), 76),
            (373, 'Dt. Validade:', 432, _data(pv.get('VALIDADE_CNH')), 56), (None, None, 490, cnh_cidade, 82)):
        if rotulo:
            f.texto(x, y2, rotulo, 8, estilo='B')
        f.texto(x_val, y2, valor, 8, largura=largura)

    # Observação
    y0 = 383.2 + extra
    f.caixa(19.9, y0, 575.3, 517.9)
    f.texto(19.9, y0 + 4, 'OBSERVAÇÃO', 8, estilo='B', largura=555.4, alinhar='C')
    ots = [o for o in dict.fromkeys(_s(i.get('REF_PEDIDO')) for i in itens) if o]
    f.texto(25, y0 + 19, f"NUMERO OT: {', '.join(ots)}", 8, estilo='B', largura=545)
    f.texto(25, y0 + 34, 'Observação: ', 8, estilo='B')
    f.bloco(78, y0 + 34.5, 492, 517.9 - y0 - 37, pv.get('OBSERVACOES'), 8)

    # Atenção motoristas
    f.texto(0, 524, 'ATENÇÃO MOTORISTAS:', 20, estilo='BU', largura=595.28, alinhar='C')
    for y, frase in ((566, '- VERIFICAR O HORÁRIO PROGRAMADO DE CHEGADA AO CLIENTE'),
                     (595, '- PREENCHIMENTO OBRIGATORIO DOS CAMPOS ABAIXO'),
                     (609, '- CONFERIR KIT DE EPI ANTES DA SAÍDA PARA COLETA')):
        f.texto(0, y, frase, 12, estilo='B', largura=595.28, alinhar='C')
    f.set_font('Helvetica', 'B', 12)
    inicio, sublinhado = '- TOLERÂNCIA DE +/- ', '20 MINUTOS'
    x = (595.28 - f.get_string_width(_s(inicio + sublinhado))) / 2
    f.texto(x, 580, inicio, 12, estilo='B')
    f.texto(x + f.get_string_width(_s(inicio)), 580, sublinhado, 12, estilo='BU')

    # Carregamento (preenchido à mão)
    f.caixa(19.9, 630.7, 576.8, 698.4)
    for x, y, texto in ((31, 636, 'DATA COLETA : '), (110, 636, '____/____/______'),
                        (234, 636, 'HORA CHEGADA/LOCAL COLETA : '), (373, 636, '____/____/______   ___:___:___'),
                        (31, 654, 'HORA INICIO CARGA:'), (126, 654, '____:____:____'),
                        (234, 654, 'HORA FIM CARGA:'), (336, 654, '____:____:____'),
                        (31, 678, 'RESPONSÁVEL CARREGAMENTO : '), (179, 678, '___________________'),
                        (270, 678, 'ASSINATURA :'), (336, 678, '___________________'),
                        (427, 678, 'DATA/CARIMBO: '), (495, 678, '____/____/______')):
        f.texto(x, y, texto, 8, estilo='B')

    # Entrega (preenchido à mão)
    f.caixa(19.9, 707.2, 576.2, 786.7)
    f.texto(19.9, 710, 'DECLARAMOS TER RECEBIDO, EM PERFEITO ESTADO, TODOS OS PRODUTOS E DOCUMENTOS CONSTANTES '
                       'NESTA ORDEM DE COLETA E DE ESTARMOS', 7, largura=556.3, alinhar='C')
    f.texto(19.9, 719, 'CIENTES E DE ACORDO EM RELAÇÃO ÀS INFORMAÇÕES NELAS CONTIDAS.', 7, largura=556.3, alinhar='C')
    for x, y, texto in ((32, 732, 'DATA ENTREGA : '), (116, 732, '____/____/______'),
                        (222, 732, 'HORA CHEGADA LOCAL ENTREGA :'), (380, 732, '____/____/______   ___:___:___'),
                        (31, 750, 'HORA INICIAL : '), (115, 751, '____:____:____'),
                        (222, 750, 'HORA FINAL : '), (306, 750, '____:____:____'),
                        (31, 768, 'RESPONSÁVEL PELO RECEBIMENTO :'), (288, 768, 'ASSINATURA :'),
                        (435, 768, 'DATA/CARIMBO:'), (502, 768, '____/____/______')):
        f.texto(x, y, texto, 8, estilo='B')
    f.line(188.1, 778.5, 275.9, 778.5)
    f.line(347.9, 779.2, 426.6, 779.2)

    f.set_title(f"Ordem de coleta PV {pv['COD_PV']}")
    return bytes(f.output())


def nome_arquivo(cod_pv):
    return f'ordem_coleta_pv_{int(cod_pv)}.pdf'
