"""
Consulta da Tabela Unificada SIGTAP (aba Procedimentos de Cadastros).

O banco de procedimentos (Configuracao do Banco) tem, no schema
configurado, as tabelas da Tabela Unificada do SIGTAP/DATASUS, no layout
dos arquivos publicados mensalmente: tb_procedimento, tb_grupo,
tb_sub_grupo, tb_forma_organizacao, tb_financiamento, tb_rubrica,
tb_descricao, tb_cid, tb_ocupacao, ..., e as relacoes
rl_procedimento_cid, rl_procedimento_ocupacao, rl_procedimento_habilitacao,
rl_procedimento_servico, rl_procedimento_compativel, ...

Nada aqui depende de uma lista fixa de tabelas: a estrutura e lida do
information_schema e as ligacoes sao feitas PELAS CHAVES DE NOMES IGUAIS:
- uma coluna co_X (em tb_procedimento ou numa rl_procedimento_*) liga na
  tabela tb_* cujas colunas-chave co_* estao todas nela, e dessa tabela
  vem o nome (coluna no_* ou ds_*);
- co_procedimento_X sem tabela propria liga no proprio tb_procedimento;
- quando as duas tabelas tem dt_competencia, a ligacao e na mesma competencia;
- grupo, subgrupo e forma de organizacao saem dos digitos do codigo do
  procedimento (GG.SS.FF.NNN-D), como na Tabela Unificada.

So leitura (db.conexao_procedimentos). Identificadores vem do proprio
information_schema e sao sempre citados (psycopg2.sql.Identifier).
"""
import re
import time
import unicodedata
from decimal import Decimal, InvalidOperation

import psycopg2.extras
from psycopg2 import sql as psql

import db

CACHE_SEGUNDOS = 600
POR_PAGINA = 20
LIMITE_LINHAS_SECAO = 1000
_cache = {"chave": None, "em": 0.0, "estrutura": None}

# Rotulos (como na Tabela Unificada) das colunas conhecidas. Coluna fora
# daqui aparece com o nome "humanizado" (sem o prefixo co_/no_/vl_...).
ROTULOS_COLUNAS = {
    "co_procedimento": "Código", "no_procedimento": "Procedimento",
    "tp_complexidade": "Complexidade", "tp_sexo": "Sexo",
    "qt_maxima_execucao": "Quantidade Máxima", "qt_dias_permanencia": "Média de Permanência (dias)",
    "qt_tempo_permanencia": "Tempo de Permanência", "qt_pontos": "Pontos",
    "vl_idade_minima": "Idade Mínima", "vl_idade_maxima": "Idade Máxima",
    "vl_sh": "Serviço Hospitalar (SH)", "vl_sa": "Serviço Ambulatorial (SA)", "vl_sp": "Serviço Profissional (SP)",
    "co_financiamento": "Financiamento", "co_rubrica": "Rubrica",
    "co_cid": "CID", "st_principal": "Principal", "co_ocupacao": "CBO",
    "co_habilitacao": "Habilitação", "nu_grupo_habilitacao": "Grupo de Habilitação",
    "co_tipo_leito": "Tipo de Leito", "co_modalidade": "Modalidade", "co_registro": "Instrumento de Registro",
    "co_servico": "Serviço", "co_classificacao": "Classificação",
    "co_procedimento_compativel": "Procedimento Compatível", "co_procedimento_principal": "Procedimento Principal",
    "co_registro_principal": "Registro Principal",
    "co_registro_compativel": "Registro Compatível", "tp_compatibilidade": "Tipo de Compatibilidade",
    "qt_permitida": "Quantidade Permitida", "co_detalhe": "Detalhe",
    "vl_percentual_sh": "% SH", "vl_percentual_sa": "% SA", "vl_percentual_sp": "% SP",
    "co_procedimento_sia_sih": "Procedimento SIA/SIH", "tp_procedimento": "Tipo",
    "co_procedimento_origem": "Procedimento de Origem", "co_tuss": "TUSS",
    "co_regra_condicionada": "Regra Condicionada", "co_renases": "RENASES",
    "co_componente_rede": "Componente de Rede", "co_rede_atencao": "Rede de Atenção",
    "ds_procedimento": "Descrição",
    "co_cid_subcategoria": "CID", "co_cbo_ocupacao": "CBO",
    "co_servico_classificacao": "Serviço/Classificação",
}
# Titulo de cada secao (tabela rl_procedimento_<sufixo>).
TITULOS_SECOES = {
    "cid": "CID", "ocupacao": "CBO (Ocupações)", "habilitacao": "Habilitação", "leito": "Leito",
    "modalidade": "Modalidade", "registro": "Instrumento de Registro", "servico": "Serviço/Classificação",
    "compativel": "Procedimentos Compatíveis", "detalhe": "Atributos Complementares", "incremento": "Incremento",
    "sia_sih": "Procedimento SIA/SIH", "origem": "Procedimento de Origem", "tuss": "TUSS",
    "regra_cond": "Regras Condicionadas", "renases": "RENASES", "comp_rede": "Componente de Rede",
}
ORDEM_SECOES = ("registro", "modalidade", "cid", "ocupacao", "habilitacao", "leito", "servico",
                "compativel", "detalhe", "incremento", "sia_sih", "origem", "tuss", "regra_cond", "renases")
COMPLEXIDADE = {"0": "Não se aplica", "1": "Atenção Básica", "2": "Média Complexidade", "3": "Alta Complexidade"}
SEXO = {"M": "Masculino", "F": "Feminino", "I": "Ambos", "N": "Não se aplica"}
NAO_SE_APLICA = {"9999", "99999"}
# sq_procedimento: layout com chaves sq_* (as rl_procedimento_* ligam pelo
# sq_procedimento de tb_procedimento, nao pelo codigo).
CHAVES_PROCEDIMENTO_RELACAO = ("co_procedimento", "co_procedimento_principal", "sq_procedimento")
# Relacoes resumidas nos atributos do procedimento (como na Tabela Unificada).
RESUMO_RELACOES = (("modalidade", "Modalidade de Atendimento"), ("registro", "Instrumento de Registro"),
                   ("detalhe", "Atributos Complementares"))
