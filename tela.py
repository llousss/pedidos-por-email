"""Visão da tela da mensagem: o que o e-mail pediu -> o que vai para o ERP -> o que falta decidir.

Funções puras sobre a proposta salva no SQLite (nada aqui consulta o ERP): situação de cada
carga, motivos em linguagem simples, pares "no e-mail -> vai para o ERP" com a origem de cada
valor, e o corpo do e-mail dividido em trechos por carga. Usado pelo template e pelos endpoints JSON.
"""
import re
from datetime import date, datetime, timedelta

import programacao
import veiculo as vei
from extratores import alfa_ot
from extratores.modelo import localizar_trecho, normalizar, numero_br

CORES = 6  # o template tem 6 cores de carga; a 7ª repete a 1ª

ROTULO_SITUACAO = {
    'pronta': 'Pronta', 'conferir': 'Conferir', 'falta': 'Falta dado', 'duplicada': 'Ref. já existe',
    'cadastrada': 'Cadastrada', 'descartada': 'Descartada', 'gravando': 'Gravando…',
}
ICONE_SITUACAO = {'pronta': '✓', 'conferir': '!', 'falta': '✕', 'duplicada': '⚠', 'cadastrada': '✓',
                  'descartada': '–', 'gravando': '…'}


# ----------------------------------------------------------------------------------------------
# Formatação
# ----------------------------------------------------------------------------------------------
def peso(valor):
    if valor in (None, ''):
        return ''
    texto = f'{float(valor):,.3f}'.rstrip('0').rstrip('.')
    return texto.replace(',', 'X').replace('.', ',').replace('X', '.') + ' kg'


def data_hora(data, hora=None, ano=False):
    if not data:
        return ''
    try:
        d = datetime.strptime(data, '%Y-%m-%d')
    except (TypeError, ValueError):
        return str(data)
    texto = d.strftime('%d/%m/%Y' if ano else '%d/%m')
    return f'{texto} {hora}' if hora else texto


def quando(iso):
    """'2026-10-02 18:42' -> ('02/10/2026 18:42', dias atrás)."""
    try:
        d = datetime.fromisoformat(str(iso)[:16])
    except (TypeError, ValueError):
        return str(iso or ''), None
    return d.strftime('%d/%m/%Y %H:%M'), (datetime.now() - d).days


def _partes_rotulo(rotulo):
    """'2601 · PIAGRO AGRO SA — ARAXA/MG' -> ('2601', 'PIAGRO AGRO SA', 'ARAXA/MG')."""
    rotulo = (rotulo or '').strip()
    codigo, _, resto = rotulo.partition(' · ') if ' · ' in rotulo else ('', '', rotulo)
    nome, _, cidade = resto.partition(' — ')
    return codigo, nome.strip(), cidade.strip()


# ----------------------------------------------------------------------------------------------
# Origem do valor: E-mail, Histórico, Regra, IA, Você
# ----------------------------------------------------------------------------------------------
ORIGENS = {
    'email': ('✉', 'E-mail'), 'historico': ('◷', 'Histórico'), 'regra': ('⚙', 'Regra'),
    'ia': ('✦', 'IA'), 'voce': ('✎', 'Você'), 'nenhum': ('', '—'),
}


def _origem(tipo, rotulo=None, detalhe=''):
    icone, padrao = ORIGENS[tipo]
    return {'tipo': tipo, 'icone': icone, 'rotulo': rotulo or padrao, 'detalhe': detalhe}


def classificar_origem(sugestao, extrator=None):
    """Origem de uma sugestão do de-para (texto livre do depara.py) num dos 5 tipos da legenda."""
    texto = (sugestao or {}).get('origem') or ''
    t = texto.lower()
    if t in ('escolhido na tela', 'apagado na tela'):
        return _origem('voce', detalhe='Escolhido por você nesta tela')
    if not (sugestao or {}).get('valor') and not t.startswith('escolhido'):
        return _origem('nenhum', detalhe=texto)
    if t.startswith('já confirmado antes'):
        return _origem('historico', 'Já usado', 'Já confirmado antes por um operador para este mesmo texto do e-mail')
    if t.startswith('histórico') or t.startswith('produto mais usado'):
        proporcao = re.search(r'\((\d+) de (\d+)\)', texto)
        if proporcao and int(proporcao.group(2)):
            pct = round(100 * int(proporcao.group(1)) / int(proporcao.group(2)))
            return _origem('historico', f'Histórico {pct}%', f'{texto[:1].upper()}{texto[1:]}: '
                           f'{proporcao.group(1)} de {proporcao.group(2)} programações')
        vezes = re.search(r'\((\d+) programa', texto)
        if vezes:
            return _origem('historico', f'Histórico · {vezes.group(1)}×', f'Histórico do cliente: {vezes.group(1)} programações')
        if 'parecido' in t:
            return _origem('historico', 'Histórico · parecido', 'Histórico do cliente: descricaoção parecida com a do e-mail')
        pct = re.search(r'(\d+)%', texto)
        return _origem('historico', f'Histórico {pct.group(1)}%' if pct else 'Histórico', texto)
    if 'no e-mail' in t or t == 'remetente do e-mail':
        return _origem('ia' if extrator == 'ia' else 'email', detalhe=texto + (' (lido pela IA)' if extrator == 'ia' else ''))
    return _origem('regra', detalhe=texto[:1].upper() + texto[1:])


