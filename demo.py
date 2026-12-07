"""Modo demonstração: a tela com dados fictícios, sem ERP, sem Gmail e sem Gemini.

    python demo.py                 http://127.0.0.1:8000  (porta em PORTA), login DEMO

O que é real e o que é trocado:
- real: o app Flask, o banco local SQLite (num arquivo temporário), o extrator de layout fixo (extratores/alfa_ot.py),
  a lógica de pontuação do de-para (depara.Resolvedor), a montagem da proposta, a tela de conferência e o
  "Cadastrar" em modo simulação (mostra o que seria gravado);
- trocado: as leituras do ERP. O ResolvedorDemo herda o Resolvedor e responde as consultas de histórico, cadastro,
  linhas e referência repetida com as tabelas pequenas deste arquivo. Qualquer outra tela que leia o ERP direto
  (Encaixe, Mapa, situação da PV) recebe pyodbc.Error e mostra o aviso de ERP fora do ar, como em produção.

Nada aqui abre conexão de rede: o .env e o comum.env não são lidos, a captura do Gmail e a IA ficam desligadas,
o OSRM aponta para uma porta local fechada e o fundo do mapa fica em branco.
"""
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta

import pyodbc

LOGIN_DEMO = 'DEMO'
NOME_DEMO = 'Operador Demonstração'
# Credencial só da demonstração (banco temporário em 127.0.0.1, dados fictícios); troque com DEMO_SENHA.
SENHA_PADRAO_DEMO = 'demonstracao'

# ---------------------------------------------------------------------------------------------------------------
# "ERP" de exemplo: cadastro, histórico de 18 meses e linhas. Tudo fictício.
# ---------------------------------------------------------------------------------------------------------------
MUNICIPIOS = {6869: ('JACAREI', 'SP'), 7001: ('SUZANO', 'SP'), 7002: ('GUARULHOS', 'SP'), 7003: ('CAMPINAS', 'SP'),
              7004: ('CAMACARI', 'BA'), 7005: ('SAO PAULO', 'SP')}
PONTOS = {6869: 'JAC', 7001: 'SUZ', 7002: 'GRU', 7003: 'CPS', 7004: 'CMC', 7005: 'SPO'}
CLIENTES = {
    # código: (razão social, nome curto, CNPJ, município)
    1101: ('ALFA QUIMICA LTDA', 'ALFA JACAREI', '11.111.111/0001-11', 6869),
    1102: ('ALFA QUIMICA LTDA', 'ALFA CAMPINAS', '11.111.111/0002-02', 7003),
    2501: ('LAMBDAPLAST IND DE PLASTICOS LTDA', 'LAMBDAPLAST', '22.222.222/0001-22', 7001),
    2502: ('TINTAS OMEGA LTDA', 'OMEGA TINTAS', '33.333.333/0001-33', 7002),
    2503: ('RHO EMBALAGENS LTDA', 'RHO EMBALAGENS', '44.444.444/0001-44', 7003),
    2601: ('PSI COSMETICOS DO NORDESTE LTDA', 'PSI NORDESTE', '55.555.555/0001-55', 7004),
}
PRODUTOS = {177: ('ACIDO ADIPICO SC 25 KG', 'SACO'), 178: ('ACETONA TAMBOR 160 KG', 'TAMBOR'),
            179: ('RESINA POLIESTER BB 200 KG', 'BOMBONA'), 18: ('DIVERSOS', 'VOLUME')}
LINHAS = {  # código: (início, fim, região, km)
    'JACSUZ': ('JAC', 'SUZ', 9, 95), 'JACSPO': ('JAC', 'SPO', 9, 85), 'JACGRU': ('JAC', 'GRU', 9, 80),
    'JACCPS': ('JAC', 'CPS', 9, 150), 'JACCMC': ('JAC', 'CMC', 14, 2050),
}
FROTAS = {1: 'PICKUP', 3: 'VUC 3/4', 4: 'CARRETA', 5: 'CAMINHAO TRUCK', 6: 'CAMINHAO TOCO'}
# Programações da Alfa (tomador 1101) nos últimos 18 meses: quantas vezes cada destinatário, produto e linha.
HISTORICO_DESTINOS = {2501: 42, 2502: 17, 2503: 6}
HISTORICO_PRODUTOS = {177: 30, 178: 12, 179: 4}
HISTORICO_LINHAS = {2501: {'JACSUZ': 38, 'JACSPO': 2}, 2502: {'JACGRU': 15}, 2503: {'JACCPS': 6}}
# Referência que já tem PC recente no ERP: a tela mostra o alerta e pede "é outra carga" antes de cadastrar.
REFS_JA_CADASTRADAS = {'5520418': {'CODIGO': 90412, 'SITUACAO': 'D', 'INCLUIDO_POR': 'CARLOS', 'PV': None, 'PLACA_PV': None}}


