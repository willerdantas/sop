"""
Compatibilidades entre procedimentos (aba Compatibilidades da consulta
SIGTAP: Cadastros > Procedimentos e a aba flutuante das demais telas).

Le, no banco de Procedimentos (SIGTAP) configurado em Configuracao do Banco
(db.conexao_procedimentos, so leitura) e no schema configurado para ele
(variavel 'schema', ver schema_configurado; sempre qualificado nas
consultas), a tabela tb_procedimento_compativel no layout com chaves sq_*:
  sq_procedimento_principal -> tb_procedimento (AIH Proc. Principal)
  sq_procedimento           -> tb_procedimento (procedimento compativel,
                               ex.: a OPM, AIH Proc. Especial)
  sq_registro_principal / sq_registro_compativel -> tb_registro
  tp_compatibilidade, qt_permitida
Nao ha competencia nem documento de publicacao nessas tabelas.
"""
import re

import psycopg2.extras
from psycopg2 import sql as psql

import db

POR_PAGINA = 30
# Tipos de compatibilidade (tp_compatibilidade). Codigo fora daqui aparece
# como "Tipo <codigo>".
TIPOS_COMPATIBILIDADE = {"1": "Compatível", "2": "Incompatível/Excludente", "3": "Concomitante"}
# Procedimentos casados pelo nome: acima disto, pede para refinar.
LIMITE_PROCEDIMENTOS_NOME = 200


def schema_configurado():
    """Schema do banco de Procedimentos (SIGTAP) em uso (Configuracao do Banco)."""
    return db.banco_procedimentos()[1]


def _q(schema, texto, **extra):
    """SQL com {comp}, {proc} e {reg} = schema.tb_* (identificadores citados)."""
    tabela = lambda nome: psql.SQL("{}.{}").format(psql.Identifier(schema), psql.Identifier(nome))  # noqa: E731
    return psql.SQL(texto).format(comp=tabela("tb_procedimento_compativel"), proc=tabela("tb_procedimento"),
                                  reg=tabela("tb_registro"), **extra)


def _consultar(conn, consulta, params, fetchone=False):
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(consulta, params)
        return cur.fetchone() if fetchone else cur.fetchall()


def rotulo_tipo(codigo):
    codigo = str(codigo or "").strip()
    return TIPOS_COMPATIBILIDADE.get(codigo) or (f"Tipo {codigo}" if codigo else "")


def _procedimentos_do_termo(conn, schema, termo):
    """sq_procedimento dos procedimentos pelo codigo (com ou sem pontos) ou
    pelo nome (sem diferenciar maiusculas). [] se nada casar."""
    digitos = re.sub(r"\D", "", termo)
    so_codigo = digitos and not re.search(r"[^\d.\-\s]", termo)
    if so_codigo and len(digitos) == 10:
        linhas = _consultar(conn, _q(schema, "SELECT sq_procedimento FROM {proc} WHERE co_procedimento = %s"), (digitos,))
    elif so_codigo:
        linhas = _consultar(conn, _q(schema, "SELECT sq_procedimento FROM {proc} WHERE co_procedimento LIKE %s LIMIT %s"),
                            (digitos + "%", LIMITE_PROCEDIMENTOS_NOME + 1))
    else:
        padrao = "%" + re.sub(r"([\\%_])", r"\\\1", termo) + "%"
        linhas = _consultar(conn, _q(schema, "SELECT sq_procedimento FROM {proc} WHERE no_procedimento ILIKE %s LIMIT %s"),
                            (padrao, LIMITE_PROCEDIMENTOS_NOME + 1))
    return [l["sq_procedimento"] for l in linhas]