def _origem_texto(valor_email, valor_atual, extrator, detalhe=''):
    """Origem de um valor copiado do e-mail (data, peso...): do e-mail/IA, ou editado por você."""
    if _igual(valor_email, valor_atual):
        if valor_atual in (None, ''):
            return _origem('nenhum')
        return _origem('ia' if extrator == 'ia' else 'email', detalhe=detalhe or
                       ('Lido do e-mail pela IA' if extrator == 'ia' else 'Lido do e-mail'))
    return _origem('voce', detalhe='Alterado por você nesta tela')


def _igual(a, b):
    if a in (None, '') and b in (None, ''):
        return True
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a).strip() == str(b).strip()


# ----------------------------------------------------------------------------------------------
# Situação da carga
# ----------------------------------------------------------------------------------------------
def situacao(carga):
    """pronta | conferir | falta | duplicada | cadastrada | descartada | gravando."""
    if carga['status'] != 'pendente':
        return carga['status']
    proposta = carga['proposta']
    if programacao.pendencias(proposta):
        return 'falta'
    if proposta.get('duplicadas'):
        return 'duplicada'
    if programacao.a_conferir(proposta) or (proposta.get('parecidas') and not proposta.get('parecidas_conferidas')):
        return 'conferir'
    return 'pronta'


def motivos(proposta):
    """Por que a carga pede atenção, em frases curtas."""
    saida = [f'Falta: {f}' for f in programacao.pendencias(proposta)]
    rotulos = {'cod_tomador': 'Tomador', 'cod_remetente': 'Remetente', 'cod_linha': 'Linha', 'tipo_operacao': 'TIPO_OPERACAO',
               'terminal_coleta': 'Terminal de coleta', 'terminal_entrega': 'Terminal de entrega'}
    for chave, rotulo in rotulos.items():
        sugestao = proposta.get(chave) or {}
        if chave == 'cod_remetente' and programacao.remetente_e_o_tomador(proposta):
            continue
        if sugestao.get('valor') and sugestao.get('confianca') != 'alta':
            saida.append(f'{rotulo}: {_motivo(sugestao)}')
        elif not sugestao.get('valor') and sugestao.get('pendente'):
            saida.append(f"{rotulo}: {sugestao.get('origem')}")
    varios = len(proposta['itens']) > 1
    for n, item in enumerate(proposta['itens'], 1):
        for chave, rotulo in (('cod_destinatario', 'Destinatário'), ('cod_produto', 'Produto')):
            if item[chave].get('valor') and item[chave].get('confianca') != 'alta':
                saida.append(f'{rotulo}{f" do item {n}" if varios else ""}: {_motivo(item[chave])}')
    if proposta.get('parecidas') and not proposta.get('parecidas_conferidas'):
        codigos = ', '.join(f"PC {d['CODIGO']}" + (f" (PV {d['PV']})" if d.get('PV') else '') for d in proposta['parecidas'])
        saida.append(f'Possível repetida: {codigos} tem o mesmo destinatário e peso parecido nos últimos dias')
    return saida


def _motivo(sugestao):
    origem = classificar_origem(sugestao)
    textos = {
        'historico': 'veio do histórico, mas sem certeza' if 'parecido' not in origem['rotulo']
                     else 'veio do histórico por nome parecido',
        'regra': f'sugerido pela regra ({(sugestao.get("origem") or "").lower()})',
    }
    return textos.get(origem['tipo'], (sugestao.get('origem') or 'confira'))


# ----------------------------------------------------------------------------------------------
# Pares "no e-mail -> vai para o ERP"
# ----------------------------------------------------------------------------------------------
def _par(chave, campo, email, erp, origem, estado, editor, valor=None, candidatos=None, extra=None, principal=True):
    return {'chave': chave, 'campo': campo, 'email': email or '—', 'erp': erp, 'origem': origem,
            'estado': estado, 'editor': editor, 'valor': valor, 'candidatos': candidatos or [],
            'extra': extra or {}, 'principal': principal, 'limpavel': False}


def _estado_sugestao(sugestao, obrigatorio=True):
    if not (sugestao or {}).get('valor'):
        if (sugestao or {}).get('pendente'):  # o e-mail cita um local que ninguém conferiu ainda
            return 'confira'
        return 'falta' if obrigatorio else 'vazio'
    return 'ok' if sugestao.get('confianca') == 'alta' else 'confira'


