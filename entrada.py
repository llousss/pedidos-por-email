"""Transforma o que chega (e-mail bruto do Gmail, .eml enviado na tela ou PDF) numa Mensagem.

Segurança: anexos só são guardados se forem PDF ou planilha (.xlsx/.xls) e até ANEXO_MAX bytes;
nada é executado nem aberto fora do pypdf/openpyxl/xlrd. A autenticação (SPF/DKIM/DMARC) vem do
cabeçalho Authentication-Results que o próprio Gmail grava na entrega; e-mail de remetente fora da lista nunca chega à extração.
"""
import email
import email.policy
import email.utils
import hashlib
import html
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

ANEXO_MAX = 10 * 1024 * 1024
MIME_XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
MIME_XLS = 'application/vnd.ms-excel'   # Excel 97-2003 (ex.: formulário de coleta da Alfa Jacareí)
MIMES_PLANILHA = {MIME_XLSX, MIME_XLS}
MIMES_ANEXO = {'application/pdf'} | MIMES_PLANILHA
_MIME_POR_EXTENSAO = {'.pdf': 'application/pdf', '.xlsx': MIME_XLSX, '.xls': MIME_XLS}


@dataclass
class Mensagem:
    message_id: str
    remetente: str                 # e-mail de quem mandou (já resolvido em encaminhamentos)
    remetente_nome: str
    assunto: str
    data: datetime
    corpo: str
    anexos: list = field(default_factory=list)   # [(nome, mime, bytes)]
    autenticado: bool | None = None              # None = não dá para saber (upload manual)
    origem: str = 'upload'                       # 'gmail' ou 'upload'
    encaminhada_por: str | None = None
    referencias: list = field(default_factory=list)  # Message-IDs de In-Reply-To/References (conversa)

    @property
    def dominio(self):
        return self.remetente.rsplit('@', 1)[-1].lower() if '@' in self.remetente else ''


# ----------------------------------------------------------------------------------------------
# Texto
# ----------------------------------------------------------------------------------------------
class _HtmlParaTexto(HTMLParser):
    QUEBRA = {'br', 'p', 'div', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'table', 'blockquote'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes = []
        self._ignorar = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('style', 'script', 'head'):
            self._ignorar += 1
        elif tag in self.QUEBRA:
            self.partes.append('\n')
        elif tag == 'td':
            self.partes.append('  ')

    def handle_endtag(self, tag):
        if tag in ('style', 'script', 'head') and self._ignorar:
            self._ignorar -= 1
        elif tag in self.QUEBRA:
            self.partes.append('\n')

    def handle_data(self, data):
        if not self._ignorar:
            self.partes.append(data)


def html_para_texto(conteudo):
    parser = _HtmlParaTexto()
    parser.feed(conteudo)
    return limpar_texto(html.unescape(''.join(parser.partes)))


_RUIDO_IMPRESSAO = [
    re.compile(r'^\d{2}/\d{2}/\d{4},? \d{2}:\d{2}\s.*(E-mail de|Gmail)'),  # cabeçalho da impressão do Gmail
    re.compile(r'^https?://mail\.google\.com/'),                         # rodapé com a URL
]


def limpar_texto(texto):
    linhas = []
    for linha in (texto or '').replace('\r\n', '\n').replace('\r', '\n').replace('\xa0', ' ').split('\n'):
        linha = linha.rstrip()
        if any(r.search(linha.strip()) for r in _RUIDO_IMPRESSAO):
            continue
        linhas.append(linha)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(linhas)).strip()


def texto_planilha(conteudo, linhas_max=300):
    """Planilha .xlsx ou .xls em texto (uma linha por linha da planilha, células separadas por ' | ')."""
    if conteudo[:8] == b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':  # .xls antigo (OLE2/BIFF), mesmo com nome .xlsx
        return _texto_xls(conteudo, linhas_max)
    from openpyxl import load_workbook
    livro = load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
    saida = []
    try:
        for aba in livro.worksheets:
            saida.append(f'[aba {aba.title}]')
            for linha in aba.iter_rows(values_only=True):
                celulas = ['' if v is None else (v.strftime('%d/%m/%Y') if hasattr(v, 'strftime') else str(v).strip())
                           for v in linha]
                if any(celulas):
                    saida.append(' | '.join(celulas).rstrip(' |'))
                if len(saida) >= linhas_max:
                    return '\n'.join(saida)
    finally:
        livro.close()
    return '\n'.join(saida)


