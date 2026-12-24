"""
Camada de acesso ao banco de dados PostgreSQL.

Usa um pool de conexoes simples via psycopg2. Todas as funcoes de
rota do app.py devem passar por aqui em vez de abrir conexoes soltas.

Alem do banco principal (sop), ha um segundo pool somente-leitura
para o banco do sistema hospitalar (ISIVITA/SESA - isivitaedb_hm),
usado para consultar unidades e altas. Esse banco e o sistema de
registro oficial do hospital e NUNCA deve ser alterado por aqui.
"""
import os

import time
from contextlib import contextmanager

import psycopg2
import psycopg2.extras
import psycopg2.pool
from flask import g, has_request_context, session

from config import SCHEMA_VALIDO

# Tabelas do sistema hospitalar consultadas pela app (todas no schema
# configurado em INTEGRA_SCHEMA). Sem uma tabela obrigatoria a app nao sobe
# (fica no modo de configuracao).
TABELAS_INTEGRA = (
    "t_clinica", "t_enfermaria", "t_leito", "t_internacao", "t_internacao_leito",
    "t_paciente", "t_destino", "t_exame", "t_exame_solic", "t_admissao", "t_cid10",
    "t_internacao_alta", "t_motivo_alta",
)
# Opcionais: sem elas (ou sem permissao de leitura nelas) so a funcao que as
# usa fica indisponivel - profissionais, prescricoes e evolucoes no registro
# de pendencia. A falta e avisada no log, sem derrubar o sistema.
TABELAS_INTEGRA_OPCIONAIS = (
    "t_profissional", "t_conselho", "t_prescricao_pep", "t_tipo_prescricao",
    "t_internacao_evolucao", "t_municipio", "t_uf",
)

# Consulta ao sistema hospitalar mais demorada que isto e cancelada pelo
# proprio Postgres: a tela mostra um erro em vez de a conexao cair (o
# gunicorn derruba requisicoes que passam do seu --timeout).
# 150s e paliativo: a consulta de Altas falta indice em t_internacao_leito
# (dat_alta/isn_clinica/isn_destino) no banco do hospital e por isso
# excede os 60s originais - ver recomendacao de CREATE INDEX enviada para
# quem administra o ISIVITA. Quando o indice for criado la, isto pode
# voltar a 60000.
INTEGRA_TIMEOUT_MS = 150000
# Quanto tempo uma requisicao espera por uma conexao livre no pool do
# sistema hospitalar antes de desistir (ver get_conn_integra).
ESPERA_POOL_INTEGRA_SEGUNDOS = 20

_pool = None
_pool_integra = None
# Banco dos usuarios a importar (tela Usuarios): conexao aberta so quando a
# tela consulta (uso raro) - ver query_usuarios.
_dsn_usuarios = None
# Banco de procedimentos (SIGTAP), so leitura: (dsn, schema) - ver
# conexao_procedimentos e sigtap.py.
_banco_procedimentos = (None, None)
# Consultas da tela SIGTAP mais demoradas que isto sao canceladas.
SIGTAP_TIMEOUT_MS = 30000

# Segundos para desistir de conectar (evita a app travar se o host nao responder).
CONNECT_TIMEOUT = 5


class BancoIndisponivel(Exception):
    """Nao foi possivel conectar a um dos bancos (mensagem ja legivel)."""


def _mensagem_erro(exc):
    """Mensagem de erro do Postgres em texto legivel.

    No Windows, com o servidor em portugues, o psycopg2 falha ao decodificar
    a mensagem (ex: "autenticacao falhou", em cp1252) e levanta um
    UnicodeDecodeError que esconde o motivo real. Aqui recuperamos o texto."""
    if isinstance(exc, UnicodeDecodeError):
        return exc.object.decode("cp1252", "replace").strip()
    return str(exc).strip()