# co_X_principal / co_X_compativel (ex.: co_registro_principal) ligam na
# tabela de apoio de chave co_X (tb_registro), como na Tabela Unificada.
_SUFIXOS_PAPEL = ("_principal", "_compativel", "_secundario", "_origem")
_PREFIXOS = ("co_", "no_", "ds_", "vl_", "qt_", "tp_", "st_", "nu_", "dt_", "sq_")
# Busca por nome sem diferenciar acento: translate() no banco + sem_acento() no termo.
_ACENTOS_SQL = ("ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇáàâãäéèêëíìîïóòôõöúùûüç",
                "AAAAAEEEEIIIIOOOOOUUUUCaaaaaeeeeiiiiooooouuuuc")


class SigtapIndisponivel(Exception):
    """Banco de procedimentos sem as tabelas da SIGTAP (mensagem legivel)."""


def humanizar(nome):
    for prefixo in _PREFIXOS:
        if nome.startswith(prefixo):
            nome = nome[len(prefixo):]
            break
    return nome.replace("_", " ").strip().capitalize() or nome


def rotulo_coluna(nome):
    if nome.startswith("sq_") and "co_" + nome[3:] in ROTULOS_COLUNAS:
        return ROTULOS_COLUNAS["co_" + nome[3:]]  # sq_registro -> rotulo de co_registro
    return ROTULOS_COLUNAS.get(nome) or humanizar(nome)


def sem_acento(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto or "") if unicodedata.category(c) != "Mn")


