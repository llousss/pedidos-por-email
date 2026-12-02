"""Placa, carreta e motorista da programação de veículo (PV, PROGRAMACAO_VEICULO): consulta e conferência.

Só faz SELECT. O que o operador escolhe fica em proposta['veiculo'] no banco local; a gravação da PV
está em programacao.py. Regras combinadas com a operação (08/10/2026):
    - VEICULOS.SITUACAO 1 = ativo, 2 = baixado, 3 = inativo: só gera PV com veículo ativo;
    - motorista = motorista fixo do veículo (VEICULOS.COD_MOTORISTA); sem fixo, o operador escolhe;
    - WhatsApp (AVISO_WPP = 'OK') só com motorista com celular e coleta da PC com data e hora,
      porque a mensagem do bot leva a coleta/entrega da PC, não a saída da PV.
E em 21/10/2026: CNH vencida, checklist GR do veículo vencido e, em carga com produto perigoso (ONU), MOPP do
motorista vencido ou ausente impedem a PV (a mesma regra que bloqueia o "Usar" do Encaixe, sugestao.py).
"""
import re
from datetime import date, datetime, timedelta

from depara import COD_FILIAL

SITUACAO_VEICULO = {'1': 'ativo', '2': 'baixado', '3': 'inativo'}
TIPOS_REBOQUE = {'3', '7'}  # nas PVs, estes tipos só aparecem como carreta (PLACA_CARRETA)
# o bot manda o pedido de vale-pedágio por e-mail para a Beta: 1201 (SBC) e 1202 (Beta Embu, na Sigmalog)
TOMADORES_BETA = (1201, 1202)
# Cursos/exames (CURSOS_REALIZADOS.COD_CURSO; aba Cursos/Exames do ERP): vale enquanto VALIDO_ATE >= hoje - 1.
CURSO_MOPP = 51                # do motorista (COD_MOTORISTA)
CURSOS_CHECKLIST = (202, 219)  # checklist GR do veículo (COD_VEICULO): frota e agregado


def limpar_placa(texto):
    return re.sub(r'[^A-Z0-9]', '', str(texto or '').upper())[:8]


def celular(tel):
    """Telefone como o bot PROG_VEIC monta ('55' + DDD + número) e se dá para mandar WhatsApp:
    só celular (9 dígitos começando com 9); fixo de 8 dígitos o bot tentaria e a mensagem não sai."""
    numero = ''.join(filter(str.isdigit, str(tel or '')))
    if numero.startswith('0'):
        numero = numero[1:]
    if numero and not numero.startswith('55'):
        numero = '55' + numero
    return numero, len(numero) == 13 and numero[4] == '9'


def mascarar(numero):
    """'5519991234567' -> '(19) 9····-4567' (a tela não precisa do número inteiro)."""
    if len(numero) < 12:
        return numero
    ddd, resto = numero[2:4], numero[4:]
    return f'({ddd}) {resto[0]}····-{resto[-4:]}'


def _linhas(conn, sql, *params):
    cur = conn.cursor()
    try:
        cur.execute(sql, *params)
        colunas = [c[0] for c in cur.description]
        return [dict(zip(colunas, r)) for r in cur.fetchall()]
    finally:
        cur.close()


def _texto(valor):
    return (str(valor).strip() if valor is not None else '') or None


# ----------------------------------------------------------------------------------------------
# Consultas
# ----------------------------------------------------------------------------------------------
def consultar_veiculo(conn, placa):
    placa = limpar_placa(placa)
    if not placa:
        return None
    linhas = _linhas(conn, """SELECT v.COD_VEICULO, v.SITUACAO, v.CATEGORIA_VEICULO, v.COD_FROTA, f.DESCRICAO AS FROTA, v.PLACA_CARRETA, v.COD_MOTORISTA
                                FROM VEICULOS v WITH (NOLOCK)
                                LEFT JOIN TIPOS_FROTA f WITH (NOLOCK) ON f.COD_FROTA = v.COD_FROTA AND f.COD_FILIAL = ?
                               WHERE v.COD_VEICULO = ?""", COD_FILIAL, placa)
    if not linhas:
        return None
    v = linhas[0]
    return {'placa': v['COD_VEICULO'].strip(), 'situacao': _texto(v['SITUACAO']), 'tipo': _texto(v['CATEGORIA_VEICULO']),
            'cod_frota': v['COD_FROTA'], 'frota': _texto(v['FROTA']), 'placa_carreta': limpar_placa(v['PLACA_CARRETA']) or None,
            'cod_motorista': v['COD_MOTORISTA']}


