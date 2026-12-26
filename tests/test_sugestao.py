"""Encaixe (sugestao.py): tipo compatível, previsão de liberação, bloqueios e a ordem do ranking."""
import os
import sys
from collections import Counter
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sugestao as sg  # noqa: E402

AGORA = datetime(2026, 10, 21, 14, 0)        # terça
JACAREI = (-23.3050, -45.9658)              # centro da cidade
SAO_JOSE = (-23.1896, -45.8841)              # São José dos Campos, a cidade vizinha
SUZANO = (-23.5428, -46.3108)
GUARULHOS = (-23.4628, -46.5333)


def _veiculo(placa='ABC1D23', **extra):
    v = {'placa': placa, 'placa_carreta': None, 'tipo': '2', 'cod_frota': 5, 'frota': 'CAMINHAO TRUCK', 'terceiro': False,
         'eixos': 3, 'lotacao': 12000.0, 'base': 'CAMPINAS', 'cod_motorista': 84, 'motorista': 'JOAO SILVA',
         'motorista_ativo': True, 'cnh_vence': datetime(2099, 12, 31), 'posicao': SAO_JOSE,
         'posicao_em': AGORA - timedelta(minutes=3), 'velocidade': 0, 'ignicao': False, 'cidade': 'SAO JOSE DOS CAMPOS',
         # longe de vencer: o teste do mapa usa datetime.now(), não o AGORA, e uma data próxima quebraria sozinha
         'checklist_vence': datetime(2099, 12, 31), 'mopp_vence': datetime(2099, 12, 31), 'manutencao': False}
    v.update(extra)
    return v


def _carga(**extra):
    c = {'cod_frota': 5, 'frota_pedida': 'CAMINHAO TRUCK', 'peso': 8000.0, 'local': 1101, 'local_nome': 'ALFA - JACAREI',
         'local_ponto': JACAREI, 'cod_destinatario': 1102, 'cod_tomador': 1101, 'coleta': AGORA + timedelta(hours=18), 'onu': None}
    c.update(extra)
    return c


def _pv(codigo=1, destino=SUZANO, entrega=AGORA + timedelta(hours=3), status='05 EM TRANSITO - CARREGADO', **extra):
    pv = {'codigo': codigo, 'cod_destinatario': 2501, 'cod_tomador': 1101, 'destino': 'LAMBDAPLAST - SUZANO', 'ponto': destino,
          'coleta': AGORA - timedelta(hours=5), 'entrega': entrega, 'status': status, 'ini_descarga': None}
    pv.update(extra)
    return pv


JANELAS = {'des': {2501: {'n': 109, 'mediana': 118, 'p80': 219, 'abre': 9 * 60 + 51, 'fecha': 15 * 60 + 36, 'fds': False},
                   90455: {'n': 65, 'mediana': 147, 'p80': 208, 'abre': 7 * 60 + 14, 'fecha': 9 * 60 + 32, 'fds': False}},
           'tom': {}, 'rem': {}}


def _hist(placa='ABC1D23', rem=0, des=0, tom=0, ultima=None):
    return {placa: {'rem': Counter({1101: rem}), 'des': Counter({1102: des}), 'tom': Counter({1101: tom}), 'ultima': ultima}}


def test_compatibilidade_aceita_trocas_que_fazem_sentido():
    assert sg.compatibilidade(4, 15) == 'mesmo'          # cavalo pedido, cavalo trucado: mesmo serviço
    assert sg.compatibilidade(26, 4) == 'mesmo'          # pediram carreta: vai o cavalo
    assert sg.compatibilidade(5, 4) == 'porte'           # truck pedido, cavalo: troca de porte
    assert sg.compatibilidade(3, 5) == 'porte'
    assert sg.compatibilidade(27, 5) is None             # refrigerado só aceita refrigerado
    assert sg.compatibilidade(None, 5) == 'mesmo'        # sem tipo pedido: a lotação decide


def test_descarga_fora_da_janela_passa_para_o_proximo_dia():
    delta = JANELAS['des'][90455]
    chegada = datetime(2026, 10, 21, 11, 0)              # Delta Guarulhos recebe 07:14-09:32 (+1 h de tolerância)
    assert sg.inicio_da_descarga(chegada, delta) == datetime(2026, 10, 22, 7, 14)
    assert sg.inicio_da_descarga(datetime(2026, 10, 21, 10, 15), delta) == datetime(2026, 10, 21, 10, 15)
    assert sg.inicio_da_descarga(datetime(2026, 10, 21, 6, 0), delta) == datetime(2026, 10, 21, 7, 14)
    sexta = datetime(2026, 10, 23, 11, 0)                # depois da janela na sexta: só na segunda
    assert sg.inicio_da_descarga(sexta, delta) == datetime(2026, 10, 26, 7, 14)
    assert sg.inicio_da_descarga(chegada, None) == chegada


def test_previsao_soma_viagem_janela_e_descarga_do_cliente():
    p = sg.previsao(_veiculo(), [_pv(entrega=AGORA + timedelta(hours=3, minutes=30))], AGORA, JANELAS)
    # entrega programada 17:30, depois da janela da Lambdaplast (até 15:36 + 1 h): descarga amanhã 09:51
    assert p['livre_em'] == datetime(2026, 10, 22, 9, 51) + timedelta(minutes=118)
    assert p['ponto'] == SUZANO and p['em_viagem']
    assert 'recebe 09:51–15:36' in p['texto']