def opcoes_schema(schema):
    """Parametro "options" do psycopg2 para usar 'schema' como search_path
    (com public em seguida, para funcoes/extensoes instaladas la). None se o
    schema for o public (padrao do Postgres)."""
    if not schema or schema == "public":
        return None
    if not SCHEMA_VALIDO.match(schema):
        raise ValueError(f"schema invalido: {schema!r}")
    return f'-c search_path="{schema}",public'


def _conectar(dsn, schema=None):
    opcoes = opcoes_schema(schema)
    if opcoes:
        return psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT, options=opcoes)
    return psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT)


def testar_conexao(dsn):
    """Tenta conectar. Devolve None se der certo, senao a mensagem de erro."""
    try:
        psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT).close()
        return None
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)


def preparar_banco(dsn, caminho_schema, schema="public"):
    """Garante que o banco de 'dsn' exista e tenha as tabelas do sistema.

    - Se nao conseguir conectar, conecta no banco de manutencao ("postgres"
      ou "template1") com as mesmas credenciais e, se o banco realmente nao
      existir, cria-o (CREATE DATABASE).
    - Se 'schema' (padrao public) nao existir, cria-o; as tabelas ficam nele.
    - Se a tabela "usuarios" nao existir, aplica o schema.sql (idempotente).

    Devolve (erro, acoes): erro = None se deu certo, senao a mensagem;
    acoes = lista do que foi feito (ex: ["banco \"sop\" criado"])."""
    acoes = []
    erro = testar_conexao(dsn)
    if erro:
        criado, erro_criacao = _criar_banco_se_nao_existir(dsn)
        if not criado:
            return (erro_criacao or erro), acoes
        acoes.append(f'banco "{psycopg2.extensions.parse_dsn(dsn).get("dbname")}" criado')

    if schema and schema != "public":
        erro = _criar_schema_se_nao_existir(dsn, schema)
        if erro:
            return erro, acoes
    try:
        conn = _conectar(dsn, schema)
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc), acoes
    try:
        with conn.cursor() as cur:
            # Procura no proprio schema (o search_path tambem tem o public).
            cur.execute("SELECT to_regclass(format('%%I.usuarios', %s::text)) IS NOT NULL", (schema or "public",))
            if not cur.fetchone()[0]:
                with open(caminho_schema, encoding="utf-8") as arquivo:
                    cur.execute(arquivo.read())
                acoes.append("tabelas criadas")
        conn.commit()
    except (psycopg2.Error, UnicodeDecodeError, OSError) as exc:
        conn.rollback()
        conn.close()
        return f"Erro ao criar as tabelas: {_mensagem_erro(exc)}", acoes

    # Migracoes de estrutura e ajustes de seguranca (idempotentes): rodam a
    # cada inicio. Falha aqui nao derruba a app - ex: usuario do banco sem
    # permissao de ALTER TABLE (caso do usuario restrito de
    # sql/permissoes.sql, que ja encontra tudo pronto).
    pasta_sql = os.path.dirname(caminho_schema)
    try:
        for nome, rotulo in (("migracoes.sql", "migracoes"), ("seguranca.sql", "ajustes de seguranca")):
            try:
                with conn.cursor() as cur, open(os.path.join(pasta_sql, nome), encoding="utf-8") as arquivo:
                    cur.execute(arquivo.read())
                conn.commit()
            except (psycopg2.Error, UnicodeDecodeError, OSError) as exc:
                conn.rollback()
                print(f"[aviso] {rotulo} do banco nao aplicados: {_mensagem_erro(exc)}")
    finally:
        conn.close()
    return None, acoes


def _criar_schema_se_nao_existir(dsn, schema):
    from psycopg2 import sql
    try:
        conn = psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT)
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,))
            if not cur.fetchone():
                cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        conn.commit()
        return None
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        conn.rollback()
        return f'Não foi possível criar o schema "{schema}": {_mensagem_erro(exc)}'
    finally:
        conn.close()


def verificar_schema(dsn, schema):
    """Conecta e confere se o schema existe. None se ok, senao a mensagem."""
    try:
        conn = psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT)
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,))
            if not cur.fetchone():
                return f'O schema "{schema}" não existe neste banco.'
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    finally:
        conn.close()
    return None


