"""Proposta de programação (o que aparece na tela) e gravação na PROGRAMACAO_CARGA/ITEM_PROG_CARGA e na PV (PROGRAMACAO_VEICULO).

A proposta é um dict serializável guardado no SQLite local; o operador edita na tela e só o
"Cadastrar" grava no ERP, numa transação: PROGRAMACAO_CARGA + ITEM_PROG_CARGA (e, com placa, a PV) entram juntas ou
nenhuma entra. Numeração igual à do ERP (MAX + 1), com trava UPDLOCK/HOLDLOCK durante a transação;
se mesmo assim colidir com um cadastro manual simultâneo, a PK recusa e tenta o número seguinte.

PV gravada como o botão "Gerar Prog. Veículo" do ERP grava (comparado com 1.171 PVs em 08/10/2026):
PROGRAMACAO_VEICULO -> ITEM_PROG_VEICULO (cópia de cada ITEM_PROG_CARGA) -> VINCULO_ITEM_PV (item da PC <-> item da PV) -> VINCULO_PC_PV (PV <-> PC), e a
PC fica com ALOCADO = 'S' e a placa. A VINCULO_PC_PV vai por último: a trigger TRG_AJUSTA_SAIDA_PV (AFTER INSERT
na PROGRAMACAO_VEICULO) troca a saída pela coleta da PC quando o vínculo já existe, e a saída é escolha do operador.
Com AVISO_WPP = 'OK' a trigger TRG_PROGRAMACAO_VEICULO_ENVIO_BOT põe a PV na fila do bot do WhatsApp.
"""
import math
import re
from datetime import datetime, timedelta

import pyodbc

import depara
from depara import COD_FILIAL
from extratores.modelo import limpar_ref

TENTATIVAS = 3
# Tambor vai em pallet de 4: no ERP os volumes (QTD_VOLUMES) são os pallets, não os tambores.
# Um remetente pode mudar com "tambores_por_volume" em remetentes.json.
TAMBORES_POR_VOLUME = 4

# O ERP grava 0 (e não NULL) nestas colunas de valor quando a programação é digitada na tela dele;
# comparado com 200 programações manuais no banco de teste. Nenhuma tem chave estrangeira.
ZEROS_PROGRAMACAO_CARGA = dict.fromkeys((
    'CAMPO_ZERO_01', 'CAMPO_ZERO_02', 'CAMPO_ZERO_03', 'CAMPO_ZERO_04', 'CAMPO_ZERO_05', 'CAMPO_ZERO_06', 'CAMPO_ZERO_07', 'CAMPO_ZERO_08', 'CAMPO_ZERO_09', 'CAMPO_ZERO_10',
    'CAMPO_ZERO_11', 'CAMPO_ZERO_12', 'CAMPO_ZERO_13', 'CAMPO_ZERO_14', 'CAMPO_ZERO_15', 'CAMPO_ZERO_16', 'CAMPO_ZERO_17', 'CAMPO_ZERO_18', 'CAMPO_ZERO_19', 'CAMPO_ZERO_20',
    'CAMPO_ZERO_21', 'CAMPO_ZERO_22', 'CAMPO_ZERO_23', 'CAMPO_ZERO_24', 'CAMPO_ZERO_25', 'CAMPO_ZERO_26', 'CAMPO_ZERO_27', 'CAMPO_ZERO_28', 'CAMPO_ZERO_29',
    'CAMPO_ZERO_30', 'CAMPO_ZERO_31', 'CAMPO_ZERO_32', 'CAMPO_ZERO_33', 'CAMPO_ZERO_34', 'CAMPO_ZERO_35', 'CAMPO_ZERO_36', 'CAMPO_ZERO_37', 'CAMPO_ZERO_38',
    'CAMPO_ZERO_39', 'CAMPO_ZERO_40', 'CAMPO_ZERO_41', 'CAMPO_ZERO_42', 'CAMPO_ZERO_43', 'CAMPO_ZERO_44'), 0)
ZEROS_ITEM_PROG_CARGA = {**dict.fromkeys((
    'LARGURA', 'ALTURA', 'PROFUNDIDADE', 'EMPILHAMENTO_MAX', 'VALOR_MERCADORIA', 'CAMPO_ZERO_45', 'CAMPO_ZERO_01', 'CAMPO_ZERO_02', 'CAMPO_ZERO_03', 'CAMPO_ZERO_04',
    'CAMPO_ZERO_05', 'CAMPO_ZERO_06', 'CAMPO_ZERO_07', 'CAMPO_ZERO_08', 'CAMPO_ZERO_09', 'CAMPO_ZERO_10', 'CAMPO_ZERO_11', 'CAMPO_ZERO_12', 'CAMPO_ZERO_13', 'CAMPO_ZERO_14',
    'CAMPO_ZERO_15', 'CAMPO_ZERO_16', 'CAMPO_ZERO_17', 'CAMPO_ZERO_18'), 0), 'CAMPO_ZERO_46': '0', 'CAMPO_ZERO_47': '0'}
# PV: o que o ERP grava em 0 nas PVs geradas a partir da PC.
ZEROS_PROGRAMACAO_VEICULO = dict.fromkeys((
    'CAMPO_ZERO_19', 'CAMPO_ZERO_20', 'CAMPO_ZERO_21', 'CAMPO_ZERO_23', 'CAMPO_ZERO_01', 'CAMPO_ZERO_04', 'CAMPO_ZERO_06', 'CAMPO_ZERO_09', 'CAMPO_ZERO_12', 'CAMPO_ZERO_15', 'CAMPO_ZERO_14',
    'CAMPO_ZERO_02', 'CAMPO_ZERO_18', 'CAMPO_ZERO_07', 'CAMPO_ZERO_10', 'CAMPO_ZERO_13', 'CAMPO_ZERO_16', 'CAMPO_ZERO_03', 'CAMPO_ZERO_05', 'CAMPO_ZERO_08', 'CAMPO_ZERO_11', 'CAMPO_ZERO_17',
    'CAMPO_ZERO_24', 'CAMPO_ZERO_26', 'CAMPO_ZERO_48', 'CAMPO_ZERO_49', 'CAMPO_ZERO_22', 'CAMPO_ZERO_50', 'CAMPO_ZERO_51', 'CAMPO_ZERO_52', 'CAMPO_ZERO_44'), 0)