def _par_sugestao(chave, campo, email, sugestao, editor, extrator, obrigatorio=True, principal=True):
    sugestao = sugestao or {}
    origem = classificar_origem(sugestao, extrator)
    if sugestao.get('conferido'):
        origem['detalhe'] = (origem['detalhe'] + ' · conferido por você').strip(' ·')
    par = _par(chave, campo, email, sugestao.get('rotulo') or ('' if sugestao.get('valor') is None else str(sugestao['valor'])),
               origem, _estado_sugestao(sugestao, obrigatorio), editor, sugestao.get('valor'),
               sugestao.get('candidatos'), principal=principal)
    # Opcional que veio preenchido (terminal, veículo, TIPO_OPERACAO): o operador pode deixar em branco com um clique.
    par['limpavel'] = not obrigatorio and sugestao.get('valor') not in (None, '')
    return par


def _cidade_uf(cidade, uf):
    return '/'.join(x for x in (cidade, uf) if x)


def _quando_erp(data, hora, pendente, entrega=False):
    """Texto de coleta/entrega na tela, com o que vai no lugar do que faltou (programacao._data_hora)."""
    texto = data_hora(data, hora, ano=True)
    if (data and hora) or not pendente:  # já gravada: pode ter ido em branco (regra antiga)
        return texto + (' · sem hora no e-mail' if data and not hora else '')
    if data:
        return f'{texto} · sem hora: vai com a hora do cadastro'
    if entrega:
        return 'sem data: vai igual à coleta'
    return (f'{hora} · ' if hora else '') + f"sem data: vai com a data{'' if hora else ' e hora'} do cadastro"


