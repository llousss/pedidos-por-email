"""Ordem de expedição da Beta (PDF do SAP anexo ao e-mail "TRP Email Nr.: ...").

Um PDF = uma programação; cada linha de item ("10 28 28 tambores aço ... 6.750,240 6.300,000
8.470,753" = item, volumes, quantidade, embalagem, peso bruto, líquido, volume dm³) vira um item.
Referência gravada como o operador já fazia: "<nº unidade de expedição>/<nº de fornecimento>".
"""
import re

import entrada
from .modelo import especie_de, normalizar, nova_carga, novo_item, numero_br

NOME = 'beta_sap'

_UF_POR_NOME = {
    'ACRE': 'AC', 'ALAGOAS': 'AL', 'AMAPA': 'AP', 'AMAZONAS': 'AM', 'BAHIA': 'BA', 'CEARA': 'CE',
    'DISTRITO FEDERAL': 'DF', 'ESPIRITO SANTO': 'ES', 'GOIAS': 'GO', 'MARANHAO': 'MA',
    'MATO GROSSO': 'MT', 'MATO GROSSO DO SUL': 'MS', 'MINAS GERAIS': 'MG', 'PARA': 'PA',
    'PARAIBA': 'PB', 'PARANA': 'PR', 'PERNAMBUCO': 'PE', 'PIAUI': 'PI', 'RIO DE JANEIRO': 'RJ',
    'RIO GRANDE DO NORTE': 'RN', 'RIO GRANDE DO SUL': 'RS', 'RONDONIA': 'RO', 'RORAIMA': 'RR',
    'SANTA CATARINA': 'SC', 'SAO PAULO': 'SP', 'SERGIPE': 'SE', 'TOCANTINS': 'TO',
}
_LINHA_ITEM = re.compile(
    r'^\s*(\d{1,4})\s+(\d+)\s+(\d+)\s+(.+?)\s+(\d{1,3}(?:\.\d{3})*,\d{3})\s+(\d{1,3}(?:\.\d{3})*,\d{3})'
    r'\s+(\d{1,3}(?:\.\d{3})*,\d{3})\s*$', re.M)
_CEP_CIDADE = re.compile(r'^\s*\d{5}-\d{3}\s+(.+?)\s*$', re.M)


def _textos_pdf(msg):
    for nome, mime, dados in msg.anexos:
        if mime != 'application/pdf':
            continue
        try:
            texto = entrada.texto_pdf(dados)
        except Exception:  # PDF corrompido ou protegido: fica para a IA/operador
            continue
        if 'Ordem de expedi' in texto and 'unidade de expedi' in texto:
            yield nome, texto


def reconhece(msg):
    return any(True for _ in _textos_pdf(msg))


def _data(texto):
    achado = re.match(r'(\d{2})\.(\d{2})\.(\d{4})(?:/(\d{2}):(\d{2}))?', texto or '')
    if not achado:
        return None, None
    dia, mes, ano, hora, minuto = achado.groups()
    return f'{ano}-{mes}-{dia}', (f'{hora}:{minuto}' if hora else None)


def _endereco(trecho):
    """(cidade, uf) das linhas de um enderecoço: '81170-300 CURITIBA' e, na linha seguinte, 'Parana'."""
    cep = _CEP_CIDADE.search(trecho or '')
    if not cep:
        return None, None
    resto = trecho[cep.end():].strip().split('\n', 1)[0].strip()
    uf = _UF_POR_NOME.get(normalizar(resto))
    return cep.group(1).strip(), uf


