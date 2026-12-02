"""Lê a caixa de programação pelo Gmail API (somente leitura) e entrega cada e-mail novo ao Processador.

Acesso: service account do Google Cloud com delegação em todo o domínio (domain-wide delegation)
restrita ao escopo gmail.readonly, atuando só como GMAIL_USUARIO (ex.: pedidos@...).
Nada é apagado, marcado ou respondido na caixa; o controle do que já foi lido fica no SQLite.

Variáveis:
    GMAIL_USUARIO          caixa lida (obrigatória para ligar a captura)
    GMAIL_CREDENCIAIS      JSON da service account (padrão: GOOGLE_APPLICATION_CREDENTIALS)
    GMAIL_CONSULTA         filtro de busca do Gmail (padrão: 'in:inbox newer_than:3d')
    GMAIL_INTERVALO_S      intervalo entre leituras (padrão: 180)
"""
import base64
import logging
import os
import threading
import time

import entrada

log = logging.getLogger(__name__)
ESCOPOS = ['https://www.googleapis.com/auth/gmail.readonly']


def configurada():
    # GMAIL_DESLIGADO=1: instância de teste no servidor, que não pode ler a caixa junto com a oficial.
    return bool(os.environ.get('GMAIL_USUARIO')) and os.environ.get('GMAIL_DESLIGADO') != '1'


def _servico():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    caminho = os.environ.get('GMAIL_CREDENCIAIS') or os.environ.get('GOOGLE_APPLICATION_CREDENTIALS')
    credenciais = service_account.Credentials.from_service_account_file(
        caminho, scopes=ESCOPOS, subject=os.environ['GMAIL_USUARIO'])
    return build('gmail', 'v1', credentials=credenciais, cache_discovery=False)


def ler_uma_vez(processador, servico=None):
    """Busca as mensagens do filtro e processa as que ainda não estão no banco. Devolve quantas entraram."""
    servico = servico or _servico()
    consulta = os.environ.get('GMAIL_CONSULTA') or 'in:inbox newer_than:3d'
    ids, pagina = [], None
    while True:
        resposta = servico.users().messages().list(userId='me', q=consulta, pageToken=pagina, maxResults=100).execute()
        ids += [m['id'] for m in resposta.get('messages', [])]
        pagina = resposta.get('nextPageToken')
        if not pagina or len(ids) >= 500:
            break
    novas = 0
    internos = tuple(processador.cfg['dominios_internos'])
    for gmail_id in reversed(ids):  # mais antigas primeiro
        if processador.db.estado(f'gmail:{gmail_id}'):
            continue
        bruto = servico.users().messages().get(userId='me', id=gmail_id, format='raw').execute()['raw']
        try:
            msg = entrada.de_eml(base64.urlsafe_b64decode(bruto), origem='gmail', dominios_internos=internos)
            _, criada = processador.receber(msg, gmail_id=gmail_id, em_segundo_plano=True)
        except Exception:
            # E-mail com defeito: registra e segue; senão ele travaria a fila inteira a cada leitura.
            log.exception('Gmail: não consegui ler a mensagem %s; pulando', gmail_id)
            processador.db.estado(f'gmail:{gmail_id}', 'erro')
            continue
        processador.db.estado(f'gmail:{gmail_id}', '1')
        novas += int(criada)
    processador.db.estado('gmail:ultima_leitura', time.strftime('%Y-%m-%d %H:%M:%S'))
    return novas


def anexos(gmail_id, dominios_internos=(), servico=None):
    """Anexos aceitos de uma mensagem já lida (para recuperar o que a versão antiga descartava)."""
    servico = servico or _servico()
    bruto = servico.users().messages().get(userId='me', id=gmail_id, format='raw').execute()['raw']
    return entrada.de_eml(base64.urlsafe_b64decode(bruto), origem='gmail', dominios_internos=dominios_internos).anexos


def iniciar(processador):
    """Thread em segundo plano; erro numa leitura só é registrado e a próxima tenta de novo."""
    intervalo = int(os.environ.get('GMAIL_INTERVALO_S') or 180)

    def laco():
        servico = None
        while True:
            try:
                servico = servico or _servico()
                novas = ler_uma_vez(processador, servico)
                processador.db.estado('gmail:ultimo_erro', '-')
                if novas:
                    log.info('Gmail: %s mensagem(ns) nova(s)', novas)
            except Exception as erro:
                servico = None
                log.exception('Falha ao ler o Gmail')
                processador.db.estado('gmail:ultimo_erro', f'{time.strftime("%d/%m %H:%M")} {erro}'[:300])
            time.sleep(intervalo)

    threading.Thread(target=laco, name='captura-gmail', daemon=True).start()


def testar(quantidade=5):
    """Confere o acesso sem processar nada: lista as últimas mensagens da caixa (data, remetente, assunto)."""
    import configuracao
    configuracao.carregar(os.path.dirname(os.path.abspath(__file__)))
    if not configurada():
        raise SystemExit('GMAIL_USUARIO não está no .env.')
    servico = _servico()
    resposta = servico.users().messages().list(userId='me', q=os.environ.get('GMAIL_CONSULTA') or 'in:inbox',
                                               maxResults=quantidade).execute()
    print(f"Acesso OK à caixa {os.environ['GMAIL_USUARIO']}. Últimas mensagens:")
    for m in resposta.get('messages', []):
        meta = servico.users().messages().get(userId='me', id=m['id'], format='metadata',
                                              metadataHeaders=['From', 'Subject', 'Date']).execute()
        cab = {h['name']: h['value'] for h in meta['payload']['headers']}
        print(f"- {cab.get('Date', '')[:25]} | {cab.get('From', '')[:45]} | {cab.get('Subject', '')[:60]}")


if __name__ == '__main__':
    import sys
    if sys.argv[1:] != ['testar']:
        raise SystemExit('Uso: python captura_gmail.py testar')
    sys.stdout.reconfigure(encoding='utf-8')
    testar()
