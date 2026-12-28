"""Itens de faturamento abaixo das OPMS em Analisar (Contas Medicas).

Dois tipos de grupo, por AIH (bloco da analise):

- contador (Hemocomponentes, Cateter): uma quantidade por codigo, comeca em
  0 e e editada na tela (tabela prontuario_competencia_item_quantidade).
  EXAMES PRE-TRANSFUSIONAIS I nao e editavel: e a soma de concentrado de
  hemacias + plasma fresco + crioprecipitado + concentrado de plaquetas.
- datado (Estomaterapia, Hemodialise): cada inclusao tem data e quantidade
  (tabela prontuario_item_datado); a data define a AIH, como nas OPMS.

Nos relatorios so saem os itens com quantidade maior que 0.
"""

import sigtap

PRE_TRANSFUSIONAIS_I = "0212010026"
SOMA_PRE_TRANSFUSIONAIS_I = ("0306020068", "0306020106", "0306020084", "0306020076")

# (chave, titulo, [(codigo, nome)]) na ordem da tela.
GRUPOS_CONTADOR = (
    ("hemocomponentes", "Hemocomponentes", (
        ("0306020068", "Concentrado de hemácias"),
        ("0212010034", "EXAMES PRE-TRANSFUSIONAIS II"),
        ("0306020106", "TRANSFUSAO DE PLASMA FRESCO"),
        ("0306020084", "TRANSFUSAO DE CRIOPRECIPITADO"),
        ("0306020076", "CONCENTRADO DE PLAQUETAS"),
        (PRE_TRANSFUSIONAIS_I, "EXAMES PRE-TRANSFUSIONAIS I"),
    )),
    ("cateter", "Cateter", (
        ("0702050075", "cateter de termodiluição (SWAN-GANZ)"),
        ("0702050067", "cateter de termodiluição (AWA)"),
    )),
)

# Codigos que a tela pode gravar (o calculado fica de fora).
CODIGOS_EDITAVEIS = frozenset(
    codigo for _, _, itens in GRUPOS_CONTADOR for codigo, _ in itens if codigo != PRE_TRANSFUSIONAIS_I)

# chave: (titulo, nome do item, codigo, rotulo da data)
GRUPOS_DATADOS = {
    "estomaterapia": ("Estomaterapia", "Curativo Grau II", "0401010015", "Data Utilização"),
    "hemodialise": ("Hemodiálise", "Hemodiálise", "0305010131", "Data Realização"),
}

QUANTIDADE_MAXIMA = 999


def contadores_do_bloco(salvos):
    """Grupos de contador de uma AIH com as quantidades salvas ({codigo:
    quantidade}; o que nao foi salvo vale 0) e o pre-transfusional I somado.
    [{chave, titulo, itens: [{codigo, codigo_formatado, nome, quantidade,
    calculado}]}]."""
    salvos = salvos or {}
    soma = sum(int(salvos.get(c) or 0) for c in SOMA_PRE_TRANSFUSIONAIS_I)
    grupos = []
    for chave, titulo, itens in GRUPOS_CONTADOR:
        linhas = []
        for codigo, nome in itens:
            calculado = codigo == PRE_TRANSFUSIONAIS_I
            linhas.append({
                "codigo": codigo, "codigo_formatado": sigtap.formatar_codigo(codigo), "nome": nome,
                "quantidade": soma if calculado else int(salvos.get(codigo) or 0),
                "calculado": calculado,
            })
        grupos.append({"chave": chave, "titulo": titulo, "itens": linhas})
    return grupos


def datados_do_bloco(linhas):
    """Grupos datados de uma AIH com as inclusoes do periodo dela, pela data.
    [{chave, titulo, nome, codigo, codigo_formatado, rotulo_data, itens,
    total}]."""
    grupos = []
    for chave, (titulo, nome, codigo, rotulo_data) in GRUPOS_DATADOS.items():
        itens = sorted((l for l in linhas or () if l["grupo"] == chave), key=lambda l: (l["data"], l["id"]))
        grupos.append({
            "chave": chave, "titulo": titulo, "nome": nome, "codigo": codigo,
            "codigo_formatado": sigtap.formatar_codigo(codigo), "rotulo_data": rotulo_data,
            "itens": itens, "total": sum(int(l["quantidade"] or 0) for l in itens),
        })
    return grupos