# Itens da PV: copiados do item da PC (ITEM_PROG_CARGA), como o ERP faz.
CAMPOS_ILP = ('COD_PRODUTO', 'QTD_VOLUMES', 'PESO_BRUTO', 'VALOR_MERCADORIA', 'ESPECIE_VOLUME', 'LARGURA', 'ALTURA', 'PROFUNDIDADE', 'PESO_CUBADO', 'PESO_CALCULO',
              'CAMPO_ZERO_45', 'EMPILHAMENTO_MAX', 'NATUREZA', 'REF_PEDIDO')
ORIGEM_VINCULO = 'PEDIDOS-POR-EMAIL'  # VINCULO_PC_PV.ORIGEM_VINCULO: identifica no ERP o vínculo gravado por este sistema


# ----------------------------------------------------------------------------------------------
# Proposta
# ----------------------------------------------------------------------------------------------
def tomador(proposta):
    """Sugestão do tomador. Proposta de antes do campo: o tomador era o próprio remetente."""
    return proposta.get('cod_tomador') or proposta['cod_remetente']


def meia_noite(hora):
    """Coleta às 00:00 não existe: é a hora que planilha/PDF (e a IA) põem quando o documento só tem o dia."""
    return str(hora or '').strip()[:5] in ('00:00', '0:00')


def remetente_e_o_tomador(proposta):
    """Coleta no próprio cliente: o remetente acompanha o tomador (só o tomador pede conferência)."""
    valor = proposta['cod_remetente'].get('valor')
    return 'cod_tomador' in proposta and valor not in (None, '') and str(valor) == str(tomador(proposta).get('valor'))


def montar(carga, remetente_cfg, resolvedor, cfg_tipo_operacao=None):
    """Carga extraída do e-mail + de-para -> proposta para a tela.

    O tomador é a unidade do cliente do e-mail; o remetente é ele mesmo, ou o fornecedor quando a coleta é
    no fornecedor (o histórico de destinatário, produto e referência é sempre o do tomador).
    """
    cod_tomador = resolvedor.tomador(remetente_cfg or {}, carga)
    tom = cod_tomador['valor']
    itens = []
    for item in carga['itens']:
        cod_destinatario = resolvedor.destinatario(tom, item) if tom else depara.vazio()
        cod_produto = (resolvedor.produto(tom, item, (remetente_cfg or {}).get('produto_generico'))
                    if tom else depara.vazio())
        especie = item.get('especie')
        if not especie and cod_produto['valor'] and tom:
            especie = (resolvedor.modelo_ipr(tom, cod_produto['valor']).get('ESPECIE_VOLUME') or '').strip() or None
        qtd_volumes, regra_volumes = volumes(item.get('quantidade'), especie, remetente_cfg)
        itens.append({
            'cod_destinatario': cod_destinatario, 'cod_produto': cod_produto,
            'especie_volume': especie, 'qtd_volumes': qtd_volumes, 'peso_bruto': item.get('peso_kg'),
            'qtd_volumes_auto': qtd_volumes, 'regra_volumes': regra_volumes,
            'ref_pedido': limpar_ref(item.get('ref_cliente') or carga.get('ref_cliente')),
            'email': {k: item.get(k) for k in ('destinatario_nome', 'destinatario_cidade', 'destinatario_uf',
                                               'entrega_cidade', 'material_codigo', 'material_descricao')},
        })
    primeiro = carga['itens'][0] if carga['itens'] else {}
    # Compra do cliente num fornecedor: o tomador é a unidade que recebe (antes e depois de achar o remetente).
    destino = itens[0]['cod_destinatario'].get('valor') if itens else None
    cod_tomador = resolvedor.tomador_que_recebe(cod_tomador, remetente_cfg, carga, destino)
    cod_remetente, terminal_coleta = resolvedor.local_de_coleta(cod_tomador, remetente_cfg, carga)
    cod_tomador = resolvedor.tomador_que_recebe(cod_tomador, remetente_cfg, carga, destino, cod_remetente.get('valor') or '')
    cod_remetente = {**cod_remetente}  # o remetente igual ao tomador é uma cópia: confirmar um não confirma o outro
    if cod_remetente.pop('tambem_tomador', False):  # unidade do cliente no operador logístico (Beta Embu na Sigmalog)
        cod_tomador = {**cod_remetente}
    tom = cod_tomador['valor']
    cod_linha = (resolvedor.linha(cod_remetente['valor'], itens[0]['cod_destinatario']['valor'], primeiro.get('entrega_cidade'), tom,
                               terminal_coleta=terminal_coleta.get('valor'))
              if cod_remetente['valor'] and itens else depara.vazio('escolha o remetente primeiro' if tom else 'sem remetente'))

    terminal_nome, terminal_cidade, observacao = terminal_de_entrega(carga)
    if tom:
        terminal_entrega = resolvedor.terminal_entrega(tom, terminal_nome, terminal_cidade,
                                             itens[0]['cod_destinatario']['valor'] if itens else None, primeiro.get('destinatario_nome'))
    else:
        terminal_entrega = depara.vazio('sem remetente')

    observacoes = []
    if carga.get('onu'):
        observacoes.append(f"SIM {carga.get('risco') or '??'}/{carga['onu']}")
    if observacao:
        observacoes.append(observacao)

    proposta = {
        'cod_tomador': cod_tomador, 'cod_remetente': cod_remetente, 'cod_linha': cod_linha, 'cod_frota': resolvedor.frota(carga.get('tipo_veiculo')),
        'coleta_data': carga.get('coleta_data'), 'coleta_hora': carga.get('coleta_hora'),
        'entrega_data': carga.get('entrega_data'), 'entrega_hora': carga.get('entrega_hora'),
        'observacoes': ' | '.join(observacoes)[:1000] or '',
        'ref_cliente': limpar_ref(carga.get('ref_cliente')),
        'terminal_coleta': terminal_coleta, 'terminal_entrega': terminal_entrega,
        'email': {**{k: carga.get(k) for k in ('coleta_nome', 'coleta_cidade', 'coleta_uf', 'tipo_veiculo', 'notas')},
                  'entrega_terminal_nome': terminal_nome, 'entrega_terminal_cidade': terminal_cidade},
        'itens': itens,
    }
    proposta['tipo_operacao'] = sugerir_tipo_operacao(proposta, cfg_tipo_operacao)
    proposta['duplicadas'] = verificar_duplicadas(proposta, resolvedor)
    proposta['parecidas'] = [] if proposta['duplicadas'] else verificar_parecidas(proposta, resolvedor)
    return proposta


