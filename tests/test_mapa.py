"""Mapa da frota (mapa.py): status de cada veículo, rastro reduzido, paradas e PV terminada (sugestao.pv_terminada)."""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mapa  # noqa: E402
import sugestao as sg  # noqa: E402
from test_sugestao import AGORA, JANELAS, _pv, _veiculo  # noqa: E402


def test_pv_manifestada_fora_do_painel_ja_terminou():
    assert not sg.pv_terminada(_pv(situacao='E'), AGORA)                         # no painel, em trânsito
    assert sg.pv_terminada(_pv(situacao='E', status=None), AGORA)                # 'E' fora do painel: acabou
    assert sg.pv_terminada(_pv(status='08 ENTREGA REALIZADA'), AGORA)
    assert not sg.pv_terminada(_pv(situacao='D', status=None), AGORA)            # ainda 'D', entrega no futuro
    assert sg.pv_terminada(_pv(situacao='D', status=None, entrega=AGORA - timedelta(days=1)), AGORA)  # esquecida


def test_status_pela_pv_mais_adiantada():
    agendada = _pv(1, status='02 AGENDADA', coleta=AGORA + timedelta(hours=20))
    descarga = _pv(2, status='06 CHEG. DESCARGA')
    assert mapa.status_do_veiculo(_veiculo(), [agendada, descarga], AGORA)[0] == 'descarga'
    assert mapa.status_do_veiculo(_veiculo(), [agendada], AGORA) == ('agendado', agendada)
    assert mapa.status_do_veiculo(_veiculo(), [], AGORA) == ('livre', None)
    assert mapa.status_do_veiculo(_veiculo(manutencao=True), [descarga], AGORA) == ('manutencao', None)
    fora_do_painel = _pv(3, status=None, situacao='D', coleta=AGORA - timedelta(hours=2))
    assert mapa.status_do_veiculo(_veiculo(), [fora_do_painel], AGORA)[0] == 'viagem'


def test_frota_no_mapa():
    frota = [_veiculo('POS0001'), _veiculo('SEMPOS1', posicao=None), _veiculo('VELHO01', posicao_em=AGORA - timedelta(hours=5))]
    itens = mapa.frota_no_mapa(frota, {'POS0001': [_pv()]}, JANELAS, AGORA)
    assert [v['placa'] for v in itens] == ['POS0001', 'SEMPOS1', 'VELHO01']
    pos, sem, velho = itens
    assert pos['status'] == 'viagem' and pos['pv']['codigo'] == 1 and pos['pv']['destino'] == 'LAMBDAPLAST - SUZANO'
    assert pos['livre'].startswith('Livre') and not pos['sem_sinal'] and not pos['sem_posicao'] and velho['sem_sinal']
    # sem posição: vem para ser contado e listado, mas sem ponto, e não conta também como "sem sinal"
    assert sem['sem_posicao'] and sem['lat'] is None and sem['lon'] is None and not sem['sem_sinal']


def _ponto(minutos, vel, lat=-22.9, lon=-47.0):
    return {'REGISTRADO_EM': AGORA + timedelta(minutes=minutos), 'GEO_LAT': lat, 'GEO_LON': lon, 'VELOCIDADE': vel, 'IGNICAO': 1, 'REFERENCIA_GPS': 'POSTO'}


def test_rastro_reduzido_e_paradas():
    pontos = [_ponto(i * 2, 60, lat=-22.9 + i / 1000) for i in range(1200)]
    reduzido = mapa.reduzir(pontos)
    assert len(reduzido) <= mapa.MAX_PONTOS_RASTRO + 1 and reduzido[-1] == [pontos[-1]['GEO_LAT'], -47.0]
    parado = [_ponto(0, 50), _ponto(2, 0), _ponto(10, 0), _ponto(20, 0), _ponto(22, 40), _ponto(30, 0), _ponto(32, 0)]
    p = mapa.paradas(parado)
    assert len(p) == 1 and p[0]['minutos'] == 18 and p[0]['onde'] == 'POSTO'   # a de 2 min no fim não conta


def test_rota_passa_na_coleta_so_antes_de_carregar():
    pv = _pv(coleta_nome='ALFA - JACAREI', coleta_ponto=(-22.75, -47.11))
    agendada = mapa.paradas_da_viagem(_veiculo(), pv, 'agendado')
    assert [p[0] for p in agendada] == ['veiculo', 'coleta', 'destino'] and agendada[1][1] == 'Coleta: ALFA - JACAREI'
    assert [p[0] for p in mapa.paradas_da_viagem(_veiculo(), pv, 'viagem')] == ['veiculo', 'destino']