def _celula_xls(celula, datemode):
    import xlrd
    if celula.ctype == xlrd.XL_CELL_DATE:
        try:
            valor = xlrd.xldate_as_datetime(celula.value, datemode)
        except (ValueError, OverflowError):
            return str(celula.value)
        if celula.value < 1:  # só hora (ex.: 08:00)
            return valor.strftime('%H:%M')
        return valor.strftime('%d/%m/%Y %H:%M' if valor.hour or valor.minute else '%d/%m/%Y')
    if celula.ctype == xlrd.XL_CELL_NUMBER:
        return str(int(celula.value)) if float(celula.value).is_integer() else str(celula.value)
    if celula.ctype in (xlrd.XL_CELL_TEXT,):
        return celula.value.strip()
    return ''  # vazia, erro ou booleano de formulário


def _texto_xls(conteudo, linhas_max):
    # xlrd 2.x só lê o formato binário antigo; não executa macro nem fórmula (usa o valor gravado).
    import xlrd
    livro = xlrd.open_workbook(file_contents=conteudo, on_demand=True)
    saida = []
    try:
        for indice in range(livro.nsheets):
            aba = livro.sheet_by_index(indice)
            saida.append(f'[aba {aba.name}]')
            for r in range(aba.nrows):
                celulas = [_celula_xls(c, livro.datemode) for c in aba.row(r)]
                if any(celulas):
                    saida.append(' | '.join(c for c in celulas if c))
                if len(saida) >= linhas_max:
                    return '\n'.join(saida)
            livro.unload_sheet(indice)
    finally:
        livro.release_resources()
    return '\n'.join(saida)


def texto_pdf(conteudo):
    from pypdf import PdfReader
    leitor = PdfReader(io.BytesIO(conteudo))
    return limpar_texto('\n'.join((pagina.extract_text() or '') for pagina in leitor.pages))


# ----------------------------------------------------------------------------------------------
# Encaminhamentos e grupos
# ----------------------------------------------------------------------------------------------
_CABECALHO_ENCAMINHADO = re.compile(
    r'^\s*(?:De|From):\s*(?:\*?\s*)?(?P<nome>[^<\n]*?)\s*<(?P<email>[^>\s]+@[^>\s]+)>', re.M | re.I)


def remetente_encaminhado(corpo, dominios_internos=()):
    """(nome, email) do primeiro 'De: Nome <email>' externo do corpo, para e-mails encaminhados.

    Pula enderecoços internos: num encaminhamento de algo que passou pelo grupo, o primeiro 'De:' é
    "Fulano via Operacional <operacional@...>" e o autor de verdade aparece no 'De:' seguinte.
    """
    primeiro = None
    for achado in _CABECALHO_ENCAMINHADO.finditer(corpo or ''):
        nome = re.sub(r"\s+via\s+.+$", '', achado.group('nome').strip(" '\"*")).strip(" '\"")
        endereco = achado.group('email').strip().lower()
        primeiro = primeiro or (nome, endereco)
        if endereco.rsplit('@', 1)[-1] not in dominios_internos:
            return nome, endereco
    return primeiro


def resolver_remetente(msg, dominios_internos):
    """Quando o remetente é interno (grupo do Google ou alguém que encaminhou), usa o original.

    O Google Groups reescreve o From para o grupo ("Fulano via Operacional") e guarda o autor em
    X-Original-Sender; quem encaminha à mão deixa o 'De:' original no corpo.
    """
    if msg.dominio not in dominios_internos:
        return msg
    original = remetente_encaminhado(msg.corpo, dominios_internos)
    if original:
        msg.encaminhada_por = msg.remetente
        msg.remetente_nome, msg.remetente = original
    return msg


# ----------------------------------------------------------------------------------------------
# E-mail bruto (.eml / Gmail raw)
# ----------------------------------------------------------------------------------------------
def autenticacao_ok(cabecalhos):
    """True se o Gmail registrou dmarc=pass, ou spf/dkim=pass; False se algum falhou; None se não há."""
    resultados = ' '.join(cabecalhos or []).lower()
    if not resultados:
        return None
    if 'dmarc=pass' in resultados:
        return True
    if re.search(r'\b(dmarc|spf|dkim)=(fail|softfail)\b', resultados) and 'dkim=pass' not in resultados:
        return False
    return bool(re.search(r'\b(spf|dkim)=pass\b', resultados))


def _texto_da_parte(parte):
    try:
        return parte.get_content()
    except (LookupError, UnicodeError):  # charset desconhecido ou inválido
        return (parte.get_payload(decode=True) or b'').decode('latin-1', errors='replace')