def volumes(quantidade, especie, remetente_cfg=None):
    """(QTD_VOLUMES, regra aplicada). Tambor: tambores ÷ 4 (pallets), arredondando para cima."""
    if not quantidade:
        return quantidade, None
    divisor = int((remetente_cfg or {}).get('tambores_por_volume') or TAMBORES_POR_VOLUME)
    if depara.normalizar(especie or '') in ('TAMBOR', 'TAMBORES') and divisor > 1:
        pallets = math.ceil(float(quantidade) / divisor)
        return pallets, f'{int(quantidade) if float(quantidade).is_integer() else quantidade} tambores ÷ {divisor}'
    return quantidade, None


def terminal_de_entrega(carga):
    """(nome, cidade, observação que sobra). O local de entrega vai para o TERMINAL_ENTREGA, não para o OBSERVACOES.

    Leituras antigas (antes do TERMINAL_ENTREGA) guardavam "ENTREGA EM <local> (<cidade>)" na observação.
    """
    nome, cidade, observacao = carga.get('entrega_terminal_nome'), carga.get('entrega_terminal_cidade'), carga.get('observacao')
    antigo = re.fullmatch(r'ENTREGA EM (.+?)(?: \(([^()]*)\))?', (observacao or '').strip())
    if antigo:
        nome, cidade, observacao = nome or antigo.group(1), cidade or antigo.group(2), None
    return nome, cidade, observacao


def sugerir_tipo_operacao(proposta, cfg_tipo_operacao):
    """Primeira regra de remetentes.json -> tipo_operacao que bate com o remetente (e o produto, se a regra pedir).

    Sempre volta como 'media' (confira): o TIPO_OPERACAO é decisão do operador, a regra só adianta a escolha.
    """
    cod_remetente = tomador(proposta).get('valor')  # as regras são por cliente (tomador)
    textos = ' '.join(depara.normalizar(f"{i['cod_produto'].get('rotulo') or ''} {(i.get('email') or {}).get('material_descricao') or ''}")
                      for i in proposta['itens'])
    for regra in (cfg_tipo_operacao or {}).get('regras', []):
        if cod_remetente is None or int(regra['cod_remetente']) != int(cod_remetente):
            continue
        palavras = regra.get('produto_contem')
        if palavras and not any(depara.normalizar(p) in textos for p in palavras):
            continue
        origem = 'família do produto' if palavras else 'padrão do cliente'
        return {'valor': regra['valor'], 'rotulo': regra['valor'], 'confianca': 'media', 'origem': origem,
                'candidatos': []}
    return depara.vazio('sem regra — escolha se precisar')


def tipo_operacao_valido(valor, cfg_tipo_operacao):
    """Só aceita os valores da lista (em maiúsculas) ou vazio."""
    if valor in (None, ''):
        return None
    valor = str(valor).strip().upper()
    if valor not in (cfg_tipo_operacao or {}).get('valores', []):
        raise ValueError(f'TIPO_OPERACAO "{valor}" não está na lista.')
    return valor


def verificar_parecidas(proposta, resolvedor):
    vistas = {}
    for item in proposta['itens']:
        for linha in resolvedor.parecidas(tomador(proposta)['valor'], item['cod_destinatario']['valor'], item.get('peso_bruto')):
            vistas[linha['CODIGO']] = linha
    return sorted(vistas.values(), key=lambda x: x['CODIGO'])


def refs_da_proposta(proposta):
    """As referências da carga (REF_PEDIDO dos itens e a do cliente; de "OT1/OT2", cada OT também), sem as vazias/zeradas."""
    refs = {i.get('ref_pedido') for i in proposta.get('itens') or []} | {proposta.get('ref_cliente')}
    refs |= {parte.strip() for ref in refs if ref and '/' in ref for parte in ref.split('/')}  # "OT1/OT2": cada OT
    return {ref for ref in refs if ref and not set(ref) <= {'-', '0'}}


def verificar_duplicadas(proposta, resolvedor):
    cod_tomador = tomador(proposta)['valor']
    vistas = {}
    for ref in refs_da_proposta(proposta):
        for linha in resolvedor.ja_cadastrada(cod_tomador, ref):
            vistas[linha['CODIGO']] = {**linha, 'ref': ref}
    return sorted(vistas.values(), key=lambda x: x['CODIGO'])


