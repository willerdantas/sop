"""
Consulta de OPMS pelo lote no banco de materiais (Configuracao do Banco).

Campos e origem (tela Analisar de Contas Medicas, "Incluir OPMS"):
- lote       lote.lotefornecedor (filtro da busca)
- produto    produto.nome            (lote.produto -> produto)
- codigo     produto.referenciasus
- validade   lote.validade
- cnpj       pessoajuridica.cnp      (lote.fornecedor -> fornecedor.pessoa -> pessoajuridica.pessoa)
- fornecedor pessoa.nome             (fornecedor.pessoa -> pessoa)
- nota_fiscal / serie / emissao      a nota da ENTRADA do lote no estoque
                                     (estoque.lote -> entradaitem.estoque ->
                                     entradacabecalho.notafiscal/serienota/
                                     emissaonota), quando o banco tem essas tabelas;
                                     senao (ou sem entrada) notacabecalho pela
                                     notaitem do mesmo produto do lote (a nota mais
                                     recente; se a notaitem tiver o lote ou a nota
                                     tiver o fornecedor, as do mesmo lote/fornecedor
                                     vem antes)
- notas associadas   itens que entraram antes da nota (vale, pedido...): a
                     nota que chegou depois, ligada a entrada do lote por
                     notadestaque (pelo pedidodestaque ou pelo proprio
                     entradaitem -> notaitem -> notacabecalho); contam
                     como notas do proprio lote, com o tipo de
                     movimentacao da entrada. Cada ligacao so e usada se o
                     banco tem as colunas.
- tipo_movimentacao  tipomovimentacao.descricao da entrada do lote
                     (entradacabecalho.tipomovimentacao -> tipomovimentacao),
                     quando o banco tem a tabela; vazio nas notas da notaitem
- notas      todas as notas candidatas (mesma ordem; so as do proprio lote -
             entrada ou notaitem.lote - quando houver), para o usuario escolher
             quando ha mais de uma

As chaves primarias (produto, fornecedor, pessoa, notacabecalho) e a ligacao
notaitem -> notacabecalho sao lidas do proprio banco: pela chave estrangeira
quando existe, senao pelo nome usual (coluna com o nome da tabela, "id",
"id<tabela>" ou "cod<tabela>"). Somente leitura (db.conexao_materiais);
identificadores sempre citados (psycopg2.sql.Identifier).
"""
import re
import time
from datetime import date, datetime

import psycopg2.extras
from psycopg2 import sql as psql

import db

CACHE_SEGUNDOS = 600
LIMITE_RESULTADOS = 20
LIMITE_NOTAS = 30  # notas candidatas por lote (para o usuario escolher)
TABELAS = ("lote", "produto", "fornecedor", "pessoa", "pessoajuridica", "notaitem", "notacabecalho")
COLUNAS_OBRIGATORIAS = {
    "lote": ("lotefornecedor", "validade", "produto", "fornecedor"),
    "produto": ("nome", "referenciasus"),
    "fornecedor": ("pessoa",),
    "pessoa": ("nome",),
    "pessoajuridica": ("pessoa",),
    "notaitem": ("produto",),
    "notacabecalho": ("notafiscal", "serienota", "emissaonota"),
}
# Entrada do lote no estoque (opcional): lote <- estoque.lote <-
# entradaitem.estoque -> entradacabecalho (nota da entrada). E a ligacao
# exata do lote com a sua nota; sem essas tabelas, so a busca pelo produto.
TABELAS_ENTRADA = ("estoque", "entradaitem", "entradacabecalho", "tipomovimentacao", "notadestaque")
COLUNAS_ENTRADA = {
    "estoque": ("lote",),
    "entradaitem": ("estoque", "entradacabecalho"),
    "entradacabecalho": ("notafiscal", "serienota", "emissaonota"),
}
_cache = {"chave": None, "em": 0.0, "estrutura": None}


class MateriaisIndisponivel(Exception):
    """O banco de materiais nao tem as tabelas/colunas esperadas."""


def limpar_cache():
    _cache.update(chave=None, em=0.0, estrutura=None)