# ---------------------------------------------------------------
# Estrutura (lida do information_schema, em cache)
# ---------------------------------------------------------------
def _ler_estrutura(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT current_schema()")
        schema = cur.fetchone()[0]
        if not schema:
            raise SigtapIndisponivel("O schema configurado para o banco de procedimentos não existe.")
        cur.execute(
            """SELECT table_name, column_name, data_type FROM information_schema.columns
               WHERE table_schema = %s ORDER BY table_name, ordinal_position""", (schema,))
        tabelas = {}
        tipos = {}
        for tabela, coluna, tipo in cur.fetchall():
            tabelas.setdefault(tabela.lower(), []).append(coluna.lower())
            tipos[(tabela.lower(), coluna.lower())] = tipo
    proc = tabelas.get("tb_procedimento")
    if not proc or "co_procedimento" not in proc or "no_procedimento" not in proc:
        raise SigtapIndisponivel(
            f'O schema "{schema}" do banco de procedimentos não tem a tabela tb_procedimento '
            "(co_procedimento, no_procedimento) da SIGTAP.")

    # Tabelas de apoio: tb_* com chave(s) co_* e uma coluna de nome (no_*/ds_*).
    apoio = {}
    for tabela, colunas in tabelas.items():
        if not tabela.startswith("tb_") or tabela == "tb_procedimento":
            continue
        chaves = [c for c in colunas if c.startswith("co_")]
        if chaves == ["co_procedimento"]:
            continue  # descricao do procedimento (ver abaixo), nao e tabela de apoio
        nome = next((c for c in colunas if c.startswith("no_")), None) or \
            next((c for c in colunas if c.startswith("ds_")), None)
        if chaves and nome:
            apoio[tabela] = {"chaves": chaves, "nome": nome, "competencia": "dt_competencia" in colunas}

    # Descricao do procedimento: tb_* com so a chave co_procedimento + ds_*.
    descricao = None
    for tabela, colunas in sorted(tabelas.items()):
        if tabela.startswith("tb_") and tabela != "tb_procedimento" and \
                [c for c in colunas if c.startswith("co_")] == ["co_procedimento"]:
            ds = next((c for c in colunas if c.startswith("ds_")), None)
            if ds:
                descricao = {"tabela": tabela, "coluna": ds, "competencia": "dt_competencia" in colunas}
                break

    # Relacoes do procedimento: rl_procedimento_* com co_procedimento (ou,
    # como em rl_procedimento_compativel, co_procedimento_principal).
    relacoes, chave_relacao = {}, {}
    for t, c in tabelas.items():
        if not t.startswith("rl_procedimento_"):
            continue
        chave = next((k for k in CHAVES_PROCEDIMENTO_RELACAO if k in c), None)
        if chave:
            relacoes[t] = c
            chave_relacao[t] = chave
    return {"schema": schema, "tabelas": tabelas, "tipos": tipos, "apoio": apoio,
            "descricao": descricao, "relacoes": relacoes, "chave_relacao": chave_relacao}


def estrutura(conn):
    chave = db.banco_procedimentos()
    agora = time.monotonic()
    if _cache["chave"] == chave and _cache["estrutura"] and agora - _cache["em"] < CACHE_SEGUNDOS:
        return _cache["estrutura"]
    est = _ler_estrutura(conn)
    _cache.update(chave=chave, em=agora, estrutura=est)
    return est


def limpar_cache():
    _cache.update(chave=None, em=0.0, estrutura=None)


def _tem(est, tabela, coluna):
    return coluna in est["tabelas"].get(tabela, [])


def _tabela_do_sq(est, coluna, origem):
    """(tabela, coluna sq, coluna do codigo, coluna do nome) para uma coluna
    sq_X: tb_X que tem a mesma sq_X (sq_registro -> tb_registro); sq_procedimento_X
    -> tb_procedimento. None se nao houver."""
    base = coluna[3:]
    if base.startswith("procedimento"):
        if origem != "tb_procedimento" or coluna != "sq_procedimento":
            if _tem(est, "tb_procedimento", "sq_procedimento"):
                return "tb_procedimento", "sq_procedimento", "co_procedimento", "no_procedimento"
        return None
    alvo = "tb_" + base
    colunas = est["tabelas"].get(alvo)
    if not colunas or alvo == origem or coluna not in colunas:
        return None
    codigo = ("co_" + base) if ("co_" + base) in colunas else next((c for c in colunas if c.startswith("co_")), None)
    nome = (est["apoio"].get(alvo) or {}).get("nome") or \
        next((c for c in colunas if c.startswith("no_")), None) or next((c for c in colunas if c.startswith("ds_")), None)
    if not codigo and not nome:
        return None
    return alvo, coluna, codigo, nome


def _ligacoes(est, tabela, alias, colunas, excluir=("co_procedimento", "sq_procedimento")):
    """Ligacoes por chaves de nomes iguais: para a tabela 'tabela' (alias
    'alias'), as tabelas de apoio cujas chaves co_* estao todas nela e, no
    layout com chaves sq_*, a tb_X de cada coluna sq_X (ver _tabela_do_sq).
    Devolve [(join, select do nome, alias do nome, chave exibida)] e, nas
    ligacoes sq_*, um quinto item: o alias do codigo (exibido no lugar do sq)."""
    co_origem = {c for c in colunas if c.startswith("co_") and c not in excluir}
    tem_comp = "dt_competencia" in colunas
    resultado = []
    cobertas = set()
    candidatos = sorted(
        ((t, a) for t, a in est["apoio"].items() if t != tabela and set(a["chaves"]) <= co_origem),
        key=lambda item: (-len(item[1]["chaves"]), item[0]))
    for i, (t, a) in enumerate(candidatos):
        alias_t = f"j{i}"
        cond = [psql.SQL("{}.{} = {}.{}").format(psql.Identifier(alias_t), psql.Identifier(c),
                                                psql.Identifier(alias), psql.Identifier(c))
                for c in a["chaves"]]
        if tem_comp and a["competencia"]:
            cond.append(psql.SQL("{}.dt_competencia = {}.dt_competencia").format(
                psql.Identifier(alias_t), psql.Identifier(alias)))
        join = psql.SQL("LEFT JOIN {} {} ON {}").format(
            psql.Identifier(t), psql.Identifier(alias_t), psql.SQL(" AND ").join(cond))
        nome_alias = f"nome__{t}"
        sel = psql.SQL("{}.{} AS {}").format(psql.Identifier(alias_t), psql.Identifier(a["nome"]),
                                             psql.Identifier(nome_alias))
        resultado.append((join, sel, nome_alias, a["chaves"][-1]))
        cobertas.update(a["chaves"])
    # co_X_<papel> (ex.: co_registro_principal) -> tabela de apoio de chave unica co_X.
    unicas = {a["chaves"][0]: (t, a) for t, a in est["apoio"].items() if len(a["chaves"]) == 1 and t != tabela}
    for i, c in enumerate(sorted(co_origem - cobertas)):
        base = next((c[:-len(s)] for s in _SUFIXOS_PAPEL if c.endswith(s)), None)
        if not base or base not in unicas:
            continue
        t, a = unicas[base]
        alias_t = f"r{i}"
        cond = [psql.SQL("{}.{} = {}.{}").format(psql.Identifier(alias_t), psql.Identifier(base),
                                                psql.Identifier(alias), psql.Identifier(c))]
        if tem_comp and a["competencia"]:
            cond.append(psql.SQL("{}.dt_competencia = {}.dt_competencia").format(
                psql.Identifier(alias_t), psql.Identifier(alias)))
        join = psql.SQL("LEFT JOIN {} {} ON {}").format(
            psql.Identifier(t), psql.Identifier(alias_t), psql.SQL(" AND ").join(cond))
        nome_alias = f"nome__{c}"
        sel = psql.SQL("{}.{} AS {}").format(psql.Identifier(alias_t), psql.Identifier(a["nome"]),
                                             psql.Identifier(nome_alias))
        resultado.append((join, sel, nome_alias, c))
        cobertas.add(c)
    # sq_X -> tb_X pela mesma coluna sq_X: traz o codigo (co_*) e o nome.
    for i, c in enumerate(sorted(c for c in colunas if c.startswith("sq_") and c not in excluir)):
        alvo = _tabela_do_sq(est, c, tabela)
        if not alvo:
            continue
        t, sq_alvo, codigo, nome = alvo
        alias_t = f"s{i}"
        join = psql.SQL("LEFT JOIN {} {} ON {}.{} = {}.{}").format(
            psql.Identifier(t), psql.Identifier(alias_t), psql.Identifier(alias_t), psql.Identifier(sq_alvo),
            psql.Identifier(alias), psql.Identifier(c))
        nome_alias, codigo_alias = f"nome__{c}", f"codigo__{c}"
        sel = psql.SQL("{} AS {}, {} AS {}").format(
            psql.SQL("{}.{}").format(psql.Identifier(alias_t), psql.Identifier(codigo)) if codigo else psql.SQL("NULL"),
            psql.Identifier(codigo_alias),
            psql.SQL("{}.{}").format(psql.Identifier(alias_t), psql.Identifier(nome)) if nome else psql.SQL("NULL"),
            psql.Identifier(nome_alias))
        resultado.append((join, sel, nome_alias, c, codigo_alias))
        cobertas.add(c)
    # co_procedimento_X sem tabela propria: liga no proprio tb_procedimento.
    for i, c in enumerate(sorted(co_origem - cobertas)):
        if not c.startswith("co_procedimento_"):
            continue
        alias_t = f"p{i}"
        cond = [psql.SQL("{}.co_procedimento = {}.{}").format(
            psql.Identifier(alias_t), psql.Identifier(alias), psql.Identifier(c))]
        if tem_comp and _tem(est, "tb_procedimento", "dt_competencia"):
            cond.append(psql.SQL("{}.dt_competencia = {}.dt_competencia").format(
                psql.Identifier(alias_t), psql.Identifier(alias)))
        join = psql.SQL("LEFT JOIN tb_procedimento {} ON {}").format(
            psql.Identifier(alias_t), psql.SQL(" AND ").join(cond))
        nome_alias = f"nome__{c}"
        sel = psql.SQL("{}.no_procedimento AS {}").format(psql.Identifier(alias_t), psql.Identifier(nome_alias))
        resultado.append((join, sel, nome_alias, c))
    return resultado


# ---------------------------------------------------------------
# Formatacao
# ---------------------------------------------------------------
def _valor_reais(valor, tipo):
    """Valores SH/SA/SP. No arquivo da SIGTAP vem sem ponto decimal (2 casas
    implicitas); se a coluna foi carregada como texto so de digitos, divide
    por 100. Coluna numerica ja vem com as casas."""
    if valor is None or valor == "":
        return None
    try:
        if isinstance(valor, str):
            texto = valor.strip()
            if texto.isdigit() and tipo in ("character varying", "character", "text"):
                return Decimal(texto) / 100
            return Decimal(texto.replace(",", "."))
        return Decimal(str(valor))
    except InvalidOperation:
        return None


def _idade(valor, em_anos=False):
    """Idades da SIGTAP sao em meses (9999 = nao se aplica). em_anos: a
    partir de 24 meses, em anos so com a parte inteira (1565 meses -> "130
    anos"); abaixo disso, como as demais."""
    if valor is None or str(valor).strip() == "":
        return None
    texto = str(valor).strip()
    if texto in NAO_SE_APLICA:
        return "Não se aplica"
    try:
        meses = int(Decimal(texto))
    except (InvalidOperation, ValueError):
        return texto
    if em_anos and meses >= 24:
        return f"{meses // 12} anos"
    if meses >= 12 and meses % 12 == 0:
        return f"{meses // 12} ano(s)"
    return f"{meses} mes(es)"


def _quantidade(valor):
    if valor is None or str(valor).strip() == "":
        return None
    texto = str(valor).strip()
    if texto in NAO_SE_APLICA:
        return "Não se aplica"
    try:
        return str(int(Decimal(texto)))
    except (InvalidOperation, ValueError):
        return texto


def formatar_codigo(codigo):
    """0301010072 -> 03.01.01.007-2 (como na Tabela Unificada)."""
    c = re.sub(r"\D", "", str(codigo or ""))
    if len(c) != 10:
        return str(codigo or "")
    return f"{c[0:2]}.{c[2:4]}.{c[4:6]}.{c[6:9]}-{c[9]}"


def _texto(valor):
    if valor is None:
        return None
    if isinstance(valor, Decimal):
        return format(valor.normalize(), "f") if valor == valor.to_integral() else str(valor)
    return str(valor).strip()


def _soma(*valores):
    presentes = [v for v in valores if v is not None]
    return sum(presentes) if presentes else None


def _moeda(valor):
    if valor is None:
        return None
    inteiro, _, cent = f"{valor:.2f}".partition(".")
    inteiro = f"{int(inteiro):,}".replace(",", ".")
    return f"R$ {inteiro},{cent}"


def _rotulo_competencia(comp):
    c = re.sub(r"\D", "", comp or "")
    return f"{c[4:6]}/{c[0:4]}" if len(c) == 6 else (comp or "")


# ---------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------
def _competencias(conn, est):
    if not _tem(est, "tb_procedimento", "dt_competencia"):
        return []
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT trim(dt_competencia::text) FROM tb_procedimento "
                    "WHERE dt_competencia IS NOT NULL ORDER BY 1 DESC")
        return [r[0] for r in cur.fetchall()]


