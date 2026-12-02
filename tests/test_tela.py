"""Trecho de cada carga no e-mail, visão da tela e endpoints JSON (sem ERP: banco local temporário)."""
import json
import os
import sys
import tempfile
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import programacao  # noqa: E402
import tela  # noqa: E402
from entrada import Mensagem  # noqa: E402
from extratores import modelo, alfa_ot  # noqa: E402
from test_extratores import ALFA  # noqa: E402
from test_fluxo import ConexaoFalsa, ResolvedorFalso, _proposta, _sug  # noqa: E402


def _msg(corpo):
    return Mensagem(message_id='<t>', remetente='x@alfa.example', remetente_nome='X', assunto='Programação para 01/10',
                    data=datetime(2026, 9, 30, 12, 35), corpo=corpo, anexos=[])


# ---------------------------------------------------------------------------------- trechos
def test_alfa_guarda_o_trecho_de_cada_ot():
    cargas, _ = alfa_ot.extrair(_msg(ALFA))
    primeira, segunda = (ALFA[c['trecho']['inicio']:c['trecho']['fim']] for c in cargas)
    assert primeira.startswith('OT nr : 0005432730') and primeira.endswith('TRUCK')
    assert '-----' not in primeira
    assert segunda.startswith('OT nr : 0005433216') and segunda.endswith('ONU 1090-33-3')
    assert 'Atenciosamente' not in segunda  # assinatura fica fora do trecho


def test_localizar_trecho_da_ia_ignora_espacos_e_maiusculas():
    corpo = 'Bom dia,\n\nReservar   um veículo CARRETA\npara coleta em Atibaia no dia 02/10.\n\nAtt,\nFulano'
    literal = 'reservar um veículo carreta para coleta em Atibaia no dia 02/10.'
    t = modelo.localizar_trecho(corpo, literal)
    assert corpo[t['inicio']:t['fim']] == 'Reservar   um veículo CARRETA\npara coleta em Atibaia no dia 02/10.'


def test_localizar_trecho_sem_literal_cai_na_linha_da_referencia():
    corpo = 'Pedido 4510\nRemessa: 0081234 para Curitiba\nobrigado'
    t = modelo.localizar_trecho(corpo, None, '81234')
    assert corpo[t['inicio']:t['fim']] == 'Remessa: 0081234 para Curitiba'
    assert modelo.localizar_trecho(corpo, 'texto que não existe', None) is None


def _carga(ordem, proposta, status='pendente', extraido=None, **extra):
    return {'id': ordem, 'ordem': ordem, 'status': status, 'proposta': proposta, 'extraido': extraido or {}, **extra}


def test_proposta_antiga_sem_trecho_acha_o_bloco_pela_ot():
    mensagem = {'corpo': ALFA, 'extrator': 'alfa_ot'}
    cargas = [_carga(1, _proposta(ref_cliente='5432730'), extraido={'ref_cliente': '5432730'}),
              _carga(2, _proposta(ref_cliente='5433216'), extraido={'ref_cliente': '5433216'})]
    posicoes = tela.trechos(mensagem, cargas)
    assert ALFA[slice(*posicoes[2])].startswith('OT nr : 0005433216')
    blocos = tela.segmentar(mensagem, cargas, [tela.visao(c, 'alfa_ot') for c in cargas])
    assert [b['tipo'] for b in blocos] == ['texto', 'carga', 'carga', 'recolhido']  # assinatura recolhida
    assert ''.join(t for t, _ in blocos[1]['partes']) == ALFA[slice(*posicoes[1])]


def test_marcar_destaca_os_valores_usados():
    partes = tela.marcar('OT nr : 0005432730\nQuantidade (KG): 6000.000\nCliente: ACME', ['ACME'], [6000.0], '5432730')
    assert [t for t, marcado in partes if marcado] == ['0005432730', '6000.000', 'ACME']