def pares(carga, extrator):
    """Lista de campos da carga com o valor no e-mail, o valor que será gravado e a origem."""
    p, e = carga['proposta'], carga.get('extraido') or {}
    pe = p.get('email') or {}
    itens_e = e.get('itens') or []
    saida = []
    varios = len(p['itens']) > 1
    for n, item in enumerate(p['itens']):
        ie = item.get('email') or {}
        ix = itens_e[n] if n < len(itens_e) else {}
        sufixo = f' {n + 1}' if varios else ''
        destino_email = ' · '.join(x for x in (ie.get('destinatario_nome'), _cidade_uf(ie.get('destinatario_cidade'), ie.get('destinatario_uf'))) if x)
        if ie.get('entrega_cidade'):
            destino_email += f' (entrega em {ie["entrega_cidade"]})'
        saida.append(_par_sugestao(f'i{n}.cod_destinatario', f'Destinatário{sufixo}', destino_email, item['cod_destinatario'], 'busca:cliente', extrator))
        produto_email = ' - '.join(x for x in (ie.get('material_codigo'), ie.get('material_descricao')) if x)
        saida.append(_par_sugestao(f'i{n}.cod_produto', f'Produto{sufixo}', produto_email, item['cod_produto'], 'busca:produto', extrator))

        carga_email = ' · '.join(x for x in (peso(ix.get('peso_kg')),
                                              f"{ix['quantidade']} vol." if ix.get('quantidade') else '',
                                              ix.get('especie') or '') if x)
        carga_erp = ' · '.join(x for x in (peso(item.get('peso_bruto')), f"{item['qtd_volumes']} vol." if item.get('qtd_volumes') else '',
                                                item.get('especie_volume') or '') if x)
        qtd_volumes_esperado = item['qtd_volumes_auto'] if 'qtd_volumes_auto' in item else ix.get('quantidade')
        mudou = not (_igual(ix.get('peso_kg'), item.get('peso_bruto')) and _igual(qtd_volumes_esperado, item.get('qtd_volumes')))
        if mudou:
            origem_carga = _origem('voce', detalhe='Alterado por você nesta tela')
        elif item.get('peso_bruto') is None:
            origem_carga = _origem('nenhum')
        else:
            detalhe = 'Peso do e-mail'
            if ix.get('quantidade') and extrator == 'alfa_ot':
                detalhe += '; volumes = peso ÷ peso da embalagem na descricaoção'
            if item.get('especie_volume') and not ix.get('especie'):
                detalhe += '; espécie da última programação deste produto'
            if item.get('regra_volumes'):
                detalhe += f"; volumes = {item['regra_volumes']} (tambor vai em pallet de 4)"
            origem_carga = _origem('ia' if extrator == 'ia' else 'email', detalhe=detalhe)
        saida.append(_par(f'i{n}.carga', f'Peso · volumes{sufixo}', carga_email, carga_erp, origem_carga,
                          'falta' if not item.get('peso_bruto') else 'info', 'carga',
                          extra={'peso_bruto': item.get('peso_bruto'), 'qtd_volumes': item.get('qtd_volumes'), 'especie_volume': item.get('especie_volume') or ''}))

    pendente = carga.get('status', 'pendente') == 'pendente'
    coleta_erp = _quando_erp(p.get('coleta_data'), p.get('coleta_hora'), pendente)
    meia_noite = bool(p.get('coleta_data')) and programacao.meia_noite(p.get('coleta_hora'))
    if meia_noite:
        coleta_erp += ' · 00:00 não pode: informe a hora da coleta (ou apague a hora)'
    saida.append(_par('coleta', 'Coleta', data_hora(e.get('coleta_data'), e.get('coleta_hora')),
                      coleta_erp,
                      _origem_texto(data_hora(e.get('coleta_data'), e.get('coleta_hora')), data_hora(p.get('coleta_data'), p.get('coleta_hora')), extrator),
                      'falta' if meia_noite and pendente else 'info', 'data',
                      extra={'data': p.get('coleta_data') or '', 'hora': p.get('coleta_hora') or '', 'prefixo': 'coleta'}))
    saida.append(_par('entrega', 'Entrega', data_hora(e.get('entrega_data'), e.get('entrega_hora')),
                      _quando_erp(p.get('entrega_data'), p.get('entrega_hora'), pendente, entrega=True),
                      _origem_texto(data_hora(e.get('entrega_data'), e.get('entrega_hora')), data_hora(p.get('entrega_data'), p.get('entrega_hora')), extrator),
                      'info', 'data',
                      extra={'data': p.get('entrega_data') or '', 'hora': p.get('entrega_hora') or '', 'prefixo': 'entrega'}))
    coleta_local = ' · '.join(x for x in (pe.get('coleta_nome'), _cidade_uf(pe.get('coleta_cidade'), pe.get('coleta_uf'))) if x)
    terminal_email = ' · '.join(x for x in (pe.get('entrega_terminal_nome'), pe.get('entrega_terminal_cidade')) if x)
    for chave, campo, email in (('terminal_coleta', 'Terminal de coleta', coleta_local), ('terminal_entrega', 'Terminal de entrega', terminal_email)):
        sugestao = p.get(chave) or {}
        saida.append(_par_sugestao(chave, campo, email, sugestao, 'busca:terminal', extrator, obrigatorio=False,
                                   principal=bool(sugestao.get('valor') or sugestao.get('pendente'))))
    saida.append(_par_sugestao('cod_frota', 'Veículo', pe.get('tipo_veiculo') or e.get('tipo_veiculo'), p.get('cod_frota'),
                               'frota', extrator, obrigatorio=False))
    saida.append(_par_sugestao('tipo_operacao', 'TIPO_OPERACAO', '', p.get('tipo_operacao'), 'tipo_operacao', extrator, obrigatorio=False))

    coleta_email = ' · '.join(x for x in (pe.get('coleta_nome'), _cidade_uf(pe.get('coleta_cidade'), pe.get('coleta_uf'))) if x)
    # Tomador = cliente do e-mail (quem paga); remetente = quem entrega a carga (o fornecedor, se a coleta é nele).
    tomador = programacao.tomador(p)
    remetente = _par_sugestao('cod_remetente', 'Remetente', coleta_email, p.get('cod_remetente'), 'busca:cliente', extrator,
                              principal='cod_tomador' in p and not programacao.remetente_e_o_tomador(p))
    if programacao.remetente_e_o_tomador(p):  # coleta no próprio cliente: quem confere é o tomador
        remetente.update(estado='info', origem={**remetente['origem'], 'detalhe': 'O próprio tomador (coleta no cliente)'})
    saida.append(remetente)
    if 'cod_tomador' in p:
        saida.append(_par_sugestao('cod_tomador', 'Tomador', 'cliente do e-mail', tomador, 'busca:cliente', extrator, principal=False))
    primeiro = (p['itens'][0].get('email') or {}) if p['itens'] else {}
    rota = ' → '.join(x for x in (pe.get('coleta_cidade'), primeiro.get('entrega_cidade') or primeiro.get('destinatario_cidade')) if x)
    saida.append(_par_sugestao('cod_linha', 'Linha', rota, p.get('cod_linha'), 'busca:linha', extrator, principal=False))
    for n, item in enumerate(p['itens']):
        ix = itens_e[n] if n < len(itens_e) else {}
        saida.append(_par(f'i{n}.ref_pedido', f'Ref. (REF_PEDIDO){f" {n + 1}" if varios else ""}', ix.get('ref_cliente') or e.get('ref_cliente'),
                          item.get('ref_pedido') or '', _origem_texto(ix.get('ref_cliente') or e.get('ref_cliente'), item.get('ref_pedido'), extrator),
                          'info', 'texto', valor=item.get('ref_pedido') or '', principal=False, extra={'max': 240}))
    obs_email = ' | '.join(x for x in (e.get('notas'),) if x)
    montada = []  # como programacao.montar() monta o OBSERVACOES a partir do e-mail
    if e.get('onu'):
        montada.append(f"SIM {e.get('risco') or '??'}/{e['onu']}")
    if e.get('observacao'):
        montada.append(e['observacao'])
    origem_obs = (_origem('voce', detalhe='Alterado por você nesta tela')
                  if not _igual(' | '.join(montada)[:1000], p.get('observacoes'))
                  else _origem('regra', detalhe='Montado do e-mail: produto perigoso (SIM risco/ONU) e local de entrega')
                  if p.get('observacoes') else _origem('nenhum'))
    saida.append(_par('observacoes', 'Observação', obs_email, p.get('observacoes') or '', origem_obs, 'info', 'texto',
                      valor=p.get('observacoes') or '', principal=False, extra={'max': 1000}))
    for par in saida:  # o que pede atenção sobe para a lista principal
        if par['estado'] in ('confira', 'falta'):
            par['principal'] = True
    return saida