def _competencia_valida(competencias, competencia):
    if not competencias:
        return None
    return competencia if competencia in competencias else competencias[0]


def _uma_linha(conn, consulta, params):
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(consulta, params)
        return cur.fetchone()


# Niveis da hierarquia e os codigos que identificam cada um (GG.SS.FF).
NIVEIS_HIERARQUIA = {
    "tb_grupo": ("co_grupo",),
    "tb_sub_grupo": ("co_grupo", "co_sub_grupo"),
    "tb_forma_organizacao": ("co_grupo", "co_sub_grupo", "co_forma_organizacao"),
}
# Ligacao de cada nivel com o de cima quando a tabela nao traz o codigo do
# nivel de cima (layout com chaves sq_*): tb_sub_grupo.sq_grupo =
# tb_grupo.sq_grupo e tb_forma_organizacao.sq_sub_grupo = tb_sub_grupo.sq_sub_grupo.
PAI_HIERARQUIA = {"tb_sub_grupo": ("tb_grupo", "sq_grupo"),
                  "tb_forma_organizacao": ("tb_sub_grupo", "sq_sub_grupo")}


def _fonte_nivel(est, tabela):
    """Como ler um nivel da hierarquia: {"from", "chaves": {co_*: expressao},
    "nome", "competencia"} ou None se a tabela nao existir/nao der para
    ligar. Cada codigo vem da propria tabela (layout DATASUS, co_grupo em
    tb_sub_grupo) ou, se ela nao o tiver, do nivel de cima pelo join sq_*."""
    a = est["apoio"].get(tabela)
    if not a or tabela not in NIVEIS_HIERARQUIA:
        return None
    joins, chaves = [], {}
    alias, atual, n = "n0", tabela, 0
    for codigo in reversed(NIVEIS_HIERARQUIA[tabela]):
        while not _tem(est, atual, codigo):
            pai = PAI_HIERARQUIA.get(atual)
            if not pai or not _tem(est, atual, pai[1]) or not _tem(est, pai[0], pai[1]):
                return None
            n += 1
            novo = f"n{n}"
            joins.append(psql.SQL(" JOIN {} {} ON {}.{} = {}.{}").format(
                psql.Identifier(pai[0]), psql.Identifier(novo), psql.Identifier(novo), psql.Identifier(pai[1]),
                psql.Identifier(alias), psql.Identifier(pai[1])))
            alias, atual = novo, pai[0]
        chaves[codigo] = psql.SQL("{}.{}").format(psql.Identifier(alias), psql.Identifier(codigo))
    return {
        "from": psql.SQL("{} n0").format(psql.Identifier(tabela)) + psql.SQL("").join(joins),
        "chaves": {c: chaves[c] for c in NIVEIS_HIERARQUIA[tabela]},
        "nome": psql.SQL("n0.{}").format(psql.Identifier(a["nome"])),
        "competencia": psql.SQL("n0.dt_competencia") if a["competencia"] else None,
    }


def _lista_nomes(conn, est, tabela, competencia):
    """[{co_*..., nome}] de um nivel da hierarquia (grupo/subgrupo/forma)."""
    fonte = _fonte_nivel(est, tabela)
    if not fonte:
        return []
    filtro = psql.SQL("")
    params = []
    if competencia and fonte["competencia"] is not None:
        filtro = psql.SQL(" WHERE trim({}::text) = %s").format(fonte["competencia"])
        params.append(competencia)
    chaves = list(fonte["chaves"])
    colunas = psql.SQL(", ").join(
        psql.SQL("trim({}::text) AS {}").format(expr, psql.Identifier(c)) for c, expr in fonte["chaves"].items())
    ordem = psql.SQL(", ").join(psql.Identifier(c) for c in chaves)
    consulta = psql.SQL("SELECT DISTINCT {}, {} AS nome FROM {}{} ORDER BY {}").format(
        colunas, fonte["nome"], fonte["from"], filtro, ordem)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(consulta, params)
        return [{**{c: _texto(r[c]) for c in chaves}, "nome": _texto(r["nome"])} for r in cur.fetchall()]