def test_rota_sem_osrm_volta_none():
    # enderecoço que não responde: o mapa liga em linha reta e avisa
    assert mapa.rota_por_estrada([(-22.9, -47.0), (-23.5, -46.6)], 'http://127.0.0.1:9', timeout=1) is None


def test_local_de_coleta_prefere_o_terminal():
    assert mapa.local_de_coleta({'terminal_coleta': {'valor': 3101}, 'cod_remetente': {'valor': 1101}}) == 3101
    assert mapa.local_de_coleta({'terminal_coleta': {'valor': ''}, 'cod_remetente': {'valor': 1101}}) == 1101
    assert mapa.local_de_coleta({}) is None


def test_trecho_do_candidato_ate_a_coleta(monkeypatch):
    import tempfile
    import app as modulo
    from werkzeug.security import generate_password_hash
    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db')))
    pedidos = []
    monkeypatch.setattr(mapa, 'rota_por_estrada', lambda pontos, url: pedidos.append(pontos) or {'linha': pontos, 'km': 110, 'pernas': [110]})
    modulo.DB.salvar_usuario('ANA', 'Ana', generate_password_hash('segredo123'))
    c = modulo.app.test_client()
    assert c.get('/api/mapa/trecho?de=-23.1,-46.9&para=-23.5,-46.7').status_code == 401
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    r = c.get('/api/mapa/trecho?de=-23.1,-46.9&para=-23.5,-46.7').get_json()
    assert r['rota']['km'] == 110 and r['rota']['minutos'] == 120  # 110 km a 55 km/h, o passo do ranking
    assert pedidos == [[(-23.1, -46.9), (-23.5, -46.7)]]
    c.get('/api/mapa/trecho?de=-23.1,-46.9&para=-23.5,-46.7')
    assert len(pedidos) == 1  # o mesmo trecho não vai de novo ao OSRM
    for ruim in ('de=-23.1&para=-23.5,-46.7', 'de=abc,1&para=-23.5,-46.7', 'de=48.8,2.3&para=-23.5,-46.7', 'de=nan,nan&para=-23.5,-46.7'):
        assert c.get(f'/api/mapa/trecho?{ruim}').status_code == 400
    monkeypatch.setattr(mapa, 'rota_por_estrada', lambda pontos, url: None)
    assert c.get('/api/mapa/trecho?de=-22.0,-47.0&para=-23.5,-46.7').get_json() == {'rota': None, 'aproximada': 'sem_resposta'}


def test_coletas_sem_coordenada_vem_na_lista(monkeypatch):
    # carga com o local sem latitude/longitude no ERP: vem na lista (sem ponto) para o painel mostrar
    import tempfile
    import app as modulo
    from werkzeug.security import generate_password_hash
    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db')))
    modulo.DB.salvar_usuario('ANA', 'Ana', generate_password_hash('segredo123'))

    cargas = [{'id': i, 'proposta': {'cod_remetente': {'valor': 100 + i}}} for i in (1, 2, 3, 4, 5)]
    linhas = [_linha_veiculos(1), _linha_veiculos(2, etapa='pc'), _linha_veiculos(3, etapa='pv'),
              _linha_veiculos(4, cod_frota='9999'), _linha_veiculos(5, placa='ABC1D23')]
    # quem pôs a placa: o último registro da carga (Beto escolheu outra antes; Caio mexeu em outra carga)
    modulo.DB.auditar('BETO', 'veiculo', 1, 5, {'placa': 'XYZ9W99'})
    modulo.DB.auditar('ANA', 'veiculo', 1, 5, {'placa': 'ABC1D23'})
    modulo.DB.auditar('CAIO', 'veiculo', 1, 6, {'placa': 'ABC1D23'})
    monkeypatch.setattr(modulo, '_linhas_veiculos', lambda periodo, pedida=None: (cargas, linhas, True))
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: type('C', (), {'close': lambda self: None})())
    monkeypatch.setattr(sg, 'PICKUPS', {9999})
    monkeypatch.setattr(mapa, 'coordenadas_clientes', lambda conn, codigos: {
        101: {'nome': 'Delta', 'ponto': (-23.1, -46.9)}, 102: {'nome': 'SEM PONTO', 'ponto': None}})
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    r = c.get('/api/mapa/coletas').get_json()
    assert r['sem_local'] == 2  # a 2 (cliente sem ponto) e a 5 (cliente fora do cadastro)
    por_id = {x['id']: x for x in r['coletas']}
    assert set(por_id) == {1, 2, 5}  # a com PV e a de pickup ficam de fora
    assert (por_id[1]['lat'], por_id[1]['lon'], por_id[1]['local']) == (-23.1, -46.9, 'Delta')
    assert (por_id[2]['lat'], por_id[2]['lon'], por_id[2]['local']) == (None, None, 'SEM PONTO')
    # o próximo passo vai junto (o mesmo "Cadastrar PC / Gerar PV" do Encaixe) e, com placa, quem pôs
    assert por_id[1]['acao'] == 'cadastrar' and por_id[1]['mensagem_id'] == 1 and por_id[1]['placa_por'] is None
    assert por_id[5]['placa'] == 'ABC1D23' and por_id[5]['motorista'] == 'JOAO' and por_id[5]['placa_por']['nome'] == 'Ana'