def _corpo_e_anexos(mensagem):
    texto, html_corpo, anexos = None, None, []
    for parte in mensagem.walk():
        if parte.is_multipart():
            continue
        mime = parte.get_content_type()
        nome = parte.get_filename()
        if nome or parte.get_content_disposition() == 'attachment':
            dados = parte.get_payload(decode=True) or b''
            extensao = '.' + (nome or '').lower().rsplit('.', 1)[-1] if '.' in (nome or '') else ''
            if mime in ('application/octet-stream', 'application/x-msexcel', 'application/excel') \
                    and extensao in _MIME_POR_EXTENSAO:
                mime = _MIME_POR_EXTENSAO[extensao]
            if mime in MIMES_ANEXO and len(dados) <= ANEXO_MAX:
                anexos.append((nome or 'anexo.pdf', mime, dados))
            continue
        if mime == 'text/plain' and texto is None:
            texto = _texto_da_parte(parte)
        elif mime == 'text/html' and html_corpo is None:
            html_corpo = _texto_da_parte(parte)
    corpo = limpar_texto(texto) if texto and texto.strip() else html_para_texto(html_corpo or '')
    return corpo, anexos


def de_eml(bruto, origem='upload', dominios_internos=()):
    mensagem = email.message_from_bytes(bruto, policy=email.policy.default)
    corpo, anexos = _corpo_e_anexos(mensagem)
    nome, endereco = email.utils.parseaddr(str(mensagem.get('From', '')))
    original = mensagem.get('X-Original-Sender')
    dominio_from = (endereco or '').rsplit('@', 1)[-1].lower()
    if original and '@' in original and dominio_from in dominios_internos:  # só o grupo interno grava este cabeçalho
        endereco = original.strip()
        nome = re.sub(r"\s+via\s+.+$", '', nome).strip(" '\"")
    try:
        data = email.utils.parsedate_to_datetime(str(mensagem.get('Date')))
        data = data.astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        data = datetime.now()
    message_id = str(mensagem.get('Message-ID') or '').strip() or \
        '<sem-id-' + hashlib.sha256(bruto).hexdigest()[:32] + '>'
    msg = Mensagem(
        message_id=message_id, remetente=(endereco or '').lower(), remetente_nome=nome or '',
        assunto=str(mensagem.get('Subject') or ''), data=data, corpo=corpo, anexos=anexos,
        autenticado=autenticacao_ok(mensagem.get_all('Authentication-Results')), origem=origem,
        referencias=re.findall(r'<[^<>\s]+>', f"{mensagem.get('In-Reply-To') or ''} {mensagem.get('References') or ''}"))
    return resolver_remetente(msg, dominios_internos)


# ----------------------------------------------------------------------------------------------
# PDF enviado na tela: impressão do e-mail (Gmail > Imprimir) ou o próprio anexo do cliente
# ----------------------------------------------------------------------------------------------
_DATA_PT = re.compile(r'(\d{1,2}) de (\w{3})\.? de (\d{4}) (?:às|as) (\d{1,2}):(\d{2})', re.I)
_MESES = {'jan': 1, 'fev': 2, 'mar': 3, 'abr': 4, 'mai': 5, 'jun': 6, 'jul': 7, 'ago': 8,
          'set': 9, 'out': 10, 'nov': 11, 'dez': 12}


def de_pdf(nome, conteudo, dominios_internos=()):
    texto = texto_pdf(conteudo)
    assunto = re.search(r'^\s*(?:Subject|Assunto):\s*(.+)$', texto, re.M)
    original = remetente_encaminhado(texto, dominios_internos)
    if not (assunto and original):
        # Não é a impressão de um e-mail: é o documento do cliente (ex.: ordem de expedição SAP).
        return Mensagem(
            message_id='<upload-' + hashlib.sha256(conteudo).hexdigest()[:32] + '>', remetente='',
            remetente_nome='', assunto=nome, data=datetime.now(), corpo='',
            anexos=[(nome, 'application/pdf', conteudo)], origem='upload')
    data = datetime.now()
    achada = _DATA_PT.search(texto)
    if achada and achada.group(2).lower()[:3] in _MESES:
        dia, mes, ano, hora, minuto = achada.groups()
        data = datetime(int(ano), _MESES[mes.lower()[:3]], int(dia), int(hora), int(minuto))
    msg = Mensagem(
        message_id='<upload-' + hashlib.sha256(conteudo).hexdigest()[:32] + '>',
        remetente=original[1], remetente_nome=original[0], assunto=assunto.group(1).strip(),
        data=data, corpo=texto, origem='upload')
    return resolver_remetente(msg, dominios_internos)