# PC com a referência da carga feita no ERP até 2 dias antes do e-mail é desta carga; com a mesma data de coleta,
# até 15 dias antes (o cliente manda a planilha de novo perto da coleta). Mais antiga: a referência foi reaproveitada.
DIAS_ANTES_DO_EMAIL = 2
DIAS_ANTES_MESMA_COLETA = 15


def ja_no_erp(cargas, pcs, ligadas=None):
    """{carga_id: PC} das cargas pendentes daqui que já têm PC no ERP (feita direto lá ou a partir de outro e-mail
    com a mesma carga): PC não cancelada do mesmo tomador (ou o par dele), com a referência da carga no REF_PEDIDO e
    incluída perto do e-mail (DIAS_ANTES_DO_EMAIL / DIAS_ANTES_MESMA_COLETA).
    pcs: linhas de depara.pcs_desde (uma por item). ligadas: {CODIGO: mensagem_id} das PCs que saíram de cargas daqui.
    Dentro do mesmo e-mail cada PC vale para uma carga só e a PC de uma carga irmã não conta (a Delta repete a
    solicitação em todas as coletas da planilha): primeiro a de mesma data de coleta, depois a mais antiga."""
    ligadas = ligadas or {}
    por_pc = {}
    for linha in pcs:
        pc = por_pc.setdefault(int(linha['CODIGO']), {'codigo': int(linha['CODIGO']), 'cod_tomador': linha['COD_TOMADOR'],
                                                      'incluido_em': linha['INCLUIDO_EM'] or '', 'coleta_em': linha['COLETA_EM'],
                                                      'pv': linha['PV'], 'refs': set()})
        ref_pedido = (linha['REF_PEDIDO'] or '').strip()
        pc['refs'] |= {ref_pedido} | {parte.strip() for parte in ref_pedido.split('/')}
    pcs_ordem = [pc for _, pc in sorted(por_pc.items())]
    candidatas = {}
    for carga in sorted(cargas, key=lambda c: (c['proposta'].get('coleta_data') or '9999', c['id'])):
        p, msg = carga['proposta'], carga.get('mensagem_id')
        try:
            tomadores = set(depara.Resolvedor._tomadores(tomador(p)['valor']))
            recebido = datetime.fromisoformat((carga.get('recebido_em') or carga.get('criado_em') or '')[:10])
        except (TypeError, ValueError):
            continue
        perto = (recebido - timedelta(days=DIAS_ANTES_DO_EMAIL)).date().isoformat()
        mesma_coleta = (recebido - timedelta(days=DIAS_ANTES_MESMA_COLETA)).date().isoformat()
        coleta = p.get('coleta_data')
        variantes = {v for ref in refs_da_proposta(p) for v in depara.variantes_ref(ref)}
        candidatas[carga['id']] = (msg, coleta, [
            pc for pc in pcs_ordem if pc['cod_tomador'] in tomadores and pc['refs'] & variantes and ligadas.get(pc['codigo']) != msg
            and (pc['incluido_em'] >= perto or (coleta and pc['coleta_em'] == coleta and pc['incluido_em'] >= mesma_coleta))])
    usadas = {}  # mensagem_id -> CODIGOs já dados a uma carga deste e-mail
    achadas = {}
    # 1ª passada: a PC com a mesma data de coleta; 2ª: as que sobraram, a mais antiga primeiro
    for mesma_data in (True, False):
        for carga_id, (msg, coleta, pcs_da_carga) in candidatas.items():
            if carga_id in achadas:
                continue
            pc = next((x for x in pcs_da_carga if x['codigo'] not in usadas.get(msg, ())
                       and (not mesma_data or (coleta and x['coleta_em'] == coleta))), None)
            if pc:
                usadas.setdefault(msg, set()).add(pc['codigo'])
                achadas[carga_id] = pc
    return achadas


def pendencias(proposta):
    """O que impede o cadastro (lista vazia = pode cadastrar)."""
    faltas = []
    if not tomador(proposta).get('valor'):
        faltas.append('Tomador')
    if not proposta['cod_remetente'].get('valor'):
        faltas.append('Remetente')
    if not proposta['cod_linha'].get('valor'):
        faltas.append('Linha')
    if not proposta['itens']:
        faltas.append('Itens')
    for n, item in enumerate(proposta['itens'], 1):
        if not item['cod_destinatario'].get('valor'):
            faltas.append(f'Destinatário do item {n}')
        if not item['cod_produto'].get('valor'):
            faltas.append(f'Produto do item {n}')
        if not item.get('peso_bruto'):
            faltas.append(f'Peso do item {n}')
    if proposta.get('coleta_data') and meia_noite(proposta.get('coleta_hora')):
        faltas.append('Hora da coleta (00:00 não pode)')
    # Coleta/entrega sem data não trava: vai com a data do cadastro (ver _data_hora).
    return faltas


def a_conferir(proposta):
    """Campos com sugestão de confiança média/baixa (o operador precisa olhar antes de cadastrar)."""
    nomes = []
    for chave, rotulo in (('cod_tomador', 'Tomador'), ('cod_remetente', 'Remetente'), ('cod_linha', 'Linha'), ('tipo_operacao', 'TIPO_OPERACAO'),
                          ('terminal_coleta', 'Terminal de coleta'), ('terminal_entrega', 'Terminal de entrega')):
        sugestao = proposta.get(chave) or {}
        if chave == 'cod_remetente' and remetente_e_o_tomador(proposta):
            continue
        if (sugestao.get('valor') and sugestao.get('confianca') != 'alta') or (not sugestao.get('valor') and sugestao.get('pendente')):
            nomes.append(rotulo)
    for n, item in enumerate(proposta['itens'], 1):
        sufixo = f' {n}' if len(proposta['itens']) > 1 else ''
        for chave, rotulo in (('cod_destinatario', 'Destinatário'), ('cod_produto', 'Produto')):
            if item[chave].get('valor') and item[chave].get('confianca') != 'alta':
                nomes.append(rotulo + sufixo)
    return nomes