def _pendente(i, ref, coleta='2026-11-25', msg=1, recebido='2026-11-24T09:00:00', cod_tomador=1101):
    return {'id': i, 'mensagem_id': msg, 'status': 'pendente', 'recebido_em': recebido,
            'proposta': {'cod_tomador': {'valor': cod_tomador}, 'cod_remetente': {'valor': cod_tomador}, 'coleta_data': coleta,
                         'ref_cliente': ref, 'itens': [{'ref_pedido': ref}]}}


def _pc(codigo, ref_pedido, incluido_em='2026-11-24', coleta_em='2026-11-25', cod_tomador=1101, pv=900):
    return {'CODIGO': codigo, 'COD_TOMADOR': cod_tomador, 'REF_PEDIDO': ref_pedido, 'INCLUIDO_EM': incluido_em, 'COLETA_EM': coleta_em, 'PV': pv}


def test_carga_ja_cadastrada_direto_no_erp():
    import programacao
    cargas = [_pendente(1, 'OT 5460998'), _pendente(2, '777'), _pendente(3, '5434439', cod_tomador=99)]
    pcs = [_pc(10, '5460998'), _pc(11, '5434439')]  # a 11 é de outro tomador
    achadas = programacao.ja_no_erp(cargas, pcs)
    assert list(achadas) == [1] and achadas[1]['codigo'] == 10 and achadas[1]['pv'] == 900
    # "OT1/OT2" no REF_PEDIDO da PC também vale; PC antiga (referência reaproveitada) não
    assert programacao.ja_no_erp([_pendente(1, '5460998')], [_pc(10, '5460997/5460998')])
    assert not programacao.ja_no_erp([_pendente(1, '5460998')], [_pc(10, '5460998', incluido_em='2026-11-10', coleta_em='2026-11-11')])
    # feita antes do e-mail, com a mesma data de coleta: é esta carga (o cliente mandou a planilha de novo)
    assert programacao.ja_no_erp([_pendente(1, '5460998')], [_pc(10, '5460998', incluido_em='2026-11-15')])
    assert not programacao.ja_no_erp([_pendente(1, '5460998')], [_pc(10, '5460998', incluido_em='2026-11-15', coleta_em='2026-11-20')])


def test_mesma_referencia_em_varias_coletas_do_email():
    import programacao
    # Delta: a mesma solicitação nas 3 coletas da planilha; só 2 PCs no ERP -> só 2 saem, a de mesma data primeiro
    cargas = [_pendente(1, '5434289', coleta='2026-11-25'), _pendente(2, '5434289', coleta='2026-11-26'),
              _pendente(3, '5434289', coleta='2026-11-27')]
    achadas = programacao.ja_no_erp(cargas, [_pc(10, '5434289', coleta_em='2026-11-26'), _pc(11, '5434289', coleta_em='2026-11-27')])
    assert {k: v['codigo'] for k, v in achadas.items()} == {2: 10, 3: 11}
    # a PC que saiu de uma carga irmã (cadastrada por aqui) não conta; a de outro e-mail (reenvio) conta
    assert not programacao.ja_no_erp([_pendente(2, '5434289')], [_pc(10, '5434289')], ligadas={10: 1})
    assert programacao.ja_no_erp([_pendente(2, '5434289', msg=2)], [_pc(10, '5434289')], ligadas={10: 1})


