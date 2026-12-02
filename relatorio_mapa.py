"""Relatório de uso do mapa (/relatorios/mapa, fase F6 da repaginação): só lê a auditoria do SQLite local.

O que entra:
- Acessos: 'abriu_mapa' (gravado uma vez por dia em cada sessão de navegador, F2) e a TV da parede
  ('abriu_mapa' do usuário 'TV', 'tv_entrou' e 'tv_token_recusado', F4).
- Escolhas de veículo: cada 'veiculo' (POST /api/carga/<id>/veiculo) que pôs na carga uma placa diferente da que
  ela tinha. Vem do ranking quando logo depois, na mesma carga e com a mesma placa, há um 'encaixe_usou'
  (origem 'mapa' ou 'encaixe', com a posição no ranking e, desde a F6, os segundos entre abrir a carga e escolher);
  sem 'encaixe_usou' é a tela Veículos ou o bloco do veículo na tela do e-mail (as duas mandam o mesmo POST, sem
  ranking: não dá para separar uma da outra).
- O 'veiculo' que repete a placa da carga (troca só da saída, da carreta ou do WhatsApp) não é escolha.
"""
import json
from datetime import date, datetime, timedelta

PERIODOS = (7, 30, 90)
DESFEITA_EM_S = 120          # 'tirou_veiculo' até 2 min depois da escolha = desfeita ("Desfazer" do mapa, engano)
TEMPO_MAXIMO_S = 2 * 3600    # o servidor só grava a duração entre 0 e 2 h (mais que isso a pessoa saiu e voltou)
TOP = 8

ORIGENS = (('mapa', 'Mapa'), ('encaixe', 'Encaixe'), ('veiculos', 'Veículos e outras telas'))
FAIXAS_POSICAO = (('1', '1º'), ('2', '2º'), ('3', '3º'), ('4-8', '4º a 8º'), ('fora', f'Fora dos {TOP} primeiros'))
FAIXAS_TEMPO = ((30, 'Até 30 s'), (60, '30 s a 1 min'), (180, '1 a 3 min'), (600, '3 a 10 min'), (None, 'Mais de 10 min'))


def dias_do_periodo(valor):
    try:
        dias = int(valor)
    except (TypeError, ValueError):
        return PERIODOS[0]
    return dias if dias in PERIODOS else PERIODOS[0]


def inicio_do_periodo(dias, hoje=None):
    """'Últimos 7 dias' = hoje e os 6 anteriores (a partir da meia-noite)."""
    return ((hoje or date.today()) - timedelta(days=dias - 1)).isoformat()


