"""Programação da Alfa/Alfa: texto padrão com um bloco por OT, separados por '-----'.

    OT nr : 0005432730
    Chegar às: ( 07:30:00 )
    Cliente: IOTA DO BRASIL INDUSTRIA QUIMICA
    Rua: ... , Número:
    Cidade: CANDEIAS , Estado: BA
    Local de Entrega RHO TRANSPORTES COM E IND LTDA      (opcional: entrega em outro lugar)
    Localidade: SAO PAULO
    Material: 97998 - ACIDO ADIPICO SC 25 KG PALLET 1000 KG
    Quantidade (KG): 6000.000
    Ponto de carregamento: Jacarei UPX Seca
    Rua: ... Cidade: JACAREI , Estado: SP
    OBS: CARGA 1
    TRUCK
    ENTREGA DIA 02/10
    ONU 1090-33-3

A data da coleta vem do assunto/corpo ("Programação para 01/10").
"""
import re

from .modelo import (data_dia_mes, especie_de, nova_carga, novo_item, numero_br,
                     quantidade_por_peso, tipo_veiculo_de, trecho)

NOME = 'alfa_ot'
_INICIO_OT = re.compile(r'^\s*OT\s*nr\s*:\s*(\d+)', re.M | re.I)
_DATA_PROGRAMACAO = re.compile(r'Programa\w*\s+(?:para|de|do dia)\s+(\d{1,2})/(\d{1,2})', re.I)


def reconhece(msg):
    return len(_INICIO_OT.findall(msg.corpo)) >= 1


def _campo(bloco, rotulo):
    achado = re.search(rf'^\s*{rotulo}\s*:?\s*(.*)$', bloco, re.M | re.I)
    return achado.group(1).strip() if achado else None


def _cidade_uf(linha):
    """'CANDEIAS , Estado: BA' -> ('CANDEIAS', 'BA')."""
    if not linha:
        return None, None
    achado = re.match(r'(.*?)\s*,\s*Estado:\s*([A-Z]{2})', linha, re.I)
    if achado:
        return achado.group(1).strip(), achado.group(2).upper()
    return linha.strip(' ,'), None


def _bloco_obs(bloco):
    """Linhas da OBS até o separador '-----', uma linha em branco ou 8 linhas (assinatura não entra)."""
    achado = re.search(r'^\s*OBS\s*:(.*)\Z', bloco, re.M | re.I | re.S)
    if not achado:
        return []
    linhas = []
    for linha in achado.group(1).split('\n'):
        linha = linha.strip()
        if linha and set(linha) <= {'-', '_', '='}:
            break
        if not linha:
            if linhas:
                break
            continue
        linhas.append(linha)
        if len(linhas) >= 8:
            break
    return linhas


_SEPARADOR = re.compile(r'^[ \t]*[-_=]{5,}[ \t]*$', re.M)
_FIM_DE_ASSUNTO = re.compile(r'^\s*(atenciosamente|att\.?,?\s*$|obrigad|cordialmente|regards|best regards|abs\.?,?\s*$|--\s*$)', re.I)


def _fim_do_bloco(corpo, inicio, fim):
    """Onde o texto da OT termina: antes do separador '-----' ou, na última OT, depois da OBS.

    A última OT não tem separador depois: a OBS vai até a primeira linha que pareça assinatura ou
    até uma linha em branco seguida de texto longo (o resto do e-mail).
    """
    separador = _SEPARADOR.search(corpo, inicio + 1, fim)
    if separador:
        fim = separador.start()
    linhas, pos, ultimo, em_obs, brancos = corpo[inicio:fim].split('\n'), inicio, inicio, False, 0
    for linha in linhas:
        limpa = linha.strip()
        if re.match(r'OBS\s*:', limpa, re.I):
            em_obs = True
        if not limpa:
            brancos += 1
        elif _FIM_DE_ASSUNTO.match(limpa) or (em_obs and brancos and len(limpa) > 60) or brancos >= 3:
            break
        else:
            brancos = 0
            ultimo = pos + len(linha.rstrip())
        pos += len(linha) + 1
    return ultimo


def blocos(corpo):
    """[(ot, inicio, fim)] de cada OT no corpo (posições do texto original)."""
    inicios = [m.start() for m in _INICIO_OT.finditer(corpo or '')]
    saida = []
    for inicio, proximo in zip(inicios, inicios[1:] + [len(corpo)]):
        ot = _INICIO_OT.match(corpo, inicio).group(1).lstrip('0') or '0'
        inicio += len(corpo[inicio:proximo]) - len(corpo[inicio:proximo].lstrip())  # o ^\s* pega linhas em branco
        saida.append((ot, inicio, _fim_do_bloco(corpo, inicio, proximo)))
    return saida