def buscar(termo, tipo="", pagina=1):
    """Compatibilidades em que o procedimento (codigo ou nome) aparece como
    principal ou como compativel. Devolve {"itens", "total", "pagina",
    "paginas", "aviso"}; termo curto ou sem procedimento: lista vazia e aviso."""
    termo = (termo or "").strip()
    vazio = {"itens": [], "total": 0, "pagina": 1, "paginas": 1, "aviso": ""}
    if len(re.sub(r"\W", "", termo)) < 3:
        return {**vazio, "aviso": "Digite o código ou ao menos 3 letras do nome do procedimento."}
    schema = schema_configurado()
    with db.conexao_procedimentos() as conn:
        sqs = _procedimentos_do_termo(conn, schema, termo)
        if not sqs:
            return {**vazio, "aviso": "Nenhum procedimento encontrado com esse código ou nome."}
        if len(sqs) > LIMITE_PROCEDIMENTOS_NOME:
            return {**vazio, "aviso": "Muitos procedimentos com esse nome. Refine a busca ou use o código."}
        filtro_tipo = psql.SQL("")
        params = [sqs, sqs]
        if tipo:
            filtro_tipo = psql.SQL(" AND TRIM(c.tp_compatibilidade) = %s")
            params.append(str(tipo).strip())
        total = _consultar(conn, _q(schema, """SELECT COUNT(*) AS n FROM {comp} c
            WHERE (c.sq_procedimento = ANY(%s) OR c.sq_procedimento_principal = ANY(%s)){filtro}""", filtro=filtro_tipo),
            params, fetchone=True)["n"]
        paginas = max(1, -(-total // POR_PAGINA))
        pagina = min(max(1, pagina), paginas)
        linhas = _consultar(conn, _q(schema, """SELECT c.sq_procedimento_compativel AS id,
                   pp.co_procedimento AS principal_codigo, pp.no_procedimento AS principal_nome,
                   rp.co_registro AS principal_registro_codigo, rp.no_registro AS principal_registro,
                   pc.co_procedimento AS compativel_codigo, pc.no_procedimento AS compativel_nome,
                   rc.co_registro AS compativel_registro_codigo, rc.no_registro AS compativel_registro,
                   TRIM(c.tp_compatibilidade) AS tipo, c.qt_permitida AS quantidade
            FROM {comp} c
            LEFT JOIN {proc} pp ON pp.sq_procedimento = c.sq_procedimento_principal
            LEFT JOIN {proc} pc ON pc.sq_procedimento = c.sq_procedimento
            LEFT JOIN {reg} rp ON rp.sq_registro = c.sq_registro_principal
            LEFT JOIN {reg} rc ON rc.sq_registro = c.sq_registro_compativel
            WHERE (c.sq_procedimento = ANY(%s) OR c.sq_procedimento_principal = ANY(%s)){filtro}
            ORDER BY pc.co_procedimento, pp.co_procedimento, c.sq_procedimento_compativel
            LIMIT %s OFFSET %s""", filtro=filtro_tipo), params + [POR_PAGINA, (pagina - 1) * POR_PAGINA])
    texto = lambda v: (v or "").strip()  # noqa: E731
    itens = [{**l, "tipo_rotulo": rotulo_tipo(l["tipo"]),
              "principal_registro": texto(l["principal_registro"]), "compativel_registro": texto(l["compativel_registro"]),
              "principal_nome": texto(l["principal_nome"]), "compativel_nome": texto(l["compativel_nome"])}
             for l in linhas]
    return {"itens": itens, "total": total, "pagina": pagina, "paginas": paginas, "aviso": ""}


def compatibilidade_opms(procedimento, codigos):
    """Para o procedimento da AIH (principal) e os codigos das OPMS:
    {codigo: {"compativel": bool, "quantidade_permitida": int ou None}}.
    Compativel: ha linha de tipo 1 (Compativel) com o procedimento como
    principal e o codigo como compativel. quantidade_permitida: o maior
    qt_permitida dessas linhas; 0 ou vazio = sem limite (None). Codigo que
    nao tem 10 digitos nao e compativel."""
    procedimento = re.sub(r"\D", "", procedimento or "")
    normalizados = {c: re.sub(r"\D", "", c or "") for c in codigos}
    resultado = {c: {"compativel": False, "quantidade_permitida": None} for c in normalizados}
    validos = sorted({d for d in normalizados.values() if len(d) == 10})
    if len(procedimento) != 10 or not validos:
        return resultado
    schema = schema_configurado()
    with db.conexao_procedimentos() as conn:
        linhas = _consultar(conn, _q(schema, """SELECT pc.co_procedimento AS codigo, MAX(c.qt_permitida) AS quantidade
            FROM {comp} c
            JOIN {proc} pp ON pp.sq_procedimento = c.sq_procedimento_principal
            JOIN {proc} pc ON pc.sq_procedimento = c.sq_procedimento
            WHERE pp.co_procedimento = %s AND pc.co_procedimento = ANY(%s) AND TRIM(c.tp_compatibilidade) = '1'
            GROUP BY pc.co_procedimento"""), (procedimento, validos))
    compativeis = {l["codigo"]: (l["quantidade"] or None) for l in linhas}
    for original, digitos in normalizados.items():
        if digitos in compativeis:
            resultado[original] = {"compativel": True, "quantidade_permitida": compativeis[digitos]}
    return resultado