# ----------------------------------------------------------------------------------------------
# Linha resumo e visão completa
# ----------------------------------------------------------------------------------------------
def _registro_pc(d):
    quando_txt, dias = quando(d.get('INCLUIDO_EM'))
    return {'codigo': d.get('CODIGO'), 'usuario': (d.get('INCLUIDO_POR') or '').strip(), 'quando': quando_txt,
            'dias': dias, 'ref': d.get('ref'), 'pv': d.get('PV'), 'placa_pv': (d.get('PLACA_PV') or '').strip()}


def visao(carga, extrator, com_pares=True):
    """Tudo o que a tela mostra de uma carga (template e JSON usam a mesma estrutura).

    com_pares=False: as listas (Veículos, Concluídas) não montam os campos um a um, que só a tela do e-mail usa.
    """
    p = carga['proposta']
    sit = situacao(carga)
    itens = p['itens']
    primeiro = itens[0] if itens else {}
    _, dest_nome, dest_cidade = _partes_rotulo((primeiro.get('cod_destinatario') or {}).get('rotulo'))
    ie = primeiro.get('email') or {}
    if not dest_nome:
        dest_nome = ie.get('destinatario_nome') or '—'
        dest_cidade = _cidade_uf(ie.get('destinatario_cidade'), ie.get('destinatario_uf'))
    _, prod_nome, _ = _partes_rotulo((primeiro.get('cod_produto') or {}).get('rotulo'))
    prod_nome = prod_nome or ie.get('material_descricao') or '—'
    if len(itens) > 1:
        prod_extra = f'{len(itens)} itens'
    else:
        prod_extra = ' · '.join(x for x in (primeiro.get('especie_volume') or '', f"{primeiro['qtd_volumes']} vol." if primeiro.get('qtd_volumes') else '') if x)
    _, veiculo, _ = _partes_rotulo((p.get('cod_frota') or {}).get('rotulo'))
    veiculo = (veiculo or '').replace('CAMINHAO ', '') or (p.get('email') or {}).get('tipo_veiculo') or ''
    tipo_operacao = p.get('tipo_operacao') or {}
    porque = ''
    if carga['status'] == 'pendente':
        if sit == 'falta':
            porque = 'Falta: ' + ', '.join(programacao.pendencias(p))
        elif sit == 'duplicada':
            d = _registro_pc(p['duplicadas'][0])
            porque = f"Ref. já está na PC {d['codigo']}" + (f" / PV {d['pv']}" if d['pv'] else '') + \
                     f" ({d['usuario'] or '?'}, {d['quando'][:5]})" + \
                     (f" e mais {len(p['duplicadas']) - 1}" if len(p['duplicadas']) > 1 else '')
        elif sit == 'conferir':
            campos = programacao.a_conferir(p)
            if p.get('parecidas') and not p.get('parecidas_conferidas'):
                campos.append('possível repetida')
            porque = 'Conferir: ' + ', '.join(campos)
    return {
        'porque': porque,
        'id': carga['id'], 'n': carga['ordem'], 'cor': (carga['ordem'] - 1) % CORES + 1,
        'status': carga['status'], 'situacao': sit, 'rotulo_situacao': ROTULO_SITUACAO.get(sit, sit),
        'icone_situacao': ICONE_SITUACAO.get(sit, ''),
        'ref': p.get('ref_cliente') or (primeiro.get('ref_pedido') if primeiro else '') or '',
        'destino': dest_nome, 'cidade': dest_cidade, 'produto': prod_nome, 'produto_extra': prod_extra,
        'peso': peso(sum(float(i.get('peso_bruto') or 0) for i in itens) or None),
        'coleta': data_hora(p.get('coleta_data'), p.get('coleta_hora')), 'veiculo': veiculo,
        'motivos': motivos(p) if carga['status'] == 'pendente' else [],
        'pares': pares(carga, extrator) if com_pares else [],  # cadastrada/descartada: a tela mostra só para leitura
        'duplicadas': [_registro_pc(d) for d in p.get('duplicadas') or []],
        'parecidas': [_registro_pc(d) for d in p.get('parecidas') or []],
        'parecidas_conferidas': bool(p.get('parecidas_conferidas')),
        'tipo_operacao_confira': tipo_operacao.get('valor') if carga['status'] == 'pendente' and tipo_operacao.get('valor')
                          and tipo_operacao.get('confianca') != 'alta' else None,
        'cadastro': {'codigo': carga.get('codigo_prc'), 'usuario': carga.get('usuario'),
                     'quando': quando(carga.get('cadastrado_em'))[0] if carga.get('cadastrado_em') else ''},
        'abrir': sit in ('conferir', 'falta', 'duplicada'),
        'codigo_pv': carga.get('codigo_pv'),
    }