def test_previsao_ignora_pv_entregue_e_pv_esquecida():
    entregue = _pv(1, status='08 ENTREGA REALIZADA')
    esquecida = _pv(2, status=None, entrega=AGORA - timedelta(days=2))
    p = sg.previsao(_veiculo(), [entregue, esquecida], AGORA, JANELAS)
    assert p['livre_em'] == AGORA and not p['em_viagem']


def test_pv_depois_da_coleta_vira_conflito_e_nao_entra_na_conta():
    coleta = AGORA + timedelta(hours=18)
    depois = _pv(3, coleta=coleta + timedelta(hours=3), status='02 AGENDADA')
    p = sg.previsao(_veiculo(), [depois], AGORA, JANELAS, coleta)
    assert p['livre_em'] == AGORA and [c['codigo'] for c in p['conflitos']] == [3]


def test_descarta_tipo_manutencao_capacidade_e_ocupado():
    assert sg.avaliar(_carga(), _veiculo(cod_frota=27), [], {}, JANELAS, AGORA) == {'descartado': 'tipo'}
    assert 'manutenção' in sg.avaliar(_carga(), _veiculo(manutencao=True), [], {}, JANELAS, AGORA)['descartado']
    assert 'não cabe' in sg.avaliar(_carga(peso=15000.0), _veiculo(), [], {}, JANELAS, AGORA)['descartado']
    ocupado = sg.avaliar(_carga(coleta=AGORA + timedelta(hours=2)), _veiculo(), [_pv()], {}, JANELAS, AGORA)
    assert ocupado['descartado'].startswith('Ocupado')


def test_nota_e_afinidade():
    c = sg.avaliar(_carga(), _veiculo(), [], _hist(rem=14, des=2, tom=20, ultima=AGORA - timedelta(hours=60)), JANELAS, AGORA)
    assert c['partes']['disponibilidade'] == 35 and c['partes']['afinidade'] == 25 and c['partes']['rodizio'] == 5
    assert c['partes']['proximidade'] == 25                  # São José dos Campos -> Jacareí: menos de 30 km
    assert c['partes']['capacidade'] == 6                    # 8 t em 12 t
    assert c['nota'] == 96 and not c['bloqueios']


def test_coleta_ja_passada_conta_como_agora():
    c = sg.avaliar(_carga(coleta=AGORA - timedelta(days=3)), _veiculo(), [], {}, JANELAS, AGORA)
    assert 'descartado' not in c and c['partes']['disponibilidade'] == 5  # só chega em ~25 min


def test_troca_de_porte_perde_pontos_e_avisa():
    c = sg.avaliar(_carga(), _veiculo(cod_frota=4, frota='CAVALO MECANICO', lotacao=32000.0), [], {}, JANELAS, AGORA)
    assert c['troca'] and c['partes']['troca'] == -sg.PERDA_TROCA_PORTE
    assert c['avisos'][0].startswith('Troca de tipo: o pedido é CAMINHAO TRUCK')


def test_bloqueios_cnh_mopp_e_checklist():
    vencido = _veiculo(cnh_vence=datetime(2026, 9, 1), checklist_vence=datetime(2026, 10, 1), mopp_vence=datetime(2026, 3, 1))
    c = sg.avaliar(_carga(onu='1866'), vencido, [], {}, JANELAS, AGORA)
    assert c['bloqueios'] == ['CNH vencida em 01/09/2026', 'MOPP vencido em 01/03/2026', 'Checklist GR vencido em 01/10/2026']
    sem_mopp = sg.avaliar(_carga(onu='1866'), _veiculo(mopp_vence=None), [], {}, JANELAS, AGORA)
    assert sem_mopp['bloqueios'] == ['Motorista sem MOPP no cadastro (carga com ONU 1866)']
    # MOPP só conta em carga perigosa; vence ontem ainda vale (VALIDO_ATE >= GETDATE() - 1)
    assert not sg.avaliar(_carga(), _veiculo(mopp_vence=None), [], {}, JANELAS, AGORA)['bloqueios']
    assert not sg.avaliar(_carga(onu='1866'), _veiculo(mopp_vence=AGORA - timedelta(hours=20)), [], {}, JANELAS, AGORA)['bloqueios']


def test_posicao_velha_nao_conta_na_distancia():
    c = sg.avaliar(_carga(), _veiculo(posicao_em=AGORA - timedelta(days=3)), [], {}, JANELAS, AGORA)
    assert c['km'] is None and c['partes']['proximidade'] == 0
    assert any('distância não conta' in a for a in c['avisos'])


def test_ranquear_ordena_esconde_terceiros_e_separa_bloqueados():
    frota = [_veiculo('LONGE01', posicao=SUZANO), _veiculo('PERTO01'), _veiculo('TERC001', terceiro=True),
             _veiculo('BLOQ001', cnh_vence=datetime(2026, 1, 1)), _veiculo('REFR001', cod_frota=27)]
    r = sg.ranquear(_carga(), frota, {}, {}, JANELAS, AGORA)
    assert [c['placa'] for c in r['candidatos']] == ['PERTO01', 'LONGE01']
    assert [c['placa'] for c in r['bloqueados']] == ['BLOQ001']
    assert r['terceiros_escondidos'] == 1 and r['descartados_tipo'] == 1
    com_terceiros = sg.ranquear(_carga(), frota, {}, {}, JANELAS, AGORA, terceiros=True)
    assert 'TERC001' in [c['placa'] for c in com_terceiros['candidatos']]