def diagnosticar_banco_principal(dsn, schema):
    """Teste de conexao do banco principal SEM alterar nada. Devolve
    (erro, aviso): erro = nao conectou; aviso = conectou, mas o banco/schema
    ou as tabelas ainda nao existem (seriam criados ao salvar)."""
    erro = testar_conexao(dsn)
    if erro:
        criado_ao_salvar = False
        nome = psycopg2.extensions.parse_dsn(dsn).get("dbname")
        for banco_manutencao in ("postgres", "template1"):
            try:
                conn = psycopg2.connect(psycopg2.extensions.make_dsn(dsn, dbname=banco_manutencao),
                                        connect_timeout=CONNECT_TIMEOUT)
            except (psycopg2.Error, UnicodeDecodeError):
                continue
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (nome,))
                    criado_ao_salvar = cur.fetchone() is None
            finally:
                conn.close()
            break
        if criado_ao_salvar:
            return None, f'O banco "{nome}" não existe: será criado, com as tabelas, ao salvar.'
        return erro, None
    erro = verificar_schema(dsn, schema or "public")
    if erro:
        if "não existe" in erro:
            return None, f'O schema "{schema}" não existe: será criado, com as tabelas, ao salvar.'
        return erro, None
    try:
        conn = _conectar(dsn, schema)
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass(format('%%I.usuarios', %s::text)) IS NOT NULL", (schema or "public",))
            tem_tabelas = cur.fetchone()[0]
        conn.close()
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc), None
    if not tem_tabelas:
        return None, "Conectou, mas as tabelas do sistema ainda não existem: serão criadas ao salvar."
    return None, None


def _criar_banco_se_nao_existir(dsn):
    """Devolve (criado, erro). erro = None quando nao da para afirmar que o
    banco falta (ex: senha errada) - nesse caso vale o erro original."""
    from psycopg2 import sql

    nome = psycopg2.extensions.parse_dsn(dsn).get("dbname")
    if not nome:
        return False, None

    conn = None
    for banco_manutencao in ("postgres", "template1"):
        try:
            conn = psycopg2.connect(
                psycopg2.extensions.make_dsn(dsn, dbname=banco_manutencao),
                connect_timeout=CONNECT_TIMEOUT,
            )
            break
        except (psycopg2.Error, UnicodeDecodeError):
            continue
    if conn is None:
        return False, None

    conn.autocommit = True  # CREATE DATABASE nao roda dentro de transacao
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (nome,))
            if cur.fetchone():
                return False, None  # o banco existe: o problema e outro
            try:
                cur.execute(sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0")
                            .format(sql.Identifier(nome)))
            except psycopg2.Error:
                # Locale do servidor incompativel com UTF8: usa o padrao do servidor.
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
        return True, None
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return False, f'Não foi possível criar o banco "{nome}": {_mensagem_erro(exc)}'
    finally:
        conn.close()


def verificar_schema_integra(dsn, schema):
    """Confere se o schema existe no banco do sistema hospitalar e tem todas
    as tabelas usadas pelo sistema. Devolve None se ok, senao a mensagem."""
    try:
        conn = psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT)
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema,))
            if not cur.fetchone():
                return f'O schema "{schema}" não existe neste banco.'
            cur.execute(
                """SELECT table_name FROM information_schema.tables
                   WHERE table_schema = %s AND table_name = ANY(%s)""",
                (schema, list(TABELAS_INTEGRA + TABELAS_INTEGRA_OPCIONAIS)),
            )
            encontradas = {linha[0] for linha in cur.fetchall()}
            try:
                sem_indice = tabelas_sem_indice_internacao(cur, schema)
            except psycopg2.Error:
                conn.rollback()
                sem_indice = []  # so um aviso: sem acesso ao catalogo, nao checa
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    finally:
        conn.close()
    if sem_indice:
        print(f'[aviso] schema "{schema}" sem indice por isn_internacao em {", ".join(sem_indice)}: '
              "a tela Analisar fica lenta em internacoes grandes (ver sql/indices_integra.sql).")
    faltando = [t for t in TABELAS_INTEGRA if t not in encontradas]
    if faltando:
        return f'O schema "{schema}" não tem as tabelas: {", ".join(faltando)}.'
    opcionais = [t for t in TABELAS_INTEGRA_OPCIONAIS if t not in encontradas]
    if opcionais:
        print(f'[aviso] schema "{schema}" sem acesso as tabelas opcionais {", ".join(opcionais)}: '
              "profissionais/prescricoes/evolucoes ficam indisponiveis (ver sql/permissoes.sql).")
    return None