def test_coletas_tiram_as_ja_cadastradas_no_erp(monkeypatch):
    import tempfile
    import app as modulo
    import depara
    from werkzeug.security import generate_password_hash
    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db')))
    modulo.DB.salvar_usuario('ANA', 'Ana', generate_password_hash('segredo123'))
    cargas = [_pendente(1, '5460998'), _pendente(2, '777')]
    linhas = [_linha_veiculos(1), _linha_veiculos(2)]
    pedidos = []
    monkeypatch.setattr(modulo, '_linhas_veiculos', lambda periodo, pedida=None: (cargas, linhas, True))
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: type('C', (), {'close': lambda self: None})())
    monkeypatch.setattr(depara, 'pcs_desde', lambda conn, cod_tomadores, desde: pedidos.append((sorted(cod_tomadores), desde)) or [_pc(10, '5460998')])
    monkeypatch.setattr(mapa, 'coordenadas_clientes', lambda conn, codigos: {})
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    r = c.get('/api/mapa/coletas?dias=300').get_json()
    assert [x['id'] for x in r['coletas']] == [2] and r['ja_no_erp'] == 1
    assert pedidos[0][1] == '2026-11-09'  # 15 dias antes do e-mail mais antigo, numa consulta só


def _linha_veiculos(i, etapa='pendente', placa=None, cod_frota=None, data='2026-11-25'):
    """Linha da tela Veículos (tela.linha_veiculo), só com o que o mapa usa."""
    return {'id': i, 'mensagem_id': 1, 'ref': f'REF{i}', 'etapa': etapa, 'cod_frota': cod_frota, 'cliente': f'Cliente {i}',
            'destino': 'Destino', 'cidade': 'Cidade', 'peso': '10 t', 'pedido': 'TRUCK',
            'coleta': {'data': data, 'hora': '08:00', 'texto': '25/11 08:00'}, 'pc': None,
            'veiculo': {'placa': placa, 'motorista': 'JOAO' if placa else None},
            'acao': 'cadastrar', 'acao_texto': 'Só a PC', 'erros': [], 'avisos': []}


def test_contato_do_motorista():
    assert mapa.contato('5519991234567', True) == {'texto': '(19) 99123-4567', 'tel': '5519991234567', 'whatsapp': True}
    assert mapa.contato('551932345678', False) == {'texto': '(19) 3234-5678', 'tel': '551932345678', 'whatsapp': False}  # fixo liga
    assert mapa.contato('5519991234567', False)['whatsapp'] is False   # número que o bot não aceita: só "Ligar"
    assert mapa.contato(None, False) is None and mapa.contato('5512', False) is None and mapa.contato('99123456', True) is None


def test_frota_no_mapa_traz_contato_e_proximas_pvs():
    agendada = _pv(2, status='02 AGENDADA', coleta=AGORA + timedelta(hours=20), entrega=AGORA + timedelta(hours=30))
    v = mapa.frota_no_mapa([_veiculo(telefone='5519991234567', celular_ok=True)], {'ABC1D23': [_pv(), agendada]}, JANELAS, AGORA)[0]
    assert v['pv']['codigo'] == 1 and [p['codigo'] for p in v['proximas']] == [2]
    assert v['contato']['texto'] == '(19) 99123-4567' and v['contato']['whatsapp']
    assert mapa.frota_no_mapa([_veiculo()], {}, JANELAS, AGORA)[0]['contato'] is None  # sem telefone: sem botões