def segundos_ate_escolher(valor):
    """O 'aberta_ha' que a tela manda (segundos desde que a carga foi aberta), ou None se não serve."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or valor != valor:  # bool é int; NaN != NaN
        return None
    return int(round(valor)) if 0 <= valor <= TEMPO_MAXIMO_S else None


def ler(db, desde):
    """(acessos, movimentos) do período, direto do SQLite. Parametrizado; usa ix_auditoria_acao (acao, quando) e
    ix_auditoria_carga (carga_id, acao). Os movimentos trazem também o histórico anterior das cargas que tiveram
    escolha no período (para saber se a placa mudou mesmo)."""
    with db.conexao() as c:
        acessos = [dict(l) for l in c.execute(
            """SELECT a.quando, a.usuario, a.acao, a.detalhe, u.nome
                 FROM auditoria a LEFT JOIN usuarios u ON u.login = a.usuario
                WHERE a.acao IN ('abriu_mapa', 'tv_entrou', 'tv_token_recusado') AND a.quando >= ?
                ORDER BY a.id""", (desde,))]
        movimentos = [dict(l) for l in c.execute(
            """SELECT a.id, a.quando, a.usuario, a.acao, a.carga_id, a.detalhe, u.nome
                 FROM auditoria a LEFT JOIN usuarios u ON u.login = a.usuario
                WHERE a.acao IN ('veiculo', 'tirou_veiculo', 'encaixe_usou')
                  AND a.carga_id IN (SELECT carga_id FROM auditoria WHERE acao = 'veiculo' AND quando >= ?)
                ORDER BY a.carga_id, a.id""", (desde,))]
    return acessos, movimentos


def _detalhe(texto):
    try:
        valor = json.loads(texto) if texto else {}
    except (TypeError, ValueError):
        return {}
    return valor if isinstance(valor, dict) else {}


def _hora(quando):
    try:
        return datetime.fromisoformat(quando)
    except (TypeError, ValueError):
        return None


def _pct(n, total):
    return round(100 * n / total) if total else 0


def _barras(linhas, campo):
    """Acrescenta 'barra' (0-100, relativo ao maior da tabela) para a barra CSS de cada linha."""
    maior = max((l[campo] for l in linhas), default=0)
    for l in linhas:
        l['barra'] = round(100 * l[campo] / maior) if maior else 0
    return linhas


def escolhas(movimentos, desde):
    """Lista das escolhas de veículo do período, na ordem em que aconteceram. movimentos: ordenados por carga e id."""
    saida = []
    atual, ultima, pendente = {}, {}, {}  # por carga: placa de agora, última escolha, 'veiculo' esperando o encaixe_usou
    for m in movimentos:
        cid, det = m['carga_id'], _detalhe(m['detalhe'])
        if m['acao'] == 'veiculo':
            placa = det.get('placa')
            if placa and placa != atual.get(cid):
                e = {'quando': m['quando'], 'usuario': m['usuario'], 'nome': m.get('nome') or m['usuario'], 'carga_id': cid,
                     'placa': placa, 'origem': 'veiculos', 'posicao': None, 'segundos': None, 'desfeita': False}
                ultima[cid] = pendente[cid] = e
                if m['quando'] >= desde:
                    saida.append(e)
            else:
                pendente[cid] = None  # só mudou saída/carreta/WhatsApp
            atual[cid] = placa
        elif m['acao'] == 'tirou_veiculo':
            e, quando = ultima.get(cid), _hora(m['quando'])
            if e and not e['desfeita'] and quando and _hora(e['quando']) and \
                    0 <= (quando - _hora(e['quando'])).total_seconds() <= DESFEITA_EM_S:
                e['desfeita'] = True
            atual[cid] = ultima[cid] = pendente[cid] = None
        elif m['acao'] == 'encaixe_usou':
            e = pendente.get(cid)
            if e and e['placa'] == det.get('placa'):
                e['origem'] = det.get('origem') if det.get('origem') in ('mapa', 'encaixe') else 'encaixe'
                e['posicao'] = det.get('posicao') if isinstance(det.get('posicao'), int) else None
                e['segundos'] = segundos_ate_escolher(det.get('segundos'))
            pendente[cid] = None
    saida.sort(key=lambda e: e['quando'])
    return saida


def _faixa_posicao(p):
    if p is None:
        return None
    if p <= 3:
        return str(p)
    return '4-8' if p <= TOP else 'fora'


def _faixa_tempo(s):
    for limite, rotulo in FAIXAS_TEMPO:
        if limite is None or s <= limite:
            return rotulo
    return FAIXAS_TEMPO[-1][1]


def mediana(valores):
    v = sorted(valores)
    if not v:
        return None
    meio = len(v) // 2
    return v[meio] if len(v) % 2 else round((v[meio - 1] + v[meio]) / 2)


def texto_duracao(segundos):
    if segundos is None:
        return '—'
    if segundos < 60:
        return f'{segundos} s'
    m, s = divmod(segundos, 60)
    return f'{m} min {s:02d} s' if m < 10 else f'{m} min'


SEMANA = ('seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom')


def rotulo_dia(dia):
    """'2026-11-26' -> 'qui 26/11'."""
    try:
        d = date.fromisoformat(dia[:10])
    except (TypeError, ValueError):
        return dia or ''
    return f'{SEMANA[d.weekday()]} {d:%d/%m}'


def rotulo_quando(quando):
    """'2026-11-26T08:50:56' -> '26/11 às 08:50'."""
    return f'{quando[8:10]}/{quando[5:7]} às {quando[11:16]}' if quando and len(quando) >= 16 else ''


def resumir(acessos, movimentos, dias, hoje=None):
    """Tudo o que a tela mostra, já contado. Puro (recebe as linhas lidas por ler())."""
    hoje = hoje or date.today()
    desde = inicio_do_periodo(dias, hoje)

    # ---- acessos ao mapa (pessoas) e TV
    por_dia, por_pessoa = {}, {}
    tv = {'dias': set(), 'entradas': 0, 'recusadas': 0, 'ultima': None}
    for a in acessos:
        dia = a['quando'][:10]
        if a['acao'] == 'tv_entrou':
            tv['entradas'] += 1
            tv['ultima'] = max(tv['ultima'] or '', a['quando'])
            continue
        if a['acao'] == 'tv_token_recusado':
            tv['recusadas'] += 1
            continue
        if a['usuario'] == 'TV':  # a TV da parede (sessão do token): uma vez por dia
            tv['dias'].add(dia)
            tv['ultima'] = max(tv['ultima'] or '', a['quando'])
            continue
        d = por_dia.setdefault(dia, {'dia': dia, 'pessoas': set(), 'aberturas': 0})
        d['pessoas'].add(a['usuario'])
        d['aberturas'] += 1
        p = por_pessoa.setdefault(a['usuario'], {'usuario': a['usuario'], 'nome': a.get('nome') or a['usuario'],
                                                 'dias': set(), 'aberturas': 0, 'ultimo': ''})
        p['dias'].add(dia)
        p['aberturas'] += 1
        p['ultimo'] = max(p['ultimo'], a['quando'])
    dias_lista = [{'dia': d['dia'], 'pessoas': len(d['pessoas']), 'aberturas': d['aberturas'], 'tv': d['dia'] in tv['dias']}
                  for d in por_dia.values()]
    for dia in tv['dias'] - set(por_dia):  # dia em que só a TV abriu o mapa
        dias_lista.append({'dia': dia, 'pessoas': 0, 'aberturas': 0, 'tv': True})
    dias_lista.sort(key=lambda d: d['dia'], reverse=True)
    for d in dias_lista:
        d['rotulo'] = rotulo_dia(d['dia'])
    pessoas = sorted(({**p, 'dias': len(p['dias']), 'ultimo_texto': rotulo_quando(p['ultimo'])} for p in por_pessoa.values()),
                     key=lambda p: (-p['dias'], -p['aberturas'], p['nome']))

    # ---- escolhas de veículo
    lista = escolhas(movimentos, desde)
    origens = []
    for chave, rotulo in ORIGENS:
        doa = [e for e in lista if e['origem'] == chave]
        com_posicao = [e for e in doa if e['posicao'] is not None]
        tempos = [e['segundos'] for e in doa if e['segundos'] is not None]
        origens.append({
            'chave': chave, 'rotulo': rotulo, 'total': len(doa), 'pct': _pct(len(doa), len(lista)),
            'desfeitas': sum(e['desfeita'] for e in doa),
            'ranking': chave != 'veiculos',
            'posicoes': _barras([{'rotulo': r, 'n': sum(_faixa_posicao(e['posicao']) == f for e in com_posicao),
                                  'pct': _pct(sum(_faixa_posicao(e['posicao']) == f for e in com_posicao), len(com_posicao))}
                                 for f, r in FAIXAS_POSICAO], 'n'),
            'com_posicao': len(com_posicao), 'sem_posicao': len(doa) - len(com_posicao),
            'tempos': _barras([{'rotulo': r, 'n': sum(_faixa_tempo(s) == r for s in tempos),
                                'pct': _pct(sum(_faixa_tempo(s) == r for s in tempos), len(tempos))}
                               for _, r in FAIXAS_TEMPO], 'n'),
            'medidos': len(tempos), 'mediana': mediana(tempos), 'mediana_texto': texto_duracao(mediana(tempos)),
        })
    _barras(origens, 'total')
    quem = {}
    for e in lista:
        q = quem.setdefault(e['usuario'], {'usuario': e['usuario'], 'nome': e['nome'], 'mapa': 0, 'encaixe': 0, 'veiculos': 0, 'total': 0})
        q[e['origem']] += 1
        q['total'] += 1
    return {
        'dias': dias, 'desde': desde, 'desde_texto': f'{desde[8:10]}/{desde[5:7]}', 'hoje': hoje.isoformat(),
        'periodos': PERIODOS,
        'acessos': {'dias': _barras(dias_lista, 'pessoas'), 'pessoas': _barras(pessoas, 'dias'),
                    'total_aberturas': sum(d['aberturas'] for d in dias_lista)},
        'tv': {'dias': len(tv['dias']), 'entradas': tv['entradas'], 'recusadas': tv['recusadas'],
               'ultima': tv['ultima'], 'ultima_texto': rotulo_quando(tv['ultima'])},
        'escolhas': {'total': len(lista), 'origens': origens, 'desfeitas': sum(e['desfeita'] for e in lista),
                     'quem': sorted(quem.values(), key=lambda q: (-q['total'], q['nome']))},
    }
