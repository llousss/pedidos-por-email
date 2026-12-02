r"""Consulta SOMENTE LEITURA no banco do ERP para investigar o projeto (a mesma ferramenta
de investigação usada em outros sistemas internos).

Uso:
    .venv\Scripts\python ferramentas/consulta_db.py "SELECT TOP 10 * FROM PROGRAMACAO_VEICULO"
    .venv\Scripts\python ferramentas/consulta_db.py -f consulta.sql [--max 200] [--teste]

--teste troca o banco para o <DB_DATABASE>_teste (mesmo servidor e usuário).

Travas (qualquer uma recusa a consulta):
    - só um comando, começando com SELECT ou WITH;
    - palavras de escrita/execução proibidas (INSERT, UPDATE, DELETE, MERGE, DROP, ALTER, CREATE,
      TRUNCATE, EXEC, INTO, GRANT...);
    - roda dentro de uma transação que sempre termina em ROLLBACK, com READ UNCOMMITTED
      (não segura lock nas tabelas do ERP) e timeout de 60 s.

Conexão: a mesma do sistema (variável do processo > .env do projeto > comum.env).
Nunca imprime a senha. Mudança de verdade no banco (DDL/DML) NÃO passa por aqui: vira script
em sql/ e vai para a equipe de banco pelo TI.
"""
import argparse
import os
import re
import sys

import pyodbc

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
import configuracao  # noqa: E402

PROIBIDAS = (
    'INSERT', 'UPDATE', 'DELETE', 'MERGE', 'DROP', 'ALTER', 'CREATE', 'TRUNCATE', 'EXEC', 'EXECUTE',
    'INTO', 'GRANT', 'REVOKE', 'DENY', 'BACKUP', 'RESTORE', 'SHUTDOWN', 'DBCC', 'OPENROWSET',
    'OPENQUERY', 'OPENDATASOURCE', 'BULK', 'KILL', 'USE', 'WAITFOR', 'DECLARE', 'SET',
)


def validar(sql):
    sem_comentario = re.sub(r'--[^\n]*|/\*.*?\*/', ' ', sql, flags=re.S)
    sem_texto = re.sub(r"'(?:[^']|'')*'", "''", sem_comentario)  # palavras dentro de '...' não contam
    corpo = sem_texto.strip().rstrip(';').strip()
    if not re.match(r'(?is)^(SELECT|WITH)\b', corpo):
        raise ValueError('Só é permitido SELECT (ou WITH ... SELECT).')
    if ';' in corpo:
        raise ValueError('Só um comando por vez.')
    achadas = [p for p in PROIBIDAS if re.search(rf'(?i)\b{p}\b', corpo)]
    if achadas or re.search(r'(?i)\b(xp|sp)_\w+', corpo):
        raise ValueError(f'Comando recusado (somente leitura): {", ".join(achadas) or "procedure do sistema"}.')


def conectar(teste=False):
    configuracao.carregar(RAIZ)
    driver = os.environ.get('DB_DRIVER', '{ODBC Driver 17 for SQL Server}')
    server = os.environ.get('DB_SERVER', 'localhost')
    database = os.environ.get('DB_DATABASE', 'ERP')
    if teste and not database.lower().endswith('_teste'):
        database += '_teste'
    uid = os.environ.get('DB_USERNAME', 'sa')
    pwd = os.environ.get('DB_PASSWORD', '')
    conn_str = f"DRIVER={driver};SERVER={server};DATABASE={database};UID={uid};PWD={pwd}"
    conn = pyodbc.connect(conn_str, timeout=10, autocommit=False)
    conn.timeout = 60
    return conn


def _celula(valor, largura=60):
    texto = '' if valor is None else str(valor).replace('\r', ' ').replace('\n', ' ')
    return texto if len(texto) <= largura else texto[:largura - 1] + '…'


def main():
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description='Consulta somente leitura no banco do ERP.')
    parser.add_argument('sql', nargs='?', help='consulta SELECT')
    parser.add_argument('-f', '--arquivo', help='arquivo .sql com a consulta')
    parser.add_argument('--max', type=int, default=50, help='máximo de linhas exibidas (padrão 50)')
    parser.add_argument('--teste', action='store_true', help='consulta o banco <DB_DATABASE>_teste')
    parser.add_argument('--largura', type=int, default=60, help='largura máxima de cada célula')
    parser.add_argument('--bruto', action='store_true', help='imprime os valores sem tabela nem corte')
    args = parser.parse_args()
    if args.arquivo:
        with open(args.arquivo, encoding='utf-8-sig') as f:
            sql = f.read()
    elif args.sql:
        sql = args.sql
    else:
        parser.error('informe a consulta ou -f arquivo.sql')

    try:
        validar(sql)
    except ValueError as exc:
        print(f'RECUSADO: {exc}', file=sys.stderr)
        return 2

    conn = conectar(args.teste)
    try:
        cursor = conn.cursor()
        try:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL READ UNCOMMITTED')
            cursor.execute(sql)
            if cursor.description is None:
                print('(sem resultado)')
                return 0
            colunas = [c[0] for c in cursor.description]
            if args.bruto:  # texto longo (ex.: OBJECT_DEFINITION) como está, com as quebras de linha
                for linha in cursor.fetchmany(args.max):
                    print('\n'.join('' if v is None else str(v) for v in linha))
                return 0
            linhas = cursor.fetchmany(args.max + 1)
            mais = len(linhas) > args.max
            linhas = linhas[:args.max]
            tabela = [colunas] + [[_celula(v, args.largura) for v in linha] for linha in linhas]
            larguras = [max(len(str(l[i])) for l in tabela) for i in range(len(colunas))]
            for n, linha in enumerate(tabela):
                print(' | '.join(str(v).ljust(larguras[i]) for i, v in enumerate(linha)))
                if n == 0:
                    print('-+-'.join('-' * w for w in larguras))
            print(f'\n{len(linhas)} linha(s){" (há mais; use --max)" if mais else ""}.')
        finally:
            cursor.close()
    finally:
        conn.rollback()  # somente leitura: nada é confirmado
        conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
