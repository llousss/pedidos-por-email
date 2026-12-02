"""Planilha .xls antiga (Excel 97-2003) anexa: guardada na chegada, lida em texto e recuperável do Gmail."""
import os
import sys
import tempfile
from datetime import datetime
from email.message import EmailMessage

import xlrd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import entrada  # noqa: E402
from armazenamento import Armazenamento  # noqa: E402

OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'


def _eml(nome, tipo, dados):
    m = EmailMessage()
    m['From'] = 'Alfa <support@alfa.example>'
    m['Subject'] = 'COLETA - 4505280273'
    m['Message-ID'] = '<x@alfa.example>'
    m.set_content('Segue formulário de coleta em anexo.')
    principal, sub = tipo.split('/')
    m.add_attachment(dados, maintype=principal, subtype=sub, filename=nome)
    return m.as_bytes()


def test_xls_anexo_e_guardado_mesmo_como_octet_stream():
    for tipo in ('application/vnd.ms-excel', 'application/octet-stream'):
        msg = entrada.de_eml(_eml('TranspX___Jacarei.xls', tipo, OLE + b'resto'))
        assert [(n, m) for n, m, _ in msg.anexos] == [('TranspX___Jacarei.xls', entrada.MIME_XLS)]
    assert entrada.de_eml(_eml('foto.exe', 'application/octet-stream', b'MZ')).anexos == []


def test_xls_vai_pelo_xlrd(monkeypatch):
    lidos = []
    monkeypatch.setattr(entrada, '_texto_xls', lambda conteudo, linhas_max: lidos.append(conteudo) or 'ok')
    assert entrada.texto_planilha(OLE + b'x') == 'ok' and lidos


class _Celula:
    def __init__(self, ctype, value):
        self.ctype, self.value = ctype, value


def test_celulas_do_xls_viram_texto_limpo():
    assert entrada._celula_xls(_Celula(xlrd.XL_CELL_NUMBER, 4505280273.0), 0) == '4505280273'
    assert entrada._celula_xls(_Celula(xlrd.XL_CELL_NUMBER, 12.5), 0) == '12.5'
    assert entrada._celula_xls(_Celula(xlrd.XL_CELL_DATE, 46301.0), 0) == '06/10/2026'
    assert entrada._celula_xls(_Celula(xlrd.XL_CELL_DATE, 1 / 3), 0) == '08:00'
    assert entrada._celula_xls(_Celula(xlrd.XL_CELL_TEXT, ' MARA '), 0) == 'MARA'
    assert entrada._celula_xls(_Celula(xlrd.XL_CELL_EMPTY, ''), 0) == ''


def test_completar_anexos_so_guarda_o_que_falta():
    db = Armazenamento(os.path.join(tempfile.mkdtemp(), 't.db'))
    msg = entrada.Mensagem(message_id='<a>', remetente='a@b.com', remetente_nome='', assunto='x',
                           data=datetime(2026, 10, 7), corpo='c', origem='gmail')
    mensagem_id, _ = db.salvar_mensagem(msg, 'pronta', remetente_id='alfa', gmail_id='g1')
    planilha = ('f.xls', entrada.MIME_XLS, OLE + b'1')
    assert db.completar_anexos(mensagem_id, [planilha]) == ['f.xls']
    assert db.completar_anexos(mensagem_id, [planilha]) == []
    assert [a['nome'] for a in db.mensagem(mensagem_id)['anexos']] == ['f.xls']
    assert [m['id'] for m in db.mensagens_gmail_desde('2026-10-01')] == [mensagem_id]