# ---------------------------------------------------------------------------------- situação
def test_situacao_e_confirmar_sem_trocar():
    proposta = _proposta(tipo_operacao={**_sug('SILICA'), 'confianca': 'media', 'origem': 'família do produto'})
    assert tela.situacao(_carga(1, proposta)) == 'conferir'
    assert programacao.confirmar(proposta, ['tipo_operacao']) == ['tipo_operacao']
    assert proposta['tipo_operacao']['valor'] == 'SILICA' and proposta['tipo_operacao']['conferido']
    assert tela.situacao(_carga(1, proposta)) == 'pronta'
    assert programacao.confirmar(proposta, ['i9.cod_destinatario', 'CAMPO', 'i0.ref_pedido']) == []  # chave inválida não faz nada


def test_referencia_repetida_pede_decisao_e_gravar_aceita_so_a_pc_vista():
    duplicada = {'CODIGO': 114099, 'SITUACAO': 'D', 'INCLUIDO_POR': 'JOANA', 'INCLUIDO_EM': '2026-09-30 18:07'}
    proposta = _proposta(duplicadas=[duplicada])
    visao = tela.visao(_carga(1, proposta), 'alfa_ot')
    assert visao['situacao'] == 'duplicada' and visao['duplicadas'][0]['codigo'] == 114099
    assert 'PC 114099' in visao['porque']

    class ComDuplicada(ResolvedorFalso):
        def ja_cadastrada(self, cod_remetente, ref):
            return [duplicada]
    assert programacao.gravar(ConexaoFalsa(), proposta, ComDuplicada(), 'JOANA', aceitas=[114099]) == (114128, None)

    class OutraNova(ResolvedorFalso):  # apareceu outra PC com a mesma ref. depois que o operador olhou
        def ja_cadastrada(self, cod_remetente, ref):
            return [duplicada, {**duplicada, 'CODIGO': 114200}]
    with pytest.raises(ValueError, match='114200'):
        programacao.gravar(ConexaoFalsa(), proposta, OutraNova(), 'JOANA', aceitas=[114099])


def test_origem_em_cinco_tipos():
    assert tela.classificar_origem({'valor': 1, 'origem': 'histórico do destinatário (15 de 16)'})['rotulo'] == 'Histórico 94%'
    assert tela.classificar_origem({'valor': 1, 'origem': '"TRUCK" no e-mail'})['tipo'] == 'email'
    assert tela.classificar_origem({'valor': 1, 'origem': '"TRUCK" no e-mail'}, 'ia')['tipo'] == 'ia'
    assert tela.classificar_origem({'valor': 1, 'origem': 'família do produto'})['tipo'] == 'regra'
    assert tela.classificar_origem({'valor': 1, 'origem': 'escolhido na tela'})['tipo'] == 'voce'


# ---------------------------------------------------------------------------------- endpoints
@pytest.fixture(scope='module')
def cliente():
    pasta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ['BANCO_LOCAL'] = os.path.join(pasta.name, 'teste.db')
    os.environ['MODO_SIMULACAO'] = '1'
    import app as modulo
    from werkzeug.security import generate_password_hash

    def sem_erp():
        raise AssertionError('a tela não deveria consultar o ERP')
    modulo.conectar_erp = sem_erp
    modulo.DB.salvar_usuario('TESTE', 'Teste', generate_password_hash('x'))
    mensagem_id, _ = modulo.DB.salvar_mensagem(_msg(ALFA), 'pronta', remetente_id=modulo.CFG['remetentes'][0]['id'])
    modulo.DB.atualizar_mensagem(mensagem_id, extrator='alfa_ot')
    tipo_operacao = {**_sug('SILICA'), 'confianca': 'media', 'origem': 'família do produto'}
    cargas, _ = alfa_ot.extrair(_msg(ALFA))

    def _proposta_tixosil(**extra):  # produto da família da regra SILICA (remetentes.json)
        p = _proposta(**extra)
        p['itens'][0]['cod_produto'] = {**_sug(10161), 'rotulo': '10161 · OMISIL 38AB BAG 20KG'}
        return p
    modulo.DB.substituir_cargas(mensagem_id, [
        (cargas[0], _proposta_tixosil(ref_cliente='5432730', tipo_operacao=dict(tipo_operacao))),
        (cargas[1], _proposta_tixosil(ref_cliente='5433216', tipo_operacao=dict(tipo_operacao),
                              duplicadas=[{'CODIGO': 114099, 'INCLUIDO_POR': 'JOANA', 'INCLUIDO_EM': '2026-09-30 18:07'}])),
    ])
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'TESTE', 'senha': 'x'})
    c.mensagem_id = mensagem_id
    c.cargas = [x['id'] for x in modulo.DB.cargas(mensagem_id)]
    yield c
    pasta.cleanup()