def _app_com_login(monkeypatch):
    import tempfile
    import app as modulo
    from werkzeug.security import generate_password_hash
    from armazenamento import Armazenamento
    monkeypatch.setattr(modulo, 'DB', Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db')))
    modulo.DB.salvar_usuario('ANA', 'Ana', generate_password_hash('segredo123'))
    c = modulo.app.test_client()
    c.post('/login', data={'login': 'ANA', 'senha': 'segredo123'})
    return modulo, c


def test_acesso_ao_mapa_vai_para_a_auditoria_uma_vez_por_dia(monkeypatch):
    modulo, c = _app_com_login(monkeypatch)
    assert c.get('/mapa').status_code == 200
    c.get('/mapa')
    c.get('/mapa?tv=1')
    with modulo.DB.conexao() as db:
        linhas = db.execute("SELECT usuario, detalhe FROM auditoria WHERE acao = 'abriu_mapa'").fetchall()
    assert [(l['usuario'], l['detalhe']) for l in linhas] == [('ANA', '{"tv": false}')]


def test_posicao_no_ranking_para_no_limite():
    import app as modulo
    from test_sugestao import _carga, _hist
    perto = _veiculo('PERTO01', posicao=(-22.76, -47.11))   # quase em cima da coleta
    longe = _veiculo('LONGE01', posicao=(-23.54, -46.31))
    frota = [longe, perto] + [_veiculo(f'OUT{i:04d}', posicao=(-22.76, -47.11)) for i in range(3)]
    k, pos = modulo.posicao_no_ranking(_carga(), perto, frota, {}, _hist(), JANELAS, AGORA)
    assert k['placa'] == 'PERTO01' and pos == 4      # empata em nota e km com os OUT: a placa desempata
    k, pos = modulo.posicao_no_ranking(_carga(), longe, frota, {}, _hist(), JANELAS, AGORA)
    assert pos == 5
    assert modulo.posicao_no_ranking(_carga(), longe, frota, {}, _hist(), JANELAS, AGORA, limite=4) == (None, None)
    bloqueado = _veiculo('BLOQ001', cnh_vence=AGORA - timedelta(days=3))
    assert modulo.posicao_no_ranking(_carga(), bloqueado, frota, {}, _hist(), JANELAS, AGORA) == (None, None)
    # a mesma posição que o ranking inteiro daria
    r = sg.ranquear(_carga(), frota, {}, _hist(), JANELAS, AGORA)
    assert [c['placa'] for c in r['candidatos']].index('LONGE01') + 1 == 5


def test_procurar_carga_para_o_veiculo(monkeypatch):
    import app as modulo
    from test_sugestao import _carga
    modulo, c = _app_com_login(monkeypatch)
    hoje = datetime.now().date()
    agora = datetime.now()
    # a rota usa o relógio real: as validades (CNH, checklist, MOPP) também, senão o fixo do _veiculo vence com o tempo
    em_dia = {'posicao_em': agora, 'cnh_vence': agora + timedelta(days=400), 'checklist_vence': agora + timedelta(days=60),
              'mopp_vence': agora + timedelta(days=400)}
    frota = [_veiculo('PERTO01', posicao=(-22.76, -47.11), **em_dia), _veiculo('LONGE01', posicao=(-23.54, -46.31), **em_dia),
             _veiculo('TERC001', terceiro=True, posicao=(-22.76, -47.11), **em_dia)]
    monkeypatch.setattr(modulo, '_leituras_da_frota', lambda chaves=None: {
        'frota': (frota, agora), 'pvs': ({}, agora), 'historico': ({}, agora), 'janelas': (JANELAS, agora)})
    linhas = [_linha_veiculos(1, data=hoje.isoformat()), _linha_veiculos(2, data=(hoje + timedelta(days=5)).isoformat()),
              _linha_veiculos(3, placa='XYZ9W99', data=hoje.isoformat()), _linha_veiculos(4, data=(hoje - timedelta(days=2)).isoformat()),
              _linha_veiculos(5, data='')]
    cargas = [{'id': i, 'proposta': {}} for i in range(1, 6)]
    monkeypatch.setattr(modulo, '_linhas_veiculos', lambda periodo: (cargas, linhas, True))
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: type('C', (), {'close': lambda self: None})())
    monkeypatch.setattr(modulo, '_info_da_carga', lambda conn, carga: _carga(coleta=agora + timedelta(hours=18)))
    r = c.get('/api/mapa/veiculo/longe01/cargas?coleta_dias=3').get_json()
    # período de 3 dias: a de hoje e a sem data; a com placa, a vencida e a de daqui a 5 dias ficam fora
    assert r['avaliadas'] == 2 and [x['id'] for x in r['cargas']] == [1, 5]
    assert all(x['posicao'] == 2 for x in r['cargas'])   # o terceiro não conta sem "Terceiros"
    assert r['cargas'][0]['cliente'] == 'Cliente 1' and 'ms' in r
    r = c.get('/api/mapa/veiculo/LONGE01/cargas?coleta_dias=7&vencidas=1&terceiros=1').get_json()
    assert r['avaliadas'] == 4 and {x['posicao'] for x in r['cargas']} == {3}
    assert c.get('/api/mapa/veiculo/NAOEXI1/cargas').status_code == 404


def test_frota_da_tv_vem_sem_celular(monkeypatch):
    modulo, c = _app_com_login(monkeypatch)
    agora = datetime.now()
    frota = [_veiculo(telefone='5519991234567', celular_ok=True, posicao_em=agora)]
    monkeypatch.setattr(modulo, '_leituras_da_frota', lambda chaves=None: {
        'frota': (frota, agora), 'pvs': ({}, agora), 'janelas': (JANELAS, agora)})
    assert c.get('/api/mapa/frota').get_json()['veiculos'][0]['contato']['tel'] == '5519991234567'
    assert c.get('/api/mapa/frota?tv=1').get_json()['veiculos'][0]['contato'] is None


