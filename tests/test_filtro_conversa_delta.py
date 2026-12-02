"""Filtro de assunto, respostas em conversa e planilha da Delta."""
import io
import os
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import processamento  # noqa: E402
from armazenamento import Armazenamento, assunto_sem_prefixo  # noqa: E402
from entrada import MIME_XLSX, Mensagem  # noqa: E402
from extratores import delta_xlsx  # noqa: E402

CFG = processamento.carregar_config(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.mark.parametrize('assunto, remetente, esperado', [
    ('RE: RECUSA MERCADORIA PREÇO DIVERGENTE OT 5433537', 'alfa', 'recusa de mercadoria'),
    ('Atenção: Beta – Oferta de Carga FO 6103410146', 'beta', 'oferta de carga do Fretex'),
    ('Oferta de Carga - Tecno - Osasco | Urgente', 'beta', None),
    ('CASE-0002434672:Supplier Inquiry received: Purchase Order', 'alfa', 'atendimento Alfa (CASE)'),
    ('CASE-0002435893:POC - COLETA -  4505278897', 'alfa', None),
    ('COLETA PEDIDO DE COMPRA: 4505271312', 'gama', None),
    ('RE: Gama - Pedido de compras 4505441285', 'gama', 'pedido de compras Gama'),
    ('Resposta automática: Programação Agrimax - Maringá', 'gama', 'resposta automática'),
    ('Programação para 06/10 - TRANSPORTADORA EXEMPLO', 'alfa', None),
    ('RE: DOCUMENTOS PARA EMISSÃO DE DANFE - GAMA', 'gama', 'nota fiscal / DANFE'),
    ('RE: NF 63486/28537 MATERIAL DISPONÍVEL PARA COLETA', 'alfa', None),
])
def test_filtro_de_assunto(assunto, remetente, esperado):
    assert processamento.filtro_assunto(CFG, {'id': remetente}, assunto) == esperado


def test_assunto_sem_prefixo():
    assert assunto_sem_prefixo('RE: ENC: Coleta 05/10/2026') == 'COLETA 05/10/2026'
    assert assunto_sem_prefixo('[External] RE: Teste') == 'TESTE'


def _carga(ref=None, destino='CLIENTE X', peso=12000, data='2026-10-07', hora='08:00'):
    return {'ref_cliente': ref, 'coleta_data': data, 'coleta_hora': hora,
            'itens': [{'destinatario_nome': destino, 'peso_kg': peso}]}


def test_chave_da_carga_muda_quando_a_resposta_altera_algo():
    base = processamento.chave_carga(_carga('5433537'))
    assert processamento.chave_carga(_carga('5433537', peso=12010)) == base       # arredonda
    assert processamento.chave_carga(_carga('5433537', hora='10:00')) != base     # mudou o horário
    assert processamento.chave_carga(_carga(None)) == processamento.chave_carga(_carga(None, destino='cliente  x'))
    # a mesma referência para dois destinatários são duas cargas (uma PC cada)
    assert processamento.chave_carga(_carga('5433537', destino='OUTRO')) != base


def test_uma_carga_por_destinatario():
    """E-mail Kappa (Gama): um parágrafo por cliente virou uma carga com 4 destinatários; são 4 PCs."""
    item = lambda nome, peso, cidade=None: {'destinatario_nome': nome, 'destinatario_cidade': cidade, 'peso_kg': peso}
    junta = {**_carga(None), 'coleta_nome': 'Armazém Kappa', 'entrega_terminal_nome': 'Troca Transp.',
             'itens': [item('Vedabem do Brasil', 21), item('Termica Gestao', 1045, 'Americana'),
                       item('Fenix Delfos', 1090, 'Americana'), item('TERMICA  GESTAO', 20, 'AMERICANA')]}
    cargas, separadas = processamento.separar_por_destinatario([junta, _carga('5433537')])
    assert separadas == [3] and len(cargas) == 4
    assert [[i['peso_kg'] for i in c['itens']] for c in cargas[:3]] == [[21], [1045, 20], [1090]]  # mesmo cliente segue junto
    assert all(c['coleta_nome'] == 'Armazém Kappa' for c in cargas[:3]) and cargas[3]['ref_cliente'] == '5433537'
    assert junta['itens'][0] is not cargas[0]['itens'][0]  # cópias: editar uma carga não mexe na outra
    vazio = {**_carga(None), 'itens': [item('ALFA', 10, 'JACAREI'), item('Alfa', 20), item(None, 30, 'Jacarei')]}
    assert processamento.separar_por_destinatario([vazio]) == ([vazio], [])  # campo vazio não separa


def test_conversa_pela_referencia_e_pelo_assunto():
    pasta = tempfile.mkdtemp()
    db = Armazenamento(os.path.join(pasta, 't.db'))
    agora = datetime.now().replace(microsecond=0)  # a busca pelo assunto só olha os últimos 20 dias
    original = Mensagem('<a@x>', 'p@gama.example', 'P', 'Coleta 05/10/2026', agora - timedelta(hours=2), 'corpo')
    oid, _ = db.salvar_mensagem(original, 'pronta', remetente_id='gama')
    db.substituir_cargas(oid, [(_carga(), {'x': 1})])
    resposta = Mensagem('<b@x>', 'p@gama.example', 'P', 'RE: Coleta 05/10/2026', agora - timedelta(hours=1), 'ok',
                        referencias=['<a@x>'])
    rid, _ = db.salvar_mensagem(resposta, 'nova', remetente_id='gama')
    assert db.conversa(rid, 'gama', ['<a@x>'], 'COLETA 05/10/2026') == [oid]
    # sem cabeçalhos de conversa: acha pelo mesmo assunto
    assert db.conversa(rid, 'gama', [], 'COLETA 05/10/2026') == [oid]
    assert db.conversa(rid, 'gama', [], 'OUTRO ASSUNTO') == []
    assert processamento.chave_carga(db.extraidos_da_conversa([oid])[0]) == processamento.chave_carga(_carga())


def _planilha():
    from openpyxl import Workbook
    livro = Workbook()
    aba = livro.active
    for _ in range(5):
        aba.append([])
    aba.append(['DATA DE CARREGAMENTO', 'TRANSPORTADORA', 'OC', 'CHEGADA DO VEÍCULO', 'FORNECIMENTO', 'Nº TRANSPORTE',
                'CLIENTE', 'CIDADE RECEBEDOR ORDEM', 'INCOTERM', 'ZT', 'Transportadora de redespacho',
                'Cidade do redespacho', 'PRODUTO', 'PESO LÍQUIDO', 'UM.', 'QTE PALLETS', 'VEÍCULO', 'MOTORISTA', 'PLACA'])
    aba.append([datetime(2026, 10, 7), 'TRANSPX', 1, None, 7620625610, '4121961551\xa0', 'CLIENTE A', 'CABREUVA', 'CIP',
                'BRSP25', None, None, 'PRODUTO 1200KG', 12000, 'KG', 12, 'TRUCK'])
    aba.append([datetime(2026, 10, 7), 'TRANSPX', 1, None, 7620625611, '4121961551', 'CLIENTE B', 'LOUVEIRA', 'CIP',
                'BRSP25', None, None, 'PRODUTO 2', 2400, 'KG', 2, 'TRUCK'])
    aba.append([datetime(2026, 10, 7), 'TRANSPX', 2, None, 7620625612, '4121961552', 'CLIENTE C', 'CAMPINAS', 'CIP',
                'BRSP25', None, None, 'PRODUTO 3', 1000, 'KG', 1, 'CARRETA'])
    aba.append([None] * 13 + [15400, None, 15])  # linha de totais
    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()


def test_planilha_delta_agrupa_por_transporte():
    msg = Mensagem('<c@x>', 'g@delta.example', 'G', 'Solicitação de carregamento - 07/10 - TRANSPX', datetime(2026, 10, 6),
                   'Segue programação', anexos=[('s.xlsx', MIME_XLSX, _planilha())])
    assert delta_xlsx.reconhece(msg)
    cargas, avisos = delta_xlsx.extrair(msg)
    assert avisos == []
    # um transporte com dois clientes são duas PCs (REF_PEDIDO = transporte nas duas)
    assert [c['ref_cliente'] for c in cargas] == ['4121961551', '4121961551', '4121961552']
    primeira = cargas[0]
    assert primeira['coleta_data'] == '2026-10-07' and primeira['tipo_veiculo'] == 'TRUCK'
    assert [[i['destinatario_nome'] for i in c['itens']] for c in cargas] == [['CLIENTE A'], ['CLIENTE B'], ['CLIENTE C']]
    assert primeira['itens'][0]['quantidade'] == 12 and primeira['itens'][0]['peso_kg'] == 12000.0
    assert primeira['notas'] == 'Planilha s.xlsx · fornecimento 7620625610'
    assert cargas[2]['tipo_veiculo'] == 'CARRETA'
    assert processamento.separar_por_destinatario(cargas)[1] == []  # nada mais para separar


def test_planilha_delta_redespacho_e_de_cada_cliente():
    """Planilha de 24/11/2026: transporte 4122084495 com PCM (FCA, redespacho Brisa) e Megasoldas (CIP,
    direto). O redespacho de um não pode virar o terminal de entrega do outro."""
    from openpyxl import load_workbook
    livro = load_workbook(io.BytesIO(_planilha()))
    aba = livro.active
    aba['K7'], aba['L7'] = 'BRISA SERRA DO BRASIL', 'GUARULHOS'      # CLIENTE A: FCA com redespacho
    aba.insert_rows(9)
    for col, valor in zip('ABCDEFGHIJKLMNOP', [datetime(2026, 10, 7), 'TRANSPX', 1, None, 7620625613, '4121961551',
                                               'CLIENTE A', 'CABREUVA', 'FCA', 'BRSP25', None, None, 'PRODUTO 4', 500,
                                               'KG', 1]):
        aba[f'{col}9'] = valor                                          # 2ª linha do CLIENTE A, sem redespacho
    saida = io.BytesIO()
    livro.save(saida)
    msg = Mensagem('<c@x>', 'g@delta.example', 'G', 'Solicitação', datetime(2026, 10, 6), 'x',
                   anexos=[('s.xlsx', MIME_XLSX, saida.getvalue())])
    a, b, _ = delta_xlsx.extrair(msg)[0]
    assert [i['peso_kg'] for i in a['itens']] == [12000.0, 500.0]
    assert (a['entrega_terminal_nome'], a['entrega_terminal_cidade']) == ('BRISA SERRA DO BRASIL', 'GUARULHOS')
    assert a['notas'].endswith('fornecimentos 7620625610, 7620625613')
    assert (b['entrega_terminal_nome'], b['entrega_terminal_cidade']) == (None, None)


def test_destinatario_de_outra_cidade_nao_e_sugerido():
    """PCM COMPONENTES/ITABIRA (nome cortado em 30 letras) virava PIPLAST/VINHEDO do histórico da Delta."""
    import depara

    def cli(cod, razao_social, cidade, n=None):
        return {'COD_CLIENTE': cod, 'COD_DESTINATARIO': cod, 'RAZAO_SOCIAL': razao_social, 'NOME_CURTO': razao_social, 'CNPJ_NUM': None, 'COD_MUNICIPIO': 1,
                'CIDADE': cidade, 'ESTADO': 'SP', 'N': n}
    historico = [cli(2301, 'PIPLAST INDUSTRIA & COMERCIO DE COMPONENTES PLASTICOS LTDA', 'VINHEDO', 4)]
    cadastro = [cli(2301, 'PIPLAST INDUSTRIA & COMERCIO DE COMPONENTES PLASTICOS LTDA', 'VINHEDO'),
                cli(18289, 'PCM COMPONENTES E MODULOS PLASTICOS INDUSTRIA E COMERCIO LTDA', 'ITABIRA')]
    r = depara.Resolvedor(conn=None)
    r._linhas = lambda sql, *p: (historico if 'GROUP BY' in sql else cadastro if 'TOP 60' in sql else [])
    s = r.destinatario(1401, {'destinatario_nome': 'PCM COMPONENTES E MODULOS PLAS', 'destinatario_cidade': 'ITABIRA'})
    assert s['valor'] == 18289
    # mesmo nome em outra cidade ainda aparece, mas pede conferência
    s = r.destinatario(1401, {'destinatario_nome': 'PIPLAST INDUSTRIA E COMERCIO', 'destinatario_cidade': 'CAMPINAS'})
    assert s['valor'] == 2301 and s['confianca'] == 'media'


def test_produto_igual_ou_generico_nunca_so_parecido():
    import depara
    historico = [{'COD_PRODUTO': 18, 'DESCRICAO': 'DIVERSOS', 'N': 38},
                 {'COD_PRODUTO': 20275, 'DESCRICAO': 'POL. A 218 V30 PT 34NG 25KG 5H4', 'N': 6},
                 {'COD_PRODUTO': 20299, 'DESCRICAO': 'POL.A 218 V30 BK 34NG B-1 25KG 5H4', 'N': 3}]
    cadastro = [{'COD_PRODUTO': 20333, 'DESCRICAO': 'PA66 IND FV30 PRETO (NB) 25KG'}]
    r = depara.Resolvedor(conn=None)
    r._linhas = lambda sql, *p: (historico if 'GROUP BY' in sql else cadastro if 'TOP 200' in sql
                                 else [h for h in historico if h['COD_PRODUTO'] == p[0]])
    produto = lambda descricao, generico=18: r.produto(1401, {'material_descricao': descricao}, generico)
    s = produto('POL.A 218 V30 PT 34NG 25KG 5H4')                       # igual sem o espaço/ponto
    assert (s['valor'], s['confianca']) == (20275, 'alta')
    s = produto('PA66 IND FV30 PRETO (NB) 25KG 5H4')                    # no cadastro, sem a embalagem
    assert (s['valor'], s['confianca']) == (20333, 'media')
    s = produto('POL.A 218 V40 BK 21N BR 25KG 5H4')                     # outro grau: genérico, não o "parecido"
    assert (s['valor'], s['confianca']) == (18, 'media')
    assert produto('POL.A 218 V40 BK 21N BR 25KG 5H4', generico=None)['valor'] == 20299  # sem genérico: como antes


def test_ref_repetida_so_conta_pcs_recentes(monkeypatch):
    import depara
    chamadas = []
    resolvedor = depara.Resolvedor(conn=None)
    monkeypatch.setattr(resolvedor, '_linhas', lambda sql, *p: chamadas.append((sql, p)) or [])
    monkeypatch.delenv('DIAS_REF_REPETIDA', raising=False)
    resolvedor.ja_cadastrada(1401, '4121961551')
    sql, params = chamadas[-1]
    assert 'DATEADD(DAY, ?, GETDATE())' in sql and params[1:4] == (1401, 1401, -60)  # COD_TOMADOR IN (tomador, principal)
    monkeypatch.setenv('DIAS_REF_REPETIDA', '30')
    resolvedor.ja_cadastrada(1401, '4121961551')
    assert chamadas[-1][1][3] == -30


def test_fila_filtra_pelo_periodo_e_traz_os_codigos_das_pcs():
    db = Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db'))
    velha = Mensagem('<v@x>', 'p@gama.example', 'P', 'Coleta antiga', datetime(2026, 9, 1, 9), 'corpo')
    nova = Mensagem('<n@x>', 'p@gama.example', 'P', 'Coleta nova', datetime(2026, 10, 5, 9), 'corpo')
    pendente = Mensagem('<p@x>', 'p@gama.example', 'P', 'Coleta pendente', datetime(2026, 9, 2, 9), 'corpo')
    vid, _ = db.salvar_mensagem(velha, 'concluida')
    nid, _ = db.salvar_mensagem(nova, 'concluida')
    db.salvar_mensagem(pendente, 'pronta')
    db.substituir_cargas(nid, [(_carga(), {'x': 1}), (_carga(), {'x': 2}), (_carga(), {'x': 3})])
    c1, c2, c3 = (c['id'] for c in db.cargas(nid))
    db.atualizar_carga(c1, status='cadastrada', codigo_prc=110741)
    db.atualizar_carga(c2, status='cadastrada', codigo_prc=110740)
    db.atualizar_carga(c3, status='descartada')
    pid = next(m['id'] for m in db.fila('2026-09-02', '2026-09-02'))
    db.substituir_cargas(pid, [(_carga(), {'x': 4})])
    fila = {m['assunto']: m for m in db.fila('2026-10-02', '2026-10-06')}
    assert set(fila) == {'Coleta nova'}  # o período vale para tudo; pendente de fora vira aviso
    assert fila['Coleta nova']['pcs'] == [110740, 110741]
    assert db.pendentes_fora_do_periodo('2026-10-02', '2026-10-06') == {'n': 1, 'desde': '2026-09-02', 'ate': '2026-09-02'}
    assert db.pendentes_fora_do_periodo('2026-09-01', '2026-09-02')['n'] == 0
    assert {m['assunto'] for m in db.fila('2026-09-01', '2026-09-01')} == {'Coleta antiga'}
    # busca: todo o histórico; cada palavra em qualquer campo (assunto, corpo, cargas, nº da PC)
    assert {m['assunto'] for m in db.buscar_mensagens('coleta')} == {'Coleta antiga', 'Coleta nova', 'Coleta pendente'}
    assert [m['assunto'] for m in db.buscar_mensagens('110741')] == ['Coleta nova']
    assert [m['assunto'] for m in db.buscar_mensagens('coleta pendente')] == ['Coleta pendente']
    assert db.buscar_mensagens('100%') == [] and db.buscar_mensagens('  ') == []


@pytest.mark.parametrize('args, esperado', [
    ({}, ('dias', 5)), ({'dias': '15'}, ('dias', 15)), ({'dias': 'xx'}, ('dias', 5)), ({'dias': '0'}, ('dias', 1)),
    ({'dias': 'datas', 'de': '2026-10-01', 'ate': '2026-09-20'}, ('datas', None)),
])
def test_periodo_da_fila(args, esperado):
    import tela
    p = tela.periodo_fila(args)
    assert (p['tipo'], p['dias']) == esperado
    assert p['de'] <= p['ate']
    if p['tipo'] == 'datas':
        assert (p['de'], p['ate']) == ('2026-09-20', '2026-10-01')


def test_remontar_so_troca_as_pendentes(monkeypatch):
    db = Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db'))
    cfg = {'remetentes': [{'id': 'gama', 'nome': 'Gama'}], 'tipo_operacao': {}}
    mid, _ = db.salvar_mensagem(Mensagem('<r@x>', 'p@gama.example', 'P', 'Coleta', datetime(2026, 10, 5, 9), 'c'),
                                'pronta', remetente_id='gama')
    db.substituir_cargas(mid, [(_carga('1'), {'versao': 'teste'}), (_carga('2'), {'versao': 'teste'})])
    feita, pendente = db.cargas(mid)
    db.atualizar_carga(feita['id'], status='cadastrada', codigo_prc=114300)

    class Conexao:
        fechada = False

        def close(self):
            Conexao.fechada = True
    monkeypatch.setattr(processamento, 'Resolvedor', lambda conn, **_: 'resolvedor')
    monkeypatch.setattr(processamento.programacao, 'montar',
                        lambda carga, rem, res, tipo_operacao: {'versao': 'producao', 'ref': carga['ref_cliente']})
    proc = processamento.Processador(db, cfg, lambda: Conexao())
    assert proc.remontar_pendentes() == (1, [])
    assert Conexao.fechada
    propostas = {c['id']: c['proposta'] for c in db.cargas(mid)}
    assert propostas[feita['id']] == {'versao': 'teste'}                       # cadastrada não muda
    assert propostas[pendente['id']] == {'versao': 'producao', 'ref': '2'}


def test_concluidas_por_carga_e_totais():
    db = Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db'))
    mid, _ = db.salvar_mensagem(Mensagem('<c@x>', 'p@gama.example', 'P', 'Coleta', datetime(2026, 10, 5, 9), 'c'),
                                'concluida', remetente_id='gama')
    nao_prog, _ = db.salvar_mensagem(Mensagem('<d@x>', 'p@gama.example', 'P', 'Outro', datetime(2026, 10, 5, 9), 'c'),
                                     'descartada', remetente_id='gama')
    db.substituir_cargas(mid, [(_carga('1'), {'itens': []}), (_carga('2'), {'itens': []}), (_carga('3'), {'itens': []})])
    db.substituir_cargas(nao_prog, [(_carga('9'), {'itens': []})])
    a, b, c = db.cargas(mid)
    db.atualizar_carga(a['id'], status='cadastrada', codigo_prc=114301, usuario='JOANA', cadastrado_em='2026-10-06T10:00:00')
    db.atualizar_carga(b['id'], status='descartada', usuario='OPERADOR')
    db.auditar('OPERADOR', 'descartou', mid, b['id'], 'já está no ERP')
    db.atualizar_carga(db.cargas(nao_prog)[0]['id'], status='descartada', usuario='OPERADOR')  # "Não é programação"
    hoje = datetime.now().date().isoformat()
    itens = db.concluidas('2026-10-01', hoje)
    assert [(i['status'], i['codigo_prc'], i['total_mensagem']) for i in itens] == [('descartada', None, 3), ('cadastrada', 114301, 3)]
    assert itens[0]['motivo'] == 'já está no ERP' and itens[1]['quando'].startswith('2026-10-06')
    total = db.totais_concluidas('2026-10-01', hoje)
    assert (total['cadastradas'], total['descartadas'], total['mensagens'], total['por_usuario']) == (1, 1, 1, {'JOANA': 1})
    assert db.concluidas('2026-01-01', '2026-01-31') == []  # fora do período