def filtros(competencia=None):
    """Competencias disponiveis e listas de grupo/subgrupo/forma de organizacao."""
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        competencias = _competencias(conn, est)
        comp = _competencia_valida(competencias, competencia)
        return {
            "schema": est["schema"],
            "competencias": [{"valor": c, "rotulo": _rotulo_competencia(c)} for c in competencias],
            "competencia": comp,
            "grupos": _lista_nomes(conn, est, "tb_grupo", comp),
            "subgrupos": _lista_nomes(conn, est, "tb_sub_grupo", comp),
            "formas": _lista_nomes(conn, est, "tb_forma_organizacao", comp),
        }


def _condicoes_busca(est, termo, grupo, subgrupo, forma, competencia):
    cond, params = [], []
    if competencia and _tem(est, "tb_procedimento", "dt_competencia"):
        cond.append(psql.SQL("trim(p.dt_competencia::text) = %s"))
        params.append(competencia)
    for valor, inicio in ((grupo, 1), (subgrupo, 3), (forma, 5)):
        if valor:
            cond.append(psql.SQL("substr(trim(p.co_procedimento::text), %s, 2) = %s"))
            params += [inicio, valor]
    termo = (termo or "").strip()
    digitos = re.sub(r"[\s.\-]", "", termo)
    if digitos.isdigit():
        cond.append(psql.SQL("trim(p.co_procedimento::text) LIKE %s"))
        params.append(digitos + "%")
    elif termo:
        for palavra in sem_acento(termo).upper().split():
            palavra = re.sub(r"([\\%_])", r"\\\1", palavra)
            cond.append(psql.SQL("upper(translate(p.no_procedimento::text, %s, %s)) LIKE %s"))
            params += [_ACENTOS_SQL[0], _ACENTOS_SQL[1], f"%{palavra}%"]
    where = (psql.SQL(" WHERE ") + psql.SQL(" AND ").join(cond)) if cond else psql.SQL("")
    return where, params