H = {'X-Requested-With': 'pedidos-email'}


def test_pagina_abre_sem_erp_e_liga_carga_ao_trecho(cliente):
    resposta = cliente.get(f'/mensagem/{cliente.mensagem_id}')
    html = resposta.get_data(as_text=True)
    assert resposta.status_code == 200
    assert 'data-trecho="1"' in html and 'data-trecho="2"' in html
    assert 'Esta referência já está no ERP' in html
    # "Confirmar tudo" também na carga com ref. repetida (as duas têm TIPO_OPERACAO para confirmar)
    assert html.count('data-confirmar-todos >') == 2 and 'data-confirmar-todos hidden' not in html


def test_texto_do_email_sai_escapado(cliente):
    import app as modulo
    mensagem_id, _ = modulo.DB.salvar_mensagem(
        Mensagem(message_id='<xss>', remetente='x@alfa.example', remetente_nome='X', assunto='<script>alert(1)</script>',
                 data=datetime(2026, 9, 30), corpo='<img src=x onerror=alert(1)>', anexos=[]), 'pronta')
    html = cliente.get(f'/mensagem/{mensagem_id}').get_data(as_text=True)
    assert '<img src=x' not in html and '&lt;img src=x' in html and '<script>alert' not in html


def test_post_sem_cabecalho_anti_csrf_e_recusado(cliente):
    assert cliente.post(f'/api/carga/{cliente.cargas[0]}/confirmar', json={'campos': 'todos'}).status_code == 403


def test_confirmar_tipo_operacao_em_lote_e_contadores(cliente):
    r = cliente.post(f'/api/mensagem/{cliente.mensagem_id}/confirmar-tipo-operacao', json={'valor': 'SILICA'}, headers=H).get_json()
    assert len(r['cargas']) == 2
    assert r['contadores']['pronta'] == 1 and r['contadores']['duplicada'] == 1
    r = cliente.get(f'/api/mensagem/{cliente.mensagem_id}/contadores').get_json()
    assert r['contadores']['total'] == 2 and r['status'] == 'pronta'


def test_salvar_devolve_a_carga_atualizada(cliente):
    r = cliente.post(f'/api/carga/{cliente.cargas[0]}', json={'observacoes': 'AGENDAR'}, headers=H).get_json()
    assert r['carga']['id'] == cliente.cargas[0]
    observacoes = next(p for p in r['carga']['pares'] if p['chave'] == 'observacoes')
    assert observacoes['erp'] == 'AGENDAR' and observacoes['origem']['tipo'] == 'voce'
    assert r['carga']['situacao'] == 'pronta'  # salvar não desfaz o TIPO_OPERACAO já confirmado


def test_cadastrar_ref_repetida_sem_aceitar_e_recusado(cliente):
    r = cliente.post(f'/api/carga/{cliente.cargas[1]}/cadastrar', json={}, headers=H)
    assert r.status_code == 409 and r.get_json()['duplicadas'] == [114099]