def test_coletas_trazem_a_carga_do_link_mesmo_fora_do_periodo(monkeypatch):
    # /mapa?dias=5#carga-N: o mapa pede /api/mapa/coletas?carga=N e a carga vem mesmo com o e-mail de antes do período
    modulo, c = _app_com_login(monkeypatch)
    pedidas = []

    def linhas_veiculos(periodo, pedida=None):
        pedidas.append((periodo['dias'], pedida))
        return [{'id': 7, 'proposta': {}}], [_linha_veiculos(7)], True
    monkeypatch.setattr(modulo, '_linhas_veiculos', linhas_veiculos)
    monkeypatch.setattr(modulo, 'conectar_erp', lambda: type('C', (), {'close': lambda self: None})())
    monkeypatch.setattr(mapa, 'coordenadas_clientes', lambda conn, codigos: {})
    assert [x['id'] for x in c.get('/api/mapa/coletas?dias=5&carga=7').get_json()['coletas']] == [7]
    c.get('/api/mapa/coletas?dias=5')
    c.get('/api/mapa/coletas?dias=5&carga=7,8,x,-3,1234567890')  # #cargas-7,8 de um e-mail; o resto não é id
    assert pedidas == [(5, [7]), (5, []), (5, [7, 8])]


def test_cargas_do_email_vem_mesmo_fora_do_periodo(monkeypatch):
    # "Ver no mapa (2)" de um e-mail antigo achado na busca da fila: as duas cargas pendentes vêm pelo ?carga=N,M
    modulo, _ = _app_com_login(monkeypatch)
    with modulo.DB.conexao() as db:
        mid = db.execute("INSERT INTO mensagens (message_id, origem, assunto, recebido_em, status, criado_em, atualizado_em) "
                         "VALUES ('a@b', 'gmail', 'Antigo', '2026-01-05T08:00:00', 'processada', '2026-01-05', '2026-01-05')").lastrowid
    modulo.DB.substituir_cargas(mid, [({}, {}), ({}, {})])
    ids = [p['_carga_id'] for p in modulo.DB.propostas_pendentes()[mid]]
    assert modulo.DB.cargas_veiculos('2026-11-20', '2026-11-25') == []
    assert [c['id'] for c in modulo.DB.cargas_veiculos('2026-11-20', '2026-11-25', carga_id=ids[0])] == ids[:1]
    assert [c['id'] for c in modulo.DB.cargas_veiculos('2026-11-20', '2026-11-25', carga_id=ids)] == ids


def test_linha_da_fila_leva_as_cargas_do_mapa(monkeypatch):
    # "Ver no mapa" na fila de e-mails: as cargas pendentes do e-mail, fora as de pickup (que o mapa não mostra)
    modulo, _ = _app_com_login(monkeypatch)
    monkeypatch.setattr(sg, 'PICKUPS', {20})
    monkeypatch.setattr(modulo.tela, 'situacao', lambda carga: 'pronta')  # a proposta de teste não tem os campos
    with modulo.DB.conexao() as db:
        mid = db.execute("INSERT INTO mensagens (message_id, origem, assunto, recebido_em, status, criado_em, atualizado_em) "
                         "VALUES ('x@y', 'gmail', 'Programação', '2026-11-25T08:00:00', 'processada', '2026-11-25', '2026-11-25')").lastrowid
    modulo.DB.substituir_cargas(mid, [({}, {'cod_frota': {'valor': 5}}), ({}, {'cod_frota': {'valor': 20}}), ({}, {})])
    pendentes = modulo.DB.propostas_pendentes()
    ids = [p['_carga_id'] for p in pendentes[mid]]
    assert len(ids) == 3 and ids == sorted(ids)
    m = {'id': mid, 'status': 'processada', 'recebido_em': '2026-11-25T08:00:00', 'assunto': 'Programação', 'remetente_id': None,
         'remetente_nome': 'Cliente', 'remetente': 'c@x', 'pcs': [], 'cadastradas': 0, 'descartadas': 0, 'motivo': None}
    assert modulo._linha_fila(m, pendentes)['mapa'] == [ids[0], ids[2]]  # a de pickup (COD_FROTA 20) fica de fora
    assert modulo._linha_fila(m, {})['mapa'] == []
