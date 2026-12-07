"""Modo demonstração (demo.py): os e-mails de exemplo passam pelo extrator e pelo de-para reais com o ERP de exemplo,
e o app sobe sem rede. O demo.preparar troca funções de módulos (ERP, buscas), então roda num processo separado."""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import demo  # noqa: E402
import extratores  # noqa: E402
import programacao  # noqa: E402
from processamento import carregar_config, remetente_por_id  # noqa: E402

PASTA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_emails_de_exemplo_viram_propostas_com_o_erp_de_exemplo():
    cfg = carregar_config(PASTA)
    alfa = remetente_por_id(cfg, 'alfa')
    resolvedor = demo._resolvedor_demo()(conn=None, veiculos=cfg['veiculos'])
    primeira, segunda = demo.emails_de_exemplo()[:2]
    nome, cargas, avisos = extratores.extrair(primeira, alfa)
    assert nome == 'alfa_ot' and avisos == [] and len(cargas) == 2
    lambdaplast, omega = (programacao.montar(c, alfa, resolvedor, cfg['tipo_operacao']) for c in cargas)
    assert lambdaplast['itens'][0]['cod_destinatario']['valor'] == 2501
    assert lambdaplast['itens'][0]['cod_destinatario']['confianca'] == 'alta'
    assert lambdaplast['cod_linha']['valor'] == 'JACSUZ' and not lambdaplast['duplicadas']
    assert [d['CODIGO'] for d in omega['duplicadas']] == [90412]          # referência que já tem PC: alerta
    nova = programacao.montar(extratores.extrair(segunda, alfa)[1][0], alfa, resolvedor, cfg['tipo_operacao'])
    assert nova['itens'][0]['cod_destinatario']['valor'] == 2601
    assert nova['itens'][0]['cod_destinatario']['confianca'] == 'media'   # cliente novo: pede conferência
    assert nova['cod_linha']['valor'] == 'JACCMC'


ROTEIRO = r"""
import json, socket, sys
def sem_rede(*args, **kwargs):
    raise AssertionError('o modo demonstração tentou abrir conexão de rede')
socket.socket.connect = sem_rede
socket.create_connection = sem_rede
import demo
app = demo.preparar(sys.argv[1])
c = app.app.test_client()
login = c.post('/login', data={'login': demo.LOGIN_DEMO, 'senha': demo.SENHA_PADRAO_DEMO})
fila = c.get('/')
conferencia = c.get('/mensagem/1')
simulado = c.post('/api/carga/1/cadastrar', json={}, headers={'X-Requested-With': 'pedidos-email'})
print(json.dumps({
    'login': login.status_code, 'fila': fila.status_code, 'conferencia': conferencia.status_code,
    'tem_ot': '5520417' in conferencia.get_data(as_text=True),
    'status': sorted(m['status'] for s in ('pronta', 'ignorada', 'erro') for m in app.DB.mensagens_por_status(s)),
    'simulado': simulado.status_code, 'simulacao': (simulado.get_json() or {}).get('simulacao'),
    'encaixe': c.get('/api/carga/1/sugestoes').status_code,
}))
"""


def test_demo_sobe_sem_rede_e_sem_erp():
    ambiente = {**os.environ, 'PYTHONUTF8': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'DEMO_SENHA': ''}
    saida = subprocess.run([sys.executable, '-c', ROTEIRO, tempfile.mkdtemp(prefix='pedidos_demo_teste_')], cwd=PASTA, env=ambiente,
                           capture_output=True, text=True, timeout=120)
    assert saida.returncode == 0, saida.stderr[-2000:]
    r = json.loads(saida.stdout.strip().splitlines()[-1])
    assert (r['login'], r['fila'], r['conferencia']) == (302, 200, 200) and r['tem_ot']
    assert r['status'] == ['ignorada', 'ignorada', 'pronta', 'pronta']
    assert (r['simulado'], r['simulacao']) == (200, True)   # "Cadastrar" mostra o que seria gravado, sem gravar
    assert r['encaixe'] == 503                                # o que lê o ERP direto avisa que o ERP não respondeu
