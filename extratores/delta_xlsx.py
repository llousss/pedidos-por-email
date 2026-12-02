"""Programação da Delta (Industrial/SBC): planilha "Solicitação de Carregamento DD.MM.AAAA TranspX.xlsx".

Cabeçalho (procurado nas primeiras linhas, a ordem pode mudar):
    DATA DE CARREGAMENTO | TRANSPORTADORA | OC | CHEGADA DO VEÍCULO | FORNECIMENTO | Nº TRANSPORTE |
    CLIENTE | CIDADE RECEBEDOR ORDEM | INCOTERM | ZT | ... | PRODUTO | PESO LÍQUIDO | UM. |
    QTE PALLETS | VEÍCULO | MOTORISTA | PLACA

Como o operacional cadastra: uma PC por Nº TRANSPORTE e cliente (REF_PEDIDO = nº do transporte; um
transporte com dois clientes são duas PCs) e um item por linha (fornecimento). O redespacho (FCA) é de
cada linha: um cliente do transporte pode ir para a transportadora de redespacho e o outro direto (CIP).
Linha sem cliente/transporte (a de totais) é ignorada.
"""
import io
from datetime import date, datetime, time

from entrada import MIME_XLSX
from .modelo import especie_de, normalizar, nova_carga, novo_item, numero_br, tipo_veiculo_de

NOME = 'delta_xlsx'
_COLUNAS = {  # nome normalizado no cabeçalho -> campo
    'DATA DE CARREGAMENTO': 'data', 'CHEGADA DO VEICULO': 'chegada', 'FORNECIMENTO': 'fornecimento',
    'N TRANSPORTE': 'transporte', 'NO TRANSPORTE': 'transporte', 'CLIENTE': 'cliente',
    'CIDADE RECEBEDOR ORDEM': 'cidade', 'PRODUTO': 'produto', 'PESO LIQUIDO': 'peso', 'UM': 'um',
    'QTE PALLETS': 'pallets', 'VEICULO': 'veiculo', 'TRANSPORTADORA': 'transportadora', 'OC': 'oc',
    'TRANSPORTADORA DE REDESPACHO': 'redespacho', 'CIDADE DO REDESPACHO': 'cidade_redespacho',
}


def _planilhas(msg):
    for nome, mime, dados in msg.anexos:
        if mime == MIME_XLSX:
            yield nome, dados


def _cabecalho(linha):
    mapa = {}
    for i, valor in enumerate(linha):
        campo = _COLUNAS.get(normalizar(valor).replace('/', ' ').strip()) if isinstance(valor, str) else None
        if campo and campo not in mapa:
            mapa[campo] = i
    return mapa if {'transporte', 'cliente', 'peso'} <= set(mapa) else None


def _linhas(dados):
    from openpyxl import load_workbook
    livro = load_workbook(io.BytesIO(dados), read_only=True, data_only=True)
    try:
        for aba in livro.worksheets:
            mapa = None
            for linha in aba.iter_rows(values_only=True):
                if mapa is None:
                    mapa = _cabecalho(linha)
                    continue
                valores = {campo: linha[i] if i < len(linha) else None for campo, i in mapa.items()}
                if valores.get('transporte') not in (None, '') and valores.get('cliente') not in (None, ''):
                    yield valores
    finally:
        livro.close()


def _texto(valor):
    return str(valor).replace('\xa0', ' ').strip() if valor is not None else ''


def _data(valor):
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    texto = _texto(valor)
    for formato in ('%d/%m/%Y', '%d.%m.%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(texto[:10], formato).date().isoformat()
        except ValueError:
            pass
    return None


def _hora(valor):
    if isinstance(valor, (datetime, time)):
        return f'{valor.hour:02d}:{valor.minute:02d}'
    if isinstance(valor, float) and 0 < valor < 1:  # hora como fração do dia
        minutos = round(valor * 24 * 60)
        return f'{minutos // 60:02d}:{minutos % 60:02d}'
    texto = _texto(valor)
    if len(texto) >= 4 and texto[:2].isdigit() and texto[2] in ':h':
        return f'{texto[:2]}:{texto[3:5]}'
    return None


def reconhece(msg):
    return any(True for _ in _planilhas(msg)) and any(
        True for _, dados in _planilhas(msg) for _ in _linhas(dados))


def extrair(msg):
    cargas, avisos, por_carga = [], [], {}
    for nome, dados in _planilhas(msg):
        try:
            linhas = list(_linhas(dados))
        except Exception:  # planilha corrompida/protegida: fica para a IA/operador
            avisos.append(f'{nome}: não consegui abrir a planilha.')
            continue
        for v in linhas:
            transporte = _texto(v['transporte']).split('.')[0]
            peso = v.get('peso')
            peso = float(peso) if isinstance(peso, (int, float)) else numero_br(_texto(peso))
            if peso and normalizar(v.get('um')) in ('T', 'TON'):
                peso *= 1000
            pallets = v.get('pallets')
            item = novo_item(
                destinatario_nome=_texto(v['cliente']) or None, destinatario_cidade=_texto(v.get('cidade')) or None,
                material_descricao=_texto(v.get('produto')) or None,
                especie='PALLET' if pallets else especie_de(_texto(v.get('produto'))),
                quantidade=int(pallets) if isinstance(pallets, (int, float)) and pallets else None,
                peso_kg=peso, ref_cliente=transporte)
            fornecimento = _texto(v.get('fornecimento')).split('.')[0]
            chave = (transporte, normalizar(_texto(v['cliente'])), normalizar(_texto(v.get('cidade'))))
            carga = por_carga.get(chave)
            if carga is None:
                carga = nova_carga(
                    ref_cliente=transporte, coleta_data=_data(v.get('data')), coleta_hora=_hora(v.get('chegada')),
                    coleta_nome='Delta Industrial', coleta_cidade='SAO BERNARDO DO CAMPO', coleta_uf='SP',
                    tipo_veiculo=tipo_veiculo_de(_texto(v.get('veiculo'))) or (_texto(v.get('veiculo')) or None),
                    notas=f'Planilha {nome}', itens=[])
                carga['_fornecimentos'] = []
                por_carga[chave] = carga
                cargas.append(carga)
            # redespacho da linha (FCA); se uma linha do mesmo cliente não trouxer, vale o das outras
            carga['entrega_terminal_nome'] = carga['entrega_terminal_nome'] or _texto(v.get('redespacho')) or None
            carga['entrega_terminal_cidade'] = carga['entrega_terminal_cidade'] or _texto(v.get('cidade_redespacho')) or None
            if fornecimento:
                carga['_fornecimentos'].append(fornecimento)
            carga['itens'].append(item)
    for carga in cargas:
        fornecimentos = carga.pop('_fornecimentos')
        if fornecimentos:
            carga['notas'] += f" · fornecimento{'s' if len(fornecimentos) > 1 else ''} {', '.join(fornecimentos)}"
    for carga in cargas:
        if not carga['coleta_data']:
            avisos.append(f'Transporte {carga["ref_cliente"]}: sem data de carregamento na planilha.')
    return cargas, avisos
