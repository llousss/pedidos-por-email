"""Formato comum que todo extrator devolve, antes do de-para com os códigos do ERP.

Uma *carga* vira uma programação (PROGRAMACAO_CARGA); cada *item* vira uma linha da ITEM_PROG_CARGA. Os campos são o
que o e-mail diz, em texto: quem traduz para código (cliente, produto, linha) é o depara.py.
Datas em 'AAAA-MM-DD' e horas em 'HH:MM'; o que o e-mail não informa fica None.
"""
import re
import unicodedata
from datetime import date

ESPECIES = (  # (palavra no e-mail, espécie gravada) — a primeira que aparecer ganha
    ('BIG BAG', 'BIG BAG'), ('BIGBAG', 'BIG BAG'), ('BAG', 'BIG BAG'), ('IBC', 'IBC'),
    ('CONTAINER', 'IBC'), ('TAMBOR', 'TAMBOR'), ('DRUM', 'TAMBOR'), ('BOMBONA', 'BOMBONA'), ('PALLET', 'PALLET'),
    ('PALETE', 'PALLET'), ('SACO', 'SACO'), ('CAIXA', 'CAIXA'), ('FARDO', 'FARDO'),
)
TIPOS_VEICULO = ('CARRETA', 'BITREM', 'TRUCK', 'TOCO', '3/4', 'VUC', 'VAN', 'PICKUP')


def nova_carga(**campos):
    carga = {
        'ref_cliente': None,        # OT / nº de referência do cliente (vai no REF_PEDIDO dos itens)
        'coleta_data': None, 'coleta_hora': None,
        'entrega_data': None, 'entrega_hora': None,
        'coleta_nome': None, 'coleta_cidade': None, 'coleta_uf': None, 'coleta_cnpj': None,
        'tipo_veiculo': None,       # texto do e-mail: TRUCK, CARRETA, 3/4...
        'onu': None,                # ex.: '1866' (só o número ONU)
        'risco': None,              # ex.: '30' (número de risco), quando o e-mail traz
        'observacao': None,         # sugestão para o OBSERVACOES da programação
        'entrega_terminal_nome': None,    # onde descarrega, se não é o destinatário (vai no TERMINAL_ENTREGA)
        'entrega_terminal_cidade': None,
        'notas': None,              # o que mais o e-mail diz (só aparece na tela)
        'itens': [],
    }
    carga.update(campos)
    return carga


def limpar_ref(ref):
    """Referência no formato que o operacional usa no REF_PEDIDO: 'OT 5460998' -> '5460998' (OT nunca vai
    escrito), 'OM 24497351' -> 'OM24497351', 'CC 7592-7118' -> 'CC7592-7118'."""
    if not ref:
        return ref
    ref = re.sub(r'\s+', ' ', str(ref)).strip()
    ref = re.sub(r'^(O\.?T\.?|N[º°o]\.?)\s*[:#-]?\s*(?=\d)', '', ref, flags=re.I)
    return re.sub(r'^(OM|CC)\s+(?=\d)', r'\1', ref, flags=re.I)


def novo_item(**campos):
    item = {
        'destinatario_nome': None, 'destinatario_cnpj': None,
        'destinatario_cidade': None, 'destinatario_uf': None,
        'entrega_cidade': None, 'entrega_uf': None,  # quando a entrega é num local diferente do cliente
        'material_codigo': None, 'material_descricao': None,
        'especie': None, 'quantidade': None, 'peso_kg': None,
        'ref_cliente': None,
    }
    item.update(campos)
    return item


def normalizar(texto):
    """Maiúsculas, sem acento e com espaços simples: para comparar nomes e cidades."""
    if not texto:
        return ''
    texto = unicodedata.normalize('NFKD', str(texto)).encode('ascii', 'ignore').decode()
    return re.sub(r'\s+', ' ', re.sub(r'[^A-Z0-9/ ]', ' ', texto.upper())).strip()


_APELIDOS_CIDADE = {
    'SBC': 'SAO BERNARDO DO CAMPO', 'S B CAMPO': 'SAO BERNARDO DO CAMPO', 'SCS': 'SAO CAETANO DO SUL',
    'SJC': 'SAO JOSE DOS CAMPOS', 'SJP': 'SAO JOSE DOS PINHAIS', 'STO ANDRE': 'SANTO ANDRE',
    'SP': 'SAO PAULO', 'SAMPA': 'SAO PAULO', 'RJ': 'RIO DE JANEIRO', 'BH': 'BELO HORIZONTE',
    'POA': 'PORTO ALEGRE', 'CWB': 'CURITIBA', 'GRU': 'GUARULHOS', 'CPS': 'CAMPINAS',
}