def _ler_estrutura(conn):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT table_name, column_name FROM information_schema.columns
                WHERE table_schema = current_schema() AND table_name = ANY(%s)""",
            (list(TABELAS + TABELAS_ENTRADA),))
        colunas = {}
        for tabela, coluna in cur.fetchall():
            colunas.setdefault(tabela, set()).add(coluna)
        # Chaves estrangeiras de uma coluna so, no schema configurado:
        # {(tabela, coluna): (tabela_destino, coluna_destino)}
        cur.execute(
            """SELECT cl.relname, a.attname, clf.relname, af.attname
                 FROM pg_constraint c
                 JOIN pg_class cl  ON cl.oid = c.conrelid
                 JOIN pg_class clf ON clf.oid = c.confrelid
                 JOIN pg_attribute a  ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
                 JOIN pg_attribute af ON af.attrelid = c.confrelid AND af.attnum = c.confkey[1]
                WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1
                  AND c.connamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())""")
        fks = {(tabela, coluna): (destino, coluna_destino)
               for tabela, coluna, destino, coluna_destino in cur.fetchall()}
    return {"colunas": colunas, "fks": fks}


def estrutura(conn):
    chave = db._banco_materiais
    if _cache["chave"] == chave and time.time() - _cache["em"] < CACHE_SEGUNDOS:
        return _cache["estrutura"]
    est = _ler_estrutura(conn)
    faltando = []
    for tabela in TABELAS:
        if tabela not in est["colunas"]:
            faltando.append(f"tabela {tabela}")
            continue
        faltando += [f"{tabela}.{c}" for c in COLUNAS_OBRIGATORIAS[tabela] if c not in est["colunas"][tabela]]
    if "pessoajuridica" in est["colunas"] and not ({"cnp", "cnpj"} & est["colunas"]["pessoajuridica"]):
        faltando.append("pessoajuridica.cnp")
    if faltando:
        raise MateriaisIndisponivel("Banco de materiais sem: " + ", ".join(faltando) + ".")
    _cache.update(chave=chave, em=time.time(), estrutura=est)
    return est


def _chave_primaria(est, tabela, origem=None):
    """Coluna de 'tabela' referenciada por 'origem' (tabela, coluna): pela
    chave estrangeira, se houver; senao pelo nome usual."""
    if origem and origem in est["fks"] and est["fks"][origem][0] == tabela:
        return est["fks"][origem][1]
    for candidata in (tabela, "id", f"id{tabela}", f"cod{tabela}", f"id_{tabela}", f"cod_{tabela}"):
        if candidata in est["colunas"][tabela]:
            return candidata
    raise MateriaisIndisponivel(f"Não foi possível identificar a chave da tabela {tabela} no banco de materiais.")


def _ligacao_entrada(est):
    """(pk do estoque, pk da entradacabecalho) para a nota da entrada do
    lote, ou None se o banco nao tem as tabelas/colunas de entrada."""
    for tabela, colunas in COLUNAS_ENTRADA.items():
        if not set(colunas) <= est["colunas"].get(tabela, set()):
            return None
    try:
        return (_chave_primaria(est, "estoque", ("entradaitem", "estoque")),
                _chave_primaria(est, "entradacabecalho", ("entradaitem", "entradacabecalho")))
    except MateriaisIndisponivel:
        return None


def _ligacao_tipo_movimentacao(est):
    """pk da tipomovimentacao referenciada por entradacabecalho.tipomovimentacao,
    ou None se o banco nao tem a coluna/tabela (tipo fica vazio)."""
    if ("tipomovimentacao" not in est["colunas"].get("entradacabecalho", set())
            or "descricao" not in est["colunas"].get("tipomovimentacao", set())):
        return None
    try:
        return _chave_primaria(est, "tipomovimentacao", ("entradacabecalho", "tipomovimentacao"))
    except MateriaisIndisponivel:
        return None


def _candidatas_associadas(est, pk_estoque, pk_entrada, pk_lote, item_nota, pk_nota, tipo_col, tipo_join):
    """Notas que chegaram depois da entrada do lote (ver docstring do modulo):
    lista de SELECTs no formato das candidatas (vazia se o banco nao tem as
    tabelas/colunas de nenhuma das ligacoes)."""
    I = psql.Identifier
    cols = est["colunas"]
    base = psql.SQL("""
                    SELECT nc.notafiscal::text AS notafiscal, nc.serienota::text AS serienota,
                           nc.emissaonota::date AS emissaonota, TRUE AS mesmo_lote,
                           NULL::boolean AS mesmo_fornecedor, {tipo_col} AS tipo_movimentacao
                      FROM estoque es
                      JOIN entradaitem ei ON ei.estoque = es.{pk_estoque}
                      JOIN entradacabecalho ec ON ec.{pk_entrada} = ei.entradacabecalho
                      {tipo_join}
                      {ligacao}
                     WHERE es.lote = l.{pk_lote}""")
    selects = []

    def montar(ligacao):
        return base.format(tipo_col=tipo_col, tipo_join=tipo_join, ligacao=ligacao, pk_estoque=I(pk_estoque),
                           pk_entrada=I(pk_entrada), pk_lote=I(pk_lote))

    nd = cols.get("notadestaque", set())
    if "notaitem" in nd and "notaitem" in cols.get("notaitem", set()):
        condicoes = []
        if "pedidodestaque" in nd and "pedidodestaque" in cols.get("entradaitem", set()):
            condicoes.append(psql.SQL("nd.pedidodestaque = ei.pedidodestaque"))
        if "entradaitem" in nd:
            try:
                pk_item = _chave_primaria(est, "entradaitem", ("notadestaque", "entradaitem"))
                condicoes.append(psql.SQL("nd.entradaitem = ei.{}").format(I(pk_item)))
            except MateriaisIndisponivel:
                pass
        if condicoes:
            pk_notaitem = _chave_primaria(est, "notaitem", ("notadestaque", "notaitem"))
            selects.append(montar(psql.SQL("""
                      JOIN notadestaque nd ON ({condicoes})
                      JOIN notaitem nia ON nia.{pk_notaitem} = nd.notaitem
                      JOIN notacabecalho nc ON nc.{pk_nota} = nia.{item_nota}""").format(
                condicoes=psql.SQL(" OR ").join(condicoes), pk_notaitem=I(pk_notaitem),
                pk_nota=I(pk_nota), item_nota=I(item_nota))))
    return selects


def _ligacao_nota(est):
    """(coluna da notaitem, coluna da notacabecalho) que ligam item e nota."""
    for (tabela, coluna), (destino, coluna_destino) in est["fks"].items():
        if tabela == "notaitem" and destino == "notacabecalho":
            return coluna, coluna_destino
    pk = _chave_primaria(est, "notacabecalho")
    for candidata in ("notacabecalho", "nota", "cabecalho", "idnotacabecalho", "id_notacabecalho", pk):
        if candidata in est["colunas"]["notaitem"] and candidata != "produto":
            return candidata, pk
    raise MateriaisIndisponivel("Não foi possível identificar a ligação notaitem → notacabecalho no banco de materiais.")


def _data_iso(valor):
    if isinstance(valor, datetime):
        return valor.date().isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    return None


def formatar_cnpj(valor):
    texto = str(valor or "").strip()
    digitos = re.sub(r"\D", "", texto)
    if len(digitos) == 14:
        return f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}"
    return texto


def _texto(valor):
    return str(valor).strip() if valor is not None else ""


def buscar_por_lote(lote):
    """Lotes (lote.lotefornecedor igual ao informado, sem diferenciar
    maiusculas/espacos nas pontas) com produto, fornecedor e a nota de
    entrada. Lista vazia se nao achar."""
    lote = (lote or "").strip()
    if not lote:
        return []
    with db.conexao_materiais() as conn:
        est = estrutura(conn)
        I = psql.Identifier
        pk_lote = _chave_primaria(est, "lote")
        pk_produto = _chave_primaria(est, "produto", ("lote", "produto"))
        pk_fornecedor = _chave_primaria(est, "fornecedor", ("lote", "fornecedor"))
        pk_pessoa = _chave_primaria(est, "pessoa", ("fornecedor", "pessoa"))
        item_nota, pk_nota = _ligacao_nota(est)
        col_cnpj = "cnp" if "cnp" in est["colunas"]["pessoajuridica"] else "cnpj"
        # Notas candidatas, cada uma marcando se e do proprio lote e do mesmo
        # fornecedor (NULL quando o banco nao permite saber):
        # 1) a nota da entrada do lote no estoque (do proprio lote, exata);
        # 2) as notas (notaitem/notacabecalho) do mesmo produto do lote.
        mesmo_lote = (psql.SQL("(ni.lote = l.{})").format(I(pk_lote)) if "lote" in est["colunas"]["notaitem"]
                      else psql.SQL("NULL::boolean"))
        mesmo_fornecedor = (psql.SQL("(nc.fornecedor = l.fornecedor)")
                            if "fornecedor" in est["colunas"]["notacabecalho"] else psql.SQL("NULL::boolean"))
        candidatas = [psql.SQL("""
                    SELECT nc.notafiscal::text AS notafiscal, nc.serienota::text AS serienota,
                           nc.emissaonota::date AS emissaonota, {mesmo_lote} AS mesmo_lote,
                           {mesmo_fornecedor} AS mesmo_fornecedor, NULL::text AS tipo_movimentacao
                      FROM notaitem ni
                      JOIN notacabecalho nc ON nc.{pk_nota} = ni.{item_nota}
                     WHERE ni.produto = l.produto""").format(
            mesmo_lote=mesmo_lote, mesmo_fornecedor=mesmo_fornecedor, pk_nota=I(pk_nota), item_nota=I(item_nota))]
        entrada = _ligacao_entrada(est)
        if entrada:
            pk_estoque, pk_entrada = entrada
            pk_tipo = _ligacao_tipo_movimentacao(est)
            if pk_tipo:
                tipo_col = psql.SQL("TRIM(tm.descricao::text)")
                tipo_join = psql.SQL("LEFT JOIN tipomovimentacao tm ON tm.{} = ec.tipomovimentacao").format(I(pk_tipo))
            else:
                tipo_col, tipo_join = psql.SQL("NULL::text"), psql.SQL("")
            candidatas.insert(0, psql.SQL("""
                    SELECT ec.notafiscal::text AS notafiscal, ec.serienota::text AS serienota,
                           ec.emissaonota::date AS emissaonota, TRUE AS mesmo_lote,
                           NULL::boolean AS mesmo_fornecedor, {tipo_col} AS tipo_movimentacao
                      FROM estoque es
                      JOIN entradaitem ei ON ei.estoque = es.{pk_estoque}
                      JOIN entradacabecalho ec ON ec.{pk_entrada} = ei.entradacabecalho
                      {tipo_join}
                     WHERE es.lote = l.{pk_lote}""").format(
                pk_estoque=I(pk_estoque), pk_entrada=I(pk_entrada), pk_lote=I(pk_lote),
                tipo_col=tipo_col, tipo_join=tipo_join))
            candidatas[1:1] = _candidatas_associadas(est, pk_estoque, pk_entrada, pk_lote, item_nota, pk_nota,
                                                     tipo_col, tipo_join)
        ordem = psql.SQL("c.mesmo_lote DESC NULLS LAST, c.mesmo_fornecedor DESC NULLS LAST, "
                         "c.emissaonota DESC NULLS LAST")
        # Uma linha por (lote, nota candidata), na ordem de preferencia
        # (ordem_nota); o agrupamento por lote e feito em _agrupar_notas.
        consulta = psql.SQL("""
            WITH l AS (
                SELECT * FROM lote
                 WHERE upper(trim(lotefornecedor::text)) = upper(%s)
                 ORDER BY validade DESC NULLS LAST, {pk_lote}
                 LIMIT {limite})
            SELECT l.{pk_lote} AS lote_id, l.lotefornecedor AS lote, l.validade, p.nome AS produto,
                   p.referenciasus AS codigo, pj.{cnpj} AS cnpj, pe.nome AS fornecedor,
                   n.notafiscal AS nota_fiscal, n.serienota AS serie, n.emissaonota AS emissao,
                   n.tipo_movimentacao, n.mesmo_lote, n.ordem_nota
              FROM l
              JOIN produto p ON p.{pk_produto} = l.produto
              LEFT JOIN fornecedor f ON f.{pk_fornecedor} = l.fornecedor
              LEFT JOIN pessoa pe ON pe.{pk_pessoa} = f.pessoa
              LEFT JOIN pessoajuridica pj ON pj.pessoa = f.pessoa
              LEFT JOIN LATERAL (
                    SELECT c.notafiscal, c.serienota, c.emissaonota, c.tipo_movimentacao, c.mesmo_lote,
                           row_number() OVER (ORDER BY {ordem}) AS ordem_nota
                      FROM ({candidatas}) c
                     ORDER BY {ordem}
                     LIMIT {limite_notas}) n ON TRUE
             ORDER BY l.validade DESC NULLS LAST, l.{pk_lote}, n.ordem_nota""").format(
            cnpj=I(col_cnpj), pk_lote=I(pk_lote), pk_produto=I(pk_produto), pk_fornecedor=I(pk_fornecedor),
            pk_pessoa=I(pk_pessoa), candidatas=psql.SQL(" UNION ALL ").join(candidatas), ordem=ordem,
            limite=psql.Literal(LIMITE_RESULTADOS), limite_notas=psql.Literal(LIMITE_NOTAS))
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(consulta, (lote,))
            linhas = cur.fetchall()
    return _agrupar_notas(linhas)


def buscar_fornecedores(termo):
    """Fornecedores (pessoa com pessoajuridica) pelo nome (parte, sem
    diferenciar maiusculas) ou pelo CNPJ (so digitos; com 14, exato; menos,
    o inicio). [{"fornecedor", "cnpj"}] (CNPJ formatado), ate
    LIMITE_RESULTADOS, pelo nome. Termo curto (menos de 3): lista vazia."""
    termo = (termo or "").strip()
    digitos = re.sub(r"\D", "", termo)
    so_cnpj = bool(digitos) and not re.search(r"[^\d.\-/\s]", termo)
    if len(digitos if so_cnpj else re.sub(r"\W", "", termo)) < 3:
        return []
    with db.conexao_materiais() as conn:
        est = estrutura(conn)
        I = psql.Identifier
        pk_pessoa = _chave_primaria(est, "pessoa", ("pessoajuridica", "pessoa"))
        col_cnpj = "cnp" if "cnp" in est["colunas"]["pessoajuridica"] else "cnpj"
        cnpj_digitos = psql.SQL("regexp_replace(pj.{}::text, '[^0-9]', '', 'g')").format(I(col_cnpj))
        if so_cnpj:
            filtro = psql.SQL("{} = %s").format(cnpj_digitos) if len(digitos) == 14 \
                else psql.SQL("{} LIKE %s").format(cnpj_digitos)
            params = [digitos if len(digitos) == 14 else digitos + "%"]
        else:
            filtro = psql.SQL("pe.nome::text ILIKE %s")
            params = ["%" + re.sub(r"([\\%_])", r"\\\1", termo) + "%"]
        consulta = psql.SQL("""
            SELECT DISTINCT TRIM(pe.nome::text) AS fornecedor, {cnpj} AS cnpj
              FROM pessoa pe
              JOIN pessoajuridica pj ON pj.pessoa = pe.{pk_pessoa}
             WHERE {filtro} AND COALESCE(TRIM(pe.nome::text), '') <> ''
             ORDER BY 1, 2
             LIMIT %s""").format(cnpj=cnpj_digitos, pk_pessoa=I(pk_pessoa), filtro=filtro)
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(consulta, params + [LIMITE_RESULTADOS])
            linhas = cur.fetchall()
    return [{"fornecedor": l["fornecedor"], "cnpj": formatar_cnpj(l["cnpj"])} for l in linhas]


def _agrupar_notas(linhas):
    """Um item por lote, com todas as notas candidatas em "notas" (sem
    repetir a mesma nota de varios itens), inclusive as emitidas depois da
    data de utilizacao (quem escolhe e o usuario). Se alguma nota tem o
    proprio lote, so essas ficam; senao ficam as do produto, na ordem de
    preferencia de antes. nota_fiscal/serie/emissao do item sao as da
    primeira nota (a preferida)."""
    itens, por_lote = [], {}
    for r in linhas:
        item = por_lote.get(r["lote_id"])
        if item is None:
            item = por_lote[r["lote_id"]] = {
                "lote": _texto(r["lote"]),
                "produto": _texto(r["produto"]),
                "codigo": _texto(r["codigo"]),
                "validade": _data_iso(r["validade"]),
                "cnpj": formatar_cnpj(r["cnpj"]),
                "fornecedor": _texto(r["fornecedor"]),
                "_candidatas": [],
            }
            itens.append(item)
        if r["ordem_nota"] is not None:
            item["_candidatas"].append(r)
    for item in itens:
        candidatas = item.pop("_candidatas")
        if any(n["mesmo_lote"] for n in candidatas):
            candidatas = [n for n in candidatas if n["mesmo_lote"]]
        notas, vistas = [], set()
        for n in candidatas:
            nota = {"nota_fiscal": _texto(n["nota_fiscal"]), "serie": _texto(n["serie"]),
                    "emissao": _data_iso(n["emissao"]), "tipo_movimentacao": _texto(n["tipo_movimentacao"])}
            chave = (nota["nota_fiscal"], nota["serie"], nota["emissao"])
            if chave not in vistas:
                vistas.add(chave)
                notas.append(nota)
        item.update(notas[0] if notas else {"nota_fiscal": "", "serie": "", "emissao": None, "tipo_movimentacao": ""})
        item["notas"] = notas
    return itens