def extrair(msg):
    corpo = msg.corpo
    ref_data = msg.data
    achada = _DATA_PROGRAMACAO.search(msg.assunto or '') or _DATA_PROGRAMACAO.search(corpo)
    coleta_data = data_dia_mes(achada.group(1), achada.group(2), ref_data) if achada else None

    inicios = [m.start() for m in _INICIO_OT.finditer(corpo)] + [len(corpo)]
    cargas, avisos = [], []
    for (inicio, fim), (_, _, fim_texto) in zip(zip(inicios, inicios[1:]), blocos(corpo)):
        bloco = corpo[inicio:fim]
        ot = _INICIO_OT.match(bloco).group(1).lstrip('0') or '0'
        hora = re.search(r'Chegar\s+[àa]s\s*:?\s*\(?\s*(\d{1,2}):(\d{2})', bloco, re.I)

        # A 1ª "Cidade:" depois de "Cliente:" é a do cliente; a que vem depois de
        # "Ponto de carregamento" é a da coleta.
        cliente_trecho, _, coleta_trecho = bloco.partition('Ponto de carregamento')
        destino_cidade, destino_uf = _cidade_uf(_campo(cliente_trecho, 'Cidade'))
        coleta_cidade, coleta_uf = _cidade_uf(_campo(coleta_trecho, 'Cidade'))
        coleta_nome = (coleta_trecho.split('\n', 1)[0].strip(' :') or None) if coleta_trecho else None

        entrega_local = re.search(r'^\s*Local de Entrega\s*:?\s*(.+)$', cliente_trecho, re.M | re.I)
        localidade = _campo(cliente_trecho, 'Localidade')

        material = _campo(bloco, 'Material') or ''
        mat = re.match(r'(\d+)\s*-\s*(.+)', material)
        peso = numero_br(_campo(bloco, r'Quantidade\s*\(KG\)'))

        obs = _bloco_obs(coleta_trecho or bloco)
        texto_obs = ' '.join(obs)
        entrega = re.search(r'ENTREGA\s+(?:DIA\s+)?(\d{1,2})/(\d{1,2})', texto_obs, re.I)
        # "ONU 1090-33-3" ou "UN 1274 33 3": número ONU, nº de risco e classe (a classe não vai para o OBSERVACOES)
        onu = re.search(r'\b(?:ONU|UN)\s*:?\s*(\d{4})\b(?:\s*[-/]?\s*(\d{2,3})\b)?', texto_obs, re.I)

        item = novo_item(
            destinatario_nome=_campo(cliente_trecho, 'Cliente'),
            destinatario_cidade=destino_cidade, destinatario_uf=destino_uf,
            entrega_cidade=localidade if entrega_local else None,
            material_codigo=mat.group(1) if mat else None,
            material_descricao=(mat.group(2) if mat else material).strip() or None,
            especie=especie_de(material), peso_kg=peso,
            quantidade=quantidade_por_peso(material, peso), ref_cliente=ot)

        carga = nova_carga(
            ref_cliente=ot, coleta_data=coleta_data,
            coleta_hora=f'{int(hora.group(1)):02d}:{hora.group(2)}' if hora else None,
            entrega_data=data_dia_mes(entrega.group(1), entrega.group(2), ref_data) if entrega else None,
            coleta_nome=coleta_nome, coleta_cidade=coleta_cidade, coleta_uf=coleta_uf,
            tipo_veiculo=tipo_veiculo_de(texto_obs),
            onu=onu.group(1) if onu else None, risco=onu.group(2) if onu and onu.group(2) else None,
            entrega_terminal_nome=entrega_local.group(1).strip() if entrega_local else None,
            entrega_terminal_cidade=localidade if entrega_local else None,
            notas=' | '.join(obs) or None, itens=[item],
            trecho=trecho(inicio, fim_texto))
        if not item['destinatario_nome']:
            avisos.append(f'OT {ot}: cliente não encontrado no texto.')
        cargas.append(carga)
    if cargas and not coleta_data:
        avisos.append('Não achei a data da programação ("Programação para dd/mm") — preencha a coleta.')
    return cargas, avisos