def _cliente(codigo):
    if codigo not in CLIENTES:
        return None
    razao, curto, cnpj, mun = CLIENTES[codigo]
    cidade, uf = MUNICIPIOS[mun]
    return {'COD_CLIENTE': codigo, 'RAZAO_SOCIAL': razao, 'NOME_CURTO': curto, 'CNPJ_NUM': cnpj, 'COD_MUNICIPIO': mun,
            'CIDADE': cidade, 'ESTADO': uf}


def _linha(codigo):
    inicio, fim, regiao, km = LINHAS[codigo]
    return {'COD_LINHA': codigo, 'PONTO_INICIO': inicio, 'PONTO_FIM': fim, 'COD_REGIAO': regiao, 'DISTANCIA_KM': km,
            'SITUACAO': 'A'}


def _parecido(texto, *campos):
    """LIKE '%a%b%' do SQL Server, sem diferenciar maiúsculas."""
    padrao = '.*'.join(re.escape(p) for p in texto.strip('%').upper().split('%'))
    return any(re.search(padrao, (c or '').upper()) for c in campos)


def _resolvedor_demo():
    from depara import Resolvedor, variantes_ref

    class ResolvedorDemo(Resolvedor):
        """O Resolvedor de produção com as leituras do ERP trocadas pelas tabelas acima (a pontuação é a mesma)."""

        def cliente(self, codigo):
            return _cliente(int(codigo)) if codigo not in (None, '') else None

        def _historico_destinos(self, cod_tomador):
            return [{**_cliente(c), 'COD_DESTINATARIO': c, 'N': n} for c, n in HISTORICO_DESTINOS.items()]

        def _historico_produtos(self, cod_tomador):
            return [{'COD_PRODUTO': c, 'DESCRICAO': PRODUTOS[c][0], 'N': n} for c, n in HISTORICO_PRODUTOS.items()]

        def _historico_terminais(self, cod_tomador, coluna):
            return []

        def _historico_remetentes(self, cod_tomador):
            return []

        def _ponto(self, coluna, mun):
            return PONTOS.get(mun)

        def dados_linha(self, cod_linha):
            codigo = str(cod_linha or '').upper()
            return _linha(codigo) if codigo in LINHAS else None

        def modelo_prc(self, cod_tomador, cod_linha=None, cod_remetente=None):
            from depara import PADRAO_PRC
            return dict(PADRAO_PRC), False

        def modelo_ipr(self, cod_tomador, cod_produto):
            especie = PRODUTOS.get(int(cod_produto), ('', None))[1]
            return {'ESPECIE_VOLUME': especie, 'NATUREZA': 'DIVERSOS', 'CUBAGEM': 'N'}

        def ja_cadastrada(self, cod_tomador, ref):
            ontem = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d 16:40')
            return [{**REFS_JA_CADASTRADAS[v], 'INCLUIDO_EM': ontem} for v in variantes_ref(ref) if v in REFS_JA_CADASTRADAS]

        def parecidas(self, cod_tomador, cod_destinatario, peso_kg, dias=10):
            return []

        def _linhas(self, sql, *params):
            """As consultas que ficam dentro dos métodos de decisão (não num método só de leitura)."""
            sql = ' '.join(sql.split())
            if 'FROM CLIENTES c' in sql and 'LIKE' in sql:  # cadastro geral por nome
                # TOP 60 (destinatário): filtra pela 1ª palavra e só ordena pela 2ª; TOP 30 (local): todas filtram
                termos = {params[0]} if 'TOP 60' in sql else set(params)
                return [_cliente(c) for c in sorted(CLIENTES)
                        if all(_parecido(t, CLIENTES[c][0], CLIENTES[c][1]) for t in termos)]
            if 'UPPER(p.COD_LINHA)' in sql and 'i.COD_DESTINATARIO = ?' in sql:  # linhas já usadas para o destinatário
                historico = HISTORICO_LINHAS.get(int(params[-1]), {})
                return [{'COD_LINHA': c, 'N': n} for c, n in sorted(historico.items(), key=lambda x: -x[1])]
            if sql.startswith('SELECT COD_LINHA') and 'PONTO_INICIO = ? AND PONTO_FIM = ?' in sql:
                return [_linha(c) for c, d in sorted(LINHAS.items()) if d[:2] == (params[1], params[2])]
            if 'FROM TIPOS_FROTA' in sql:
                return [{'COD_FROTA': params[0], 'DESCRICAO': FROTAS[params[0]]}] if params[0] in FROTAS else []
            if 'FROM PRODUTOS WHERE COD_PRODUTO = ?' in sql:
                codigo = int(params[0])
                return [{'COD_PRODUTO': codigo, 'DESCRICAO': PRODUTOS[codigo][0]}] if codigo in PRODUTOS else []
            if 'FROM PRODUTOS WHERE DESCRICAO LIKE ?' in sql:
                return [{'COD_PRODUTO': c, 'DESCRICAO': d} for c, (d, _) in PRODUTOS.items() if _parecido(params[0], d)]
            return []  # CNPJ, município por nome, terminal padrão do destinatário: sem dado no exemplo

    return ResolvedorDemo


