"""TERMINAL_COLETA/TERMINAL_ENTREGA, tambor ÷ 4, referência com prefixo (OT/OM/CC) e PV da PC repetida."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import depara  # noqa: E402
import programacao  # noqa: E402
import tela  # noqa: E402
from extratores.modelo import limpar_ref  # noqa: E402
from test_fluxo import ConexaoFalsa, ResolvedorFalso, _proposta, _sug  # noqa: E402


@pytest.mark.parametrize('ref, esperado', [
    ('OT 5460998', '5460998'), ('OM 24497351', 'OM24497351'), ('CC 7592-7118', 'CC7592-7118'),
    ('4121961551', '4121961551'), (None, None),
])
def test_limpar_ref_no_formato_do_operacional(ref, esperado):
    assert limpar_ref(ref) == esperado


def test_variantes_da_referencia_acham_a_pc_digitada_sem_prefixo():
    assert depara.variantes_ref('OT 5460998') == ['OT 5460998', 'OT5460998', '5460998']
    assert depara.variantes_ref('4121961551') == ['4121961551']


def test_ref_repetida_procura_todas_as_variantes_e_traz_a_pv(monkeypatch):
    chamadas = []
    resolvedor = depara.Resolvedor(conn=None)
    monkeypatch.setattr(resolvedor, '_linhas', lambda sql, *p: chamadas.append((sql, p)) or [])
    resolvedor.ja_cadastrada(1302, 'OT 5460998')
    sql, params = chamadas[-1]
    assert 'PROGRAMACAO_VEICULO' in sql and 'PV' in sql
    assert {'OT 5460998', 'OT5460998', '5460998'} <= set(params)


@pytest.mark.parametrize('quantidade, especie, esperado', [
    (32, 'TAMBOR', 8), (13, 'TAMBOR', 4), (12, 'IBC', 12), (None, 'TAMBOR', None),
])
def test_tambor_vai_em_pallet_de_4(quantidade, especie, esperado):
    assert programacao.volumes(quantidade, especie)[0] == esperado


def test_tambor_com_divisor_do_remetente():
    assert programacao.volumes(40, 'TAMBOR', {'tambores_por_volume': 1}) == (40, None)


def test_local_de_entrega_antigo_sai_da_observacao():
    assert programacao.terminal_de_entrega({'observacao': 'ENTREGA EM CHELONIA LTDA (COLOMBO)'}) == ('CHELONIA LTDA', 'COLOMBO', None)
    assert programacao.terminal_de_entrega({'observacao': 'Coleta no primeiro horário'}) == (None, None, 'Coleta no primeiro horário')


def _cli(cod, razao_social, nome_curto, cidade, n=None, cod_municipio=1):
    c = {'COD': cod, 'COD_CLIENTE': cod, 'RAZAO_SOCIAL': razao_social, 'NOME_CURTO': nome_curto, 'COD_MUNICIPIO': cod_municipio, 'CIDADE': cidade, 'ESTADO': 'SP'}
    return {**c, 'N': n} if n is not None else c


class _ResolvedorTerminais(depara.Resolvedor):
    """Histórico de terminais e fornecedores de um cliente (tomador), sem banco."""
    CLIENTES = {1301: _cli(1301, 'GAMA QUIMICOS DO BRASIL S.A.', 'GAMA', 'ATIBAIA'),
                1101: _cli(1101, 'ALFA QUIMICA S.A.', 'ALFA JACAREI', 'JACAREI')}
    TERMINAIS = [_cli(3301, 'KAPPA ARMAZENS GERAIS LTDA', 'KAPPA', 'JACAREI', 104, 6869),
                 _cli(3101, 'OPL LOGISTICA LTDA', 'OPL', 'CAMPINAS', 7, 3379)]
    FORNECEDORES = []

    def __init__(self):
        super().__init__(conn=None)

    def _historico_terminais(self, cod_tomador, coluna):
        return self.TERMINAIS

    def _historico_remetentes(self, cod_tomador):
        return self.FORNECEDORES

    def cliente(self, codigo):
        return self.CLIENTES.get(int(codigo)) or _cli(int(codigo), f'CLIENTE {codigo}', '', 'SAO PAULO')

    def _linhas(self, sql, *params):  # cadastro geral: nada
        return []


class _ResolvedorAlfa(_ResolvedorTerminais):
    """Alfa Jacareí: a OMEGA entrou uma vez como terminal (PC 114412, errada) e é fornecedor 10 vezes."""
    TERMINAIS = [_cli(3101, 'OPL LOGISTICA LTDA', 'OPL', 'CAMPINAS', 525, 3379),
                 _cli(2201, 'OMEGA EQUIPAMENTOS E SOLUCOES S/A', 'OMEGA', 'CAMPINAS', 1, 3379)]
    FORNECEDORES = [_cli(2101, 'ZETA LEME  ENGENHARIA DE VALVULAS  E EQUIPAMENTOS LTDA', 'ZETA', 'LEME', 34),
                    _cli(2201, 'OMEGA EQUIPAMENTOS E SOLUCOES S/A', 'OMEGA', 'CAMPINAS', 10, 3379)]


GAMA = {'valor': 1301, 'rotulo': '1301 · GAMA', 'confianca': 'alta', 'origem': 'cidade da coleta', 'candidatos': []}
ALFA = {'valor': 1101, 'rotulo': '1101 · ALFA', 'confianca': 'media', 'origem': 'padrão do cliente', 'candidatos': []}


def _coleta(r, nome, cidade, tomador=GAMA, cfg=None):
    return r.local_de_coleta(tomador, cfg if cfg is not None else {'nome': 'Gama'}, {'coleta_nome': nome, 'coleta_cidade': cidade})


def test_terminal_de_coleta_pelo_historico_e_unidade_propria():
    r = _ResolvedorTerminais()
    rem, kappa = _coleta(r, 'Armazém Kappa', 'Jacareí')
    assert kappa['valor'] == 3301 and kappa['confianca'] == 'alta' and rem['valor'] == 1301
    for nome, cidade in (('GAMA QUIMICOS DO BRASIL S.A.', 'ATIBAIA'), ('Gama Atibaia', 'Atibaia'),
                         ('Unidade Fabril 2', 'ATIBAIA')):  # o próprio cliente (pelo nome ou pela cidade)
        rem, ter = _coleta(r, nome, cidade)
        assert rem['valor'] == 1301 and ter['valor'] is None and not ter.get('pendente')
    _, mesma_cidade = _coleta(r, 'Campinas TranspX (7001)', 'CAMPINAS')
    assert mesma_cidade['valor'] == 3101 and mesma_cidade['confianca'] == 'alta'  # TranspX = OPL (regra)
    rem, desconhecido = _coleta(r, 'Sigmalog Rua das Flores, 100', 'Embu')  # nome de operador logístico
    assert rem['valor'] == 1301 and desconhecido['valor'] is None and desconhecido['pendente']


def test_coleta_no_fornecedor_vai_no_remetente_e_nao_no_terminal():
    """PC 114435: Zeta Leme -> Alfa Jacareí saiu com remetente Alfa e terminal OMEGA (por "EQUIPAMENTOS")."""
    r = _ResolvedorAlfa()
    rem, ter = _coleta(r, 'ZETA LEME ENGENHARIA DE VALVULAS EQUIPAMENTOS LTDA', 'LEME', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] == 2101 and rem['confianca'] == 'alta' and ter['valor'] is None
    rem, ter = _coleta(r, 'OMEGA Equipamentos e Soluções', 'Campinas', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] == 2201 and ter['valor'] is None  # 10x fornecedor, 1x terminal: vale o fornecedor
    rem, ter = _coleta(r, 'OPL Logística', 'Campinas', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] == 1101 and ter['valor'] == 3101


def test_fornecedor_novo_pede_o_remetente():
    rem, ter = _coleta(_ResolvedorAlfa(), 'CORREIAS TAURUS', 'Louveira', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] is None and ter['valor'] is None
    assert '(o próprio cliente' in rem['candidatos'][-1]['rotulo']  # se for terminal, um clique volta para o cliente


def test_local_de_coleta_aprendido():
    r = _ResolvedorAlfa()
    r.aprendido = lambda tipo, cod_tomador, chave: {'remetente': '13152', 'terminal_coleta': ''}[tipo] if chave.startswith('CORREIAS') else None
    rem, ter = _coleta(r, 'Correias Taurus', 'Louveira', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] == 13152 and rem['origem'] == 'já confirmado antes' and ter['valor'] is None


def test_terminal_aprendido_vale_ate_para_sem_terminal():
    r = _ResolvedorTerminais()
    r.aprendido = lambda tipo, cod_tomador, chave: {'remetente': '1301', 'terminal_coleta': ''}[tipo] if chave.startswith('SIGMALOG') else None
    rem, ter = _coleta(r, 'Sigmalog Rua das Flores, 100', 'Embu')
    assert rem['valor'] == 1301 and not ter.get('pendente')


def test_terminal_aprendido_antes_da_separacao_nao_vale_sozinho():
    """PC 114412 ensinou "OMEGA" = terminal (sem remetente aprendido): agora a OMEGA é fornecedor."""
    r = _ResolvedorAlfa()
    r.aprendido = lambda tipo, cod_tomador, chave: '2201' if tipo == 'terminal_coleta' else None
    rem, ter = _coleta(r, 'OMEGA Equipamentos e Soluções', 'Campinas', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] == 2201 and ter['valor'] is None


def test_transferencia_entre_unidades_nao_troca_o_tomador():
    r = _ResolvedorAlfa()
    cfg = {'nome': 'Alfa Química', 'cod_remetentes': [1101, 1102]}
    santo_andre = {**ALFA, 'valor': 1102}
    carga = {'coleta_nome': 'Alfa Santo André'}
    assert r.tomador_que_recebe(santo_andre, cfg, carga, 1101)['valor'] == 1102
    assert r.tomador_que_recebe(santo_andre, cfg, carga, 1101, 1102)['valor'] == 1102
    assert r.tomador_que_recebe(santo_andre, cfg, {'coleta_nome': 'ZETA'}, 1101)['valor'] == 1101
    assert r.tomador_que_recebe({**santo_andre, 'confianca': 'alta'}, cfg, carga, 1101, 2101)['valor'] == 1101


def test_remetente_vazio_nao_e_igual_ao_tomador_vazio():
    vazio = depara.vazio()
    assert not programacao.remetente_e_o_tomador({'cod_tomador': vazio, 'cod_remetente': dict(vazio), 'itens': []})


def test_terminal_pendente_pede_conferencia_e_confirmar_resolve():
    proposta = _proposta(terminal_coleta={**depara.vazio('"Sigmalog" não achado'), 'pendente': True}, terminal_entrega=depara.vazio())
    assert 'Terminal de coleta' in programacao.a_conferir(proposta)
    assert tela.situacao({'status': 'pendente', 'proposta': proposta}) == 'conferir'
    assert programacao.confirmar(proposta, ['terminal_coleta']) == ['terminal_coleta']
    assert 'Terminal de coleta' not in programacao.a_conferir(proposta)


def test_terminais_vao_na_programacao_carga_e_em_cada_item():
    proposta = _proposta(terminal_coleta=_sug(3301), terminal_entrega=_sug(12116))
    prc, iprs = programacao.linhas_para_gravar(proposta, ResolvedorFalso(), 'joana')
    assert (prc['TERMINAL_COLETA'], prc['TERMINAL_ENTREGA']) == (3301, 12116)
    assert all((i['TERMINAL_COLETA'], i['TERMINAL_ENTREGA']) == (3301, 12116) for i in iprs)
    sem = programacao.linhas_para_gravar(_proposta(), ResolvedorFalso(), 'joana')[0]
    assert sem['TERMINAL_COLETA'] is None and sem['TERMINAL_ENTREGA'] is None


def test_pc_repetida_mostra_a_pv():
    d = tela._registro_pc({'CODIGO': 114286, 'INCLUIDO_POR': 'JOANA', 'INCLUIDO_EM': '2026-10-06 13:16', 'PV': 111223, 'PLACA_PV': 'TSC5F22'})
    assert (d['pv'], d['placa_pv']) == (111223, 'TSC5F22')


def _ot(ref, destino, hora, peso, produto, veiculo='CARRETA', data='2026-10-07'):
    from extratores.modelo import nova_carga, novo_item
    return nova_carga(ref_cliente=ref, coleta_data=data, coleta_hora=hora, tipo_veiculo=veiculo, coleta_nome='Jacarei UPX Seca',
                      itens=[novo_item(destinatario_nome=destino, destinatario_cidade='LOUVEIRA', material_descricao=produto,
                                       peso_kg=peso, ref_cliente=ref)],
                      trecho={'inicio': len(ref) * 10, 'fim': len(ref) * 10 + 50})


def test_mesmo_destinatario_e_horario_vira_uma_pc_com_dois_produtos():
    import processamento
    cargas = [_ot('5434439', 'OMICRON DO BRASIL LTDA', '15:30', 11760, 'OMISIL 38A'),
              _ot('5434460', 'OMICRON DO BRASIL LTDA', '15:30', 2400, 'OMISIL 333'),
              _ot('5434461', 'PHI ESSENCIAS', '11:30', 7840, 'OMISIL 38AB')]
    saida, juntadas = processamento.agrupar_mesmo_veiculo(cargas)
    assert len(saida) == 2 and juntadas == ['5434439/5434460']
    omicron = saida[0]
    assert [i['material_descricao'] for i in omicron['itens']] == ['OMISIL 38A', 'OMISIL 333']
    assert omicron['ref_cliente'] == '5434439/5434460' and all(i['ref_cliente'] == '5434439/5434460' for i in omicron['itens'])
    assert saida[1]['ref_cliente'] == '5434461' and len(saida[1]['itens']) == 1


@pytest.mark.parametrize('segunda', [
    _ot('2', 'OMICRON DO BRASIL LTDA', '16:00', 2400, 'B'),               # outro horário
    _ot('2', 'OMICRON DO BRASIL LTDA', '15:30', 2400, 'B', data='2026-10-08'),  # outro dia
    _ot('2', 'OUTRO CLIENTE', '15:30', 2400, 'B'),                       # outro destinatário
    _ot('2', 'OMICRON DO BRASIL LTDA', '15:30', 25000, 'B'),              # não cabe num veículo
    _ot('2', 'OMICRON DO BRASIL LTDA', '15:30', 2400, 'B', veiculo='TRUCK'),  # outro veículo
])
def test_nao_junta_veiculos_diferentes(segunda):
    import processamento
    saida, juntadas = processamento.agrupar_mesmo_veiculo([_ot('1', 'OMICRON DO BRASIL LTDA', '15:30', 11760, 'A'), segunda])
    assert len(saida) == 2 and juntadas == []


def test_pc_com_varias_ots_checa_cada_ot(monkeypatch):
    vistas = []

    class R(ResolvedorFalso):
        def ja_cadastrada(self, cod_remetente, ref):
            vistas.append(ref)
            return []
    programacao.verificar_duplicadas(_proposta(ref_cliente='5434439/5434460'), R())
    assert {'5434439/5434460', '5434439', '5434460'} <= set(vistas)


def test_coleta_no_fornecedor_grava_o_cliente_no_tomador():
    proposta = _proposta(cod_tomador=_sug(1101), cod_remetente=_sug(2101), cod_linha=_sug('lemjac'))
    prc, _ = programacao.linhas_para_gravar(proposta, ResolvedorFalso(), 'joana')
    assert (prc['COD_REMETENTE'], prc['COD_TOMADOR'], prc['MUN_TOMADOR']) == (2101, 1101, 6869) and prc['MUN_REMETENTE'] == 2940
    antiga = _proposta()  # proposta de antes do tomador: o tomador é o remetente
    assert programacao.linhas_para_gravar(antiga, ResolvedorFalso(), 'joana')[0]['COD_TOMADOR'] == 1101


class _ResolvedorLinha(depara.Resolvedor):
    def __init__(self):
        super().__init__(conn=None)
        self.consultas = []

    def cliente(self, codigo):
        return {'COD_CLIENTE': codigo, 'COD_MUNICIPIO': {2101: 300, 1101: 6869}.get(int(codigo), 1)}

    def dados_linha(self, cod_linha):
        return None

    def _linhas(self, sql, *params):
        self.consultas.append(sql)
        if 'AS PONTO' in sql:
            return [{'PONTO': 'LEM ' if 'MUN_REMETENTE' in sql else 'JAC', 'N': 9}]
        if 'PONTO_INICIO = ? AND PONTO_FIM = ?' in sql:
            assert params[1:] == ('LEM ', 'JAC')
            return [{'COD_LINHA': 'LEMJAC', 'PONTO_INICIO': 'LEM', 'PONTO_FIM': 'JAC', 'COD_REGIAO': 7, 'DISTANCIA_KM': 70, 'SITUACAO': 'A'}]
        return []


def test_fornecedor_sem_historico_usa_a_linha_entre_as_cidades():
    linha = _ResolvedorLinha().linha(2101, 1101, None, 1101)
    assert linha['valor'] == 'LEMJAC' and linha['confianca'] == 'media' and 'LEM → JAC' in linha['origem']


def test_linha_aprendida_do_fornecedor_nao_mistura_com_a_do_cliente():
    assert depara.Resolvedor.chave_linha(1101, 1101, 1101) == (1101, '1101')
    assert depara.Resolvedor.chave_linha(2101, 1101, 1101) == (1101, '2101>1101')


class _ResolvedorMontar(_ResolvedorAlfa):
    """montar() inteiro para a compra da Alfa na Zeta: o e-mail não diz a unidade (tomador 'media')."""
    def tomador(self, cfg, carga):
        return {**ALFA, 'valor': 1102, 'rotulo': '1102 · ALFA (outra unidade)'}

    def destinatario(self, cod_tomador, item):
        return {'valor': 1101, 'rotulo': '1101 · ALFA', 'confianca': 'alta', 'origem': 'histórico', 'candidatos': []}

    def produto(self, cod_tomador, item, generico=None):
        return {'valor': 17709, 'rotulo': '17709', 'confianca': 'alta', 'origem': 'histórico', 'candidatos': []}

    def linha(self, cod_remetente, cod_destinatario, cidade_entrega=None, cod_tomador=None, terminal_coleta=None):
        self.pedida = (cod_remetente, cod_destinatario, cod_tomador)
        return {'valor': 'LEMJAC', 'rotulo': 'LEMJAC', 'confianca': 'alta', 'origem': 'histórico', 'candidatos': []}

    def ja_cadastrada(self, cod_tomador, ref):
        self.ref_no = cod_tomador
        return []

    def parecidas(self, cod_tomador, cod_destinatario, peso, dias=10):
        return []


def test_montar_compra_no_fornecedor():
    r = _ResolvedorMontar()
    carga = {'coleta_nome': 'ZETA LEME ENGENHARIA DE VALVULAS EQUIPAMENTOS LTDA', 'coleta_cidade': 'LEME',
             'itens': [{'destinatario_nome': 'ALFA QUIMICA S.A.', 'peso_kg': 12.5, 'ref_cliente': '4505273078'}],
             'ref_cliente': '4505273078'}
    p = programacao.montar(carga, {'nome': 'Alfa Química', 'cod_remetentes': [1101, 1102]}, r)
    assert (p['cod_tomador']['valor'], p['cod_tomador']['confianca']) == (1101, 'alta')  # a unidade que recebe
    assert p['cod_remetente']['valor'] == 2101 and p['terminal_coleta']['valor'] is None and p['cod_linha']['valor'] == 'LEMJAC'
    assert r.pedida == (2101, 1101, 1101) and r.ref_no == 1101
    assert p['cod_remetente'] is not p['cod_tomador']


def test_coleta_as_00h00_nao_pode():
    proposta = _proposta(coleta_hora='00:00')
    assert 'Hora da coleta (00:00 não pode)' in programacao.pendencias(proposta)
    assert tela.situacao({'status': 'pendente', 'proposta': proposta}) == 'falta'
    par = next(x for x in tela.pares({'status': 'pendente', 'proposta': proposta, 'extraido': {}}, 'ia') if x['chave'] == 'coleta')
    assert par['estado'] == 'falta' and '00:00 não pode' in par['erp']
    assert programacao.pendencias(_proposta(coleta_hora=None)) == []  # sem hora: vai com a hora do cadastro


def test_whatsapp_nao_sai_com_coleta_da_pc_as_00h00():
    import veiculo as vei
    motivos = vei.motivos_sem_whatsapp(None, {'coleta_data': '2026-10-06', 'coleta_hora': '00:00'})
    assert any('00:00' in m for m in motivos)


@pytest.mark.parametrize('nome', ['Campinas TranspX (7001)', 'TRANSPX TRANSPORTES', 'Armazém TranspX'])
def test_transpx_e_sempre_o_terminal_da_opl(nome):
    r = _ResolvedorAlfa()
    r.aprendido = lambda tipo, cod_tomador, chave: {'remetente': '1101', 'terminal_coleta': '8'}[tipo]  # nem o aprendido muda
    rem, ter = _coleta(r, nome, 'CAMPINAS', ALFA, {'nome': 'Alfa Química'})
    assert rem['valor'] == 1101 and ter['valor'] == 3101 and ter['confianca'] == 'alta'


BETA = {'valor': 1201, 'rotulo': '1201 · BETA', 'confianca': 'alta', 'origem': 'padrão do cliente', 'candidatos': []}


class _ResolvedorBeta(_ResolvedorTerminais):
    CLIENTES = {1201: {**_cli(1201, 'BETA IND. E COM. DE POLIMEROS LTDA', 'BETA', 'SAO BERNARDO DO CAMPO'),
                        'CNPJ_NUM': '12.345.678/0002-01'},
                1202: {**_cli(1202, 'BETA IND. E COM. DE POLIMEROS LTDA', 'BETA EMBU', 'EMBU'),
                        'CNPJ_NUM': '12.345.678/0009-70'},
                3201: {**_cli(3201, 'SIGMALOG TRANSPORTES E LOGISTICA LTDA', 'SIGMALOG', 'EMBU'), 'CNPJ_NUM': '13.104.326/0002-91'}}
    TERMINAIS = [_cli(3201, 'SIGMALOG TRANSPORTES E LOGISTICA LTDA', 'SIGMALOG', 'EMBU', 7)]


def test_sigmalog_da_beta_vai_com_a_beta_embu_no_remetente_e_tomador():
    """Beta "Sigmalog Rua das Flores, 100 · Embu": remetente e tomador 1202 (Beta Embu), terminal a Sigmalog."""
    r = _ResolvedorBeta()
    rem, ter = _coleta(r, 'Sigmalog Rua das Flores, 100', 'Embu', tomador=BETA, cfg={'nome': 'Beta'})
    assert rem['valor'] == 1202 and rem['tambem_tomador'] and rem['confianca'] == 'alta' and 'Sigmalog' in rem['origem']
    assert ter['valor'] == 3201  # o terminal continua a Sigmalog, pelo histórico
    # Cliente de outro grupo na Sigmalog: a regra não vale.
    rem, _ = _coleta(r, 'Sigmalog', 'Embu', tomador={**BETA, 'valor': 1301}, cfg={'nome': 'Gama'})
    assert rem['valor'] != 1202 and not rem.get('tambem_tomador')
    # A unidade sem histórico usa o da principal: COD_TOMADOR IN (1202, 1201).
    assert r._tomadores(1202) == (1202, 1201) and r._tomadores(1201) == (1201, 1202)  # nos dois sentidos
    assert r._tomadores(1301) == (1301, 1301) and r.tomador_do_historico(1201) == 1201
    rem, _ = _coleta(r, 'SIGMALOG-EMBU.', 'Embu', tomador=BETA, cfg={'nome': 'Beta'})  # pontuação no nome
    assert rem['valor'] == 1202


def test_montar_poe_a_beta_embu_no_tomador_e_no_remetente():
    class R(_ResolvedorMontar, _ResolvedorBeta):
        CLIENTES, TERMINAIS, FORNECEDORES = _ResolvedorBeta.CLIENTES, _ResolvedorBeta.TERMINAIS, []

        def tomador(self, cfg, carga):
            return dict(BETA)

        def tomador_que_recebe(self, tomador, cfg, carga, destino, remetente=None):
            return tomador
    carga = {'ref_cliente': '6103417212', 'coleta_nome': 'Sigmalog Rua das Flores, 100', 'coleta_cidade': 'Embu',
             'itens': [{'destinatario_nome': 'CHI', 'peso_kg': 1532.88}]}
    r = R()
    proposta = programacao.montar(carga, {'nome': 'Beta'}, r)
    assert proposta['cod_tomador']['valor'] == proposta['cod_remetente']['valor'] == 1202
    assert 'tambem_tomador' not in proposta['cod_tomador'] and 'tambem_tomador' not in proposta['cod_remetente']
    assert proposta['terminal_coleta']['valor'] == 3201 and r.pedida[0] == 1202


class _ResolvedorLinhaTerminal(_ResolvedorLinha):
    """Beta SBC (mun 4900) com a carga na Beta Embu (1202, mun 1510) para Rio Claro (16678)."""
    def cliente(self, codigo):
        return {'COD_CLIENTE': codigo, 'COD_MUNICIPIO': {1201: 4900, 1202: 1510, 16678: 3001}.get(int(codigo), 1)}

    def _linhas(self, sql, *params):
        self.consultas.append((sql, params))
        if 'AS PONTO' in sql:
            return [{'PONTO': {1510: 'EMB', 4900: 'SBC'}.get(params[1], 'RCL') if 'MUN_REMETENTE' in sql else 'RCL', 'N': 9}]
        if 'PONTO_INICIO = ? AND PONTO_FIM = ?' in sql:
            return [{'COD_LINHA': params[1] + params[2], 'PONTO_INICIO': params[1], 'PONTO_FIM': params[2], 'COD_REGIAO': 1, 'DISTANCIA_KM': 1, 'SITUACAO': 'A'}]
        return []


def test_com_terminal_de_coleta_a_linha_sai_da_cidade_do_terminal():
    r = _ResolvedorLinhaTerminal()
    assert r.linha(1201, 16678, None, 1201, terminal_coleta=1202)['valor'] == 'EMBRCL'
    historicos = [(s, p) for s, p in r.consultas if 'GROUP BY UPPER(p.COD_LINHA)' in s]
    assert historicos and all('p.TERMINAL_COLETA = ?' in s and p[:3] == ('EMB', 1, 1202) for s, p in historicos)  # só linhas EMB...
    assert _ResolvedorLinhaTerminal().linha(1201, 16678, None, 1201)['valor'] == 'SBCRCL'  # sem terminal: do remetente
    assert depara.Resolvedor.chave_linha(1201, 16678, 1201, 1202) == (1201, 'T1202>16678')