def contadores(visoes):
    conta = {k: 0 for k in ('total', 'pronta', 'conferir', 'falta', 'duplicada', 'cadastrada', 'descartada')}
    conta['total'] = len(visoes)
    for v in visoes:
        chave = 'cadastrada' if v['situacao'] == 'gravando' else v['situacao']
        conta[chave] = conta.get(chave, 0) + 1
    conta['atencao'] = conta['conferir'] + conta['falta'] + conta['duplicada']
    conta['pede_conferir'] = conta['conferir'] + conta['falta']  # o contador "ref. já existe" mostra as duplicadas
    conta['resolvidas'] = conta['cadastrada'] + conta['descartada']
    # TIPO_OPERACAO sugerido por regra que só espera confirmação: um botão confirma em todas as cargas.
    por_valor = {}
    for v in visoes:
        if v['tipo_operacao_confira']:
            por_valor.setdefault(v['tipo_operacao_confira'], []).append(v['id'])
    conta['tipo_operacao'] = [{'valor': k, 'cargas': ids} for k, ids in sorted(por_valor.items()) if len(ids) >= 2]
    return conta


# ----------------------------------------------------------------------------------------------
# E-mail dividido por carga
# ----------------------------------------------------------------------------------------------
_RODAPE = re.compile(r'^\s*(atenciosamente|att\.?\b|obrigad|cordialmente|regards|best regards|abs\b|--\s*$|'
                     r'esta mensagem|this (e-?mail|message)|aviso legal|confidencial|antes de imprimir|'
                     r'_{5,}|enviado do meu)', re.I | re.M)
_SEPARADOR = re.compile(r'^[\s\-_=*]*$')


def trechos(mensagem, cargas):
    """{ordem: (inicio, fim)} — do JSON extraído; propostas antigas: refaz pelos blocos de OT ou pela ref."""
    corpo = mensagem.get('corpo') or ''
    blocos = {ot: (i, f) for ot, i, f in alfa_ot.blocos(corpo)} if mensagem.get('extrator') == 'alfa_ot' else {}
    saida = {}
    for c in cargas:
        t = (c.get('extraido') or {}).get('trecho')
        ref = (c.get('extraido') or {}).get('ref_cliente') or c['proposta'].get('ref_cliente')
        if not t:
            if ref and str(ref).lstrip('0') in blocos:
                inicio, fim = blocos[str(ref).lstrip('0')]
                t = {'inicio': inicio, 'fim': fim}
            elif corpo and ref:
                t = localizar_trecho(corpo, None, ref)
        if t and 0 <= t['inicio'] < t['fim'] <= len(corpo):
            saida[c['ordem']] = (t['inicio'], t['fim'])
    return saida


def _termos(carga):
    """Textos do e-mail que viraram campo da proposta (para marcar dentro do trecho)."""
    e = carga.get('extraido') or {}
    termos = [e.get('coleta_hora'), e.get('tipo_veiculo'), e.get('coleta_nome')]
    for item in e.get('itens') or []:
        termos += [item.get('destinatario_nome'), item.get('destinatario_cidade'), item.get('material_codigo'),
                   item.get('material_descricao'), item.get('entrega_cidade')]
    return [t for t in termos if t and len(str(t)) >= 2], [i.get('peso_kg') for i in e.get('itens') or [] if i.get('peso_kg')], \
        e.get('ref_cliente')


def marcar(texto, termos, pesos=(), ref=None):
    """[(pedaço, marcado)] com os termos achados no texto (sem diferenciar maiúsculas)."""
    faixas = []
    baixo = texto.lower()
    for termo in termos:
        alvo = str(termo).lower().strip()
        pos = baixo.find(alvo)
        if pos >= 0:
            faixas.append((pos, pos + len(alvo)))
    if ref:
        achado = re.search(rf'(?<![\d/]){"0*" + re.escape(str(ref).lstrip("0"))}(?![\d])', texto)
        if achado:
            faixas.append(achado.span())
    for numero in re.finditer(r'\d[\d.,]*\d', texto):
        if any(numero_br(numero.group()) == float(p) for p in pesos):
            faixas.append(numero.span())
    faixas.sort()
    partes, pos = [], 0
    for inicio, fim in faixas:
        if inicio < pos:
            inicio = pos
        if inicio >= fim:
            continue
        partes += [(texto[pos:inicio], False), (texto[inicio:fim], True)]
        pos = fim
    partes.append((texto[pos:], False))
    return [p for p in partes if p[0]]


def _linhas_uteis(texto):
    return [l for l in texto.split('\n') if l.strip() and not _SEPARADOR.match(l)]


def _solto(texto, rotulo, ponta):
    """Texto fora das cargas: curto aparece; longo fica recolhido com uma prévia."""
    linhas = _linhas_uteis(texto)
    if not linhas:
        return []
    if len(linhas) <= 3 and len(texto) <= 300 and not _RODAPE.search(texto):
        return [{'tipo': 'texto', 'texto': texto.strip('\n')}]
    previa = linhas[-1] if ponta == 'inicio' else linhas[0]
    return [{'tipo': 'recolhido', 'rotulo': f'{rotulo} · {len(linhas)} linha{"s" if len(linhas) != 1 else ""}',
             'previa': previa.strip()[:90], 'texto': texto.strip('\n')}]