# Buscas da tela (autocomplete e lista de veículos), mesmos formatos do depara.buscar_*.
def buscar_clientes(conn, termo):
    return [{'valor': c, 'rotulo': f"{c} · {d['RAZAO_SOCIAL']} — {d['CIDADE']}/{d['ESTADO']}"}
            for c, d in ((c, _cliente(c)) for c in sorted(CLIENTES))
            if termo.strip() == str(c) or _parecido(termo, d['RAZAO_SOCIAL'], d['NOME_CURTO'])]


def buscar_produtos(conn, termo):
    return [{'valor': c, 'rotulo': f'{c} · {d}'} for c, (d, _) in sorted(PRODUTOS.items())
            if termo.strip() == str(c) or _parecido(termo, d)]


def buscar_linhas(conn, termo):
    from depara import Resolvedor
    termo = termo.strip().upper()
    return [{'valor': c, 'rotulo': Resolvedor.rotulo_linha(_linha(c))} for c in sorted(LINHAS)
            if c.startswith(termo) or LINHAS[c][1].startswith(termo)]


def listar_frotas(conn):
    return [{'valor': c, 'rotulo': f'{c} · {d}'} for c, d in sorted(FROTAS.items())]


class ConexaoDemo:
    """No lugar do pyodbc.connect: quem tentar consultar o ERP direto recebe o mesmo erro de ERP fora do ar."""

    def cursor(self):
        raise pyodbc.Error('Modo demonstração: sem ERP.')

    def commit(self):
        raise pyodbc.Error('Modo demonstração: sem ERP.')

    def rollback(self):
        pass

    def close(self):
        pass


# ---------------------------------------------------------------------------------------------------------------
# E-mails de exemplo, no layout fixo da Alfa (o mesmo que tests/test_extratores.py usa)
# ---------------------------------------------------------------------------------------------------------------
def _bloco_ot(ot, hora, cliente, cidade, uf, material, peso, obs, local_entrega=None):
    entrega = f'Local de Entrega {local_entrega[0]}\nLocalidade: {local_entrega[1]}\n\n' if local_entrega else ''
    return (f'------------------------------\nOT nr : {ot:010d}\nChegar às: ( {hora}:00 )\n\n'
            f'Cliente: {cliente}\nRua: RUA EXEMPLO , Número: 100\nCidade: {cidade} , Estado: {uf}\n\n{entrega}'
            f'Material: {material}\nQuantidade (KG): {peso:.3f}\n\nTipo de Carga: Embalado\n'
            f'Ponto de carregamento: Alfa Jacarei Fabrica\nRua: AV EXEMPLO , Número: 5005\nCidade: JACAREI , Estado: SP\n\n'
            f'OBS: {obs}\n\n')