def _uma_ordem(texto):
    unidade = re.search(r'unidade de expedi\w+\s*:\s*(\d+)', texto, re.I)
    coleta_data, coleta_hora = _data((re.search(r'Data de carga:\s*(\S+)', texto) or [None, None])[1])
    entrega_data, entrega_hora = _data((re.search(r'Data de fornecimento:\s*(\S+)', texto) or [None, None])[1])

    destino = re.search(r'Destinat\w+ da mercadoria:\s*(.+?)\n(.*?)(?:Unidade de expedi|- Continua|-{10,})',
                        texto, re.S)
    destinatario = destino.group(1).strip() if destino else None
    dest_cidade, dest_uf = _endereco(destino.group(2)) if destino else (None, None)

    local = re.search(r'Localidade de carga:\s*(.+?)(?:\n\s*Incoterms|\n\s*Data de fornecimento)', texto, re.S)
    coleta_nome = coleta_cidade = coleta_cnpj = None
    if local:
        linhas = [l.strip() for l in local.group(1).split('\n') if l.strip()]
        coleta_nome = ' '.join(l for l in linhas[:2] if not l.upper().startswith('CNPJ'))
        cnpj = re.search(r'CNPJ\s*([\d./-]{14,18})', local.group(1))
        coleta_cnpj = cnpj.group(1) if cnpj else None
        coleta_cidade = (_CEP_CIDADE.search(local.group(1)) or [None, None])[1]

    fornecimento = re.search(r'N\W*de fornecimento:\s*(\d+)', texto)
    ref = '/'.join(x for x in (unidade and unidade.group(1), fornecimento and fornecimento.group(1)) if x) or None

    def linha_de(regex):
        achado = re.search(regex, texto)
        return re.sub(r'\s+', ' ', achado.group(1)).strip() if achado else None

    # O que o operador confere no PDF, com o nome do campo como está no documento.
    campos = [('Nº de unidade de expedição', unidade and unidade.group(1)),
              ('Nº de fornecimento', fornecimento and fornecimento.group(1)),
              ('Data de carga', linha_de(r'Data de carga:\s*(\S+)')),
              ('Data de fornecimento', linha_de(r'Data de fornecimento:\s*(\S+)')),
              ('Destinatário da mercadoria', ' · '.join(x for x in (destinatario, dest_cidade) if x) or None),
              ('Localidade de carga', ' · '.join(x for x in (coleta_nome, coleta_cidade) if x) or None)]

    itens = []
    primeira_pagina = texto.split('- Continuação -')[0]
    for achado in _LINHA_ITEM.finditer(primeira_pagina):
        _, volumes, _, embalagem, bruto, _, _ = achado.groups()
        antes = primeira_pagina[:achado.start()].rstrip().split('\n')
        descricao = []
        for linha in reversed(antes):  # linhas do material logo acima da linha do item
            linha = linha.strip()
            if not linha or set(linha) <= {'-'} or _LINHA_ITEM.match(linha) or ':' in linha:
                break
            descricao.insert(0, linha)
        material = re.search(r'N\W*de material:\s*(\d+)', primeira_pagina[achado.end():])
        itens.append(novo_item(
            destinatario_nome=destinatario, destinatario_cidade=dest_cidade, destinatario_uf=dest_uf,
            material_codigo=material.group(1) if material else None,
            material_descricao=' '.join(descricao) or embalagem,
            especie=especie_de(embalagem), quantidade=int(volumes), peso_kg=numero_br(bruto),
            ref_cliente=ref))
        campos.append((f'Item {len(itens)}', f'{volumes} {embalagem.split("/")[0].strip()} · {bruto} kg (peso bruto)'
                       + (f' · material {material.group(1)}' if material else '')))

    onu = re.search(r'\bUN\s*(\d{4}),.*?\n?\s*(\d(?:\.\d)?),\s*(I{1,3})\b', texto, re.S)
    obs = None
    if onu:
        obs = f'ONU {onu.group(1)} CLASSE {onu.group(2)} GE {onu.group(3)}'
    carga = nova_carga(
        ref_cliente=ref, coleta_data=coleta_data, coleta_hora=coleta_hora,
        entrega_data=entrega_data, entrega_hora=entrega_hora,
        coleta_nome=coleta_nome, coleta_cidade=coleta_cidade, coleta_cnpj=coleta_cnpj,
        tipo_veiculo=None, onu=onu.group(1) if onu else None,
        risco=_numero_risco(onu.group(2), onu.group(3)) if onu else None,
        notas=obs, itens=itens)
    if onu:
        campos.append(('UN', f'{onu.group(1)} · classe {onu.group(2)} · grupo {onu.group(3)}'))
    carga['documento'] = {'campos': [[rotulo, valor] for rotulo, valor in campos if valor]}
    return carga


def _numero_risco(classe, grupo):
    """Número de risco mais comum por classe/grupo de embalagem (o operador confere na tela)."""
    tabela = {('3', 'III'): '30', ('3', 'II'): '33', ('3', 'I'): '33', ('8', 'III'): '80',
              ('8', 'II'): '80', ('9', 'III'): '90', ('6.1', 'III'): '60', ('6.1', 'II'): '60',
              ('5.1', 'III'): '50', ('5.1', 'II'): '50'}
    return tabela.get((classe, grupo))


def extrair(msg):
    cargas, avisos = [], []
    for nome, texto in _textos_pdf(msg):
        carga = _uma_ordem(texto)
        carga['documento']['anexo'] = nome
        if not carga['itens']:
            avisos.append(f'{nome}: não encontrei a linha do item (volumes/peso).')
        if carga['onu'] and carga['risco']:
            avisos.append(f'{nome}: nº de risco {carga["risco"]} deduzido da classe — confira.')
        cargas.append(carga)
    return cargas, avisos