def normalizar_cidade(texto):
    """Como normalizar(), trocando apelidos comuns (SBC, SJC...) pelo nome do município."""
    cidade = normalizar(texto)
    return _APELIDOS_CIDADE.get(cidade, cidade)


def numero_br(texto):
    """'6.750,240' -> 6750.24; '6000.000' -> 6000.0; '26.500' (milhar) -> 26500.0."""
    if texto is None:
        return None
    t = str(texto).strip().replace(' ', '')
    if not t:
        return None
    if ',' in t:
        t = t.replace('.', '').replace(',', '.')
    elif re.fullmatch(r'\d{1,3}(\.\d{3})+', t):
        t = t.replace('.', '')
    try:
        return float(t)
    except ValueError:
        return None


def especie_de(texto):
    alvo = normalizar(texto)
    for palavra, especie in ESPECIES:
        if re.search(rf'\b{palavra}', alvo):
            return especie
    return None


def tipo_veiculo_de(texto):
    alvo = normalizar(texto)
    for tipo in TIPOS_VEICULO:
        if re.search(rf'(?<![\w/]){re.escape(tipo)}(?![\w/])', alvo):
            return tipo
    return None


def quantidade_por_peso(descricao, peso_kg):
    """Volumes a partir do peso unitário da descricaoção ('TAMBOR 194KG' e 2328 kg -> 12).

    Usa o último 'N KG' da descricaoção (em 'SC 25 KG PALLET 1000 KG' a unidade é o pallet).
    Só devolve quando a divisão é exata (tolerância de 1%), senão é chute.
    """
    if not descricao or not peso_kg:
        return None
    pesos = re.findall(r'(\d+(?:[.,]\d+)?)\s*KG', normalizar(descricao).replace(' KG', 'KG'))
    if not pesos:
        return None
    unitario = numero_br(pesos[-1])
    if not unitario:
        return None
    qtd = peso_kg / unitario
    return int(round(qtd)) if qtd >= 1 and abs(qtd - round(qtd)) <= 0.01 * qtd else None


def trecho(inicio, fim):
    """Posição [inicio, fim) no corpo do e-mail de onde a carga saiu (vai junto no JSON extraído)."""
    return {'inicio': int(inicio), 'fim': int(fim)} if fim > inicio else None


def localizar_trecho(corpo, literal, ref=None):
    """Acha no corpo o trecho copiado pela IA, ignorando diferenças de espaço/quebra e de maiúsculas.

    Compara palavra a palavra: começa nas primeiras palavras do literal e termina nas últimas, depois
    delas. Sem achar, cai na linha que tem a referência (OT/pedido). Devolve trecho() ou None.
    """
    corpo = corpo or ''
    palavras = [(m.start(), m.end(), m.group().lower()) for m in re.finditer(r'\S+', corpo)]
    alvo = [p.lower() for p in (literal or '').split()]
    if alvo and palavras:
        texto = [p[2] for p in palavras]
        n = min(5, len(alvo))
        for i in range(len(texto) - n + 1):
            if texto[i:i + n] != alvo[:n]:
                continue
            fim_i = i + n - 1
            k = min(5, len(alvo) - n)
            if k:  # fim: as últimas k palavras do literal, depois do começo e não longe demais
                limite = min(len(texto), i + len(alvo) * 2 + 10)
                for j in range(i + n, limite - k + 1):
                    if texto[j:j + k] == alvo[-k:]:
                        fim_i = j + k - 1
                        break
                else:
                    fim_i = min(len(texto), i + len(alvo)) - 1
            return trecho(palavras[i][0], palavras[fim_i][1])
    if ref:
        achado = re.search(rf'(?<!\d)0*{re.escape(str(ref).lstrip("0") or "0")}(?!\d)', corpo)
        if achado:
            inicio = corpo.rfind('\n', 0, achado.start()) + 1
            fim = corpo.find('\n', achado.end())
            return trecho(inicio, len(corpo) if fim < 0 else fim)
    return None


def data_dia_mes(dia, mes, referencia):
    """Completa o ano de 'dd/mm' pela data do e-mail (dezembro -> janeiro vira o ano seguinte)."""
    ano = referencia.year
    if int(mes) < referencia.month - 6:
        ano += 1
    try:
        return date(ano, int(mes), int(dia)).isoformat()
    except ValueError:
        return None