# Tabelas do sistema hospitalar que a tela Analisar filtra por numero da
# internacao: sem indice comecando por isn_internacao, cada abertura da tela
# le a tabela inteira (ver sql/indices_integra.sql, executado pelo DBA).
TABELAS_INDICE_INTERNACAO = (
    "t_internacao_leito", "t_exame_solic", "t_admissao", "t_internacao_alta",
    "t_prescricao_pep", "t_internacao_evolucao",
)


def tabelas_sem_indice_internacao(cur, schema):
    """Tabelas de TABELAS_INDICE_INTERNACAO (existentes no schema) sem
    nenhum indice cuja 1a coluna seja isn_internacao."""
    cur.execute(
        """SELECT t.relname,
                  bool_or(a.attname = 'isn_internacao') AS indexada
           FROM pg_class t
           JOIN pg_namespace n ON n.oid = t.relnamespace
           LEFT JOIN pg_index i ON i.indrelid = t.oid
           LEFT JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = i.indkey[0]
           WHERE n.nspname = %s AND t.relname = ANY(%s) AND t.relkind IN ('r', 'p')
           GROUP BY t.relname""",
        (schema, list(TABELAS_INDICE_INTERNACAO)),
    )
    return sorted(nome for nome, indexada in cur.fetchall() if not indexada)


COLUNAS_USUARIOS_INTEGRA = ("usuario", "identificacao", "nome")