def test_ref_repetida_pela_pc_de_outra_carga_do_mesmo_email_nao_bloqueia(cliente):
    """Delta: a mesma solicitação (4122091355) em várias coletas da planilha; a PC da 1ª não trava a 2ª."""
    import app as modulo
    mensagem_id, _ = modulo.DB.salvar_mensagem(
        Mensagem(message_id='<delta>', remetente='x@delta.example', remetente_nome='X', assunto='Solicitação de Carregamento',
                 data=datetime(2026, 11, 25, 9, 15), corpo='Segue programação', anexos=[]), 'pronta')
    irma = {'CODIGO': 116079, 'INCLUIDO_POR': 'JOANA', 'INCLUIDO_EM': '2026-11-25 11:24'}

    def delta(**extra):
        p = _proposta(ref_cliente='4122091355', **extra)
        p['itens'][0]['ref_pedido'] = '4122091355'
        return p
    modulo.DB.substituir_cargas(mensagem_id, [({'ref_cliente': '4122091355'}, delta()),
                                              ({'ref_cliente': '4122091355'}, delta(duplicadas=[irma])),
                                              ({'ref_cliente': '4122091355'}, delta(duplicadas=[irma]))])
    primeira, segunda, terceira = (c['id'] for c in modulo.DB.cargas(mensagem_id))
    # antes da 1ª ser cadastrada, a 116079 é de outro e-mail: continua pedindo "é outra carga"
    assert cliente.post(f'/api/carga/{segunda}/cadastrar', json={}, headers=H).status_code == 409
    modulo.DB.atualizar_carga(primeira, status='cadastrada', codigo_prc=116079, usuario='JOANA')
    assert 'Esta referência já está no ERP' not in cliente.get(f'/mensagem/{mensagem_id}').get_data(as_text=True)

    chamou = []

    def erp():
        chamou.append(1)
        raise RuntimeError('fim do teste')
    antes, modulo.conectar_erp = modulo.conectar_erp, erp
    try:  # passou da checagem de ref. repetida e foi gravar no ERP
        assert cliente.post(f'/api/carga/{terceira}/cadastrar', json={}, headers=H).status_code == 500 and chamou
    finally:
        modulo.conectar_erp = antes
    assert modulo._pcs_do_mesmo_email(modulo.DB.carga(terceira)) == {116079}


def test_fila_em_json_com_versao(cliente):
    padrao = cliente.get('/api/fila').get_json()  # e-mail do teste é de 30/09: fora dos 5 dias, vira aviso
    assert cliente.mensagem_id not in {m['id'] for m in padrao['mensagens']} and padrao['resumo']['fora_periodo'] >= 1
    assert padrao['resumo']['fora_link'].startswith('de=2026-09-30&')
    pagina = cliente.get('/').get_data(as_text=True)  # a fila renderiza com o aviso e o link
    assert 'ainda pedem ação fora deste período' in pagina and '/?de=2026-09-30&amp;ate=' in pagina
    r = cliente.get('/api/fila?de=2026-09-01').get_json()
    linha = next(m for m in r['mensagens'] if m['id'] == cliente.mensagem_id)
    assert {c['texto'] for c in linha['chips']} >= {'1 pronta', '1 ref. já existe'}
    igual = cliente.get(f"/api/fila?de=2026-09-01&versao={r['versao']}").get_json()
    assert igual == {'versao': r['versao'], 'igual': True, 'gmail_ultima': None}  # hora da leitura vem sempre
    assert r['resumo']['conferir_msgs'] == sum('conferir' in m['abas'] for m in r['mensagens'])


def test_descartar_atualiza_sem_recarregar(cliente):
    r = cliente.post(f'/api/carga/{cliente.cargas[1]}/descartar', json={'motivo': 'já no ERP'}, headers=H).get_json()
    assert r['carga']['situacao'] == 'descartada' and r['contadores']['descartada'] == 1
    assert json.dumps(r)  # serializável
    # resolvida continua com os campos, para consulta (sem botões de editar/confirmar)
    assert r['carga']['pares']
    html = cliente.get(f'/mensagem/{cliente.mensagem_id}').get_data(as_text=True)
    leitura = html.split('Como estava quando foi descartada', 1)
    assert len(leitura) == 2 and 'data-editar' not in leitura[1].split('</table>', 1)[0]


def test_busca_de_email_em_todo_o_historico(cliente):
    # o e-mail do teste é de 30/09, fora do período padrão da fila: a busca acha mesmo assim (pela OT)
    r = cliente.get('/api/buscar-emails?q=5432730').get_json()
    assert [m['id'] for m in r['mensagens']] == [cliente.mensagem_id] and not r['limite']
    assert cliente.get('/api/buscar-emails?q=x').get_json()['mensagens'] == []
    assert cliente.get('/api/buscar-emails?q=naoexiste123').get_json()['mensagens'] == []