def segmentar(mensagem, cargas, visoes):
    """Corpo do e-mail em blocos: [texto/recolhido] + um bloco por carga + [assinatura/avisos]."""
    corpo = mensagem.get('corpo') or ''
    if not corpo.strip():
        return []
    posicoes = trechos(mensagem, cargas)
    por_ordem = {c['ordem']: c for c in cargas}
    sit = {v['n']: v for v in visoes}
    if not posicoes:
        return [{'tipo': 'texto', 'texto': corpo}]
    grupos = []  # trechos iguais ou sobrepostos viram um bloco só com vários números
    for ordem, (inicio, fim) in sorted(posicoes.items(), key=lambda x: (x[1][0], x[0])):
        if grupos and inicio < grupos[-1]['fim']:
            grupos[-1]['ns'].append(ordem)
            grupos[-1]['fim'] = max(grupos[-1]['fim'], fim)
        else:
            grupos.append({'inicio': inicio, 'fim': fim, 'ns': [ordem]})
    blocos, pos = [], 0
    for i, g in enumerate(grupos):
        antes = corpo[pos:g['inicio']]
        blocos += _solto(antes, 'Início do e-mail' if i == 0 else 'Texto entre as cargas', 'inicio')
        texto = corpo[g['inicio']:g['fim']]
        termos, pesos, refs = [], [], []
        for n in g['ns']:
            t, p, r = _termos(por_ordem[n])
            termos += t
            pesos += p
            refs.append(r)
        partes = marcar(texto, termos, pesos, refs[0] if len(refs) == 1 else None)
        principal = sit.get(g['ns'][0]) or {}
        blocos.append({'tipo': 'carga', 'ns': g['ns'], 'cor': principal.get('cor', 1), 'partes': partes,
                       'cargas': [sit[n] for n in g['ns'] if n in sit]})
        pos = g['fim']
    blocos += _solto(corpo[pos:], 'Fim do e-mail: assinatura e avisos', 'fim')
    return blocos


# ---------------------------------------------------------------------------------- fila
PERIODOS_FILA = [(1, 'Hoje'), (3, 'Últimos 3 dias'), (5, 'Últimos 5 dias'), (7, 'Últimos 7 dias'),
                 (15, 'Últimos 15 dias'), (30, 'Últimos 30 dias')]
PERIODO_PADRAO = 5  # ao abrir o sistema; não fica lembrado


def periodo_fila(args):
    """?dias=N (últimos N dias, contando hoje) ou ?de=AAAA-MM-DD&ate=AAAA-MM-DD. Valor inválido = padrão."""
    hoje = date.today()

    def _data(texto):
        try:
            return date.fromisoformat((texto or '').strip())
        except ValueError:
            return None
    de, ate = _data(args.get('de')), _data(args.get('ate'))
    if de or ate:
        de, ate = de or ate, ate or hoje
        if de > ate:
            de, ate = ate, de
        return {'tipo': 'datas', 'de': de.isoformat(), 'ate': ate.isoformat(), 'dias': None,
                'consulta': f'de={de.isoformat()}&ate={ate.isoformat()}'}
    try:
        dias = min(max(int(args.get('dias') or PERIODO_PADRAO), 1), 366)
    except ValueError:
        dias = PERIODO_PADRAO
    return {'tipo': 'dias', 'de': (hoje - timedelta(days=dias - 1)).isoformat(), 'ate': hoje.isoformat(),
            'dias': dias, 'consulta': f'dias={dias}'}


# ---------------------------------------------------------------------------------- veículos
def etapa_veiculo(carga, erp):
    """pendente | gravando | pc (PC sem PV) | pv | pc_fechada (PC cancelada/baixada no ERP sem PV)."""
    if carga['status'] in ('pendente', 'gravando'):
        return carga['status']
    pv = (erp or {}).get('pv')
    if pv or (erp is None and carga.get('codigo_pv')):
        return 'pv'
    if erp and erp.get('pc_situacao') not in (None, 'D'):
        return 'pc_fechada'
    return 'pc'