def verificar_tabela_usuarios_integra(dsn, schema, tabela):
    """Confere se a tabela de usuarios a importar existe no banco do sistema
    hospitalar e tem as colunas usuario, identificacao e nome. Devolve None
    se ok, senao a mensagem (aviso: a tabela so e usada na tela Usuarios)."""
    try:
        conn = psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT)
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT a.attname FROM pg_attribute a
                   JOIN pg_class c ON c.oid = a.attrelid
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped""",
                (schema, tabela),
            )
            colunas = {linha[0] for linha in cur.fetchall()}
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        return _mensagem_erro(exc)
    finally:
        conn.close()
    if not colunas:
        return f'A tabela de usuários "{schema}.{tabela}" não existe neste banco.'
    faltando = [c for c in COLUNAS_USUARIOS_INTEGRA if c not in colunas]
    if faltando:
        return f'A tabela de usuários "{schema}.{tabela}" não tem as colunas: {", ".join(faltando)}.'
    return None


def _criar_pool(dsn, maxconn, rotulo, **kwargs):
    try:
        return psycopg2.pool.ThreadedConnectionPool(
            minconn=1, maxconn=maxconn, dsn=dsn, connect_timeout=CONNECT_TIMEOUT, **kwargs,
        )
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        raise BancoIndisponivel(f"{rotulo}: {_mensagem_erro(exc)}") from None


def substituir_pools(dsn, dsn_integra, schema_integra, schema_principal="public"):
    """Abre os pools dos dois bancos e passa a usa-los. Se qualquer um falhar
    (ou o schema do sistema hospitalar estiver errado), levanta
    BancoIndisponivel e mantem os pools anteriores.

    As conexoes do sistema hospitalar abrem com search_path = schema_integra,
    por isso as consultas usam o nome das tabelas sem prefixo de schema."""
    global _pool, _pool_integra
    rotulo_integra = "Banco do sistema hospitalar (ISIVITA)"
    if not SCHEMA_VALIDO.match(schema_integra or ""):
        raise BancoIndisponivel(f'{rotulo_integra}: nome de schema inválido: "{schema_integra}".')
    erro_schema = verificar_schema_integra(dsn_integra, schema_integra)
    if erro_schema:
        raise BancoIndisponivel(f"{rotulo_integra}: {erro_schema}")

    opcoes_principal = opcoes_schema(schema_principal)
    novo = _criar_pool(dsn, 10, "Banco principal (sop)",
                       **({"options": opcoes_principal} if opcoes_principal else {}))
    try:
        novo_integra = _criar_pool(dsn_integra, 5, rotulo_integra,
                                   options=f'-c search_path="{schema_integra}" '
                                           f'-c statement_timeout={INTEGRA_TIMEOUT_MS}')
    except BancoIndisponivel:
        novo.closeall()
        raise
    antigos = (_pool, _pool_integra)
    _pool, _pool_integra = novo, novo_integra
    for pool in antigos:
        if pool is not None:
            _descartar_pool(pool)


def definir_banco_usuarios(dsn):
    """Conexao usada por query_usuarios (Configuracao do Banco)."""
    global _dsn_usuarios
    _dsn_usuarios = dsn


def query_usuarios(sql, params=None, fetchone=False):
    """Consulta somente-leitura ao banco dos usuarios a importar. Abre e
    fecha a conexao a cada chamada (so a tela Usuarios usa, raramente)."""
    conn = psycopg2.connect(_dsn_usuarios, connect_timeout=CONNECT_TIMEOUT,
                            options=f"-c statement_timeout={INTEGRA_TIMEOUT_MS}")
    try:
        conn.set_session(readonly=True, autocommit=True)
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params or ())
            if not cur.description:
                return None
            return cur.fetchone() if fetchone else cur.fetchall()
    finally:
        conn.close()


def definir_banco_procedimentos(dsn, schema):
    """Conexao usada por conexao_procedimentos (Configuracao do Banco)."""
    global _banco_procedimentos
    _banco_procedimentos = (dsn, schema)


def banco_procedimentos():
    """(dsn, schema) do banco de procedimentos em uso."""
    return _banco_procedimentos


@contextmanager
def conexao_procedimentos():
    """Conexao somente-leitura ao banco de procedimentos (SIGTAP), com o
    schema configurado como search_path (so ele: current_schema() e o
    schema da SIGTAP). Uma conexao por requisicao, fechada no fim."""
    dsn, schema = _banco_procedimentos
    if not SCHEMA_VALIDO.match(schema or ""):
        raise BancoIndisponivel(f"schema de procedimentos inválido: {schema!r}")
    try:
        conn = psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT,
                                options=f'-c search_path="{schema}" -c statement_timeout={SIGTAP_TIMEOUT_MS}')
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        raise BancoIndisponivel(f"Banco de procedimentos: {_mensagem_erro(exc)}") from None
    try:
        conn.set_session(readonly=True, autocommit=True)
        yield conn
    finally:
        conn.close()


_banco_materiais = (None, "public")


def definir_banco_materiais(dsn, schema):
    """Conexao usada por conexao_materiais (Configuracao do Banco)."""
    global _banco_materiais
    _banco_materiais = (dsn, schema)


@contextmanager
def conexao_materiais():
    """Conexao somente-leitura ao banco de materiais (consulta de OPMS pelo
    lote), com o schema configurado como search_path. Uma por requisicao."""
    dsn, schema = _banco_materiais
    if not dsn:
        raise BancoIndisponivel("Banco de materiais não configurado.")
    if not SCHEMA_VALIDO.match(schema or ""):
        raise BancoIndisponivel(f"schema de materiais inválido: {schema!r}")
    try:
        conn = psycopg2.connect(dsn, connect_timeout=CONNECT_TIMEOUT,
                                options=f'-c search_path="{schema}" -c statement_timeout={SIGTAP_TIMEOUT_MS}')
    except (psycopg2.Error, UnicodeDecodeError) as exc:
        raise BancoIndisponivel(f"Banco de materiais: {_mensagem_erro(exc)}") from None
    try:
        conn.set_session(readonly=True, autocommit=True)
        yield conn
    finally:
        conn.close()


def pools_ativos():
    return _pool is not None and _pool_integra is not None


def _descartar_pool(pool):
    """Fecha as conexoes ociosas de um pool substituido. As que estiverem em
    uso por requisicoes em andamento sao fechadas quando forem devolvidas
    (ver _devolver), para nao derrubar consultas no meio."""
    with pool._lock:
        for conn in pool._pool:
            conn.close()
        pool._pool.clear()


def _devolver(pool_origem, pool_atual, conn):
    if pool_origem is pool_atual:
        pool_origem.putconn(conn)
    else:
        conn.close()  # pool antigo (banco reconfigurado durante a requisicao)


def get_conn():
    if "db_conn" not in g:
        g.db_pool = _pool
        g.db_conn = _pool.getconn()
        aplicar_contexto_rls()
    return g.db_conn


def _unidades_da_sessao():
    """Unidades que limitam o acesso do usuario logado ("" = sem restricao:
    admin, usuario sem unidade vinculada ou execucao fora de requisicao)."""
    if not has_request_context() or session.get("perfil") == "admin":
        return ""
    return ",".join(str(int(u)) for u in (session.get("unidade_ids") or []))


def aplicar_contexto_rls():
    """Informa ao Postgres as unidades do usuario da requisicao, lidas pelas
    politicas de row-level security (sql/seguranca.sql) via
    current_setting('app.unidade_ids'). Redefinido a cada requisicao, entao
    uma conexao reaproveitada do pool nunca carrega o valor de outro usuario."""
    conn = g.get("db_conn")
    if conn is None:
        return
    with conn.cursor() as cur:
        cur.execute("SELECT set_config('app.unidade_ids', %s, false)", (_unidades_da_sessao(),))
    conn.commit()


def descartar_transacao():
    """Desfaz a transacao em andamento (usado apos um erro inesperado)."""
    conn = g.get("db_conn")
    if conn is not None and not conn.closed:
        conn.rollback()


def get_conn_integra():
    if "db_conn_integra" not in g:
        g.db_pool_integra = _pool_integra
        # Pool cheio (ex.: varias partes da tela de analise carregando ao
        # mesmo tempo): espera um pouco uma conexao ser devolvida em vez de
        # falhar na hora.
        limite = time.monotonic() + ESPERA_POOL_INTEGRA_SEGUNDOS
        while True:
            try:
                conn = _pool_integra.getconn()
                break
            except psycopg2.pool.PoolError:
                if time.monotonic() >= limite:
                    raise
                time.sleep(0.1)
        conn.set_session(readonly=True, autocommit=True)
        g.db_conn_integra = conn
    return g.db_conn_integra


def close_conn(e=None):
    conn = g.pop("db_conn", None)
    if conn is not None:
        _devolver(g.pop("db_pool", None), _pool, conn)

    conn_integra = g.pop("db_conn_integra", None)
    if conn_integra is not None:
        _devolver(g.pop("db_pool_integra", None), _pool_integra, conn_integra)


def query(sql, params=None, fetchone=False, commit=False):
    """Executa uma consulta e retorna linhas como dicionarios."""
    conn = get_conn()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params or ())
        rows = None
        if cur.description:
            rows = cur.fetchone() if fetchone else cur.fetchall()
        if commit:
            conn.commit()
        return rows


def query_integra(sql, params=None, fetchone=False):
    """Consulta somente-leitura ao banco do sistema hospitalar (ISIVITA)."""
    conn = get_conn_integra()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params or ())
        if not cur.description:
            return None
        return cur.fetchone() if fetchone else cur.fetchall()


def execute(sql, params=None):
    """Executa um comando (INSERT/UPDATE/DELETE) e faz commit."""
    conn = get_conn()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params or ())
        result = None
        if cur.description:
            result = cur.fetchone()
        conn.commit()
        return result


def register_teardown(app):
    app.teardown_appcontext(close_conn)