def consultar_motorista(conn, cod_motorista):
    if cod_motorista in (None, ''):
        return None
    linhas = _linhas(conn, "SELECT COD_MOTORISTA, NOME_MOTORISTA, FONE_CELULAR, SITUACAO, VALIDADE_CNH FROM MOTORISTAS WITH (NOLOCK) WHERE COD_MOTORISTA = ?",
                     int(cod_motorista))
    if not linhas:
        return None
    m = linhas[0]
    numero, ok = celular(m['FONE_CELULAR'])
    return {'cod_motorista': m['COD_MOTORISTA'], 'nome': _texto(m['NOME_MOTORISTA']) or f"Motorista {m['COD_MOTORISTA']}",
            'situacao': _texto(m['SITUACAO']), 'celular': mascarar(numero) if ok else None, 'celular_ok': ok,
            'cnh_vence': m['VALIDADE_CNH'].date().isoformat() if m['VALIDADE_CNH'] else None}


def coleta_da_pc(conn, codigo_prc):
    """(data, hora, hora_do_cadastro) da coleta (COLETA_EM) da PC como está no ERP.

    hora_do_cadastro: a hora é a mesma da inclusão da PC — pode ser a que o sistema pôs porque o e-mail
    não trazia horário (programacao._data_hora); quem chama decide com a hora que a proposta tinha.
    """
    linhas = _linhas(conn, "SELECT COLETA_EM, INCLUIDO_EM FROM PROGRAMACAO_CARGA WITH (NOLOCK) WHERE COD_FILIAL = ? AND CODIGO = ?",
                     COD_FILIAL, int(codigo_prc))
    if not linhas or not linhas[0]['COLETA_EM']:
        return None, None, False
    coleta_em, incluido_em = linhas[0]['COLETA_EM'], linhas[0]['INCLUIDO_EM']
    hora = coleta_em.strftime('%H:%M')
    return coleta_em.date().isoformat(), hora, bool(incluido_em) and hora == incluido_em.strftime('%H:%M')


def validade_curso(conn, coluna, valor, cursos):
    """Maior VALIDO_ATE (validade) dos cursos/exames lançados para o motorista (coluna 'COD_MOTORISTA') ou o veículo
    ('COD_VEICULO'); None se nunca foi lançado."""
    if coluna not in ('COD_MOTORISTA', 'COD_VEICULO') or valor in (None, ''):
        return None
    marcas = ','.join('?' * len(cursos))
    linhas = _linhas(conn, f"SELECT MAX(VALIDO_ATE) AS VALIDO_ATE FROM CURSOS_REALIZADOS WITH (NOLOCK) WHERE {coluna} = ? AND COD_CURSO IN ({marcas})",
                     valor, *cursos)
    return linhas[0]['VALIDO_ATE'] if linhas else None


def onu_da_carga(conn, proposta, extraido):
    """Número ONU da carga (produto perigoso) ou None: do e-mail, da observação ('SIM risco/ONU') ou do cadastro
    do produto (PRODUTOS.CLASSIFICACAO)."""
    onu = _texto((extraido or {}).get('onu'))
    if onu:
        return onu
    achado = re.search(r'\bSIM\s+\S*/(\d{4})\b', proposta.get('observacoes') or '')
    if achado:
        return achado.group(1)
    produtos = set()
    for item in proposta.get('itens') or []:
        valor = str((item.get('cod_produto') or {}).get('valor') or '')
        if valor.isdigit():
            produtos.add(int(valor))
    if not produtos:
        return None
    marcas = ','.join('?' * len(produtos))
    for p in _linhas(conn, f"SELECT CLASSIFICACAO FROM PRODUTOS WITH (NOLOCK) WHERE COD_PRODUTO IN ({marcas})", *sorted(produtos)):
        classe = str(p['CLASSIFICACAO'] or '').strip()
        if re.fullmatch(r'\d{4}', classe):
            return classe
    return None


def _data_br(d):
    return f'{d:%d/%m/%Y}'


def pvs_abertas(conn, placa):
    """PVs ainda cadastradas (SITUACAO 'D') para a placa: aviso de veículo já programado."""
    return _linhas(conn, """SELECT TOP 5 COD_PV, COD_PC, CONVERT(varchar(16), SAIDA_EM, 120) AS SAIDA_EM
                              FROM PROGRAMACAO_VEICULO WITH (NOLOCK)
                             WHERE COD_FILIAL = ? AND PLACA = ? AND SITUACAO = 'D'
                             ORDER BY COD_PV DESC""", COD_FILIAL, limpar_placa(placa))