CAMPOS_CONFIRMAVEIS = ('cod_tomador', 'cod_remetente', 'cod_linha', 'cod_frota', 'tipo_operacao', 'terminal_coleta', 'terminal_entrega')
CAMPOS_ITEM_CONFIRMAVEIS = ('cod_destinatario', 'cod_produto')


def confirmar(proposta, chaves):
    """O operador conferiu a sugestão e manteve o valor: passa a 'alta' sem trocar nada.

    chaves: 'cod_linha', 'tipo_operacao', 'i0.cod_produto', 'parecidas' (conferiu que não é repetida) ou 'todos'.
    Só mexe na proposta do banco local; devolve as chaves que de fato mudaram.
    """
    if chaves == 'todos':
        chaves = list(CAMPOS_CONFIRMAVEIS) + ['parecidas'] + [
            f'i{n}.{c}' for n in range(len(proposta['itens'])) for c in CAMPOS_ITEM_CONFIRMAVEIS]
    mudou = []
    for chave in chaves or []:
        if chave == 'parecidas':
            if proposta.get('parecidas') and not proposta.get('parecidas_conferidas'):
                proposta['parecidas_conferidas'] = True
                mudou.append(chave)
            continue
        indice, _, campo = chave.partition('.') if chave.startswith('i') and '.' in chave else ('', '', chave)
        if indice:
            if campo not in CAMPOS_ITEM_CONFIRMAVEIS or not indice[1:].isdigit() or int(indice[1:]) >= len(proposta['itens']):
                continue
            sugestao = proposta['itens'][int(indice[1:])].get(campo)
        elif campo in CAMPOS_CONFIRMAVEIS:
            sugestao = proposta.get(campo)
        else:
            continue
        if sugestao and sugestao.get('valor') not in (None, '') and sugestao.get('confianca') != 'alta':
            sugestao['confianca'] = 'alta'
            sugestao['conferido'] = True
            mudou.append(chave)
        elif sugestao and sugestao.get('pendente'):  # terminal citado no e-mail: conferiu e fica sem
            sugestao['pendente'] = False
            sugestao['conferido'] = True
            mudou.append(chave)
    return mudou


def confirmar_tudo(proposta):
    """Ao cadastrar, o que o operador viu e manteve passa a valer como confirmado."""
    for chave in CAMPOS_CONFIRMAVEIS:
        if (proposta.get(chave) or {}).get('valor'):
            proposta[chave]['confianca'] = 'alta'
        if proposta.get(chave):
            proposta[chave]['pendente'] = False
    for item in proposta['itens']:
        for chave in ('cod_destinatario', 'cod_produto'):
            if item[chave].get('valor'):
                item[chave]['confianca'] = 'alta'


# ----------------------------------------------------------------------------------------------
# Gravação
# ----------------------------------------------------------------------------------------------
def _data_hora(data, hora, agora):
    # O painel do ERP não mostra PC sem data: o que faltar no e-mail vai com a data/hora do
    # cadastro, e o operador corrige no ERP se precisar.
    return datetime.strptime(f"{data or agora.strftime('%Y-%m-%d')} {hora or agora.strftime('%H:%M')}", '%Y-%m-%d %H:%M')


def _codigo(valor):
    return int(valor) if valor not in (None, '') else None


def _texto(valor, tamanho):
    valor = (str(valor).strip() if valor is not None else '')
    return valor[:tamanho] or None