def emails_de_exemplo(agora=None):
    """[Mensagem] fictícias: duas programações da Alfa (layout fixo), uma resposta automática e um remetente
    fora da lista. As datas acompanham o dia de hoje para caírem no período padrão da fila."""
    from entrada import Mensagem
    agora = agora or datetime.now().replace(microsecond=0)
    amanha = agora + timedelta(days=1)
    assinatura = 'Atenciosamente,\nLogística Alfa\n'
    primeira = (f'Segue programação para {amanha:%d/%m}\n\n'
                + _bloco_ot(5520417, '07:30', 'LAMBDAPLAST INDUSTRIA DE PLASTICOS', 'SUZANO', 'SP',
                            '97998 - ACIDO ADIPICO SC 25 KG PALLET 1000 KG', 12000, 'CARGA 1\nCARRETA')
                + _bloco_ot(5520418, '10:00', 'TINTAS OMEGA', 'GUARULHOS', 'SP', '28869 - ACETONA TAMBOR 160KG', 8960,
                            f'CARGA 2\nTRUCK\nENTREGA DIA {amanha + timedelta(days=1):%d/%m}\nONU 1090-33-3')
                + assinatura)
    segunda = (f'Segue programação para {amanha:%d/%m}\n\n'
               + _bloco_ot(5520502, '14:00', 'PSI COSMETICOS DO NORDESTE', 'CAMACARI', 'BA',
                           '55120 - RESINA ACRILICA BB 200 KG', 6400, 'CARGA 7\nCARRETA')
               + assinatura)

    def mensagem(n, remetente, assunto, corpo, minutos):
        return Mensagem(message_id=f'<demo-{n}@exemplo>', remetente=remetente, remetente_nome=remetente.split('@')[0],
                        assunto=assunto, data=agora - timedelta(minutes=minutos), corpo=corpo, autenticado=True,
                        origem='gmail')
    return [
        mensagem(1, 'logistica@alfa.example', f'Programação para {amanha:%d/%m} - TRANSPX', primeira, 95),
        mensagem(2, 'logistica@alfa.example', f'Programação para {amanha:%d/%m} - TRANSPX (complemento)', segunda, 40),
        mensagem(3, 'compras@gama.example', 'Resposta automática: fora do escritório', 'Retorno na segunda-feira.', 30),
        mensagem(4, 'vendas@desconhecido.example', 'Cotação de frete', 'Bom dia, qual o valor do frete?', 12),
    ]


# ---------------------------------------------------------------------------------------------------------------
def preparar(pasta=None):
    """Configura o ambiente, importa o app com as leituras do ERP trocadas e grava os e-mails de exemplo.
    Devolve o módulo app (pronto para app.app.run / waitress). Chamar uma vez por processo."""
    pasta = pasta or tempfile.mkdtemp(prefix='pedidos_demo_')
    os.environ.update({
        'BANCO_LOCAL': os.path.join(pasta, 'demo.db'), 'MODO_SIMULACAO': '1', 'GRAVAR_EM_PRODUCAO': '0',
        'DB_DATABASE': 'demonstracao', 'GMAIL_USUARIO': '', 'GOOGLE_PROJECT_ID': '', 'GOOGLE_APPLICATION_CREDENTIALS': '',
        'OSRM_URL': 'http://127.0.0.1:9', 'MAPA_TILES_CLARO': 'data:,', 'MAPA_TILES_ESCURO': '', 'MAPA_TV_TOKEN': '',
    })
    import configuracao
    configuracao.carregar = lambda *args, **kwargs: []  # nada de .env nem comum.env na demonstração

    import depara
    import processamento
    ResolvedorDemo = _resolvedor_demo()
    processamento.Resolvedor = ResolvedorDemo
    for nome in ('buscar_clientes', 'buscar_produtos', 'buscar_linhas', 'listar_frotas'):
        setattr(depara, nome, globals()[nome])

    import app as aplicacao
    aplicacao.Resolvedor = ResolvedorDemo
    aplicacao.conectar_erp = ConexaoDemo
    aplicacao.PROCESSADOR.conectar_erp = ConexaoDemo

    from werkzeug.security import generate_password_hash
    senha = os.environ.get('DEMO_SENHA') or SENHA_PADRAO_DEMO
    aplicacao.DB.salvar_usuario(LOGIN_DEMO, NOME_DEMO, generate_password_hash(senha))
    for msg in emails_de_exemplo():
        aplicacao.PROCESSADOR.receber(msg)  # o mesmo caminho da captura do Gmail, processado na hora
    return aplicacao


def main():
    aplicacao = preparar()
    porta = int(os.environ.get('PORTA') or 8000)
    from waitress import serve
    print(f'Modo demonstração em http://127.0.0.1:{porta}  (login {LOGIN_DEMO}, senha em DEMO_SENHA ou a padrão do demo.py)')
    print(f'Banco temporário: {os.environ["BANCO_LOCAL"]}')
    serve(aplicacao.app, host='127.0.0.1', port=porta, threads=4)


if __name__ == '__main__':
    sys.exit(main())
