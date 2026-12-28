"""
Compatibilidades entre procedimentos (aba Compatibilidades da consulta
SIGTAP: Cadastros > Procedimentos e a aba flutuante das demais telas).

Le, no schema configurado do banco do sistema hospitalar (isivitaedb_hm,
db.query_integra, so leitura), a tabela tb_procedimento_compativel no
layout com chaves sq_*:
  sq_procedimento_principal -> tb_procedimento (AIH Proc. Principal)
  sq_procedimento           -> tb_procedimento (procedimento compativel,
                               ex.: a OPM, AIH Proc. Especial)
  sq_registro_principal / sq_registro_compativel -> tb_registro
  tp_compatibilidade, qt_permitida
Nao ha competencia nem documento de publicacao nessas tabelas.
"""
import re

import db

POR_PAGINA = 30
# Tipos de compatibilidade (tp_compatibilidade). Codigo fora daqui aparece
# como "Tipo <codigo>".
TIPOS_COMPATIBILIDADE = {"1": "Compatível", "2": "Incompatível/Excludente", "3": "Concomitante"}
# Procedimentos casados pelo nome: acima disto, pede para refinar.
LIMITE_PROCEDIMENTOS_NOME = 200


def rotulo_tipo(codigo):
    codigo = str(codigo or "").strip()
    return TIPOS_COMPATIBILIDADE.get(codigo) or (f"Tipo {codigo}" if codigo else "")


def _procedimentos_do_termo(termo):
    """sq_procedimento dos procedimentos pelo codigo (com ou sem pontos) ou
    pelo nome (sem diferenciar maiusculas). [] se nada casar."""
    digitos = re.sub(r"\D", "", termo)
    so_codigo = digitos and not re.search(r"[^\d.\-\s]", termo)
    if so_codigo and len(digitos) == 10:
        linhas = db.query_integra(
            "SELECT sq_procedimento FROM tb_procedimento WHERE co_procedimento = %s", (digitos,)) or []
    elif so_codigo:
        linhas = db.query_integra(
            "SELECT sq_procedimento FROM tb_procedimento WHERE co_procedimento LIKE %s LIMIT %s",
            (digitos + "%", LIMITE_PROCEDIMENTOS_NOME + 1)) or []
    else:
        padrao = "%" + re.sub(r"([\\%_])", r"\\\1", termo) + "%"
        linhas = db.query_integra(
            "SELECT sq_procedimento FROM tb_procedimento WHERE no_procedimento ILIKE %s LIMIT %s",
            (padrao, LIMITE_PROCEDIMENTOS_NOME + 1)) or []
    return [l["sq_procedimento"] for l in linhas]


def buscar(termo, tipo="", pagina=1):
    """Compatibilidades em que o procedimento (codigo ou nome) aparece como
    principal ou como compativel. Devolve {"itens", "total", "pagina",
    "paginas", "aviso"}; termo curto ou sem procedimento: lista vazia e aviso."""
    termo = (termo or "").strip()
    vazio = {"itens": [], "total": 0, "pagina": 1, "paginas": 1, "aviso": ""}
    if len(re.sub(r"\W", "", termo)) < 3:
        return {**vazio, "aviso": "Digite o código ou ao menos 3 letras do nome do procedimento."}
    sqs = _procedimentos_do_termo(termo)
    if not sqs:
        return {**vazio, "aviso": "Nenhum procedimento encontrado com esse código ou nome."}
    if len(sqs) > LIMITE_PROCEDIMENTOS_NOME:
        return {**vazio, "aviso": "Muitos procedimentos com esse nome. Refine a busca ou use o código."}
    filtro_tipo = ""
    params = [sqs, sqs]
    if tipo:
        filtro_tipo = " AND TRIM(c.tp_compatibilidade) = %s"
        params.append(str(tipo).strip())
    total = db.query_integra(
        f"""SELECT COUNT(*) AS n FROM tb_procedimento_compativel c
            WHERE (c.sq_procedimento = ANY(%s) OR c.sq_procedimento_principal = ANY(%s)){filtro_tipo}""",
        params, fetchone=True)["n"]
    paginas = max(1, -(-total // POR_PAGINA))
    pagina = min(max(1, pagina), paginas)
    linhas = db.query_integra(
        f"""SELECT c.sq_procedimento_compativel AS id,
                   pp.co_procedimento AS principal_codigo, pp.no_procedimento AS principal_nome,
                   rp.co_registro AS principal_registro_codigo, rp.no_registro AS principal_registro,
                   pc.co_procedimento AS compativel_codigo, pc.no_procedimento AS compativel_nome,
                   rc.co_registro AS compativel_registro_codigo, rc.no_registro AS compativel_registro,
                   TRIM(c.tp_compatibilidade) AS tipo, c.qt_permitida AS quantidade
            FROM tb_procedimento_compativel c
            LEFT JOIN tb_procedimento pp ON pp.sq_procedimento = c.sq_procedimento_principal
            LEFT JOIN tb_procedimento pc ON pc.sq_procedimento = c.sq_procedimento
            LEFT JOIN tb_registro rp ON rp.sq_registro = c.sq_registro_principal
            LEFT JOIN tb_registro rc ON rc.sq_registro = c.sq_registro_compativel
            WHERE (c.sq_procedimento = ANY(%s) OR c.sq_procedimento_principal = ANY(%s)){filtro_tipo}
            ORDER BY pc.co_procedimento, pp.co_procedimento, c.sq_procedimento_compativel
            LIMIT %s OFFSET %s""",
        params + [POR_PAGINA, (pagina - 1) * POR_PAGINA]) or []
    texto = lambda v: (v or "").strip()  # noqa: E731
    itens = [{**l, "tipo_rotulo": rotulo_tipo(l["tipo"]),
              "principal_registro": texto(l["principal_registro"]), "compativel_registro": texto(l["compativel_registro"]),
              "principal_nome": texto(l["principal_nome"]), "compativel_nome": texto(l["compativel_nome"])}
             for l in linhas]
    return {"itens": itens, "total": total, "pagina": pagina, "paginas": paginas, "aviso": ""}