def linhas_para_gravar(proposta, resolvedor, usuario, agora=None, veiculo=None):
    """(dict PROGRAMACAO_CARGA sem CODIGO, [dict ITEM_PROG_CARGA sem ID_ITEM_PC/CODIGO]) prontos para o INSERT.

    Com veículo (PV junto), a PC já vai alocada e com a placa; sem veículo, ALOCADO = 'N', como o ERP
    deixa a PC que ainda não tem PV (antes vinha copiado da última PC do remetente, quase sempre 'S').
    """
    agora = (agora or datetime.now()).replace(second=0, microsecond=0)
    cod_remetente = int(proposta['cod_remetente']['valor'])
    cod_tomador = int(tomador(proposta)['valor'])
    cod_linha = str(proposta['cod_linha']['valor']).upper()
    linha = resolvedor.dados_linha(cod_linha)
    if not linha:
        raise ValueError(f'Linha {cod_linha} não existe no ERP.')
    modelo, _ = resolvedor.modelo_prc(cod_tomador, cod_linha, cod_remetente)
    remetente, cliente = resolvedor.cliente(cod_remetente), resolvedor.cliente(cod_tomador)
    usuario = usuario.upper()[:20]

    prc = {**ZEROS_PROGRAMACAO_CARGA, **modelo}
    prc.update({
        'COD_FILIAL': COD_FILIAL, 'COD_REMETENTE': cod_remetente, 'COD_TOMADOR': cod_tomador, 'COD_LINHA': cod_linha,
        'COD_REGIAO': _texto(linha.get('COD_REGIAO'), 10),
        'COD_FROTA': int(proposta['cod_frota']['valor']) if proposta['cod_frota'].get('valor') else None,
        'DATA_REFERENCIA': agora,
        'COLETA_EM': _data_hora(proposta.get('coleta_data'), proposta.get('coleta_hora'), agora),
        # entrega sem data: igual à coleta (nunca antes dela)
        'ENTREGA_EM': (_data_hora(proposta.get('entrega_data'), proposta.get('entrega_hora'), agora) if proposta.get('entrega_data')
                   else _data_hora(proposta.get('coleta_data'), proposta.get('coleta_hora'), agora)),
        'SITUACAO': 'D', 'PLACA': (veiculo or {}).get('placa') or None, 'ALOCADO': 'S' if veiculo else 'N',
        'MUN_REMETENTE': remetente['COD_MUNICIPIO'] if remetente else None,
        'MUN_TOMADOR': cliente['COD_MUNICIPIO'] if cliente else None,
        'OBSERVACOES': _texto(proposta.get('observacoes'), 1000),
        'TIPO_OPERACAO': _texto((proposta.get('tipo_operacao') or {}).get('valor'), 20),
        'TERMINAL_COLETA': _codigo((proposta.get('terminal_coleta') or {}).get('valor')),
        'TERMINAL_ENTREGA': _codigo((proposta.get('terminal_entrega') or {}).get('valor')),
        'ALTERADO_EM': agora, 'ALTERADO_POR': usuario, 'INCLUIDO_EM': agora, 'INCLUIDO_POR': usuario,
    })

    iprs = []
    for item in proposta['itens']:
        cod_destinatario = int(item['cod_destinatario']['valor'])
        cod_produto = int(item['cod_produto']['valor'])
        destino = resolvedor.cliente(cod_destinatario)
        modelo_item = resolvedor.modelo_ipr(cod_tomador, cod_produto)
        peso = round(float(item['peso_bruto']), 4)
        iprs.append({
            **ZEROS_ITEM_PROG_CARGA,
            'COD_FILIAL': COD_FILIAL, 'COD_PRODUTO': cod_produto, 'COD_DESTINATARIO': cod_destinatario,
            'MUN_DESTINO': destino['COD_MUNICIPIO'] if destino else None,
            'ESPECIE_VOLUME': _texto(item.get('especie_volume') or modelo_item.get('ESPECIE_VOLUME'), 20),
            'NATUREZA': _texto(modelo_item.get('NATUREZA'), 40),
            'CUBAGEM': (modelo_item.get('CUBAGEM') or 'N')[:1],
            'QTD_VOLUMES': int(item['qtd_volumes']) if item.get('qtd_volumes') else None,
            'PESO_BRUTO': peso, 'PESO_CALCULO': peso, 'PESO_CUBADO': 0,
            'REF_PEDIDO': _texto(item.get('ref_pedido'), 240) or '-',
            'TERMINAL_COLETA': prc['TERMINAL_COLETA'], 'TERMINAL_ENTREGA': prc['TERMINAL_ENTREGA'],  # o ERP repete os terminais no item
            'SITUACAO': 'D', 'ALTERADO_EM': agora, 'ALTERADO_POR': usuario, 'INCLUIDO_EM': agora, 'INCLUIDO_POR': usuario,
        })
    return prc, iprs


def _insert(cur, tabela, linha):
    colunas = list(linha)
    cur.execute(f"INSERT INTO {tabela} ({', '.join(colunas)}) VALUES ({', '.join('?' * len(colunas))})",
                [linha[c] for c in colunas])


def gravar(conn, proposta, resolvedor, usuario, aceitas=(), veiculo=None):
    """Insere a programação (e a PV, se veio o veículo) e devolve (CODIGO da PC, COD_PV ou None).

    Referência que já existe em outra PC só passa se o operador viu e aceitou aquela PC na tela
    (`aceitas` = CODIGOs): a referência não é chave (documento antigo pode repetir). Uma PC nova com a
    mesma referência, que ele não viu, recusa.
    """
    aceitas = {int(c) for c in aceitas or ()}
    agora = datetime.now().replace(second=0, microsecond=0)
    prc, iprs = linhas_para_gravar(proposta, resolvedor, usuario, agora, veiculo)
    ultimo_erro = None
    for _ in range(TENTATIVAS):
        cur = conn.cursor()
        try:
            # A trava vem antes da checagem: dois cadastros simultâneos da mesma referência ficam em
            # fila aqui, e o segundo já enxerga a programação gravada pelo primeiro.
            cur.execute("SELECT ISNULL(MAX(CODIGO), 0) + 1 FROM PROGRAMACAO_CARGA WITH (UPDLOCK, HOLDLOCK) WHERE COD_FILIAL = ?", COD_FILIAL)
            codigo = cur.fetchone()[0]
            duplicadas = [d for d in verificar_duplicadas(proposta, resolvedor) if int(d['CODIGO']) not in aceitas]
            if duplicadas:
                raise ValueError('Já existe programação com esta referência: ' +
                                 ', '.join(str(d['CODIGO']) for d in duplicadas))
            _insert(cur, 'PROGRAMACAO_CARGA', {**prc, 'CODIGO': codigo})
            cur.execute("SELECT ISNULL(MAX(ID_ITEM_PC), 0) FROM ITEM_PROG_CARGA WITH (UPDLOCK, HOLDLOCK)")
            id_item_pc = cur.fetchone()[0]
            gravados = []
            for item in iprs:
                id_item_pc += 1
                linha = {**item, 'ID_ITEM_PC': id_item_pc, 'CODIGO': codigo}
                _insert(cur, 'ITEM_PROG_CARGA', linha)
                gravados.append(linha)
            cod_pv = _inserir_pv(cur, {**prc, 'CODIGO': codigo}, gravados, veiculo, usuario, agora) if veiculo else None
            conn.commit()
            return codigo, cod_pv
        except pyodbc.IntegrityError as erro:  # outro cadastro pegou o mesmo número
            conn.rollback()
            ultimo_erro = erro
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
    raise RuntimeError(f'Não consegui numerar a programação depois de {TENTATIVAS} tentativas: {ultimo_erro}')