def _like(texto):
    """Trecho para LIKE '%...%' sem que %, _ e [ digitados virem curinga."""
    return '%' + re.sub(r'([%_\[])', r'[\1]', texto) + '%'


def buscar_motoristas(conn, termo):
    """Motoristas ativos pelo código, por parte do nome ou por parte da placa do veículo fixo deles.

    Cada opção traz a placa do cavalo/caminhão ativo de que o motorista é o fixo (VEICULOS.COD_MOTORISTA; carreta
    não conta): escolher o motorista com a placa vazia já põe esse veículo na carga.
    """
    termo = (termo or '').strip()
    placa = limpar_placa(termo)
    if termo.isdigit():
        filtro, params = 'm.COD_MOTORISTA = ? OR v.COD_VEICULO LIKE ?', [int(termo), _like(placa)]
    else:
        filtro, params = 'm.NOME_MOTORISTA LIKE ?', [_like(termo)]
        if len(placa) >= 3 and ' ' not in termo:  # "abc12", "1d23": também pode ser pedaço de placa
            filtro, params = filtro + ' OR v.COD_VEICULO LIKE ?', params + [_like(placa)]
    reboque = ','.join('?' * len(TIPOS_REBOQUE))
    linhas = _linhas(conn, f"""SELECT TOP 20 m.COD_MOTORISTA, m.NOME_MOTORISTA, v.COD_VEICULO
                                 FROM MOTORISTAS m WITH (NOLOCK)
                                 OUTER APPLY (SELECT TOP 1 x.COD_VEICULO FROM VEICULOS x WITH (NOLOCK)
                                               WHERE x.COD_MOTORISTA = m.COD_MOTORISTA AND x.SITUACAO = '1'
                                                 AND ISNULL(x.CATEGORIA_VEICULO, '') NOT IN ({reboque})
                                               ORDER BY x.COD_VEICULO) v
                                WHERE m.SITUACAO = 'A' AND ({filtro})
                                ORDER BY m.NOME_MOTORISTA""", *TIPOS_REBOQUE, *params)
    saida = []
    for m in linhas:
        nome, placa_fixa = (m['NOME_MOTORISTA'] or '').strip(), limpar_placa(m['COD_VEICULO']) or None
        saida.append({'valor': m['COD_MOTORISTA'], 'nome': nome, 'placa': placa_fixa,
                      'rotulo': f"{nome} · cód. {m['COD_MOTORISTA']}",
                      'detalhe': f'veículo {placa_fixa}' if placa_fixa else 'sem veículo fixo'})
    return saida


def buscar_placas(conn, termo, carreta=False):
    """Veículos ativos por parte da placa (em qualquer posição) ou pelo nome do motorista fixo.

    carreta: só pela placa, com os reboques primeiro (campo da carreta); senão os reboques vão para o fim.
    """
    termo = (termo or '').strip()
    placa = limpar_placa(termo)
    filtros, params = [], []
    if len(placa) >= 2:
        filtros.append('v.COD_VEICULO LIKE ?'); params.append(_like(placa))
    if not carreta and len(re.sub(r'[^A-Za-zÀ-ÿ]', '', termo)) >= 3:
        filtros.append('m.NOME_MOTORISTA LIKE ?'); params.append(_like(termo))
    if not filtros:
        return []
    filtro = ' OR '.join(filtros)
    reboque = ','.join('?' * len(TIPOS_REBOQUE))
    linhas = _linhas(conn, f"""SELECT TOP 20 v.COD_VEICULO, f.DESCRICAO AS FROTA, m.NOME_MOTORISTA,
                                      CASE WHEN ISNULL(v.CATEGORIA_VEICULO, '') IN ({reboque}) THEN 1 ELSE 0 END AS REBOQUE
                                 FROM VEICULOS v WITH (NOLOCK)
                                 LEFT JOIN TIPOS_FROTA f WITH (NOLOCK) ON f.COD_FROTA = v.COD_FROTA AND f.COD_FILIAL = ?
                                 LEFT JOIN MOTORISTAS m WITH (NOLOCK) ON m.COD_MOTORISTA = v.COD_MOTORISTA
                                WHERE v.SITUACAO = '1' AND ({filtro})
                                ORDER BY CASE WHEN v.COD_VEICULO LIKE ? THEN 0 ELSE 1 END,
                                         REBOQUE {'DESC' if carreta else 'ASC'}, v.COD_VEICULO""",
                     *TIPOS_REBOQUE, COD_FILIAL, *params, placa + '%')
    saida = []
    for v in linhas:
        frota = (_texto(v['FROTA']) or '').replace('CAMINHAO ', '') or None
        saida.append({'valor': v['COD_VEICULO'].strip(), 'rotulo': v['COD_VEICULO'].strip(),
                      'detalhe': ' · '.join(x for x in (frota, _texto(v['NOME_MOTORISTA'])) if x)})
    return saida


