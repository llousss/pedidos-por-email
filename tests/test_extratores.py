"""Extratores de layout fixo, com textos no formato real dos clientes (dados fictícios)."""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import extratores  # noqa: E402
from entrada import Mensagem  # noqa: E402
from extratores import beta_sap, modelo, alfa_ot  # noqa: E402

ALFA = """Segue programação para 01/10

------------------------------
OT nr : 0005432730
Chegar às: ( 07:30:00 )

Cliente: CLIENTE QUIMICA EXEMPLO
Rua: ROD BA 530 , Número:
Cidade: CANDEIAS , Estado: BA

Local de Entrega ARMAZEM EXEMPLO LTDA
Localidade: SAO PAULO

Material: 97998 - ACIDO ADIPICO SC 25 KG PALLET 1000 KG
Quantidade (KG): 6000.000

Tipo de Carga: Embalado
Ponto de carregamento: Jacarei UPX Seca
Rua: AV EXEMPLO , Número: 5005
Cidade: JACAREI , Estado: SP

OBS: CARGA 1
TRUCK

------------------------------
OT nr : 0005433216
Chegar às: ( 16:00:00 )

Cliente: TINTAS EXEMPLO LTDA
Rua: AV EXEMPLO , Número: 463
Cidade: GUARULHOS , Estado: SP

Material: 28869 - ACETONA TAMBOR 160KG
Quantidade (KG): 8960.000

Tipo de Carga: Embalado
Ponto de carregamento: Jacarei UPX Seca
Rua: AV EXEMPLO , Número: 5005
Cidade: JACAREI , Estado: SP

OBS: CARGA 6
CARRETA
ENTREGA DIA 02/10
ONU 1090-33-3

Atenciosamente,
Fulano de Tal
Logística
"""

BETA = """Ordem de expedição
N° de unidade de expedição: 6103396882
Data de carga: 01.10.2026/08:00:00
Destinatário da mercadoria: Tintas Exemplo S/A
R. EXEMPLO, 123
81170-300 CURITIBA
Parana
Unidade de expedição n°: 92690700000254
------------------------------------------------------------------------------------------
CHIDUR N 3390A BA/SN
225 KG
10 28 28 tambores aço / UN-CODE: 1A1 / 332092 6.750,240 6.300,000 8.470,753
(58.500 CM x 58.500 CM x 88.400 CM)
N° de material: 3042727
N° de fornecimento: 4010194848/10
Localidade de carga: DC Porto Phi
Beta
CNPJ 12.345.678/0002-01
Estrada Exemplo, 2.600
09852-070 São Bernardo do Campo
Incoterms CPT CONFORME NEGOCIACAO
Data de fornecimento: 02.10.2026
UN 1866, RESIN SOLUTION,
3, III, ANTT RTPP
- Continuação -
Subtotal 28 6.750,240 6.300,000 8.470,753
"""


def _msg(corpo='', assunto='Programação para 01/10 - TRANSPX', anexos=None, remetente='x@alfa.example'):
    return Mensagem(message_id='<t>', remetente=remetente, remetente_nome='X', assunto=assunto,
                    data=datetime(2026, 9, 30, 12, 35), corpo=corpo, anexos=anexos or [])


def test_alfa_duas_ots():
    cargas, avisos = alfa_ot.extrair(_msg(ALFA))
    assert avisos == []
    assert [c['ref_cliente'] for c in cargas] == ['5432730', '5433216']
    primeira, segunda = cargas
    assert (primeira['coleta_data'], primeira['coleta_hora']) == ('2026-10-01', '07:30')
    assert primeira['entrega_data'] is None
    assert primeira['tipo_veiculo'] == 'TRUCK'
    assert primeira['coleta_cidade'] == 'JACAREI'
    # local de entrega vai para o TERMINAL_ENTREGA, não para a observação
    assert (primeira['entrega_terminal_nome'], primeira['entrega_terminal_cidade']) == ('ARMAZEM EXEMPLO LTDA', 'SAO PAULO')
    assert primeira['observacao'] is None
    item = primeira['itens'][0]
    assert item['destinatario_nome'] == 'CLIENTE QUIMICA EXEMPLO'
    assert (item['destinatario_cidade'], item['destinatario_uf']) == ('CANDEIAS', 'BA')
    assert item['entrega_cidade'] == 'SAO PAULO'
    assert (item['material_codigo'], item['especie'], item['quantidade'], item['peso_kg']) == ('97998', 'PALLET', 6, 6000.0)

    assert segunda['tipo_veiculo'] == 'CARRETA'
    assert segunda['entrega_data'] == '2026-10-02'
    assert (segunda['onu'], segunda['risco']) == ('1090', '33')
    assert 'Atenciosamente' not in (segunda['notas'] or '')  # assinatura não entra na OBS
    assert segunda['itens'][0]['quantidade'] == 56