# ----------------------------------------------------------------------------------------------
# Programação de veículo (PV)
# ----------------------------------------------------------------------------------------------
def saida_da_pv(veiculo, prc):
    """Saída escolhida pelo operador; sem escolha, a coleta da PC (COLETA_EM)."""
    if veiculo.get('saida_data') and veiculo.get('saida_hora'):
        return datetime.strptime(f"{veiculo['saida_data']} {veiculo['saida_hora']}", '%Y-%m-%d %H:%M')
    return prc['COLETA_EM']


def linhas_pv(prc, iprs, veiculo, usuario, agora):
    """(dict PROGRAMACAO_VEICULO sem COD_PV, [dict ITEM_PROG_VEICULO sem ID_ITEM_PV/COD_PV, com '_ID_ITEM_PC']) a partir da PC gravada.

    prc/iprs: as linhas da PROGRAMACAO_CARGA/ITEM_PROG_CARGA como estão no ERP (com CODIGO e ID_ITEM_PC).
    """
    if not veiculo.get('placa') or veiculo.get('cod_motorista') in (None, ''):
        raise ValueError('Para gerar a PV falta a placa ou o motorista.')
    usuario = usuario.upper()[:20]
    saida = saida_da_pv(veiculo, prc)
    cod_regiao = re.sub(r'\D', '', str(prc.get('COD_REGIAO') or ''))
    primeiro = iprs[0] if iprs else {}
    lpr = {
        **ZEROS_PROGRAMACAO_VEICULO,
        'COD_FILIAL': COD_FILIAL, 'COD_PADRAO': prc.get('COD_PADRAO') or 1,
        'PLACA': veiculo['placa'], 'PLACA_CARRETA': veiculo.get('placa_carreta') or None, 'COD_MOT_PV': int(veiculo['cod_motorista']),
        'COD_LINHA': prc['COD_LINHA'], 'COD_TOMADOR': prc['COD_TOMADOR'], 'COD_REMETENTE': prc['COD_REMETENTE'], 'COD_DESTINATARIO': primeiro.get('COD_DESTINATARIO'),
        'FILIAL_ORIGEM': COD_FILIAL, 'FILIAL_DESTINO': COD_FILIAL, 'FILIAL_PC': prc.get('COD_FILIAL') or COD_FILIAL, 'COD_PC': prc['CODIGO'],
        # O ERP grava chegada = previsão = saída ao gerar; o operador ajusta no ERP se precisar.
        'SAIDA_EM': saida, 'CHEGADA_EM': saida, 'PREVISAO_CHEGADA': saida,
        'SITUACAO': 'D', 'CADASTRADO_EM': agora, 'ALTERADO_EM': agora, 'ALTERADO_POR': usuario, 'INCLUIDO_EM': agora, 'INCLUIDO_POR': usuario,
        'OPCAO_02': prc.get('OPCAO_02') or 'N', 'OPCAO_08': prc.get('OPCAO_08') or 'N', 'OPCAO_15': prc.get('OPCAO_15') or 'N',
        'OPCAO_22': 'N', 'OPCAO_23': 'N', 'OPCAO_24': 'N', 'OPCAO_12': prc.get('OPCAO_12'),
        'COD_REGIAO': int(cod_regiao) if cod_regiao else None, 'TERMINAL_COLETA': prc.get('TERMINAL_COLETA'), 'TERMINAL_ENTREGA': prc.get('TERMINAL_ENTREGA'),
        'REF_PEDIDO': primeiro.get('REF_PEDIDO'),
        # OBSERVACOES fica vazio: é onde o bot do WhatsApp marca o envio ("ENV ...").
        'OBSERVACOES': None, 'AVISO_WPP': 'OK' if veiculo.get('whatsapp') else None,
    }
    ilps = []
    for item in iprs:
        ilp = {c: item.get(c) for c in CAMPOS_ILP}
        ilp.update({'FILIAL_DA_PV': COD_FILIAL, 'QTD_VOLUMES': int(item.get('QTD_VOLUMES') or 0), 'CUBAGEM': '0', 'COD_FISCAL': 0,
                    'SITUACAO': 'D', 'ALTERADO_EM': agora, 'ALTERADO_POR': usuario, 'INCLUIDO_EM': agora, 'INCLUIDO_POR': usuario,
                    '_ID_ITEM_PC': item['ID_ITEM_PC']})
        ilps.append(ilp)
    return lpr, ilps