def buscar_carretas(conn, termo):
    return buscar_placas(conn, termo, carreta=True)


def situacao_das_pcs(conn, codigos):
    """{CODIGO da PC: {'pc_situacao', 'pv': {...} ou None}} — PV não cancelada mais recente de cada PC,
    com o que o bot do WhatsApp já fez (OBSERVACOES) e a última entrada na fila dele."""
    codigos = sorted({int(c) for c in codigos if c})
    saida = {}
    for inicio in range(0, len(codigos), 400):
        parte = codigos[inicio:inicio + 400]
        marcas = ','.join('?' * len(parte))
        for r in _linhas(conn, f"""
                SELECT p.CODIGO, p.SITUACAO AS PC_SITUACAO, l.COD_PV, l.SITUACAO, l.PLACA, l.PLACA_CARRETA, l.COD_MOT_PV, m.NOME_MOTORISTA,
                       l.AVISO_WPP, l.OBSERVACOES, l.INCLUIDO_POR, CONVERT(varchar(16), l.SAIDA_EM, 120) AS SAIDA_EM,
                       f.STATUS_FILA, CONVERT(varchar(16), f.DATA_INCLUSAO, 120) AS FILA_EM
                  FROM PROGRAMACAO_CARGA p WITH (NOLOCK)
                  OUTER APPLY (SELECT TOP 1 * FROM PROGRAMACAO_VEICULO x WITH (NOLOCK)
                                WHERE x.FILIAL_PC = p.COD_FILIAL AND x.COD_PC = p.CODIGO AND x.SITUACAO <> 'C'
                                ORDER BY x.COD_PV DESC) l
                  LEFT JOIN MOTORISTAS m WITH (NOLOCK) ON m.COD_MOTORISTA = l.COD_MOT_PV
                  OUTER APPLY (SELECT TOP 1 STATUS_FILA, DATA_INCLUSAO FROM FILA_ENVIO_BOT WITH (NOLOCK)
                                WHERE COD_PV = l.COD_PV AND COD_FILIAL = l.COD_FILIAL ORDER BY ID_FILA DESC) f
                 WHERE p.COD_FILIAL = ? AND p.CODIGO IN ({marcas})""", COD_FILIAL, *parte):
            pv = None
            if r['COD_PV']:
                pv = {'codigo': r['COD_PV'], 'situacao': _texto(r['SITUACAO']), 'placa': _texto(r['PLACA']),
                      'placa_carreta': _texto(r['PLACA_CARRETA']), 'cod_motorista': r['COD_MOT_PV'], 'motorista': _texto(r['NOME_MOTORISTA']),
                      'saida': r['SAIDA_EM'], 'usuario': _texto(r['INCLUIDO_POR']),
                      'whatsapp': status_whatsapp(r['AVISO_WPP'], r['OBSERVACOES'], r['STATUS_FILA'], r['FILA_EM'])}
            saida[r['CODIGO']] = {'pc_situacao': _texto(r['PC_SITUACAO']), 'pv': pv}
    return saida


def status_whatsapp(aviso_wpp, observacoes, fila, fila_em=None):
    """O que aconteceu com o WhatsApp da PV, pelas marcas que o bot PROG_VEIC deixa.

    O bot grava em PROGRAMACAO_VEICULO.OBSERVACOES 'ENV nome/tel' quando envia, 'ENV CAN ...' quando avisa o cancelamento
    e 'TROCA nome' na troca de motorista; a fila (FILA_ENVIO_BOT) fica 'P' até ele processar e 'E' depois.
    """
    ok = (aviso_wpp or '').replace(' ', '').upper() == 'OK'
    observacoes = (observacoes or '').strip()
    if not ok:
        return {'estado': 'sem_ok', 'texto': 'Sem envio (AVISO_WPP vazio)'}
    if fila == 'P':  # antes do "ENV": depois de uma troca, a marca do envio anterior ainda está lá
        return {'estado': 'fila', 'texto': 'Na fila do WhatsApp' + (f' desde {fila_em[11:16]}' if fila_em else '')}
    if observacoes.startswith('ENV CAN'):
        return {'estado': 'cancelado', 'texto': 'Cancelamento enviado ao motorista'}
    if observacoes.startswith('ENV'):
        return {'estado': 'enviado', 'texto': 'Enviado ao motorista'}
    if observacoes.startswith('TROCA'):
        return {'estado': 'fila', 'texto': 'Troca de motorista em andamento'}
    if fila == 'E':
        return {'estado': 'falhou', 'texto': 'Não saiu: confira o celular do motorista no ERP'}
    return {'estado': 'fila', 'texto': 'Aguardando o bot do WhatsApp'}