def linha_veiculo(carga, cliente, erp=None):
    """Uma linha da tela Veículos. erp: {'pc_situacao', 'pv'} de veiculo.situacao_das_pcs (None se
    a consulta ao ERP falhou ou a carga ainda não virou PC)."""
    v = visao(carga, carga.get('extrator'), com_pares=False)
    p = carga['proposta']
    escolha = p.get('veiculo') or {}
    etapa = etapa_veiculo(carga, erp)
    pv = (erp or {}).get('pv')
    # Com a PV gravada (ou a PC fechada), a conferência guardada da escolha já não vale: a PV manda.
    vale_escolha = etapa in ('pendente', 'pc')
    erros = list(escolha.get('erros') or []) if vale_escolha else []
    avisos = list(escolha.get('avisos') or []) if vale_escolha else []
    if carga.get('codigo_pv') and erp is not None and not pv:
        avisos.append(f"A PV {carga['codigo_pv']} gravada por aqui foi cancelada no ERP.")
    com_placa = bool(escolha.get('placa'))
    sit = v['situacao']
    if etapa == 'pendente':
        if sit != 'pronta':
            acao, texto = 'conferir', {'falta': 'Falta dado na PC', 'duplicada': 'Ref. já existe: decida no e-mail',
                                       'gravando': 'Gravando…'}.get(sit, 'Pontos para conferir na PC')
        elif com_placa and erros:
            acao, texto = 'corrigir', 'Corrija o veículo (ou apague a placa para cadastrar só a PC)'
        elif com_placa:
            acao, texto = 'cadastrar', 'PC + PV' + (' + WhatsApp' if escolha.get('whatsapp') else '')
        else:
            acao, texto = 'cadastrar', 'Só a PC'
    elif etapa == 'pc':
        if not com_placa:
            acao, texto = 'aguardando', 'PC sem PV: informe a placa'
        elif erros:
            acao, texto = 'corrigir', 'Corrija o veículo para gerar a PV'
        else:
            acao, texto = 'gerar_pv', 'Gerar PV' + (' + WhatsApp' if escolha.get('whatsapp') else '')
    elif etapa == 'pv':
        enviar = pv and pv['situacao'] == 'D' and pv['whatsapp']['estado'] == 'sem_ok'
        acao, texto = ('whatsapp', 'Enviar o WhatsApp') if enviar else ('nenhuma', 'Mudanças na PV: no ERP')
    elif etapa == 'gravando':
        acao, texto = 'nenhuma', 'Gravando no ERP…'
    else:
        acao = 'nenhuma'
        texto = 'PC cancelada no ERP' if (erp or {}).get('pc_situacao') == 'C' else 'PC já baixada no ERP'
    grupos = []
    if etapa in ('pendente', 'pc'):
        grupos.append('complaca' if com_placa else 'semplaca')
    if etapa == 'pc':
        grupos.append('pcsempv')
    if etapa == 'pv':
        grupos.append('pv')
    if acao in ('conferir', 'corrigir'):
        grupos.append('atencao')
    pedido = (p.get('cod_frota') or {}).get('rotulo') or ''
    pedido = _partes_rotulo(pedido)[1] or (p.get('email') or {}).get('tipo_veiculo') or ''
    return {
        'id': carga['id'], 'mensagem_id': carga['mensagem_id'], 'n': carga['ordem'],
        'de': carga.get('total_mensagem') or 1, 'cliente': cliente, 'assunto': carga.get('assunto') or '',
        'ref': v['ref'], 'destino': v['destino'], 'cidade': v['cidade'], 'produto': v['produto'], 'peso': v['peso'],
        'pedido': pedido.replace('CAMINHAO ', '').replace('CAMINHÃO ', ''),
        'cod_frota': (p.get('cod_frota') or {}).get('valor'),
        'coleta': {'data': p.get('coleta_data') or '', 'hora': p.get('coleta_hora') or '',
                   'texto': data_hora(p.get('coleta_data'), p.get('coleta_hora')) or 'sem data'},
        'situacao': sit, 'rotulo_situacao': v['rotulo_situacao'], 'porque': v['porque'],
        'etapa': etapa, 'pc': carga.get('codigo_prc'), 'pv': pv, 'pv_local': carga.get('codigo_pv'),
        'pv_daqui': bool(pv and carga.get('codigo_pv') == pv['codigo']),
        'erp_ok': erp is not None or etapa == 'pendente',
        'beta': int(programacao.tomador(p).get('valor') or 0) in vei.TOMADORES_BETA,
        'veiculo': {k: escolha.get(k) for k in ('placa', 'placa_carreta', 'cod_motorista', 'motorista', 'celular', 'frota',
                                                 'saida_data', 'saida_hora', 'whatsapp', 'motorista_fixo')},
        'erros': erros, 'erros_whatsapp': list(escolha.get('erros_whatsapp') or []) if vale_escolha else [], 'avisos': avisos,
        'acao': acao, 'acao_texto': texto, 'grupos': grupos,
    }


def linha_concluida(carga, cliente):
    """Uma linha da aba Concluídas (uma por carga/PC), só com o que a lista mostra."""
    v = visao(carga, carga.get('extrator'), com_pares=False)
    return {
        'id': carga['id'], 'mensagem_id': carga['mensagem_id'], 'n': carga['ordem'],
        'de': carga.get('total_mensagem') or 1, 'status': carga['status'], 'pc': carga.get('codigo_prc'),
        'ref': v['ref'], 'destino': v['destino'], 'cidade': v['cidade'], 'produto': v['produto'],
        'produto_extra': v['produto_extra'], 'peso': v['peso'], 'coleta': v['coleta'], 'veiculo': v['veiculo'],
        'usuario': carga.get('usuario') or '', 'quando': (carga.get('quando') or '')[:19],
        'motivo': carga.get('motivo') or '',
        'cliente': cliente, 'assunto': carga.get('assunto') or '(sem assunto)',
        'recebido_em': (carga.get('recebido_em') or '')[:16],
    }