def _inserir_pv(cur, prc, iprs, veiculo, usuario, agora):
    """INSERTs da PV dentro da transação aberta pelo chamador; devolve o COD_PV."""
    lpr, ilps = linhas_pv(prc, iprs, veiculo, usuario, agora)
    usuario = lpr['INCLUIDO_POR']
    cur.execute("SELECT ISNULL(MAX(COD_PV), 0) + 1 FROM PROGRAMACAO_VEICULO WITH (UPDLOCK, HOLDLOCK) WHERE COD_FILIAL = ?", COD_FILIAL)
    cod_pv = cur.fetchone()[0]
    _insert(cur, 'PROGRAMACAO_VEICULO', {**lpr, 'COD_PV': cod_pv})
    cur.execute("SELECT ISNULL(MAX(ID_ITEM_PV), 0) FROM ITEM_PROG_VEICULO WITH (UPDLOCK, HOLDLOCK)")
    id_item_pv = cur.fetchone()[0]
    for ilp in ilps:
        id_item_pv += 1
        id_item_pc = ilp.pop('_ID_ITEM_PC')
        _insert(cur, 'ITEM_PROG_VEICULO', {**ilp, 'ID_ITEM_PV': id_item_pv, 'COD_PV': cod_pv})
        _insert(cur, 'VINCULO_ITEM_PV', {'ID_ITEM_PC': id_item_pc, 'ID_DOC': id_item_pv, 'TIPO_DOC': 'V', 'INCLUIDO_EM': agora, 'ALTERADO_EM': agora,
                                'INCLUIDO_POR': usuario, 'ALTERADO_POR': usuario})
    _insert(cur, 'VINCULO_PC_PV', {'TIPO_DOC': 'V', 'TIPO_PROG': 'C', 'COD_DOC': cod_pv, 'FILIAL_DOC': COD_FILIAL, 'COD_PROG': prc['CODIGO'],
                            'FILIAL_PROG': prc.get('COD_FILIAL') or COD_FILIAL, 'TEMPORARIO': 'N', 'ALTERADO_POR': usuario, 'ORIGEM_VINCULO': ORIGEM_VINCULO,
                            'ALTERADO_EM': agora, 'INCLUIDO_EM': agora, 'INCLUIDO_POR': usuario})
    cur.execute("UPDATE PROGRAMACAO_CARGA SET ALOCADO = 'S', PLACA = ? WHERE COD_FILIAL = ? AND CODIGO = ?",
                veiculo['placa'], prc.get('COD_FILIAL') or COD_FILIAL, prc['CODIGO'])
    return cod_pv


_COLUNAS_PC = ('COD_FILIAL', 'CODIGO', 'COD_PADRAO', 'COD_LINHA', 'COD_TOMADOR', 'COD_REMETENTE', 'COD_REGIAO', 'OPCAO_02', 'OPCAO_08', 'OPCAO_15',
               'OPCAO_12', 'TERMINAL_COLETA', 'TERMINAL_ENTREGA', 'COLETA_EM', 'SITUACAO')


def _dicts(cur):
    colunas = [c[0] for c in cur.description]
    return [dict(zip(colunas, r)) for r in cur.fetchall()]


def pc_para_pv(cur, codigo_prc):
    """(PROGRAMACAO_CARGA, [ITEM_PROG_CARGA]) da PC como está agora no ERP, travada até o fim da transação.

    Recusa PC cancelada/baixada, já com PV ou sem itens.
    """
    cur.execute(f"SELECT {', '.join(_COLUNAS_PC)} FROM PROGRAMACAO_CARGA WITH (UPDLOCK, HOLDLOCK) WHERE COD_FILIAL = ? AND CODIGO = ?",
                COD_FILIAL, int(codigo_prc))
    pcs = _dicts(cur)
    if not pcs:
        raise ValueError(f'A PC {codigo_prc} não existe no ERP.')
    prc = pcs[0]
    if (prc['SITUACAO'] or '').strip() != 'D':
        raise ValueError(f"A PC {codigo_prc} não está mais cadastrada (situação {(prc['SITUACAO'] or '').strip()}): "
                         'não dá para gerar a PV.')
    cur.execute("SELECT TOP 1 COD_PV FROM PROGRAMACAO_VEICULO WITH (UPDLOCK, HOLDLOCK) WHERE FILIAL_PC = ? AND COD_PC = ? AND SITUACAO <> 'C'",
                COD_FILIAL, int(codigo_prc))
    existente = cur.fetchone()
    if existente:
        raise ValueError(f'A PC {codigo_prc} já tem a PV {existente[0]}.')
    cur.execute(f"SELECT ID_ITEM_PC, COD_DESTINATARIO, {', '.join(CAMPOS_ILP)} FROM ITEM_PROG_CARGA WHERE COD_FILIAL = ? AND CODIGO = ? ORDER BY ID_ITEM_PC",
                COD_FILIAL, int(codigo_prc))
    iprs = _dicts(cur)
    if not iprs:
        raise ValueError(f'A PC {codigo_prc} não tem itens: gere a PV pelo ERP.')
    return prc, iprs


def gerar_pv(conn, codigo_prc, veiculo, usuario):
    """PV para uma PC que já está no ERP (cadastrada antes sem placa). Devolve o COD_PV."""
    ultimo_erro = None
    for _ in range(TENTATIVAS):
        cur = conn.cursor()
        try:
            prc, iprs = pc_para_pv(cur, codigo_prc)
            cod_pv = _inserir_pv(cur, prc, iprs, veiculo, usuario, datetime.now().replace(second=0, microsecond=0))
            conn.commit()
            return cod_pv
        except pyodbc.IntegrityError as erro:  # outra PV pegou o mesmo número
            conn.rollback()
            ultimo_erro = erro
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
    raise RuntimeError(f'Não consegui numerar a PV depois de {TENTATIVAS} tentativas: {ultimo_erro}')


def marcar_whatsapp(conn, cod_pv, usuario):
    """AVISO_WPP = 'OK' numa PV que ainda não tinha (a trigger põe na fila do bot). True se marcou."""
    cur = conn.cursor()
    try:
        cur.execute("""UPDATE PROGRAMACAO_VEICULO SET AVISO_WPP = 'OK', ALTERADO_EM = ?, ALTERADO_POR = ?
                        WHERE COD_FILIAL = ? AND COD_PV = ? AND SITUACAO = 'D'
                          AND REPLACE(UPPER(ISNULL(AVISO_WPP, '')), ' ', '') <> 'OK'""",
                    datetime.now().replace(second=0, microsecond=0), usuario.upper()[:20], COD_FILIAL, int(cod_pv))
        marcou = cur.rowcount == 1
        conn.commit()
        return marcou
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