def buscar(termo="", grupo="", subgrupo="", forma="", competencia=None, pagina=1):
    """Procedimentos (codigo, nome, complexidade e valores) com paginacao."""
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        comp = _competencia_valida(_competencias(conn, est), competencia)
        where, params = _condicoes_busca(est, termo, grupo, subgrupo, forma, comp)
        colunas = [c for c in ("tp_complexidade", "vl_sh", "vl_sa", "vl_sp") if _tem(est, "tb_procedimento", c)]
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(psql.SQL("SELECT COUNT(*) AS total FROM tb_procedimento p") + where, params)
            total = cur.fetchone()["total"]
            total_paginas = max(1, -(-total // POR_PAGINA))
            pagina = max(1, min(int(pagina or 1), total_paginas))
            cur.execute(
                psql.SQL("SELECT p.co_procedimento, p.no_procedimento{} FROM tb_procedimento p").format(
                    psql.SQL("").join(psql.SQL(", p.{}").format(psql.Identifier(c)) for c in colunas))
                + where + psql.SQL(" ORDER BY p.co_procedimento LIMIT %s OFFSET %s"),
                params + [POR_PAGINA, (pagina - 1) * POR_PAGINA])
            linhas = cur.fetchall()
    itens = []
    for r in linhas:
        valores = {c: _valor_reais(r.get(c), est["tipos"].get(("tb_procedimento", c)))
                   for c in ("vl_sh", "vl_sa", "vl_sp")}
        complexidade = _texto(r.get("tp_complexidade"))
        itens.append({
            "codigo": _texto(r["co_procedimento"]), "codigo_formatado": formatar_codigo(r["co_procedimento"]),
            "nome": _texto(r["no_procedimento"]),
            "complexidade": COMPLEXIDADE.get(complexidade or "", complexidade),
            "valor_sa": _moeda(valores["vl_sa"]),
            "total_hospitalar": _moeda(_soma(valores["vl_sh"], valores["vl_sp"])),
        })
    return {"itens": itens, "total": total, "pagina": pagina, "total_paginas": total_paginas,
            "competencia": comp}


def procedimento(codigo, competencia=None):
    """{codigo, nome, competencia} do procedimento na competencia (se ela nao
    estiver carregada, na mais recente), ou None se nao existir. Usado ao
    incluir um procedimento num prontuario (Contas Medicas)."""
    codigo = re.sub(r"\D", "", codigo or "")
    if len(codigo) != 10:
        return None
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        comp = _competencia_valida(_competencias(conn, est), competencia)
        cond = [psql.SQL("trim(co_procedimento::text) = %s")]
        params = [codigo]
        if comp:
            cond.append(psql.SQL("trim(dt_competencia::text) = %s"))
            params.append(comp)
        linha = _uma_linha(conn, psql.SQL("SELECT no_procedimento FROM tb_procedimento WHERE {} LIMIT 1").format(
            psql.SQL(" AND ").join(cond)), params)
    if not linha:
        return None
    return {"codigo": codigo, "nome": _texto(linha["no_procedimento"]), "competencia": comp}


def _numero_por_procedimento(pedidos, coluna):
    """{(codigo, competencia): valor inteiro da coluna de tb_procedimento} para
    cada (codigo, competencia AAAAMM) pedido; competencia nao carregada = a
    mais recente. Fica de fora o procedimento que nao existir ou sem valor;
    {} se a coluna nao existir no banco de procedimentos."""
    pedidos = {(re.sub(r"\D", "", c or ""), comp) for c, comp in pedidos}
    pedidos = {(c, comp) for c, comp in pedidos if len(c) == 10}
    if not pedidos:
        return {}
    resultado = {}
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        if not _tem(est, "tb_procedimento", coluna):
            return {}
        competencias = _competencias(conn, est)
        for codigo, competencia in sorted(pedidos, key=lambda p: (p[0], p[1] or "")):
            comp = _competencia_valida(competencias, competencia)
            cond, params = [psql.SQL("trim(co_procedimento::text) = %s")], [codigo]
            if comp:
                cond.append(psql.SQL("trim(dt_competencia::text) = %s"))
                params.append(comp)
            linha = _uma_linha(conn, psql.SQL("SELECT {} AS valor FROM tb_procedimento WHERE {} LIMIT 1").format(
                psql.Identifier(coluna), psql.SQL(" AND ").join(cond)), params)
            try:
                valor = int(Decimal(str(linha["valor"]).strip())) if linha and \
                    linha["valor"] is not None and str(linha["valor"]).strip() else None
            except (InvalidOperation, ValueError):
                valor = None
            if valor is not None:
                resultado[(codigo, competencia)] = valor
    return resultado


def medias_permanencia(pedidos):
    """Media de permanencia em dias (qt_dias_permanencia) por (codigo,
    competencia). Usado na Permanencia Maior (diarias de internacao da AIH)."""
    return _numero_por_procedimento(pedidos, "qt_dias_permanencia")


def quantidades_maximas(pedidos):
    """Quantidade Maxima (qt_maxima_execucao) por (codigo, competencia). Usado
    no alerta do Resumo de Exames (Analisar, Contas Medicas)."""
    return _numero_por_procedimento(pedidos, "qt_maxima_execucao")


def normalizar_cid(cid):
    """CID so com letras e numeros, em maiusculas ("i20.0" -> "I200")."""
    return re.sub(r"[^0-9A-Z]", "", str(cid or "").upper())


def cid_compativel(cid, permitidos):
    """True se o CID esta entre os permitidos (codigos ja normalizados). Vale
    tambem categoria x subcategoria: "I20" na lista aceita "I200" e vice-versa."""
    c = normalizar_cid(cid)
    return bool(c) and any(c == p or c.startswith(p) or p.startswith(c) for p in permitidos if p)


def cids_permitidos(pedidos):
    """{(codigo, competencia): {CIDs permitidos, normalizados}} da relacao
    rl_procedimento_cid, para cada (codigo, competencia AAAAMM) pedido
    (competencia nao carregada = a mais recente). Fica de fora o
    procedimento sem CID na relacao (sem restricao) e tudo, se a relacao nao
    existir. Usado no alerta do CID da AIH (Analisar, Contas Medicas)."""
    pedidos = {(re.sub(r"\D", "", c or ""), comp) for c, comp in pedidos}
    pedidos = {(c, comp) for c, comp in pedidos if len(c) == 10}
    if not pedidos:
        return {}
    resultado = {}
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        if "rl_procedimento_cid" not in est["relacoes"]:
            return {}
        competencias = _competencias(conn, est)
        for codigo, competencia in sorted(pedidos, key=lambda p: (p[0], p[1] or "")):
            # Sem o limite de linhas da tela: a lista inteira (ha procedimentos com milhares de CIDs).
            s = _secao(conn, est, "rl_procedimento_cid", codigo, _competencia_valida(competencias, competencia),
                       limite=1_000_000)
            coluna = next((c["chave"] for c in s["colunas"] if c["chave"].startswith(("co_cid", "sq_cid"))), None) if s else None
            cids = {normalizar_cid(linha[coluna]) for linha in s["linhas"] if linha.get(coluna)} if coluna else set()
            if cids:
                resultado[(codigo, competencia)] = cids
    return resultado


def cbos_permitidos(codigo, competencia=None):
    """CBOs (ocupacoes, 6 caracteres em maiusculas) da relacao
    rl_procedimento_ocupacao do procedimento na competencia AAAAMM (nao
    carregada = a mais recente). None = sem restricao: o procedimento nao
    tem CBO na relacao ou a relacao nao existe no banco de procedimentos.
    Usado na busca de profissional de Incluir Procedimento (Contas Medicas)."""
    codigo = re.sub(r"\D", "", codigo or "")
    if len(codigo) != 10:
        return None
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        if "rl_procedimento_ocupacao" not in est["relacoes"]:
            return None
        s = _secao(conn, est, "rl_procedimento_ocupacao", codigo,
                   _competencia_valida(_competencias(conn, est), competencia), limite=1_000_000)
    coluna = next((c["chave"] for c in s["colunas"]
                   if c["chave"].startswith(("co_ocupacao", "sq_ocupacao", "co_cbo"))), None) if s else None
    cbos = {re.sub(r"[^0-9A-Z]", "", str(linha[coluna]).upper())
            for linha in s["linhas"] if linha.get(coluna)} if coluna else set()
    return cbos or None


TABELAS_OCUPACAO = ("tb_ocupacao", "tb_cbo", "tb_cbo_ocupacao")


def _tabela_ocupacao(est):
    """(tabela, codigo, nome, tem competencia) da tabela de CBOs (tb_ocupacao
    da Tabela Unificada; tb_cbo/tb_cbo_ocupacao em outros layouts), ou None
    se nao houver uma no banco de procedimentos."""
    for tabela in TABELAS_OCUPACAO:
        colunas = est["tabelas"].get(tabela)
        if not colunas:
            continue
        codigo = next((c for c in ("co_ocupacao", "co_cbo", "co_cbo_ocupacao") if c in colunas), None) or \
            next((c for c in colunas if c.startswith("co_")), None)
        nome = next((c for c in ("no_ocupacao", "no_cbo", "no_cbo_ocupacao") if c in colunas), None) or \
            (est["apoio"].get(tabela) or {}).get("nome") or \
            next((c for c in colunas if c.startswith(("no_", "ds_"))), None)
        if codigo and nome:
            return tabela, codigo, nome, "dt_competencia" in colunas
    return None


def _consultar_ocupacoes(condicao, params, limite):
    """[{codigo, nome}] da tabela de CBOs (nome da competencia mais recente)."""
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        achada = _tabela_ocupacao(est)
        if not achada:
            print(f'[aviso] SIGTAP sem tabela de CBOs ({", ".join(TABELAS_OCUPACAO)}) no schema "{est["schema"]}"')
            return []
        tabela, codigo, nome, tem_comp = achada
        ordem = psql.SQL(", dt_competencia DESC") if tem_comp else psql.SQL("")
        consulta = psql.SQL(
            "SELECT * FROM (SELECT DISTINCT ON (upper(trim({c}::text))) upper(trim({c}::text)) AS codigo, "
            "trim({n}::text) AS nome FROM {t} WHERE {cond} ORDER BY upper(trim({c}::text)){ordem}) x "
            "ORDER BY codigo LIMIT %s").format(
            c=psql.Identifier(codigo), n=psql.Identifier(nome), ordem=ordem, t=psql.Identifier(tabela),
            cond=psql.SQL(condicao).format(c=psql.Identifier(codigo), n=psql.Identifier(nome)))
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(consulta, list(params) + [limite])
            return [{"codigo": r["codigo"], "nome": _texto(r["nome"]) or ""} for r in cur.fetchall()]


def nomes_ocupacoes(codigos):
    """{CBO: nome} da tb_ocupacao para os CBOs pedidos (os que nao
    existirem ficam de fora; {} se a tabela nao existir)."""
    codigos = sorted({re.sub(r"[^0-9A-Z]", "", str(c or "").upper()) for c in codigos} - {""})
    if not codigos:
        return {}
    return {r["codigo"]: r["nome"] for r in _consultar_ocupacoes(
        "upper(trim({c}::text)) = ANY(%s)", (codigos,), len(codigos))}


def buscar_ocupacoes(termo, limite=20):
    """Ate 'limite' CBOs da tb_ocupacao pelo inicio do codigo ou por parte
    do nome (sem acento). Usado ao incluir CBO na tela Profissionais."""
    termo = (termo or "").strip()
    if len(termo) < 2:
        return []
    codigo = re.sub(r"[^0-9A-Za-z]", "", termo).upper()
    palavras = sem_acento(termo).split()
    cond = ["translate({n}::text, %s, %s) ILIKE %s"] * len(palavras)
    params = [p for palavra in palavras for p in (*_ACENTOS_SQL, f"%{palavra}%")]
    condicao = "(" + " AND ".join(cond) + ")"
    if codigo:
        condicao = "(upper(trim({c}::text)) LIKE %s OR " + condicao + ")"
        params = [f"{codigo}%"] + params
    return _consultar_ocupacoes(condicao, params, limite)


def detalhe(codigo, competencia=None):
    """Tudo da Tabela Unificada sobre um procedimento: atributos, valores,
    descricao, grupo/subgrupo/forma e as secoes das tabelas rl_procedimento_*.
    None se o procedimento nao existir na competencia."""
    codigo = re.sub(r"\D", "", codigo or "")
    with db.conexao_procedimentos() as conn:
        est = estrutura(conn)
        comp = _competencia_valida(_competencias(conn, est), competencia)
        colunas_proc = est["tabelas"]["tb_procedimento"]
        ligacoes = _ligacoes(est, "tb_procedimento", "p", colunas_proc)
        cond = [psql.SQL("trim(p.co_procedimento::text) = %s")]
        params = [codigo]
        if comp:
            cond.append(psql.SQL("trim(p.dt_competencia::text) = %s"))
            params.append(comp)
        consulta = psql.SQL("SELECT p.*{} FROM tb_procedimento p {} WHERE {} LIMIT 1").format(
            psql.SQL("").join(psql.SQL(", ") + l[1] for l in ligacoes),
            psql.SQL(" ").join(l[0] for l in ligacoes), psql.SQL(" AND ").join(cond))
        p = _uma_linha(conn, consulta, params)
        if not p:
            return None

        tipos = est["tipos"]
        valores = {c: _valor_reais(p.get(c), tipos.get(("tb_procedimento", c))) for c in ("vl_sh", "vl_sa", "vl_sp")}
        nomes_ligados = {l[3]: p.get(l[2]) for l in ligacoes}
        codigos_ligados = {l[3]: p.get(l[4]) for l in ligacoes if len(l) > 4}
        atributos = []

        def add(rotulo, valor):
            if valor not in (None, ""):
                atributos.append({"rotulo": rotulo, "valor": valor})

        for rotulo, valor in _hierarquia(conn, est, codigo, comp):
            add(rotulo, valor)
        complexidade = _texto(p.get("tp_complexidade"))
        sexo = _texto(p.get("tp_sexo"))
        add("Complexidade", COMPLEXIDADE.get(complexidade or "", complexidade))
        add("Sexo", SEXO.get(sexo or "", sexo))
        add("Idade Mínima", _idade(p.get("vl_idade_minima")))
        add("Idade Máxima", _idade(p.get("vl_idade_maxima"), em_anos=True))
        add("Quantidade Máxima", _quantidade(p.get("qt_maxima_execucao")))
        add("Média de Permanência (dias)", _quantidade(p.get("qt_dias_permanencia")))
        add("Tempo de Permanência", _quantidade(p.get("qt_tempo_permanencia")))
        add("Pontos", _quantidade(p.get("qt_pontos")))
        conhecidas = {"co_procedimento", "no_procedimento", "dt_competencia", "tp_complexidade", "tp_sexo",
                      "vl_idade_minima", "vl_idade_maxima", "qt_maxima_execucao", "qt_dias_permanencia",
                      "qt_tempo_permanencia", "qt_pontos", "vl_sh", "vl_sa", "vl_sp",
                      # layout sq_*: chave interna, forma (ja na hierarquia) e descricao (abaixo)
                      "sq_procedimento", "sq_forma_organizacao", "ds_procedimento"}
        for c in colunas_proc:
            if c in conhecidas:
                continue
            valor = _texto(codigos_ligados[c] if c in codigos_ligados else p.get(c))
            nome = _texto(nomes_ligados.get(c))
            if nome:
                valor = f"{valor} - {nome}" if valor else nome
            add(rotulo_coluna(c), valor)

        descricao = None
        d = est["descricao"]
        if d:
            cond_d = [psql.SQL("trim(co_procedimento::text) = %s")]
            params_d = [codigo]
            if comp and d["competencia"]:
                cond_d.append(psql.SQL("trim(dt_competencia::text) = %s"))
                params_d.append(comp)
            linha = _uma_linha(conn, psql.SQL("SELECT {} AS ds FROM {} WHERE {} LIMIT 1").format(
                psql.Identifier(d["coluna"]), psql.Identifier(d["tabela"]), psql.SQL(" AND ").join(cond_d)), params_d)
            descricao = _texto(linha["ds"]) if linha else None
        if not descricao:
            descricao = _texto(p.get("ds_procedimento"))

        secoes = [_secao(conn, est, tabela, codigo, comp) for tabela in _ordenar_relacoes(est["relacoes"])]
        # Modalidade, instrumento de registro e atributos complementares
        # tambem nos atributos (nomes das linhas da relacao).
        # Atributos complementares vao numa categoria propria (lista).
        resumo, atributos_complementares = [], []
        for sufixo, rotulo in RESUMO_RELACOES:
            s = next((x for x in secoes if x and x["tabela"] == f"rl_procedimento_{sufixo}"), None)
            col_nome = next((c["chave"] for c in s["colunas"] if c["chave"].startswith("nome__")), None) if s else None
            nomes = [linha[col_nome] for linha in s["linhas"] if linha.get(col_nome)] if col_nome else []
            if sufixo == "detalhe":
                atributos_complementares = nomes
            elif nomes:
                resumo.append({"rotulo": rotulo, "valor": ", ".join(nomes)})
        n_hierarquia = sum(1 for a in atributos if a["rotulo"] in ("Grupo", "Sub-grupo", "Forma de Organização"))
        atributos[n_hierarquia:n_hierarquia] = resumo
    return {
        "codigo": codigo, "codigo_formatado": formatar_codigo(codigo), "nome": _texto(p["no_procedimento"]),
        "competencia": comp, "competencia_rotulo": _rotulo_competencia(comp) if comp else None,
        "atributos": atributos, "atributos_complementares": atributos_complementares, "descricao": descricao,
        "valores": [
            {"rotulo": "Serviço Ambulatorial (SA)", "valor": _moeda(valores["vl_sa"])},
            {"rotulo": "Total Ambulatorial", "valor": _moeda(valores["vl_sa"])},
            {"rotulo": "Serviço Hospitalar (SH)", "valor": _moeda(valores["vl_sh"])},
            {"rotulo": "Serviço Profissional (SP)", "valor": _moeda(valores["vl_sp"])},
            {"rotulo": "Total Hospitalar", "valor": _moeda(_soma(valores["vl_sh"], valores["vl_sp"]))},
        ] if any(v is not None for v in valores.values()) else [],
        "secoes": [s for s in secoes if s],
    }


def _hierarquia(conn, est, codigo, comp):
    """Grupo, Sub-grupo e Forma de Organizacao (pelos digitos do codigo;
    sub-grupo e forma ligados ao nivel de cima - ver _fonte_nivel)."""
    if len(codigo) < 6:
        return []
    digitos = {"co_grupo": codigo[0:2], "co_sub_grupo": codigo[2:4], "co_forma_organizacao": codigo[4:6]}
    niveis = (("Grupo", "tb_grupo"), ("Sub-grupo", "tb_sub_grupo"), ("Forma de Organização", "tb_forma_organizacao"))
    resultado = []
    for rotulo, tabela in niveis:
        fonte = _fonte_nivel(est, tabela)
        if not fonte:
            continue
        chaves = {c: digitos[c] for c in fonte["chaves"]}
        cond = [psql.SQL("trim({}::text) = %s").format(expr) for expr in fonte["chaves"].values()]
        params = list(chaves.values())
        if comp and fonte["competencia"] is not None:
            cond.append(psql.SQL("trim({}::text) = %s").format(fonte["competencia"]))
            params.append(comp)
        linha = _uma_linha(conn, psql.SQL("SELECT {} AS nome FROM {} WHERE {} LIMIT 1").format(
            fonte["nome"], fonte["from"], psql.SQL(" AND ").join(cond)), params)
        codigo_nivel = list(chaves.values())[-1]
        resultado.append((rotulo, f"{codigo_nivel} - {_texto(linha['nome'])}" if linha else codigo_nivel))
    return resultado


def _ordenar_relacoes(relacoes):
    def chave(tabela):
        sufixo = tabela[len("rl_procedimento_"):]
        return (ORDEM_SECOES.index(sufixo) if sufixo in ORDEM_SECOES else len(ORDEM_SECOES), tabela)
    return sorted(relacoes, key=chave)


def _secao(conn, est, tabela, codigo, comp, limite=LIMITE_LINHAS_SECAO):
    """Linhas de uma rl_procedimento_* do procedimento, com o nome de cada
    chave ligada (co_X -> tb_* pelo mesmo nome). None se nao houver linhas."""
    colunas = est["relacoes"][tabela]
    chave = est["chave_relacao"][tabela]
    ligacoes = _ligacoes(est, tabela, "r", colunas, excluir=(chave,))
    if chave.startswith("sq_"):
        # Layout sq_*: liga pelo sq_procedimento do codigo pedido.
        cond = [psql.SQL("r.{} IN (SELECT sq_procedimento FROM tb_procedimento "
                         "WHERE trim(co_procedimento::text) = %s)").format(psql.Identifier(chave))]
    else:
        cond = [psql.SQL("trim(r.{}::text) = %s").format(psql.Identifier(chave))]
    params = [codigo]
    if comp and "dt_competencia" in colunas:
        cond.append(psql.SQL("trim(r.dt_competencia::text) = %s"))
        params.append(comp)
    visiveis = [c for c in colunas if c not in (chave, "dt_competencia")]
    lista = (psql.SQL(", ").join(psql.SQL("r.{}").format(psql.Identifier(c)) for c in visiveis)
             if visiveis else psql.SQL("1"))
    consulta = psql.SQL("SELECT {}{} FROM {} r {} WHERE {} ORDER BY {} LIMIT %s").format(
        lista, psql.SQL("").join(psql.SQL(", ") + l[1] for l in ligacoes),
        psql.Identifier(tabela), psql.SQL(" ").join(l[0] for l in ligacoes),
        psql.SQL(" AND ").join(cond), lista)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(consulta, params + [limite + 1])
        linhas = cur.fetchall()
    if not linhas:
        return None
    # Colunas exibidas: cada chave seguida do nome ligado a ela.
    nomes_por_chave = {}
    for lig in ligacoes:
        nomes_por_chave.setdefault(lig[3], []).append(lig[2])
    # Coluna sq_*: exibe o codigo da tabela ligada no lugar do numero interno.
    codigo_do_sq = {lig[3]: lig[4] for lig in ligacoes if len(lig) > 4}
    exibir = []
    for c in visiveis:
        exibir.append({"chave": c, "rotulo": rotulo_coluna(c)})
        for nome_alias in nomes_por_chave.get(c, []):
            exibir.append({"chave": nome_alias, "rotulo": f"Nome ({rotulo_coluna(c)})"})
    sufixo = tabela[len("rl_procedimento_"):]
    return {
        "tabela": tabela, "titulo": TITULOS_SECOES.get(sufixo) or humanizar("x_" + sufixo),
        "colunas": exibir,
        "linhas": [{e["chave"]: _formatar_celula(
                        e["chave"], r.get(codigo_do_sq.get(e["chave"], e["chave"]))) for e in exibir}
                   for r in linhas[:limite]],
        "truncado": len(linhas) > limite,
    }


def _formatar_celula(coluna, valor):
    texto = _texto(valor)
    if texto is None:
        return None
    if coluna.startswith(("co_procedimento", "sq_procedimento")):
        return formatar_codigo(texto)
    if coluna.startswith("st_"):
        return {"S": "Sim", "N": "Não"}.get(texto, texto)
    return texto