def test_alfa_onu_escrito_un_com_espacos():
    # e-mail real de 17/11/2026 (OT 5443702): "UN 1274 33 3" em vez de "ONU 1274-33-3"
    corpo = ALFA.replace('ONU 1090-33-3', 'UN 1274 33 3')
    segunda = alfa_ot.extrair(_msg(corpo))[0][1]
    assert (segunda['onu'], segunda['risco']) == ('1274', '33')
    so_classe = alfa_ot.extrair(_msg(ALFA.replace('ONU 1090-33-3', 'UN 1274')))[0][1]
    assert (so_classe['onu'], so_classe['risco']) == ('1274', None)


def test_beta_ordem_de_expedicao(monkeypatch):
    monkeypatch.setattr(beta_sap.entrada, 'texto_pdf', lambda dados: BETA)
    msg = _msg(anexos=[('ordem.pdf', 'application/pdf', b'%PDF')], remetente='support_tm@beta.example')
    assert beta_sap.reconhece(msg)
    cargas, avisos = beta_sap.extrair(msg)
    carga = cargas[0]
    assert carga['ref_cliente'] == '6103396882/4010194848'
    assert (carga['coleta_data'], carga['coleta_hora']) == ('2026-10-01', '08:00')
    assert (carga['entrega_data'], carga['entrega_hora']) == ('2026-10-02', None)
    assert carga['coleta_cnpj'] == '12.345.678/0002-01'
    assert (carga['onu'], carga['risco']) == ('1866', '30')
    assert any('risco' in a for a in avisos)
    item = carga['itens'][0]
    assert item['destinatario_nome'] == 'Tintas Exemplo S/A'
    assert (item['destinatario_cidade'], item['destinatario_uf']) == ('CURITIBA', 'PR')
    assert (item['quantidade'], item['peso_kg'], item['especie']) == (28, 6750.24, 'TAMBOR')
    assert item['material_descricao'] == 'CHIDUR N 3390A BA/SN 225 KG'


def test_escolha_do_extrator_cai_no_fixo_mesmo_sem_config():
    nome, cargas, _ = extratores.extrair(_msg(ALFA), {})
    assert nome == 'alfa_ot' and len(cargas) == 2


def test_sem_layout_e_sem_ia_avisa(monkeypatch):
    monkeypatch.delenv('GOOGLE_PROJECT_ID', raising=False)
    try:
        extratores.extrair(_msg('Bom dia, preciso de uma carreta amanhã.'), {'extrator': 'ia'})
    except RuntimeError as erro:
        assert 'IA não está configurada' in str(erro)
    else:
        raise AssertionError('deveria avisar que a IA não está configurada')


def test_utilidades_do_modelo():
    assert modelo.numero_br('6.750,240') == 6750.24
    assert modelo.numero_br('26.500') == 26500.0
    assert modelo.numero_br('6000.000') == 6000.0
    assert modelo.quantidade_por_peso('DIACETONA ALCOOL TAMBOR 194KG', 2328) == 12
    assert modelo.quantidade_por_peso('ACIDO ADIPICO SC 25 KG PALLET 1000 KG', 6000) == 6
    assert modelo.quantidade_por_peso('PRODUTO 194KG', 1000) is None  # divisão não exata: não chuta
    assert modelo.tipo_veiculo_de('CARGA 5 | 3/4 | ENTREGA') == '3/4'
    assert modelo.tipo_veiculo_de('CAMINHAO TRUCK') == 'TRUCK'
    assert modelo.especie_de('25 ibc') == 'IBC'
    assert modelo.normalizar_cidade('SBC') == 'SAO BERNARDO DO CAMPO'
    assert modelo.data_dia_mes('05', '01', datetime(2026, 12, 20)) == '2027-01-05'