# ----------------------------------------------------------------------------------------------
# Conferência
# ----------------------------------------------------------------------------------------------
def _dt(data, hora):
    try:
        return datetime.strptime(f'{data} {hora}', '%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        return None


def motivos_sem_whatsapp(motorista, contexto):
    """O que impede o WhatsApp (só o que a mensagem do bot precisa): motorista ativo com celular e a
    coleta da PC com data e hora (a mensagem leva a coleta/entrega da PC); PV ainda cadastrada."""
    motivos = []
    if motorista and motorista['situacao'] == 'A' and not motorista['celular_ok']:
        motivos.append(f"{motorista['nome']} não tem celular válido no cadastro de motorista.")
    elif motorista and motorista['situacao'] != 'A':
        motivos.append(f"Motorista {motorista['nome']} está inativo no ERP.")
    if not _dt(contexto.get('coleta_data'), contexto.get('coleta_hora')):
        motivos.append('A coleta da PC está sem data e hora: a mensagem iria com o horário do cadastro.')
    elif str(contexto.get('coleta_hora') or '')[:5] == '00:00':
        motivos.append('A coleta da PC está às 00:00: corrija a hora da coleta no ERP antes do WhatsApp.')
    if contexto.get('pv_situacao') and contexto['pv_situacao'] != 'D':
        motivos.append('A PV não está mais cadastrada (já saiu ou foi baixada).')
    return motivos


def conferir_envio(conn, cod_motorista, contexto):
    """Para o "Enviar WhatsApp" de uma PV que já existe: (motorista, motivos que impedem).

    Não confere de novo placa nem carreta: a PV já está gravada, e a mensagem só depende do motorista
    e da coleta da PC.
    """
    m = consultar_motorista(conn, cod_motorista)
    if not m:
        return None, ['A PV está sem motorista (COD_MOT_PV) no ERP.']
    return m, motivos_sem_whatsapp(m, contexto)


def conferir(conn, escolha, contexto, hoje=None):
    """Confere no ERP o que o operador escolheu e devolve o veículo pronto para guardar.

    escolha: {'placa', 'placa_carreta', 'cod_motorista', 'saida_data', 'saida_hora', 'whatsapp'} (já resolvidos).
    contexto: {'cod_frota' pedido no e-mail, 'coleta_data', 'coleta_hora', 'cod_tomador', 'pv_situacao', 'onu' (produto perigoso)}.
    Erros impedem gerar a PV; 'erros_whatsapp' impedem só o envio; avisos são para o operador ver.
    """
    hoje = hoje or date.today()
    placa = limpar_placa(escolha.get('placa'))
    saida = {'placa': placa, 'placa_carreta': limpar_placa(escolha.get('placa_carreta')) or None, 'cod_motorista': escolha.get('cod_motorista'),
             'motorista': None, 'celular': None, 'frota': None, 'saida_data': escolha.get('saida_data') or None,
             'saida_hora': escolha.get('saida_hora') or None, 'whatsapp': bool(escolha.get('whatsapp')),
             'motorista_fixo': escolha.get('motorista_fixo'), 'erros': [], 'erros_whatsapp': [], 'avisos': [],
             'conferido_em': datetime.now().isoformat(timespec='seconds')}
    erros, avisos = saida['erros'], saida['avisos']
    v = consultar_veiculo(conn, placa)
    if not v:
        erros.append(f'Placa {placa} não está cadastrada no ERP.')
    else:
        saida['frota'] = v['frota']
        if v['situacao'] != '1':
            erros.append(f"Veículo {placa} está {SITUACAO_VEICULO.get(v['situacao'], 'sem situação')} no ERP: "
                         'ative o veículo no ERP para gerar a PV.')
        if v['tipo'] in TIPOS_REBOQUE:
            avisos.append(f'{placa} é placa de carreta/reboque: confira se é a placa do cavalo ou do caminhão.')
        pedido = contexto.get('cod_frota')
        if pedido and v['cod_frota'] and int(pedido) != int(v['cod_frota']):
            avisos.append(f"O e-mail pediu {contexto.get('frota_pedida') or 'outro tipo de veículo'}; "
                          f"o veículo é {v['frota'] or 'de outro tipo'}.")
        for pv in pvs_abertas(conn, placa):
            if int(pv['COD_PC'] or 0) != int(contexto.get('codigo_prc') or -1):
                avisos.append(f"A placa já está na PV {pv['COD_PV']} ainda aberta"
                              + (f" (saída {pv['SAIDA_EM'][8:10]}/{pv['SAIDA_EM'][5:7]} {pv['SAIDA_EM'][11:16]})" if pv['SAIDA_EM'] else '')
                              + '.')
        checklist = validade_curso(conn, 'COD_VEICULO', placa, CURSOS_CHECKLIST)
        if checklist and checklist.date() < hoje:
            erros.append(f'Checklist GR do veículo {placa} venceu em {_data_br(checklist)}: atualize no ERP para gerar a PV.')
        elif checklist and checklist.date() <= hoje + timedelta(days=5):
            avisos.append(f'Checklist GR do veículo {placa} vence em {_data_br(checklist)}.')
    if saida['placa_carreta']:
        carreta = consultar_veiculo(conn, saida['placa_carreta'])
        if not carreta:
            erros.append(f"Carreta {saida['placa_carreta']} não está cadastrada no ERP.")
        elif carreta['situacao'] != '1':
            erros.append(f"Carreta {saida['placa_carreta']} está {SITUACAO_VEICULO.get(carreta['situacao'], 'sem situação')} "
                         'no ERP: ative a carreta no ERP para gerar a PV.')

    m = consultar_motorista(conn, saida['cod_motorista']) if saida['cod_motorista'] not in (None, '') else None
    if saida['cod_motorista'] in (None, ''):
        erros.append('O veículo não tem motorista fixo: escolha o motorista.')
    elif not m:
        erros.append(f"Motorista {saida['cod_motorista']} não está cadastrado no ERP.")
    else:
        saida['cod_motorista'], saida['motorista'], saida['celular'] = m['cod_motorista'], m['nome'], m['celular']
        if m['situacao'] != 'A':
            erros.append(f"Motorista {m['nome']} está inativo no ERP.")
        if m['cnh_vence']:
            cnh = date.fromisoformat(m['cnh_vence'])
            if cnh < hoje:
                erros.append(f"CNH de {m['nome']} venceu em {_data_br(cnh)}: atualize o cadastro do motorista no ERP.")
            elif cnh <= hoje + timedelta(days=30):
                avisos.append(f"CNH de {m['nome']} vence em {_data_br(cnh)}.")
        if contexto.get('onu'):
            mopp = validade_curso(conn, 'COD_MOTORISTA', m['cod_motorista'], (CURSO_MOPP,))
            if not mopp:
                erros.append(f"Produto perigoso (ONU {contexto['onu']}): {m['nome']} não tem MOPP no cadastro do ERP.")
            elif mopp.date() < hoje - timedelta(days=1):
                erros.append(f"Produto perigoso (ONU {contexto['onu']}): o MOPP de {m['nome']} venceu em {_data_br(mopp)}.")
    saida['erros_whatsapp'] += motivos_sem_whatsapp(m, contexto)

    coleta = _dt(contexto.get('coleta_data'), contexto.get('coleta_hora'))
    escolhida = _dt(saida['saida_data'], saida['saida_hora'])
    if (saida['saida_data'] or saida['saida_hora']) and not escolhida:
        erros.append('Data de saída incompleta: informe dia e hora.')
    if escolhida and coleta and escolhida != coleta:
        avisos.append(f"A saída ({escolhida:%d/%m %H:%M}) é diferente da coleta ({coleta:%d/%m %H:%M}): "
                      'o WhatsApp do motorista leva a coleta da PC.')
    if saida['whatsapp'] and int(contexto.get('cod_tomador') or 0) in TOMADORES_BETA:
        avisos.append('Beta: o envio também manda o pedido de vale-pedágio por e-mail para a Beta.')
    if saida['whatsapp'] and (saida['erros_whatsapp'] or erros):
        saida['whatsapp'] = False
    return saida
