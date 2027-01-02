"""
Sistema de Fluxo e Controle de Movimentacao de Prontuarios Fisicos
-------------------------------------------------------------------
Hospital - Setor de Organizacao de Prontuarios (SOP) -> Contas Medicas

Fluxo padrao do prontuario:
    unidade -> sop -> contas_medicas -> pronto_faturamento -> (auditoria / conferencia_nota)
            -> digitacao -> finalizado

Um prontuario so pode ser marcado como "pronto_faturamento" se nao
houver pendencias abertas vinculadas a ele.

Execute com:
    export DATABASE_URL=postgresql://user:pass@host:5432/banco
    export SECRET_KEY=uma-chave-grande
    flask --app app run --debug
"""
import calendar
import html
import json
import time
import os
import re
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, date, time as dtime, timedelta
from functools import wraps
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

# Cada ambiente tem seu proprio arquivo de configuracao (DATABASE_URL,
# INTEGRA_DATABASE_URL, etc.) para nao misturar producao e homologacao.
# AMBIENTE=homolog ja vem definido como variavel de ambiente real (pelo
# docker-compose, via env_file) antes deste load_dotenv rodar.
ARQUIVO_ENV = ".env.homolog" if os.environ.get("AMBIENTE", "").strip().lower() == "homolog" else ".env"
CAMINHO_ENV = os.path.join(os.path.dirname(os.path.abspath(__file__)), ARQUIVO_ENV)
# Servidor novo: o arquivo nao vem do git (tem segredos). Cria em branco;
# sem conexao configurada a app sobe no modo de configuracao, e a tela
# /configuracao grava nele a senha do admin e os dados do banco (cifrados).
try:
    os.close(os.open(CAMINHO_ENV, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    print(f"[info] {ARQUIVO_ENV} nao existia: criado em branco (configure em /configuracao).")
except FileExistsError:
    pass
load_dotenv(CAMINHO_ENV)

import psycopg2
import psycopg2.errors
import psycopg2.extras
from psycopg2 import sql as psql
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, jsonify, flash, g
)
from werkzeug.security import generate_password_hash, check_password_hash

import compatibilidades
import configuracao_inicial
import db
import hemocomponentes
import materiais
import seguranca
import sigtap
import validacao as v
from config import Config, ler_usuarios_integra
from crypto_utils import cifrar_campo, decifrar_campos

FLUXO_ORDEM = [
    "unidade",
    "sop",
    "contas_medicas",
    "pronto_faturamento",
    "auditoria",
    "conferencia_nota",
    "digitacao",
    "finalizado",
    "nac",
    "nao_faturado",
]

STATUS_LABEL = {
    "unidade": "Na Unidade",
    "sop": "SOP",
    "contas_medicas": "Contas Medicas",
    "pronto_faturamento": "Prontuario em Faturamento",
    "auditoria": "Auditoria",
    "conferencia_nota": "Conferencia de Nota",
    "digitacao": "Em Digitacao",
    "finalizado": "Finalizado",
    "nac": "NAC",
    "nao_faturado": "Nao Faturado",
}

# Altas (sistema hospitalar ISIVITA): isn_destino em t_destino -
# 1 = Residencia, 3 = Outro hospital, 4 = Obito.
ALTAS_DESTINOS_VALIDOS = (1, 3, 4)
ALTAS_DATA_INICIO = "2026-12-01"

# Valores aceitos nos campos de escolha (validados em toda gravacao).
PRIORIDADES = ("normal", "urgente")
CRITICIDADES = ("baixa", "media", "alta")

# Perfis de Contas Medicas (faturamento/auditoria) trabalham para o
# hospital inteiro, nao para uma unidade especifica: nunca sao restritos
# por unidade_ids em /api/prontuarios, mesmo que tenham unidades vinculadas.
PERFIS_SEM_RESTRICAO_UNIDADE = ("admin", "contas_medicas", "faturista", "auditor_c_med", "supervisor")

# Em "Prontuarios em Faturamento", cada faturista so ve os prontuarios que
# ele mesmo enviou para o faturamento - admin e supervisor veem todos.
PERFIS_SEM_RESTRICAO_FATURAMENTO = ("admin", "supervisor")
# Secoes de procedimentos na tela Analisar de Contas Medicas (e no
# relatorio/resumo da competencia), nesta ordem. "geral" e a secao
# "Procedimentos" de antes, onde ficam os itens antigos.
TIPOS_PROCEDIMENTO = (
    ("cirurgico", "Procedimento Cirúrgico"),
    ("clinico", "Procedimento Clínico"),
    ("geral", "Procedimentos"),
)
STATUS_PENDENCIA = ("aberta", "em_analise", "resolvida", "confirmada")
UFS = (
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
    "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO",
)


FUSO_HORARIO_HOSPITAL = ZoneInfo("America/Fortaleza")


def agora_local():
    """Hora atual no fuso do hospital, "naive" (sem tzinfo) para poder ser
    subtraida diretamente dos timestamps do Postgres (tambem naive, mas ja
    gravados nesse mesmo fuso). Sem isso, o relogio do container (que pode
    estar em UTC) fica ate 3h adiantado em relacao ao banco, inflando os
    cronometros de tempo decorrido."""
    return datetime.now(FUSO_HORARIO_HOSPITAL).replace(tzinfo=None)


def horas_uteis_decorridas(inicio, fim):
    """Horas corridas entre 'inicio' e 'fim', descontando sabados e domingos."""
    if fim <= inicio:
        return 0.0
    total = 0.0
    dia = inicio.date()
    while dia <= fim.date():
        inicio_dia = datetime.combine(dia, dtime.min)
        fim_dia = datetime.combine(dia, dtime.max)
        janela_inicio = max(inicio, inicio_dia)
        janela_fim = min(fim, fim_dia)
        if dia.weekday() < 5 and janela_fim > janela_inicio:  # 0-4 = segunda a sexta
            total += (janela_fim - janela_inicio).total_seconds() / 3600
        dia += timedelta(days=1)
    return total

# Unidades (isn_clinica em t_clinica) exibidas na pagina de Unidades.
UNIDADES_PERMITIDAS = (
    15, 17, 18, 20, 21, 22, 23, 24, 34, 35,
    36, 37, 38, 42, 44, 46, 50, 52, 53, 54,
)


def data_br(valor):
    """Data no padrao brasileiro: dd/mm/aa para datas e dd/mm/aa hh:mm para
    data e hora (filtro "data_br" dos templates)."""
    if valor in (None, ""):
        return "-"
    if isinstance(valor, str):
        texto_data = valor.strip()
        try:
            if "T" in texto_data or " " in texto_data:
                valor = datetime.fromisoformat(texto_data)
            else:
                valor = date.fromisoformat(texto_data)
        except ValueError:
            return texto_data
    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%y %H:%M")
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%y")
    return str(valor)


def profissional_br(nome, conselho=None, numero=None):
    """Nome do profissional com conselho entre parenteses (filtro
    "profissional_br" dos templates), igual ao formato usado no JS
    (profissionalComConselho)."""
    if not nome:
        return "-"
    registro = " ".join(str(v) for v in (conselho, numero) if v)
    return f"{nome} ({registro})" if registro else nome


MESES_PT = ("Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
            "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro")

def _como_data(valor):
    """Converte string ISO (data ou data+hora) para date/datetime; devolve
    o proprio valor se ja for um ou None se nao for possivel converter."""
    if isinstance(valor, str):
        texto = valor.strip()
        try:
            return datetime.fromisoformat(texto) if ("T" in texto or " " in texto) else date.fromisoformat(texto)
        except ValueError:
            return None
    return valor if isinstance(valor, (date, datetime)) else None


def chave_competencia(valor):
    """'AAAA-MM' a partir de uma data/datetime/string ISO, ou None se vazio
    ou nao reconhecido."""
    valor = _como_data(valor)
    return f"{valor.year:04d}-{valor.month:02d}" if valor else None


# Blocos da analise de Contas Medicas: um por AIH cadastrada (chave
# "AIH<id>"), "INTERNACAO" quando o prontuario nao tem AIH e "FORA" para o
# que cai fora do periodo de todas as AIH. As tabelas de ajustes salvos
# (prontuario_competencia_*) guardam essa chave na coluna "competencia".
CHAVE_BLOCO_VALIDA = re.compile(r"^(AIH[0-9]{1,9}|INTERNACAO|FORA)$")
ROTULO_BLOCO_INTERNACAO = "Internação"
ROTULO_BLOCO_FORA = "Fora do período das AIH"


def _so_data(valor):
    """date de uma data/datetime/string ISO (None se vazio ou invalido)."""
    valor = _como_data(valor)
    return valor.date() if isinstance(valor, datetime) else valor


def periodos_aih(aihs, fim_padrao):
    """AIHs (prontuario_aihs) em ordem de inicio, com o periodo efetivo:
    "inicio" = data de internacao da AIH e "fim" = data de alta da AIH ou,
    sem alta informada, fim_padrao (alta do prontuario ou hoje)."""
    periodos = []
    for a in sorted(aihs, key=lambda a: (a["data_internacao"], a["id"])):
        periodos.append({**a, "chave": f"AIH{a['id']}", "inicio": a["data_internacao"],
                         "fim": a["data_alta"] or fim_padrao})
    return periodos


def chave_bloco_da_data(periodos, valor):
    """Chave do bloco (AIH) cujo periodo contem a data (inclusive nas duas
    pontas; no dia em que uma AIH termina e a seguinte comeca, fica na que
    termina). Sem AIH: "INTERNACAO"; fora de todas: "FORA"."""
    if not periodos:
        return "INTERNACAO"
    dia = _so_data(valor)
    if dia is None:
        return "FORA"
    for p in periodos:
        if p["inicio"] <= dia <= p["fim"]:
            return p["chave"]
    return "FORA"


def dividir_leitos_por_aih(historico_leitos, periodos):
    """Conta os dias de internacao de cada registro de leito com a data
    inicial e a final, sem repetir dia: no dia de troca de leito o dia fica
    no leito novo; o dia da saida so conta se nenhum outro leito comeca nele
    (ex.: alta da internacao). Cada dia vai para o bloco da sua data
    (chave_bloco_da_data) e o leito e quebrado nesses blocos; cada segmento
    mostra o primeiro e o ultimo dia contados ("dat_alta" = None se o leito
    segue em aberto) e "dias_clinica" = quantidade de dias.
    Devolve {chave_bloco: [segmentos]}: o que fica antes da primeira AIH ou
    depois da ultima vai para "FORA"; dias no intervalo entre duas AIHs nao
    entram em nenhum bloco (o leito e cortado nas datas delas), a nao ser que
    o leito nao tenha nenhum dia em AIH (ai vai inteiro para "FORA"). Sem
    AIH, tudo em "INTERNACAO"."""
    if not historico_leitos:
        return {}
    hoje = date.today()
    faixas = [(_so_data(h.get("dat_internacao")), _so_data(h.get("dat_alta")) or hoje) for h in historico_leitos]
    primeiro_inicio = min(p["inicio"] for p in periodos) if periodos else None
    ultimo_fim = max(p["fim"] for p in periodos) if periodos else None
    resultado = {}
    for i, h in enumerate(historico_leitos):
        inicio, fim = faixas[i]
        if not inicio or fim < inicio:
            resultado.setdefault(chave_bloco_da_data(periodos, inicio), []).append(dict(h))
            continue
        dias = [inicio + timedelta(days=n) for n in range((fim - inicio).days)]
        # Dia da saida: conta aqui so se nao for o dia de entrada (ou de
        # permanencia) de outro leito.
        if not any(j != i and ini and ini <= fim < fim_j for j, (ini, fim_j) in enumerate(faixas)):
            dias.append(fim)
        if not dias:
            # Entrou e saiu no mesmo dia, ja contado no leito seguinte.
            segmento = {**h, "dias_clinica": 0}
            resultado.setdefault(chave_bloco_da_data(periodos, inicio), []).append(segmento)
            continue
        chaves = []
        for dia in dias:
            chave = chave_bloco_da_data(periodos, dia)
            if chave == "FORA" and periodos and primeiro_inicio <= dia <= ultimo_fim:
                chave = None  # intervalo entre duas AIHs
            chaves.append(chave)
        if all(c in (None, "FORA") for c in chaves):
            chaves = ["FORA"] * len(chaves)
        # Dias seguidos no mesmo bloco viram um segmento.
        n = 0
        while n < len(dias):
            fim_trecho = n
            while fim_trecho + 1 < len(dias) and chaves[fim_trecho + 1] == chaves[n]:
                fim_trecho += 1
            if chaves[n] is not None:
                ultimo = dias[fim_trecho]
                segmento = dict(h)
                segmento["dat_internacao"] = dias[n]
                segmento["dat_alta"] = None if (h.get("dat_alta") is None and ultimo == dias[-1]) else ultimo
                segmento["dias_clinica"] = fim_trecho - n + 1
                resultado.setdefault(chaves[n], []).append(segmento)
            n = fim_trecho + 1
    return resultado


def rotulo_bloco_aih(periodo):
    """"AIH 1234567890123 · 01/11/2026 a 15/11/2026" (sem alta: "em aberto")."""
    fim = data_br(periodo["data_alta"]) if periodo.get("data_alta") else "em aberto"
    return f"AIH {periodo['numero']} · {data_br(periodo['inicio'])} a {fim}"


def montar_blocos_aih(periodos, historico_leitos, **listas_por_campo):
    """Separa a analise por AIH. listas_por_campo: {secao: (linhas, campo_data)}
    (exames, prescricoes, evolucoes, procedimentos). Devolve os blocos em
    ordem (AIHs pela data de internacao, depois "FORA" se tiver algo), cada
    um com "chave", "competencia" (rotulo exibido), "aih" (None sem AIH),
    "historico_leitos" e as secoes. Sem AIH: um bloco so, "INTERNACAO"."""
    leitos = dividir_leitos_por_aih(historico_leitos, periodos)
    por_secao = {}
    for nome, (linhas, campo) in listas_por_campo.items():
        # campo pode ser uma tupla: vale a primeira data preenchida (ex.:
        # exames pela realizacao e, se ainda nao realizado, pela solicitacao).
        campos = campo if isinstance(campo, tuple) else (campo,)
        indice = {}
        for linha in linhas:
            data = next((linha.get(c) for c in campos if linha.get(c)), None)
            indice.setdefault(chave_bloco_da_data(periodos, data), []).append(linha)
        por_secao[nome] = indice

    def bloco(chave, rotulo, aih):
        b = {"chave": chave, "competencia": rotulo, "aih": aih, "historico_leitos": leitos.get(chave, [])}
        for nome in listas_por_campo:
            b[nome] = por_secao[nome].get(chave, [])
        return b

    if not periodos:
        return [bloco("INTERNACAO", ROTULO_BLOCO_INTERNACAO, None)]
    blocos = [bloco(p["chave"], rotulo_bloco_aih(p), p) for p in periodos]
    fora = bloco("FORA", ROTULO_BLOCO_FORA, None)
    if fora["historico_leitos"] or any(fora[nome] for nome in listas_por_campo):
        blocos.append(fora)
    return blocos


# Quebra por competencia: tipos de diaria (e a diaria de acompanhante),
# palavras-chave de prescricao e de evolucao e exames marcados com a caixa
# "Quebra por competência" nos cadastros saem, dentro de cada AIH, em uma
# linha por mes (competencia). O ajuste salvo de cada mes usa a chave
# "<bloco>@AAAA-MM" na coluna "competencia" das tabelas prontuario_competencia_*.
SEPARADOR_MES = "@"
MES_VALIDO = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")


def chave_mes(bloco, mes):
    """Chave do ajuste salvo de um mes dentro do bloco (ex.: AIH12@2026-10)."""
    return f"{bloco}{SEPARADOR_MES}{mes}"


def separar_chave_mes(chave):
    """"123@2026-10" -> ("123", "2026-10"); sem mes -> ("123", None). Mes
    em formato invalido -> ValueError."""
    texto = str(chave)
    if SEPARADOR_MES not in texto:
        return texto, None
    item, mes = texto.split(SEPARADOR_MES, 1)
    if not MES_VALIDO.match(mes):
        raise ValueError(f"competencia invalida: {mes}")
    return item, mes


def chave_do_ajuste(bloco, chave_item, rotulo):
    """(id, competencia gravada) de uma chave enviada pela analise: "id" (o
    bloco inteiro) ou "id@AAAA-MM" (o mes, quebra por competencia)."""
    try:
        item, mes = separar_chave_mes(chave_item)
    except ValueError:
        raise v.EntradaInvalida(f"{rotulo}: competencia invalida")
    return v.inteiro(item, rotulo, obrigatorio=True), (chave_mes(bloco, mes) if mes else bloco)


def rotulo_mes(mes):
    """"2026-10" -> "10/2026"."""
    ano, mm = mes.split("-")
    return f"{mm}/{ano}"


def competencia_br(valor):
    """Competencia (MM/AAAA) de uma data/datetime/string ISO; vazio: "-"."""
    mes = chave_competencia(valor)
    return rotulo_mes(mes) if mes else "-"


def info_mes(mes, inicio=None, fim=None):
    """Campos de uma linha quebrada por competencia: "mes" (AAAA-MM),
    "competencia_mes" (MM/AAAA) e o periodo do mes dentro do bloco
    ("mes_inicio"/"mes_fim": o mes inteiro cortado pelo inicio/fim do
    bloco). Sem mes: {}."""
    if not mes:
        return {}
    ano, mm = map(int, mes.split("-"))
    primeiro = date(ano, mm, 1)
    ultimo = date(ano, mm, calendar.monthrange(ano, mm)[1])
    return {"mes": mes, "competencia_mes": rotulo_mes(mes),
            "mes_inicio": max(primeiro, inicio) if inicio else primeiro,
            "mes_fim": min(ultimo, fim) if fim else ultimo}


def meses_do_periodo(inicio, fim):
    """["AAAA-MM", ...] de inicio ate fim (inclusive); sem inicio: []."""
    inicio, fim = _so_data(inicio), _so_data(fim)
    if not inicio:
        return []
    fim = fim or inicio
    meses, ano, mm = [], inicio.year, inicio.month
    while (ano, mm) <= (fim.year, fim.month):
        meses.append(f"{ano:04d}-{mm:02d}")
        ano, mm = (ano + 1, 1) if mm == 12 else (ano, mm + 1)
    return meses


def periodo_do_bloco(comp, prontuario):
    """(inicio, fim) do bloco da analise: o da AIH; sem AIH, a internacao do
    paciente; fora do periodo das AIH: (None, None)."""
    if comp.get("aih"):
        return comp["aih"]["inicio"], comp["aih"]["fim"]
    if comp.get("chave") == "INTERNACAO":
        return limites_internacao_prontuario(prontuario or {})
    return None, None


def mes_da_linha(linha, campos):
    """AAAA-MM da primeira data preenchida entre os campos da linha."""
    return chave_competencia(next((linha.get(c) for c in campos if linha.get(c)), None))


def dividir_leitos_por_competencia(historico_leitos):
    """Quebra cada segmento de leito do bloco (ver dividir_leitos_por_aih:
    "dat_internacao" = primeiro dia contado e "dias_clinica" dias seguidos)
    em um segmento por competencia, repartindo exatamente os dias ja
    contados (a soma dos meses e igual ao total do bloco). Ex.: 29/10 com
    34 dias (29/10 a 01/12) -> 3 em outubro, 30 em novembro e 1 em
    dezembro. Cada segmento ganha "mes" (AAAA-MM)."""
    resultado = []
    for h in historico_leitos:
        inicio = _so_data(h.get("dat_internacao"))
        dias = int(h.get("dias_clinica") or 0)
        if not inicio or dias <= 0:
            resultado.append({**h, "mes": chave_competencia(inicio)})
            continue
        ultimo_dia = inicio + timedelta(days=dias - 1)
        atual = inicio
        while atual <= ultimo_dia:
            virada = date(atual.year + (atual.month == 12), atual.month % 12 + 1, 1)
            fim_seg = min(virada - timedelta(days=1), ultimo_dia)
            resultado.append({**h, "dat_internacao": atual,
                              "dat_alta": h.get("dat_alta") if fim_seg == ultimo_dia else fim_seg,
                              "dias_clinica": (fim_seg - atual).days + 1, "mes": chave_competencia(atual)})
            atual = virada
    return resultado


def itens_com_quebra_competencia():
    """Itens marcados com "Quebra por competência" nos cadastros, numa
    consulta so: {"tipo_diaria": {id}, "acompanhante": bool,
    "prescricao": {id}, "evolucao": {id}, "exame": {isn_exame}}."""
    linhas = db.query(
        """SELECT 'tipo_diaria' AS grupo, id::bigint AS chave FROM tipos_diaria_clinica WHERE quebra_competencia
           UNION ALL SELECT 'prescricao', id::bigint FROM palavras_chave_prescricao WHERE quebra_competencia
           UNION ALL SELECT 'evolucao', id::bigint FROM palavras_chave_evolucao WHERE quebra_competencia
           UNION ALL SELECT 'exame', isn_exame::bigint FROM exame_relatorio WHERE quebra_competencia
           UNION ALL SELECT 'acompanhante', 0 FROM diaria_acompanhante_config WHERE quebra_competencia""")
    quebra = {"tipo_diaria": set(), "prescricao": set(), "evolucao": set(), "exame": set(), "acompanhante": False}
    for l in linhas:
        if l["grupo"] == "acompanhante":
            quebra["acompanhante"] = True
        else:
            quebra[l["grupo"]].add(int(l["chave"]))
    return quebra


def quebrar_resumo_por_mes(resumo, itens, campos_data, resumir, quebra, salvos_mes, info, chave="palavra_chave_id"):
    """Resumo de Prescricao/Evolucao com as palavras-chave de "quebra" em uma
    linha por mes: as demais linhas ficam como estao; as quebradas sao
    recontadas mes a mes (resumir sobre os itens de cada mes) e ganham os
    campos de info(mes), com o ajuste salvo do mes (salvos_mes(mes): {id:
    quantidade}). Itens sem data ficam na linha sem mes."""
    if not quebra or not any(l[chave] in quebra for l in resumo):
        return resumo
    por_mes = {}
    for item in itens:
        por_mes.setdefault(mes_da_linha(item, campos_data), []).append(item)
    novas = [l for l in resumo if l[chave] not in quebra]
    for mes in sorted(por_mes, key=lambda m: m or ""):
        salvos = salvos_mes(mes) if mes else {}
        for linha in resumir(por_mes[mes]):
            if linha[chave] not in quebra:
                continue
            if mes and linha[chave] in salvos:
                linha["quantidade"] = salvos[linha[chave]]
            novas.append({**linha, **info(mes)})
    return novas


def primeiras_entradas_internacao(isns_internacao_leito):
    """{isn_internacao_leito: data do primeiro leito da internacao}. A data
    gravada no prontuario e a do ultimo leito; o tempo total de internacao
    conta desde o primeiro. Uma consulta em lote ao sistema hospitalar."""
    isns = sorted({int(i) for i in isns_internacao_leito if i})
    if not isns:
        return {}
    rows = db.query_integra(
        """SELECT ref.isn_internacao_leito, MIN(il.dat_internacao) AS primeira_entrada
           FROM t_internacao_leito ref
           JOIN t_internacao_leito il ON il.isn_internacao = ref.isn_internacao
           WHERE ref.isn_internacao_leito = ANY(%s)
           GROUP BY ref.isn_internacao_leito""",
        (isns,)
    )
    return {int(r["isn_internacao_leito"]): r["primeira_entrada"] for r in rows}


def anexar_internacao_total(linhas):
    """Preenche 'internacao_total_dias' (alta - primeiro leito) nos
    prontuarios. 0 = internacao de menos de um dia (etiqueta "24h").

    A data do primeiro leito fica gravada em prontuarios.internacao_inicio:
    o sistema hospitalar so e consultado (em lote) para os prontuarios que
    ainda nao a tem. Se a consulta falhar, usa a data de internacao do
    prontuario e tenta de novo numa proxima vez - nunca derruba a lista."""
    faltando = [r for r in linhas if r.get("integra_isn_internacao_leito") and not r.get("internacao_inicio")]
    if faltando:
        try:
            primeiras = primeiras_entradas_internacao(r["integra_isn_internacao_leito"] for r in faltando)
            gravar = []
            for r in faltando:
                inicio = primeiras.get(int(r["integra_isn_internacao_leito"]))
                if inicio:
                    r["internacao_inicio"] = inicio
                    gravar.append((inicio, r["id"]))
            if gravar:
                conn = db.get_conn()
                with conn.cursor() as cur:
                    psycopg2.extras.execute_batch(
                        cur, "UPDATE prontuarios SET internacao_inicio = %s WHERE id = %s", gravar)
                conn.commit()
        except psycopg2.Error as exc:
            db.descartar_transacao()
            print(f"[aviso] data do primeiro leito nao obtida: {exc}".strip())
    for r in linhas:
        entrada = r.get("internacao_inicio") or r.get("data_internacao")
        alta = r.get("data_alta")
        r["internacao_total_dias"] = (alta - entrada).days if (alta and entrada) else None
    return linhas


def isn_internacao_por_leito(isns_internacao_leito):
    """{isn_internacao_leito: isn_internacao}: resolve o numero real da
    internacao (t_internacao) a partir do leito gravado no prontuario
    (integra_isn_internacao_leito e o ID de UM segmento de leito/clinica,
    diferente do isn_internacao mostrado na busca de "Novo Prontuario" -
    nao usar um no lugar do outro). Consulta em lote."""
    isns = sorted({int(i) for i in isns_internacao_leito if i})
    if not isns:
        return {}
    rows = db.query_integra(
        "SELECT isn_internacao_leito, isn_internacao FROM t_internacao_leito WHERE isn_internacao_leito = ANY(%s)",
        (isns,)
    )
    return {int(r["isn_internacao_leito"]): r["isn_internacao"] for r in rows}


def anexar_isn_internacao(linhas):
    """Preenche 'isn_internacao' (numero real da internacao) nos prontuarios:
    o gravado em integra_isn_internacao quando a linha o tiver; senao resolve
    pelo leito (isn_internacao_por_leito) e grava nos prontuarios que vieram
    com a coluna vazia. Nunca derruba a lista: se a consulta ao sistema
    hospitalar falhar, o campo fica vazio."""
    faltando = [r for r in linhas
                if not r.get("integra_isn_internacao") and r.get("integra_isn_internacao_leito")]
    mapa = {}
    if faltando:
        try:
            mapa = isn_internacao_por_leito(r["integra_isn_internacao_leito"] for r in faltando)
        except psycopg2.Error as exc:
            db.descartar_transacao()
            print(f"[aviso] numero da internacao nao obtido: {exc}".strip())
    for r in linhas:
        if r.get("integra_isn_internacao"):
            r["isn_internacao"] = int(r["integra_isn_internacao"])
            continue
        isn = r.get("integra_isn_internacao_leito")
        r["isn_internacao"] = mapa.get(int(isn)) if isn else None
    gravar_isn_internacao({r["id"]: r["isn_internacao"] for r in faltando
                           if "integra_isn_internacao" in r and r.get("id") and r.get("isn_internacao")})
    return linhas


def clinicas_especiais_por_internacao(isns_internacao_leito):
    """{isn_internacao_leito: {"hemodinamica": bool, "centro_cirurgico": bool}}:
    se a internacao inteira (todos os leitos/clinicas, nao so o atual) teve
    alguma passagem pela Hemodinamica (isn_clinica = 48) ou pelo Centro
    Cirurgico (isn_clinica in (40, 57)). Consulta em lote."""
    isns = sorted({int(i) for i in isns_internacao_leito if i})
    if not isns:
        return {}
    rows = db.query_integra(
        """SELECT ref.isn_internacao_leito,
                  BOOL_OR(il.isn_clinica = 48) AS hemodinamica,
                  BOOL_OR(il.isn_clinica IN (40, 57)) AS centro_cirurgico
           FROM t_internacao_leito ref
           JOIN t_internacao_leito il ON il.isn_internacao = ref.isn_internacao
           WHERE ref.isn_internacao_leito = ANY(%s)
           GROUP BY ref.isn_internacao_leito""",
        (isns,)
    )
    return {int(r["isn_internacao_leito"]): r for r in rows}


def anexar_clinicas_especiais(linhas):
    """Preenche 'passou_hemodinamica' e 'passou_centro_cirurgico' (etiquetas
    HEMODINÂMICA/CENTRO CIRÚRGICO) nos prontuarios, a partir da internacao
    inteira referente ao leito gravado no prontuario. Nunca derruba a lista:
    se a consulta ao sistema hospitalar falhar, as etiquetas ficam ausentes."""
    try:
        mapa = clinicas_especiais_por_internacao(
            r["integra_isn_internacao_leito"] for r in linhas if r.get("integra_isn_internacao_leito")
        )
    except psycopg2.Error as exc:
        db.descartar_transacao()
        print(f"[aviso] clinicas especiais nao obtidas: {exc}".strip())
        mapa = {}
    for r in linhas:
        isn = r.get("integra_isn_internacao_leito")
        info = mapa.get(int(isn)) if isn else None
        r["passou_hemodinamica"] = bool(info["hemodinamica"]) if info else False
        r["passou_centro_cirurgico"] = bool(info["centro_cirurgico"]) if info else False
    return linhas


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Primeiro: HTTPS, CSRF, cabecalhos e tratamento de erros valem para
    # todas as rotas, inclusive as do modo de configuracao.
    seguranca.init_app(app)
    db.register_teardown(app)

    # Conecta aos bancos. Se nao conseguir, a app sobe em "modo de
    # configuracao" (/configuracao) em vez de cair. Precisa vir antes de
    # register_routes para o bloqueio rodar antes do controle por perfil.
    configuracao_inicial.init_app(app, ao_conectar=_seed_admin)

    app.add_template_filter(data_br, "data_br")
    app.add_template_filter(competencia_br, "competencia_br")
    app.add_template_filter(profissional_br, "profissional_br")
    @app.url_defaults
    def _versao_arquivo_estatico(endpoint, values):
        """url_for('static', ...) com ?v=<data do arquivo>: depois de uma
        atualizacao o navegador baixa o JS/CSS novo em vez de usar o do cache
        (JS antigo com pagina nova deixava formularios sem tratamento - ex.:
        "Incluir AIH" so recarregava a pagina, sem gravar nem avisar)."""
        if endpoint != "static" or "v" in values or not values.get("filename"):
            return
        caminho = os.path.join(app.static_folder, values["filename"])
        try:
            values["v"] = int(os.stat(caminho).st_mtime)
        except OSError:
            pass

    app.jinja_env.globals["TIPOS_PROCEDIMENTO"] = TIPOS_PROCEDIMENTO
    app.jinja_env.globals["limites_internacao_prontuario"] = limites_internacao_prontuario
    app.jinja_env.globals["ufs"] = UFS
    app.jinja_env.globals["tipos_logradouro"] = sorted(TIPOS_LOGRADOURO)
    app.jinja_env.globals["endereco_do_prontuario"] = endereco_do_prontuario
    app.jinja_env.globals["contato_internacao"] = contato_internacao
    app.jinja_env.globals["formatar_cep"] = formatar_cep
    app.jinja_env.globals["tipos_compatibilidade"] = compatibilidades.TIPOS_COMPATIBILIDADE
    register_routes(app)
    return app


def _senha_hash_admin_inicial():
    """Hash da senha do primeiro admin, sem nunca usar uma senha fixa:
    1. ADMIN_DEFAULT_SENHA do .env, se definida;
    2. senha criada na configuracao inicial (SETUP_ADMIN_SENHA_HASH);
    3. senha aleatoria, exibida uma unica vez no log do servidor."""
    if Config.ADMIN_DEFAULT_SENHA:
        return generate_password_hash(Config.ADMIN_DEFAULT_SENHA)
    hash_setup = os.environ.get(configuracao_inicial.CHAVE_HASH_SENHA)
    if hash_setup:
        print("[info] admin inicial criado com a senha definida na configuracao inicial.")
        return hash_setup
    import secrets
    senha = secrets.token_urlsafe(12)
    print(f"[IMPORTANTE] admin inicial '{Config.ADMIN_DEFAULT_LOGIN}' criado com a senha "
          f"provisoria: {senha}  (troque-a na tela Usuarios)")
    return generate_password_hash(senha)


def _seed_admin():
    """Cria um usuario admin padrao se a tabela usuarios estiver vazia."""
    try:
        existentes = db.query("SELECT COUNT(*) AS total FROM usuarios", fetchone=True)
        if existentes and existentes["total"] == 0:
            senha_hash = _senha_hash_admin_inicial()
            db.execute(
                """INSERT INTO usuarios (nome, login, senha_hash, perfil, ativo)
                   VALUES (%s, %s, %s, 'admin', TRUE)""",
                ("Administrador", Config.ADMIN_DEFAULT_LOGIN, senha_hash),
            )
    except Exception as exc:
        # Nao derruba a app se o banco ainda nao tiver sido criado/migrado.
        print(f"[aviso] nao foi possivel checar/criar admin padrao: {exc}")


# ---------------------------------------------------------------
# Integracao com o sistema hospitalar (ISIVITA/SESA) - somente leitura
# ---------------------------------------------------------------
def listar_unidades_integra():
    """Unidades (clinicas) ativas, consultadas ao vivo em t_clinica."""
    rows = db.query_integra(
        """SELECT isn_clinica, dsc_clinica
           FROM t_clinica
           WHERE flg_ativo = 'S'
           ORDER BY dsc_clinica"""
    )
    return [{"id": int(r["isn_clinica"]), "nome": r["dsc_clinica"]} for r in rows]


def listar_profissionais_integra():
    """Profissionais do sistema hospitalar (t_profissional), com o conselho
    (t_conselho.cod_conselho), consultados ao vivo."""
    rows = db.query_integra(
        """SELECT p.isn_usuario, TRIM(p.dsc_usuario) AS nome, TRIM(p.num_conselho::text) AS num_conselho,
                  TRIM(c.cod_conselho::text) AS conselho
           FROM t_profissional p
           LEFT JOIN t_conselho c ON c.isn_conselho = p.isn_conselho
           WHERE COALESCE(TRIM(p.dsc_usuario), '') <> ''
           ORDER BY 2"""
    )
    return [{"isn_profissional": r["isn_usuario"], "nome": r["nome"],
             "conselho": r["conselho"], "numero_conselho": r["num_conselho"]} for r in rows]


# Medicos responsaveis pelo prontuario, na ordem em que aparecem em Analisar.
TIPOS_RESPONSAVEL = (
    ("solicitante", "Médico Solicitante"),
    ("responsavel", "Médico Responsável"),
    ("autorizador", "Médico Autorizador"),
)

SQL_PROFISSIONAIS = """SELECT p.isn_usuario AS isn_profissional, TRIM(p.dsc_usuario) AS nome,
                  TRIM(c.cod_conselho::text) AS conselho, TRIM(p.num_conselho::text) AS numero_conselho
           FROM t_profissional p
           LEFT JOIN t_conselho c ON c.isn_conselho = p.isn_conselho
           WHERE COALESCE(TRIM(p.dsc_usuario), '') <> ''"""
# Somente medicos: conselho CRM (inclui "CRM-CE", "CRM/CE"; nao o CRMV).
SQL_MEDICOS_CRM = SQL_PROFISSIONAIS + " AND TRIM(c.cod_conselho::text) ~* '^CRM([^A-Z]|$)'"

_ACENTOS_BUSCA = ("ÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇáàâãäéèêëíìîïóòôõöúùûüç",
                  "AAAAAEEEEIIIIOOOOOUUUUCaaaaaeeeeiiiiooooouuuuc")


def cbos_dos_profissionais(isns=None):
    """{isn_profissional: [CBOs em ordem]} da tela Profissionais (um
    profissional pode ter varios); isns=None traz todos."""
    if isns is not None and not isns:
        return {}
    filtro, params = (" WHERE isn_profissional = ANY(%s)", ([int(i) for i in isns],)) if isns is not None else ("", ())
    cbos = {}
    for r in db.query("SELECT isn_profissional, cbo FROM profissionais_cbo" + filtro
                      + " ORDER BY isn_profissional, cbo", params):
        cbos.setdefault(r["isn_profissional"], []).append(r["cbo"])
    return cbos


def nomes_cbos(cbos):
    """{CBO: nome da ocupacao} da SIGTAP (tb_ocupacao); {} se o banco de
    procedimentos estiver indisponivel (o nome e so informativo)."""
    try:
        nomes = sigtap.nomes_ocupacoes(cbos)
        faltando = sorted(set(cbos) - set(nomes))
        if faltando:
            print(f"[aviso] CBOs sem nome na SIGTAP: {', '.join(faltando[:10])}"
                  + (f" (+{len(faltando) - 10})" if len(faltando) > 10 else ""))
        return nomes
    except (db.BancoIndisponivel, sigtap.SigtapIndisponivel, psycopg2.Error) as exc:
        print(f"[aviso] nomes dos CBOs indisponiveis: {exc}")
        return {}


def buscar_profissionais(termo, consulta=SQL_PROFISSIONAIS, por_cbo=False, exigir_cns_cbo=False,
                         cbos_aceitos=None):
    """Ate 20 profissionais por nome, em qualquer ordem e sem acento, pelo
    inicio do numero do conselho, da sigla do conselho (CRM, COREN...), do
    CNS ou do CBO (tela Profissionais). Cada palavra do termo precisa
    bater em um desses (ex.: "CRM 1234", "MARIA COREN", "MARIA 225125").
    "termo" ja com os curingas escapados; consulta=SQL_MEDICOS_CRM limita
    aos medicos. por_cbo=True: uma linha por CBO do profissional (o rotulo
    leva CNS e CBO; sem CBO, uma linha so; palavra que bate em um CBO deixa
    so as linhas desse CBO); senao "cbo" e o primeiro.
    exigir_cns_cbo=True: so quem tem CNS e CBO; cbos_aceitos (conjunto)
    deixa so os CBOs dele (ex.: os compativeis com o procedimento)."""
    sem_acento = termo.translate(str.maketrans(*_ACENTOS_BUSCA))
    filtros, params = [], []
    if exigir_cns_cbo:
        # Candidatos vem do SOP (CNS e CBO sao daqui): filtra antes do LIMIT.
        cond, extra = (" AND b.cbo = ANY(%s)", (sorted(cbos_aceitos),)) if cbos_aceitos is not None else ("", ())
        candidatos = [int(r["isn_profissional"]) for r in db.query(
            """SELECT DISTINCT c.isn_profissional FROM profissionais_complemento c
               JOIN profissionais_cbo b ON b.isn_profissional = c.isn_profissional
               WHERE c.cns IS NOT NULL""" + cond, extra)]
        if not candidatos:
            return []
        filtros.append("p.isn_usuario::bigint = ANY(%s::bigint[])")
        params.append(candidatos)
    termos_cbo = []
    for parte in sem_acento.split():
        # CNS e CBO ficam no SOP: parte so de numeros (3+) busca pelo inicio
        # do CNS; letras/numeros (3 a 6) pelo inicio do CBO.
        isns_sop = []
        if re.fullmatch(r"[0-9]{3,15}", parte):
            isns_sop += [int(r["isn_profissional"]) for r in db.query(
                "SELECT isn_profissional FROM profissionais_complemento WHERE cns LIKE %s LIMIT 200",
                (f"{parte}%",))]
        if re.fullmatch(r"[0-9A-Za-z]{3,6}", parte):
            termos_cbo.append(parte.upper())
            isns_sop += [int(r["isn_profissional"]) for r in db.query(
                "SELECT DISTINCT isn_profissional FROM profissionais_cbo WHERE cbo LIKE %s LIMIT 200",
                (f"{parte.upper()}%",))]
        filtros.append("(translate(p.dsc_usuario, %s, %s) ILIKE %s OR TRIM(p.num_conselho::text) ILIKE %s"
                       " OR TRIM(c.cod_conselho::text) ILIKE %s OR p.isn_usuario::bigint = ANY(%s::bigint[]))")
        params += [*_ACENTOS_BUSCA, f"%{parte}%", f"{parte}%", f"{parte}%", isns_sop]
    achados = db.query_integra(
        consulta + " AND " + " AND ".join(filtros) + " ORDER BY 2 LIMIT 20", tuple(params))
    isns = [int(r["isn_profissional"]) for r in achados]
    cns = {r["isn_profissional"]: r["cns"] for r in db.query(
        "SELECT isn_profissional, cns FROM profissionais_complemento WHERE isn_profissional = ANY(%s)", (isns,))}
    cbos = cbos_dos_profissionais(isns)
    nomes = nomes_cbos([c for lista in cbos.values() for c in lista]) if por_cbo and cbos else {}
    resposta = []
    for r in achados:
        isn = int(r["isn_profissional"])
        rotulo = profissional_br(r["nome"], r["conselho"], r["numero_conselho"])
        lista = [c for c in cbos.get(isn, []) if cbos_aceitos is None or c in cbos_aceitos]
        if exigir_cns_cbo and (not cns.get(isn) or not lista):
            continue
        if por_cbo:
            # Buscou pelo CBO: so as linhas dele.
            lista = [c for c in lista if any(c.startswith(t) for t in termos_cbo)] or lista
        lista = lista or [None]
        for cbo in (lista if por_cbo else lista[:1]):
            partes = [rotulo] + ([f"CNS {cns[isn]}"] if por_cbo and cns.get(isn) else []) \
                + ([f"CBO {cbo}" + (f" - {nomes[cbo]}" if nomes.get(cbo) else "")] if por_cbo and cbo else [])
            resposta.append({**r, "rotulo": " · ".join(partes), "cns": cns.get(isn), "cbo": cbo,
                             "cbo_nome": nomes.get(cbo) if cbo else None})
    return resposta


# Medico preenchido por padrao em cada tipo enquanto o prontuario nao tiver
# um salvo (t_profissional.isn_usuario do sistema hospitalar).
MEDICOS_RESPONSAVEIS_PADRAO = {"solicitante": 2211, "responsavel": 3740, "autorizador": 2464}


def _medicos_responsaveis_padrao(tipos):
    """{tipo: medico} dos padroes dos tipos pedidos, com nome/CRM do sistema
    hospitalar e CNS do cadastro; sem o tipo se o medico nao for achado
    (ou o sistema hospitalar estiver indisponivel)."""
    isns = sorted({MEDICOS_RESPONSAVEIS_PADRAO[t] for t in tipos if t in MEDICOS_RESPONSAVEIS_PADRAO})
    if not isns:
        return {}
    try:
        medicos = {int(r["isn_profissional"]): r for r in db.query_integra(
            SQL_MEDICOS_CRM + " AND p.isn_usuario = ANY(%s)", (isns,))}
    except (*ERROS_TABELA_OPCIONAL, *ERROS_INTEGRA_LENTO):
        return {}
    cns = {int(r["isn_profissional"]): r["cns"] for r in db.query(
        "SELECT isn_profissional, cns FROM profissionais_complemento WHERE isn_profissional = ANY(%s)",
        (list(medicos),))} if medicos else {}
    return {tipo: {"isn_profissional": isn, "nome": medicos[isn]["nome"],
                   "conselho": medicos[isn]["conselho"], "numero_conselho": medicos[isn]["numero_conselho"],
                   "cns": cns.get(isn)}
            for tipo, isn in MEDICOS_RESPONSAVEIS_PADRAO.items() if tipo in tipos and isn in medicos}


def listar_responsaveis_prontuario(prontuario_id):
    """Os tres medicos responsaveis (ver TIPOS_RESPONSAVEL). Sem nada salvo
    no tipo vem o medico padrao (MEDICOS_RESPONSAVEIS_PADRAO, "padrao":
    True); linha salva sem medico = apagado de proposito, fica vazio. O CNS
    e o atual do cadastro (tela Profissionais)."""
    salvos = {r["tipo"]: r for r in db.query(
        """SELECT r.*, c.cns FROM prontuario_responsaveis r
           LEFT JOIN profissionais_complemento c ON c.isn_profissional = r.isn_profissional
           WHERE r.prontuario_id = %s""", (prontuario_id,))}
    padroes = _medicos_responsaveis_padrao([t for t, _ in TIPOS_RESPONSAVEL if t not in salvos])
    resposta = []
    for tipo, rotulo in TIPOS_RESPONSAVEL:
        medico = salvos.get(tipo) or padroes.get(tipo)
        if medico and not medico["isn_profissional"]:
            medico = None
        resposta.append({
            "tipo": tipo, "tipo_label": rotulo,
            "isn_profissional": medico["isn_profissional"] if medico else None,
            "nome": profissional_br(medico["nome"], medico["conselho"], medico["numero_conselho"]) if medico else "",
            "cns": medico["cns"] if medico else None,
            "padrao": tipo not in salvos and medico is not None,
        })
    return resposta


# Cadastros > AIH: as listas dos campos da AIH em Analisar (Contas Medicas),
# na ordem das secoes da aba: (tipo, rotulo).
TIPOS_CADASTRO_AIH = [
    ("especialidade", "Especialidade"),
    ("carater_atendimento", "Caráter de Atendimento"),
    ("motivo_saida", "Motivo da Saída"),
]
ROTULOS_CADASTRO_AIH = dict(TIPOS_CADASTRO_AIH)


def rotulo_item_aih(codigo, descricao):
    """"01 - Cirurgico" (sem codigo: so a descricao)."""
    if not descricao:
        return ""
    return f"{codigo} - {descricao}" if codigo else descricao


def itens_cadastro_aih(somente_ativos=False):
    """{tipo: [itens]} de Cadastros > AIH, por codigo e descricao (cada item
    com "rotulo" para exibir)."""
    itens = db.query(
        f"""SELECT id, tipo, codigo, descricao, ativo FROM aih_cadastro_itens
            {"WHERE ativo" if somente_ativos else ""}
            ORDER BY tipo, codigo NULLS LAST, lower(descricao)""")
    por_tipo = {tipo: [] for tipo, _ in TIPOS_CADASTRO_AIH}
    for item in itens:
        item["rotulo"] = rotulo_item_aih(item["codigo"], item["descricao"])
        por_tipo.setdefault(item["tipo"], []).append(item)
    return por_tipo


def listar_tipos_logradouro():
    """Cadastros > AIH > Logradouro: cada isn_tipo_logradouro encontrado em
    t_internacao (com quantas internacoes o usam) junto com os ja
    cadastrados no SOP (logradouro e codigo). {"itens": [...], "aviso":
    texto ou None} - se o sistema hospitalar nao responder, lista so os
    cadastrados e avisa."""
    cadastrados = {int(r["isn_tipo_logradouro"]): r for r in db.query(
        "SELECT isn_tipo_logradouro, logradouro, codigo FROM aih_tipos_logradouro")}
    aviso = None
    no_integra = {}
    try:
        for r in db.query_integra(
                """SELECT isn_tipo_logradouro, COUNT(*) AS internacoes FROM t_internacao
                   WHERE isn_tipo_logradouro IS NOT NULL GROUP BY isn_tipo_logradouro""") or []:
            no_integra[int(r["isn_tipo_logradouro"])] = int(r["internacoes"])
    except (psycopg2.Error, db.BancoIndisponivel) as exc:
        print(f"[aviso] tipos de logradouro do sistema hospitalar indisponiveis: {type(exc).__name__}: {str(exc).strip()[:200]}")
        aviso = "Não foi possível consultar os tipos de logradouro de t_internacao no sistema hospitalar; mostrando só os já cadastrados."
    itens = []
    for isn in sorted(set(no_integra) | set(cadastrados)):
        cad = cadastrados.get(isn) or {}
        itens.append({"isn_tipo_logradouro": isn, "logradouro": cad.get("logradouro") or "",
                      "codigo": cad.get("codigo") or "", "internacoes": no_integra.get(isn)})
    return {"itens": itens, "aviso": aviso}


def logradouro_do_tipo(isn_tipo_logradouro):
    """(logradouro, codigo) cadastrados (Cadastros > AIH > Logradouro) para
    o isn_tipo_logradouro de t_internacao; ("", "") se nao houver."""
    if isn_tipo_logradouro is None:
        return "", ""
    linha = db.query("SELECT logradouro, codigo FROM aih_tipos_logradouro WHERE isn_tipo_logradouro = %s",
                     (int(isn_tipo_logradouro),), fetchone=True) or {}
    return linha.get("logradouro") or "", linha.get("codigo") or ""


def codigo_do_logradouro(logradouro):
    """Codigo cadastrado (Cadastros > AIH > Logradouro) para um logradouro
    digitado no SOP ("Rua" -> "081"), sem diferenciar maiusculas; "" se nao
    houver."""
    if not (logradouro or "").strip():
        return ""
    linha = db.query(
        """SELECT codigo FROM aih_tipos_logradouro
           WHERE lower(trim(logradouro)) = lower(trim(%s)) AND codigo IS NOT NULL
           ORDER BY isn_tipo_logradouro LIMIT 1""", (logradouro,), fetchone=True)
    return (linha or {}).get("codigo") or ""


def listar_aihs_prontuario(prontuario_id):
    """AIHs informadas em Analisar (Contas Medicas), pela data de internacao,
    com os procedimentos solicitado/realizado (codigo SIGTAP, nome e
    "*_rotulo" = "03.01.01.007-2 - NOME" para exibir) e os itens de
    Cadastros > AIH (especialidade, carater de atendimento e motivo da
    saida: "<tipo>_id" e "<tipo>_rotulo")."""
    aihs = db.query(
        """SELECT a.id, a.numero, a.data_internacao, a.data_alta,
                  a.proc_solicitado_codigo, a.proc_solicitado_nome,
                  a.proc_realizado_codigo, a.proc_realizado_nome,
                  a.especialidade_id, esp.codigo AS especialidade_codigo, esp.descricao AS especialidade_descricao,
                  a.carater_atendimento_id, car.codigo AS carater_atendimento_codigo,
                  car.descricao AS carater_atendimento_descricao,
                  a.motivo_saida_id, mot.codigo AS motivo_saida_codigo, mot.descricao AS motivo_saida_descricao,
                  a.cid_principal_isn
           FROM prontuario_aihs a
           LEFT JOIN aih_cadastro_itens esp ON esp.id = a.especialidade_id
           LEFT JOIN aih_cadastro_itens car ON car.id = a.carater_atendimento_id
           LEFT JOIN aih_cadastro_itens mot ON mot.id = a.motivo_saida_id
           WHERE a.prontuario_id = %s ORDER BY a.data_internacao, a.id""", (prontuario_id,))
    for a in aihs:
        for campo in ("proc_solicitado", "proc_realizado"):
            codigo = a.get(f"{campo}_codigo")
            a[f"{campo}_rotulo"] = (f"{sigtap.formatar_codigo(codigo)} - {a.get(f'{campo}_nome') or ''}".strip(" -")
                                    if codigo else "")
        for tipo, _ in TIPOS_CADASTRO_AIH:
            a[f"{tipo}_rotulo"] = rotulo_item_aih(a.get(f"{tipo}_codigo"), a.get(f"{tipo}_descricao"))
    return aihs


def anexar_cid_aihs(aihs, cid_internacao):
    """CID principal de cada AIH (Analisar, Contas Medicas): o escolhido na
    AIH ou, sem ele, o CID principal da internacao (cid_internacao: dict
    isn_cid10/cod_cid10/dsc_cid10 ou None). Anexa cid_isn, cid_codigo,
    cid_rotulo, cid_da_internacao e cid_incompativel: rotulo do procedimento
    da AIH (realizado; sem ele, o solicitado) quando o CID nao esta entre os
    CIDs permitidos por ele na SIGTAP (competencia da internacao da AIH);
    None quando e compativel, sem CID/procedimento ou SIGTAP indisponivel."""
    salvos = mapa_cid10(a.get("cid_principal_isn") for a in aihs)
    pedidos = {}
    for a in aihs:
        cid = salvos.get(int(a["cid_principal_isn"])) if a.get("cid_principal_isn") is not None else None
        a["cid_da_internacao"] = cid is None
        cid = cid or cid_internacao
        a["cid_isn"] = cid["isn_cid10"] if cid else None
        a["cid_codigo"] = cid["cod_cid10"] if cid else None
        a["cid_rotulo"] = f"{cid['cod_cid10']} - {cid.get('dsc_cid10') or ''}".strip(" -") if cid else ""
        a["cid_incompativel"] = None
        tipo = "realizado" if a.get("proc_realizado_codigo") else "solicitado"
        codigo = a.get(f"proc_{tipo}_codigo")
        if cid and codigo:
            pedidos[a["id"]] = (codigo, a["data_internacao"].strftime("%Y%m"), a[f"proc_{tipo}_rotulo"])
    if not pedidos:
        return aihs
    try:
        permitidos = sigtap.cids_permitidos((c, comp) for c, comp, _ in pedidos.values())
    except (db.BancoIndisponivel, sigtap.SigtapIndisponivel, psycopg2.Error):
        return aihs  # SIGTAP fora do ar: sem alerta
    for a in aihs:
        if a["id"] not in pedidos:
            continue
        codigo, comp, rotulo = pedidos[a["id"]]
        lista = permitidos.get((re.sub(r"\D", "", codigo), comp))
        if lista and not sigtap.cid_compativel(a["cid_codigo"], lista):
            a["cid_incompativel"] = rotulo
    return aihs


def fim_padrao_aih(prontuario):
    """Fim do periodo de uma AIH sem data de alta: a alta do prontuario ou hoje."""
    return prontuario.get("data_alta") or date.today()


def limites_internacao_prontuario(prontuario):
    """(inicio, fim) do periodo de internacao do paciente: a internacao e a
    alta do prontuario (sem alta: hoje). None = sem limite. As datas das AIH
    e a data de utilizacao das OPMS tem de ficar dentro dele."""
    inicio = _so_data(prontuario.get("data_internacao"))
    fim = _so_data(prontuario.get("data_alta")) or (date.today() if inicio else None)
    return inicio, fim


def periodos_aih_prontuario(prontuario):
    return periodos_aih(listar_aihs_prontuario(prontuario["id"]), fim_padrao_aih(prontuario))


def chave_bloco_valida(prontuario_id, chave):
    """True se "chave" e um bloco possivel da analise deste prontuario (uma
    AIH dele, "INTERNACAO" ou "FORA")."""
    if not chave or not CHAVE_BLOCO_VALIDA.match(chave):
        return False
    if not chave.startswith("AIH"):
        return True
    return bool(db.query("SELECT 1 FROM prontuario_aihs WHERE id = %s AND prontuario_id = %s",
                         (int(chave[3:]), prontuario_id), fetchone=True))


# Erros de tabela/coluna inexistente ou sem permissao no sistema hospitalar:
# usados nas funcoes que dependem das tabelas opcionais (db.TABELAS_INTEGRA_OPCIONAIS).
ERROS_TABELA_OPCIONAL = (psycopg2.errors.UndefinedTable, psycopg2.errors.UndefinedColumn,
                         psycopg2.errors.InsufficientPrivilege)


def resposta_tabela_indisponivel(recurso, exc):
    """503 com mensagem clara quando uma tabela opcional falta ou nao pode ser lida."""
    print(f"[aviso] {recurso} indisponivel: {exc.pgerror or exc}".strip())
    return jsonify({"erro": f"{recurso} indisponivel: tabela ausente no sistema hospitalar "
                            "ou sem permissao de leitura (ver sql/permissoes.sql)."}), 503


# Consulta ao sistema hospitalar demorou demais (statement_timeout) ou a
# conexao falhou: erro transitorio, diferente de tabela/permissao ausente.
ERROS_INTEGRA_LENTO = (psycopg2.errors.QueryCanceled, psycopg2.OperationalError)


def resposta_consulta_lenta(recurso, exc):
    """503 quando a consulta ao sistema hospitalar excedeu o tempo limite ou a
    conexao falhou - diferente de tabela/permissao ausente (ver ERROS_TABELA_OPCIONAL)."""
    print(f"[aviso] {recurso} indisponivel (consulta lenta ao sistema hospitalar): "
          f"{getattr(exc, 'pgerror', None) or exc}".strip())
    return jsonify({"erro": f"{recurso} indisponivel: consulta ao sistema hospitalar demorou "
                            "demais. Tente novamente em alguns instantes."}), 503


_CACHE_NOMES_PROFISSIONAIS = {"expira": 0.0, "nomes": None}
CACHE_NOMES_PROFISSIONAIS_SEGUNDOS = 600


def nomes_profissionais_integra():
    """Nomes distintos dos profissionais (busca no registro de pendencias),
    guardados por alguns minutos (a lista e grande e muda pouco). Lista
    vazia se a tabela de profissionais estiver indisponivel."""
    agora_seg = time.monotonic()
    if _CACHE_NOMES_PROFISSIONAIS["nomes"] is not None and _CACHE_NOMES_PROFISSIONAIS["expira"] > agora_seg:
        return _CACHE_NOMES_PROFISSIONAIS["nomes"]
    try:
        nomes = sorted({p["nome"] for p in listar_profissionais_integra()})
    except ERROS_TABELA_OPCIONAL as exc:
        print(f"[aviso] profissionais indisponiveis: {exc.pgerror or exc}".strip())
        return []
    _CACHE_NOMES_PROFISSIONAIS.update(nomes=nomes, expira=agora_seg + CACHE_NOMES_PROFISSIONAIS_SEGUNDOS)
    return nomes


_CACHE_COLUNAS_INTEGRA = {}


def colunas_integra(tabela):
    """Colunas de uma tabela do sistema hospitalar (no schema configurado),
    guardadas em memoria. Usado onde o nome exato da coluna varia."""
    chave = (os.environ.get("INTEGRA_SCHEMA", ""), tabela)
    if chave not in _CACHE_COLUNAS_INTEGRA:
        rows = db.query_integra(
            """SELECT attname FROM pg_attribute
               WHERE attrelid = to_regclass(%s) AND attnum > 0 AND NOT attisdropped""",
            (tabela,)
        )
        _CACHE_COLUNAS_INTEGRA[chave] = {r["attname"] for r in rows}
    return _CACHE_COLUNAS_INTEGRA[chave]


def _primeira_coluna(tabela, candidatas, prefixo=None):
    colunas = colunas_integra(tabela)
    for nome in candidatas:
        if nome in colunas:
            return nome
    if prefixo:
        extras = sorted(c for c in colunas if c.startswith(prefixo))
        if extras:
            return extras[0]
    return None


def listar_prescricoes_internacao(isn_internacao):
    """Prescricoes (t_prescricao_pep) nao canceladas da internacao, com
    prescritor e profissional do aprazamento (nome, conselho e numero), tipo
    da prescricao e clinica/enfermaria/leito."""
    if not isn_internacao:
        return []
    col_apz = _primeira_coluna("t_prescricao_pep", ("isn_profissional_apz", "ian_profissional_apz"))
    # dat_prescricao nao existe em todas as instalacoes: a data real da
    # prescricao fica em dat_cadastro (confirmado via consulta direta ao
    # schema deste hospital).
    col_data = _primeira_coluna("t_prescricao_pep", ("dat_prescricao", "dat_cadastro")) or "dat_cadastro"
    data_sql = psql.SQL("pr.{}").format(psql.Identifier(col_data))
    if col_apz:
        apz_join = psql.SQL(
            """LEFT JOIN t_profissional apz ON apz.isn_usuario = pr.{}
        LEFT JOIN t_conselho capz ON capz.isn_conselho = apz.isn_conselho"""
        ).format(psql.Identifier(col_apz))
        apz_campos = psql.SQL("""TRIM(apz.dsc_usuario) AS aprazamento_nome,
               TRIM(apz.num_conselho::text) AS aprazamento_num_conselho,
               TRIM(capz.cod_conselho::text) AS aprazamento_conselho""")
    else:
        apz_join = psql.SQL("")
        apz_campos = psql.SQL("""NULL AS aprazamento_nome, NULL AS aprazamento_num_conselho,
               NULL AS aprazamento_conselho""")
    consulta = psql.SQL("""
        SELECT pr.isn_prescricao_pep, {data} AS dat_prescricao, tipo.dsc_prescricao_tipo AS tipo,
               TRIM(prof.dsc_usuario) AS profissional_nome,
               TRIM(prof.num_conselho::text) AS profissional_num_conselho,
               TRIM(cprof.cod_conselho::text) AS profissional_conselho,
               {apz_campos},
               il.isn_clinica, c.dsc_clinica, e.dsc_enfermaria, l.dsc_leito
        FROM t_prescricao_pep pr
        LEFT JOIN t_prescricao_tipo tipo ON tipo.isn_prescricao_tipo = pr.isn_prescricao_tipo
        LEFT JOIN t_profissional prof ON prof.isn_usuario = pr.isn_profissional
        LEFT JOIN t_conselho cprof ON cprof.isn_conselho = prof.isn_conselho
        {apz_join}
        LEFT JOIN t_internacao_leito il ON il.isn_internacao_leito = pr.isn_internacao_leito
        LEFT JOIN t_clinica c ON c.isn_clinica = il.isn_clinica
        LEFT JOIN t_enfermaria e ON e.isn_enfermaria = il.isn_enfermaria
        LEFT JOIN t_leito l ON l.isn_leito = il.isn_leito
        WHERE pr.isn_internacao = %s AND pr.dat_cancelamento IS NULL
        ORDER BY {data} DESC
        LIMIT 1000""").format(data=data_sql, apz_campos=apz_campos, apz_join=apz_join)
    rows = db.query_integra(consulta, (isn_internacao,))
    mapa_itens = itens_prescricao(r.get("isn_prescricao_pep") for r in rows)
    for r in rows:
        r["isn_clinica"] = int(r["isn_clinica"]) if r["isn_clinica"] is not None else None
        isn_pep = r.get("isn_prescricao_pep")
        r["itens"] = mapa_itens.get(int(isn_pep), []) if isn_pep is not None else []
    return rows


def listar_palavras_chave_prescricao_ativas():
    """Palavras-chave cadastradas (ver tela Prescricoes): qualquer item de
    prescricao cujo texto CONTENHA uma delas (sem diferenciar maiusculas de
    minusculas) e sinalizado para faturamento."""
    return db.query("SELECT id, palavra, codigo FROM palavras_chave_prescricao WHERE ativo = TRUE LIMIT 200")


def classificar_item_prescricao(texto, palavras_chave):
    """Procura cada palavra-chave no texto do item como PALAVRA INTEIRA (com
    limite de palavra nas duas pontas, sem diferenciar maiusculas de
    minusculas) - "enteral" nao deve bater em "nasoenteral". Retorna a lista
    de palavras-chave (dicts com id/palavra/codigo) encontradas no texto."""
    texto = texto or ""
    encontradas = []
    for p in palavras_chave:
        padrao = r"\b" + re.escape(p["palavra"]) + r"\b"
        if re.search(padrao, texto, re.IGNORECASE):
            encontradas.append(p)
    return encontradas


def itens_prescricao(isns_prescricao_pep):
    """{isn_prescricao_pep: [{"texto","codigo","faturamento","palavras_chave"}, ...]}
    (t_prescricao_pep_item), so os itens ativos (flg_ativo = 'S'); consulta
    em lote em vez de uma por prescricao. Cada item e sinalizado para
    faturamento quando seu texto contem alguma palavra-chave cadastrada (ver
    tela Prescricoes); "codigo" e os codigos das palavras-chave encontradas
    separados por "/" (para exibicao) e "palavras_chave" e a lista completa
    (usada para montar o Resumo de Prescrição por competencia)."""
    isns = sorted({int(i) for i in isns_prescricao_pep if i is not None})
    if not isns:
        return {}
    rows = db.query_integra(
        """SELECT isn_prescricao_pep, dsc_prescricao
           FROM t_prescricao_pep_item
           WHERE isn_prescricao_pep = ANY(%s) AND flg_ativo = 'S'
           ORDER BY isn_prescricao_pep""",
        (isns,)
    )
    palavras_chave = listar_palavras_chave_prescricao_ativas()
    mapa = {}
    for r in rows:
        encontradas = classificar_item_prescricao(r["dsc_prescricao"], palavras_chave)
        codigos = list(dict.fromkeys(p["codigo"] for p in encontradas if p["codigo"]))
        mapa.setdefault(int(r["isn_prescricao_pep"]), []).append({
            "texto": r["dsc_prescricao"],
            "codigo": "/".join(codigos) if codigos else None,
            "faturamento": bool(encontradas),
            "palavras_chave": encontradas,
        })
    return mapa


def buscar_prescricoes_por_palavra(termo):
    """Busca livre (ILIKE, ja escapado) por um texto no item da prescricao
    (t_prescricao_pep_item), nos ultimos 90 dias, as 100 mais recentes -
    independente de palavra-chave cadastrada ou de o prontuario estar no
    fluxo local. Usada na aba "Consulta de Prescricoes" (tela Prescricoes)."""
    if not termo:
        return []
    col_data = _primeira_coluna("t_prescricao_pep", ("dat_prescricao", "dat_cadastro")) or "dat_cadastro"
    data_sql = psql.SQL("pr.{}").format(psql.Identifier(col_data))
    consulta = psql.SQL("""
        SELECT pr.isn_prescricao_pep, {data} AS dat_prescricao, item.dsc_prescricao,
               p.num_prontuario, p.dsc_nome AS paciente_nome, pr.isn_internacao,
               c.dsc_clinica,
               TRIM(prof.dsc_usuario) AS profissional_nome,
               TRIM(prof.num_conselho::text) AS profissional_num_conselho,
               TRIM(cprof.cod_conselho::text) AS profissional_conselho
        FROM t_prescricao_pep_item item
        JOIN t_prescricao_pep pr ON pr.isn_prescricao_pep = item.isn_prescricao_pep
        JOIN t_internacao i ON i.isn_internacao = pr.isn_internacao
        JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
        LEFT JOIN t_internacao_leito il ON il.isn_internacao_leito = pr.isn_internacao_leito
        LEFT JOIN t_clinica c ON c.isn_clinica = il.isn_clinica
        LEFT JOIN t_profissional prof ON prof.isn_usuario = pr.isn_profissional
        LEFT JOIN t_conselho cprof ON cprof.isn_conselho = prof.isn_conselho
        WHERE item.flg_ativo = 'S'
              AND item.dsc_prescricao ILIKE %s
              AND pr.dat_cancelamento IS NULL
              AND {data} >= (CURRENT_DATE - INTERVAL '90 days')
        ORDER BY {data} DESC
        LIMIT 100""").format(data=data_sql)
    return db.query_integra(consulta, (f"%{termo}%",))


def resumir_prescricao_por_palavra_chave(prescricoes):
    """Agrupa os itens de prescricao (ja classificados, ver itens_prescricao)
    pela palavra-chave encontrada, contando quantas vezes cada uma aparece
    (um item com mais de uma palavra-chave conta em cada uma delas). So
    entram itens com alguma palavra-chave encontrada, de prescricoes nao
    desmarcadas em Procedimentos Especiais (ver marcar_confirmacao_especiais)."""
    grupos = {}
    for p in prescricoes:
        if not p.get("confirmado", True):
            continue
        for item in p["itens"]:
            for pc in item["palavras_chave"]:
                linha = grupos.setdefault(pc["id"], {
                    "palavra_chave_id": pc["id"], "palavra": pc["palavra"],
                    "codigo": pc["codigo"], "quantidade": 0,
                })
                linha["quantidade"] += 1
    return sorted(grupos.values(), key=lambda r: r["palavra"])


def listar_palavras_chave_evolucao_ativas():
    """Palavras-chave de evolucao cadastradas (aba Evolucoes de Cadastros),
    cada uma com o conselho do profissional em que deve ser procurada."""
    return db.query("SELECT id, palavra, conselho, codigo FROM palavras_chave_evolucao WHERE ativo = TRUE LIMIT 500")


def conselho_corresponde(conselho_profissional, conselho_cadastrado):
    """True se o conselho do profissional (t_conselho.cod_conselho, ex.:
    "CRM" ou "CRM-CE") e o cadastrado na palavra-chave ("CRM"): igual ou
    seguido de algo que nao seja letra - "CRM" nao bate em "CRMV" (mesma
    regra de SQL_MEDICOS_CRM)."""
    prof = (conselho_profissional or "").strip().upper()
    cad = (conselho_cadastrado or "").strip().upper()
    if not prof or not cad or not prof.startswith(cad):
        return False
    resto = prof[len(cad):]
    return not resto or not resto[0].isalpha()


def marcar_evolucoes_palavra_chave(isn_internacao, evolucoes):
    """Preenche ev["palavras_chave"] (lista de {"id","palavra","conselho","codigo"})
    em cada evolucao. A busca e indexada primeiro pelo CONSELHO do autor da
    evolucao: so as evolucoes de um conselho com palavra-chave cadastrada
    tem o texto buscado (uma consulta so, em lote) e nelas so as palavras
    daquele conselho sao procuradas (palavra inteira, sem diferenciar
    maiusculas - ver classificar_item_prescricao)."""
    for ev in evolucoes:
        ev["palavras_chave"] = []
    palavras = listar_palavras_chave_evolucao_ativas()
    if not palavras or not evolucoes or not isn_internacao:
        return evolucoes
    candidatas = {}
    for ev in evolucoes:
        if ev.get("isn_evolucao") is None:
            continue
        doc_conselho = [p for p in palavras if conselho_corresponde(ev.get("profissional_conselho"), p["conselho"])]
        if doc_conselho:
            candidatas[ev["isn_evolucao"]] = doc_conselho
    col_id = _coluna_id_evolucao()
    col_texto = _coluna_texto_evolucao()
    if not candidatas or not col_id or not col_texto:
        return evolucoes
    consulta = psql.SQL("""
        SELECT ev.{id} AS isn_evolucao, ev.{texto}::text AS texto FROM t_internacao_evolucao ev
        WHERE ev.{id} = ANY(%s) AND ev.isn_internacao = %s""").format(
        id=psql.Identifier(col_id), texto=psql.Identifier(col_texto))
    textos = {int(r["isn_evolucao"]): html_para_texto(r["texto"])
              for r in db.query_integra(consulta, (sorted(candidatas), isn_internacao))}
    for ev in evolucoes:
        lista = candidatas.get(ev.get("isn_evolucao"))
        if lista:
            ev["palavras_chave"] = classificar_item_prescricao(textos.get(ev["isn_evolucao"]), lista)
    return evolucoes


def _coluna_id_evolucao():
    return _primeira_coluna("t_internacao_evolucao", ("isn_internacao_evolucao", "isn_evolucao"))


def _coluna_texto_evolucao():
    return _primeira_coluna("t_internacao_evolucao",
                            ("dsc_evolucao", "txt_evolucao", "dsc_texto", "txt_texto", "dsc_descricao"),
                            prefixo="dsc_")


def _sql_profissional_evolucao(colunas):
    """(join, campos) do autor da evolucao (alias "prof" e conselho "cprof").
    O autor pode estar em colunas diferentes conforme a evolucao (ex.:
    isn_profissional vazio e isn_usuario_cadastro preenchido): usa a
    primeira dessas colunas, por prioridade, que aponte para um
    profissional existente em t_profissional."""
    cols_prof = [c for c in ("isn_profissional", "isn_usuario", "isn_usuario_cadastro",
                             "isn_profissional_conclusao", "isn_usuario_conclusao") if c in colunas]
    if not cols_prof:
        return psql.SQL(""), psql.SQL("""NULL AS profissional_nome, NULL AS profissional_num_conselho,
               NULL AS profissional_conselho""")
    refs = [psql.SQL("ev.{}").format(psql.Identifier(c)) for c in cols_prof]
    prioridade = psql.SQL(" ").join(
        [psql.SQL("WHEN {} THEN {}").format(ref, psql.Literal(i)) for i, ref in enumerate(refs)])
    prof_join = psql.SQL(
        """LEFT JOIN LATERAL (
            SELECT p.dsc_usuario, p.num_conselho, p.isn_conselho
            FROM t_profissional p
            WHERE p.isn_usuario IN ({refs})
            ORDER BY CASE p.isn_usuario {prioridade} END
            LIMIT 1
        ) prof ON TRUE
        LEFT JOIN t_conselho cprof ON cprof.isn_conselho = prof.isn_conselho"""
    ).format(refs=psql.SQL(", ").join(refs), prioridade=prioridade)
    prof_campos = psql.SQL("""TRIM(prof.dsc_usuario) AS profissional_nome,
               TRIM(prof.num_conselho::text) AS profissional_num_conselho,
               TRIM(cprof.cod_conselho::text) AS profissional_conselho""")
    return prof_join, prof_campos


def trecho_com_termo(texto, termo, margem=150):
    """Trecho do texto em volta da primeira ocorrencia de "termo" (sem
    diferenciar maiusculas), com "..." quando cortado; o comeco do texto se
    o termo nao for encontrado (ex.: so aparecia dentro de uma tag HTML)."""
    texto = texto or ""
    pos = texto.lower().find((termo or "").lower())
    if pos < 0:
        return texto[:2 * margem] + ("..." if len(texto) > 2 * margem else "")
    ini, fim = max(0, pos - margem), min(len(texto), pos + len(termo) + margem)
    return ("..." if ini else "") + texto[ini:fim] + ("..." if fim < len(texto) else "")


def buscar_evolucoes_por_palavra(termo_escapado, termo, conselho=None):
    """Busca livre (ILIKE, ja escapado) por um texto na evolucao
    (t_internacao_evolucao), nos ultimos 90 dias, as 100 mais recentes -
    independente de palavra-chave cadastrada ou de o prontuario estar no
    fluxo local. "conselho" (opcional) filtra antes pelo conselho do autor
    (mesma regra de conselho_corresponde). Usada na aba "Consulta de
    Evolucoes" (tela Evolucoes); devolve so um trecho em volta do termo."""
    if not termo_escapado:
        return []
    colunas = colunas_integra("t_internacao_evolucao")
    col_texto = _coluna_texto_evolucao()
    if not col_texto:
        return []
    prof_join, prof_campos = _sql_profissional_evolucao(colunas)
    filtro_conselho, params = psql.SQL(""), [f"%{termo_escapado}%"]
    if conselho:
        if isinstance(prof_join, psql.SQL) and not prof_join.string:
            return []  # sem coluna de autor: nao da para filtrar por conselho
        filtro_conselho = psql.SQL(" AND UPPER(TRIM(cprof.cod_conselho::text)) ~ %s")
        params.append("^" + re.escape(conselho) + "([^A-Z]|$)")
    consulta = psql.SQL("""
        SELECT ev.dat_cadastro, ev.{texto}::text AS texto,
               p.num_prontuario, p.dsc_nome AS paciente_nome, c.dsc_clinica,
               {prof_campos}
        FROM t_internacao_evolucao ev
        {prof_join}
        JOIN t_internacao i ON i.isn_internacao = ev.isn_internacao
        JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
        LEFT JOIN t_internacao_leito il ON il.isn_internacao_leito = ev.isn_internacao_leito
        LEFT JOIN t_clinica c ON c.isn_clinica = il.isn_clinica
        WHERE ev.{texto}::text ILIKE %s{filtro_conselho}
              AND ev.dat_cadastro >= (CURRENT_DATE - INTERVAL '90 days')
        ORDER BY ev.dat_cadastro DESC
        LIMIT 100""").format(texto=psql.Identifier(col_texto), prof_campos=prof_campos,
                             prof_join=prof_join, filtro_conselho=filtro_conselho)
    rows = db.query_integra(consulta, tuple(params))
    for r in rows:
        r["trecho"] = trecho_com_termo(html_para_texto(r.pop("texto")), termo)
    return rows


def listar_evolucoes_internacao(isn_internacao, somente_concluidas=False):
    """Evolucoes (t_internacao_evolucao) da internacao, com o profissional
    (nome, conselho e numero), a data (dat_cadastro), a conclusao
    (dat_conclusao) e a clinica do leito. O texto da evolucao NAO vem aqui
    (pode ser grande): e buscado so quando o usuario abre a evolucao (ver
    texto_evolucao). somente_concluidas: so as com dat_conclusao preenchida."""
    if not isn_internacao:
        return []
    colunas = colunas_integra("t_internacao_evolucao")
    col_id = _coluna_id_evolucao()
    id_sql = (psql.SQL("ev.{}").format(psql.Identifier(col_id)) if col_id else psql.SQL("NULL"))
    tem_conclusao = "dat_conclusao" in colunas
    conclusao_sql = psql.SQL("ev.dat_conclusao" if tem_conclusao else "NULL")
    filtro_conclusao = psql.SQL(" AND ev.dat_conclusao IS NOT NULL"
                                if (somente_concluidas and tem_conclusao) else "")
    prof_join, prof_campos = _sql_profissional_evolucao(colunas)
    consulta = psql.SQL("""
        SELECT {id_sql} AS isn_evolucao, ev.dat_cadastro, {conclusao_sql} AS dat_conclusao,
               {prof_campos}, COALESCE(il.isn_clinica, ilp.isn_clinica) AS isn_clinica, c.dsc_clinica
        FROM t_internacao_evolucao ev
        {prof_join}
        LEFT JOIN t_internacao_leito il ON il.isn_internacao_leito = ev.isn_internacao_leito
        -- Sem leito na evolucao (ou leito sem clinica): usa o leito da mesma
        -- internacao em que o paciente estava na data da evolucao.
        LEFT JOIN LATERAL (
            SELECT il2.isn_clinica
            FROM t_internacao_leito il2
            WHERE il2.isn_internacao = ev.isn_internacao
              AND il2.isn_clinica IS NOT NULL
              AND il2.dat_internacao <= ev.dat_cadastro::date
            ORDER BY il2.dat_internacao DESC, il2.isn_internacao_leito DESC
            LIMIT 1
        ) ilp ON il.isn_clinica IS NULL
        LEFT JOIN t_clinica c ON c.isn_clinica = COALESCE(il.isn_clinica, ilp.isn_clinica)
        WHERE ev.isn_internacao = %s{filtro_conclusao}
        ORDER BY ev.dat_cadastro DESC
        LIMIT 1000""").format(id_sql=id_sql, conclusao_sql=conclusao_sql, prof_campos=prof_campos,
                              prof_join=prof_join, filtro_conclusao=filtro_conclusao)
    rows = db.query_integra(consulta, (isn_internacao,))
    for r in rows:
        r["isn_clinica"] = int(r["isn_clinica"]) if r["isn_clinica"] is not None else None
        r["isn_evolucao"] = int(r["isn_evolucao"]) if r["isn_evolucao"] is not None else None
    return rows


def texto_evolucao(isn_internacao, isn_evolucao):
    """Texto (descricao) de UMA evolucao, so se ela for da internacao
    informada (o usuario so ve evolucoes dos prontuarios a que tem acesso).
    None se nao encontrada; "" se a tabela nao tiver coluna de texto."""
    col_id = _coluna_id_evolucao()
    if not isn_internacao or not col_id:
        return None
    col_texto = _coluna_texto_evolucao()
    texto_sql = (psql.SQL("ev.{}::text").format(psql.Identifier(col_texto)) if col_texto
                 else psql.SQL("''"))
    consulta = psql.SQL("""
        SELECT {texto} AS texto FROM t_internacao_evolucao ev
        WHERE ev.{id} = %s AND ev.isn_internacao = %s
        LIMIT 1""").format(texto=texto_sql, id=psql.Identifier(col_id))
    linha = db.query_integra(consulta, (isn_evolucao, isn_internacao), fetchone=True)
    if not linha:
        return None
    return html_para_texto(linha["texto"])


_RE_QUEBRA_HTML = re.compile(r"<\s*br\s*/?\s*>|<\s*/\s*(p|div|li|tr|h[1-6])\s*>", re.IGNORECASE)
_RE_ITEM_HTML = re.compile(r"<\s*li\b[^>]*>", re.IGNORECASE)
_RE_TAG_HTML = re.compile(r"<[^>]+>")
_RE_BLOCO_INVISIVEL = re.compile(r"<\s*(script|style)\b.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL)


def html_para_texto(valor):
    """Texto puro a partir do HTML gravado pelo editor do sistema hospitalar
    (evolucoes): <br>/<p> viram quebra de linha, as demais tags somem e as
    entidades (&Ccedil;, &nbsp;, &gt; ...) viram os caracteres. Linhas em
    branco repetidas viram uma so. Texto sem HTML passa inalterado."""
    if not valor:
        return ""
    texto = _RE_BLOCO_INVISIVEL.sub("", str(valor))
    texto = _RE_ITEM_HTML.sub("- ", texto)
    texto = _RE_QUEBRA_HTML.sub("\n", texto)
    texto = _RE_TAG_HTML.sub("", texto)
    # entidades so depois de tirar as tags: "&lt;3S" e texto, nao tag
    texto = html.unescape(texto).replace("\xa0", " ").replace("\r\n", "\n")
    linhas = [ln.rstrip() for ln in texto.split("\n")]
    limpo, vazias = [], 0
    for ln in linhas:
        vazias = vazias + 1 if not ln.strip() else 0
        if vazias <= 1:
            limpo.append(ln)
    return "\n".join(limpo).strip()


def listar_unidades_locais_opcoes():
    """Unidades cadastradas localmente (tabela 'unidades'), com id negativo
    para nao colidir com isn_clinica do sistema hospitalar."""
    rows = db.query("SELECT id, nome FROM unidades WHERE ativo = TRUE ORDER BY nome")
    return [{"id": -r["id"], "nome": r["nome"]} for r in rows]


def unidades_do_prontuario(prontuario, historico_leitos):
    """Unidades a que o prontuario pode ser associado (envio para a unidade,
    registro de pendencia): as clinicas do historico de internacao, a unidade
    atual do prontuario e as unidades locais ativas (id negativo)."""
    opcoes, vistas = [], set()
    for h in historico_leitos or []:
        if h.get("isn_clinica") is not None and int(h["isn_clinica"]) not in vistas:
            vistas.add(int(h["isn_clinica"]))
            opcoes.append({"id": int(h["isn_clinica"]), "nome": h["dsc_clinica"]})
    atual = prontuario.get("unidade_id")
    if atual is not None and int(atual) > 0 and int(atual) not in vistas:
        nome = mapa_nomes_unidades([atual]).get(int(atual))
        if nome:
            vistas.add(int(atual))
            opcoes.append({"id": int(atual), "nome": nome})
    return opcoes + listar_unidades_locais_opcoes()


def mapa_nomes_unidades(ids):
    """Recebe uma lista de unidade_id e devolve {id: nome}. IDs positivos sao
    isn_clinica do sistema hospitalar (t_clinica); IDs negativos
    sao unidades cadastradas localmente (tabela 'unidades', id = -unidade_id)."""
    ids_validos = {int(i) for i in ids if i is not None}
    if not ids_validos:
        return {}

    ids_integra = [i for i in ids_validos if i > 0]
    ids_locais = [-i for i in ids_validos if i < 0]

    mapa = {}
    if ids_integra:
        rows = db.query_integra(
            "SELECT isn_clinica, dsc_clinica FROM t_clinica WHERE isn_clinica = ANY(%s)",
            (ids_integra,)
        )
        mapa.update({int(r["isn_clinica"]): r["dsc_clinica"] for r in rows})
    if ids_locais:
        rows = db.query("SELECT id, nome FROM unidades WHERE id = ANY(%s)", (ids_locais,))
        mapa.update({-int(r["id"]): r["nome"] for r in rows})
    return mapa


def anexar_unidade_nome(linhas, campo_id="unidade_id"):
    """Preenche 'unidade_nome' em uma lista (ou linha unica) de dicts, buscando os
    nomes das unidades no sistema hospitalar em uma unica consulta em lote."""
    eh_lista = isinstance(linhas, list)
    itens = linhas if eh_lista else [linhas]
    mapa = mapa_nomes_unidades([item.get(campo_id) for item in itens if item])
    for item in itens:
        if item:
            item["unidade_nome"] = mapa.get(item.get(campo_id))
    return linhas


def unidades_do_usuario(usuario_id):
    """Lista (ints) das unidades vinculadas a um usuario (tabela usuario_unidades)."""
    rows = db.query("SELECT unidade_id FROM usuario_unidades WHERE usuario_id = %s", (usuario_id,))
    return [r["unidade_id"] for r in rows]


def salvar_unidades_usuario(usuario_id, unidade_ids):
    """Substitui as unidades vinculadas a um usuario pela lista recebida."""
    db.execute("DELETE FROM usuario_unidades WHERE usuario_id = %s", (usuario_id,))
    ids_validos = sorted({int(i) for i in (unidade_ids or []) if str(i).strip() != ""})
    for uid in ids_validos:
        db.execute(
            "INSERT INTO usuario_unidades (usuario_id, unidade_id) VALUES (%s, %s)",
            (usuario_id, uid)
        )


def buscar_internacao_para_registro(isn_internacao_leito):
    """Busca a internacao no sistema hospitalar e valida se pode ser
    registrada no fluxo (ainda nao registrada, com numero de prontuario,
    unidade permitida ao usuario logado). Devolve (internacao,
    numero_prontuario, unidade_internacao, erro); 'erro' e uma tupla
    (jsonify(...), status) pronta pra devolver se algo bloquear o registro,
    ou None se estiver tudo certo."""
    ja_existe = db.query(
        "SELECT id FROM prontuarios WHERE integra_isn_internacao_leito = %s",
        (isn_internacao_leito,), fetchone=True
    )
    if ja_existe:
        return None, None, None, (jsonify({"erro": "esta internacao ja foi registrada no fluxo"}), 409)

    internacao = db.query_integra(
        """SELECT il.isn_internacao, il.isn_internacao_leito, il.isn_clinica,
                  il.dat_internacao, il.dat_alta,
                  p.num_prontuario, p.dsc_nome AS paciente_nome, d.dsc_destino
           FROM t_internacao_leito il
           JOIN t_internacao i ON i.isn_internacao = il.isn_internacao
           JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
           LEFT JOIN t_destino d ON d.isn_destino = il.isn_destino
           WHERE il.isn_internacao_leito = %s AND i.isn_tipo_atendimento = 1""",
        (isn_internacao_leito,), fetchone=True
    )
    if not internacao:
        return None, None, None, (jsonify({"erro": "internacao nao encontrada no sistema hospitalar"}), 404)

    # dat_internacao/dat_alta devem refletir a internacao inteira (pode ter
    # mais de um leito/clinica), nao so o leito especifico recebido aqui.
    periodo = db.query_integra(
        """SELECT MIN(dat_internacao) AS dat_internacao, MAX(dat_alta) AS dat_alta
           FROM t_internacao_leito WHERE isn_internacao = %s""",
        (internacao["isn_internacao"],), fetchone=True
    )
    if periodo:
        internacao["dat_internacao"] = periodo["dat_internacao"]
        internacao["dat_alta"] = periodo["dat_alta"]

    numero_prontuario = (internacao["num_prontuario"] or "").strip()
    if not numero_prontuario:
        return None, None, None, (
            jsonify({"erro": "esta internacao nao possui numero de prontuario no sistema hospitalar"}), 400)
    unidade_internacao = int(internacao["isn_clinica"]) if internacao["isn_clinica"] is not None else None
    if not prontuario_da_unidade_do_usuario({"unidade_id": unidade_internacao}):
        return None, None, None, (jsonify({"erro": "sem permissao para registrar internacoes desta unidade"}), 403)

    return internacao, numero_prontuario, unidade_internacao, None


def gravar_isn_internacao(mapa):
    """Grava {prontuario_id: isn_internacao} em prontuarios.integra_isn_internacao
    (so onde ainda esta vazio). Falha aqui nunca derruba a tela: o numero e
    resolvido pelo leito de novo na proxima consulta."""
    pares = [(int(pid), int(isn)) for pid, isn in mapa.items() if pid and isn]
    if not pares:
        return
    try:
        db.execute(
            """UPDATE prontuarios p SET integra_isn_internacao = v.isn
               FROM unnest(%s::int[], %s::bigint[]) AS v(id, isn)
               WHERE p.id = v.id AND p.integra_isn_internacao IS NULL""",
            ([pid for pid, _ in pares], [isn for _, isn in pares]))
    except psycopg2.Error as exc:
        db.descartar_transacao()
        print(f"[aviso] numero da internacao nao gravado no prontuario: {exc}".strip())


def isn_internacao_do_prontuario(prontuario):
    """Numero da internacao (isn_internacao do sistema hospitalar) do
    prontuario: o gravado em prontuarios.integra_isn_internacao (indexado).
    Prontuario antigo, sem ele: resolve UMA vez pelo leito de origem
    (integra_isn_internacao_leito) e grava, para as proximas consultas
    irem direto pelo numero da internacao."""
    if not prontuario:
        return None
    if prontuario.get("integra_isn_internacao"):
        return int(prontuario["integra_isn_internacao"])
    leito = prontuario.get("integra_isn_internacao_leito")
    if not leito:
        return None
    isn = isn_internacao_por_leito([leito]).get(int(leito))
    if isn is None:
        return None
    isn = int(isn)
    if prontuario.get("id"):
        gravar_isn_internacao({prontuario["id"]: isn})
    prontuario["integra_isn_internacao"] = isn
    return isn


def historico_leitos_internacao(isn_internacao):
    """Historico de clinicas/enfermarias/leitos da internacao (filtra
    t_internacao_leito por isn_internacao - ver sql/indices_integra.sql)."""
    if not isn_internacao:
        return []
    return db.query_integra(
        """SELECT il.isn_internacao_leito, il.isn_clinica, c.dsc_clinica,
                  e.dsc_enfermaria, l.dsc_leito,
                  il.dat_internacao, il.dat_alta,
                  (COALESCE(il.dat_alta, CURRENT_DATE) - il.dat_internacao) AS dias_clinica
           FROM t_internacao_leito il
           LEFT JOIN t_clinica c ON c.isn_clinica = il.isn_clinica
           LEFT JOIN t_enfermaria e ON e.isn_enfermaria = il.isn_enfermaria
           LEFT JOIN t_leito l ON l.isn_leito = il.isn_leito
           WHERE il.isn_internacao = %s
           ORDER BY il.dat_alta ASC, il.isn_internacao_leito ASC""",
        (int(isn_internacao),)
    )


# {isn_internacao: (expira_em, historico)}: a tela de analise carrega varias
# secoes em paralelo e mais de uma usa o historico; assim ele e consultado
# uma vez so por abertura da tela.
_CACHE_HISTORICO_INTERNACAO = {}
CACHE_HISTORICO_INTERNACAO_SEGUNDOS = 60


def historico_leitos_em_cache(isn_internacao):
    """historico_leitos_internacao() guardado por alguns segundos, indexado
    pelo numero da internacao."""
    if not isn_internacao:
        return []
    chave = int(isn_internacao)
    agora_seg = time.monotonic()
    guardado = _CACHE_HISTORICO_INTERNACAO.get(chave)
    if guardado and guardado[0] > agora_seg:
        return [dict(r) for r in guardado[1]]
    registros = historico_leitos_internacao(chave)
    if len(_CACHE_HISTORICO_INTERNACAO) > 500:
        for k in [k for k, v in _CACHE_HISTORICO_INTERNACAO.items() if v[0] <= agora_seg]:
            _CACHE_HISTORICO_INTERNACAO.pop(k, None)
    _CACHE_HISTORICO_INTERNACAO[chave] = (agora_seg + CACHE_HISTORICO_INTERNACAO_SEGUNDOS, registros)
    return [dict(r) for r in registros]


def historico_internacao_prontuario(prontuario, cache=False):
    """(isn_internacao, historico de leitos) da internacao do prontuario."""
    isn_internacao = isn_internacao_do_prontuario(prontuario)
    if not isn_internacao:
        return None, []
    historico = historico_leitos_em_cache(isn_internacao) if cache else historico_leitos_internacao(isn_internacao)
    return isn_internacao, historico


def buscar_dados_paciente(isn_internacao):
    """Dados cadastrais do paciente (nascimento, mae, CPF, CNS) e, se a
    internacao terminou em obito (isn_destino = 4 em t_internacao_leito),
    a data dessa alta."""
    if not isn_internacao:
        return {"dat_nascimento": None, "dsc_mae": None, "num_cpf": None,
                "num_cns": None, "data_obito": None}

    paciente = db.query_integra(
        """SELECT p.dat_nascimento, p.dsc_mae, p.num_cpf, p.num_cns
           FROM t_internacao i
           JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
           WHERE i.isn_internacao = %s""",
        (isn_internacao,), fetchone=True
    )
    dat_nascimento = paciente["dat_nascimento"].date() if paciente and paciente["dat_nascimento"] else None

    obito = db.query_integra(
        """SELECT dat_alta FROM t_internacao_leito
           WHERE isn_internacao = %s AND isn_destino = 4
           ORDER BY dat_alta DESC LIMIT 1""",
        (isn_internacao,), fetchone=True
    )
    data_obito = obito["dat_alta"] if obito else None
    if isinstance(data_obito, datetime):
        data_obito = data_obito.date()

    return {
        "dat_nascimento": dat_nascimento,
        "dsc_mae": paciente["dsc_mae"] if paciente else None,
        "num_cpf": paciente["num_cpf"] if paciente else None,
        "num_cns": paciente["num_cns"] if paciente else None,
        "data_obito": data_obito,
    }


# -----------------------------------------------------------
# Endereco do paciente (Analisar, Contas Medicas): vem de t_internacao do
# sistema hospitalar; editado no SOP (campos ou busca pelo CEP no ViaCEP)
# fica em prontuarios.end_* e passa a valer no lugar do de t_internacao.
# -----------------------------------------------------------
UFS = ("AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS", "MG", "PA",
       "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC", "SP", "SE", "TO")
# Tipos de logradouro reconhecidos no inicio do logradouro do ViaCEP
# ("Rua das Flores" -> Rua + das Flores). Os mais longos primeiro.
TIPOS_LOGRADOURO = ("Avenida", "Travessa", "Alameda", "Rodovia", "Estrada", "Ladeira",
                    "Loteamento", "Conjunto", "Passagem", "Quadra", "Parque", "Praça",
                    "Largo", "Viela", "Setor", "Beco", "Vila", "Via", "Rua")
# {campo: (coluna em prontuarios, rotulo, tamanho maximo)} - cep e uf a parte.
# logradouro = tipo (Rua, Avenida...): so no SOP, t_internacao nao tem.
CAMPOS_ENDERECO = {
    "logradouro": ("end_logradouro", "logradouro", 30),
    "endereco": ("end_endereco", "endereco", 200),
    "numero": ("end_numero", "numero", 20),
    "complemento": ("end_complemento", "complemento", 100),
    "bairro": ("end_bairro", "bairro", 100),
    "municipio": ("end_municipio", "municipio", 100),
}
# URL da consulta de CEP ({cep} = 8 digitos). Pode ser trocada no .env
# (ex.: espelho interno); o proxy segue HTTPS_PROXY do ambiente.
CEP_URL = os.environ.get("CEP_URL", "https://viacep.com.br/ws/{cep}/json/")
CEP_TIMEOUT_SEGUNDOS = 6
CACHE_CEP_SEGUNDOS = 24 * 3600
_CACHE_CEP = {}


def _so_digitos(valor):
    return re.sub(r"\D", "", str(valor)) if valor is not None else ""


def separar_tipo_logradouro(logradouro):
    """("Rua", "das Flores") de "Rua das Flores"; ("", texto) se o texto
    nao comeca por um tipo conhecido."""
    texto = (logradouro or "").strip()
    for tipo in TIPOS_LOGRADOURO:
        if texto.lower().startswith(tipo.lower() + " "):
            return tipo, texto[len(tipo):].strip()
    return "", texto


def formatar_cep(cep):
    """"70000-001" de "70000001"; outro texto fica como esta."""
    cep = cep or ""
    return f"{cep[:5]}-{cep[5:]}" if len(cep) == 8 and cep.isdigit() else cep


def endereco_internacao(isn_internacao):
    """Endereco registrado na internacao (t_internacao, municipio de
    t_municipio por isn_municipio e UF de t_uf por t_internacao.isn_uf):
    dict com cep, logradouro e codigo_logradouro (os cadastrados em
    Cadastros > AIH > Logradouro para t_internacao.isn_tipo_logradouro; ""
    sem cadastro), endereco,
    numero, complemento, bairro, municipio e uf (textos; "" quando vazio). None sem internacao ou se a consulta falhar
    (ex.: sem permissao em t_municipio/t_uf)."""
    if not isn_internacao:
        return None
    try:
        linha = db.query_integra(
            """SELECT i.num_cep, i.isn_tipo_logradouro, i.dsc_endereco, i.num_residencia,
                      i.dsc_complemento, i.dsc_bairro, m.dsc_municipio, u.sgl_uf
               FROM t_internacao i
               LEFT JOIN t_municipio m ON m.isn_municipio = i.isn_municipio
               LEFT JOIN t_uf u ON u.isn_uf = i.isn_uf
               WHERE i.isn_internacao = %s""",
            (isn_internacao,), fetchone=True
        )
    except psycopg2.Error as exc:
        print(f"[aviso] endereco da internacao indisponivel: {type(exc).__name__}: {str(exc).strip()[:200]}")
        return None
    if not linha:
        return None
    texto = lambda v: re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""  # noqa: E731
    cep = _so_digitos(linha["num_cep"])
    if len(cep) == 7:
        cep = "0" + cep  # gravado como numero em algum momento: perdeu o zero (CEPs de SP)
    logradouro, codigo_logradouro = logradouro_do_tipo(linha["isn_tipo_logradouro"])
    return {
        "cep": cep,
        "logradouro": logradouro,
        "codigo_logradouro": codigo_logradouro,
        "endereco": texto(linha["dsc_endereco"]),
        "numero": texto(linha["num_residencia"]),
        "complemento": texto(linha["dsc_complemento"]),
        "bairro": texto(linha["dsc_bairro"]),
        "municipio": texto(linha["dsc_municipio"]),
        "uf": texto(linha["sgl_uf"]).upper(),
    }


def contato_internacao(isn_internacao):
    """Contato do paciente registrado na internacao (t_internacao):
    {"ddd": num_ddd_1, "telefone": num_telefone_1} como texto ("" quando
    vazio). Consulta separada do endereco: se falhar, so o contato fica
    em branco."""
    vazio = {"ddd": "", "telefone": ""}
    if not isn_internacao:
        return vazio
    try:
        linha = db.query_integra(
            "SELECT num_ddd_1, num_telefone_1 FROM t_internacao WHERE isn_internacao = %s",
            (isn_internacao,), fetchone=True
        )
    except psycopg2.Error as exc:
        print(f"[aviso] contato da internacao indisponivel: {type(exc).__name__}: {str(exc).strip()[:200]}")
        return vazio
    if not linha:
        return vazio
    texto = lambda v: re.sub(r"\s+", " ", str(v)).strip() if v is not None else ""  # noqa: E731
    return {"ddd": texto(linha["num_ddd_1"]), "telefone": texto(linha["num_telefone_1"])}


# Sexo do paciente (t_paciente.dsc_sexo no sistema hospitalar): codigos e
# textos conhecidos viram rotulos; outro texto aparece como esta.
SEXOS = {"M": "Masculino", "F": "Feminino", "I": "Ignorado",
         "MASCULINO": "Masculino", "FEMININO": "Feminino", "IGNORADO": "Ignorado"}


def sexo_paciente(isn_internacao):
    """Sexo do paciente da internacao (t_paciente.dsc_sexo); "" sem
    internacao, sem valor ou se a consulta falhar."""
    if not isn_internacao:
        return ""
    try:
        linha = db.query_integra(
            """SELECT p.dsc_sexo AS sexo FROM t_internacao i
               JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
               WHERE i.isn_internacao = %s""", (isn_internacao,), fetchone=True)
    except psycopg2.Error as exc:
        print(f"[aviso] sexo do paciente indisponivel: {type(exc).__name__}: {str(exc).strip()[:200]}")
        return ""
    valor = re.sub(r"\s+", " ", str((linha or {}).get("sexo") or "")).strip()
    return SEXOS.get(valor.upper(), valor)


def endereco_do_prontuario(prontuario, isn_internacao):
    """Endereco mostrado em Dados do Prontuario: o editado no SOP
    (end_atualizado_em preenchido) ou, senao, o da internacao. Inclui
    "origem": "sop", "internacao" ou None (sem endereco)."""
    if prontuario.get("end_atualizado_em"):
        endereco = {"cep": prontuario.get("end_cep") or "", "uf": (prontuario.get("end_uf") or "").strip()}
        endereco.update({campo: prontuario.get(coluna) or "" for campo, (coluna, _, _) in CAMPOS_ENDERECO.items()})
        endereco["codigo_logradouro"] = codigo_do_logradouro(endereco["logradouro"])
        return {**endereco, "origem": "sop"}
    endereco = endereco_internacao(isn_internacao)
    if not endereco:
        return {"cep": "", "uf": "", "codigo_logradouro": "", **{campo: "" for campo in CAMPOS_ENDERECO},
                "origem": None}
    return {**endereco, "origem": "internacao"}


def consultar_cep(cep):
    """Endereco do CEP (8 digitos) no ViaCEP: dict com cep, logradouro
    (tipo), endereco, complemento, bairro, municipio e uf; None se o CEP nao
    existir. Levanta OSError/ValueError se o servico nao responder.
    Resultado em cache por um dia."""
    agora = time.time()
    guardado = _CACHE_CEP.get(cep)
    if guardado and guardado[0] > agora:
        return guardado[1]
    pedido = urllib.request.Request(CEP_URL.format(cep=cep),
                                    headers={"Accept": "application/json", "User-Agent": "sop-cep/1.0"})
    with urllib.request.urlopen(pedido, timeout=CEP_TIMEOUT_SEGUNDOS) as resposta:
        dados = json.loads(resposta.read(64 * 1024).decode("utf-8"))
    if not isinstance(dados, dict):
        raise ValueError("resposta inesperada do servico de CEP")
    if dados.get("erro"):
        endereco = None
    else:
        uf = (dados.get("uf") or "").strip().upper()
        tipo, nome = separar_tipo_logradouro(dados.get("logradouro"))
        endereco = {
            "cep": cep,
            "logradouro": tipo[:30],
            "endereco": nome[:200],
            "complemento": (dados.get("complemento") or "").strip()[:100],
            "bairro": (dados.get("bairro") or "").strip()[:100],
            "municipio": (dados.get("localidade") or "").strip()[:100],
            "uf": uf if uf in UFS else "",
        }
    if len(_CACHE_CEP) > 2000:
        _CACHE_CEP.clear()
    _CACHE_CEP[cep] = (agora + CACHE_CEP_SEGUNDOS, endereco)
    return endereco


def validar_endereco(data):
    """{coluna: valor} do endereco enviado (campos vazios viram NULL)."""
    cep = _so_digitos(data.get("cep"))
    if cep and len(cep) != 8:
        raise v.EntradaInvalida("CEP deve ter 8 digitos")
    valores = {coluna: v.texto(data.get(campo), rotulo, maximo)
               for campo, (coluna, rotulo, maximo) in CAMPOS_ENDERECO.items()}
    valores["end_cep"] = cep or None
    uf = data.get("uf")
    valores["end_uf"] = v.escolha(uf.strip().upper() if isinstance(uf, str) else uf, "UF", UFS)
    return valores


TIPOS_CID = (("principal", "Principal"), ("secundario", "Secundário"), ("terciario", "Terciário"))


def mapa_cid10(isns_cid10):
    """{isn_cid10: {"isn_cid10","cod_cid10","dsc_cid10"}}, consulta em lote."""
    isns = sorted({int(i) for i in isns_cid10 if i is not None})
    if not isns:
        return {}
    rows = db.query_integra(
        "SELECT isn_cid10, cod_cid10, dsc_cid10 FROM t_cid10 WHERE isn_cid10 = ANY(%s)", (isns,)
    )
    return {int(r["isn_cid10"]): r for r in rows}


def buscar_cids_internacao(isn_internacao):
    """{"principal"/"secundario"/"terciario": {"isn_cid10","cod_cid10","dsc_cid10"} ou None},
    vindos de t_admissao (um registro por CID associado a internacao, com o
    principal marcado em primario='S'); o 2o e 3o CID (quando existirem,
    pela ordem de cadastro) preenchem secundario/terciario."""
    vazio = {chave: None for chave, _ in TIPOS_CID}
    if not isn_internacao:
        return vazio
    linhas = db.query_integra(
        """SELECT a.primario, c.isn_cid10, c.cod_cid10, c.dsc_cid10
           FROM t_admissao a
           LEFT JOIN t_cid10 c ON c.isn_cid10 = a.isn_cid10
           WHERE a.isn_internacao = %s
           ORDER BY a.primario DESC, a.isn_admissao ASC""",
        (isn_internacao,)
    )
    principal = next((l for l in linhas if l["primario"] == "S"), None)
    secundarios = [l for l in linhas if l["primario"] != "S"]
    return {
        "principal": principal,
        "secundario": secundarios[0] if secundarios else None,
        "terciario": secundarios[1] if len(secundarios) > 1 else None,
    }


def montar_lista_cids(isn_internacao, prontuario_id):
    """Lista (Principal/Secundario/Terciario) de CIDs para exibir em
    Analisar: vem do relatorio de alta mais recente (buscar_cids_internacao),
    com os ajustes manuais salvos (tabela prontuario_cid) sobrepondo onde
    existirem - ver tela Analisar em Contas Medicas."""
    cids = buscar_cids_internacao(isn_internacao)

    salvos = db.query(
        "SELECT tipo, isn_cid10 FROM prontuario_cid WHERE prontuario_id = %s", (prontuario_id,)
    )
    if salvos:
        mapa_salvos = mapa_cid10(s["isn_cid10"] for s in salvos)
        for s in salvos:
            cids[s["tipo"]] = mapa_salvos.get(int(s["isn_cid10"])) if s["isn_cid10"] is not None else None

    resultado = []
    for chave, rotulo in TIPOS_CID:
        cid = cids.get(chave)
        resultado.append({
            "tipo": chave, "tipo_label": rotulo,
            "isn_cid10": cid["isn_cid10"] if cid else None,
            "cod_cid10": cid["cod_cid10"] if cid else None,
            "dsc_cid10": cid["dsc_cid10"] if cid else None,
        })
    return resultado


def listar_aih_internacao(isn_internacao):
    """AIH da internacao (t_admissao): data da admissao, profissional (nome,
    conselho e numero) e os CIDs associados (um registro por CID). Tambem a
    anamnese (queixa principal, HDA e antecedentes patologicos pregressos),
    ja como texto limpo (ver html_para_texto) - exibida so ao clicar na AIH."""
    if not isn_internacao:
        return []
    campos_anamnese = []
    for apelido, candidatas in ANAMNESE_AIH_COLUNAS:
        col = _primeira_coluna("t_admissao", candidatas)
        campos_anamnese.append(
            psql.SQL("a.{}::text AS {}").format(psql.Identifier(col), psql.Identifier(apelido)) if col
            else psql.SQL("NULL::text AS {}").format(psql.Identifier(apelido)))
    consulta = psql.SQL(
        """SELECT a.isn_admissao, a.dat_admissao, a.primario,
                  c.cod_cid10, c.dsc_cid10,
                  TRIM(prof.dsc_usuario) AS profissional_nome,
                  TRIM(prof.num_conselho::text) AS profissional_num_conselho,
                  TRIM(cp.cod_conselho::text) AS profissional_conselho,
                  {anamnese}
           FROM t_admissao a
           LEFT JOIN t_cid10 c ON c.isn_cid10 = a.isn_cid10
           LEFT JOIN t_profissional prof ON prof.isn_usuario = a.isn_profissional
           LEFT JOIN t_conselho cp ON cp.isn_conselho = prof.isn_conselho
           WHERE a.isn_internacao = %s
           ORDER BY a.primario DESC""").format(anamnese=psql.SQL(", ").join(campos_anamnese))
    rows = db.query_integra(consulta, (isn_internacao,))
    for r in rows:
        for apelido, _ in ANAMNESE_AIH_COLUNAS:
            r[apelido] = html_para_texto(r.get(apelido))
    return rows


# Campos da anamnese em t_admissao: (nome no resultado, colunas candidatas).
# Queixa principal = dsc_qp, HDA = dsc_hda, antecedentes patologicos
# pregressos = dsc_pp. Coluna ausente: o campo aparece como "-".
ANAMNESE_AIH_COLUNAS = (
    ("anamnese_qp", ("dsc_qp",)),
    ("anamnese_hda", ("dsc_hda",)),
    ("anamnese_antecedentes", ("dsc_pp",)),
)


def listar_relatorio_alta_internacao(isn_internacao):
    """Relatorio(s) de alta da internacao (t_internacao_alta), do mais
    recente para o mais antigo - pode existir mesmo antes da alta efetiva
    (dat_programada = alta planejada)."""
    if not isn_internacao:
        return []
    return db.query_integra(
        """SELECT ia.dat_cadastro, ia.dat_programada, ia.dat_cancelamento,
                  ma.dsc_motivo_alta,
                  cid1.cod_cid10 AS cod_cid10_principal, cid1.dsc_cid10 AS dsc_cid10_principal,
                  cid2.cod_cid10 AS cod_cid10_secundario, cid2.dsc_cid10 AS dsc_cid10_secundario,
                  cid3.cod_cid10 AS cod_cid10_terciario, cid3.dsc_cid10 AS dsc_cid10_terciario,
                  TRIM(prof.dsc_usuario) AS profissional_nome,
                  TRIM(prof.num_conselho::text) AS profissional_num_conselho,
                  TRIM(cp.cod_conselho::text) AS profissional_conselho,
                  c.dsc_clinica,
                  ia.dsc_resumo_clinico, ia.dsc_exames_realizados, ia.dsc_diagnostico,
                  ia.dsc_sequelas_apresentadas, ia.dsc_justificativa_outros,
                  ia.cod_regulacao, ia.dat_regulacao, ia.cod_regulacao_est, ia.dat_regulacao_est
           FROM t_internacao_alta ia
           LEFT JOIN t_motivo_alta ma ON ma.isn_motivo_alta = ia.cod_tipo_alta
           LEFT JOIN t_cid10 cid1 ON cid1.isn_cid10 = ia.isn_cid10_principal
           LEFT JOIN t_cid10 cid2 ON cid2.isn_cid10 = ia.isn_cid10_secundario
           LEFT JOIN t_cid10 cid3 ON cid3.isn_cid10 = ia.isn_cid10_terciario
           LEFT JOIN t_profissional prof ON prof.isn_usuario = ia.isn_profissional
           LEFT JOIN t_conselho cp ON cp.isn_conselho = prof.isn_conselho
           LEFT JOIN t_clinica c ON c.isn_clinica = ia.isn_clinica
           WHERE ia.isn_internacao = %s
           ORDER BY ia.dat_cadastro DESC""",
        (isn_internacao,)
    )


def relatorios_alta_programada(isns_internacao):
    """{isn_internacao: {"tem_relatorio", "alta_programada"}} do relatorio
    de alta mais recente e nao cancelado de cada internacao (sem relatorio:
    tem_relatorio False). Consulta em lote; None se o Integra falhar (nao da
    para saber - sem alerta)."""
    isns = sorted({int(i) for i in isns_internacao if i})
    if not isns:
        return {}
    try:
        linhas = db.query_integra(
            """SELECT DISTINCT ON (ia.isn_internacao) ia.isn_internacao, ia.dat_programada
               FROM t_internacao_alta ia
               WHERE ia.isn_internacao = ANY(%s) AND ia.dat_cancelamento IS NULL
               ORDER BY ia.isn_internacao, ia.dat_cadastro DESC""",
            (isns,)
        )
    except (db.BancoIndisponivel, psycopg2.Error) as exc:
        db.descartar_transacao()
        print(f"[aviso] relatorio de alta indisponivel: {exc}".strip())
        return None
    mapa = {isn: {"tem_relatorio": False, "alta_programada": None} for isn in isns}
    for r in linhas:
        mapa[int(r["isn_internacao"])] = {"tem_relatorio": True, "alta_programada": _so_data(r["dat_programada"])}
    return mapa


def relatorio_alta_programada(isn_internacao):
    """Relatorio de alta de uma internacao (ver relatorios_alta_programada);
    None sem internacao ou com o Integra indisponivel."""
    if not isn_internacao:
        return None
    mapa = relatorios_alta_programada([isn_internacao])
    return None if mapa is None else mapa.get(int(isn_internacao))


def anexar_situacao_alta(linhas, campo_alta="data_alta", campo_isn="isn_internacao"):
    """Preenche 'situacao_alta' (ver situacao_alta_relatorio) e
    'alta_programada' nas listas (SOP, Contas Medicas, Altas, busca de
    internacoes). So consulta as linhas com alta; nunca derruba a lista."""
    com_alta = [r for r in linhas if r.get(campo_alta) and r.get(campo_isn)]
    mapa = relatorios_alta_programada(r[campo_isn] for r in com_alta) if com_alta else {}
    for r in linhas:
        relatorio = None
        if mapa is not None and r.get(campo_alta) and r.get(campo_isn):
            relatorio = mapa.get(int(r[campo_isn]))
        r["situacao_alta"] = situacao_alta_relatorio(r.get(campo_alta), relatorio)
        r["alta_programada"] = (relatorio or {}).get("alta_programada")
    return linhas


def situacao_alta_relatorio(data_alta, relatorio):
    """Alerta da Data de Alta (Dados do Prontuario): "sem_relatorio" (sem
    relatorio de alta - vermelho), "diferente" (alta diferente da alta
    programada do relatorio, ou relatorio sem data programada - amarelo) ou
    None (sem alta, alta igual a programada ou sem como saber)."""
    data_alta = _so_data(data_alta)
    if not data_alta or relatorio is None:
        return None
    if not relatorio["tem_relatorio"]:
        return "sem_relatorio"
    return "diferente" if relatorio["alta_programada"] != data_alta else None


def contagens_aih_relatorio_alta(isns_internacao):
    """{isn_internacao: {"aih_total", "relatorio_alta_total"}}: quantidade de
    AIH (t_admissao, por isn_admissao) e de relatorios de alta (t_internacao_alta,
    inclusive os cancelados - dat_cancelamento preenchido) de cada internacao.
    Consulta em lote."""
    isns = sorted({int(i) for i in isns_internacao if i})
    if not isns:
        return {}
    aih = db.query_integra(
        """SELECT isn_internacao, COUNT(DISTINCT isn_admissao) AS total
           FROM t_admissao
           WHERE isn_internacao = ANY(%s)
           GROUP BY isn_internacao""",
        (isns,)
    )
    relatorio_alta = db.query_integra(
        """SELECT isn_internacao, COUNT(*) AS total
           FROM t_internacao_alta
           WHERE isn_internacao = ANY(%s)
           GROUP BY isn_internacao""",
        (isns,)
    )
    mapa = {isn: {"aih_total": 0, "relatorio_alta_total": 0} for isn in isns}
    for r in aih:
        mapa[int(r["isn_internacao"])]["aih_total"] = int(r["total"])
    for r in relatorio_alta:
        mapa[int(r["isn_internacao"])]["relatorio_alta_total"] = int(r["total"])
    return mapa


def calcular_idade(nascimento, referencia):
    """Idade entre 'nascimento' e 'referencia' (ambos date) em anos, meses e dias."""
    if not nascimento or not referencia or referencia < nascimento:
        return None

    anos = referencia.year - nascimento.year
    meses = referencia.month - nascimento.month
    dias = referencia.day - nascimento.day

    if dias < 0:
        meses -= 1
        mes_anterior = referencia.month - 1 or 12
        ano_mes_anterior = referencia.year if referencia.month > 1 else referencia.year - 1
        dias += calendar.monthrange(ano_mes_anterior, mes_anterior)[1]
    if meses < 0:
        anos -= 1
        meses += 12

    return {"anos": anos, "meses": meses, "dias": dias}


def listar_exames_internacao(isn_internacao):
    """Exames solicitados durante a internacao (por isn_internacao), com o
    nome do exame, clinica onde foi solicitado, solicitante e profissional
    que realizou (nome, conselho e numero)."""
    if not isn_internacao:
        return []
    return db.query_integra(
        """SELECT es.isn_exame, ex.dsc_exame,
                  es.dat_solicitacao, es.dat_agendamento,
                  es.dat_realizacao, es.dat_cancelamento,
                  es.isn_clinica, c.dsc_clinica,
                  TRIM(sol.dsc_usuario) AS solicitante_nome,
                  TRIM(sol.num_conselho::text) AS solicitante_num_conselho,
                  TRIM(csol.cod_conselho::text) AS solicitante_conselho,
                  TRIM(real.dsc_usuario) AS realizacao_nome,
                  TRIM(real.num_conselho::text) AS realizacao_num_conselho,
                  TRIM(creal.cod_conselho::text) AS realizacao_conselho
           FROM t_exame_solic es
           LEFT JOIN t_exame ex ON ex.isn_exame = es.isn_exame
           LEFT JOIN t_clinica c ON c.isn_clinica = es.isn_clinica
           LEFT JOIN t_profissional sol ON sol.isn_usuario = es.isn_profissional
           LEFT JOIN t_conselho csol ON csol.isn_conselho = sol.isn_conselho
           LEFT JOIN t_profissional real ON real.isn_usuario = es.isn_prof_realizou
           LEFT JOIN t_conselho creal ON creal.isn_conselho = real.isn_conselho
           WHERE es.isn_internacao = %s
           ORDER BY es.dat_solicitacao DESC""",
        (isn_internacao,)
    )


def listar_exames_pendencia_internacao(isn_internacao):
    """Exames (nao cancelados) da internacao, com classificacao, para
    preencher o registro de pendencia (ver listar_exames_internacao, que ja
    traz solicitante e profissional que realizou)."""
    exames = [ex for ex in listar_exames_internacao(isn_internacao) if not ex.get("dat_cancelamento")]
    mapa = mapa_classificacao_exames(ex.get("isn_exame") for ex in exames)
    for ex in exames:
        isn = ex.get("isn_exame")
        ex["classificacao"] = mapa.get(int(isn)) if isn is not None else None
    return exames


def mapa_classificacao_exames(isns_exame):
    """{isn_exame: nome da classificacao}, lido de painel.exame_classificacao
    + painel.classificacao_exame (schema separado, no mesmo banco do sistema
    hospitalar). E so um rotulo informativo: se o schema painel nao existir
    ou faltar permissao de leitura, degrada para 'sem classificacao' em vez
    de quebrar a tela de exames."""
    isns = sorted({int(i) for i in isns_exame if i is not None})
    if not isns:
        return {}
    try:
        rows = db.query_integra(
            """SELECT ec.isn_exame, ce.nome
               FROM painel.exame_classificacao ec
               JOIN painel.classificacao_exame ce ON ce.id = ec.classificacao_id
               WHERE ec.isn_exame = ANY(%s)""",
            (isns,)
        )
    except ERROS_TABELA_OPCIONAL as exc:
        print(f"[aviso] classificacao de exames indisponivel: {exc.pgerror or exc}".strip())
        return {}
    return {int(r["isn_exame"]): r["nome"] for r in rows}


def isns_exames_relatorio():
    """isn_exame dos exames marcados na tela Exames para sair no relatorio
    de Contas Medicas (conjunto vazio = nenhum marcado ainda)."""
    return {int(r["isn_exame"]) for r in db.query("SELECT isn_exame FROM exame_relatorio")}


def exames_para_resumo(exames, marcados):
    """Exames do historico que entram no Resumo de Exames: so os marcados na
    tela Exames, sem data de cancelamento e nao desmarcados em Procedimentos
    Especiais (ver marcar_confirmacao_especiais; o historico continua
    mostrando todos, inclusive os cancelados)."""
    return [
        ex for ex in exames
        if not ex.get("dat_cancelamento") and ex.get("confirmado", True)
        and ex.get("isn_exame") is not None and int(ex["isn_exame"]) in marcados
    ]


# Confirmacao em Procedimentos Especiais: tudo vem marcado; so os
# desmarcados sao gravados (prontuario_especiais_desmarcados) e saem das
# contagens (Resumo de Exames / Resumo de Prescricao) da analise e dos
# relatorios.
TIPOS_CONFIRMACAO_ESPECIAIS = ("exame", "prescricao")
# Situacoes em que a confirmacao fica so para consulta (como os demais
# botoes de edicao da analise).
STATUS_SEM_CONFIRMACAO_ESPECIAIS = ("finalizado", "nac", "nao_faturado")


def chave_confirmacao_exame(ex):
    """Identifica um exame solicitado: exame + data/hora da solicitacao."""
    data = ex.get("dat_solicitacao")
    return f"{ex.get('isn_exame')}|{data.isoformat() if hasattr(data, 'isoformat') else data or ''}"


def chave_confirmacao_prescricao(p):
    return str(p.get("isn_prescricao_pep"))


def marcar_confirmacao_especiais(prontuario_id, exames, prescricoes):
    """Preenche "chave_confirmacao" e "confirmado" (False = desmarcado em
    Procedimentos Especiais) em cada exame e prescricao, no lugar."""
    desmarcados = {(r["tipo"], r["chave"]) for r in db.query(
        "SELECT tipo, chave FROM prontuario_especiais_desmarcados WHERE prontuario_id = %s", (prontuario_id,))}
    for tipo, itens, chave_de in (("exame", exames, chave_confirmacao_exame),
                                  ("prescricao", prescricoes, chave_confirmacao_prescricao)):
        for item in itens:
            item["chave_confirmacao"] = chave_de(item)
            item["confirmado"] = (tipo, item["chave_confirmacao"]) not in desmarcados


def exames_para_relatorio(exames, resumo_exames, marcados):
    """Exames que vao para o relatorio: o historico so com os marcados e nao
    cancelados (ver exames_para_resumo) e o resumo (que ja sai so com eles)
    sem os exames zerados; classificacao que fica sem exame some."""
    resumo = []
    for grupo in resumo_exames:
        itens = [ex for ex in grupo["exames"] if (ex.get("quantidade") or 0) > 0]
        if itens:
            resumo.append({**grupo, "exames": itens, "quantidade": sum(ex["quantidade"] for ex in itens)})
    return exames_para_resumo(exames, marcados), resumo


def exames_inseridos_resumo(prontuario_id, exames_por_competencia, marcados, linhas=None):
    """{competencia: [exame]} com os exames inseridos manualmente no Resumo de
    Exames (botao "Inserir Exame") que ainda estao marcados na tela Exames e
    nao aparecem no historico (ja filtrado) daquela competencia. Cada exame
    vem no mesmo formato do historico (isn_exame, dsc_exame, classificacao),
    com inserido=True; a quantidade vem do ajuste salvo. linhas: as linhas
    {competencia, isn_exame} inseridas, se quem chama ja as leu (ver
    valores_salvos_competencias)."""
    if linhas is None:
        linhas = db.query(
            """SELECT competencia, isn_exame FROM prontuario_competencia_exame_quantidade
               WHERE prontuario_id = %s AND inserido = TRUE""",
            (prontuario_id,)
        )
    linhas = [l for l in linhas if int(l["isn_exame"]) in marcados]
    if not linhas:
        return {}
    isns = sorted({int(l["isn_exame"]) for l in linhas})
    nomes = {int(r["isn_exame"]): r["dsc_exame"] for r in db.query_integra(
        "SELECT isn_exame, TRIM(dsc_exame) AS dsc_exame FROM t_exame WHERE isn_exame = ANY(%s)", (isns,))}
    classificacoes = mapa_classificacao_exames(isns)
    resultado = {}
    for l in linhas:
        isn = int(l["isn_exame"])
        ja_no_historico = any(
            ex.get("isn_exame") is not None and int(ex["isn_exame"]) == isn
            for ex in exames_por_competencia.get(l["competencia"], []))
        if ja_no_historico:
            continue
        resultado.setdefault(l["competencia"], []).append({
            "isn_exame": isn, "dsc_exame": nomes.get(isn) or f"Exame {isn}",
            "classificacao": classificacoes.get(isn), "inserido": True,
        })
    return resultado


# Codigo SIGTAP no nome do exame, entre parenteses: "HEMOGRAMA (02.02.02.038-0)"
# ou "(0202020380)". Vale o ultimo parentese com exatamente 10 digitos.
_RE_CODIGO_EXAME = re.compile(r"\(\s*((?:\d[\s.\-]*){10})\)")


def codigo_sigtap_do_exame(nome):
    """Codigo SIGTAP (10 digitos) que esta entre parenteses no nome do exame
    (Cadastros > Exames), ou None."""
    for trecho in reversed(_RE_CODIGO_EXAME.findall(nome or "")):
        codigo = re.sub(r"\D", "", trecho)
        if len(codigo) == 10:
            return codigo
    return None


def anexar_quantidade_maxima_exames(competencias, prontuario):
    """Resumo de Exames (Analisar, Contas Medicas): em cada exame, o codigo
    SIGTAP do nome (codigo_sigtap), a Quantidade Maxima do procedimento na
    SIGTAP (quantidade_maxima, competencia do inicio da AIH; sem AIH, da
    internacao) e acima_maximo: a soma das quantidades de todos os exames do
    bloco com o mesmo codigo (nomes diferentes, mesmo codigo) maior que a
    maxima. Uma consulta por codigo/competencia; SIGTAP fora do ar = sem
    alerta."""
    pedidos = set()
    for comp in competencias:
        inicio = (comp.get("aih") or {}).get("inicio") or _so_data((prontuario or {}).get("data_internacao"))
        comp_sigtap = inicio.strftime("%Y%m") if inicio else None
        for grupo in comp.get("resumo_exames") or []:
            for ex in grupo["exames"]:
                ex["codigo_sigtap"] = codigo_sigtap_do_exame(ex.get("nome"))
                ex["codigo_sigtap_formatado"] = sigtap.formatar_codigo(ex["codigo_sigtap"]) if ex["codigo_sigtap"] else None
                ex["_competencia_sigtap"] = comp_sigtap
                ex["quantidade_maxima"] = None
                ex["acima_maximo"] = False
                if ex["codigo_sigtap"]:
                    pedidos.add((ex["codigo_sigtap"], comp_sigtap))
    maximos = {}
    if pedidos:
        try:
            maximos = sigtap.quantidades_maximas(pedidos)
        except (db.BancoIndisponivel, sigtap.SigtapIndisponivel, psycopg2.Error):
            maximos = {}
    for comp in competencias:
        # Exames com nomes diferentes e o mesmo codigo contam juntos (soma
        # dentro do bloco/AIH, mesmo em classificacoes diferentes).
        por_codigo = {}
        for grupo in comp.get("resumo_exames") or []:
            for ex in grupo["exames"]:
                if ex["codigo_sigtap"]:
                    por_codigo.setdefault(ex["codigo_sigtap"], []).append(ex)
        for grupo in comp.get("resumo_exames") or []:
            for ex in grupo["exames"]:
                maximo = maximos.get((ex["codigo_sigtap"], ex.pop("_competencia_sigtap"))) if ex["codigo_sigtap"] else None
                mesmos = por_codigo.get(ex["codigo_sigtap"], [ex])
                total = sum(e.get("quantidade") or 0 for e in mesmos)
                ex["quantidade_maxima"] = maximo
                ex["exames_mesmo_codigo"] = len(mesmos)
                ex["quantidade_total_codigo"] = total
                ex["acima_maximo"] = maximo is not None and total > maximo
    return competencias


CAMPOS_DATA_EXAME = ("dat_realizacao", "dat_solicitacao")


def resumir_exames_por_classificacao(exames, overrides=None, quebra=(), salvos_mes=None, info=None):
    """Agrupa a lista de exames (ja com 'classificacao' anexada por quem
    chamou, ver mapa_classificacao_exames) pela classificacao. Dentro de
    cada classificacao, resume por exame (chave isn_exame), contando quantas
    vezes cada um aparece no historico (sem trazer datas individuais).
    'overrides' (opcional) e um dict isn_exame -> quantidade, usado na
    analise de Contas Medicas para permitir ajuste manual da contagem.
    Exames de "quebra" (isn_exame com Quebra por competencia na tela Exames)
    saem em uma linha por mes (da realizacao; sem ela, da solicitacao), com
    os campos de info(mes) e o ajuste salvo do mes (salvos_mes(mes)); os
    inseridos manualmente ficam numa linha so."""
    overrides = overrides or {}
    grupos = {}
    for ex in exames:
        classificacao = ex.get("classificacao") or "Sem classificação"
        nome_exame = ex["dsc_exame"] or "Sem nome"
        isn_exame = ex.get("isn_exame")
        mes = None
        if quebra and isn_exame is not None and int(isn_exame) in quebra and not ex.get("inserido"):
            mes = mes_da_linha(ex, CAMPOS_DATA_EXAME)
        chave = (isn_exame if isn_exame is not None else nome_exame, mes)
        contagem_exames = grupos.setdefault(classificacao, {})
        linha = contagem_exames.setdefault(chave, {"isn_exame": isn_exame, "nome": nome_exame, "quantidade": 0,
                                                   "inserido": bool(ex.get("inserido")), "_mes": mes})
        linha["quantidade"] += 1

    resultado = []
    for classificacao, contagem_exames in grupos.items():
        exames_resumidos = list(contagem_exames.values())
        for r in exames_resumidos:
            mes = r.pop("_mes")
            if mes:
                salvos = salvos_mes(mes) if salvos_mes else {}
                if r["isn_exame"] is not None and r["isn_exame"] in salvos:
                    r["quantidade"] = salvos[r["isn_exame"]]
                r.update(info(mes) if info else info_mes(mes))
            elif r["isn_exame"] is not None and r["isn_exame"] in overrides:
                r["quantidade"] = overrides[r["isn_exame"]]
        exames_resumidos.sort(key=lambda r: (r["nome"], r.get("mes") or ""))
        resultado.append({
            "nome": classificacao,
            "quantidade": sum(r["quantidade"] for r in exames_resumidos),
            "exames": exames_resumidos,
        })
    return sorted(resultado, key=lambda r: r["nome"])


def iniciar_analise(prontuario_id, etapa):
    """Abre uma sessao de analise (SOP ou Contas Medicas) para o usuario
    logado, se ainda nao houver uma em aberto para este prontuario/etapa."""
    aberta = db.query(
        "SELECT id FROM analises_prontuario WHERE prontuario_id = %s AND etapa = %s AND data_fim IS NULL",
        (prontuario_id, etapa), fetchone=True
    )
    if aberta:
        return
    db.execute(
        "INSERT INTO analises_prontuario (prontuario_id, usuario_id, etapa) VALUES (%s,%s,%s)",
        (prontuario_id, session["usuario_id"], etapa)
    )


def encerrar_analises_abertas(prontuario_id):
    """Fecha qualquer sessao de analise em aberto deste prontuario - chamado
    sempre que ele e movido (avanca, e devolvido ou e finalizado)."""
    db.execute(
        "UPDATE analises_prontuario SET data_fim = NOW() WHERE prontuario_id = %s AND data_fim IS NULL",
        (prontuario_id,)
    )


TIPO_DIARIA_NAO_CLASSIFICADO = "Não classificado"


# Idade (anos completos ate a alta) a partir da qual vale o
# "Cod. 60+" das diarias no lugar do codigo normal.
IDADE_CODIGO_60 = 60


def paciente_60_ou_mais(dat_nascimento, data_alta):
    """True se o paciente completou 60 anos ate a alta (inclusive no dia).
    data_alta None = ainda internado: conta ate hoje. Depois da alta (ou do
    obito) a idade para de contar, e o codigo nao muda ao reimprimir o
    relatorio. Sem nascimento: False."""
    def so_data(valor):
        return valor.date() if isinstance(valor, datetime) else valor
    idade = calcular_idade(so_data(dat_nascimento), so_data(data_alta) or date.today())
    return bool(idade) and idade["anos"] >= IDADE_CODIGO_60


def codigo_da_diaria(codigos, idoso):
    """{"codigo", "codigo_e_60"} que vale para o paciente: o codigo_60 no
    lugar do codigo quando ele tem 60 anos ou mais e o codigo_60 esta
    cadastrado; senao o codigo normal."""
    usa_60 = bool(idoso and codigos.get("codigo_60"))
    return {"codigo": codigos["codigo_60"] if usa_60 else codigos.get("codigo"), "codigo_e_60": usa_60}


def codigos_diaria_acompanhante():
    """Codigos {codigo, codigo_60} da diaria de acompanhante (tela Clinicas)
    e a caixa quebra_competencia."""
    return db.query("SELECT codigo, codigo_60, quebra_competencia FROM diaria_acompanhante_config WHERE id = 1",
                    fetchone=True) or {"codigo": None, "codigo_60": None, "quebra_competencia": False}


# Permanencia Maior (tela Clinicas, Tipos de Diaria): entra nas diarias de
# internacao da AIH quando as diarias das clinicas com acompanhante passam do
# dobro da Media de Permanencia do procedimento da AIH (o realizado; sem ele,
# o solicitado); a quantidade e o que passar do dobro.
PERMANENCIA_MAIOR_NOME = "Permanência Maior"


def codigos_permanencia_maior():
    """Codigos {codigo, codigo_60} da Permanencia Maior (tela Clinicas)."""
    return db.query("SELECT codigo, codigo_60 FROM permanencia_maior_config WHERE id = 1",
                    fetchone=True) or {"codigo": None, "codigo_60": None}


def dias_permanencia_maior(dias_acompanhante, media):
    """Diarias de Permanencia Maior: o que passar de 2x a media (0 se nao passar)."""
    if media is None:
        return 0
    return max(0, (dias_acompanhante or 0) - 2 * media)


def procedimentos_permanencia_aihs(prontuario_id):
    """{chave do bloco "AIH<id>": {"codigo", "rotulo", "competencia"}} com o
    procedimento de cada AIH que vale para a Permanencia Maior: o realizado
    ou, sem ele, o solicitado (competencia SIGTAP = mes da internacao)."""
    resultado = {}
    for a in db.query(
            """SELECT id, data_internacao, proc_solicitado_codigo, proc_solicitado_nome,
                      proc_realizado_codigo, proc_realizado_nome
               FROM prontuario_aihs WHERE prontuario_id = %s""", (prontuario_id,)):
        campo = "proc_realizado" if a.get("proc_realizado_codigo") else "proc_solicitado"
        codigo = a.get(f"{campo}_codigo")
        if not codigo:
            continue
        resultado[f"AIH{a['id']}"] = {
            "codigo": codigo, "tipo": "realizado" if campo == "proc_realizado" else "solicitado",
            "rotulo": f"{sigtap.formatar_codigo(codigo)} - {a.get(f'{campo}_nome') or ''}".strip(" -"),
            "competencia": a["data_internacao"].strftime("%Y%m") if a.get("data_internacao") else None,
        }
    return resultado


def medias_permanencia_seguro(pedidos):
    """sigtap.medias_permanencia sem derrubar a analise se a SIGTAP estiver
    fora do ar (sem media = sem Permanencia Maior)."""
    try:
        return sigtap.medias_permanencia(pedidos)
    except (db.BancoIndisponivel, sigtap.SigtapIndisponivel, psycopg2.Error) as exc:
        print(f"[aviso] media de permanencia indisponivel (SIGTAP): {exc}".strip())
        return {}


def mapa_tipos_diaria_clinica(isns_clinica):
    """Busca, para cada isn_clinica informado, o tipo de diaria cadastrado
    (ver tela Clinicas). Retorna um dict isn_clinica -> {"tipo_diaria_id",
    "nome", "acompanhante", "codigo", "codigo_60"}."""
    isns = [int(i) for i in isns_clinica if i is not None]
    if not isns:
        return {}
    linhas = db.query(
        """SELECT ctd.isn_clinica, td.id AS tipo_diaria_id, td.nome, td.acompanhante,
                  td.codigo, td.codigo_60
           FROM clinica_tipo_diaria ctd
           JOIN tipos_diaria_clinica td ON td.id = ctd.tipo_diaria_id
           WHERE ctd.isn_clinica = ANY(%s)""",
        (isns,)
    )
    return {int(l["isn_clinica"]): {"tipo_diaria_id": l["tipo_diaria_id"], "nome": l["nome"],
                                     "acompanhante": l["acompanhante"], "codigo": l["codigo"],
                                     "codigo_60": l["codigo_60"]} for l in linhas}


def quantidades_evolucao_salvas(prontuario_id):
    """Ajustes salvos no Resumo de Evolução: {competencia: {palavra_chave_id: quantidade}}."""
    salvos = {}
    for l in db.query(
            """SELECT competencia, palavra_chave_id, quantidade
               FROM prontuario_competencia_evolucao_quantidade WHERE prontuario_id = %s""",
            (prontuario_id,)):
        salvos.setdefault(l["competencia"], {})[l["palavra_chave_id"]] = l["quantidade"]
    return salvos


def quantidades_itens_salvas(prontuario_id):
    """Hemocomponentes/Cateter salvos: {competencia: {codigo: quantidade}}."""
    salvos = {}
    for l in db.query(
            """SELECT competencia, codigo, quantidade FROM prontuario_competencia_item_quantidade
               WHERE prontuario_id = %s""", (prontuario_id,)):
        salvos.setdefault(l["competencia"], {})[l["codigo"]] = l["quantidade"]
    return salvos


def itens_datados_do_prontuario(prontuario_id, item_id=None):
    """Estomaterapia/Hemodialise do prontuario (ou so uma inclusao), com a
    data em dd/mm/aaaa e AAAA-MM-DD (modal de edicao)."""
    filtro = " AND id = %s" if item_id else ""
    rows = db.query(
        "SELECT id, grupo, codigo, data, quantidade FROM prontuario_item_datado WHERE prontuario_id = %s"
        + filtro + " ORDER BY data, id",
        (prontuario_id, item_id) if item_id else (prontuario_id,))
    for r in rows:
        r["data_br"] = data_br(r["data"])
        r["data_iso"] = r["data"].isoformat()
    return rows


def resumir_evolucao_por_palavra_chave(evolucoes):
    """Agrupa as evolucoes (ja marcadas, ver marcar_evolucoes_palavra_chave)
    pela palavra-chave encontrada, contando quantas evolucoes tem cada uma
    (uma evolucao com mais de uma palavra-chave conta em cada uma delas).
    So entram evolucoes com alguma palavra-chave encontrada."""
    grupos = {}
    for ev in evolucoes:
        for pc in ev.get("palavras_chave") or []:
            linha = grupos.setdefault(pc["id"], {
                "palavra_chave_id": pc["id"], "palavra": pc["palavra"], "conselho": pc["conselho"],
                "codigo": pc.get("codigo"), "quantidade": 0,
            })
            linha["quantidade"] += 1
    return sorted(grupos.values(), key=lambda r: (r["conselho"], r["palavra"]))


def ajustes_dias_internacao(prontuario_id):
    """Dias de Internacao da analise, por competencia: tipos de diaria com a
    caixa de confirmacao desmarcada {competencia: {tipo_diaria_id}} e a linha
    de faturamento {competencia: {permanencia_maior (ajustada, None =
    calculada), acompanhante_confirmado, permanencia_maior_confirmado}}."""
    desmarcados = {}
    for l in db.query(
            """SELECT competencia, tipo_diaria_id FROM prontuario_competencia_dias_tipo
               WHERE prontuario_id = %s AND NOT confirmado""", (prontuario_id,)):
        desmarcados.setdefault(l["competencia"], set()).add(l["tipo_diaria_id"])
    faturamento = {l["competencia"]: l for l in db.query(
        """SELECT competencia, permanencia_maior, acompanhante_confirmado, permanencia_maior_confirmado
           FROM prontuario_competencia_faturamento WHERE prontuario_id = %s""", (prontuario_id,))}
    return desmarcados, faturamento


def valores_salvos_competencias(prontuario_id):
    """Ajustes salvos na analise de Contas Medicas, por competencia, numa
    consulta so (as tabelas tem chave primaria comecando por prontuario_id):
    (dias por tipo de diaria, quantidade por exame, quantidade por
    palavra-chave de prescricao, linhas dos exames inseridos, diaria de
    acompanhante ajustada {competencia: dias}, palavras-chave de prescricao
    incluidas manualmente [{competencia, palavra_chave_id}]). As chaves
    "<bloco>@AAAA-MM" sao os ajustes de um mes (quebra por competencia)."""
    linhas = db.query(
        """SELECT 'dias' AS tipo, competencia, tipo_diaria_id::bigint AS chave, dias AS valor, FALSE AS inserido
           FROM prontuario_competencia_dias_tipo WHERE prontuario_id = %(p)s
           UNION ALL
           SELECT 'exame', competencia, isn_exame, quantidade, inserido
           FROM prontuario_competencia_exame_quantidade WHERE prontuario_id = %(p)s
           UNION ALL
           SELECT 'prescricao', competencia, palavra_chave_id::bigint, quantidade, inserido
           FROM prontuario_competencia_prescricao_quantidade WHERE prontuario_id = %(p)s
           UNION ALL
           SELECT 'acompanhante', competencia, 0, diaria_acompanhante, FALSE
           FROM prontuario_competencia_faturamento
           WHERE prontuario_id = %(p)s AND diaria_acompanhante IS NOT NULL""",
        {"p": prontuario_id}
    )
    dias, exames, prescricao, inseridos, acompanhante, inseridos_prescricao = {}, {}, {}, [], {}, []
    destino = {"dias": dias, "exame": exames, "prescricao": prescricao}
    for l in linhas:
        if l["tipo"] == "acompanhante":
            acompanhante[l["competencia"]] = l["valor"]
            continue
        destino[l["tipo"]].setdefault(l["competencia"], {})[int(l["chave"])] = l["valor"]
        if l["tipo"] == "exame" and l["inserido"]:
            inseridos.append({"competencia": l["competencia"], "isn_exame": int(l["chave"])})
        if l["tipo"] == "prescricao" and l["inserido"]:
            inseridos_prescricao.append({"competencia": l["competencia"], "palavra_chave_id": int(l["chave"])})
    return dias, exames, prescricao, inseridos, acompanhante, inseridos_prescricao


def somar_dias_por_tipo_diaria(historico_leitos, mapa_tipos=None, idoso=False):
    """Soma os dias de internacao (dias_clinica) do historico agrupando por
    tipo de diaria cadastrado para cada clinica (ver tela Clinicas). Clinicas
    sem tipo cadastrado caem num grupo "Nao classificado". Retorna uma lista
    de linhas {tipo_diaria_id, nome, acompanhante, dias, codigo, codigo_e_60},
    com o codigo ja trocado pelo de 60+ se 'idoso', ordenada por nome
    (nao classificado por ultimo). mapa_tipos: o de mapa_tipos_diaria_clinica,
    se quem chama ja o leu (ex.: uma vez para todas as competencias)."""
    if mapa_tipos is None:
        mapa_tipos = mapa_tipos_diaria_clinica(h["isn_clinica"] for h in historico_leitos)
    dias_por_tipo = {}
    for h in historico_leitos:
        dias = h["dias_clinica"] or 0
        isn = int(h["isn_clinica"]) if h.get("isn_clinica") is not None else None
        tipo = mapa_tipos.get(isn)
        if tipo:
            chave = tipo["tipo_diaria_id"]
            linha = dias_por_tipo.setdefault(chave, {
                "tipo_diaria_id": chave, "nome": tipo["nome"], "acompanhante": tipo["acompanhante"], "dias": 0,
                **codigo_da_diaria(tipo, idoso),
            })
        else:
            linha = dias_por_tipo.setdefault(None, {
                "tipo_diaria_id": None, "nome": TIPO_DIARIA_NAO_CLASSIFICADO, "acompanhante": False, "dias": 0,
                "codigo": None, "codigo_e_60": False,
            })
        linha["dias"] += dias
    return sorted(dias_por_tipo.values(), key=lambda r: (r["tipo_diaria_id"] is None, r["nome"]))


def normalizar_busca(texto):
    """Minusculo, sem acentos e sem espacos nas pontas (para comparar nomes)."""
    texto = unicodedata.normalize("NFD", str(texto or ""))
    return "".join(c for c in texto if not unicodedata.combining(c)).lower().strip()


# Mesma ideia no SQL: tira os acentos (minusculos e maiusculos, pois lower()
# nao converte letras acentuadas quando o banco usa locale C) e o ILIKE cuida
# da caixa.
SQL_ACENTOS_DE = "áàâãäéèêëíìîïóòôõöúùûüçñÁÀÂÃÄÉÈÊËÍÌÎÏÓÒÔÕÖÚÙÛÜÇÑ"
SQL_ACENTOS_PARA = "aaaaaeeeeiiiiooooouuuucnAAAAAEEEEIIIIOOOOOUUUUCN"


def sql_sem_acento(expressao):
    return f"translate({expressao}, '{SQL_ACENTOS_DE}', '{SQL_ACENTOS_PARA}')"


def filtrar_altas_por_busca(altas, nome=None, numero=None, data_inicio=None, data_fim=None):
    """Aplica na lista de Altas os mesmos filtros do topo da tela do SOP
    (nome, numero do prontuario e periodo da internacao)."""
    nome = normalizar_busca(nome)
    numero = normalizar_busca(numero)
    resultado = []
    for a in altas:
        if nome and nome not in normalizar_busca(a.get("paciente_nome")):
            continue
        if numero and numero not in normalizar_busca(a.get("num_prontuario")):
            continue
        data = a.get("dat_internacao")
        if isinstance(data, datetime):
            data = data.date()
        if (data_inicio or data_fim) and data is None:
            continue
        if data_inicio and data < data_inicio:
            continue
        if data_fim and data > data_fim:
            continue
        resultado.append(a)
    return resultado


# Colunas da aba Altas do SOP que podem ordenar a lista (seta no cabecalho).
CAMPOS_ORDEM_ALTAS = ("isn_internacao", "num_prontuario", "paciente_nome", "unidade_nome", "dat_internacao",
                      "dat_alta", "dsc_destino", "dsc_motivo_alta", "horas_uteis_desde_alta", "dias_desde_alta")


def _chave_ordem_alta(valor):
    """Chave comparavel de um campo da alta: numeros (inclusive texto so de
    digitos, como o no do prontuario) antes de datas e de textos; texto sem
    diferenciar maiusculas/acentos."""
    if isinstance(valor, str):
        texto = valor.strip()
        if texto.isdigit():
            return (0, int(texto), "")
        return (2, 0, normalizar_busca(texto))
    if isinstance(valor, (datetime, date, dtime)):
        return (1, 0, valor.isoformat())
    return (0, valor, "")


def ordenar_altas(altas, campo, decrescente=False):
    """Altas ordenadas pelo campo (CAMPOS_ORDEM_ALTAS); vazios sempre no fim.
    A alta usa tambem a hora (hor_alta). Ordem estavel."""
    def valor(a):
        v_ = a.get(campo)
        return None if v_ is None or (isinstance(v_, str) and not v_.strip()) else v_

    def chave(a):
        base = _chave_ordem_alta(valor(a))
        if campo == "dat_alta":
            return base + (str(a.get("hor_alta") or ""),)
        return base

    com_valor = [a for a in altas if valor(a) is not None]
    vazios = [a for a in altas if valor(a) is None]
    return sorted(com_valor, key=chave, reverse=decrescente) + vazios


def dentro_do_filtro_prazo(dias, filtro):
    """Verifica se 'dias' (dias desde a alta) cai na faixa escolhida no filtro
    de prazo, usando as mesmas faixas da etiqueta colorida (badgeDiasAlta)."""
    if dias is None:
        return False
    if filtro == "30":
        return dias <= 30
    if filtro == "60":
        return 30 < dias <= 60
    if filtro == "80":
        return 60 < dias <= 80
    if filtro == "90":
        return 80 < dias <= 90
    if filtro == "90+":
        return dias > 90
    return True


# Resultado da consulta de altas ao sistema hospitalar, reaproveitado por
# alguns segundos (a lista e paginada no navegador e cada pagina chamava a
# consulta inteira de novo). A chave inclui o "estado" dos prontuarios ja
# registrados, entao registrar uma alta invalida o cache na hora.
_CACHE_ALTAS = {"chave": None, "expira": 0.0, "linhas": None, "falha": None, "falha_expira": 0.0}
CACHE_ALTAS_SEGUNDOS = 60
# Depois de uma falha (consulta lenta/conexao instavel), espera um pouco antes
# de tentar de novo, em vez de repetir a consulta pesada a cada requisicao.
CACHE_ALTAS_FALHA_SEGUNDOS = 15


def _consultar_altas_integra(importadas):
    """Ultimo leito de cada internacao com alta valida, ainda nao registrada.
    A consulta pesada (filtro + DISTINCT ON + LIMIT) roda so sobre
    t_internacao_leito/t_internacao; paciente, clinica, destino, motivo e
    primeira entrada sao buscados depois, apenas para as linhas exibidas.

    As ja importadas sao excluidas ANTES do DISTINCT ON (nao depois), para
    o sort pesado nao processar leitos que ja vao ser descartados.

    "primeira_entrada" (1a entrada da internacao) e "dsc_motivo_alta" NAO
    vem mais como subconsulta correlacionada (rodava 1x por linha, ate 500x,
    em t_internacao_leito/t_internacao_alta sem indice por isn_internacao) -
    agora sao 2 consultas em lote, feitas 1x so para todas as linhas."""
    pendentes = db.query_integra(
        """WITH ultimas AS (
               SELECT DISTINCT ON (il.isn_internacao)
                      il.isn_internacao_leito, il.isn_internacao, il.isn_clinica,
                      il.dat_internacao, il.dat_alta, il.hor_alta, il.isn_destino,
                      i.isn_paciente
               FROM t_internacao_leito il
               JOIN t_internacao i ON i.isn_internacao = il.isn_internacao
               WHERE il.isn_destino = ANY(%s) AND il.dat_alta >= %s
                     AND i.isn_tipo_atendimento = 1
                     AND il.isn_clinica = ANY(%s)
                     AND il.isn_internacao_leito <> ALL(%s::BIGINT[])
               ORDER BY il.isn_internacao, il.isn_internacao_leito DESC
           ),
           pendentes AS (
               SELECT * FROM ultimas
               ORDER BY dat_alta ASC, hor_alta ASC
               LIMIT 500
           )
           SELECT pe.*,
                  d.dsc_destino, c.dsc_clinica AS unidade_nome,
                  p.num_prontuario, p.dsc_nome AS paciente_nome
           FROM pendentes pe
           JOIN t_paciente p ON p.isn_paciente = pe.isn_paciente
           LEFT JOIN t_clinica c ON c.isn_clinica = pe.isn_clinica
           LEFT JOIN t_destino d ON d.isn_destino = pe.isn_destino
           ORDER BY pe.dat_alta ASC, pe.hor_alta ASC""",
        (list(ALTAS_DESTINOS_VALIDOS), ALTAS_DATA_INICIO, list(UNIDADES_PERMITIDAS), sorted(importadas))
    )

    primeiras = primeiras_entradas_internacao(r["isn_internacao_leito"] for r in pendentes)
    motivos = motivos_alta_internacao(r["isn_internacao"] for r in pendentes)
    for r in pendentes:
        r["primeira_entrada"] = primeiras.get(int(r["isn_internacao_leito"]))
        r["dsc_motivo_alta"] = motivos.get(int(r["isn_internacao"]))
    return pendentes


def motivos_alta_internacao(isns_internacao):
    """{isn_internacao: dsc_motivo_alta mais recente}. Consulta em lote
    (1x), em vez de 1 subconsulta por linha."""
    isns = sorted({int(i) for i in isns_internacao if i})
    if not isns:
        return {}
    rows = db.query_integra(
        """SELECT DISTINCT ON (ia.isn_internacao)
                  ia.isn_internacao, ma.dsc_motivo_alta
           FROM t_internacao_alta ia
           LEFT JOIN t_motivo_alta ma ON ma.isn_motivo_alta = ia.cod_tipo_alta
           WHERE ia.isn_internacao = ANY(%s)
           ORDER BY ia.isn_internacao, ia.dat_cadastro DESC""",
        (isns,)
    )
    return {int(r["isn_internacao"]): r["dsc_motivo_alta"] for r in rows}


def listar_pacientes_internados():
    """Pacientes atualmente internados: leito atual (dat_alta ainda NULL,
    ou seja, sem destino/alta registrada) de cada internacao real,
    com a clinica/enfermaria/leito atual e o total de dias internado
    (desde a primeira entrada desta internacao, que pode ter passado por
    mais de um leito/clinica)."""
    atuais = db.query_integra(
        """SELECT DISTINCT ON (il.isn_internacao)
                  il.isn_internacao, il.isn_internacao_leito, il.isn_clinica,
                  il.isn_enfermaria, il.isn_leito, i.isn_paciente
           FROM t_internacao_leito il
           JOIN t_internacao i ON i.isn_internacao = il.isn_internacao
           WHERE il.dat_alta IS NULL
                 AND i.isn_tipo_atendimento = 1
                 AND il.isn_clinica = ANY(%s)
           ORDER BY il.isn_internacao, il.isn_internacao_leito DESC
           LIMIT 500""",
        (list(UNIDADES_PERMITIDAS),)
    )
    if not atuais:
        return []

    primeiras = primeiras_entradas_internacao(r["isn_internacao_leito"] for r in atuais)

    isns_paciente = [int(a["isn_paciente"]) for a in atuais]
    pacientes = db.query_integra(
        "SELECT isn_paciente, num_prontuario, dsc_nome FROM t_paciente WHERE isn_paciente = ANY(%s)",
        (isns_paciente,)
    )
    mapa_paciente = {int(p["isn_paciente"]): p for p in pacientes}

    isns_clinica = sorted({int(a["isn_clinica"]) for a in atuais if a["isn_clinica"] is not None})
    mapa_clinica = mapa_nomes_unidades(isns_clinica)

    isns_enfermaria = sorted({int(a["isn_enfermaria"]) for a in atuais if a["isn_enfermaria"] is not None})
    enfermarias = db.query_integra(
        "SELECT isn_enfermaria, dsc_enfermaria FROM t_enfermaria WHERE isn_enfermaria = ANY(%s)",
        (isns_enfermaria,)
    ) if isns_enfermaria else []
    mapa_enfermaria = {int(e["isn_enfermaria"]): e["dsc_enfermaria"] for e in enfermarias}

    isns_leito = sorted({int(a["isn_leito"]) for a in atuais if a["isn_leito"] is not None})
    leitos = db.query_integra(
        "SELECT isn_leito, dsc_leito FROM t_leito WHERE isn_leito = ANY(%s)", (isns_leito,)
    ) if isns_leito else []
    mapa_leito = {int(l["isn_leito"]): l["dsc_leito"] for l in leitos}

    mapa_contagens = contagens_aih_relatorio_alta(a["isn_internacao"] for a in atuais)

    hoje = date.today()
    resultado = []
    for a in atuais:
        paciente = mapa_paciente.get(int(a["isn_paciente"]), {})
        primeira_entrada = primeiras.get(int(a["isn_internacao_leito"]))
        contagens = mapa_contagens.get(int(a["isn_internacao"]), {})
        resultado.append({
            "isn_internacao": int(a["isn_internacao"]),
            "num_prontuario": paciente.get("num_prontuario"),
            "paciente_nome": paciente.get("dsc_nome"),
            "dsc_clinica": mapa_clinica.get(int(a["isn_clinica"])) if a["isn_clinica"] is not None else None,
            "dsc_enfermaria": mapa_enfermaria.get(int(a["isn_enfermaria"])) if a["isn_enfermaria"] is not None else None,
            "dsc_leito": mapa_leito.get(int(a["isn_leito"])) if a["isn_leito"] is not None else None,
            "primeira_entrada": primeira_entrada,
            "dias_internado": (hoje - primeira_entrada).days if primeira_entrada else None,
            "aih_total": contagens.get("aih_total", 0),
            "relatorio_alta_total": contagens.get("relatorio_alta_total", 0),
        })
    resultado.sort(key=lambda r: r["dias_internado"] or 0, reverse=True)
    return resultado


def listar_altas_pendentes():
    """Altas (destino 1/3/4, internacao real) ainda nao registradas no fluxo,
    com as horas uteis decorridas desde a alta."""
    ja_importadas = db.query(
        "SELECT integra_isn_internacao_leito FROM prontuarios WHERE integra_isn_internacao_leito IS NOT NULL"
    )
    importadas = {int(r["integra_isn_internacao_leito"]) for r in ja_importadas}
    chave = (len(importadas), max(importadas, default=0), sum(importadas))
    agora_seg = time.monotonic()
    if _CACHE_ALTAS["chave"] == chave and _CACHE_ALTAS["expira"] > agora_seg:
        altas = _CACHE_ALTAS["linhas"]
    elif _CACHE_ALTAS["falha_expira"] > agora_seg:
        # Falhou ha pouco: nao martela o sistema hospitalar de novo agora.
        raise _CACHE_ALTAS["falha"]
    else:
        try:
            altas = _consultar_altas_integra(importadas)
        except ERROS_INTEGRA_LENTO as exc:
            _CACHE_ALTAS.update(falha=exc, falha_expira=agora_seg + CACHE_ALTAS_FALHA_SEGUNDOS)
            raise
        _CACHE_ALTAS.update(chave=chave, expira=agora_seg + CACHE_ALTAS_SEGUNDOS, linhas=altas)

    agora = agora_local()
    pendentes = []
    for a in altas:
        isn = int(a["isn_internacao_leito"])
        if isn in importadas:
            continue

        hor_alta = (a["hor_alta"] or "00:00").strip() or "00:00"
        try:
            hora = datetime.strptime(hor_alta, "%H:%M").time()
        except ValueError:
            hora = dtime.min
        alta_datetime = datetime.combine(a["dat_alta"], hora)
        horas_uteis = horas_uteis_decorridas(alta_datetime, agora)

        pendentes.append({
            "isn_internacao_leito": isn,
            "isn_internacao": int(a["isn_internacao"]) if a["isn_internacao"] is not None else None,
            "isn_clinica": int(a["isn_clinica"]) if a["isn_clinica"] is not None else None,
            "unidade_nome": a["unidade_nome"],
            "dat_internacao": a["dat_internacao"],
            "internacao_total_dias": ((a["dat_alta"] - (a["primeira_entrada"] or a["dat_internacao"])).days
                                      if a["dat_alta"] and (a["primeira_entrada"] or a["dat_internacao"])
                                      else None),
            "dat_alta": a["dat_alta"],
            "hor_alta": a["hor_alta"],
            "isn_destino": int(a["isn_destino"]) if a["isn_destino"] is not None else None,
            "dsc_destino": a["dsc_destino"],
            "dsc_motivo_alta": a["dsc_motivo_alta"],
            "num_prontuario": (a["num_prontuario"] or "").strip(),
            "paciente_nome": a["paciente_nome"],
            "horas_uteis_desde_alta": round(horas_uteis, 2),
            "dias_desde_alta": (agora.date() - a["dat_alta"]).days if a["dat_alta"] else None,
        })
    return pendentes


def validar_pendencia_contra_historico(prontuario, unidade_id, data_ocorrencia):
    """Se o prontuario tiver historico de internacao (importado via Altas), garante
    que a unidade e a data informadas na pendencia pertencem a esse historico.
    Unidades locais (id negativo, tabela 'unidades') nao fazem parte do historico
    do sistema hospitalar, entao sao validadas apenas quanto a existencia/status.
    Sem historico de internacao disponivel, so a unidade local (se houver) e checada."""
    if unidade_id:
        unidade_id = int(unidade_id)
        if unidade_id < 0:
            existe = db.query(
                "SELECT 1 FROM unidades WHERE id = %s AND ativo = TRUE", (-unidade_id,), fetchone=True
            )
            if not existe:
                return "Unidade local informada nao existe ou esta inativa."
            unidade_id = None  # unidade local ja validada, nao faz parte do historico de internacao

    _, historico = historico_internacao_prontuario(prontuario)
    if not historico:
        return None

    if unidade_id:
        clinicas_validas = {int(h["isn_clinica"]) for h in historico if h.get("isn_clinica") is not None}
        if prontuario.get("unidade_id") is not None:
            clinicas_validas.add(int(prontuario["unidade_id"]))  # unidade atual (ver unidades_do_prontuario)
        if unidade_id not in clinicas_validas:
            return "Unidade informada nao pertence ao historico de internacao deste prontuario."

    if data_ocorrencia:
        try:
            data = datetime.strptime(data_ocorrencia, "%Y-%m-%d").date()
        except ValueError:
            return "Data da ocorrencia invalida."
        dentro_do_periodo = any(
            h["dat_internacao"] <= data <= (h["dat_alta"] or date.today())
            for h in historico if h.get("dat_internacao")
        )
        if not dentro_do_periodo:
            return "Data da ocorrencia fora dos periodos registrados no historico de internacao."

    return None


# ---------------------------------------------------------------
# Decoradores de autenticacao
# ---------------------------------------------------------------
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("usuario_id"):
            if request.path.startswith("/api/"):
                return jsonify({"erro": "nao autenticado"}), 401
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def perfil_required(*perfis):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if session.get("perfil") not in perfis and session.get("perfil") != "admin":
                if request.path.startswith("/api/"):
                    return jsonify({"erro": "sem permissao"}), 403
                flash("Voce nao tem permissao para acessar esta pagina.", "erro")
                return redirect(url_for("dashboard"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


# Paginas que podem ser atribuidas a um perfil customizado via tela "Perfis".
# "usuarios" e "perfis" ficam de fora de proposito: permanecem exclusivas do
# perfil "admin" (hardcoded), para que nenhum perfil customizado possa se
# autoconceder gestao de usuarios/perfis.
PAGINAS_SELECIONAVEIS = [
    ("dashboard", "Início"),
    ("unidade", "Unidade"),
    ("sop", "SOP"),
    ("contas_medicas", "Contas Médicas"),
    ("localizacao_prontuario", "Localização de Prontuário"),
    ("exames", "Exames"),
    ("nac", "NAC"),
    ("pendencias", "Pendências"),
    ("painel", "Painel Tempo Real"),
    ("pacientes_internados", "Pacientes Internados"),
    ("clinicas", "Clínicas"),
    ("prescricoes", "Prescrições"),
    ("evolucoes", "Evoluções"),
    ("profissionais", "Profissionais"),
    ("procedimentos", "Procedimentos (SIGTAP)"),
    ("cadastro_aih", "AIH (Cadastros)"),
    ("painel_monitoramento_sop", "Monitoramento SOP"),
    ("painel_monitoramento_contas_medicas", "Monitoramento Contas Médicas"),
]

# Para cada endpoint controlado, quais paginas (qualquer uma delas) dao acesso.
ENDPOINT_PARA_PAGINAS = {
    "dashboard": ("dashboard",),
    "unidade": ("unidade",),
    "sop": ("sop",),
    "contas_medicas": ("contas_medicas",),
    "localizacao_prontuario": ("localizacao_prontuario",),
    "exames": ("exames",),
    "api_listar_exames": ("exames",),
    "api_quebra_competencia_exames": ("exames",),
    "api_marcar_exames_relatorio": ("exames",),
    "nac": ("nac",),
    "pendencias": ("pendencias",),
    "painel": ("painel",),
    "pacientes_internados": ("pacientes_internados",),
    "api_listar_pacientes_internados": ("pacientes_internados",),
    "api_detalhes_paciente_internado": ("pacientes_internados",),
    "clinicas": ("clinicas",),
    "prescricoes": ("prescricoes",),
    "evolucoes": ("evolucoes",),
    "profissionais": ("profissionais",),
    "procedimentos": ("procedimentos",),
    "cadastro_aih": ("cadastro_aih",),
    "api_listar_cadastro_aih": ("cadastro_aih", "contas_medicas"),
    "api_listar_logradouros_aih": ("cadastro_aih",),
    "painel_monitoramento_sop": ("painel_monitoramento_sop",),
    "painel_monitoramento_contas_medicas": ("painel_monitoramento_contas_medicas",),
    "analise_prontuario": ("sop",),
    "analise_unidade_prontuario": ("unidade",),
    "analise_c_medicas_prontuario": ("contas_medicas", "nac"),
    "relatorio_competencia_contas_medicas": ("contas_medicas", "nac"),
    "resumo_competencia_contas_medicas": ("contas_medicas", "nac"),
    "relatorio_prontuario_contas_medicas": ("contas_medicas", "nac"),
    "resumo_prontuario_contas_medicas": ("contas_medicas", "nac"),
    "procedimentos_especiais_prontuario_contas_medicas": ("contas_medicas", "nac"),
    "procedimentos_especiais_competencia_contas_medicas": ("contas_medicas", "nac"),
    "procedimentos_especiais_editar_contas_medicas": ("contas_medicas", "nac"),
    "api_confirmacao_procedimentos_especiais": ("contas_medicas",),
    "api_listar_prontuarios": ("sop", "unidade", "contas_medicas", "nac", "localizacao_prontuario"),
    "api_obter_prontuario": ("sop", "unidade", "contas_medicas", "nac"),
    "api_buscar_internacoes_prontuario": ("sop", "contas_medicas"),
    "api_registrar_internacao": ("sop",),
    "api_registrar_internacao_contas_medicas": ("contas_medicas",),
    "api_mover_prontuario": ("sop", "unidade", "contas_medicas", "nac"),
    "api_devolver_para_faturamento": ("contas_medicas",),
    "api_alterar_responsavel_prontuario": ("contas_medicas",),
    "api_responsaveis_contas_medicas": ("contas_medicas",),
    "api_unidades_envio_prontuario": ("sop",),
    "api_confirmar_recebimento_sop": ("sop",),
    "api_prescricoes_prontuario": ("sop", "contas_medicas"),
    "api_evolucoes_prontuario": ("sop", "contas_medicas"),
    "api_texto_evolucao": ("sop", "contas_medicas"),
    "api_exames_pendencia_prontuario": ("sop", "contas_medicas"),
    "api_confirmar_recebimento_prontuario": ("contas_medicas",),
    "api_recusar_entrega_prontuario": ("contas_medicas",),
    "api_editar_localizacao_fisica": ("sop", "contas_medicas", "nac"),
    "api_editar_endereco_prontuario": ("contas_medicas",),
    "api_buscar_cep": ("contas_medicas",),
    "api_editar_valores_faturamento": ("contas_medicas",),
    "api_editar_quantidade_exame_resumo": ("contas_medicas",),
    "api_listar_exames_marcados": ("contas_medicas", "exames"),
    "api_inserir_exame_resumo": ("contas_medicas",),
    "api_remover_exame_inserido_resumo": ("contas_medicas",),
    "api_incluir_prescricao_resumo": ("contas_medicas",),
    "api_remover_prescricao_inserida_resumo": ("contas_medicas",),
    "api_editar_quantidade_prescricao_resumo": ("contas_medicas",),
    "api_editar_quantidade_evolucao_resumo": ("contas_medicas",),
    "api_buscar_cid10": ("contas_medicas",),
    "api_cids_permitidos_procedimento": ("contas_medicas",),
    "api_editar_cid_prontuario": ("contas_medicas",),
    "api_incluir_aih_prontuario": ("contas_medicas",),
    "api_editar_aih_prontuario": ("contas_medicas",),
    "api_excluir_aih_prontuario": ("contas_medicas",),
    "api_buscar_medicos_crm": ("contas_medicas",),
    "api_buscar_profissionais": ("contas_medicas",),
    "api_editar_responsaveis_prontuario": ("contas_medicas",),
    "api_registrar_analise_auditoria": ("contas_medicas",),
    "api_registrar_analise_conferencia_nota": ("contas_medicas",),
    "api_confirmar_recebimento_unidade": ("unidade",),
    "api_confirmar_recebimento_nac": ("nac",),
    "api_historico_prontuario": ("sop", "unidade", "contas_medicas", "nac", "localizacao_prontuario"),
    "api_listar_altas": ("sop",),
    "api_registrar_alta": ("sop",),
    "api_listar_pendencias": ("sop", "unidade", "pendencias", "contas_medicas"),
    "api_criar_pendencia": ("sop", "unidade", "pendencias", "contas_medicas"),
    "api_resolver_pendencia": ("sop", "unidade", "pendencias", "contas_medicas"),
    "api_confirmar_pendencia": ("sop", "pendencias", "contas_medicas"),
    "api_devolver_pendencia": ("sop", "pendencias", "contas_medicas"),
    "api_painel": ("painel",),
    "api_painel_monitoramento_sop": ("painel_monitoramento_sop",),
    "api_relatorio_envios_contas_medicas": ("painel_monitoramento_sop",),
    "api_painel_monitoramento_contas_medicas": ("painel_monitoramento_contas_medicas",),
    "api_listar_profissionais": ("profissionais",),
    "api_editar_profissional": ("profissionais",),
    "api_buscar_cbos_sigtap": ("profissionais",),
    "api_sigtap_filtros": ("procedimentos",),
    # Contas Medicas busca na SIGTAP ao incluir procedimento no prontuario.
    "api_sigtap_procedimentos": ("procedimentos", "contas_medicas"),
    "api_sigtap_procedimento": ("procedimentos",),
    "api_sigtap_compatibilidades": ("procedimentos",),
    # Analisar (Contas Medicas): OPMS x procedimento da AIH.
    "api_sigtap_compatibilidade_opms": ("contas_medicas", "procedimentos"),
    "api_listar_palavras_chave_prescricao": ("prescricoes",),
    "api_listar_palavras_chave_prescricao_ativas": ("contas_medicas", "prescricoes"),
    "api_criar_palavra_chave_prescricao": ("prescricoes",),
    "api_editar_palavra_chave_prescricao": ("prescricoes",),
    "api_excluir_palavra_chave_prescricao": ("prescricoes",),
    "api_ativar_palavra_chave_prescricao": ("prescricoes",),
    "api_buscar_prescricoes": ("prescricoes",),
    "api_listar_palavras_chave_evolucao": ("evolucoes",),
    "api_criar_palavra_chave_evolucao": ("evolucoes",),
    "api_editar_palavra_chave_evolucao": ("evolucoes",),
    "api_excluir_palavra_chave_evolucao": ("evolucoes",),
    "api_ativar_palavra_chave_evolucao": ("evolucoes",),
    "api_listar_conselhos": ("evolucoes",),
    "api_buscar_evolucoes": ("evolucoes",),
    "api_listar_procedimentos_prontuario": ("unidade", "contas_medicas"),
    "api_incluir_procedimento_prontuario": ("contas_medicas",),
    "api_editar_procedimento_prontuario": ("contas_medicas",),
    "api_excluir_procedimento_prontuario": ("contas_medicas",),
    "api_buscar_lote_opms": ("contas_medicas",),
    "api_buscar_fornecedor_opms": ("contas_medicas",),
    "api_listar_opms_prontuario": ("unidade", "contas_medicas"),
    "api_incluir_opms_prontuario": ("contas_medicas",),
    "api_editar_opms_prontuario": ("contas_medicas",),
    "api_excluir_opms_prontuario": ("contas_medicas",),
    "api_editar_quantidade_itens": ("contas_medicas",),
    "api_incluir_item_datado": ("contas_medicas",),
    "api_editar_item_datado": ("contas_medicas",),
    "api_excluir_item_datado": ("contas_medicas",),
}

# Secoes dentro de uma pagina que podem ser restritas por perfil (tela
# Perfis), alem do controle por pagina acima. Cada pagina listada aqui tem
# suas secoes gravadas em perfil_sessoes; uma pagina ausente daqui nao tem
# granularidade por secao (mostra tudo para quem acessa a pagina).
SESSOES_SELECIONAVEIS = {
    "contas_medicas": [
        ("aguardando", "Prontuários Enviados pelo SOP"),
        ("devolvido_nac", "Prontuários Devolvidos pelo NAC"),
        ("contas", "Prontuários em Contas Médicas"),
        ("faturamento", "Prontuários em Faturamento"),
        ("auditoria", "Prontuários em Auditoria"),
        ("conferencia_nota", "Prontuários em Conferência de Nota"),
        ("digitacao", "Prontuários em Digitação"),
        ("faturados", "Prontuários Faturados"),
        ("nao_faturado", "Prontuários Não Faturados"),
        ("arquivado", "Arquivado"),
    ],
}
SESSOES_VALIDAS = {chave: label for lista in SESSOES_SELECIONAVEIS.values() for chave, label in lista}

# Permissoes especiais (tela Perfis, gravadas em perfil_permissoes), alem de
# paginas e sessoes. O perfil "admin" tem todas.
PERMISSOES_SELECIONAVEIS = [
    # Sem esta, o perfil so visualiza: toda gravacao (POST/PUT/DELETE) nas
    # paginas do perfil e recusada (ver restringir_acesso_por_perfil).
    ("incluir_editar", "Incluir e editar nas páginas permitidas (desmarcada = somente visualizar)"),
    ("alterar_responsavel", "Alterar responsável pelo prontuário (Contas Médicas)"),
    ("visualizar_todos", "Visualizar todos os prontuários sem assumir a responsabilidade ao analisar (Contas Médicas)"),
]
PERMISSOES_VALIDAS = dict(PERMISSOES_SELECIONAVEIS)

# Etapas de Contas Medicas em que o responsavel pode ser trocado, e como o
# responsavel de cada uma e definido (ver responsavel_atual_prontuario).
ETAPAS_ALTERAR_RESPONSAVEL = ("pronto_faturamento", "auditoria", "conferencia_nota", "digitacao",
                              "finalizado", "nao_faturado")


def usuario_tem_permissao(permissao):
    """True se o usuario logado tem a permissao especial 'permissao' (ver
    PERMISSOES_SELECIONAVEIS). Consulta o banco a cada chamada, para que a
    mudanca na tela Perfis valha na hora."""
    if not session.get("usuario_id"):
        return False
    if session.get("perfil") == "admin":
        return True
    return perfil_marcou_permissao(permissao)


def perfil_marcou_permissao(permissao):
    """True so se o perfil do usuario logado tiver 'permissao' marcada na
    tela Perfis - sem o atalho do admin. Usado em "visualizar_todos" para
    nao assumir a responsabilidade ao analisar: o admin continua com o
    comportamento normal a menos que o perfil admin a marque."""
    if not session.get("usuario_id"):
        return False
    row = db.query(
        """SELECT 1 FROM perfis pf
           JOIN perfil_permissoes pp ON pp.perfil_id = pf.id
           WHERE pf.nome = %s AND pf.ativo AND pp.permissao = %s""",
        (session.get("perfil"), permissao), fetchone=True
    )
    return bool(row)


def responsavel_atual_prontuario(prontuario):
    """usuario_id do responsavel pelo prontuario na etapa atual de Contas
    Medicas (None se nao houver): em Faturamento, quem o enviou por ultimo
    para o faturamento (exceto retornos da auditoria e da conferencia de
    nota - mesma regra da visibilidade em api_listar_prontuarios); em
    Auditoria e Conferencia de Nota, quem o analisou; nas demais, quem o
    colocou no status atual."""
    status = prontuario["status_atual"]
    if status == "auditoria":
        return prontuario.get("auditoria_analisado_usuario_id")
    if status == "conferencia_nota":
        return prontuario.get("conferencia_nota_analisado_usuario_id")
    filtro_origem = " AND m.origem NOT IN ('auditoria', 'conferencia_nota')" if status == "pronto_faturamento" else ""
    row = db.query(
        f"""SELECT m.usuario_id FROM movimentacoes m
            WHERE m.prontuario_id = %s AND m.destino = %s{filtro_origem}
            ORDER BY m.data_movimentacao DESC, m.id DESC LIMIT 1""",
        (prontuario["id"], status), fetchone=True
    )
    return row["usuario_id"] if row else None


def sessoes_efetivas_permitidas(sessoes_configuradas):
    """Para cada pagina com secoes (SESSOES_SELECIONAVEIS), um perfil que
    nao tenha NENHUMA secao dela configurada em perfil_sessoes ve todas as
    secoes dessa pagina (compatibilidade com perfis criados antes das
    secoes existirem); so fica restrito as secoes marcadas quando pelo
    menos uma delas foi explicitamente salva pela tela Perfis."""
    configuradas = set(sessoes_configuradas)
    efetivas = set()
    for chaves_da_pagina in (dict.fromkeys(c for c, _ in lista) for lista in SESSOES_SELECIONAVEIS.values()):
        chaves_da_pagina = set(chaves_da_pagina)
        intersecao = configuradas & chaves_da_pagina
        efetivas |= intersecao if intersecao else chaves_da_pagina
    return efetivas

# Endpoints de referencia (somente leitura, sem dado sensivel por registro)
# liberados para qualquer usuario autenticado, independente das paginas do perfil.
# Abas da pagina Cadastros, na ordem em que aparecem: (endpoint/pagina, rotulo).
# Cada aba continua sendo a sua pagina (mesma rota e mesma permissao da tela
# Perfis); a pagina Cadastros so agrupa as abas no menu. Usuarios e Perfis
# continuam so para admin.
ABAS_CADASTROS = [
    ("pendencias", "Tipos de Pendência"),
    ("clinicas", "Clínicas"),
    ("exames", "Exames"),
    ("prescricoes", "Prescrições"),
    ("evolucoes", "Evoluções"),
    ("profissionais", "Profissionais"),
    ("procedimentos", "Procedimentos"),
    ("cadastro_aih", "AIH"),
    ("usuarios", "Usuários"),
    ("perfis", "Perfis"),
]
ABAS_CADASTROS_SO_ADMIN = {"usuarios", "perfis"}
PAGINAS_CADASTROS = {pagina for pagina, _ in ABAS_CADASTROS}


def abas_cadastros_permitidas(paginas_permitidas, perfil):
    """Abas de Cadastros que o usuario pode abrir."""
    return [
        (pagina, rotulo) for pagina, rotulo in ABAS_CADASTROS
        if (perfil == "admin" if pagina in ABAS_CADASTROS_SO_ADMIN else pagina in paginas_permitidas)
    ]


ENDPOINTS_SEMPRE_PERMITIDOS = {
    "index", "login", "logout", "static", "definir_senha",
    "api_unidades", "api_listar_unidades_locais", "api_tipos_pendencia",
}


def paginas_do_perfil(nome_perfil):
    """Lista as paginas liberadas para um perfil (vazio se nao existir/inativo)."""
    perfil_row = db.query(
        "SELECT id FROM perfis WHERE nome = %s AND ativo = TRUE", (nome_perfil,), fetchone=True
    )
    if not perfil_row:
        return []
    rows = db.query("SELECT pagina FROM perfil_paginas WHERE perfil_id = %s", (perfil_row["id"],))
    return [r["pagina"] for r in rows]


def sessoes_do_perfil(nome_perfil):
    """Lista as sessoes liberadas (ver SESSOES_SELECIONAVEIS) para um perfil
    (vazio se nao existir/inativo)."""
    perfil_row = db.query(
        "SELECT id FROM perfis WHERE nome = %s AND ativo = TRUE", (nome_perfil,), fetchone=True
    )
    if not perfil_row:
        return []
    rows = db.query("SELECT sessao FROM perfil_sessoes WHERE perfil_id = %s", (perfil_row["id"],))
    return [r["sessao"] for r in rows]


def primeira_pagina_permitida(paginas_do_usuario=None):
    """Primeira pagina (na ordem de PAGINAS_SELECIONAVEIS) presente em
    'paginas_do_usuario' (por padrao, as paginas do usuario logado), usada como
    destino seguro apos login ou em bloqueios."""
    if paginas_do_usuario is None:
        paginas_do_usuario = session.get("paginas_permitidas") or []
    for chave, _ in PAGINAS_SELECIONAVEIS:
        if chave in paginas_do_usuario:
            return chave
    return None


def _url_homologacao():
    """Link para a tela de login do ambiente de homologacao (porta 5501),
    mesmo host do ambiente de producao (porta 5500). None fora desse caso
    (ex: acessando ja pela homologacao, ou porta diferente de 5500)."""
    host = request.host
    if ":" not in host:
        return None
    hostname, porta = host.rsplit(":", 1)
    if porta != "5500":
        return None
    return f"//{hostname}:5501/login"


def prontuario_da_unidade_do_usuario(prontuario_row):
    """True se o usuario for admin (ou outro perfil hospital-inteiro, ver
    PERFIS_SEM_RESTRICAO_UNIDADE), se nao tiver nenhuma unidade vinculada
    (sem restricao), ou se o prontuario pertencer a uma das unidades
    vinculadas ao usuario logado."""
    if session.get("perfil") in PERFIS_SEM_RESTRICAO_UNIDADE:
        return True
    unidade_ids = session.get("unidade_ids") or []
    if not unidade_ids:
        return True
    return bool(prontuario_row) and prontuario_row.get("unidade_id") in unidade_ids


def destino_interno(url):
    """Aceita apenas caminhos internos ("/sop"), nunca outro site
    ("//evil.com", "https://evil.com", "/\\evil.com") - evita open redirect."""
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return None
    if any(ord(c) < 32 for c in url):
        return None
    return url


# Destinos que cada pagina pode dar a um prontuario (os mesmos usados pelos
# botoes de cada tela). Bloqueia, por exemplo, um usuario so da "Unidade"
# de mandar um prontuario direto para "finalizado" chamando a API.
DESTINOS_POR_PAGINA = {
    "unidade": {"sop"},
    "sop": {"sop", "unidade", "contas_medicas"},
    "contas_medicas": {"sop", "pronto_faturamento", "auditoria", "conferencia_nota", "digitacao",
                       "finalizado", "nac", "nao_faturado"},
    "nac": {"contas_medicas"},
}


def destinos_permitidos_usuario():
    if session.get("perfil") == "admin":
        return set(FLUXO_ORDEM)
    permitidos = set()
    for pagina in session.get("paginas_permitidas") or []:
        permitidos |= DESTINOS_POR_PAGINA.get(pagina, set())
    return permitidos


def obter_prontuario_autorizado(prontuario_id):
    """(prontuario, None) se existir e for de uma unidade do usuario; senao
    (None, resposta de erro 404/403) - impede acessar registros de outras
    unidades trocando o id na URL."""
    row = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
    if not row:
        return None, (jsonify({"erro": "prontuario nao encontrado"}), 404)
    if not prontuario_da_unidade_do_usuario(row):
        return None, (jsonify({"erro": "sem permissao para acessar este prontuario"}), 403)
    return row, None


def _tabela_usuarios_integra():
    """Identificador schema.tabela dos usuarios do sistema hospitalar
    (Configuracao do Banco; padrao public.usuario)."""
    schema, tabela = ler_usuarios_integra()
    return psql.Identifier(schema, tabela)


def _usuario_integra_normalizado(row):
    """usuario/identificacao/nome limpos; None se nao serve como login."""
    chave = (row.get("usuario") or "").strip()
    login_hosp = (row.get("identificacao") or "").strip()
    if not chave or not login_hosp or len(chave) > 60 or len(login_hosp) > 60:
        return None
    nome = re.sub(r"\s+", " ", (row.get("nome") or "").strip())[:150] or login_hosp
    return {"usuario": chave, "identificacao": login_hosp, "nome": nome}


_SELECT_USUARIO_INTEGRA = """SELECT usuario::text AS usuario, identificacao::text AS identificacao,
                                    nome::text AS nome FROM {tabela} """


def buscar_usuarios_integra(termo, limite=20):
    """Usuarios do sistema hospitalar cujo login (identificacao) ou nome
    contem o termo (sem diferenciar maiusculas)."""
    padrao = "%" + re.sub(r"([\\%_])", r"\\\1", termo) + "%"
    consulta = psql.SQL(_SELECT_USUARIO_INTEGRA + """
        WHERE identificacao::text ILIKE %s OR nome::text ILIKE %s
        ORDER BY nome, identificacao LIMIT %s""").format(tabela=_tabela_usuarios_integra())
    linhas = db.query_usuarios(consulta, (padrao, padrao, limite))
    return [u for u in map(_usuario_integra_normalizado, linhas) if u]


def usuario_integra_por_chave(chave):
    """Um usuario do sistema hospitalar pelo campo "usuario" (None se nao
    existir ou nao servir como login)."""
    consulta = psql.SQL(_SELECT_USUARIO_INTEGRA + "WHERE usuario::text = %s LIMIT 1").format(
        tabela=_tabela_usuarios_integra())
    row = db.query_usuarios(consulta, (chave,), fetchone=True)
    return _usuario_integra_normalizado(row) if row else None


def register_routes(app):

    @app.before_request
    def revalidar_sessao():
        """A cada requisicao, confere NO BANCO se o usuario da sessao ainda
        existe e esta ativo, e recarrega perfil, paginas e unidades. Assim
        inativar um usuario, trocar a senha ou mudar o perfil vale na hora,
        e nada do que o navegador guarda e usado para autorizar."""
        if not session.get("usuario_id") or request.endpoint == "static" or not db.pools_ativos():
            return None
        usuario = db.query(
            """SELECT u.nome, u.perfil, u.ativo, u.sessao_versao,
                      ARRAY(SELECT uu.unidade_id FROM usuario_unidades uu
                            WHERE uu.usuario_id = u.id ORDER BY 1) AS unidade_ids,
                      ARRAY(SELECT pp.pagina FROM perfis pf
                            JOIN perfil_paginas pp ON pp.perfil_id = pf.id
                            WHERE pf.nome = u.perfil AND pf.ativo ORDER BY 1) AS paginas,
                      EXISTS(SELECT 1 FROM perfis pf
                             JOIN perfil_permissoes pp ON pp.perfil_id = pf.id
                             WHERE pf.nome = u.perfil AND pf.ativo
                                   AND pp.permissao = 'incluir_editar') AS pode_editar
               FROM usuarios u WHERE u.id = %s""",
            (session["usuario_id"],), fetchone=True
        )
        if not usuario or not usuario["ativo"] or usuario["sessao_versao"] != session.get("sessao_versao"):
            session.clear()
            if request.path.startswith("/api/"):
                return jsonify({"erro": "sessao encerrada - entre novamente"}), 401
            flash("Sua sessão foi encerrada. Entre novamente.", "erro")
            return redirect(url_for("login"))
        atual = {
            "nome": usuario["nome"],
            "perfil": usuario["perfil"],
            "unidade_ids": list(usuario["unidade_ids"]),
            "paginas_permitidas": [] if usuario["perfil"] == "admin" else list(usuario["paginas"]),
            # Sem a permissao "incluir_editar" o perfil so visualiza (admin edita sempre).
            "somente_leitura": usuario["perfil"] != "admin" and not usuario["pode_editar"],
        }
        for chave, valor in atual.items():
            if session.get(chave) != valor:
                session[chave] = valor
        db.aplicar_contexto_rls()
        return None

    @app.before_request
    def restringir_acesso_por_perfil():
        if not session.get("usuario_id") or session.get("perfil") == "admin":
            return None
        if request.endpoint is None or request.endpoint in ENDPOINTS_SEMPRE_PERMITIDOS:
            return None

        paginas_requeridas = ENDPOINT_PARA_PAGINAS.get(request.endpoint)
        if paginas_requeridas is None:
            return None  # endpoint nao mapeado: protegido por @perfil_required("admin") no proprio handler

        paginas_do_usuario = session.get("paginas_permitidas") or []
        if any(p in paginas_do_usuario for p in paginas_requeridas):
            if session.get("somente_leitura") and request.method not in ("GET", "HEAD", "OPTIONS"):
                return jsonify({"erro": "seu perfil tem permissão somente para visualizar - "
                                        "não é possível incluir ou editar"}), 403
            return None

        if request.path.startswith("/api/"):
            return jsonify({"erro": "seu perfil nao tem acesso a este recurso"}), 403

        destino = primeira_pagina_permitida()
        if destino is None:
            flash("Seu perfil não tem acesso a nenhuma página do sistema. Contate um administrador.", "erro")
            return redirect(url_for("logout"))
        flash("Seu perfil não tem acesso a esta página.", "erro")
        return redirect(url_for(destino))

    # -----------------------------------------------------------
    # AUTENTICACAO
    # -----------------------------------------------------------
    @app.route("/", methods=["GET"])
    def index():
        if session.get("usuario_id"):
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    # Hash usado quando o login nao existe: a verificacao leva o mesmo tempo
    # e a resposta nao revela quais logins sao validos.
    hash_falso = generate_password_hash(os.urandom(16).hex())

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            login_usuario = request.form.get("login", "").strip()[:60]
            senha = request.form.get("senha", "")[:128]

            espera = seguranca.segundos_bloqueio_login(login_usuario)
            if espera:
                flash(f"Muitas tentativas de login. Aguarde {(espera + 59) // 60} minuto(s) "
                      "e tente novamente.", "erro")
                return render_template("login.html"), 429

            usuario = None
            # Campo isca preenchido = robo: trata como falha, sem avisar.
            if not request.form.get(seguranca.CAMPO_ISCA):
                usuario = db.query(
                    "SELECT * FROM usuarios WHERE login = %s AND ativo = TRUE",
                    (login_usuario,), fetchone=True
                )
            if usuario and not usuario["senha_hash"]:
                # Senha em branco (primeiro acesso ou resetada pelo admin):
                # o usuario define a senha antes de entrar.
                seguranca.limpar_falhas_login(login_usuario)
                session.clear()
                session["definir_senha_usuario_id"] = usuario["id"]
                session["definir_senha_versao"] = usuario.get("sessao_versao", 0)
                session["definir_senha_next"] = destino_interno(request.args.get("next"))
                return redirect(url_for("definir_senha"))

            senha_ok = check_password_hash(usuario["senha_hash"] if usuario else hash_falso, senha)

            if usuario and senha_ok:
                seguranca.limpar_falhas_login(login_usuario)
                if not usuario["senha_hash"].startswith("scrypt:"):
                    # Hash antigo/mais fraco: regrava com o algoritmo atual.
                    db.execute("UPDATE usuarios SET senha_hash = %s WHERE id = %s",
                               (generate_password_hash(senha), usuario["id"]))
                return iniciar_sessao_usuario(usuario, request.args.get("next"))

            seguranca.registrar_falha_login(login_usuario)
            flash("Login ou senha invalidos.", "erro")

        return render_template("login.html")

    def iniciar_sessao_usuario(usuario, proximo=None):
        """Abre a sessao do usuario (senha ja conferida) e redireciona para a
        tela inicial dele (ou para "proximo", se for um destino interno)."""
        session.clear()  # nova sessao: evita fixacao de sessao
        session.permanent = True
        session["usuario_id"] = usuario["id"]
        session["sessao_versao"] = usuario.get("sessao_versao", 0)
        session["nome"] = usuario["nome"]
        session["perfil"] = usuario["perfil"]
        session["unidade_ids"] = unidades_do_usuario(usuario["id"])
        session["paginas_permitidas"] = (
            [] if usuario["perfil"] == "admin" else paginas_do_perfil(usuario["perfil"])
        )
        session["sessoes_permitidas"] = (
            [] if usuario["perfil"] == "admin" else sessoes_do_perfil(usuario["perfil"])
        )
        db.execute(
            "UPDATE usuarios SET ultimo_login = NOW() WHERE id = %s",
            (usuario["id"],)
        )
        if usuario["perfil"] == "admin":
            paginas_do_usuario = [chave for chave, _ in PAGINAS_SELECIONAVEIS]
        else:
            paginas_do_usuario = session["paginas_permitidas"]
        tela_inicial = usuario.get("tela_inicial") or "dashboard"
        if tela_inicial not in paginas_do_usuario:
            tela_inicial = primeira_pagina_permitida(paginas_do_usuario)
        destino_padrao = url_for(tela_inicial or "dashboard")
        return redirect(destino_interno(proximo) or destino_padrao)

    @app.route("/definir-senha", methods=["GET", "POST"])
    def definir_senha():
        """Primeiro acesso / senha resetada: o usuario cria a propria senha.
        So chega aqui quem informou no login um usuario ativo com a senha em
        branco; a senha so e gravada se ela ainda estiver em branco."""
        usuario_id = session.get("definir_senha_usuario_id")
        if not usuario_id:
            return redirect(url_for("login"))
        usuario = db.query("SELECT id, nome, login FROM usuarios WHERE id = %s", (usuario_id,), fetchone=True)
        if not usuario:
            session.clear()
            return redirect(url_for("login"))

        if request.method == "POST":
            senha = request.form.get("senha", "")
            try:
                senha = v.senha(senha)
            except v.EntradaInvalida as exc:
                flash(str(exc).capitalize() + ".", "erro")
                return render_template("definir_senha.html", usuario=usuario), 400
            if senha != request.form.get("confirmacao", ""):
                flash("As senhas não conferem.", "erro")
                return render_template("definir_senha.html", usuario=usuario), 400
            atualizado = db.execute(
                """UPDATE usuarios SET senha_hash = %s, sessao_versao = sessao_versao + 1
                   WHERE id = %s AND ativo = TRUE AND COALESCE(senha_hash, '') = ''
                     AND sessao_versao = %s
                   RETURNING *""",
                (generate_password_hash(senha), usuario_id, session.get("definir_senha_versao", 0))
            )
            if not atualizado:
                session.clear()
                flash("Não foi possível definir a senha. Entre novamente.", "erro")
                return redirect(url_for("login"))
            return iniciar_sessao_usuario(atualizado, session.get("definir_senha_next"))

        return render_template("definir_senha.html", usuario=usuario)

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # -----------------------------------------------------------
    # PAGINAS
    # -----------------------------------------------------------
    @app.route("/dashboard")
    @login_required
    def dashboard():
        return render_template("dashboard.html", active_page="dashboard")

    @app.route("/sop")
    @login_required
    def sop():
        return render_template("sop.html", active_page="sop")

    @app.route("/contas-medicas")
    @login_required
    def contas_medicas():
        return render_template("contas_medicas.html", active_page="contas_medicas",
                               pode_alterar_responsavel=usuario_tem_permissao("alterar_responsavel"),
                               somente_visualizar=perfil_marcou_permissao("visualizar_todos"))

    @app.route("/localizacao-prontuario")
    @login_required
    def localizacao_prontuario():
        """Busca por nome/numero: dados do prontuario (como em Contas
        Medicas) e, abaixo, o historico de movimentacao entre setores.
        Dados via /api/prontuarios e /api/prontuarios/<id>/historico."""
        return render_template("localizacao_prontuario.html", active_page="localizacao_prontuario")

    @app.route("/clinicas")
    @login_required
    def clinicas():
        POR_PAGINA = 10
        try:
            pagina = max(1, int(request.args.get("pagina", 1)))
        except ValueError:
            pagina = 1

        total = db.query_integra(
            "SELECT COUNT(*) AS total FROM t_clinica WHERE isn_clinica = ANY(%s)",
            (list(UNIDADES_PERMITIDAS),), fetchone=True
        )["total"]
        total_paginas = max(1, (total + POR_PAGINA - 1) // POR_PAGINA)
        pagina = min(pagina, total_paginas)

        unidades = db.query_integra(
            """SELECT isn_clinica, dsc_clinica
               FROM t_clinica
               WHERE isn_clinica = ANY(%s)
               ORDER BY isn_clinica ASC
               LIMIT %s OFFSET %s""",
            (list(UNIDADES_PERMITIDAS), POR_PAGINA, (pagina - 1) * POR_PAGINA)
        )
        tipos_cadastrados = db.query(
            "SELECT isn_clinica, tipo FROM clinicas_tipo WHERE isn_clinica = ANY(%s)",
            ([int(u["isn_clinica"]) for u in unidades],)
        )
        mapa_tipos = {t["isn_clinica"]: t["tipo"] for t in tipos_cadastrados}
        tipos_diaria_vinculados = db.query(
            """SELECT ctd.isn_clinica, td.id AS tipo_diaria_id, td.nome AS tipo_diaria_nome
               FROM clinica_tipo_diaria ctd
               JOIN tipos_diaria_clinica td ON td.id = ctd.tipo_diaria_id
               WHERE ctd.isn_clinica = ANY(%s)""",
            ([int(u["isn_clinica"]) for u in unidades],)
        )
        mapa_tipos_diaria = {t["isn_clinica"]: t for t in tipos_diaria_vinculados}
        for u in unidades:
            u["tipo"] = mapa_tipos.get(int(u["isn_clinica"]))
            vinculo = mapa_tipos_diaria.get(int(u["isn_clinica"]))
            u["tipo_diaria_id"] = vinculo["tipo_diaria_id"] if vinculo else None
            u["tipo_diaria_nome"] = vinculo["tipo_diaria_nome"] if vinculo else None

        tipos_diaria = db.query(
            "SELECT * FROM tipos_diaria_clinica WHERE ativo = TRUE ORDER BY nome"
        )
        return render_template(
            "clinicas.html", unidades=unidades, active_page="clinicas",
            pagina=pagina, total_paginas=total_paginas, total=total,
            tipos_diaria=tipos_diaria, diaria_acompanhante=codigos_diaria_acompanhante(),
            permanencia_maior=codigos_permanencia_maior(),
        )

    @app.route("/unidade")
    @login_required
    def unidade():
        return render_template("unidade.html", active_page="unidade")

    @app.route("/nac")
    @login_required
    def nac():
        return render_template("nac.html", active_page="nac")

    @app.route("/usuarios")
    @login_required
    @perfil_required("admin")
    def usuarios():
        unidades = listar_unidades_integra() + listar_unidades_locais_opcoes()
        perfis = db.query("SELECT nome FROM perfis WHERE ativo = TRUE ORDER BY nome")
        return render_template("usuarios.html", unidades=unidades, perfis=perfis,
                               paginas_disponiveis=PAGINAS_SELECIONAVEIS, active_page="usuarios")

    @app.route("/perfis")
    @login_required
    @perfil_required("admin")
    def perfis():
        return render_template(
            "perfis.html", paginas_disponiveis=PAGINAS_SELECIONAVEIS,
            sessoes_disponiveis=SESSOES_SELECIONAVEIS,
            permissoes_disponiveis=PERMISSOES_SELECIONAVEIS, active_page="perfis"
        )

    @app.route("/cadastros")
    @login_required
    def cadastros():
        """Pagina Cadastros: abre a primeira aba que o usuario pode ver (cada
        aba e a sua propria pagina, com a barra de abas no topo - ver
        ABAS_CADASTROS e templates/_abas_cadastros.html)."""
        if session.get("perfil") == "admin":
            paginas = [chave for chave, _ in PAGINAS_SELECIONAVEIS]
        else:
            paginas = session.get("paginas_permitidas") or []
        abas = abas_cadastros_permitidas(paginas, session.get("perfil"))
        if not abas:
            flash("Você não tem acesso a nenhum cadastro.", "erro")
            return redirect(url_for("index"))
        return redirect(url_for(abas[0][0]))

    @app.route("/pendencias")
    @login_required
    def pendencias():
        return render_template("pendencias.html", active_page="pendencias")

    # -----------------------------------------------------------
    # ANALISE DE PRONTUARIO (SOP, Unidade, Contas Medicas)
    # A pagina e montada por partes (ver _ctx_* abaixo): as rotas
    # /analise e /analise_c_medicas devolvem so o "esqueleto" com a
    # animacao de carregamento em cada secao, e o navegador busca cada
    # secao em /analise/<id>/parte/<tela>/<parte> (renderiza so o bloco
    # "parte_<parte>" do template, com as consultas que aquela secao usa).
    # -----------------------------------------------------------
    def _prontuario_para_analise(prontuario_id):
        """Prontuario (com unidade_nome) se existir e o usuario tiver acesso;
        senao None e um flash com o motivo."""
        prontuario = db.query(
            "SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True
        )
        if not prontuario:
            flash("Prontuário não encontrado.", "erro")
            return None
        if not prontuario_da_unidade_do_usuario(prontuario):
            flash("Você não tem permissão para acessar este prontuário.", "erro")
            return None
        anexar_unidade_nome(prontuario)
        return prontuario

    # Secoes da analise que usam o historico de leitos; as demais (CID, AIH,
    # relatorio de alta, exames, prescricoes, evolucoes) so precisam do
    # numero da internacao e nao consultam o historico.
    PARTES_COM_HISTORICO = {"dados", "historico_internacao", "competencias", "form_pendencia"}

    def _ctx_internacao(prontuario, com_historico=True):
        """Numero da internacao do prontuario (gravado e indexado em
        prontuarios.integra_isn_internacao) e, se pedido, o historico de
        leitos dessa internacao (em cache por numero da internacao)."""
        isn_internacao = isn_internacao_do_prontuario(prontuario)
        historico_leitos = historico_leitos_em_cache(isn_internacao) if com_historico else []
        return {"isn_internacao": isn_internacao, "historico_leitos": historico_leitos}

    def _ctx_dados(prontuario, base):
        dados_paciente = buscar_dados_paciente(base["isn_internacao"])
        historico_leitos = base["historico_leitos"]
        # Data de Alta x relatorio de alta: sem relatorio (vermelho) ou alta
        # diferente da alta programada (amarelo).
        relatorio = relatorio_alta_programada(base["isn_internacao"]) if prontuario["data_alta"] else None
        return dict(
            alta_programada=(relatorio or {}).get("alta_programada"),
            situacao_alta=situacao_alta_relatorio(prontuario["data_alta"], relatorio),
            dat_nascimento=dados_paciente["dat_nascimento"],
            idade=calcular_idade(dados_paciente["dat_nascimento"], dados_paciente["data_obito"] or date.today()),
            dsc_mae=dados_paciente["dsc_mae"], num_cpf=dados_paciente["num_cpf"],
            num_cns=dados_paciente["num_cns"],
            internacao_24h=(anexar_internacao_total([dict(prontuario)])[0]["internacao_total_dias"] == 0),
            passou_hemodinamica=any(h.get("isn_clinica") == 48 for h in historico_leitos),
            passou_centro_cirurgico=any(h.get("isn_clinica") in (40, 57) for h in historico_leitos),
        )

    def _paciente_idoso(prontuario, base):
        """Paciente que completou 60 anos ate a alta (ver paciente_60_ou_mais).
        Em obito vale a data da alta por obito; senao a alta do prontuario
        ou, sem ela, a ultima do historico de leitos (se nenhum leito estiver
        em aberto)."""
        dados = buscar_dados_paciente(base["isn_internacao"])
        data_alta = dados["data_obito"] or prontuario["data_alta"]
        altas = [h["dat_alta"] for h in base["historico_leitos"]]
        if not data_alta and altas and all(altas):
            data_alta = max(altas)
        return paciente_60_ou_mais(dados["dat_nascimento"], data_alta)

    def _exames_classificados(isn_internacao):
        exames = listar_exames_internacao(isn_internacao)
        mapa_classif_exames = mapa_classificacao_exames(ex.get("isn_exame") for ex in exames)
        for ex in exames:
            isn = ex.get("isn_exame")
            ex["classificacao"] = mapa_classif_exames.get(int(isn)) if isn is not None else None
        return exames

    def _ctx_exames(isn_internacao, exames_marcados=None):
        exames = _exames_classificados(isn_internacao)
        if exames_marcados is None:
            exames_marcados = isns_exames_relatorio()
        return {"exames": exames, "resumo_exames": resumir_exames_por_classificacao(
            exames_para_resumo(exames, exames_marcados))}

    def _ctx_prescricoes(isn_internacao):
        try:
            return {"prescricoes": listar_prescricoes_internacao(isn_internacao)}
        except ERROS_TABELA_OPCIONAL as exc:
            print(f"[aviso] prescricoes indisponiveis: {exc.pgerror or exc}".strip())
        except ERROS_INTEGRA_LENTO as exc:
            print(f"[aviso] prescricoes indisponiveis (consulta lenta): {exc}".strip())
        return {"prescricoes": []}

    def _ctx_evolucoes(isn_internacao, marcar_palavras_chave=False):
        """marcar_palavras_chave: destaca as evolucoes com palavra-chave do
        conselho do autor (analise de Contas Medicas); se essa busca falhar,
        as evolucoes vem sem destaque em vez de sumirem."""
        try:
            evolucoes = listar_evolucoes_internacao(isn_internacao)
        except ERROS_TABELA_OPCIONAL as exc:
            print(f"[aviso] evolucoes indisponiveis: {exc.pgerror or exc}".strip())
            return {"evolucoes": []}
        except ERROS_INTEGRA_LENTO as exc:
            print(f"[aviso] evolucoes indisponiveis (consulta lenta): {exc}".strip())
            return {"evolucoes": []}
        if marcar_palavras_chave:
            try:
                marcar_evolucoes_palavra_chave(isn_internacao, evolucoes)
            except (ERROS_TABELA_OPCIONAL + ERROS_INTEGRA_LENTO) as exc:
                print(f"[aviso] palavras-chave de evolucao indisponiveis: {exc}".strip())
        return {"evolucoes": evolucoes}

    def _ctx_procedimentos(prontuario_id):
        return {"procedimentos": procedimentos_do_prontuario(prontuario_id),
                "opms": opms_do_prontuario(prontuario_id)}

    def _ctx_competencias(prontuario_id, historico_leitos, exames, prescricoes, evolucoes, procedimentos,
                          exames_marcados=None, idoso=False, prontuario=None, opms=()):
        """Separa historico/exames/prescricoes/evolucoes/procedimentos por AIH
        (ver montar_blocos_aih: um bloco por AIH, pelo periodo dela; sem AIH,
        um bloco da internacao inteira), com os valores de faturamento ja
        salvos para cada bloco. Consultas ao banco do SOP: uma para todos os
        valores salvos (ver valores_salvos_competencias) e uma para os tipos
        de diaria de todas as clinicas do historico - nao uma por bloco.
        idoso: paciente com 60 anos ou mais (ver _paciente_idoso), usa o
        codigo 60+ das diarias. A chave "competencias" do contexto continua
        com esse nome (cada item e um bloco/AIH)."""
        (mapa_dias_tipo_salvos, mapa_quantidade_exames_salvos,
         mapa_quantidade_prescricao_salvos, linhas_inseridas,
         mapa_acompanhante_salvo, prescricao_inseridas) = valores_salvos_competencias(prontuario_id)
        quebra = itens_com_quebra_competencia()
        nomes_prescricao_inseridas = {r["id"]: r for r in db.query(
            "SELECT id, palavra, codigo FROM palavras_chave_prescricao WHERE id = ANY(%s)",
            (sorted({l["palavra_chave_id"] for l in prescricao_inseridas}),))} if prescricao_inseridas else {}
        mapa_tipos = mapa_tipos_diaria_clinica(h.get("isn_clinica") for h in historico_leitos)
        mapa_quantidade_evolucao_salvos = quantidades_evolucao_salvas(prontuario_id)
        dias_desmarcados, faturamento_salvo = ajustes_dias_internacao(prontuario_id)
        marcar_confirmacao_especiais(prontuario_id, exames, prescricoes)

        codigo_acompanhante = codigo_da_diaria(codigos_diaria_acompanhante(), idoso)
        codigo_permanencia = codigo_da_diaria(codigos_permanencia_maior(), idoso)
        procs_permanencia = procedimentos_permanencia_aihs(prontuario_id)
        medias_permanencia = medias_permanencia_seguro(
            (p["codigo"], p["competencia"]) for p in procs_permanencia.values()) if procs_permanencia else {}

        if prontuario is None:
            prontuario = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        competencias = montar_blocos_aih(
            periodos_aih_prontuario(prontuario), historico_leitos,
            exames=(exames, ("dat_realizacao", "dat_solicitacao")),
            prescricoes=(prescricoes, "dat_prescricao"),
            evolucoes=(evolucoes, "dat_cadastro"),
            procedimentos=(procedimentos, "data"),
            opms=(opms, "data_utilizacao"),
            itens_datados=(itens_datados_do_prontuario(prontuario_id), "data"),
        )
        quantidades_itens = quantidades_itens_salvas(prontuario_id)
        chaves_blocos = {comp["chave"] for comp in competencias}
        linhas_inseridas = [l for l in linhas_inseridas if l["competencia"] in chaves_blocos]

        # Resumo de Exames: so marcados na tela Exames e nao cancelados, mais
        # os inseridos manualmente (botao "Inserir Exame") naquela competencia.
        if exames_marcados is None:
            exames_marcados = isns_exames_relatorio()
        exames_resumo = {comp["chave"]: exames_para_resumo(comp["exames"], exames_marcados)
                         for comp in competencias}
        inseridos = exames_inseridos_resumo(prontuario_id, exames_resumo, exames_marcados, linhas_inseridas)
        for comp in competencias:
            chave_bloco = comp["chave"]
            # Quebra por competencia: periodo de cada mes dentro do bloco e
            # os ajustes salvos do mes (chave "<bloco>@AAAA-MM").
            inicio_bloco, fim_bloco = periodo_do_bloco(comp, prontuario)
            info = lambda mes, i=inicio_bloco, f=fim_bloco: info_mes(mes, i, f)  # noqa: E731
            comp["meses_bloco"] = [info_mes(mes, inicio_bloco, fim_bloco)
                                   for mes in meses_do_periodo(*(
                                       (inicio_bloco, fim_bloco) if inicio_bloco
                                       else limites_internacao_prontuario(prontuario or {})))]

            def salvos_do_mes(mapa, mes, chave_bloco=chave_bloco):
                return mapa.get(chave_mes(chave_bloco, mes), {})

            comp["resumo_exames"] = resumir_exames_por_classificacao(
                exames_resumo[chave_bloco] + inseridos.get(chave_bloco, []),
                mapa_quantidade_exames_salvos.get(chave_bloco, {}),
                quebra=quebra["exame"], info=info,
                salvos_mes=lambda mes: salvos_do_mes(mapa_quantidade_exames_salvos, mes),
            )
            resumo_prescricao = resumir_prescricao_por_palavra_chave(comp["prescricoes"])
            salvos_prescricao = mapa_quantidade_prescricao_salvos.get(chave_bloco, {})
            for linha in resumo_prescricao:
                if linha["palavra_chave_id"] in salvos_prescricao:
                    linha["quantidade"] = salvos_prescricao[linha["palavra_chave_id"]]
            resumo_prescricao = quebrar_resumo_por_mes(
                resumo_prescricao, comp["prescricoes"], ("dat_prescricao",), resumir_prescricao_por_palavra_chave,
                quebra["prescricao"], lambda mes: salvos_do_mes(mapa_quantidade_prescricao_salvos, mes), info)
            # Palavras-chave incluidas manualmente (botao "Incluir"): entram
            # se nao foram encontradas nas prescricoes daquele bloco/mes.
            for ins in prescricao_inseridas:
                try:
                    bloco_ins, mes_ins = separar_chave_mes(ins["competencia"])
                except ValueError:
                    continue
                pc = nomes_prescricao_inseridas.get(ins["palavra_chave_id"])
                if bloco_ins != chave_bloco or not pc:
                    continue
                if any(l["palavra_chave_id"] == pc["id"] and l.get("mes") == mes_ins for l in resumo_prescricao):
                    continue
                salvos_ins = (mapa_quantidade_prescricao_salvos.get(ins["competencia"]) or {})
                resumo_prescricao.append({"palavra_chave_id": pc["id"], "palavra": pc["palavra"], "codigo": pc["codigo"],
                                          "quantidade": salvos_ins.get(pc["id"], 0), "inserido": True, **info(mes_ins)})
            comp["resumo_prescricao"] = sorted(resumo_prescricao, key=lambda r: (r["palavra"], r.get("mes") or ""))
            resumo_evolucao = resumir_evolucao_por_palavra_chave(comp["evolucoes"])
            salvos_evolucao = mapa_quantidade_evolucao_salvos.get(chave_bloco, {})
            for linha in resumo_evolucao:
                if linha["palavra_chave_id"] in salvos_evolucao:
                    linha["quantidade"] = salvos_evolucao[linha["palavra_chave_id"]]
            resumo_evolucao = quebrar_resumo_por_mes(
                resumo_evolucao, comp["evolucoes"], ("dat_cadastro",), resumir_evolucao_por_palavra_chave,
                quebra["evolucao"], lambda mes: salvos_do_mes(mapa_quantidade_evolucao_salvos, mes), info)
            comp["resumo_evolucao"] = sorted(resumo_evolucao,
                                             key=lambda r: (r["conselho"], r["palavra"], r.get("mes") or ""))
            # Hemocomponentes, Cateter, Estomaterapia e Hemodialise (abaixo das OPMS).
            comp["grupos_contador"] = hemocomponentes.contadores_do_bloco(quantidades_itens.get(chave_bloco))
            comp["grupos_datados"] = hemocomponentes.datados_do_bloco(comp.pop("itens_datados"))
            dias_por_tipo = somar_dias_por_tipo_diaria(comp["historico_leitos"], mapa_tipos, idoso)
            salvos = mapa_dias_tipo_salvos.get(chave_bloco, {})
            desmarcados = dias_desmarcados.get(chave_bloco, set())
            fat = faturamento_salvo.get(chave_bloco) or {}
            for linha in dias_por_tipo:
                if linha["tipo_diaria_id"] in salvos:
                    linha["dias"] = salvos[linha["tipo_diaria_id"]]
                # Caixa de confirmacao: desmarcada = deduzida dos relatorios.
                linha["confirmado"] = linha["tipo_diaria_id"] not in desmarcados
            # Tipos com quebra por competencia: uma linha por mes (dias do
            # leito em cada mes; o dia da virada fica no mes seguinte).
            tipos_quebra = {l["tipo_diaria_id"] for l in dias_por_tipo
                            if l["tipo_diaria_id"] is not None and l["tipo_diaria_id"] in quebra["tipo_diaria"]}
            dias_mes = {}
            if tipos_quebra or quebra["acompanhante"]:
                leitos_mes = {}
                for seg in dividir_leitos_por_competencia(comp["historico_leitos"]):
                    if seg.get("mes"):
                        leitos_mes.setdefault(seg["mes"], []).append(seg)
                dias_mes = {mes: somar_dias_por_tipo_diaria(segs, mapa_tipos, idoso)
                            for mes, segs in sorted(leitos_mes.items())}
            linhas_mes = {}
            if tipos_quebra:
                novas = [l for l in dias_por_tipo if l["tipo_diaria_id"] not in tipos_quebra]
                for mes, linhas in dias_mes.items():
                    salvos_m = salvos_do_mes(mapa_dias_tipo_salvos, mes)
                    desmarcados_m = dias_desmarcados.get(chave_mes(chave_bloco, mes), set())
                    for l in linhas:
                        tid = l["tipo_diaria_id"]
                        if tid not in tipos_quebra or not (l["dias"] or tid in salvos_m):
                            continue
                        nova = {**l, "dias": salvos_m.get(tid, l["dias"]), "confirmado": tid not in desmarcados_m,
                                **info(mes)}
                        linhas_mes[(mes, tid)] = nova
                        novas.append(nova)
                dias_por_tipo = sorted(novas, key=lambda r: (r["tipo_diaria_id"] is None, r["nome"],
                                                             r.get("mes") or ""))
            comp["dias_por_tipo"] = dias_por_tipo
            # Diaria de acompanhante: soma dos tipos marcados com acompanhante,
            # a menos que tenha sido ajustada e salva na analise.
            calculada = sum(l["dias"] for l in dias_por_tipo if l["acompanhante"])
            ajustada = mapa_acompanhante_salvo.get(chave_bloco)
            comp["diaria_acompanhante_codigo"] = codigo_acompanhante["codigo"]
            comp["diaria_acompanhante_codigo_e_60"] = codigo_acompanhante["codigo_e_60"]
            comp["diaria_acompanhante_calculada"] = calculada
            comp["diaria_acompanhante_ajustada"] = ajustada is not None
            comp["diaria_acompanhante"] = ajustada if ajustada is not None else calculada
            comp["diaria_acompanhante_confirmado"] = fat.get("acompanhante_confirmado", True)
            comp["diaria_acompanhante_meses"] = None
            if quebra["acompanhante"]:
                # Uma linha por mes: soma dos tipos com acompanhante naquele mes
                # (os quebrados com o ajuste do mes; base = os nao quebrados,
                # que o navegador nao ve por mes), ou o ajuste salvo do mes.
                meses_acomp = []
                for mes, linhas in dias_mes.items():
                    base = sum(l["dias"] for l in linhas if l["acompanhante"] and l["tipo_diaria_id"] not in tipos_quebra)
                    quebrados = sum(n["dias"] for (m_, _), n in linhas_mes.items() if m_ == mes and n["acompanhante"])
                    fat_m = faturamento_salvo.get(chave_mes(chave_bloco, mes)) or {}
                    ajustada_m = mapa_acompanhante_salvo.get(chave_mes(chave_bloco, mes))
                    if not (base + quebrados) and ajustada_m is None:
                        continue
                    meses_acomp.append({**info(mes), "base": base, "calculada": base + quebrados,
                                        "ajustada": ajustada_m is not None,
                                        "dias": ajustada_m if ajustada_m is not None else base + quebrados,
                                        "confirmado": fat_m.get("acompanhante_confirmado", True)})
                comp["diaria_acompanhante_meses"] = meses_acomp
                # Totais para quem soma o bloco inteiro: so os meses confirmados.
                comp["diaria_acompanhante"] = sum(x["dias"] for x in meses_acomp if x["confirmado"])
                comp["diaria_acompanhante_ajustada"] = False
                comp["diaria_acompanhante_confirmado"] = True
            # Permanencia Maior: diarias com acompanhante acima de 2x a media
            # de permanencia do procedimento da AIH (so blocos de AIH com
            # procedimento e media na SIGTAP).
            proc = procs_permanencia.get(comp["chave"])
            media = medias_permanencia.get((proc["codigo"], proc["competencia"])) if proc else None
            comp["permanencia_maior"] = None
            if media is not None:
                # Quantidade editavel na analise: a ajustada vale no lugar da
                # calculada (None = calculada).
                calculado_pm = dias_permanencia_maior(calculada, media)
                ajustada_pm = fat.get("permanencia_maior")
                dias_pm = ajustada_pm if ajustada_pm is not None else calculado_pm
                confirmado_pm = fat.get("permanencia_maior_confirmado", True)
                comp["permanencia_maior"] = {
                    "media": media, "limite": 2 * media, "dias_acompanhante": calculada,
                    "calculado": calculado_pm, "ajustada": ajustada_pm is not None, "dias": dias_pm,
                    "confirmado": confirmado_pm,
                    "procedimento": proc["rotulo"], "procedimento_tipo": proc["tipo"], **codigo_permanencia,
                }
                if dias_pm > 0:
                    dias_por_tipo.append({
                        "tipo_diaria_id": None, "nome": PERMANENCIA_MAIOR_NOME, "acompanhante": False,
                        "dias": dias_pm, "permanencia_maior": True, "confirmado": confirmado_pm,
                        **codigo_permanencia,
                    })
        # Resumo de Exames: alerta de quantidade acima da maxima da SIGTAP.
        anexar_quantidade_maxima_exames(competencias, prontuario)
        return {"competencias": competencias}

    def _ctx_form_pendencia(prontuario, historico_leitos):
        min_data_ocorrencia = None
        max_data_ocorrencia = None
        if historico_leitos:
            min_data_ocorrencia = min(h["dat_internacao"] for h in historico_leitos if h["dat_internacao"])
            max_data_ocorrencia = max((h["dat_alta"] or date.today()) for h in historico_leitos)
        return dict(
            tipos=db.query("SELECT id, descricao, criticidade FROM tipos_pendencia WHERE ativo = TRUE ORDER BY descricao"),
            unidades_pendencia=unidades_do_prontuario(prontuario, historico_leitos),
            min_data_ocorrencia=min_data_ocorrencia, max_data_ocorrencia=max_data_ocorrencia,
        )

    def montar_contexto_analise(prontuario_id, destino_erro):
        """Contexto COMPLETO das paginas de analise (usado pela Unidade e
        pelos relatorios/resumos de Contas Medicas). Retorna None (apos
        flash) se o acesso for negado."""
        prontuario = _prontuario_para_analise(prontuario_id)
        if prontuario is None:
            return None
        base = _ctx_internacao(prontuario)
        isn_internacao = base["isn_internacao"]
        ctx = dict(prontuario=prontuario, **base)
        exames_marcados = isns_exames_relatorio()
        ctx.update(_ctx_exames(isn_internacao, exames_marcados))
        ctx.update(_ctx_prescricoes(isn_internacao))
        ctx.update(_ctx_evolucoes(isn_internacao))
        ctx.update(_ctx_procedimentos(prontuario_id))
        ctx.update(_ctx_competencias(prontuario_id, ctx["historico_leitos"], ctx["exames"],
                                     ctx["prescricoes"], ctx["evolucoes"], ctx["procedimentos"],
                                     exames_marcados, idoso=_paciente_idoso(prontuario, base),
                                     prontuario=prontuario, opms=ctx["opms"]))
        ctx.update(_ctx_form_pendencia(prontuario, ctx["historico_leitos"]))
        ctx.update(_ctx_dados(prontuario, base))
        ctx.update(cids=montar_lista_cids(isn_internacao, prontuario_id),
                   aih=listar_aih_internacao(isn_internacao),
                   relatorio_alta=listar_relatorio_alta_internacao(isn_internacao))
        return ctx

    def _ctx_parte_analise(prontuario, parte):
        """Somente o que a secao 'parte' da tela de analise precisa."""
        base = _ctx_internacao(prontuario, com_historico=parte in PARTES_COM_HISTORICO)
        isn_internacao = base["isn_internacao"]
        ctx = dict(base)
        if parte == "dados":
            ctx.update(_ctx_dados(prontuario, base))
        elif parte == "cid":
            ctx["cids"] = montar_lista_cids(isn_internacao, prontuario["id"])
        elif parte == "aih":
            ctx["aih"] = listar_aih_internacao(isn_internacao)
            # CID principal da internacao (relatorio de alta, com o ajuste
            # salvo), padrao do CID de cada AIH.
            cid_internacao = next((c for c in montar_lista_cids(isn_internacao, prontuario["id"])
                                   if c["tipo"] == "principal" and c["isn_cid10"] is not None), None)
            ctx["cid_internacao"] = cid_internacao
            ctx["aihs_prontuario"] = anexar_cid_aihs(listar_aihs_prontuario(prontuario["id"]), cid_internacao)
        elif parte == "responsaveis":
            ctx["responsaveis"] = listar_responsaveis_prontuario(prontuario["id"])
        elif parte == "relatorio_alta":
            ctx["relatorio_alta"] = listar_relatorio_alta_internacao(isn_internacao)
        elif parte == "exames":
            ctx.update(_ctx_exames(isn_internacao))
        elif parte == "prescricoes":
            ctx.update(_ctx_prescricoes(isn_internacao))
        elif parte == "evolucoes":
            ctx.update(_ctx_evolucoes(isn_internacao))
        elif parte == "competencias":
            # So os exames: o Resumo de Exames de cada competencia e montado
            # em _ctx_competencias (o resumo da internacao inteira nao aparece).
            ctx["exames"] = _exames_classificados(isn_internacao)
            ctx.update(_ctx_prescricoes(isn_internacao))
            ctx.update(_ctx_evolucoes(isn_internacao, marcar_palavras_chave=True))
            ctx.update(_ctx_procedimentos(prontuario["id"]))
            ctx.update(_ctx_competencias(prontuario["id"], ctx["historico_leitos"], ctx["exames"],
                                         ctx["prescricoes"], ctx["evolucoes"], ctx["procedimentos"],
                                         idoso=_paciente_idoso(prontuario, base), prontuario=prontuario,
                                         opms=ctx["opms"]))
        elif parte == "form_pendencia":
            ctx.update(_ctx_form_pendencia(prontuario, ctx["historico_leitos"]))
        # "historico_internacao" so usa o historico_leitos ja carregado.
        return ctx

    # tela -> (template, endpoint de volta, partes na ordem em que aparecem)
    TELAS_ANALISE = {
        "sop": ("analise.html", "sop", (
            "dados", "form_pendencia", "cid", "aih", "relatorio_alta", "historico_internacao",
            "exames", "prescricoes", "evolucoes")),
        "contas_medicas": ("analise_c_medicas.html", "contas_medicas", (
            # CID: so o principal, dentro de cada AIH (parte "aih").
            "dados", "form_pendencia", "aih", "responsaveis", "relatorio_alta", "competencias")),
    }

    def renderizar_bloco_template(nome_template, bloco, contexto):
        """Renderiza so o bloco {% block <bloco> %} de um template, com os
        mesmos globais/context processors de render_template."""
        template = app.jinja_env.get_template(nome_template)
        ctx = dict(contexto)
        app.update_template_context(ctx)
        ctx.setdefault("icons", app.jinja_env.get_template("_icons.html").make_module(ctx))
        ctx.setdefault("partes", app.jinja_env.get_template("_analise_partes.html").make_module(ctx))
        return "".join(template.blocks[bloco](template.new_context(ctx)))

    def _esqueleto_analise(prontuario_id, tela):
        nome_template, endpoint_volta, partes = TELAS_ANALISE[tela]
        prontuario = _prontuario_para_analise(prontuario_id)
        if prontuario is None:
            return redirect(url_for(endpoint_volta))
        if not (session.get("somente_leitura")
                or (tela == "contas_medicas" and perfil_marcou_permissao("visualizar_todos"))):
            # Quem so visualiza (perfil sem "incluir_editar" ou com
            # "visualizar_todos") nao abre sessao de analise: senao apareceria
            # como "analisando" no painel e bloquearia o registro do analista.
            iniciar_analise(prontuario_id, tela)
        # Listas de Cadastros > AIH para o modal da AIH (so Contas Medicas).
        itens_aih = itens_cadastro_aih(somente_ativos=True) if tela == "contas_medicas" else {}
        return render_template(nome_template, active_page=endpoint_volta, prontuario=prontuario,
                               parcial=True, tela_analise=tela, partes_analise=partes,
                               itens_cadastro_aih=itens_aih, tipos_cadastro_aih=TIPOS_CADASTRO_AIH)

    @app.route("/analise/<int:prontuario_id>")
    @login_required
    def analise_prontuario(prontuario_id):
        return _esqueleto_analise(prontuario_id, "sop")

    @app.route("/analise_unidade/<int:prontuario_id>")
    @login_required
    def analise_unidade_prontuario(prontuario_id):
        contexto = montar_contexto_analise(prontuario_id, "unidade")
        if contexto is None:
            return redirect(url_for("unidade"))
        return render_template("analise_unidade.html", active_page="unidade", **contexto)

    @app.route("/analise_c_medicas/<int:prontuario_id>")
    @login_required
    def analise_c_medicas_prontuario(prontuario_id):
        return _esqueleto_analise(prontuario_id, "contas_medicas")

    @app.route("/analise/<int:prontuario_id>/parte/<tela>/<parte>")
    @login_required
    def analise_parte(prontuario_id, tela, parte):
        """HTML de UMA secao da tela de analise (ver TELAS_ANALISE)."""
        if tela not in TELAS_ANALISE or parte not in TELAS_ANALISE[tela][2]:
            return "Seção inválida.", 404
        prontuario = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        if not prontuario:
            return "Prontuário não encontrado.", 404
        if not prontuario_da_unidade_do_usuario(prontuario):
            return "Você não tem permissão para acessar este prontuário.", 403
        anexar_unidade_nome(prontuario)
        inicio = time.monotonic()
        try:
            ctx = _ctx_parte_analise(prontuario, parte)
        except ERROS_TABELA_OPCIONAL as exc:
            print(f"[aviso] analise parte {parte} indisponivel: {exc.pgerror or exc}".strip())
            return "Dados indisponíveis no sistema hospitalar (tabela ausente ou sem permissão).", 503
        except ERROS_INTEGRA_LENTO as exc:
            print(f"[aviso] analise parte {parte} indisponivel (consulta lenta): {exc}".strip())
            return "A consulta ao sistema hospitalar demorou demais. Tente novamente.", 503
        decorrido = time.monotonic() - inicio
        if decorrido > 2:
            print(f"[lento] analise prontuario {prontuario_id} parte {parte}: {decorrido:.1f}s")
        html_parte = renderizar_bloco_template(
            TELAS_ANALISE[tela][0], f"parte_{parte}",
            dict(ctx, prontuario=prontuario, parcial=False, tela_analise=tela))
        resposta = app.make_response(html_parte)
        resposta.headers["Cache-Control"] = "no-store"
        return resposta

    def _enriquecer_competencia_relatorio(comp, exames_marcados):
        """Acrescenta a uma competencia (ver montar_contexto_analise) os
        campos extras usados so no relatorio: exames que vao para o
        relatorio (cheios e resumidos - ver exames_para_relatorio) e
        prescricoes com apenas os itens de faturamento."""
        exames_sem_laboratorio, resumo_exames_sem_laboratorio = exames_para_relatorio(
            comp["exames"], comp["resumo_exames"], exames_marcados)
        prescricoes_faturamento = []
        for p in comp["prescricoes"]:
            if not p.get("confirmado", True):
                continue
            itens_faturamento = [item for item in p["itens"] if item["faturamento"]]
            if itens_faturamento:
                prescricoes_faturamento.append({**p, "itens": itens_faturamento})
        return {
            **comp, "exames_sem_laboratorio": exames_sem_laboratorio,
            "resumo_exames_sem_laboratorio": resumo_exames_sem_laboratorio,
            "prescricoes_faturamento": prescricoes_faturamento,
        }

    def _renderizar_relatorio(contexto, competencias, modo):
        """Renderiza o relatorio/resumo (ver templates/relatorio_competencia.html)
        para um ou mais blocos (AIH), um abaixo do outro. modo "completo"
        mostra Histórico de Exames e Prescrições; modo "resumo" mostra, no
        lugar delas, Resumo de Exames e Resumo de Prescrição, e cada AIH sai
        como um resumo completo (cabecalho com os dados daquela AIH), um
        seguido do outro, cada um comecando em pagina nova; o que fica fora
        do periodo de todas as AIH nao entra no resumo. Os exames sao so os
        marcados na tela Exames, sem os cancelados e (no resumo) sem os
        zerados."""
        if modo == "resumo":
            competencias = [c for c in competencias if c["chave"] != "FORA"]
        exames_marcados = isns_exames_relatorio()
        extras_resumo = {}
        if modo == "resumo":
            # CID principal de cada AIH (o escolhido na AIH ou o da internacao),
            # endereco/contato/sexo do paciente para a Identificacao do Paciente.
            cid_internacao = next((c for c in contexto["cids"]
                                   if c.get("tipo") == "principal" and c.get("isn_cid10") is not None), None)
            anexar_cid_aihs([c["aih"] for c in competencias if c.get("aih")], cid_internacao)
            isn_internacao = contexto.get("isn_internacao")
            extras_resumo = dict(
                endereco=endereco_do_prontuario(contexto["prontuario"], isn_internacao),
                contato=contato_internacao(isn_internacao),
                sexo=sexo_paciente(isn_internacao),
                cid_internacao=cid_internacao,
            )
        return render_template(
            "relatorio_competencia.html",
            prontuario=contexto["prontuario"], cids=contexto["cids"],
            aih=contexto["aih"], relatorio_alta=contexto["relatorio_alta"],
            dat_nascimento=contexto["dat_nascimento"], idade=contexto["idade"],
            dsc_mae=contexto["dsc_mae"], num_cpf=contexto["num_cpf"], num_cns=contexto["num_cns"],
            competencias=[_enriquecer_competencia_relatorio(c, exames_marcados) for c in competencias],
            modo=modo, gerado_em=agora_local(),
            responsaveis=listar_responsaveis_prontuario(contexto["prontuario"]["id"]) if modo == "resumo" else [],
            **extras_resumo,
        )

    def _renderizar_procedimentos_especiais(contexto, competencias, prescricoes, exames, competencia=None,
                                            editar=False):
        """Relatorio de Procedimentos Especiais
        (templates/relatorio_procedimentos_especiais.html) ou, com editar, a
        pagina que edita as informacoes dele (templates/procedimentos_especiais.html,
        botao abaixo de Analisar na aba Auditoria de Contas Medicas).
        Dados do prontuario, procedimentos lancados (so as secoes que tiverem
        algum), prescricoes so com os itens que tem palavra-chave (com quem
        prescreveu e quem aprazou) e os exames marcados na tela Exames e nao
        cancelados (com solicitante e quem realizou). Exames e prescricoes
        tem a caixa de confirmacao (ver marcar_confirmacao_especiais): os
        desmarcados continuam listados, mas saem dos resumos. Diarias de internacao (por tipo) e
        de acompanhante vem das competencias passadas, somadas quando ha mais
        de uma (com os ajustes salvos na analise), assim como os resumos de
        exames e de prescricao; linhas zeradas nao saem. competencia: rotulo da AIH
        quando o relatorio e de uma AIH so (None = internacao inteira)."""
        # Linhas com quebra por competencia somam por mes (coluna Competência).
        mes_de = lambda linha: {k: linha[k] for k in ("mes", "competencia_mes") if linha.get(k)}  # noqa: E731
        dias_por_tipo = {}
        for comp in competencias:
            for linha in comp["dias_por_tipo"]:
                if not linha.get("confirmado", True):
                    continue  # desmarcado em Dias de Internacao: deduzido
                chave_soma = ("permanencia_maior" if linha.get("permanencia_maior") else linha["tipo_diaria_id"],
                              linha.get("mes"))
                total = dias_por_tipo.setdefault(chave_soma, {
                    "nome": linha["nome"], "codigo": linha["codigo"], "dias": 0, **mes_de(linha)})
                total["dias"] += linha["dias"] or 0
        # Diaria de acompanhante com quebra: uma linha por mes (so os confirmados).
        acompanhante_meses = {}
        for comp in competencias:
            for linha in comp.get("diaria_acompanhante_meses") or []:
                if linha["confirmado"]:
                    total = acompanhante_meses.setdefault(linha["mes"], {"dias": 0, **mes_de(linha)})
                    total["dias"] += linha["dias"] or 0
        # Mesmo procedimento lancado mais de uma vez: uma linha com o total.
        procedimentos = {}
        for comp in competencias:
            for p in comp["procedimentos"]:
                linha = procedimentos.setdefault(
                    (p["tipo"], p["codigo"], p["descricao"]),
                    {"tipo": p["tipo"], "codigo": p["codigo"], "descricao": p["descricao"], "quantidade": 0})
                linha["quantidade"] += p["quantidade"] or 0
        # Resumos: os da analise (com os ajustes salvos), somados entre as competencias.
        resumo_exames, resumo_prescricao = {}, {}
        for comp in competencias:
            for grupo in comp["resumo_exames"]:
                for ex in grupo["exames"]:
                    linha = resumo_exames.setdefault(
                        (ex["nome"], ex.get("mes") or ""), {"nome": ex["nome"], "quantidade": 0, **mes_de(ex)})
                    linha["quantidade"] += ex["quantidade"] or 0
            for r in comp["resumo_prescricao"]:
                linha = resumo_prescricao.setdefault(
                    (r["palavra_chave_id"], r.get("mes") or ""),
                    {"palavra": r["palavra"], "codigo": r["codigo"], "quantidade": 0, **mes_de(r)})
                linha["quantidade"] += r["quantidade"] or 0

        def sem_zerados(linhas, campo="quantidade"):
            return [linha for linha in linhas if linha[campo] > 0]

        prescricoes_palavra_chave = []
        for p in prescricoes:
            itens = [item for item in p["itens"] if item["faturamento"]]
            if itens:
                prescricoes_palavra_chave.append({**p, "itens": itens})
        exames_marcados = isns_exames_relatorio()
        prontuario = contexto["prontuario"]
        return render_template(
            "procedimentos_especiais.html" if editar else "relatorio_procedimentos_especiais.html",
            active_page="contas_medicas",
            pode_confirmar=(not session.get("somente_leitura")
                            and prontuario["status_atual"] not in STATUS_SEM_CONFIRMACAO_ESPECIAIS),
            prontuario=prontuario,
            dat_nascimento=contexto["dat_nascimento"], idade=contexto["idade"],
            dsc_mae=contexto["dsc_mae"], num_cpf=contexto["num_cpf"], num_cns=contexto["num_cns"],
            procedimentos=sem_zerados(procedimentos.values()),
            dias_por_tipo=sorted(sem_zerados(dias_por_tipo.values(), "dias"),
                                 key=lambda r: (r["nome"], r.get("mes") or "")),
            diaria_acompanhante_meses=[acompanhante_meses[m] for m in sorted(acompanhante_meses)
                                       if acompanhante_meses[m]["dias"] > 0],
            resumo_exames=sem_zerados(resumo_exames[chave] for chave in sorted(resumo_exames)),
            resumo_prescricao=sorted(sem_zerados(resumo_prescricao.values()),
                                     key=lambda r: (r["palavra"], r.get("mes") or "")),
            diaria_acompanhante=sum(comp["diaria_acompanhante"] or 0 for comp in competencias
                                    if comp.get("diaria_acompanhante_confirmado", True)
                                    and not comp.get("diaria_acompanhante_meses")),
            # O codigo e o mesmo em todas as competencias (idade ate a alta).
            diaria_acompanhante_codigo=competencias[0]["diaria_acompanhante_codigo"] if competencias else None,
            # O relatorio sai so com os confirmados; a pagina de edicao lista todos.
            prescricoes=[p for p in prescricoes_palavra_chave if editar or p.get("confirmado", True)],
            exames=[ex for ex in exames if not ex.get("dat_cancelamento")
                    and ex.get("isn_exame") is not None and int(ex["isn_exame"]) in exames_marcados
                    and (editar or ex.get("confirmado", True))],
            competencia=competencia, gerado_em=agora_local(),
        )

    def _montar_relatorio_competencia(prontuario_id, competencia, modo):
        """Relatorio de um bloco so (uma AIH; "competencia" e a chave do bloco)."""
        if not CHAVE_BLOCO_VALIDA.match(competencia):
            flash("AIH inválida.", "erro")
            return redirect(url_for("analise_c_medicas_prontuario", prontuario_id=prontuario_id))
        contexto = montar_contexto_analise(prontuario_id, "contas_medicas")
        if contexto is None:
            return redirect(url_for("contas_medicas"))
        comp = next((c for c in contexto["competencias"] if c["chave"] == competencia), None)
        if comp is None:
            flash("Não há dados para essa AIH.", "erro")
            return redirect(url_for("analise_c_medicas_prontuario", prontuario_id=prontuario_id))
        if modo == "especiais":
            return _renderizar_procedimentos_especiais(
                contexto, [comp], comp["prescricoes"], comp["exames"], comp["competencia"])
        return _renderizar_relatorio(contexto, [comp], modo)

    def _montar_relatorio_prontuario(prontuario_id, modo):
        contexto = montar_contexto_analise(prontuario_id, "contas_medicas")
        if contexto is None:
            return redirect(url_for("contas_medicas"))
        if modo in ("especiais", "especiais_editar"):
            return _renderizar_procedimentos_especiais(
                contexto, contexto["competencias"], contexto["prescricoes"], contexto["exames"],
                editar=modo == "especiais_editar")
        return _renderizar_relatorio(contexto, contexto["competencias"], modo)

    @app.route("/analise_c_medicas/<int:prontuario_id>/relatorio/<competencia>")
    @login_required
    def relatorio_competencia_contas_medicas(prontuario_id, competencia):
        return _montar_relatorio_competencia(prontuario_id, competencia, "completo")

    @app.route("/analise_c_medicas/<int:prontuario_id>/resumo/<competencia>")
    @login_required
    def resumo_competencia_contas_medicas(prontuario_id, competencia):
        return _montar_relatorio_competencia(prontuario_id, competencia, "resumo")

    @app.route("/analise_c_medicas/<int:prontuario_id>/relatorio")
    @login_required
    def relatorio_prontuario_contas_medicas(prontuario_id):
        return _montar_relatorio_prontuario(prontuario_id, "completo")

    @app.route("/analise_c_medicas/<int:prontuario_id>/resumo")
    @login_required
    def resumo_prontuario_contas_medicas(prontuario_id):
        return _montar_relatorio_prontuario(prontuario_id, "resumo")

    @app.route("/analise_c_medicas/<int:prontuario_id>/procedimentos-especiais")
    @login_required
    def procedimentos_especiais_prontuario_contas_medicas(prontuario_id):
        return _montar_relatorio_prontuario(prontuario_id, "especiais")

    @app.route("/analise_c_medicas/<int:prontuario_id>/procedimentos-especiais/<competencia>")
    @login_required
    def procedimentos_especiais_competencia_contas_medicas(prontuario_id, competencia):
        return _montar_relatorio_competencia(prontuario_id, competencia, "especiais")

    @app.route("/analise_c_medicas/<int:prontuario_id>/procedimentos-especiais/editar")
    @login_required
    def procedimentos_especiais_editar_contas_medicas(prontuario_id):
        """Pagina que edita as informacoes do relatorio de Procedimentos
        Especiais (confirmacao de exames e prescricoes)."""
        return _montar_relatorio_prontuario(prontuario_id, "especiais_editar")

    @app.route("/api/prontuarios/<int:prontuario_id>/procedimentos-especiais/confirmacao", methods=["PUT"])
    @login_required
    def api_confirmacao_procedimentos_especiais(prontuario_id):
        """Marca/desmarca a confirmacao de um exame ou prescricao em
        Procedimentos Especiais ({tipo, chave, confirmado}). Desmarcado sai
        das contagens da analise e dos relatorios."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] in STATUS_SEM_CONFIRMACAO_ESPECIAIS:
            return jsonify({"erro": "prontuario encerrado: a confirmacao nao pode mais ser alterada"}), 409
        data = v.corpo_json()
        tipo = data.get("tipo")
        if tipo not in TIPOS_CONFIRMACAO_ESPECIAIS:
            return jsonify({"erro": "tipo invalido"}), 400
        chave = v.texto(data.get("chave"), "chave", 80, obrigatorio=True)
        confirmado = data.get("confirmado")
        if not isinstance(confirmado, bool):
            return jsonify({"erro": "confirmado deve ser true ou false"}), 400
        if confirmado:
            db.execute("""DELETE FROM prontuario_especiais_desmarcados
                          WHERE prontuario_id = %s AND tipo = %s AND chave = %s""", (prontuario_id, tipo, chave))
        else:
            db.execute("""INSERT INTO prontuario_especiais_desmarcados (prontuario_id, tipo, chave, usuario_id)
                          VALUES (%s,%s,%s,%s)
                          ON CONFLICT (prontuario_id, tipo, chave) DO UPDATE SET
                              usuario_id = EXCLUDED.usuario_id, desmarcado_em = NOW()""",
                       (prontuario_id, tipo, chave, session.get("usuario_id")))
        return jsonify({"ok": True, "tipo": tipo, "chave": chave, "confirmado": confirmado})

    @app.route("/painel")
    @login_required
    def painel():
        return render_template("painel.html", active_page="painel")

    @app.route("/pacientes-internados")
    @login_required
    def pacientes_internados():
        return render_template("pacientes_internados.html", active_page="pacientes_internados")

    @app.route("/api/pacientes-internados", methods=["GET"])
    @login_required
    def api_listar_pacientes_internados():
        try:
            return jsonify(listar_pacientes_internados())
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Pacientes internados", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Pacientes internados", exc)

    @app.route("/api/pacientes-internados/<int:isn_internacao>/detalhes", methods=["GET"])
    @login_required
    def api_detalhes_paciente_internado(isn_internacao):
        try:
            return jsonify({
                "aih": listar_aih_internacao(isn_internacao),
                "relatorio_alta": listar_relatorio_alta_internacao(isn_internacao),
            })
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Detalhes da internação", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Detalhes da internação", exc)

    @app.route("/painel-monitoramento-sop")
    @login_required
    def painel_monitoramento_sop():
        return render_template("painel_monitoramento_sop.html", active_page="painel_monitoramento_sop")

    @app.route("/painel-monitoramento-contas-medicas")
    @login_required
    def painel_monitoramento_contas_medicas():
        return render_template(
            "painel_monitoramento_contas_medicas.html",
            active_page="painel_monitoramento_contas_medicas"
        )

    @app.route("/profissionais")
    @login_required
    def profissionais():
        return render_template("profissionais.html", active_page="profissionais")

    @app.route("/procedimentos")
    @login_required
    def procedimentos():
        return render_template("procedimentos.html", active_page="procedimentos")

    # -----------------------------------------------------------
    # CADASTROS > AIH: Especialidade, Carater de Atendimento e Motivo da
    # Saida (listas dos campos da AIH em Analisar, Contas Medicas)
    # -----------------------------------------------------------
    @app.route("/cadastros/aih")
    @login_required
    def cadastro_aih():
        return render_template("cadastro_aih.html", active_page="cadastro_aih",
                               tipos_cadastro_aih=TIPOS_CADASTRO_AIH)

    @app.route("/api/cadastro-aih", methods=["GET"])
    @login_required
    def api_listar_cadastro_aih():
        return jsonify(itens_cadastro_aih(somente_ativos=request.args.get("ativos") == "1"))

    def _dados_item_aih(data):
        codigo = v.texto(data.get("codigo"), "codigo", 10)
        return (codigo or None, v.texto(data.get("descricao"), "descricao", 150, obrigatorio=True))

    @app.route("/api/cadastro-aih", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_item_aih():
        data = v.corpo_json()
        tipo = v.escolha(data.get("tipo"), "tipo", ROTULOS_CADASTRO_AIH, obrigatorio=True)
        try:
            novo = db.execute(
                """INSERT INTO aih_cadastro_itens (tipo, codigo, descricao) VALUES (%s,%s,%s)
                   RETURNING id, tipo, codigo, descricao, ativo""", (tipo, *_dados_item_aih(data)))
        except psycopg2.errors.UniqueViolation:
            return jsonify({"erro": "ja existe um item com este codigo ou descricao em "
                                    + ROTULOS_CADASTRO_AIH[tipo]}), 409
        return jsonify(novo), 201

    @app.route("/api/cadastro-aih/<int:item_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_item_aih(item_id):
        data = v.corpo_json()
        try:
            atualizado = db.execute(
                """UPDATE aih_cadastro_itens SET codigo = %s, descricao = %s, atualizado_em = NOW()
                   WHERE id = %s RETURNING id, tipo, codigo, descricao, ativo""",
                (*_dados_item_aih(data), item_id))
        except psycopg2.errors.UniqueViolation:
            return jsonify({"erro": "ja existe um item com este codigo ou descricao nesta secao"}), 409
        if not atualizado:
            return jsonify({"erro": "item nao encontrado"}), 404
        return jsonify(atualizado)

    @app.route("/api/cadastro-aih/<int:item_id>/ativo", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_ativar_item_aih(item_id):
        """Ativa/desativa (nao exclui: as AIHs que ja usam o item o mantem)."""
        ativo = v.booleano(v.corpo_json().get("ativo"), "ativo", True)
        atualizado = db.execute(
            """UPDATE aih_cadastro_itens SET ativo = %s, atualizado_em = NOW()
               WHERE id = %s RETURNING id, tipo, codigo, descricao, ativo""", (ativo, item_id))
        if not atualizado:
            return jsonify({"erro": "item nao encontrado"}), 404
        return jsonify(atualizado)

    @app.route("/api/cadastro-aih/logradouros", methods=["GET"])
    @login_required
    def api_listar_logradouros_aih():
        return jsonify(listar_tipos_logradouro())

    @app.route("/api/cadastro-aih/logradouros/<int:isn_tipo_logradouro>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_logradouro_aih(isn_tipo_logradouro):
        """Logradouro e codigo de um isn_tipo_logradouro de t_internacao."""
        data = v.corpo_json()
        logradouro = v.texto(data.get("logradouro"), "logradouro", 30)
        codigo = v.texto(data.get("codigo"), "codigo", 10)
        salvo = db.execute(
            """INSERT INTO aih_tipos_logradouro (isn_tipo_logradouro, logradouro, codigo, usuario_id)
               VALUES (%s,%s,%s,%s)
               ON CONFLICT (isn_tipo_logradouro) DO UPDATE SET
                   logradouro = EXCLUDED.logradouro, codigo = EXCLUDED.codigo,
                   usuario_id = EXCLUDED.usuario_id, atualizado_em = NOW()
               RETURNING isn_tipo_logradouro, logradouro, codigo""",
            (isn_tipo_logradouro, logradouro, codigo, session.get("usuario_id")))
        return jsonify({**salvo, "logradouro": salvo["logradouro"] or "", "codigo": salvo["codigo"] or ""})

    # -----------------------------------------------------------
    # CONSULTA SIGTAP (aba Procedimentos) - banco de procedimentos
    # configurado em Configuracao do Banco; ver sigtap.py
    # -----------------------------------------------------------
    def _resposta_sigtap(funcao):
        try:
            return jsonify(funcao())
        except (db.BancoIndisponivel, sigtap.SigtapIndisponivel) as exc:
            return jsonify({"erro": str(exc)}), 503
        except psycopg2.errors.QueryCanceled:
            return jsonify({"erro": "A consulta à SIGTAP demorou demais. Refine os filtros."}), 503
        except psycopg2.Error as exc:
            print(f"[aviso] consulta SIGTAP falhou: {(exc.pgerror or str(exc)).strip()}")
            sigtap.limpar_cache()  # a estrutura pode ter mudado: le de novo na proxima
            return jsonify({"erro": "Não foi possível consultar a SIGTAP no banco de procedimentos."}), 503

    @app.route("/api/sigtap/filtros", methods=["GET"])
    @login_required
    def api_sigtap_filtros():
        """Competencias, grupos, subgrupos e formas de organizacao."""
        competencia = re.sub(r"\D", "", request.args.get("competencia") or "")[:6] or None
        return _resposta_sigtap(lambda: sigtap.filtros(competencia))

    @app.route("/api/sigtap/procedimentos", methods=["GET"])
    @login_required
    def api_sigtap_procedimentos():
        """Busca por codigo (com ou sem pontos) ou nome, com filtros de
        grupo/subgrupo/forma de organizacao e competencia (paginada)."""
        args = request.args
        def codigo2(nome):
            valor = (args.get(nome) or "").strip()
            return valor if re.fullmatch(r"\d{2}", valor) else ""
        try:
            pagina = max(1, int(args.get("pagina", 1)))
        except ValueError:
            pagina = 1
        return _resposta_sigtap(lambda: sigtap.buscar(
            termo=(args.get("q") or "").strip()[:100], grupo=codigo2("grupo"), subgrupo=codigo2("subgrupo"),
            forma=codigo2("forma"), competencia=re.sub(r"\D", "", args.get("competencia") or "")[:6] or None, pagina=pagina))

    @app.route("/api/sigtap/procedimentos/<codigo>", methods=["GET"])
    @login_required
    def api_sigtap_procedimento(codigo):
        """Detalhe de um procedimento na competencia (padrao: a mais recente)."""
        codigo = re.sub(r"\D", "", codigo)[:10]
        competencia = re.sub(r"\D", "", request.args.get("competencia") or "")[:6] or None

        def buscar_detalhe():
            dados = sigtap.detalhe(codigo, competencia)
            if dados is None:
                return {"nao_encontrado": True}
            return dados
        resposta = _resposta_sigtap(buscar_detalhe)
        if isinstance(resposta, tuple):
            return resposta
        if resposta.get_json().get("nao_encontrado"):
            return jsonify({"erro": "procedimento nao encontrado nesta competencia"}), 404
        return resposta

    @app.route("/api/sigtap/compatibilidades", methods=["GET"])
    @login_required
    def api_sigtap_compatibilidades():
        """Aba Compatibilidades: tb_procedimento_compativel do banco de
        Procedimentos (SIGTAP), no schema configurado (ver
        compatibilidades.py), pelo codigo ou nome do procedimento, com
        filtro de tipo e paginada."""
        args = request.args
        try:
            pagina = max(1, int(args.get("pagina", 1)))
        except ValueError:
            pagina = 1
        tipo = (args.get("tipo") or "").strip()
        tipo = tipo if re.fullmatch(r"\d{1,2}", tipo) else ""
        try:
            return jsonify(compatibilidades.buscar((args.get("q") or "").strip()[:100], tipo, pagina))
        except db.BancoIndisponivel as exc:
            return jsonify({"erro": str(exc)}), 503
        except psycopg2.errors.QueryCanceled:
            return jsonify({"erro": "A consulta de compatibilidades demorou demais. Use o código do procedimento."}), 503
        except psycopg2.Error as exc:
            print(f"[aviso] consulta de compatibilidades falhou: {(exc.pgerror or str(exc)).strip()[:300]}")
            return jsonify({"erro": "Não foi possível consultar as compatibilidades no banco de procedimentos "
                                    f"({compatibilidades.schema_configurado()}.tb_procedimento_compativel)."}), 503

    @app.route("/api/sigtap/compatibilidade-opms", methods=["GET"])
    @login_required
    def api_sigtap_compatibilidade_opms():
        """OPMS de uma AIH (Analisar, Contas Medicas): para o procedimento
        da AIH e os codigos (separados por virgula, ate 100), se cada um e
        compativel e a quantidade permitida (ver compatibilidades.py)."""
        procedimento = re.sub(r"\D", "", request.args.get("procedimento") or "")[:10]
        codigos = [c.strip()[:30] for c in (request.args.get("codigos") or "").split(",") if c.strip()][:100]
        try:
            return jsonify({"procedimento": procedimento,
                            "codigos": compatibilidades.compatibilidade_opms(procedimento, codigos)})
        except db.BancoIndisponivel as exc:
            return jsonify({"erro": str(exc)}), 503
        except psycopg2.Error as exc:
            print(f"[aviso] compatibilidade das OPMS falhou: {(exc.pgerror or str(exc)).strip()[:300]}")
            return jsonify({"erro": "Não foi possível conferir a compatibilidade das OPMS."}), 503

    @app.route("/prescricoes")
    @login_required
    def prescricoes():
        return render_template("prescricoes.html", active_page="prescricoes")

    @app.route("/evolucoes")
    @login_required
    def evolucoes():
        return render_template("evolucoes.html", active_page="evolucoes")

    @app.route("/exames")
    @login_required
    def exames():
        """Marca quais exames (t_exame do sistema hospitalar) saem no
        relatorio/resumo de Contas Medicas - ver exames_para_relatorio."""
        return render_template("exames.html", active_page="exames")

    @app.route("/api/exames", methods=["GET"])
    @login_required
    def api_listar_exames():
        """Todos os exames de t_exame, com a marcacao do relatorio e a
        classificacao (rotulo informativo). O filtro de busca e feito no
        navegador, a cada tecla, sobre esta lista."""
        try:
            exames_integra = db.query_integra(
                """SELECT isn_exame, TRIM(dsc_exame) AS dsc_exame
                   FROM t_exame ORDER BY TRIM(dsc_exame), isn_exame"""
            )
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("exames", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("exames", exc)
        marcados = {
            int(r["isn_exame"]): r for r in db.query(
                """SELECT er.isn_exame, er.marcado_em, er.quebra_competencia, u.nome AS marcado_por_nome
                   FROM exame_relatorio er LEFT JOIN usuarios u ON u.id = er.marcado_por""")
        }
        classificacoes = mapa_classificacao_exames(ex["isn_exame"] for ex in exames_integra)
        resultado = []
        for ex in exames_integra:
            isn = int(ex["isn_exame"])
            marca = marcados.get(isn)
            codigo_sigtap = codigo_sigtap_do_exame(ex["dsc_exame"])
            resultado.append({
                "isn_exame": isn,
                "dsc_exame": ex["dsc_exame"],
                # Codigo SIGTAP que vem entre parenteses no nome (parametro da
                # Quantidade Maxima no Resumo de Exames).
                "codigo_sigtap": codigo_sigtap,
                "codigo_sigtap_formatado": sigtap.formatar_codigo(codigo_sigtap) if codigo_sigtap else None,
                "classificacao": classificacoes.get(isn),
                "no_relatorio": marca is not None,
                "marcado_em": marca["marcado_em"] if marca else None,
                "marcado_por_nome": marca["marcado_por_nome"] if marca else None,
                # Quebra por competencia: so vale para exame marcado.
                "quebra_competencia": bool(marca and marca["quebra_competencia"]),
            })
        return jsonify(resultado)

    @app.route("/api/exames/quebra-competencia", methods=["POST"])
    @login_required
    def api_quebra_competencia_exames():
        """Liga/desliga a quebra por competencia de exames marcados para o
        relatorio: {"isn_exames": [..], "quebra_competencia": true|false}.
        Exame nao marcado -> 400 (a caixa so existe para os marcados)."""
        data = v.corpo_json()
        isns = v.lista_inteiros(data.get("isn_exames"), "isn_exames", maximo_itens=20000)
        quebra = v.booleano(data.get("quebra_competencia"), "quebra_competencia", None)
        if not isns or quebra is None:
            return jsonify({"erro": "informe isn_exames e quebra_competencia"}), 400
        marcados = {int(r["isn_exame"]) for r in db.query(
            "SELECT isn_exame FROM exame_relatorio WHERE isn_exame = ANY(%s::bigint[])", (isns,))}
        nao_marcados = sorted(set(isns) - marcados)
        if nao_marcados:
            return jsonify({"erro": f"marque o exame para o relatorio antes: {nao_marcados[:10]}"}), 400
        db.execute("UPDATE exame_relatorio SET quebra_competencia = %s WHERE isn_exame = ANY(%s::bigint[])",
                   (quebra, isns))
        return jsonify({"ok": True, "alterados": len(marcados)})

    @app.route("/api/exames/relatorio", methods=["POST"])
    @login_required
    def api_marcar_exames_relatorio():
        """Marca (ou desmarca) um ou varios exames para o relatorio:
        {"isn_exames": [..], "no_relatorio": true|false}."""
        data = v.corpo_json()
        isns = v.lista_inteiros(data.get("isn_exames"), "isn_exames", maximo_itens=20000)
        no_relatorio = v.booleano(data.get("no_relatorio"), "no_relatorio", None)
        if not isns or no_relatorio is None:
            return jsonify({"erro": "informe isn_exames e no_relatorio"}), 400
        if no_relatorio:
            try:
                existentes = {int(r["isn_exame"]) for r in db.query_integra(
                    "SELECT isn_exame FROM t_exame WHERE isn_exame = ANY(%s)", (isns,))}
            except ERROS_TABELA_OPCIONAL as exc:
                return resposta_tabela_indisponivel("exames", exc)
            except ERROS_INTEGRA_LENTO as exc:
                return resposta_consulta_lenta("exames", exc)
            desconhecidos = sorted(set(isns) - existentes)
            if desconhecidos:
                return jsonify({"erro": f"exame(s) inexistente(s) no sistema hospitalar: {desconhecidos[:10]}"}), 400
            db.execute(
                """INSERT INTO exame_relatorio (isn_exame, marcado_por)
                   SELECT unnest(%s::bigint[]), %s
                   ON CONFLICT (isn_exame) DO NOTHING""",
                (isns, session["usuario_id"])
            )
        else:
            db.execute("DELETE FROM exame_relatorio WHERE isn_exame = ANY(%s::bigint[])", (isns,))
        total = db.query("SELECT COUNT(*) AS total FROM exame_relatorio", fetchone=True)["total"]
        return jsonify({"ok": True, "total_marcados": total})

    @app.route("/api/exames/marcados", methods=["GET"])
    @login_required
    def api_listar_exames_marcados():
        """Exames marcados na tela Exames (os unicos que podem entrar no
        Resumo de Exames), para o botao "Inserir Exame" da analise de Contas
        Medicas. O filtro de busca e feito no navegador."""
        isns = sorted(isns_exames_relatorio())
        if not isns:
            return jsonify([])
        try:
            exames_integra = db.query_integra(
                """SELECT isn_exame, TRIM(dsc_exame) AS dsc_exame FROM t_exame
                   WHERE isn_exame = ANY(%s) ORDER BY TRIM(dsc_exame), isn_exame""",
                (isns,)
            )
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("exames", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("exames", exc)
        classificacoes = mapa_classificacao_exames(isns)
        return jsonify([
            {"isn_exame": int(ex["isn_exame"]), "dsc_exame": ex["dsc_exame"],
             "classificacao": classificacoes.get(int(ex["isn_exame"]))}
            for ex in exames_integra
        ])

    @app.route("/api/prontuarios/<int:prontuario_id>/exames-inseridos/<competencia>", methods=["POST"])
    @login_required
    def api_inserir_exame_resumo(prontuario_id, competencia):
        """Insere manualmente um exame (marcado na tela Exames) no Resumo de
        Exames da competencia: {"isn_exame": int, "quantidade": int}. Se o
        exame ja tinha um ajuste de quantidade, ele e substituido."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        data = v.corpo_json()
        isn_exame = v.inteiro(data.get("isn_exame"), "isn_exame", obrigatorio=True, minimo=1)
        quantidade = v.inteiro(data.get("quantidade"), "quantidade", minimo=1, maximo=3650, padrao=1)
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if isn_exame not in isns_exames_relatorio():
            return jsonify({"erro": "exame nao esta marcado na tela Cadastros > Exames"}), 400
        db.execute(
            """INSERT INTO prontuario_competencia_exame_quantidade
                   (prontuario_id, competencia, isn_exame, quantidade, inserido, inserido_por)
               VALUES (%s,%s,%s,%s,TRUE,%s)
               ON CONFLICT (prontuario_id, competencia, isn_exame) DO UPDATE SET
                   quantidade = EXCLUDED.quantidade, inserido = TRUE,
                   inserido_por = EXCLUDED.inserido_por, atualizado_em = NOW()""",
            (prontuario_id, competencia, isn_exame, quantidade, session["usuario_id"])
        )
        return jsonify({"ok": True}), 201

    @app.route("/api/prontuarios/<int:prontuario_id>/exames-inseridos/<competencia>/<int:isn_exame>",
               methods=["DELETE"])
    @login_required
    def api_remover_exame_inserido_resumo(prontuario_id, competencia, isn_exame):
        """Remove um exame inserido manualmente no Resumo de Exames (so os
        inseridos; ajustes de exames do historico ficam)."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        db.execute(
            """DELETE FROM prontuario_competencia_exame_quantidade
               WHERE prontuario_id = %s AND competencia = %s AND isn_exame = %s AND inserido = TRUE""",
            (prontuario_id, competencia, isn_exame)
        )
        return jsonify({"ok": True})

    def _competencia_inserida(prontuario, competencia, mes, quebra, rotulo):
        """Competencia gravada de um item incluido manualmente no bloco: o
        bloco, ou "<bloco>@AAAA-MM" quando o item tem quebra por competencia
        (o mes e obrigatorio e tem de estar no periodo do bloco)."""
        if not quebra:
            return competencia
        if not mes or not MES_VALIDO.match(mes):
            raise v.EntradaInvalida(f"escolha a competência ({rotulo} com quebra por competência)")
        if competencia.startswith("AIH"):
            aih = db.query("SELECT data_internacao, data_alta FROM prontuario_aihs WHERE id = %s",
                           (int(competencia[3:]),), fetchone=True)
            meses = meses_do_periodo(aih["data_internacao"], aih["data_alta"] or fim_padrao_aih(prontuario))
        else:
            meses = meses_do_periodo(*limites_internacao_prontuario(prontuario))
        if mes not in meses:
            raise v.EntradaInvalida("competência fora do período da AIH")
        return chave_mes(competencia, mes)

    @app.route("/api/prontuarios/<int:prontuario_id>/prescricao-inseridas/<competencia>", methods=["POST"])
    @login_required
    def api_incluir_prescricao_resumo(prontuario_id, competencia):
        """Inclui manualmente uma palavra-chave de prescricao (so as
        cadastradas e ativas na tela Prescricoes) no Resumo de Prescricao do
        bloco: {"palavra_chave_id": int, "quantidade": int, "mes": "AAAA-MM"}
        (mes so para palavra-chave com quebra por competencia). Se ja havia
        ajuste de quantidade, ele e substituido."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        data = v.corpo_json()
        palavra_chave_id = v.inteiro(data.get("palavra_chave_id"), "palavra-chave", obrigatorio=True, minimo=1)
        quantidade = v.inteiro(data.get("quantidade"), "quantidade", minimo=1, maximo=3650, padrao=1)
        prontuario, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        pc = db.query("SELECT id, quebra_competencia FROM palavras_chave_prescricao WHERE id = %s AND ativo = TRUE",
                      (palavra_chave_id,), fetchone=True)
        if not pc:
            return jsonify({"erro": "escolha uma palavra-chave cadastrada (Cadastros > Prescrições)"}), 400
        gravada = _competencia_inserida(prontuario, competencia, str(data.get("mes") or "").strip(),
                                        pc["quebra_competencia"], "palavra-chave")
        db.execute(
            """INSERT INTO prontuario_competencia_prescricao_quantidade
                   (prontuario_id, competencia, palavra_chave_id, quantidade, inserido, inserido_por)
               VALUES (%s,%s,%s,%s,TRUE,%s)
               ON CONFLICT (prontuario_id, competencia, palavra_chave_id) DO UPDATE SET
                   quantidade = EXCLUDED.quantidade, inserido = TRUE,
                   inserido_por = EXCLUDED.inserido_por, atualizado_em = NOW()""",
            (prontuario_id, gravada, palavra_chave_id, quantidade, session["usuario_id"])
        )
        return jsonify({"ok": True, "competencia": gravada}), 201

    @app.route("/api/prontuarios/<int:prontuario_id>/prescricao-inseridas/<competencia>/<int:palavra_chave_id>",
               methods=["DELETE"])
    @login_required
    def api_remover_prescricao_inserida_resumo(prontuario_id, competencia, palavra_chave_id):
        """Remove uma palavra-chave incluida manualmente no Resumo de
        Prescricao (so as incluidas). ?mes=AAAA-MM para a de um mes."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        mes = (request.args.get("mes") or "").strip()
        if mes and not MES_VALIDO.match(mes):
            return jsonify({"erro": "competencia invalida"}), 400
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        db.execute(
            """DELETE FROM prontuario_competencia_prescricao_quantidade
               WHERE prontuario_id = %s AND competencia = %s AND palavra_chave_id = %s AND inserido = TRUE""",
            (prontuario_id, chave_mes(competencia, mes) if mes else competencia, palavra_chave_id)
        )
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - PRONTUARIOS / FLUXO
    # -----------------------------------------------------------
    @app.route("/api/prontuarios", methods=["GET"])
    @login_required
    def api_listar_prontuarios():
        args = request.args
        status = v.escolha(args.get("status"), "status", FLUXO_ORDEM)
        busca = v.termo_busca(args.get("q"))
        numero = v.termo_busca(args.get("numero"))
        nome = v.termo_busca(args.get("nome"))
        data_inicio = v.data_iso(args.get("data_inicio"), "data inicial")
        data_fim = v.data_iso(args.get("data_fim"), "data final")
        # Devolvidos ao SOP aguardando confirmacao: "1" so eles, "0" sem eles.
        aguardando_sop = args.get("aguardando_sop")

        sql = """
            SELECT p.*,
                (SELECT COUNT(*) FROM pendencias pe
                    WHERE pe.prontuario_id = p.id AND pe.status != 'confirmada') AS pendencias_abertas,
                (SELECT EXISTS (
                    SELECT 1 FROM pendencias pe
                    JOIN tipos_pendencia tp ON tp.id = pe.tipo_pendencia_id
                    WHERE pe.prontuario_id = p.id AND pe.status != 'confirmada'
                      AND tp.descricao ILIKE %s
                )) AS tem_pendencia_nota_fiscal,
                (SELECT MAX(m.data_movimentacao) FROM movimentacoes m
                    WHERE m.prontuario_id = p.id AND m.destino = 'sop') AS entrou_sop_em,
                (SELECT MAX(m.data_movimentacao) FROM movimentacoes m
                    WHERE m.prontuario_id = p.id AND m.destino = 'unidade') AS enviado_unidade_em,
                (SELECT nome FROM usuarios WHERE id = p.recebido_contas_medicas_usuario_id)
                    AS recebido_contas_medicas_usuario_nome,
                (SELECT m.origem FROM movimentacoes m
                    WHERE m.prontuario_id = p.id AND m.destino = 'contas_medicas'
                    ORDER BY m.data_movimentacao DESC LIMIT 1) AS origem_contas_medicas,
                (SELECT u.nome FROM movimentacoes m JOIN usuarios u ON u.id = m.usuario_id
                    WHERE m.prontuario_id = p.id AND m.destino = 'pronto_faturamento'
                      AND m.origem NOT IN ('auditoria', 'conferencia_nota')
                    ORDER BY m.data_movimentacao DESC LIMIT 1) AS faturamento_usuario_nome,
                (SELECT nome FROM usuarios WHERE id = p.auditoria_analisado_usuario_id)
                    AS auditoria_analisado_usuario_nome,
                (SELECT nome FROM usuarios WHERE id = p.conferencia_nota_analisado_usuario_id)
                    AS conferencia_nota_analisado_usuario_nome,
                (SELECT u.nome FROM movimentacoes m JOIN usuarios u ON u.id = m.usuario_id
                    WHERE m.prontuario_id = p.id AND m.destino = 'digitacao'
                    ORDER BY m.data_movimentacao DESC LIMIT 1) AS digitacao_usuario_nome,
                (SELECT u.nome FROM movimentacoes m JOIN usuarios u ON u.id = m.usuario_id
                    WHERE m.prontuario_id = p.id AND m.destino = 'finalizado'
                    ORDER BY m.data_movimentacao DESC LIMIT 1) AS finalizado_usuario_nome,
                (SELECT u.nome FROM movimentacoes m JOIN usuarios u ON u.id = m.usuario_id
                    WHERE m.prontuario_id = p.id AND m.destino = 'nac'
                    ORDER BY m.data_movimentacao DESC LIMIT 1) AS nac_usuario_nome,
                (SELECT u.nome FROM movimentacoes m JOIN usuarios u ON u.id = m.usuario_id
                    WHERE m.prontuario_id = p.id AND m.destino = 'nao_faturado'
                    ORDER BY m.data_movimentacao DESC LIMIT 1) AS nao_faturado_usuario_nome
            FROM prontuarios p
            WHERE 1=1
        """
        params = ["%nota fiscal%"]
        if status:
            sql += " AND p.status_atual = %s"
            params.append(status)
        if aguardando_sop in ("0", "1"):
            sql += " AND p.aguardando_recebimento_sop = %s"
            params.append(aguardando_sop == "1")
        if busca:
            sql += f" AND (p.numero_prontuario ILIKE %s OR {sql_sem_acento('p.paciente_nome')} ILIKE {sql_sem_acento('%s')})"
            params += [f"%{busca}%", f"%{busca}%"]
        if numero:
            sql += " AND p.numero_prontuario ILIKE %s"
            params.append(f"%{numero}%")
        if nome:
            sql += f" AND {sql_sem_acento('p.paciente_nome')} ILIKE {sql_sem_acento('%s')}"
            params.append(f"%{nome}%")
        if data_inicio:
            sql += " AND p.data_internacao >= %s"
            params.append(data_inicio)
        if data_fim:
            sql += " AND p.data_internacao <= %s"
            params.append(data_fim)
        if session.get("perfil") not in PERFIS_SEM_RESTRICAO_UNIDADE and session.get("unidade_ids"):
            sql += " AND p.unidade_id = ANY(%s)"
            params.append(session.get("unidade_ids"))
        if (status == "pronto_faturamento"
                and session.get("perfil") not in PERFIS_SEM_RESTRICAO_FATURAMENTO
                and not usuario_tem_permissao("visualizar_todos")):
            # So ve quem enviou por ultimo para o faturamento (exclui retornos
            # da auditoria e da conferencia de nota - ver "Enviado por" em
            # faturamento_usuario_nome).
            sql += """ AND (SELECT m.usuario_id FROM movimentacoes m
                            WHERE m.prontuario_id = p.id AND m.destino = 'pronto_faturamento'
                              AND m.origem NOT IN ('auditoria', 'conferencia_nota')
                            ORDER BY m.data_movimentacao DESC LIMIT 1) = %s"""
            params.append(session.get("usuario_id"))
        sql += " ORDER BY p.atualizado_em DESC"

        rows = db.query(sql, params)
        anexar_unidade_nome(rows)
        anexar_internacao_total(rows)
        anexar_clinicas_especiais(rows)
        anexar_isn_internacao(rows)
        anexar_situacao_alta(rows)

        agora = agora_local()
        for row in rows:
            if row["status_atual"] == "sop" and row["entrou_sop_em"]:
                row["horas_uteis_no_sop"] = round(horas_uteis_decorridas(row["entrou_sop_em"], agora), 2)
            else:
                row["horas_uteis_no_sop"] = None

            if row["status_atual"] == "unidade" and row["recebido_unidade_em"]:
                row["horas_uteis_na_unidade"] = round(horas_uteis_decorridas(row["recebido_unidade_em"], agora), 2)
            else:
                row["horas_uteis_na_unidade"] = None

            # Tempo na unidade contado desde o envio (inclui a espera pela
            # confirmacao de recebimento) - usado na lista do SOP.
            if row["status_atual"] == "unidade" and row["enviado_unidade_em"]:
                row["horas_uteis_desde_envio_unidade"] = round(
                    horas_uteis_decorridas(row["enviado_unidade_em"], agora), 2)
            else:
                row["horas_uteis_desde_envio_unidade"] = None

            row["dias_desde_alta"] = (agora.date() - row["data_alta"]).days if row["data_alta"] else None

        return jsonify(rows)

    @app.route("/api/prontuarios/<int:prontuario_id>", methods=["GET"])
    @login_required
    def api_obter_prontuario(prontuario_id):
        row = db.query(
            """SELECT p.*,
                (SELECT COUNT(*) FROM pendencias pe
                    WHERE pe.prontuario_id = p.id AND pe.status != 'confirmada') AS pendencias_abertas
               FROM prontuarios p
               WHERE p.id = %s""",
            (prontuario_id,), fetchone=True
        )
        if not row:
            return jsonify({"erro": "prontuario nao encontrado"}), 404
        if not prontuario_da_unidade_do_usuario(row):
            return jsonify({"erro": "sem permissao para ver este prontuario"}), 403
        anexar_unidade_nome(row)
        return jsonify(row)

    @app.route("/api/prontuarios/<int:prontuario_id>/mover", methods=["POST"])
    @login_required
    def api_mover_prontuario(prontuario_id):
        data = v.corpo_json()
        destino = data.get("destino")
        observacao = v.texto(data.get("observacao"), "observacao", 2000, padrao="", multilinha=True)

        if destino not in FLUXO_ORDEM:
            return jsonify({"erro": "status de destino invalido"}), 400

        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if session.get("perfil") == "operador" and destino != "sop":
            return jsonify({"erro": "perfil operador so pode enviar o prontuario para o SOP"}), 403
        if destino not in destinos_permitidos_usuario():
            return jsonify({"erro": "seu perfil nao pode enviar o prontuario para este destino"}), 403
        if atual["status_atual"] == "sop" and atual.get("aguardando_recebimento_sop"):
            return jsonify({"erro": "confirme o recebimento do prontuario devolvido antes de movimenta-lo"}), 409

        # Regra de negocio: so pode ir para "contas_medicas" ou alem quando nao
        # houver pendencia cadastrada, ou todas estiverem confirmadas pelo SOP
        # (uma pendencia "resolvida" pela unidade ainda aguarda confirmacao).
        # Excecao: marcar como "nao_faturado" (mesmo com pendencia em aberto) e
        # arquivar (ir para "nac") um prontuario que ja esta em "nao_faturado"
        # sao permitidos mesmo com pendencia, pois o prontuario nao vai mais
        # avancar no faturamento.
        bloqueia_pendencia = destino in ("contas_medicas", "pronto_faturamento", "auditoria", "conferencia_nota",
                                          "digitacao", "finalizado", "nac")
        if destino == "nao_faturado":
            bloqueia_pendencia = False
        elif destino == "nac" and atual["status_atual"] == "nao_faturado":
            bloqueia_pendencia = False
        if bloqueia_pendencia:
            abertas = db.query(
                "SELECT COUNT(*) AS total FROM pendencias WHERE prontuario_id = %s AND status != 'confirmada'",
                (prontuario_id,), fetchone=True
            )
            if abertas["total"] > 0:
                return jsonify({
                    "erro": "prontuario possui pendencias nao confirmadas e nao pode avancar",
                    "pendencias_abertas": abertas["total"]
                }), 409

        unidade_envio = None
        if destino == "unidade":
            # O SOP escolhe para qual unidade o prontuario volta: uma das
            # unidades do historico de internacao/atual ou uma unidade local.
            unidade_envio = v.inteiro(data.get("unidade_id"), "unidade de destino", obrigatorio=True)
            _, historico = historico_internacao_prontuario(atual)
            opcoes = {u["id"]: u["nome"] for u in unidades_do_prontuario(atual, historico)}
            if unidade_envio not in opcoes:
                return jsonify({"erro": "unidade de destino nao pertence a este prontuario"}), 400
            observacao = (f"Enviado para a unidade {opcoes[unidade_envio]}"
                          + (f" - {observacao}" if observacao else ""))[:2000]

        if destino == "contas_medicas":
            # Toda nova chegada em contas_medicas exige nova confirmacao de entrega.
            db.execute(
                "UPDATE prontuarios SET status_atual = %s, recebido_contas_medicas_em = NULL WHERE id = %s",
                (destino, prontuario_id)
            )
        elif destino == "unidade":
            # Toda nova chegada na unidade (vinda do SOP) exige nova confirmacao de entrega.
            db.execute(
                "UPDATE prontuarios SET status_atual = %s, unidade_id = %s, recebido_unidade_em = NULL WHERE id = %s",
                (destino, unidade_envio, prontuario_id)
            )
        elif destino == "nac":
            # Arquivamento (Contas Medicas -> NAC): exige nova confirmacao de entrega.
            db.execute(
                "UPDATE prontuarios SET status_atual = %s, recebido_nac_em = NULL WHERE id = %s",
                (destino, prontuario_id)
            )
        elif destino == "sop" and atual["status_atual"] in ("unidade", "contas_medicas"):
            # Devolvido ao SOP pela Unidade ou por Contas Medicas: fica em
            # "Prontuarios Devolvidos" ate o SOP confirmar o recebimento.
            db.execute(
                """UPDATE prontuarios SET status_atual = %s, aguardando_recebimento_sop = TRUE,
                       devolvido_sop_por = %s, recebido_sop_em = NULL, recebido_sop_usuario_id = NULL
                   WHERE id = %s""",
                (destino, atual["status_atual"], prontuario_id)
            )
        else:
            db.execute(
                "UPDATE prontuarios SET status_atual = %s WHERE id = %s",
                (destino, prontuario_id)
            )
        db.execute(
            """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
               VALUES (%s,%s,%s,%s,%s)""",
            (prontuario_id, atual["status_atual"], destino, session["usuario_id"], observacao)
        )
        encerrar_analises_abertas(prontuario_id)
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/devolver-para-faturamento", methods=["POST"])
    @login_required
    def api_devolver_para_faturamento(prontuario_id):
        """Devolve um prontuario Em Digitacao, Faturado ou Nao Faturado de
        volta para Faturamento, atribuindo a movimentacao a quem o colocou no
        status atual (quem enviou para digitacao, ou quem marcou como
        Faturado/Nao Faturado), nao a quem clicou em devolver - assim ele
        volta a aparecer na lista de Faturamento de quem o analisou (ver
        restricao de visibilidade em api_listar_prontuarios)."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] not in ("digitacao", "finalizado", "nao_faturado"):
            return jsonify({"erro": "prontuario nao esta em digitacao, faturado nem marcado como nao faturado"}), 400
        if "pronto_faturamento" not in destinos_permitidos_usuario():
            return jsonify({"erro": "seu perfil nao pode devolver este prontuario para o faturamento"}), 403

        responsavel = db.query(
            """SELECT m.usuario_id FROM movimentacoes m
               WHERE m.prontuario_id = %s AND m.destino = %s
               ORDER BY m.data_movimentacao DESC LIMIT 1""",
            (prontuario_id, atual["status_atual"]), fetchone=True
        )
        usuario_id = responsavel["usuario_id"] if responsavel else session["usuario_id"]

        db.execute(
            "UPDATE prontuarios SET status_atual = 'pronto_faturamento' WHERE id = %s",
            (prontuario_id,)
        )
        db.execute(
            """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
               VALUES (%s,%s,'pronto_faturamento',%s,%s)""",
            (prontuario_id, atual["status_atual"], usuario_id,
             "Devolvido para o Faturamento, para quem marcou o prontuario")
        )
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    def usuarios_responsaveis_contas_medicas():
        """Usuarios ativos que podem assumir um prontuario em Contas Medicas:
        admin ou perfil ativo com a pagina Contas Medicas."""
        return db.query(
            """SELECT u.id, u.nome, u.perfil FROM usuarios u
               WHERE u.ativo AND (u.perfil = 'admin' OR EXISTS (
                   SELECT 1 FROM perfis pf JOIN perfil_paginas pp ON pp.perfil_id = pf.id
                   WHERE pf.nome = u.perfil AND pf.ativo AND pp.pagina = 'contas_medicas'))
               ORDER BY u.nome"""
        )

    @app.route("/api/contas-medicas/responsaveis", methods=["GET"])
    @login_required
    def api_responsaveis_contas_medicas():
        """Opcoes de "Alterar Responsavel" (so para quem tem a permissao)."""
        if not usuario_tem_permissao("alterar_responsavel"):
            return jsonify({"erro": "seu perfil nao pode alterar o responsavel pelo prontuario"}), 403
        return jsonify(usuarios_responsaveis_contas_medicas())

    @app.route("/api/prontuarios/<int:prontuario_id>/alterar-responsavel", methods=["POST"])
    @login_required
    def api_alterar_responsavel_prontuario(prontuario_id):
        """Troca o usuario responsavel pelo prontuario na etapa atual de
        Contas Medicas (ver ETAPAS_ALTERAR_RESPONSAVEL). O responsavel e
        derivado das movimentacoes (imutaveis), entao a troca grava uma nova
        movimentacao na mesma etapa (origem = destino) em nome do novo
        responsavel, com a observacao de quem fez a troca - em Faturamento o
        prontuario passa para a lista do novo faturista. Em Auditoria e
        Conferencia de Nota tambem atualiza quem analisou (coluna exibida na
        aba)."""
        if not usuario_tem_permissao("alterar_responsavel"):
            return jsonify({"erro": "seu perfil nao pode alterar o responsavel pelo prontuario"}), 403
        data = v.corpo_json()
        novo_id = v.inteiro(data.get("usuario_id"), "usuario responsavel", obrigatorio=True)

        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        status = atual["status_atual"]
        if status not in ETAPAS_ALTERAR_RESPONSAVEL:
            return jsonify({"erro": "o responsavel so pode ser alterado em Faturamento, Auditoria, "
                                    "Conferencia de Nota, Digitacao, Faturados e Nao Faturados"}), 400

        elegiveis = {u["id"]: u["nome"] for u in usuarios_responsaveis_contas_medicas()}
        if novo_id not in elegiveis:
            return jsonify({"erro": "usuario invalido, inativo ou sem acesso a Contas Medicas"}), 400
        anterior_id = responsavel_atual_prontuario(atual)
        if anterior_id == novo_id:
            return jsonify({"erro": "este usuario ja e o responsavel pelo prontuario"}), 409

        anterior = db.query("SELECT nome FROM usuarios WHERE id = %s", (anterior_id,), fetchone=True) \
            if anterior_id else None
        observacao = (f"Responsável alterado de {anterior['nome'] if anterior else 'ninguém'} "
                      f"para {elegiveis[novo_id]} por {session.get('nome') or 'usuário'}")[:2000]

        if status == "auditoria":
            db.execute(
                "UPDATE prontuarios SET auditoria_analisado_usuario_id = %s WHERE id = %s",
                (novo_id, prontuario_id)
            )
        elif status == "conferencia_nota":
            db.execute(
                "UPDATE prontuarios SET conferencia_nota_analisado_usuario_id = %s WHERE id = %s",
                (novo_id, prontuario_id)
            )
        db.execute(
            """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
               VALUES (%s,%s,%s,%s,%s)""",
            (prontuario_id, status, status, novo_id, observacao)
        )
        return jsonify({"ok": True, "status_atual": status,
                        "responsavel_id": novo_id, "responsavel_nome": elegiveis[novo_id]})

    @app.route("/api/prontuarios/<int:prontuario_id>/unidades-envio", methods=["GET"])
    @login_required
    def api_unidades_envio_prontuario(prontuario_id):
        """Opcoes de unidade para "Enviar p/ Unidade" (ver unidades_do_prontuario)."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        _, historico = historico_internacao_prontuario(atual)
        return jsonify({"atual": atual.get("unidade_id"),
                        "unidades": unidades_do_prontuario(atual, historico)})

    @app.route("/api/prontuarios/<int:prontuario_id>/confirmar-recebimento", methods=["POST"])
    @login_required
    def api_confirmar_recebimento_prontuario(prontuario_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] != "contas_medicas":
            return jsonify({"erro": "prontuario nao esta aguardando recebimento em contas medicas"}), 400
        if atual["recebido_contas_medicas_em"]:
            return jsonify({"erro": "entrega deste prontuario ja foi confirmada"}), 409

        db.execute(
            "UPDATE prontuarios SET recebido_contas_medicas_em = NOW(), recebido_contas_medicas_usuario_id = %s WHERE id = %s",
            (session["usuario_id"], prontuario_id)
        )
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/recusar-entrega", methods=["POST"])
    @login_required
    def api_recusar_entrega_prontuario(prontuario_id):
        """Recusa a entrega de um prontuario enviado pelo SOP (aba "Enviados
        pelo SOP", ainda sem confirmacao): ele volta direto para "Prontuarios
        no SOP" (sem passar por "Devolvidos", que exigiria nova confirmacao
        de recebimento no SOP), e a movimentacao fica em nome de quem o
        encaminhou para Contas Medicas."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] != "contas_medicas" or atual["recebido_contas_medicas_em"]:
            return jsonify({"erro": "prontuario nao esta aguardando confirmacao de entrega em contas medicas"}), 400
        if "sop" not in destinos_permitidos_usuario():
            return jsonify({"erro": "seu perfil nao pode devolver o prontuario para o SOP"}), 403
        envio = db.query(
            """SELECT m.origem, m.usuario_id FROM movimentacoes m
               WHERE m.prontuario_id = %s AND m.destino = 'contas_medicas'
               ORDER BY m.data_movimentacao DESC, m.id DESC LIMIT 1""",
            (prontuario_id,), fetchone=True
        )
        if not envio or envio["origem"] != "sop":
            return jsonify({"erro": "so e possivel recusar a entrega de prontuario enviado pelo SOP"}), 400
        data = v.corpo_json()
        motivo = v.texto(data.get("motivo"), "motivo", 1000, padrao="", multilinha=True)
        observacao = (f"Entrega recusada por Contas Médicas ({session.get('nome') or 'usuário'})"
                      + (f" - {motivo}" if motivo else ""))[:2000]

        db.execute(
            """UPDATE prontuarios SET status_atual = 'sop', aguardando_recebimento_sop = FALSE,
                   recebido_contas_medicas_em = NULL, recebido_contas_medicas_usuario_id = NULL
               WHERE id = %s""",
            (prontuario_id,)
        )
        db.execute(
            """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
               VALUES (%s,'contas_medicas','sop',%s,%s)""",
            (prontuario_id, envio["usuario_id"] or session["usuario_id"], observacao)
        )
        encerrar_analises_abertas(prontuario_id)
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/localizacao-fisica", methods=["PUT"])
    @login_required
    def api_editar_localizacao_fisica(prontuario_id):
        """Atualiza onde o prontuario fisico esta guardado (prateleira/armario/
        setor) - usado nas telas SOP, Contas Medicas e NAC, onde o prontuario
        pode mudar de lugar fisico mesmo sem mudar de status no fluxo."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        data = v.corpo_json()
        localizacao = v.texto(data.get("localizacao_fisica"), "localizacao fisica", 120)
        db.execute(
            "UPDATE prontuarios SET localizacao_fisica = %s WHERE id = %s",
            (localizacao, prontuario_id)
        )
        return jsonify({"ok": True, "localizacao_fisica": localizacao})

    @app.route("/api/prontuarios/<int:prontuario_id>/endereco", methods=["PUT"])
    @login_required
    def api_editar_endereco_prontuario(prontuario_id):
        """Grava o endereco do paciente editado no SOP (Dados do Prontuario
        em Analisar, Contas Medicas): a partir dai ele vale no lugar do
        endereco de t_internacao. Campos vazios ficam NULL."""
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        valores = validar_endereco(v.corpo_json())
        colunas = sorted(valores)
        atualizado = db.query(
            psql.SQL("""UPDATE prontuarios SET {}, end_atualizado_em = NOW(), atualizado_em = NOW()
                        WHERE id = %s RETURNING *""").format(
                psql.SQL(", ").join(psql.SQL("{} = %s").format(psql.Identifier(c)) for c in colunas)),
            [valores[c] for c in colunas] + [prontuario_id], fetchone=True, commit=True
        )
        return jsonify({"ok": True, **endereco_do_prontuario(atualizado, None)})

    @app.route("/api/cep/<cep>")
    @login_required
    def api_buscar_cep(cep):
        """Endereco do CEP pelo ViaCEP (consulta feita pelo servidor; so o
        CEP sai da rede)."""
        cep = re.sub(r"\D", "", cep or "")
        if len(cep) != 8:
            return jsonify({"erro": "CEP deve ter 8 dígitos"}), 400
        try:
            endereco = consultar_cep(cep)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            app.logger.warning("consulta de CEP falhou: %s", type(exc).__name__)
            return jsonify({"erro": "Não foi possível consultar o CEP agora. Preencha o endereço manualmente."}), 502
        if not endereco:
            return jsonify({"erro": "CEP não encontrado"}), 404
        return jsonify(endereco)

    @app.route("/api/prontuarios/<int:prontuario_id>/valores-faturamento/<competencia>", methods=["PUT"])
    @login_required
    def api_editar_valores_faturamento(prontuario_id, competencia):
        """Salva os dias de internacao do mes, um valor por tipo de diaria
        (ver tela Clinicas), e a diaria de acompanhante do mes. A diaria de
        acompanhante e, por padrao, a soma dos tipos marcados com
        acompanhante = TRUE; "diaria_acompanhante" com numero grava um valor
        ajustado, e null volta a usar a soma automatica (ausente = nao mexe).
        "permanencia_maior" segue a mesma regra (null = calculada). Caixas de
        confirmacao (desmarcada = deduzida dos relatorios): "confirmados"
        {tipo_diaria_id: bool}, "diaria_acompanhante_confirmado" e
        "permanencia_maior_confirmado" (ausentes = nao mexem)."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        data = v.corpo_json()
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        dias_por_tipo = data.get("dias_por_tipo") or {}
        if not isinstance(dias_por_tipo, dict):
            return jsonify({"erro": "dias_por_tipo invalido"}), 400
        confirmados = data.get("confirmados") or {}
        if not isinstance(confirmados, dict) or any(not isinstance(c, bool) for c in confirmados.values()):
            return jsonify({"erro": "confirmados invalido"}), 400
        # Colunas da linha de faturamento enviadas (as ausentes nao mudam).
        faturamento = {}
        for campo, rotulo in (("diaria_acompanhante", "diaria de acompanhante"),
                              ("permanencia_maior", "permanencia maior")):
            if campo in data:
                faturamento[campo] = None if data[campo] in (None, "") else v.inteiro(
                    data[campo], rotulo, obrigatorio=True, minimo=0, maximo=3650)
        for campo, chave in (("acompanhante_confirmado", "diaria_acompanhante_confirmado"),
                             ("permanencia_maior_confirmado", "permanencia_maior_confirmado")):
            if chave in data:
                if not isinstance(data[chave], bool):
                    return jsonify({"erro": f"{chave} invalido"}), 400
                faturamento[campo] = data[chave]
        # Diaria de acompanhante com quebra por competencia: um valor e uma
        # caixa por mes {"AAAA-MM": dias|null} e {"AAAA-MM": bool}.
        faturamento_meses = {}
        for chave, campo, booleano in (("diaria_acompanhante_meses", "diaria_acompanhante", False),
                                       ("diaria_acompanhante_confirmado_meses", "acompanhante_confirmado", True)):
            valores = data.get(chave) or {}
            if not isinstance(valores, dict) or any(not MES_VALIDO.match(str(m)) for m in valores):
                return jsonify({"erro": f"{chave} invalido"}), 400
            for mes, valor in valores.items():
                if booleano:
                    if not isinstance(valor, bool):
                        return jsonify({"erro": f"{chave} invalido"}), 400
                else:
                    valor = None if valor in (None, "") else v.inteiro(
                        valor, "diaria de acompanhante", obrigatorio=True, minimo=0, maximo=3650)
                faturamento_meses.setdefault(mes, {})[campo] = valor
        if not dias_por_tipo and not faturamento and not faturamento_meses:
            return jsonify({"erro": "dias_por_tipo ou diaria_acompanhante e obrigatorio"}), 400

        for chave_tipo, dias in dias_por_tipo.items():
            tipo_diaria_id, competencia_ajuste = chave_do_ajuste(competencia, chave_tipo, "tipo_diaria_id")
            confirmado = confirmados.get(str(chave_tipo))
            db.execute(
                """INSERT INTO prontuario_competencia_dias_tipo
                       (prontuario_id, competencia, tipo_diaria_id, dias, confirmado)
                   VALUES (%s,%s,%s,%s,COALESCE(%s, TRUE))
                   ON CONFLICT (prontuario_id, competencia, tipo_diaria_id) DO UPDATE SET
                       dias = EXCLUDED.dias,
                       confirmado = COALESCE(%s, prontuario_competencia_dias_tipo.confirmado),
                       atualizado_em = NOW()""",
                (prontuario_id, competencia_ajuste, tipo_diaria_id,
                 v.inteiro(dias, "dias", obrigatorio=True, minimo=0, maximo=3650),
                 confirmado, confirmado)
            )

        def gravar_faturamento(chave_competencia_ajuste, valores):
            # Nomes de coluna vem das listas fixas acima, nunca do corpo da requisicao.
            colunas = list(valores)
            db.execute(
                f"""INSERT INTO prontuario_competencia_faturamento
                        (prontuario_id, competencia, {", ".join(colunas)})
                    VALUES (%s,%s,{", ".join(["%s"] * len(colunas))})
                    ON CONFLICT (prontuario_id, competencia) DO UPDATE SET
                        {", ".join(f"{c} = EXCLUDED.{c}" for c in colunas)}, atualizado_em = NOW()""",
                (prontuario_id, chave_competencia_ajuste, *valores.values())
            )

        if faturamento:
            gravar_faturamento(competencia, faturamento)
        for mes, valores in faturamento_meses.items():
            gravar_faturamento(chave_mes(competencia, mes), valores)

        salvo = db.query(
            """SELECT pcdt.tipo_diaria_id, pcdt.dias, td.nome, td.acompanhante
               FROM prontuario_competencia_dias_tipo pcdt
               JOIN tipos_diaria_clinica td ON td.id = pcdt.tipo_diaria_id
               WHERE pcdt.prontuario_id = %s AND pcdt.competencia = %s
               ORDER BY td.nome""",
            (prontuario_id, competencia)
        )
        fat = db.query(
            """SELECT diaria_acompanhante, permanencia_maior FROM prontuario_competencia_faturamento
               WHERE prontuario_id = %s AND competencia = %s""",
            (prontuario_id, competencia), fetchone=True
        ) or {}
        ajustada = fat.get("diaria_acompanhante")
        calculada = sum(l["dias"] for l in salvo if l["acompanhante"])
        return jsonify({"dias_por_tipo": salvo,
                        "diaria_acompanhante": ajustada if ajustada is not None else calculada,
                        "diaria_acompanhante_ajustada": ajustada is not None,
                        "permanencia_maior": fat.get("permanencia_maior"),
                        "permanencia_maior_ajustada": fat.get("permanencia_maior") is not None})

    @app.route("/api/prontuarios/<int:prontuario_id>/quantidade-exames/<competencia>", methods=["PUT"])
    @login_required
    def api_editar_quantidade_exame_resumo(prontuario_id, competencia):
        """Salva um ajuste manual na quantidade de exames do Resumo de
        Exames do mes, um valor por exame (isn_exame)."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        data = v.corpo_json()
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        quantidade_exames = data.get("quantidade_exames")
        if not isinstance(quantidade_exames, dict) or not quantidade_exames:
            return jsonify({"erro": "quantidade_exames e obrigatorio"}), 400

        # Chave "isn_exame" ou "isn_exame@AAAA-MM" (mes, quebra por competencia).
        for chave_exame, quantidade in quantidade_exames.items():
            isn_exame, competencia_ajuste = chave_do_ajuste(competencia, chave_exame, "isn_exame")
            db.execute(
                """INSERT INTO prontuario_competencia_exame_quantidade
                       (prontuario_id, competencia, isn_exame, quantidade)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (prontuario_id, competencia, isn_exame) DO UPDATE SET
                       quantidade = EXCLUDED.quantidade, atualizado_em = NOW()""",
                (prontuario_id, competencia_ajuste, isn_exame,
                 v.inteiro(quantidade, "quantidade", obrigatorio=True, minimo=0, maximo=3650))
            )

        salvo = db.query(
            """SELECT isn_exame, quantidade FROM prontuario_competencia_exame_quantidade
               WHERE prontuario_id = %s AND competencia = %s""",
            (prontuario_id, competencia)
        )
        return jsonify(salvo)

    @app.route("/api/prontuarios/<int:prontuario_id>/quantidade-prescricao/<competencia>", methods=["PUT"])
    @login_required
    def api_editar_quantidade_prescricao_resumo(prontuario_id, competencia):
        """Salva um ajuste manual na quantidade do Resumo de Prescrição do
        mes, um valor por palavra-chave (palavra_chave_id)."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        data = v.corpo_json()
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        quantidade_prescricao = data.get("quantidade_prescricao")
        if not isinstance(quantidade_prescricao, dict) or not quantidade_prescricao:
            return jsonify({"erro": "quantidade_prescricao e obrigatorio"}), 400

        # Chave "palavra_chave_id" ou "palavra_chave_id@AAAA-MM" (mes).
        valores = [(*chave_do_ajuste(competencia, chave_pc, "palavra_chave_id"),
                    v.inteiro(qtd, "quantidade", obrigatorio=True, minimo=0, maximo=3650))
                   for chave_pc, qtd in quantidade_prescricao.items()]
        try:
            for palavra_chave_id, competencia_ajuste, quantidade in valores:
                db.execute(
                    """INSERT INTO prontuario_competencia_prescricao_quantidade
                           (prontuario_id, competencia, palavra_chave_id, quantidade)
                       VALUES (%s,%s,%s,%s)
                       ON CONFLICT (prontuario_id, competencia, palavra_chave_id) DO UPDATE SET
                           quantidade = EXCLUDED.quantidade, atualizado_em = NOW()""",
                    (prontuario_id, competencia_ajuste, palavra_chave_id, quantidade)
                )
        except psycopg2.errors.ForeignKeyViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "palavra-chave de prescricao nao encontrada"}), 400

        salvo = db.query(
            """SELECT pcpq.palavra_chave_id, pcpq.quantidade, pc.palavra, pc.codigo
               FROM prontuario_competencia_prescricao_quantidade pcpq
               JOIN palavras_chave_prescricao pc ON pc.id = pcpq.palavra_chave_id
               WHERE pcpq.prontuario_id = %s AND pcpq.competencia = %s
               ORDER BY pc.palavra""",
            (prontuario_id, competencia)
        )
        return jsonify(salvo)

    @app.route("/api/prontuarios/<int:prontuario_id>/quantidade-evolucao/<competencia>", methods=["PUT"])
    @login_required
    def api_editar_quantidade_evolucao_resumo(prontuario_id, competencia):
        """Salva um ajuste manual na quantidade do Resumo de Evolução do mes,
        um valor por palavra-chave de evolucao (palavra_chave_id)."""
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        data = v.corpo_json()
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        quantidade_evolucao = data.get("quantidade_evolucao")
        if not isinstance(quantidade_evolucao, dict) or not quantidade_evolucao:
            return jsonify({"erro": "quantidade_evolucao e obrigatorio"}), 400
        # Chave "palavra_chave_id" ou "palavra_chave_id@AAAA-MM" (mes).
        valores = [(*chave_do_ajuste(competencia, pid, "palavra_chave_id"),
                    v.inteiro(qtd, "quantidade", obrigatorio=True, minimo=0, maximo=3650))
                   for pid, qtd in quantidade_evolucao.items()]
        try:
            for palavra_chave_id, competencia_ajuste, quantidade in valores:
                db.execute(
                    """INSERT INTO prontuario_competencia_evolucao_quantidade
                           (prontuario_id, competencia, palavra_chave_id, quantidade)
                       VALUES (%s,%s,%s,%s)
                       ON CONFLICT (prontuario_id, competencia, palavra_chave_id) DO UPDATE SET
                           quantidade = EXCLUDED.quantidade, atualizado_em = NOW()""",
                    (prontuario_id, competencia_ajuste, palavra_chave_id, quantidade)
                )
        except psycopg2.errors.ForeignKeyViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "palavra-chave de evolucao nao encontrada"}), 400

        salvo = db.query(
            """SELECT pceq.palavra_chave_id, pceq.quantidade, pc.palavra, pc.conselho, pc.codigo
               FROM prontuario_competencia_evolucao_quantidade pceq
               JOIN palavras_chave_evolucao pc ON pc.id = pceq.palavra_chave_id
               WHERE pceq.prontuario_id = %s AND pceq.competencia = %s
               ORDER BY pc.conselho, pc.palavra""",
            (prontuario_id, competencia)
        )
        return jsonify(salvo)

    @app.route("/api/cid10/buscar", methods=["GET"])
    @login_required
    def api_buscar_cid10():
        """Busca por codigo ou descricao no catalogo de CID10 do sistema
        hospitalar, para o autocomplete de edicao de CID em Contas Medicas."""
        termo = v.termo_busca(request.args.get("q"))
        if not termo or len(termo) < 2:
            return jsonify([])
        try:
            linhas = db.query_integra(
                """SELECT isn_cid10, cod_cid10, dsc_cid10 FROM t_cid10
                   WHERE cod_cid10 ILIKE %s OR dsc_cid10 ILIKE %s
                   ORDER BY cod_cid10 LIMIT 20""",
                (f"%{termo}%", f"%{termo}%")
            )
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("CID10", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("CID10", exc)
        return jsonify(linhas)

    LIMITE_CIDS_PERMITIDOS = 50

    @app.route("/api/cid10/permitidos", methods=["GET"])
    @login_required
    def api_cids_permitidos_procedimento():
        """CIDs do CID10 do sistema hospitalar permitidos pelo procedimento
        (rl_procedimento_cid da SIGTAP, na competencia AAAAMM), filtrados
        por codigo ou descricao (q, opcional): a lista do CID da AIH ao
        editar. "I21" na SIGTAP traz I21 e as subcategorias I21.x.
        restrito=False quando nao ha lista (sem procedimento, procedimento
        sem CID na SIGTAP ou SIGTAP indisponivel): a tela usa a busca geral."""
        codigo = re.sub(r"\D", "", request.args.get("procedimento") or "")
        competencia = re.sub(r"\D", "", request.args.get("competencia") or "")[:6] or None
        termo = v.termo_busca(request.args.get("q")) or ""
        if len(codigo) != 10:
            return jsonify({"restrito": False, "itens": [], "motivo": "sem_procedimento"})
        try:
            permitidos = sigtap.cids_permitidos([(codigo, competencia)]).get((codigo, competencia))
        except (db.BancoIndisponivel, sigtap.SigtapIndisponivel, psycopg2.Error):
            return jsonify({"restrito": False, "itens": [], "motivo": "sigtap_indisponivel"})
        if not permitidos:
            return jsonify({"restrito": False, "itens": [], "motivo": "sem_lista"})
        norm = "upper(regexp_replace(cod_cid10, '[^0-9A-Za-z]', '', 'g'))"
        termo_norm = re.sub(r"[^0-9A-Z]", "", termo.upper())
        try:
            linhas = db.query_integra(
                f"""SELECT isn_cid10, cod_cid10, dsc_cid10 FROM t_cid10
                    WHERE {norm} LIKE ANY(%s)
                      AND (%s = '' OR cod_cid10 ILIKE %s OR dsc_cid10 ILIKE %s
                           OR (%s <> '' AND {norm} LIKE %s))
                    ORDER BY cod_cid10 LIMIT %s""",
                (sorted(f"{p}%" for p in permitidos), termo, f"%{termo}%", f"%{termo}%",
                 termo_norm, f"{termo_norm}%", LIMITE_CIDS_PERMITIDOS + 1))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("CID10", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("CID10", exc)
        return jsonify({"restrito": True, "itens": linhas[:LIMITE_CIDS_PERMITIDOS],
                        "mais": len(linhas) > LIMITE_CIDS_PERMITIDOS, "total_permitidos": len(permitidos)})

    @app.route("/api/prontuarios/<int:prontuario_id>/cid/<tipo>", methods=["PUT"])
    @login_required
    def api_editar_cid_prontuario(prontuario_id, tipo):
        tipo = v.escolha(tipo, "tipo", [chave for chave, _ in TIPOS_CID], obrigatorio=True)
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        data = v.corpo_json()
        isn_cid10 = v.inteiro(data.get("isn_cid10"), "isn_cid10", obrigatorio=True)

        db.execute(
            """INSERT INTO prontuario_cid (prontuario_id, tipo, isn_cid10)
               VALUES (%s,%s,%s)
               ON CONFLICT (prontuario_id, tipo) DO UPDATE SET
                   isn_cid10 = EXCLUDED.isn_cid10, atualizado_em = NOW()""",
            (prontuario_id, tipo, isn_cid10)
        )
        cid = mapa_cid10([isn_cid10]).get(isn_cid10)
        if not cid:
            return jsonify({"erro": "CID10 nao encontrado no sistema hospitalar"}), 404
        return jsonify({"tipo": tipo, **cid})

    def _validar_aih(prontuario, data, aih_id=None):
        """(numero, data_internacao, data_alta) da AIH ou (None, resposta de
        erro). Numero obrigatorio (so numeros, ate 13) e unico no prontuario;
        internacao obrigatoria; alta opcional (sem alta = ate a alta do
        prontuario); as duas datas dentro do periodo de internacao do
        paciente (limites_internacao_prontuario); periodos de AIHs do mesmo
        prontuario nao podem se sobrepor (so encostar: uma termina no dia em
        que a outra comeca)."""
        prontuario_id = prontuario["id"]
        numero = v.texto(data.get("numero"), "numero da AIH", 13, obrigatorio=True)
        if not re.fullmatch(r"[0-9]+", numero):
            return None, (jsonify({"erro": "o numero da AIH deve ter somente numeros"}), 400)
        internacao = v.data_iso(data.get("data_internacao"), "data da internacao", obrigatorio=True)
        alta = v.data_iso(data.get("data_alta"), "data de alta")
        if alta and alta < internacao:
            return None, (jsonify({"erro": "a data de alta nao pode ser anterior a data da internacao"}), 400)
        inicio_pac, fim_pac = limites_internacao_prontuario(prontuario)
        for valor in (internacao, alta):
            if valor and ((inicio_pac and valor < inicio_pac) or (fim_pac and valor > fim_pac)):
                return None, (jsonify({"erro": "as datas da AIH devem estar entre a internacao "
                                               f"({data_br(inicio_pac) if inicio_pac else '-'}) e a alta "
                                               f"({data_br(fim_pac) if fim_pac else '-'}) do paciente"}), 400)
        fim_novo = alta or date.max
        propria = {}
        for outra in listar_aihs_prontuario(prontuario_id):
            if outra["id"] == aih_id:
                propria = outra
                continue
            if outra["numero"] == numero:
                return None, (jsonify({"erro": "ja existe uma AIH com este numero no prontuario"}), 409)
            if internacao < (outra["data_alta"] or date.max) and outra["data_internacao"] < fim_novo:
                return None, (jsonify({"erro": "o periodo se sobrepoe ao da AIH " + outra["numero"]}), 409)
        # Procedimentos solicitado/realizado (opcionais): conferidos na SIGTAP
        # da competencia da internacao da AIH; grava codigo e nome. Campo
        # ausente no pedido (tela antiga) mantem o que ja estava gravado.
        procedimentos = []
        for campo, rotulo in (("procedimento_solicitado", "solicitado"), ("procedimento_realizado", "realizado")):
            if campo not in data:
                coluna = "proc_" + rotulo
                procedimentos += [propria.get(f"{coluna}_codigo"), propria.get(f"{coluna}_nome")]
                continue
            codigo = re.sub(r"\D", "", str(data.get(campo) or ""))
            if not codigo:
                procedimentos += [None, None]
                continue
            if len(codigo) != 10:
                return None, (jsonify({"erro": f"procedimento {rotulo}: informe o codigo SIGTAP (10 digitos)"}), 400)
            resposta = _resposta_sigtap(
                lambda c=codigo: sigtap.procedimento(c, internacao.strftime("%Y%m")) or {})
            if isinstance(resposta, tuple):
                return None, resposta
            proc = resposta.get_json()
            if not proc:
                return None, (jsonify({"erro": f"procedimento {rotulo} nao encontrado na tabela SIGTAP"}), 404)
            procedimentos += [proc["codigo"], (proc["nome"] or "")[:255]]
        # Especialidade, Carater de Atendimento e Motivo da Saida (opcionais):
        # item de Cadastros > AIH do tipo certo e ativo (o que ja estava na
        # AIH vale mesmo desativado). Campo ausente mantem o gravado.
        itens = []
        for tipo, rotulo in TIPOS_CADASTRO_AIH:
            campo = f"{tipo}_id"
            if campo not in data:
                itens.append(propria.get(campo))
                continue
            item_id = v.inteiro(data.get(campo), rotulo, minimo=1)
            if item_id is not None:
                item = db.query("SELECT tipo, ativo FROM aih_cadastro_itens WHERE id = %s", (item_id,), fetchone=True)
                if not item or item["tipo"] != tipo or not (item["ativo"] or item_id == propria.get(campo)):
                    return None, (jsonify({"erro": f"{rotulo}: escolha um item da lista (Cadastros > AIH)"}), 400)
            itens.append(item_id)
        # CID principal (opcional): isn_cid10 do CID10 do sistema hospitalar;
        # vazio = o CID principal da internacao; ausente mantem o gravado.
        if "cid_principal_isn" in data:
            cid_isn = v.inteiro(data.get("cid_principal_isn"), "CID principal", minimo=1)
            if cid_isn is not None and cid_isn != propria.get("cid_principal_isn") and not mapa_cid10([cid_isn]):
                return None, (jsonify({"erro": "CID principal nao encontrado no CID10 do sistema hospitalar"}), 400)
        else:
            cid_isn = propria.get("cid_principal_isn")
        return (numero, internacao, alta, *procedimentos, *itens, cid_isn), None

    @app.route("/api/prontuarios/<int:prontuario_id>/aihs", methods=["POST"])
    @login_required
    def api_incluir_aih_prontuario(prontuario_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        dados, erro = _validar_aih(atual, v.corpo_json())
        if erro:
            return erro
        novo = db.execute(
            """INSERT INTO prontuario_aihs (prontuario_id, numero, data_internacao, data_alta,
                                           proc_solicitado_codigo, proc_solicitado_nome,
                                           proc_realizado_codigo, proc_realizado_nome,
                                           especialidade_id, carater_atendimento_id, motivo_saida_id,
                                           cid_principal_isn)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, numero, data_internacao, data_alta""",
            (prontuario_id, *dados))
        return jsonify(novo), 201

    @app.route("/api/prontuarios/<int:prontuario_id>/aihs/<int:aih_id>", methods=["PUT"])
    @login_required
    def api_editar_aih_prontuario(prontuario_id, aih_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        dados, erro = _validar_aih(atual, v.corpo_json(), aih_id)
        if erro:
            return erro
        atualizado = db.execute(
            """UPDATE prontuario_aihs SET numero = %s, data_internacao = %s, data_alta = %s,
                      proc_solicitado_codigo = %s, proc_solicitado_nome = %s,
                      proc_realizado_codigo = %s, proc_realizado_nome = %s,
                      especialidade_id = %s, carater_atendimento_id = %s, motivo_saida_id = %s,
                      cid_principal_isn = %s,
                      atualizado_em = NOW()
               WHERE id = %s AND prontuario_id = %s
               RETURNING id, numero, data_internacao, data_alta""",
            (*dados, aih_id, prontuario_id))
        if not atualizado:
            return jsonify({"erro": "AIH nao encontrada"}), 404
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/aihs/<int:aih_id>", methods=["DELETE"])
    @login_required
    def api_excluir_aih_prontuario(prontuario_id, aih_id):
        """Exclui a AIH e os ajustes salvos na analise para ela (os itens da
        internacao passam para a AIH do periodo deles, ou ficam fora)."""
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if not db.query("SELECT 1 FROM prontuario_aihs WHERE id = %s AND prontuario_id = %s",
                        (aih_id, prontuario_id), fetchone=True):
            return jsonify({"erro": "AIH nao encontrada"}), 404
        chave = f"AIH{aih_id}"
        for tabela in ("prontuario_competencia_dias_tipo", "prontuario_competencia_exame_quantidade",
                       "prontuario_competencia_prescricao_quantidade", "prontuario_competencia_evolucao_quantidade",
                       "prontuario_competencia_faturamento", "prontuario_competencia_item_quantidade"):
            # A AIH e os meses dela (quebra por competencia: "AIH<id>@AAAA-MM").
            db.execute(psql.SQL("DELETE FROM {} WHERE prontuario_id = %s AND (competencia = %s OR competencia LIKE %s)").format(
                psql.Identifier(tabela)), (prontuario_id, chave, chave + SEPARADOR_MES + "%"))
        db.execute("DELETE FROM prontuario_aihs WHERE id = %s AND prontuario_id = %s", (aih_id, prontuario_id))
        return jsonify({"ok": True})

    @app.route("/api/medicos/buscar", methods=["GET"])
    @login_required
    def api_buscar_medicos_crm():
        """Busca de medicos (somente CRM) para os Responsaveis do prontuario."""
        termo = v.termo_busca(request.args.get("q"))
        if not termo or len(termo) < 2:
            return jsonify([])
        try:
            return jsonify(buscar_profissionais(termo, SQL_MEDICOS_CRM))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Médicos", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Médicos", exc)

    @app.route("/api/profissionais/buscar", methods=["GET"])
    @login_required
    def api_buscar_profissionais():
        """Busca de profissionais (qualquer conselho) para Incluir
        Procedimento: uma linha por CBO, so quem tem CNS e CBO. Com
        ?procedimento=<codigo SIGTAP>&data=<AAAA-MM-DD>, so os CBOs
        compativeis com o procedimento na competencia da data (SIGTAP,
        rl_procedimento_ocupacao; sem CBO na relacao = sem restricao)."""
        termo = v.termo_busca(request.args.get("q"))
        if not termo or len(termo) < 2:
            return jsonify([])
        cbos_aceitos = None
        codigo = re.sub(r"\D", "", request.args.get("procedimento") or "")
        if codigo:
            competencia = re.sub(r"\D", "", request.args.get("data") or "")[:6] or None
            resposta = _resposta_sigtap(lambda: sorted(sigtap.cbos_permitidos(codigo, competencia) or []))
            if isinstance(resposta, tuple):
                return resposta
            cbos_aceitos = set(resposta.get_json()) or None
        try:
            return jsonify(buscar_profissionais(termo, por_cbo=True, exigir_cns_cbo=True,
                                                cbos_aceitos=cbos_aceitos))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Profissionais", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Profissionais", exc)

    @app.route("/api/prontuarios/<int:prontuario_id>/responsaveis", methods=["PUT"])
    @login_required
    def api_editar_responsaveis_prontuario(prontuario_id):
        """Grava os medicos enviados ({tipo: isn_profissional}); vazio remove."""
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        data = v.corpo_json()
        enviados = {tipo: v.inteiro(data.get(tipo), rotulo, minimo=1)
                    for tipo, rotulo in TIPOS_RESPONSAVEL if tipo in data}
        # O que a tela mostra (com os padroes); padrao enviado de volta passa a ser gravado.
        atuais = {r["tipo"]: r for r in listar_responsaveis_prontuario(prontuario_id)}
        mudou = {tipo: isn for tipo, isn in enviados.items()
                 if isn != atuais[tipo]["isn_profissional"] or atuais[tipo]["padrao"]}
        isns = sorted({isn for isn in mudou.values() if isn})
        medicos = {}
        if isns:
            try:
                medicos = {int(r["isn_profissional"]): r for r in db.query_integra(
                    SQL_MEDICOS_CRM + " AND p.isn_usuario = ANY(%s)", (isns,))}
            except ERROS_TABELA_OPCIONAL as exc:
                return resposta_tabela_indisponivel("Médicos", exc)
            except ERROS_INTEGRA_LENTO as exc:
                return resposta_consulta_lenta("Médicos", exc)
        # Confere todos antes de gravar qualquer um.
        if any(isn not in medicos for isn in isns):
            return jsonify({"erro": "medico nao encontrado com CRM no sistema hospitalar"}), 400
        for tipo, isn in mudou.items():
            if not isn:
                # Linha sem medico: apagado de proposito (o padrao nao volta).
                db.execute(
                    """INSERT INTO prontuario_responsaveis (prontuario_id, tipo) VALUES (%s,%s)
                       ON CONFLICT (prontuario_id, tipo) DO UPDATE SET
                           isn_profissional = NULL, nome = NULL, conselho = NULL,
                           numero_conselho = NULL, atualizado_em = NOW()""", (prontuario_id, tipo))
                continue
            medico = medicos[isn]
            db.execute(
                """INSERT INTO prontuario_responsaveis
                       (prontuario_id, tipo, isn_profissional, nome, conselho, numero_conselho)
                   VALUES (%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (prontuario_id, tipo) DO UPDATE SET
                       isn_profissional = EXCLUDED.isn_profissional, nome = EXCLUDED.nome,
                       conselho = EXCLUDED.conselho, numero_conselho = EXCLUDED.numero_conselho,
                       atualizado_em = NOW()""",
                (prontuario_id, tipo, isn, medico["nome"], medico["conselho"], medico["numero_conselho"])
            )
        return jsonify(listar_responsaveis_prontuario(prontuario_id))

    @app.route("/api/prontuarios/<int:prontuario_id>/registrar-analise-auditoria", methods=["POST"])
    @login_required
    def api_registrar_analise_auditoria(prontuario_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if perfil_marcou_permissao("visualizar_todos"):
            # So visualiza: nao passa a ser o responsavel pela auditoria.
            return jsonify({"ok": True, "responsavel_alterado": False})
        db.execute(
            "UPDATE prontuarios SET auditoria_analisado_em = NOW(), auditoria_analisado_usuario_id = %s WHERE id = %s",
            (session["usuario_id"], prontuario_id)
        )
        return jsonify({"ok": True})

    @app.route("/api/prontuarios/<int:prontuario_id>/registrar-analise-conferencia-nota", methods=["POST"])
    @login_required
    def api_registrar_analise_conferencia_nota(prontuario_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] != "conferencia_nota":
            return jsonify({"erro": "prontuario nao esta em conferencia de nota"}), 400
        if perfil_marcou_permissao("visualizar_todos"):
            # So visualiza: nao passa a ser o responsavel pela conferencia.
            return jsonify({"ok": True, "responsavel_alterado": False})
        db.execute(
            """UPDATE prontuarios SET conferencia_nota_analisado_em = NOW(),
                   conferencia_nota_analisado_usuario_id = %s
               WHERE id = %s""",
            (session["usuario_id"], prontuario_id)
        )
        return jsonify({"ok": True})

    @app.route("/api/prontuarios/<int:prontuario_id>/confirmar-recebimento-unidade", methods=["POST"])
    @login_required
    def api_confirmar_recebimento_unidade(prontuario_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] != "unidade":
            return jsonify({"erro": "prontuario nao esta aguardando recebimento na unidade"}), 400
        if atual["recebido_unidade_em"]:
            return jsonify({"erro": "entrega deste prontuario ja foi confirmada"}), 409

        db.execute(
            "UPDATE prontuarios SET recebido_unidade_em = NOW() WHERE id = %s",
            (prontuario_id,)
        )
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/confirmar-recebimento-nac", methods=["POST"])
    @login_required
    def api_confirmar_recebimento_nac(prontuario_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] != "nac":
            return jsonify({"erro": "prontuario nao esta aguardando recebimento no NAC"}), 400
        if atual["recebido_nac_em"]:
            return jsonify({"erro": "entrega deste prontuario ja foi confirmada"}), 409

        db.execute(
            "UPDATE prontuarios SET recebido_nac_em = NOW() WHERE id = %s",
            (prontuario_id,)
        )
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/prescricoes", methods=["GET"])
    @login_required
    def api_prescricoes_prontuario(prontuario_id):
        """Prescricoes da internacao do prontuario, para preencher o registro
        de pendencia (ver listar_prescricoes_internacao)."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        isn_internacao = isn_internacao_do_prontuario(atual)
        try:
            return jsonify(listar_prescricoes_internacao(isn_internacao))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Prescricoes", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Prescricoes", exc)

    @app.route("/api/prontuarios/<int:prontuario_id>/evolucoes", methods=["GET"])
    @login_required
    def api_evolucoes_prontuario(prontuario_id):
        """Evolucoes CONCLUIDAS (dat_conclusao preenchida) da internacao do
        prontuario, para preencher o registro de pendencia (ver
        listar_evolucoes_internacao)."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        isn_internacao = isn_internacao_do_prontuario(atual)
        try:
            return jsonify(listar_evolucoes_internacao(isn_internacao, somente_concluidas=True))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Evolucoes", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Evolucoes", exc)

    @app.route("/api/prontuarios/<int:prontuario_id>/evolucoes/<int:isn_evolucao>/texto", methods=["GET"])
    @login_required
    def api_texto_evolucao(prontuario_id, isn_evolucao):
        """Texto de uma evolucao, buscado so quando o usuario abre a evolucao
        na secao Evolucoes da analise (SOP e Contas Medicas)."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        isn_internacao = isn_internacao_do_prontuario(atual)
        try:
            texto = texto_evolucao(isn_internacao, isn_evolucao)
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Evolucao", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Evolucao", exc)
        if texto is None:
            return jsonify({"erro": "Evolução não encontrada nesta internação."}), 404
        return jsonify({"texto": texto})

    @app.route("/api/prontuarios/<int:prontuario_id>/exames-pendencia", methods=["GET"])
    @login_required
    def api_exames_pendencia_prontuario(prontuario_id):
        """Exames da internacao do prontuario, para preencher o registro
        de pendencia (ver listar_exames_pendencia_internacao)."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        isn_internacao = isn_internacao_do_prontuario(atual)
        try:
            return jsonify(listar_exames_pendencia_internacao(isn_internacao))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Exames", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Exames", exc)

    @app.route("/api/prontuarios/<int:prontuario_id>/confirmar-recebimento-sop", methods=["POST"])
    @login_required
    def api_confirmar_recebimento_sop(prontuario_id):
        """SOP confirma que recebeu um prontuario devolvido pela Unidade ou por
        Contas Medicas; a partir dai ele volta a lista "Prontuarios no SOP"."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if atual["status_atual"] != "sop" or not atual.get("aguardando_recebimento_sop"):
            return jsonify({"erro": "prontuario nao esta aguardando recebimento no SOP"}), 409
        db.execute(
            """UPDATE prontuarios SET aguardando_recebimento_sop = FALSE, recebido_sop_em = NOW(),
                   recebido_sop_usuario_id = %s
               WHERE id = %s""",
            (session["usuario_id"], prontuario_id)
        )
        atualizado = db.query("SELECT * FROM prontuarios WHERE id = %s", (prontuario_id,), fetchone=True)
        return jsonify(atualizado)

    @app.route("/api/prontuarios/<int:prontuario_id>/historico", methods=["GET"])
    @login_required
    def api_historico_prontuario(prontuario_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        rows = db.query(
            """SELECT m.*, u.nome AS usuario_nome
               FROM movimentacoes m
               LEFT JOIN usuarios u ON u.id = m.usuario_id
               WHERE m.prontuario_id = %s
               ORDER BY m.data_movimentacao DESC""",
            (prontuario_id,)
        )
        return jsonify(rows)

    # -----------------------------------------------------------
    # API - ALTAS (integracao com o sistema hospitalar ISIVITA)
    # -----------------------------------------------------------
    @app.route("/api/altas", methods=["GET"])
    @login_required
    def api_listar_altas():
        POR_PAGINA = 10
        try:
            pagina = max(1, int(request.args.get("pagina", 1)))
        except ValueError:
            pagina = 1
        prazo = v.escolha(request.args.get("prazo"), "prazo", ("30", "60", "80", "90", "90+"))
        nome = v.texto(request.args.get("nome"), "nome", 100)
        numero = v.texto(request.args.get("numero"), "numero do prontuario", 30)
        data_inicio = v.data_iso(request.args.get("data_inicio"), "data inicial")
        data_fim = v.data_iso(request.args.get("data_fim"), "data final")

        try:
            pendentes = listar_altas_pendentes()
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Altas", exc)
        if prazo:
            pendentes = [a for a in pendentes if dentro_do_filtro_prazo(a["dias_desde_alta"], prazo)]
        pendentes = filtrar_altas_por_busca(pendentes, nome, numero, data_inicio, data_fim)
        ordem = v.escolha(request.args.get("ordem"), "ordem", CAMPOS_ORDEM_ALTAS)
        if ordem:
            direcao = v.escolha(request.args.get("direcao"), "direcao", ("asc", "desc")) or "asc"
            pendentes = ordenar_altas(pendentes, ordem, direcao == "desc")
        total = len(pendentes)

        # Para exportar o relatorio (PDF/Excel), devolve todos os itens
        # filtrados de uma vez, sem paginar.
        if request.args.get("exportar"):
            return jsonify({"itens": anexar_situacao_alta(pendentes, "dat_alta"), "total": total})

        total_paginas = max(1, (total + POR_PAGINA - 1) // POR_PAGINA)
        pagina = min(pagina, total_paginas)
        inicio = (pagina - 1) * POR_PAGINA
        itens = anexar_situacao_alta(pendentes[inicio:inicio + POR_PAGINA], "dat_alta")

        return jsonify({
            "itens": itens,
            "total": total,
            "pagina": pagina,
            "total_paginas": total_paginas,
        })

    @app.route("/api/altas/<int:isn_internacao_leito>/registrar", methods=["POST"])
    @login_required
    def api_registrar_alta(isn_internacao_leito):
        ja_existe = db.query(
            "SELECT id FROM prontuarios WHERE integra_isn_internacao_leito = %s",
            (isn_internacao_leito,), fetchone=True
        )
        if ja_existe:
            return jsonify({"erro": "esta alta ja foi registrada no fluxo"}), 409

        alta = db.query_integra(
            """SELECT il.isn_internacao, il.isn_internacao_leito, il.isn_clinica, il.dat_internacao,
                      il.dat_alta, d.dsc_destino, ma.dsc_motivo_alta,
                      c.dsc_clinica AS unidade_nome,
                      p.num_prontuario, p.dsc_nome AS paciente_nome
               FROM t_internacao_leito il
               JOIN t_internacao i ON i.isn_internacao = il.isn_internacao
               JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
               LEFT JOIN t_clinica c ON c.isn_clinica = il.isn_clinica
               LEFT JOIN t_destino d ON d.isn_destino = il.isn_destino
               LEFT JOIN (
                   SELECT DISTINCT ON (isn_internacao) isn_internacao, cod_tipo_alta
                   FROM t_internacao_alta
                   ORDER BY isn_internacao, dat_cadastro DESC
               ) ia ON ia.isn_internacao = i.isn_internacao
               LEFT JOIN t_motivo_alta ma ON ma.isn_motivo_alta = ia.cod_tipo_alta
               WHERE il.isn_internacao_leito = %s AND i.isn_tipo_atendimento = 1""",
            (isn_internacao_leito,), fetchone=True
        )
        if not alta:
            return jsonify({"erro": "alta nao encontrada no sistema hospitalar"}), 404
        if alta["isn_clinica"] is None or int(alta["isn_clinica"]) not in UNIDADES_PERMITIDAS:
            return jsonify({"erro": "altas desta clinica nao podem ser registradas pelo SOP"}), 403

        # dat_internacao/dat_alta devem refletir a internacao inteira (pode
        # ter mais de um leito/clinica), nao so o leito desta alta.
        periodo = db.query_integra(
            """SELECT MIN(dat_internacao) AS dat_internacao, MAX(dat_alta) AS dat_alta
               FROM t_internacao_leito WHERE isn_internacao = %s""",
            (alta["isn_internacao"],), fetchone=True
        )
        if periodo:
            alta["dat_internacao"] = periodo["dat_internacao"]
            alta["dat_alta"] = periodo["dat_alta"]

        numero_prontuario = (alta["num_prontuario"] or "").strip()
        if not numero_prontuario:
            return jsonify({"erro": "esta alta nao possui numero de prontuario no sistema hospitalar"}), 400
        if not prontuario_da_unidade_do_usuario({"unidade_id": int(alta["isn_clinica"])}):
            return jsonify({"erro": "sem permissao para registrar altas desta unidade"}), 403

        data = v.corpo_json()
        prioridade = v.escolha(data.get("prioridade"), "prioridade", PRIORIDADES, padrao="normal")
        localizacao = v.texto(data.get("localizacao_fisica"), "localizacao fisica", 120)

        try:
            novo = db.execute(
                """INSERT INTO prontuarios
                    (numero_prontuario, paciente_nome, unidade_id, data_internacao,
                     data_alta, prioridade, localizacao_fisica, status_atual,
                     integra_isn_internacao_leito, integra_isn_internacao, destino)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'sop',%s,%s,%s)
                   RETURNING *""",
                (
                    numero_prontuario, alta["paciente_nome"],
                    int(alta["isn_clinica"]) if alta["isn_clinica"] is not None else None,
                    alta["dat_internacao"], alta["dat_alta"],
                    prioridade, localizacao,
                    isn_internacao_leito, alta["isn_internacao"], alta["dsc_destino"],
                )
            )
            db.execute(
                """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
                   VALUES (%s, 'cadastro', 'sop', %s, %s)""",
                (novo["id"], session["usuario_id"],
                 f"Alta hospitalar importada do IntegraSH ({alta['dsc_destino'] or 'destino nao informado'})")
            )
            return jsonify(novo), 201
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            # So a internacao (integra_isn_internacao_leito) e unica: o mesmo numero de
            # prontuario pode repetir em outros atendimentos do paciente.
            return jsonify({"erro": "esta internacao ja foi registrada no fluxo"}), 409

    @app.route("/api/internacoes/buscar", methods=["GET"])
    @login_required
    def api_buscar_internacoes_prontuario():
        numero = v.texto(request.args.get("numero"), "numero do prontuario", 30)
        if not numero:
            return jsonify({"erro": "informe o numero do prontuario"}), 400

        internacoes = db.query_integra(
            """SELECT i.isn_internacao, p.num_prontuario, p.dsc_nome AS paciente_nome,
                      MIN(il.dat_internacao) AS dat_internacao, MAX(il.dat_alta) AS dat_alta,
                      (ARRAY_AGG(il.isn_internacao_leito ORDER BY il.isn_internacao_leito DESC))[1]
                          AS isn_internacao_leito,
                      (ARRAY_AGG(d.dsc_destino ORDER BY il.isn_internacao_leito DESC))[1]
                          AS dsc_destino,
                      ma.dsc_motivo_alta
               FROM t_internacao i
               JOIN t_paciente p ON p.isn_paciente = i.isn_paciente
               JOIN t_internacao_leito il ON il.isn_internacao = i.isn_internacao
               LEFT JOIN t_destino d ON d.isn_destino = il.isn_destino
               LEFT JOIN (
                   SELECT DISTINCT ON (isn_internacao) isn_internacao, cod_tipo_alta
                   FROM t_internacao_alta
                   ORDER BY isn_internacao, dat_cadastro DESC
               ) ia ON ia.isn_internacao = i.isn_internacao
               LEFT JOIN t_motivo_alta ma ON ma.isn_motivo_alta = ia.cod_tipo_alta
               WHERE p.num_prontuario = %s AND i.isn_tipo_atendimento = 1
               GROUP BY i.isn_internacao, p.num_prontuario, p.dsc_nome, ma.dsc_motivo_alta
               ORDER BY dat_internacao DESC""",
            (numero,)
        )
        if not internacoes:
            return jsonify([])

        isn_leitos = [int(i["isn_internacao_leito"]) for i in internacoes]
        registrados = db.query(
            "SELECT integra_isn_internacao_leito, status_atual FROM prontuarios WHERE integra_isn_internacao_leito = ANY(%s)",
            (isn_leitos,)
        )
        mapa_registrados = {r["integra_isn_internacao_leito"]: r["status_atual"] for r in registrados}

        for i in internacoes:
            leito = int(i["isn_internacao_leito"])
            i["status_atual"] = mapa_registrados.get(leito)
        anexar_situacao_alta(internacoes, "dat_alta")

        return jsonify(internacoes)

    @app.route("/api/internacoes/<int:isn_internacao_leito>/registrar", methods=["POST"])
    @login_required
    def api_registrar_internacao(isn_internacao_leito):
        internacao, numero_prontuario, unidade_internacao, erro = buscar_internacao_para_registro(isn_internacao_leito)
        if erro:
            return erro

        data = v.corpo_json()
        prioridade = v.escolha(data.get("prioridade"), "prioridade", PRIORIDADES, padrao="normal")
        localizacao = v.texto(data.get("localizacao_fisica"), "localizacao fisica", 120)

        try:
            novo = db.execute(
                """INSERT INTO prontuarios
                    (numero_prontuario, paciente_nome, unidade_id, data_internacao,
                     data_alta, prioridade, localizacao_fisica, status_atual,
                     integra_isn_internacao_leito, integra_isn_internacao, destino)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'sop',%s,%s,%s)
                   RETURNING *""",
                (
                    numero_prontuario, internacao["paciente_nome"],
                    unidade_internacao,
                    internacao["dat_internacao"], internacao["dat_alta"],
                    prioridade, localizacao,
                    isn_internacao_leito, internacao["isn_internacao"], internacao["dsc_destino"],
                )
            )
            db.execute(
                """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
                   VALUES (%s, 'cadastro', 'sop', %s, 'Registrado manualmente via busca por numero de prontuario')""",
                (novo["id"], session["usuario_id"])
            )
            return jsonify(novo), 201
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            # So a internacao (integra_isn_internacao_leito) e unica: o mesmo numero de
            # prontuario pode repetir em outros atendimentos do paciente.
            return jsonify({"erro": "esta internacao ja foi registrada no fluxo"}), 409

    @app.route("/api/internacoes/<int:isn_internacao_leito>/registrar-contas-medicas", methods=["POST"])
    @login_required
    def api_registrar_internacao_contas_medicas(isn_internacao_leito):
        internacao, numero_prontuario, unidade_internacao, erro = buscar_internacao_para_registro(isn_internacao_leito)
        if erro:
            return erro

        data = v.corpo_json()
        prioridade = v.escolha(data.get("prioridade"), "prioridade", PRIORIDADES, padrao="normal")
        localizacao = v.texto(data.get("localizacao_fisica"), "localizacao fisica", 120)

        try:
            novo = db.execute(
                """INSERT INTO prontuarios
                    (numero_prontuario, paciente_nome, unidade_id, data_internacao,
                     data_alta, prioridade, localizacao_fisica, status_atual,
                     integra_isn_internacao_leito, integra_isn_internacao, destino,
                     recebido_contas_medicas_em, recebido_contas_medicas_usuario_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,'contas_medicas',%s,%s,%s,NOW(),%s)
                   RETURNING *""",
                (
                    numero_prontuario, internacao["paciente_nome"],
                    unidade_internacao,
                    internacao["dat_internacao"], internacao["dat_alta"],
                    prioridade, localizacao,
                    isn_internacao_leito, internacao["isn_internacao"], internacao["dsc_destino"], session["usuario_id"],
                )
            )
            db.execute(
                """INSERT INTO movimentacoes (prontuario_id, origem, destino, usuario_id, observacao)
                   VALUES (%s, 'cadastro', 'contas_medicas', %s,
                           'Registrado manualmente em Contas Medicas via busca por numero de prontuario')""",
                (novo["id"], session["usuario_id"])
            )
            return jsonify(novo), 201
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            # So a internacao (integra_isn_internacao_leito) e unica: o mesmo numero de
            # prontuario pode repetir em outros atendimentos do paciente.
            return jsonify({"erro": "esta internacao ja foi registrada no fluxo"}), 409

    # -----------------------------------------------------------
    # API - PENDENCIAS
    # -----------------------------------------------------------
    @app.route("/api/pendencias", methods=["GET"])
    @login_required
    def api_listar_pendencias():
        status = v.escolha(request.args.get("status"), "status", STATUS_PENDENCIA)
        prontuario_id = v.inteiro(request.args.get("prontuario_id"), "prontuario_id", minimo=1)
        minha_unidade = request.args.get("minha_unidade")
        sql = """
            SELECT pe.*, p.numero_prontuario, p.paciente_nome,
                   tp.descricao AS tipo_descricao, tp.criticidade,
                   ur.nome AS usuario_resolucao_nome
            FROM pendencias pe
            JOIN prontuarios p ON p.id = pe.prontuario_id
            LEFT JOIN tipos_pendencia tp ON tp.id = pe.tipo_pendencia_id
            LEFT JOIN usuarios ur ON ur.id = pe.usuario_resolucao_id
            WHERE 1=1
        """
        params = []
        if status:
            sql += " AND pe.status = %s"
            params.append(status)
        if prontuario_id:
            sql += " AND pe.prontuario_id = %s"
            params.append(prontuario_id)
        if minha_unidade:
            # Pendencias cuja "Unidade da Ocorrencia" e uma das unidades do usuario
            # logado, independente de onde o prontuario esteja agora no fluxo.
            sql += " AND pe.unidade_id = ANY(%s)"
            params.append(session.get("unidade_ids") or [])
        elif session.get("perfil") != "admin" and session.get("unidade_ids"):
            sql += " AND p.unidade_id = ANY(%s)"
            params.append(session.get("unidade_ids"))
        sql += " ORDER BY pe.data_abertura DESC LIMIT 300"
        rows = db.query(sql, params)
        anexar_unidade_nome(rows)

        agora = agora_local()
        for row in rows:
            if row["status"] == "confirmada":
                row["horas_uteis_desde_abertura"] = None
            else:
                row["horas_uteis_desde_abertura"] = round(horas_uteis_decorridas(row["data_abertura"], agora), 2)

        return jsonify(rows)

    @app.route("/api/pendencias", methods=["POST"])
    @login_required
    def api_criar_pendencia():
        data = v.corpo_json()
        prontuario_id = v.inteiro(data.get("prontuario_id"), "prontuario_id", minimo=1)
        descricao = v.texto(data.get("descricao"), "descricao", 2000, multilinha=True)
        tipo_pendencia_id = v.inteiro(data.get("tipo_pendencia_id"), "tipo de pendencia", minimo=1)
        profissional = v.texto(data.get("profissional"), "profissional", 150)
        data_ocorrencia = v.data_iso(data.get("data_ocorrencia"), "data da ocorrencia")
        unidade_id = v.inteiro(data.get("unidade_id"), "unidade") or None

        if not prontuario_id or not descricao:
            return jsonify({"erro": "prontuario_id e descricao sao obrigatorios"}), 400
        if not unidade_id or not data_ocorrencia:
            return jsonify({"erro": "unidade_id e data_ocorrencia sao obrigatorios"}), 400
        if tipo_pendencia_id and not db.query(
            "SELECT 1 FROM tipos_pendencia WHERE id = %s AND ativo = TRUE", (tipo_pendencia_id,), fetchone=True
        ):
            return jsonify({"erro": "tipo de pendencia invalido"}), 400
        # Profissional e opcional; se informado, tem que existir no sistema hospitalar.
        if profissional:
            try:
                existe = db.query_integra(
                    "SELECT 1 FROM t_profissional WHERE TRIM(dsc_usuario) = %s LIMIT 1",
                    (profissional,), fetchone=True)
            except ERROS_TABELA_OPCIONAL as exc:
                return resposta_tabela_indisponivel("Validacao do profissional", exc)
            if not existe:
                return jsonify({"erro": "profissional nao encontrado no sistema hospitalar"}), 400

        prontuario_row, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro

        erro_historico = validar_pendencia_contra_historico(
            prontuario_row, unidade_id, data_ocorrencia.isoformat())
        if erro_historico:
            return jsonify({"erro": erro_historico}), 400

        nova = db.execute(
            """INSERT INTO pendencias
                (prontuario_id, tipo_pendencia_id, descricao, profissional, data_ocorrencia, unidade_id, usuario_abertura_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (prontuario_id, tipo_pendencia_id, descricao, profissional, data_ocorrencia, unidade_id, session["usuario_id"])
        )
        return jsonify(nova), 201

    @app.route("/api/pendencias/<int:pendencia_id>/resolver", methods=["POST"])
    @login_required
    def api_resolver_pendencia(pendencia_id):
        pendencia = db.query("SELECT * FROM pendencias WHERE id = %s", (pendencia_id,), fetchone=True)
        if not pendencia:
            return jsonify({"erro": "pendencia nao encontrada"}), 404
        unidade_ids = session.get("unidade_ids") or []
        if session.get("perfil") != "admin" and unidade_ids and pendencia["unidade_id"] not in unidade_ids:
            return jsonify({"erro": "sem permissao para resolver esta pendencia"}), 403

        db.execute(
            """UPDATE pendencias
               SET status = 'resolvida', usuario_resolucao_id = %s, data_resolucao = NOW()
               WHERE id = %s""",
            (session["usuario_id"], pendencia_id)
        )
        return jsonify({"ok": True})

    @app.route("/api/pendencias/<int:pendencia_id>/confirmar", methods=["POST"])
    @login_required
    def api_confirmar_pendencia(pendencia_id):
        if session.get("perfil") == "operador":
            return jsonify({"erro": "perfil operador nao pode confirmar pendencias"}), 403

        pendencia = db.query("SELECT * FROM pendencias WHERE id = %s", (pendencia_id,), fetchone=True)
        if not pendencia:
            return jsonify({"erro": "pendencia nao encontrada"}), 404
        _, erro = obter_prontuario_autorizado(pendencia["prontuario_id"])
        if erro:
            return erro
        if pendencia["status"] != "resolvida":
            return jsonify({"erro": "pendencia precisa estar resolvida pela unidade antes de ser confirmada"}), 400

        db.execute("UPDATE pendencias SET status = 'confirmada' WHERE id = %s", (pendencia_id,))
        return jsonify({"ok": True})

    @app.route("/api/pendencias/<int:pendencia_id>/devolver", methods=["POST"])
    @login_required
    def api_devolver_pendencia(pendencia_id):
        if session.get("perfil") == "operador":
            return jsonify({"erro": "perfil operador nao pode devolver pendencias"}), 403

        pendencia = db.query("SELECT * FROM pendencias WHERE id = %s", (pendencia_id,), fetchone=True)
        if not pendencia:
            return jsonify({"erro": "pendencia nao encontrada"}), 404
        _, erro = obter_prontuario_autorizado(pendencia["prontuario_id"])
        if erro:
            return erro
        if pendencia["status"] != "resolvida":
            return jsonify({"erro": "pendencia precisa estar resolvida pela unidade para ser devolvida"}), 400

        db.execute(
            """UPDATE pendencias
               SET status = 'aberta', usuario_resolucao_id = NULL, data_resolucao = NULL
               WHERE id = %s""",
            (pendencia_id,)
        )
        return jsonify({"ok": True})

    @app.route("/api/tipos-pendencia", methods=["GET"])
    @login_required
    def api_tipos_pendencia():
        return jsonify(db.query("SELECT * FROM tipos_pendencia ORDER BY descricao"))

    @app.route("/api/tipos-pendencia", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_tipo_pendencia():
        data = v.corpo_json()
        descricao = v.texto(data.get("descricao"), "descricao", 150, obrigatorio=True)

        novo = db.execute(
            """INSERT INTO tipos_pendencia (descricao, setor_responsavel, criticidade)
               VALUES (%s,%s,%s) RETURNING *""",
            (descricao, v.texto(data.get("setor_responsavel"), "setor responsavel", 60),
             v.escolha(data.get("criticidade"), "criticidade", CRITICIDADES, padrao="media"))
        )
        return jsonify(novo), 201

    @app.route("/api/tipos-pendencia/<int:tipo_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_tipo_pendencia(tipo_id):
        data = v.corpo_json()
        atualizado = db.execute(
            """UPDATE tipos_pendencia
               SET descricao=%s, setor_responsavel=%s, criticidade=%s, ativo=%s
               WHERE id=%s RETURNING *""",
            (v.texto(data.get("descricao"), "descricao", 150, obrigatorio=True),
             v.texto(data.get("setor_responsavel"), "setor responsavel", 60),
             v.escolha(data.get("criticidade"), "criticidade", CRITICIDADES, padrao="media"),
             v.booleano(data.get("ativo"), "ativo", True), tipo_id)
        )
        if not atualizado:
            return jsonify({"erro": "tipo de pendencia nao encontrado"}), 404
        return jsonify(atualizado)

    @app.route("/api/tipos-pendencia/<int:tipo_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_excluir_tipo_pendencia(tipo_id):
        db.execute("UPDATE tipos_pendencia SET ativo = FALSE WHERE id = %s", (tipo_id,))
        return jsonify({"ok": True})

    @app.route("/api/tipos-pendencia/<int:tipo_id>/ativar", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_ativar_tipo_pendencia(tipo_id):
        db.execute("UPDATE tipos_pendencia SET ativo = TRUE WHERE id = %s", (tipo_id,))
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - UNIDADES (consulta ao vivo no sistema hospitalar)
    # -----------------------------------------------------------
    @app.route("/api/unidades", methods=["GET"])
    @login_required
    def api_listar_unidades():
        return jsonify(listar_unidades_integra())

    # -----------------------------------------------------------
    # API - UNIDADES LOCAIS (clinicas cadastradas neste sistema,
    # complementares as do sistema hospitalar - tabela 'unidades')
    # -----------------------------------------------------------
    @app.route("/api/unidades-locais", methods=["GET"])
    @login_required
    def api_listar_unidades_locais():
        return jsonify(db.query("SELECT * FROM unidades WHERE ativo = TRUE ORDER BY nome"))

    @app.route("/api/unidades-locais", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_unidade_local():
        data = v.corpo_json()
        nome = v.texto(data.get("nome"), "nome", 120, obrigatorio=True)
        tipo = v.texto(data.get("tipo"), "tipo", 60)

        ultimo = db.query(
            "SELECT MAX(codigo::integer) AS maximo FROM unidades WHERE codigo ~ '^[0-9]+$'",
            fetchone=True
        )
        proximo_codigo = str(max(ultimo["maximo"] or 2999, 2999) + 1)

        nova = db.execute(
            "INSERT INTO unidades (nome, codigo, tipo) VALUES (%s,%s,%s) RETURNING *",
            (nome, proximo_codigo, tipo)
        )
        return jsonify(nova), 201

    @app.route("/api/unidades-locais/<int:unidade_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_unidade_local(unidade_id):
        data = v.corpo_json()
        nome = v.texto(data.get("nome"), "nome", 120, obrigatorio=True)

        atualizada = db.execute(
            "UPDATE unidades SET nome=%s, tipo=%s WHERE id=%s RETURNING *",
            (nome, v.texto(data.get("tipo"), "tipo", 60), unidade_id)
        )
        if not atualizada:
            return jsonify({"erro": "unidade nao encontrada"}), 404
        return jsonify(atualizada)

    @app.route("/api/unidades-locais/<int:unidade_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_desativar_unidade_local(unidade_id):
        db.execute("UPDATE unidades SET ativo = FALSE WHERE id = %s", (unidade_id,))
        return jsonify({"ok": True})

    @app.route("/api/clinicas/<int:isn_clinica>/tipo", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_tipo_clinica(isn_clinica):
        data = v.corpo_json()
        tipo = v.texto(data.get("tipo"), "tipo", 60)
        if isn_clinica not in UNIDADES_PERMITIDAS:
            return jsonify({"erro": "clinica nao encontrada"}), 404

        atualizado = db.execute(
            """INSERT INTO clinicas_tipo (isn_clinica, tipo, atualizado_em)
               VALUES (%s, %s, NOW())
               ON CONFLICT (isn_clinica) DO UPDATE SET tipo = EXCLUDED.tipo, atualizado_em = NOW()
               RETURNING *""",
            (isn_clinica, tipo)
        )
        return jsonify(atualizado)

    # -----------------------------------------------------------
    # API - TIPOS DE DIARIA (catalogo de tipos de internacao + acompanhante,
    # usado na contagem automatica de diarias por competencia)
    # -----------------------------------------------------------
    @app.route("/api/tipos-diaria-clinica", methods=["GET"])
    @login_required
    def api_listar_tipos_diaria_clinica():
        return jsonify(db.query("SELECT * FROM tipos_diaria_clinica ORDER BY nome"))

    @app.route("/api/tipos-diaria-clinica", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_tipo_diaria_clinica():
        data = v.corpo_json()
        novo = db.execute(
            """INSERT INTO tipos_diaria_clinica (nome, acompanhante, codigo, codigo_60, quebra_competencia)
               VALUES (%s,%s,%s,%s,%s) RETURNING *""",
            (v.texto(data.get("nome"), "nome", 80, obrigatorio=True),
             v.booleano(data.get("acompanhante"), "acompanhante", False),
             v.texto(data.get("codigo"), "codigo", 20), v.texto(data.get("codigo_60"), "codigo 60+", 20),
             v.booleano(data.get("quebra_competencia"), "quebra por competencia", False))
        )
        return jsonify(novo), 201

    @app.route("/api/tipos-diaria-clinica/<int:tipo_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_tipo_diaria_clinica(tipo_id):
        data = v.corpo_json()
        atualizado = db.execute(
            """UPDATE tipos_diaria_clinica
               SET nome=%s, acompanhante=%s, ativo=%s, codigo=%s, codigo_60=%s, quebra_competencia=%s
               WHERE id=%s RETURNING *""",
            (v.texto(data.get("nome"), "nome", 80, obrigatorio=True),
             v.booleano(data.get("acompanhante"), "acompanhante", False),
             v.booleano(data.get("ativo"), "ativo", True),
             v.texto(data.get("codigo"), "codigo", 20), v.texto(data.get("codigo_60"), "codigo 60+", 20),
             v.booleano(data.get("quebra_competencia"), "quebra por competencia", False), tipo_id)
        )
        if not atualizado:
            return jsonify({"erro": "tipo de diaria nao encontrado"}), 404
        return jsonify(atualizado)

    @app.route("/api/tipos-diaria-clinica/<int:tipo_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_excluir_tipo_diaria_clinica(tipo_id):
        db.execute("UPDATE tipos_diaria_clinica SET ativo = FALSE WHERE id = %s", (tipo_id,))
        return jsonify({"ok": True})

    @app.route("/api/diaria-acompanhante", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_diaria_acompanhante():
        """Codigos (normal e 60+) da diaria de acompanhante e a caixa de
        quebra por competencia."""
        data = v.corpo_json()
        return jsonify(db.execute(
            """INSERT INTO diaria_acompanhante_config (id, codigo, codigo_60, quebra_competencia) VALUES (1, %s, %s, %s)
               ON CONFLICT (id) DO UPDATE SET
                   codigo = EXCLUDED.codigo, codigo_60 = EXCLUDED.codigo_60,
                   quebra_competencia = EXCLUDED.quebra_competencia, atualizado_em = NOW()
               RETURNING codigo, codigo_60, quebra_competencia""",
            (v.texto(data.get("codigo"), "codigo", 20), v.texto(data.get("codigo_60"), "codigo 60+", 20),
             v.booleano(data.get("quebra_competencia"), "quebra por competencia", False))
        ))

    @app.route("/api/permanencia-maior", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_permanencia_maior():
        """Codigos (normal e 60+) da diaria de Permanencia Maior."""
        data = v.corpo_json()
        return jsonify(db.execute(
            """INSERT INTO permanencia_maior_config (id, codigo, codigo_60) VALUES (1, %s, %s)
               ON CONFLICT (id) DO UPDATE SET
                   codigo = EXCLUDED.codigo, codigo_60 = EXCLUDED.codigo_60, atualizado_em = NOW()
               RETURNING codigo, codigo_60""",
            (v.texto(data.get("codigo"), "codigo", 20), v.texto(data.get("codigo_60"), "codigo 60+", 20))
        ))

    @app.route("/api/clinicas/<int:isn_clinica>/tipo-diaria", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_tipo_diaria_da_clinica(isn_clinica):
        data = v.corpo_json()
        tipo_diaria_id = v.inteiro(data.get("tipo_diaria_id"), "tipo_diaria_id", obrigatorio=True)
        if isn_clinica not in UNIDADES_PERMITIDAS:
            return jsonify({"erro": "clinica nao encontrada"}), 404

        existe = db.query(
            "SELECT id FROM tipos_diaria_clinica WHERE id = %s AND ativo = TRUE", (tipo_diaria_id,), fetchone=True
        )
        if not existe:
            return jsonify({"erro": "tipo de diaria nao encontrado"}), 404

        atualizado = db.execute(
            """INSERT INTO clinica_tipo_diaria (isn_clinica, tipo_diaria_id, atualizado_em)
               VALUES (%s, %s, NOW())
               ON CONFLICT (isn_clinica) DO UPDATE SET tipo_diaria_id = EXCLUDED.tipo_diaria_id, atualizado_em = NOW()
               RETURNING *""",
            (isn_clinica, tipo_diaria_id)
        )
        return jsonify(atualizado)

    # -----------------------------------------------------------
    # API - PROFISSIONAIS (do sistema hospitalar, somente leitura; CNS e CBO
    # sao do SOP, tabela profissionais_complemento)
    # -----------------------------------------------------------
    @app.route("/api/profissionais", methods=["GET"])
    @login_required
    def api_listar_profissionais():
        try:
            lista = listar_profissionais_integra()
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Profissionais", exc)
        cns = {r["isn_profissional"]: r["cns"] for r in db.query(
            "SELECT isn_profissional, cns FROM profissionais_complemento")}
        cbos = cbos_dos_profissionais()
        # Nome de cada CBO (SIGTAP, tb_ocupacao): {CBO: nome}, para a tela.
        nomes = nomes_cbos([c for l in cbos.values() for c in l])
        return jsonify([{**p, "cns": cns.get(p["isn_profissional"]),
                         "cbos": cbos.get(p["isn_profissional"], []),
                         "cbos_nomes": {c: nomes[c] for c in cbos.get(p["isn_profissional"], []) if c in nomes}}
                        for p in lista])

    @app.route("/api/profissionais/cbos", methods=["GET"])
    @login_required
    def api_buscar_cbos_sigtap():
        """CBOs da SIGTAP (tb_ocupacao) pelo codigo ou nome, para incluir no
        cadastro do profissional: [{codigo, nome}]."""
        termo = v.termo_busca(request.args.get("q"))
        if not termo or len(termo) < 2:
            return jsonify([])
        return _resposta_sigtap(lambda: sigtap.buscar_ocupacoes(termo))

    @app.route("/api/profissionais/<int:isn_profissional>", methods=["PUT"])
    @login_required
    def api_editar_profissional(isn_profissional):
        """CNS (um so) e os CBOs do profissional ("cbos": lista; a lista
        enviada substitui a salva; vazio = sem informacao)."""
        data = v.corpo_json()
        cns = v.texto(data.get("cns"), "CNS", 15)
        if cns and not re.fullmatch(r"[0-9]{15}", cns):
            return jsonify({"erro": "o CNS deve ter 15 numeros"}), 400
        enviados = data.get("cbos")
        if enviados is None:
            enviados = [data.get("cbo")] if data.get("cbo") else []
        if not isinstance(enviados, list) or len(enviados) > 20:
            return jsonify({"erro": "informe ate 20 CBOs"}), 400
        cbos = []
        for item in enviados:
            cbo = re.sub(r"\s", "", str(item or "")).upper()
            if not re.fullmatch(r"[0-9A-Z]{6}", cbo):
                return jsonify({"erro": "cada CBO deve ter 6 caracteres (letras e numeros)"}), 400
            if cbo not in cbos:
                cbos.append(cbo)
        try:
            existe = db.query_integra("SELECT 1 FROM t_profissional WHERE isn_usuario = %s LIMIT 1",
                                      (isn_profissional,), fetchone=True)
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Profissionais", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Profissionais", exc)
        if not existe:
            return jsonify({"erro": "profissional nao encontrado no sistema hospitalar"}), 404
        # Mesma transacao: o execute final faz o commit dos dois.
        salvo = db.query(
            """INSERT INTO profissionais_complemento (isn_profissional, cns) VALUES (%s,%s)
               ON CONFLICT (isn_profissional) DO UPDATE SET cns = EXCLUDED.cns, atualizado_em = NOW()
               RETURNING isn_profissional, cns""",
            (isn_profissional, cns), fetchone=True)
        db.execute(
            """WITH apagados AS (
                   DELETE FROM profissionais_cbo WHERE isn_profissional = %s AND NOT (cbo = ANY(%s::text[])))
               INSERT INTO profissionais_cbo (isn_profissional, cbo)
               SELECT %s, unnest(%s::text[]) ON CONFLICT DO NOTHING""",
            (isn_profissional, cbos, isn_profissional, cbos))
        nomes = nomes_cbos(cbos)
        return jsonify({**salvo, "cbos": sorted(cbos), "cbos_nomes": {c: nomes[c] for c in cbos if c in nomes}})

    @app.route("/api/profissionais/nomes", methods=["GET"])
    @login_required
    def api_nomes_profissionais():
        """So os nomes (busca de profissional no registro de pendencias),
        carregados pelo navegador quando o formulario e usado."""
        try:
            return jsonify(nomes_profissionais_integra())
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Profissionais", exc)

    # -----------------------------------------------------------
    # API - PALAVRAS-CHAVE DE PRESCRICAO (catalogo local; qualquer item de
    # prescricao cujo texto contenha uma delas e sinalizado para faturamento
    # na analise de Contas Medicas e no relatorio de auditoria)
    # -----------------------------------------------------------
    @app.route("/api/palavras-chave-prescricao", methods=["GET"])
    @login_required
    def api_listar_palavras_chave_prescricao():
        return jsonify(db.query("SELECT * FROM palavras_chave_prescricao ORDER BY ativo DESC, palavra LIMIT 500"))

    @app.route("/api/palavras-chave-prescricao/ativas", methods=["GET"])
    @login_required
    def api_listar_palavras_chave_prescricao_ativas():
        """Palavras-chave de prescricao ativas, para o botao "Incluir" do
        Resumo de Prescricao (Analisar, Contas Medicas)."""
        return jsonify(db.query(
            """SELECT id, palavra, codigo, quebra_competencia FROM palavras_chave_prescricao
               WHERE ativo = TRUE ORDER BY palavra LIMIT 500"""))

    @app.route("/api/palavras-chave-prescricao", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_palavra_chave_prescricao():
        data = v.corpo_json()
        palavra = v.texto(data.get("palavra"), "palavra", 200, obrigatorio=True)
        codigo = v.texto(data.get("codigo"), "codigo", 30)
        quebra = v.booleano(data.get("quebra_competencia"), "quebra por competencia", False)
        try:
            novo = db.execute(
                "INSERT INTO palavras_chave_prescricao (palavra, codigo, quebra_competencia) VALUES (%s,%s,%s) RETURNING *",
                (palavra, codigo, quebra)
            )
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "palavra-chave ja cadastrada"}), 409
        return jsonify(novo), 201

    @app.route("/api/palavras-chave-prescricao/<int:palavra_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_palavra_chave_prescricao(palavra_id):
        data = v.corpo_json()
        try:
            atualizado = db.execute(
                """UPDATE palavras_chave_prescricao SET palavra=%s, codigo=%s, ativo=%s, quebra_competencia=%s
                   WHERE id=%s RETURNING *""",
                (v.texto(data.get("palavra"), "palavra", 200, obrigatorio=True),
                 v.texto(data.get("codigo"), "codigo", 30),
                 v.booleano(data.get("ativo"), "ativo", True),
                 v.booleano(data.get("quebra_competencia"), "quebra por competencia", False), palavra_id)
            )
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "palavra-chave ja cadastrada"}), 409
        if not atualizado:
            return jsonify({"erro": "palavra-chave nao encontrada"}), 404
        return jsonify(atualizado)

    @app.route("/api/palavras-chave-prescricao/<int:palavra_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_excluir_palavra_chave_prescricao(palavra_id):
        db.execute("UPDATE palavras_chave_prescricao SET ativo = FALSE WHERE id = %s", (palavra_id,))
        return jsonify({"ok": True})

    @app.route("/api/palavras-chave-prescricao/<int:palavra_id>/ativar", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_ativar_palavra_chave_prescricao(palavra_id):
        db.execute("UPDATE palavras_chave_prescricao SET ativo = TRUE WHERE id = %s", (palavra_id,))
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - PALAVRAS-CHAVE DE EVOLUCAO (catalogo local: palavra + conselho do
    # profissional; ver marcar_evolucoes_palavra_chave)
    # -----------------------------------------------------------
    def _dados_palavra_chave_evolucao(data):
        palavra = v.texto(data.get("palavra"), "palavra", 200, obrigatorio=True)
        conselho = v.texto(data.get("conselho"), "conselho", 30, obrigatorio=True).upper()
        codigo = v.texto(data.get("codigo"), "codigo", 30)
        quebra = v.booleano(data.get("quebra_competencia"), "quebra por competencia", False)
        return palavra, conselho, codigo, quebra

    @app.route("/api/palavras-chave-evolucao", methods=["GET"])
    @login_required
    def api_listar_palavras_chave_evolucao():
        return jsonify(db.query(
            "SELECT * FROM palavras_chave_evolucao ORDER BY ativo DESC, conselho, palavra LIMIT 500"))

    @app.route("/api/palavras-chave-evolucao", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_palavra_chave_evolucao():
        palavra, conselho, codigo, quebra = _dados_palavra_chave_evolucao(v.corpo_json())
        try:
            novo = db.execute(
                """INSERT INTO palavras_chave_evolucao (palavra, conselho, codigo, quebra_competencia)
                   VALUES (%s,%s,%s,%s) RETURNING *""",
                (palavra, conselho, codigo, quebra)
            )
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "palavra-chave ja cadastrada para este conselho"}), 409
        return jsonify(novo), 201

    @app.route("/api/palavras-chave-evolucao/<int:palavra_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_palavra_chave_evolucao(palavra_id):
        data = v.corpo_json()
        palavra, conselho, codigo, quebra = _dados_palavra_chave_evolucao(data)
        try:
            atualizado = db.execute(
                """UPDATE palavras_chave_evolucao SET palavra=%s, conselho=%s, codigo=%s, ativo=%s, quebra_competencia=%s
                   WHERE id=%s RETURNING *""",
                (palavra, conselho, codigo, v.booleano(data.get("ativo"), "ativo", True), quebra, palavra_id)
            )
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "palavra-chave ja cadastrada para este conselho"}), 409
        if not atualizado:
            return jsonify({"erro": "palavra-chave nao encontrada"}), 404
        return jsonify(atualizado)

    @app.route("/api/palavras-chave-evolucao/<int:palavra_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_excluir_palavra_chave_evolucao(palavra_id):
        db.execute("UPDATE palavras_chave_evolucao SET ativo = FALSE WHERE id = %s", (palavra_id,))
        return jsonify({"ok": True})

    @app.route("/api/palavras-chave-evolucao/<int:palavra_id>/ativar", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_ativar_palavra_chave_evolucao(palavra_id):
        db.execute("UPDATE palavras_chave_evolucao SET ativo = TRUE WHERE id = %s", (palavra_id,))
        return jsonify({"ok": True})

    @app.route("/api/conselhos", methods=["GET"])
    @login_required
    def api_listar_conselhos():
        """Conselhos do sistema hospitalar (t_conselho), para sugerir no
        cadastro de palavra-chave de evolucao."""
        try:
            return jsonify([r["conselho"] for r in db.query_integra(
                """SELECT DISTINCT UPPER(TRIM(cod_conselho::text)) AS conselho FROM t_conselho
                   WHERE COALESCE(TRIM(cod_conselho::text), '') <> '' ORDER BY 1 LIMIT 200""")])
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Conselhos", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Conselhos", exc)

    @app.route("/api/evolucoes/buscar", methods=["GET"])
    @login_required
    def api_buscar_evolucoes():
        termo = v.texto(request.args.get("termo"), "busca", 100)
        if not termo:
            return jsonify({"erro": "informe um termo de busca"}), 400
        conselho = (v.texto(request.args.get("conselho"), "conselho", 30) or "").upper() or None
        if conselho and not re.fullmatch(r"[A-Z0-9 -]+", conselho):
            return jsonify({"erro": "conselho invalido"}), 400
        try:
            return jsonify(buscar_evolucoes_por_palavra(v.termo_busca(termo), termo, conselho))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Consulta de evoluções", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Consulta de evoluções", exc)

    @app.route("/api/prescricoes/buscar", methods=["GET"])
    @login_required
    def api_buscar_prescricoes():
        termo = v.termo_busca(request.args.get("termo"))
        if not termo:
            return jsonify({"erro": "informe um termo de busca"}), 400
        try:
            return jsonify(buscar_prescricoes_por_palavra(termo))
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("Consulta de prescrições", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("Consulta de prescrições", exc)

    # -----------------------------------------------------------
    # API - PROCEDIMENTOS DE UM PRONTUARIO (incluir/excluir em Contas Medicas)
    # O procedimento vem da Tabela Unificada SIGTAP (banco de procedimentos);
    # codigo e nome ficam gravados no item (codigo_sigtap/descricao_sigtap).
    # -----------------------------------------------------------
    def procedimentos_do_prontuario(prontuario_id, item_id=None):
        filtro = " AND pp.id = %s" if item_id else ""
        rows = db.query(
            """SELECT pp.id, pp.quantidade, pp.criado_em, pp.competencia, pp.tipo, pp.data,
                      pp.codigo_sigtap AS codigo, pp.descricao_sigtap AS descricao,
                      pp.isn_profissional,
                      pp.profissional_nome, pp.profissional_conselho, pp.profissional_num_conselho,
                      pc.cns AS profissional_cns,
                      COALESCE(pp.profissional_cbo, (SELECT MIN(x.cbo) FROM profissionais_cbo x
                          WHERE x.isn_profissional = pp.isn_profissional HAVING COUNT(*) = 1)) AS profissional_cbo,
                      pp.isn_anestesista,
                      pp.anestesista_nome, pp.anestesista_conselho, pp.anestesista_num_conselho,
                      pa.cns AS anestesista_cns,
                      COALESCE(pp.anestesista_cbo, (SELECT MIN(x.cbo) FROM profissionais_cbo x
                          WHERE x.isn_profissional = pp.isn_anestesista HAVING COUNT(*) = 1)) AS anestesista_cbo,
                      u.nome AS usuario_nome
               FROM prontuario_procedimentos pp
               LEFT JOIN usuarios u ON u.id = pp.usuario_id
               LEFT JOIN profissionais_complemento pc ON pc.isn_profissional = pp.isn_profissional
               LEFT JOIN profissionais_complemento pa ON pa.isn_profissional = pp.isn_anestesista
               WHERE pp.prontuario_id = %s""" + filtro + """
               ORDER BY pp.data DESC NULLS LAST, pp.criado_em DESC""",
            (prontuario_id, item_id) if item_id else (prontuario_id,)
        )
        for r in rows:
            r["codigo"] = sigtap.formatar_codigo(r["codigo"])
            r["criado_em_br"] = data_br(r["criado_em"])
            r["data_br"] = data_br(r["data"])
            r["data_iso"] = r["data"].isoformat() if r["data"] else ""
            r["profissional"] = profissional_br(
                r["profissional_nome"], r["profissional_conselho"], r["profissional_num_conselho"])
            # Anestesista: so no Procedimento Cirurgico (opcional).
            r["anestesista"] = profissional_br(
                r["anestesista_nome"], r["anestesista_conselho"], r["anestesista_num_conselho"]
            ) if r["isn_anestesista"] else ""
        return rows

    @app.route("/api/prontuarios/<int:prontuario_id>/procedimentos", methods=["GET"])
    @login_required
    def api_listar_procedimentos_prontuario(prontuario_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        return jsonify(procedimentos_do_prontuario(prontuario_id))

    def _dados_procedimento(data):
        """Valida o corpo de incluir/editar procedimento: (campos, None) ou
        (None, resposta de erro). campos = dict com codigo e descricao (da
        SIGTAP da competencia da data), quantidade, competencia, tipo, data e
        o profissional (copiado do sistema hospitalar)."""
        codigo = re.sub(r"\D", "", str(data.get("codigo") or ""))
        if len(codigo) != 10:
            return None, (jsonify({"erro": "informe o codigo SIGTAP do procedimento (10 digitos)"}), 400)
        quantidade = v.inteiro(data.get("quantidade"), "quantidade", minimo=1, maximo=999, padrao=1)
        # Data do procedimento: define em qual AIH ele entra (pelo periodo) e
        # a competencia da SIGTAP usada na validacao. Opcional para as
        # paginas que nao pedem a data (SOP, Unidade): hoje.
        data_proc = v.data_iso(data.get("data"), "data do procedimento") or date.today()
        competencia = chave_competencia(data_proc)
        tipo = str(data.get("tipo") or "").strip() or "geral"
        if tipo not in dict(TIPOS_PROCEDIMENTO):
            return None, (jsonify({"erro": "tipo de procedimento invalido"}), 400)
        rotulo_prof = "cirurgiao" if tipo == "cirurgico" else "profissional"
        isn_profissional = v.inteiro(data.get("isn_profissional"), rotulo_prof, obrigatorio=True, minimo=1)
        # Anestesista: so no Procedimento Cirurgico, opcional. Nas outras
        # secoes fica vazio.
        isn_anestesista = (v.inteiro(data.get("isn_anestesista"), "anestesista", minimo=1)
                           if tipo == "cirurgico" else None)
        encontrados = {}
        for isn, rotulo in ((isn_profissional, rotulo_prof), (isn_anestesista, "anestesista")):
            if isn is None:
                continue
            try:
                encontrados[rotulo] = db.query_integra(SQL_PROFISSIONAIS + " AND p.isn_usuario = %s LIMIT 1",
                                                       (isn,), fetchone=True)
            except ERROS_TABELA_OPCIONAL as exc:
                return None, resposta_tabela_indisponivel("Profissionais", exc)
            except ERROS_INTEGRA_LENTO as exc:
                return None, resposta_consulta_lenta("Profissionais", exc)
            if not encontrados[rotulo]:
                return None, (jsonify({"erro": f"{rotulo} nao encontrado no sistema hospitalar"}), 400)
        profissional = encontrados[rotulo_prof]
        anestesista = encontrados.get("anestesista") or {}
        # CBO escolhido na busca (um dos cadastrados na tela Profissionais);
        # sem escolha, o unico cadastrado (com varios ou nenhum, fica vazio).
        cadastrados = cbos_dos_profissionais([i for i in (isn_profissional, isn_anestesista) if i])
        cbos_escolhidos = {}
        for isn, campo, rotulo in ((isn_profissional, "profissional_cbo", rotulo_prof),
                                   (isn_anestesista, "anestesista_cbo", "anestesista")):
            lista = cadastrados.get(isn, []) if isn else []
            enviado = re.sub(r"\s", "", str(data.get(campo) or "")).upper() if isn else ""
            if enviado and enviado not in lista:
                return None, (jsonify({"erro": f"CBO {enviado} nao cadastrado para o {rotulo}"}), 400)
            cbos_escolhidos[campo] = enviado or (lista[0] if len(lista) == 1 else None)
        # Valida na SIGTAP da competencia da data (AAAA-MM -> AAAAMM; se ela
        # nao estiver carregada no banco de procedimentos, na mais recente).
        resposta = _resposta_sigtap(lambda: sigtap.procedimento(codigo, competencia.replace("-", "")) or {})
        if isinstance(resposta, tuple):
            return None, resposta
        proc = resposta.get_json()
        if not proc:
            return None, (jsonify({"erro": "procedimento nao encontrado na tabela SIGTAP"}), 404)
        # CBO do profissional compativel com o procedimento (SIGTAP,
        # rl_procedimento_ocupacao; procedimento sem CBO la = sem restricao).
        resposta = _resposta_sigtap(lambda: sorted(sigtap.cbos_permitidos(codigo, competencia.replace("-", "")) or []))
        if isinstance(resposta, tuple):
            return None, resposta
        permitidos = set(resposta.get_json())
        if permitidos and cbos_escolhidos["profissional_cbo"] not in permitidos:
            cbo = cbos_escolhidos["profissional_cbo"]
            return None, (jsonify({"erro": f"o CBO {cbo} do {rotulo_prof} nao e compativel com o procedimento" if cbo
                                   else f"escolha o {rotulo_prof} com um CBO compativel com o procedimento"}), 400)
        return {"codigo": proc["codigo"], "descricao": (proc["nome"] or "")[:255], "quantidade": quantidade,
                "competencia": competencia, "tipo": tipo, "isn_profissional": isn_profissional,
                "profissional_nome": profissional["nome"], "profissional_conselho": profissional["conselho"],
                "profissional_num_conselho": profissional["numero_conselho"], "data": data_proc,
                "isn_anestesista": isn_anestesista, "anestesista_nome": anestesista.get("nome"),
                "anestesista_conselho": anestesista.get("conselho"),
                "anestesista_num_conselho": anestesista.get("numero_conselho"), **cbos_escolhidos}, None

    @app.route("/api/prontuarios/<int:prontuario_id>/procedimentos/<int:item_id>", methods=["PUT"])
    @login_required
    def api_editar_procedimento_prontuario(prontuario_id, item_id):
        """Edita data, procedimento, profissional e quantidade (o tipo/secao
        continua o mesmo). Devolve o item com a AIH (bloco) da nova data."""
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if not db.query("SELECT 1 FROM prontuario_procedimentos WHERE id = %s AND prontuario_id = %s",
                        (item_id, prontuario_id), fetchone=True):
            return jsonify({"erro": "procedimento nao encontrado"}), 404
        campos, erro = _dados_procedimento(v.corpo_json())
        if erro:
            return erro
        db.execute(
            """UPDATE prontuario_procedimentos
               SET codigo_sigtap = %s, descricao_sigtap = %s, quantidade = %s, competencia = %s, tipo = %s,
                   isn_profissional = %s, profissional_nome = %s, profissional_conselho = %s,
                   profissional_num_conselho = %s, data = %s,
                   isn_anestesista = %s, anestesista_nome = %s, anestesista_conselho = %s,
                   anestesista_num_conselho = %s, profissional_cbo = %s, anestesista_cbo = %s
               WHERE id = %s AND prontuario_id = %s""",
            (campos["codigo"], campos["descricao"], campos["quantidade"], campos["competencia"], campos["tipo"],
             campos["isn_profissional"], campos["profissional_nome"], campos["profissional_conselho"],
             campos["profissional_num_conselho"], campos["data"],
             campos["isn_anestesista"], campos["anestesista_nome"], campos["anestesista_conselho"],
             campos["anestesista_num_conselho"], campos["profissional_cbo"], campos["anestesista_cbo"],
             item_id, prontuario_id))
        item = procedimentos_do_prontuario(prontuario_id, item_id)[0]
        item["bloco"] = chave_bloco_da_data(periodos_aih_prontuario(atual), campos["data"])
        return jsonify({"ok": True, "procedimento": item})

    @app.route("/api/prontuarios/<int:prontuario_id>/procedimentos", methods=["POST"])
    @login_required
    def api_incluir_procedimento_prontuario(prontuario_id):
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        campos, erro = _dados_procedimento(v.corpo_json())
        if erro:
            return erro
        novo = db.execute(
            """INSERT INTO prontuario_procedimentos
                   (prontuario_id, codigo_sigtap, descricao_sigtap, quantidade, usuario_id, competencia, tipo,
                    isn_profissional, profissional_nome, profissional_conselho, profissional_num_conselho, data,
                    isn_anestesista, anestesista_nome, anestesista_conselho, anestesista_num_conselho,
                    profissional_cbo, anestesista_cbo)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (prontuario_id, campos["codigo"], campos["descricao"], campos["quantidade"], session["usuario_id"],
             campos["competencia"], campos["tipo"], campos["isn_profissional"], campos["profissional_nome"],
             campos["profissional_conselho"], campos["profissional_num_conselho"], campos["data"],
             campos["isn_anestesista"], campos["anestesista_nome"], campos["anestesista_conselho"],
             campos["anestesista_num_conselho"], campos["profissional_cbo"], campos["anestesista_cbo"])
        )
        data_proc = campos["data"]
        # Devolve o item como a lista o mostra, com a AIH (bloco) em que ele
        # entra pela data: a tela insere a linha nessa AIH sem recarregar.
        item = procedimentos_do_prontuario(prontuario_id, novo["id"])[0]
        item["bloco"] = chave_bloco_da_data(periodos_aih_prontuario(atual), data_proc)
        return jsonify({"ok": True, "procedimento": item}), 201

    @app.route("/api/prontuarios/<int:prontuario_id>/procedimentos/<int:item_id>", methods=["DELETE"])
    @login_required
    def api_excluir_procedimento_prontuario(prontuario_id, item_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        db.execute(
            "DELETE FROM prontuario_procedimentos WHERE id = %s AND prontuario_id = %s",
            (item_id, prontuario_id)
        )
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - OPMS DE UM PRONTUARIO (Contas Medicas, abaixo de Procedimentos)
    # Busca pelo lote no banco de materiais (materiais.py); o usuario confere
    # e pode editar tudo antes de incluir, ou digitar se o lote nao existir.
    # A data de utilizacao define a AIH em que a OPMS entra.
    # -----------------------------------------------------------
    def opms_do_prontuario(prontuario_id, item_id=None):
        filtro = " AND o.id = %s" if item_id else ""
        rows = db.query(
            """SELECT o.id, o.data_utilizacao, o.lote, o.produto, o.codigo, o.validade, o.cnpj,
                      o.fornecedor, o.nota_fiscal, o.serie, o.emissao, o.tipo_movimentacao, o.criado_em,
                      u.nome AS usuario_nome
               FROM prontuario_opms o
               LEFT JOIN usuarios u ON u.id = o.usuario_id
               WHERE o.prontuario_id = %s""" + filtro + """
               ORDER BY regexp_replace(o.codigo, '[^0-9]', '', 'g'), o.data_utilizacao, o.id""",
            (prontuario_id, item_id) if item_id else (prontuario_id,)
        )
        for r in rows:
            for campo in ("data_utilizacao", "validade", "emissao"):
                r[f"{campo}_br"] = data_br(r[campo])
                # AAAA-MM-DD para o modal de edicao (input type=date).
                r[f"{campo}_iso"] = r[campo].isoformat() if r[campo] else ""
        return rows

    @app.route("/api/materiais/lotes", methods=["GET"])
    @login_required
    def api_buscar_lote_opms():
        """Produto, fornecedor e nota de um lote (lote.lotefornecedor)."""
        lote = v.texto(request.args.get("lote"), "lote", 60, obrigatorio=True)
        try:
            return jsonify({"itens": materiais.buscar_por_lote(lote)})
        except (db.BancoIndisponivel, materiais.MateriaisIndisponivel) as exc:
            return jsonify({"erro": str(exc)}), 503
        except psycopg2.errors.QueryCanceled:
            return jsonify({"erro": "A consulta ao banco de materiais demorou demais."}), 503
        except psycopg2.Error as exc:
            print(f"[aviso] consulta de lote (materiais) falhou: {(exc.pgerror or str(exc)).strip()}")
            materiais.limpar_cache()  # a estrutura pode ter mudado: le de novo na proxima
            return jsonify({"erro": "Não foi possível consultar o lote no banco de materiais."}), 503

    @app.route("/api/materiais/fornecedores", methods=["GET"])
    @login_required
    def api_buscar_fornecedor_opms():
        """Fornecedor da OPMS pelo nome ou CNPJ (pessoa/pessoajuridica do
        banco de materiais): escolher um preenche os dois campos."""
        termo = v.texto(request.args.get("q"), "busca", 100) or ""
        try:
            return jsonify({"itens": materiais.buscar_fornecedores(termo)})
        except (db.BancoIndisponivel, materiais.MateriaisIndisponivel) as exc:
            return jsonify({"erro": str(exc)}), 503
        except psycopg2.errors.QueryCanceled:
            return jsonify({"erro": "A consulta ao banco de materiais demorou demais."}), 503
        except psycopg2.Error as exc:
            print(f"[aviso] consulta de fornecedor (materiais) falhou: {(exc.pgerror or str(exc)).strip()}")
            materiais.limpar_cache()
            return jsonify({"erro": "Não foi possível consultar o fornecedor no banco de materiais."}), 503

    def _dados_opms(data, prontuario):
        """Campos da OPMS validados. Obrigatorios, menos no da nota, serie e
        emissao. A data de utilizacao fica entre a internacao e a alta do
        prontuario (sem alta: ate hoje). O codigo e o do procedimento na
        tabela SIGTAP (banco de procedimentos, na competencia da data de
        utilizacao): gravado so com os 10 digitos; fora da tabela, recusa."""
        cnpj = v.texto(data.get("cnpj"), "CNPJ", 18, obrigatorio=True)
        digitos = re.sub(r"\D", "", cnpj)
        if len(digitos) != 14:
            raise v.EntradaInvalida("CNPJ deve ter 14 digitos")
        uso = v.data_iso(data.get("data_utilizacao"), "data de utilizacao", obrigatorio=True)
        inicio, fim = limites_internacao_prontuario(prontuario)
        if (inicio and uso < inicio) or (fim and uso > fim):
            raise v.EntradaInvalida(
                f"data de utilizacao deve estar entre a internacao ({data_br(inicio) if inicio else '-'}) "
                f"e a alta ({data_br(fim) if fim else '-'})")
        return dict(
            data_utilizacao=uso,
            lote=v.texto(data.get("lote"), "lote", 60, obrigatorio=True),
            produto=v.texto(data.get("produto"), "produto", 255, obrigatorio=True),
            codigo=_codigo_opms_sigtap(data.get("codigo"), uso),
            validade=v.data_iso(data.get("validade"), "validade", obrigatorio=True),
            cnpj=materiais.formatar_cnpj(digitos),
            fornecedor=v.texto(data.get("fornecedor"), "fornecedor", 255, obrigatorio=True),
            nota_fiscal=v.texto(data.get("nota_fiscal"), "numero da nota", 30),
            serie=v.texto(data.get("serie"), "serie", 10),
            emissao=v.data_iso(data.get("emissao"), "emissao"),
            tipo_movimentacao=v.texto(data.get("tipo_movimentacao"), "tipo de movimentacao", 100),
        )

    def _codigo_opms_sigtap(valor, uso):
        """Codigo da OPMS (10 digitos) se existir na tabela SIGTAP."""
        codigo = re.sub(r"\D", "", v.texto(valor, "codigo", 30, obrigatorio=True))
        if len(codigo) != 10:
            raise v.EntradaInvalida("o codigo da OPMS deve ser o codigo do procedimento na tabela SIGTAP (10 digitos)")
        try:
            achado = sigtap.procedimento(codigo, uso.strftime("%Y%m"))
        except (db.BancoIndisponivel, sigtap.SigtapIndisponivel, psycopg2.Error) as exc:
            print(f"[aviso] conferencia do codigo da OPMS na SIGTAP falhou: {type(exc).__name__}: {str(exc).strip()[:200]}")
            raise v.EntradaInvalida("nao foi possivel conferir o codigo na tabela de procedimentos (SIGTAP). "
                                    "Tente de novo.") from None
        if not achado:
            raise v.EntradaInvalida(f"codigo {sigtap.formatar_codigo(codigo)} nao encontrado na tabela de procedimentos (SIGTAP)")
        return codigo

    @app.route("/api/prontuarios/<int:prontuario_id>/opms", methods=["GET"])
    @login_required
    def api_listar_opms_prontuario(prontuario_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        return jsonify(opms_do_prontuario(prontuario_id))

    def _resposta_opms(prontuario, item_id, status=200):
        """A linha como a tabela mostra e a AIH (bloco) em que ela entra pela
        data de utilizacao: a tela coloca/move a linha sem recarregar."""
        item = opms_do_prontuario(prontuario["id"], item_id)[0]
        item["bloco"] = chave_bloco_da_data(periodos_aih_prontuario(prontuario), item["data_utilizacao"])
        return jsonify({"ok": True, "opms": item}), status

    @app.route("/api/prontuarios/<int:prontuario_id>/opms", methods=["POST"])
    @login_required
    def api_incluir_opms_prontuario(prontuario_id):
        corpo = v.corpo_json()
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        dados = _dados_opms(corpo, atual)
        novo = db.execute(
            """INSERT INTO prontuario_opms
                   (prontuario_id, data_utilizacao, lote, produto, codigo, validade, cnpj, fornecedor,
                    nota_fiscal, serie, emissao, tipo_movimentacao, usuario_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (prontuario_id, dados["data_utilizacao"], dados["lote"], dados["produto"], dados["codigo"],
             dados["validade"], dados["cnpj"], dados["fornecedor"], dados["nota_fiscal"], dados["serie"],
             dados["emissao"], dados["tipo_movimentacao"], session["usuario_id"])
        )
        return _resposta_opms(atual, novo["id"], 201)

    @app.route("/api/prontuarios/<int:prontuario_id>/opms/<int:item_id>", methods=["PUT"])
    @login_required
    def api_editar_opms_prontuario(prontuario_id, item_id):
        corpo = v.corpo_json()
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        dados = _dados_opms(corpo, atual)
        alterado = db.execute(
            """UPDATE prontuario_opms
                  SET data_utilizacao = %s, lote = %s, produto = %s, codigo = %s, validade = %s, cnpj = %s,
                      fornecedor = %s, nota_fiscal = %s, serie = %s, emissao = %s, tipo_movimentacao = %s,
                      usuario_id = %s
                WHERE id = %s AND prontuario_id = %s RETURNING id""",
            (dados["data_utilizacao"], dados["lote"], dados["produto"], dados["codigo"], dados["validade"],
             dados["cnpj"], dados["fornecedor"], dados["nota_fiscal"], dados["serie"], dados["emissao"],
             dados["tipo_movimentacao"], session["usuario_id"], item_id, prontuario_id)
        )
        if not alterado:
            return jsonify({"erro": "OPMS nao encontrada"}), 404
        return _resposta_opms(atual, item_id)

    @app.route("/api/prontuarios/<int:prontuario_id>/opms/<int:item_id>", methods=["DELETE"])
    @login_required
    def api_excluir_opms_prontuario(prontuario_id, item_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        db.execute("DELETE FROM prontuario_opms WHERE id = %s AND prontuario_id = %s", (item_id, prontuario_id))
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - HEMOCOMPONENTES, CATETER, ESTOMATERAPIA E HEMODIALISE (Contas
    # Medicas, abaixo das OPMS; catalogo em hemocomponentes.py)
    # -----------------------------------------------------------
    @app.route("/api/prontuarios/<int:prontuario_id>/quantidade-itens/<competencia>", methods=["PUT"])
    @login_required
    def api_editar_quantidade_itens(prontuario_id, competencia):
        """Quantidades de Hemocomponentes/Cateter de uma AIH: {"quantidades":
        {codigo: n}}. EXAMES PRE-TRANSFUSIONAIS I e calculado (nao grava)."""
        data = v.corpo_json()
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        if not chave_bloco_valida(prontuario_id, competencia):
            return jsonify({"erro": "AIH invalida"}), 400
        quantidades = data.get("quantidades")
        if not isinstance(quantidades, dict) or not quantidades:
            return jsonify({"erro": "quantidades e obrigatorio"}), 400
        valores = []
        for codigo, qtd in quantidades.items():
            if codigo == hemocomponentes.PRE_TRANSFUSIONAIS_I:
                continue
            if codigo not in hemocomponentes.CODIGOS_EDITAVEIS:
                return jsonify({"erro": f"codigo {codigo} nao faz parte de Hemocomponentes/Cateter"}), 400
            valores.append((codigo, v.inteiro(qtd, "quantidade", obrigatorio=True, minimo=0,
                                              maximo=hemocomponentes.QUANTIDADE_MAXIMA)))
        for codigo, quantidade in valores:
            db.execute(
                """INSERT INTO prontuario_competencia_item_quantidade
                       (prontuario_id, competencia, codigo, quantidade, usuario_id)
                   VALUES (%s,%s,%s,%s,%s)
                   ON CONFLICT (prontuario_id, competencia, codigo) DO UPDATE SET
                       quantidade = EXCLUDED.quantidade, usuario_id = EXCLUDED.usuario_id,
                       atualizado_em = NOW()""",
                (prontuario_id, competencia, codigo, quantidade, session.get("usuario_id")))
        salvos = quantidades_itens_salvas(prontuario_id).get(competencia, {})
        return jsonify({"ok": True, "grupos": hemocomponentes.contadores_do_bloco(salvos)})

    def _dados_item_datado(data, prontuario, grupo=None):
        """Grupo (so na inclusao), data entre a internacao e a alta e
        quantidade (1 a 999) de uma inclusao de Estomaterapia/Hemodialise."""
        if grupo is None:
            grupo = v.texto(data.get("grupo"), "grupo", 20, obrigatorio=True)
            if grupo not in hemocomponentes.GRUPOS_DATADOS:
                raise v.EntradaInvalida("grupo invalido")
        rotulo = hemocomponentes.GRUPOS_DATADOS[grupo][3].lower()
        dia = v.data_iso(data.get("data"), rotulo, obrigatorio=True)
        inicio, fim = limites_internacao_prontuario(prontuario)
        if (inicio and dia < inicio) or (fim and dia > fim):
            raise v.EntradaInvalida(
                f"{rotulo} deve estar entre a internacao ({data_br(inicio) if inicio else '-'}) "
                f"e a alta ({data_br(fim) if fim else '-'})")
        quantidade = v.inteiro(data.get("quantidade", 1), "quantidade", obrigatorio=True, minimo=1,
                               maximo=hemocomponentes.QUANTIDADE_MAXIMA)
        return grupo, dia, quantidade

    @app.route("/api/prontuarios/<int:prontuario_id>/itens-datados", methods=["POST"])
    @login_required
    def api_incluir_item_datado(prontuario_id):
        corpo = v.corpo_json()
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        grupo, dia, quantidade = _dados_item_datado(corpo, atual)
        novo = db.execute(
            """INSERT INTO prontuario_item_datado (prontuario_id, grupo, codigo, data, quantidade, usuario_id)
               VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
            (prontuario_id, grupo, hemocomponentes.GRUPOS_DATADOS[grupo][2], dia, quantidade,
             session.get("usuario_id")))
        return jsonify({"ok": True, "item": itens_datados_do_prontuario(prontuario_id, novo["id"])[0]}), 201

    @app.route("/api/prontuarios/<int:prontuario_id>/itens-datados/<int:item_id>", methods=["PUT"])
    @login_required
    def api_editar_item_datado(prontuario_id, item_id):
        corpo = v.corpo_json()
        atual, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        existente = db.query("SELECT grupo FROM prontuario_item_datado WHERE id = %s AND prontuario_id = %s",
                             (item_id, prontuario_id), fetchone=True)
        if not existente:
            return jsonify({"erro": "inclusao nao encontrada"}), 404
        _, dia, quantidade = _dados_item_datado(corpo, atual, existente["grupo"])
        db.execute(
            """UPDATE prontuario_item_datado SET data = %s, quantidade = %s, usuario_id = %s
               WHERE id = %s AND prontuario_id = %s RETURNING id""",
            (dia, quantidade, session.get("usuario_id"), item_id, prontuario_id))
        return jsonify({"ok": True, "item": itens_datados_do_prontuario(prontuario_id, item_id)[0]})

    @app.route("/api/prontuarios/<int:prontuario_id>/itens-datados/<int:item_id>", methods=["DELETE"])
    @login_required
    def api_excluir_item_datado(prontuario_id, item_id):
        _, erro = obter_prontuario_autorizado(prontuario_id)
        if erro:
            return erro
        db.execute("DELETE FROM prontuario_item_datado WHERE id = %s AND prontuario_id = %s",
                   (item_id, prontuario_id))
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - USUARIOS (CRUD)
    # -----------------------------------------------------------
    @app.route("/api/usuarios", methods=["GET"])
    @login_required
    @perfil_required("admin")
    def api_listar_usuarios():
        rows = db.query(
            """SELECT u.id, u.nome, u.login, u.email, u.perfil, u.ativo, u.criado_em, u.ultimo_login,
                      u.tela_inicial, u.usuario_importado,
                      COALESCE(u.senha_hash, '') = '' AS senha_pendente,
                      COALESCE(array_agg(uu.unidade_id) FILTER (WHERE uu.unidade_id IS NOT NULL), '{}')
                          AS unidade_ids
               FROM usuarios u
               LEFT JOIN usuario_unidades uu ON uu.usuario_id = u.id
               GROUP BY u.id
               ORDER BY u.nome"""
        )
        todos_ids = [i for row in rows for i in row["unidade_ids"]]
        mapa_nomes = mapa_nomes_unidades(todos_ids)
        for row in rows:
            row["unidade_nome"] = ", ".join(
                mapa_nomes.get(i, str(i)) for i in row["unidade_ids"]
            ) or None
        return jsonify(decifrar_campos(rows, "email"))

    def campos_usuario(data):
        """Valida nome/e-mail/perfil/tela inicial/unidades de um usuario."""
        perfil = v.texto(data.get("perfil"), "perfil", 30, padrao="operador")
        if not db.query("SELECT 1 FROM perfis WHERE nome = %s AND ativo = TRUE", (perfil,), fetchone=True):
            raise v.EntradaInvalida("perfil invalido")
        tela_inicial = v.escolha(data.get("tela_inicial"), "tela inicial",
                                 {chave for chave, _ in PAGINAS_SELECIONAVEIS})
        return {
            "nome": v.texto(data.get("nome"), "nome", 150, obrigatorio=True),
            "email": cifrar_campo(v.email(data.get("email"))),
            "perfil": perfil,
            "tela_inicial": tela_inicial,
            "unidade_ids": v.lista_inteiros(data.get("unidade_ids"), "unidades"),
        }

    @app.route("/api/usuarios/sistema-hospitalar", methods=["GET"])
    @login_required
    @perfil_required("admin")
    def api_buscar_usuarios_integra():
        """Busca usuarios do sistema hospitalar (tabela configurada em
        Configuracao do Banco) por login (identificacao) ou nome, para o
        admin escolher qual importar. situacao: "importado" (ja existe no
        SOP), "login_em_uso" (login usado por outro usuario do SOP) ou null."""
        termo = request.args.get("q", "").strip()[:100]
        if len(termo) < 3:
            return jsonify({"erro": "digite pelo menos 3 letras do login ou do nome"}), 400
        try:
            encontrados = buscar_usuarios_integra(termo)
        except ERROS_TABELA_OPCIONAL as exc:
            return resposta_tabela_indisponivel("tabela de usuarios do sistema hospitalar", exc)
        except ERROS_INTEGRA_LENTO as exc:
            return resposta_consulta_lenta("usuarios do sistema hospitalar", exc)
        if encontrados:
            existentes = db.query(
                """SELECT usuario_importado, login FROM usuarios
                   WHERE usuario_importado = ANY(%s) OR login = ANY(%s)""",
                ([u["usuario"] for u in encontrados], [u["identificacao"] for u in encontrados])
            )
            importados = {e["usuario_importado"] for e in existentes if e["usuario_importado"]}
            logins = {e["login"] for e in existentes}
            for u in encontrados:
                u["situacao"] = ("importado" if u["usuario"] in importados
                                 else "login_em_uso" if u["identificacao"] in logins else None)
        return jsonify(encontrados)

    @app.route("/api/usuarios", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_usuario():
        """Novo usuario.
        - Com usuario_importado: usuario do sistema hospitalar - nome -> nome,
          identificacao -> login, usuario -> usuario_importado (lidos de novo
          no sistema hospitalar, nao do navegador). Senha em branco.
        - Sem usuario_importado: usuario interno (nao consta na tabela de
          usuarios do sistema hospitalar) - nome/login/senha do formulario.
        Senha em branco: o usuario cria a propria senha no primeiro acesso.
        usuario_importado e opcional, mas nunca se repete (indice unico)."""
        data = v.corpo_json()
        chave = v.texto(data.get("usuario_importado"), "usuario do sistema hospitalar", 60)
        if chave:
            try:
                origem = usuario_integra_por_chave(chave)
            except ERROS_TABELA_OPCIONAL as exc:
                return resposta_tabela_indisponivel("tabela de usuarios do sistema hospitalar", exc)
            except ERROS_INTEGRA_LENTO as exc:
                return resposta_consulta_lenta("usuarios do sistema hospitalar", exc)
            if not origem:
                return jsonify({"erro": "usuario nao encontrado no sistema hospitalar"}), 404
            if db.query("SELECT 1 FROM usuarios WHERE usuario_importado = %s", (chave,), fetchone=True):
                return jsonify({"erro": "este usuario do sistema hospitalar ja foi importado"}), 409
            campos = campos_usuario(dict(data, nome=origem["nome"]))
            login_novo, senha_hash = origem["identificacao"], None
        else:
            chave = None
            campos = campos_usuario(data)
            login_novo = v.login(data.get("login"))
            senha_informada = v.senha(data.get("senha"), obrigatoria=False)
            senha_hash = generate_password_hash(senha_informada) if senha_informada else None
        try:
            novo = db.execute(
                """INSERT INTO usuarios (nome, login, email, senha_hash, perfil, tela_inicial, usuario_importado)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   RETURNING id, nome, login, email, perfil, ativo, tela_inicial, usuario_importado""",
                (campos["nome"], login_novo, campos["email"], senha_hash,
                 campos["perfil"], campos["tela_inicial"], chave)
            )
        except psycopg2.errors.UniqueViolation as exc:
            db.get_conn().rollback()
            if exc.diag.constraint_name == "uq_usuarios_usuario_importado":
                return jsonify({"erro": "este usuario do sistema hospitalar ja foi importado"}), 409
            return jsonify({"erro": f"ja existe um usuario com o login {login_novo}"}), 409
        salvar_unidades_usuario(novo["id"], campos["unidade_ids"])
        return jsonify(decifrar_campos(novo, "email")), 201

    @app.route("/api/usuarios/<int:usuario_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_usuario(usuario_id):
        data = v.corpo_json()
        campos = campos_usuario(data)
        ativo = v.booleano(data.get("ativo"), "ativo", True)
        nova_senha = v.senha(data.get("senha"), obrigatoria=False)
        # Resetar senha: deixa a senha em branco; o usuario cria uma nova no
        # proximo acesso.
        resetar_senha = v.booleano(data.get("resetar_senha"), "resetar senha", False)

        atual = db.query("SELECT perfil, ativo FROM usuarios WHERE id = %s", (usuario_id,), fetchone=True)
        if not atual:
            return jsonify({"erro": "usuario nao encontrado"}), 404
        if usuario_id == session.get("usuario_id") and (not ativo or campos["perfil"] != "admin"):
            return jsonify({"erro": "voce nao pode inativar nem tirar o perfil admin do seu proprio usuario"}), 400
        if resetar_senha and usuario_id == session.get("usuario_id"):
            return jsonify({"erro": "voce nao pode resetar a sua propria senha - informe uma nova senha"}), 400
        if resetar_senha and nova_senha:
            return jsonify({"erro": "informe uma nova senha ou marque resetar senha, nao os dois"}), 400

        if nova_senha:
            db.execute("UPDATE usuarios SET senha_hash = %s WHERE id = %s",
                       (generate_password_hash(nova_senha), usuario_id))
        elif resetar_senha:
            db.execute("UPDATE usuarios SET senha_hash = NULL WHERE id = %s", (usuario_id,))
        # Senha, perfil ou status mudaram: encerra as sessoes abertas desse usuario.
        encerrar_sessoes = (bool(nova_senha) or resetar_senha or campos["perfil"] != atual["perfil"]
                            or ativo != atual["ativo"])
        atualizado = db.execute(
            """UPDATE usuarios SET nome=%s, email=%s, perfil=%s, ativo=%s, tela_inicial=%s,
                      sessao_versao = sessao_versao + %s
               WHERE id=%s
               RETURNING id, nome, login, email, perfil, ativo, tela_inicial""",
            (campos["nome"], campos["email"], campos["perfil"], ativo, campos["tela_inicial"],
             1 if encerrar_sessoes and usuario_id != session.get("usuario_id") else 0, usuario_id)
        )
        if usuario_id == session.get("usuario_id") and nova_senha:
            # Trocou a propria senha: as outras sessoes caem, esta continua.
            db.execute("UPDATE usuarios SET sessao_versao = sessao_versao + 1 WHERE id = %s", (usuario_id,))
            session["sessao_versao"] = session.get("sessao_versao", 0) + 1
        salvar_unidades_usuario(usuario_id, campos["unidade_ids"])
        return jsonify(decifrar_campos(atualizado, "email"))

    @app.route("/api/usuarios/<int:usuario_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_excluir_usuario(usuario_id):
        if usuario_id == session.get("usuario_id"):
            return jsonify({"erro": "voce nao pode inativar o seu proprio usuario"}), 400
        db.execute("UPDATE usuarios SET ativo = FALSE, sessao_versao = sessao_versao + 1 WHERE id = %s",
                   (usuario_id,))
        return jsonify({"ok": True})

    @app.route("/api/usuarios/<int:usuario_id>/ativar", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_ativar_usuario(usuario_id):
        db.execute("UPDATE usuarios SET ativo = TRUE WHERE id = %s", (usuario_id,))
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - PERFIS (controle de acesso por pagina)
    # -----------------------------------------------------------
    def serializar_perfil(perfil_row):
        paginas = db.query(
            "SELECT pagina FROM perfil_paginas WHERE perfil_id = %s ORDER BY pagina", (perfil_row["id"],)
        )
        sessoes = db.query(
            "SELECT sessao FROM perfil_sessoes WHERE perfil_id = %s ORDER BY sessao", (perfil_row["id"],)
        )
        permissoes = db.query(
            "SELECT permissao FROM perfil_permissoes WHERE perfil_id = %s ORDER BY permissao", (perfil_row["id"],)
        )
        return {**perfil_row, "paginas": [p["pagina"] for p in paginas],
                "sessoes": [s["sessao"] for s in sessoes],
                "permissoes": [p["permissao"] for p in permissoes]}

    def gravar_permissoes_perfil(perfil_id, permissoes):
        db.execute("DELETE FROM perfil_permissoes WHERE perfil_id = %s", (perfil_id,))
        for permissao in permissoes:
            db.execute(
                "INSERT INTO perfil_permissoes (perfil_id, permissao) VALUES (%s, %s)", (perfil_id, permissao)
            )

    @app.route("/api/perfis", methods=["GET"])
    @login_required
    @perfil_required("admin")
    def api_listar_perfis():
        linhas = db.query("SELECT * FROM perfis ORDER BY nome")
        return jsonify([serializar_perfil(p) for p in linhas])

    @app.route("/api/perfis", methods=["POST"])
    @login_required
    @perfil_required("admin")
    def api_criar_perfil():
        data = v.corpo_json()
        nome = (v.texto(data.get("nome"), "nome", 30) or "").lower().replace(" ", "_")
        paginas = v.lista_textos(data.get("paginas"), "paginas", dict(PAGINAS_SELECIONAVEIS))
        sessoes = v.lista_textos(data.get("sessoes"), "sessoes", SESSOES_VALIDAS)
        permissoes = v.lista_textos(data.get("permissoes"), "permissoes", PERMISSOES_VALIDAS)

        if not nome:
            return jsonify({"erro": "nome e obrigatorio"}), 400
        if not re.fullmatch(r"[a-z0-9_]+", nome):
            return jsonify({"erro": "nome deve ter apenas letras sem acento, numeros e _"}), 400
        if nome == "admin":
            return jsonify({"erro": "nome reservado"}), 400

        try:
            novo = db.execute(
                "INSERT INTO perfis (nome) VALUES (%s) RETURNING *", (nome,)
            )
        except psycopg2.errors.UniqueViolation:
            db.get_conn().rollback()
            return jsonify({"erro": "ja existe um perfil com esse nome"}), 409

        for pagina in paginas:
            db.execute(
                "INSERT INTO perfil_paginas (perfil_id, pagina) VALUES (%s, %s)", (novo["id"], pagina)
            )
        for sessao in sessoes:
            db.execute(
                "INSERT INTO perfil_sessoes (perfil_id, sessao) VALUES (%s, %s)", (novo["id"], sessao)
            )
        gravar_permissoes_perfil(novo["id"], permissoes)
        return jsonify(serializar_perfil(novo)), 201

    @app.route("/api/perfis/<int:perfil_id>", methods=["PUT"])
    @login_required
    @perfil_required("admin")
    def api_editar_perfil(perfil_id):
        atual = db.query("SELECT * FROM perfis WHERE id = %s", (perfil_id,), fetchone=True)
        if not atual:
            return jsonify({"erro": "perfil nao encontrado"}), 404
        if atual["protegido"]:
            return jsonify({"erro": "perfil protegido nao pode ser alterado"}), 400

        data = v.corpo_json()
        ativo = v.booleano(data.get("ativo"), "ativo", atual["ativo"])
        paginas = v.lista_textos(data.get("paginas"), "paginas", dict(PAGINAS_SELECIONAVEIS))
        sessoes = v.lista_textos(data.get("sessoes"), "sessoes", SESSOES_VALIDAS)
        permissoes = v.lista_textos(data.get("permissoes"), "permissoes", PERMISSOES_VALIDAS)

        db.execute("UPDATE perfis SET ativo = %s WHERE id = %s", (ativo, perfil_id))
        db.execute("DELETE FROM perfil_paginas WHERE perfil_id = %s", (perfil_id,))
        for pagina in paginas:
            db.execute(
                "INSERT INTO perfil_paginas (perfil_id, pagina) VALUES (%s, %s)", (perfil_id, pagina)
            )
        db.execute("DELETE FROM perfil_sessoes WHERE perfil_id = %s", (perfil_id,))
        for sessao in sessoes:
            db.execute(
                "INSERT INTO perfil_sessoes (perfil_id, sessao) VALUES (%s, %s)", (perfil_id, sessao)
            )
        gravar_permissoes_perfil(perfil_id, permissoes)

        atualizado = db.query("SELECT * FROM perfis WHERE id = %s", (perfil_id,), fetchone=True)
        return jsonify(serializar_perfil(atualizado))

    @app.route("/api/perfis/<int:perfil_id>", methods=["DELETE"])
    @login_required
    @perfil_required("admin")
    def api_alternar_perfil(perfil_id):
        atual = db.query("SELECT * FROM perfis WHERE id = %s", (perfil_id,), fetchone=True)
        if not atual:
            return jsonify({"erro": "perfil nao encontrado"}), 404
        if atual["protegido"]:
            return jsonify({"erro": "perfil protegido nao pode ser inativado"}), 400

        db.execute("UPDATE perfis SET ativo = %s WHERE id = %s", (not atual["ativo"], perfil_id))
        return jsonify({"ok": True})

    # -----------------------------------------------------------
    # API - PAINEL EM TEMPO REAL
    # -----------------------------------------------------------
    @app.route("/api/painel", methods=["GET"])
    @login_required
    def api_painel():
        resumo = db.query("""
            SELECT status_atual, COUNT(*) AS total
            FROM prontuarios
            GROUP BY status_atual
        """)
        resumo_mapa = {r["status_atual"]: r["total"] for r in resumo}

        altas_pendentes = listar_altas_pendentes()
        contadores = {
            "altas": len(altas_pendentes),
            "sop": resumo_mapa.get("sop", 0),
            "contas_medicas": resumo_mapa.get("contas_medicas", 0),
            "pronto_faturamento": resumo_mapa.get("pronto_faturamento", 0),
            "finalizado": resumo_mapa.get("finalizado", 0),
            "nac": resumo_mapa.get("nac", 0),
        }

        agora = agora_local()

        eventos = []

        movimentacoes = db.query("""
            SELECT m.destino, m.data_movimentacao,
                   p.numero_prontuario, p.paciente_nome, p.data_alta
            FROM movimentacoes m
            JOIN prontuarios p ON p.id = m.prontuario_id
            WHERE m.origem IS DISTINCT FROM m.destino  -- troca de responsavel nao e evento
            ORDER BY m.data_movimentacao DESC
            LIMIT 20
        """)
        for m in movimentacoes:
            eventos.append({
                "tipo": "movimentacao",
                "numero_prontuario": m["numero_prontuario"],
                "paciente_nome": m["paciente_nome"],
                "destino": m["destino"],
                "destino_label": STATUS_LABEL.get(m["destino"], m["destino"]),
                "data_alta": m["data_alta"],
                "horas_uteis": round(horas_uteis_decorridas(m["data_movimentacao"], agora), 2),
                "timestamp": m["data_movimentacao"],
            })

        for a in altas_pendentes:
            hor_alta = (a["hor_alta"] or "00:00").strip() or "00:00"
            try:
                hora = datetime.strptime(hor_alta, "%H:%M").time()
            except ValueError:
                hora = dtime.min
            alta_datetime = datetime.combine(a["dat_alta"], hora)
            eventos.append({
                "tipo": "alta",
                "numero_prontuario": a["num_prontuario"] or "-",
                "paciente_nome": a["paciente_nome"],
                "destino": None,
                "destino_label": f"Alta: {a['dsc_destino'] or '-'}",
                "dsc_motivo_alta": a["dsc_motivo_alta"],
                "data_alta": a["dat_alta"],
                "horas_uteis": a["horas_uteis_desde_alta"],
                "timestamp": alta_datetime,
            })

        eventos.sort(key=lambda e: e["timestamp"], reverse=True)
        ultimos = eventos[:20]
        for u in ultimos:
            u["data_hora"] = u.pop("timestamp")

        return jsonify({
            "atualizado_em": agora_local().isoformat(),
            "contadores": contadores,
            "ultimo": ultimos[0] if ultimos else None,
            "ultimos": ultimos,
        })

    # -----------------------------------------------------------
    # API - PAINEIS DE MONITORAMENTO (quantidade por status e analises por usuario)
    # -----------------------------------------------------------
    def montar_resumo_status_prontuarios():
        status_rows = db.query("SELECT status_atual, COUNT(*) AS total FROM prontuarios GROUP BY status_atual")
        status_mapa = {r["status_atual"]: r["total"] for r in status_rows}
        return [
            {"status": chave, "label": STATUS_LABEL.get(chave, chave), "total": status_mapa.get(chave, 0)}
            for chave in FLUXO_ORDEM
        ]

    def periodo_painel_monitoramento():
        """(data_inicio, data_fim) do filtro do Monitoramento: os parametros
        da query string, ou os ultimos 30 dias por padrao."""
        hoje = agora_local().date()
        data_inicio = v.data_iso(request.args.get("data_inicio"), "data inicial") or (hoje - timedelta(days=30))
        data_fim = v.data_iso(request.args.get("data_fim"), "data final") or hoje
        return data_inicio, data_fim

    def buscar_usuarios_analise(etapa, data_inicio, data_fim):
        """Totais por usuario DENTRO DO PERIODO: "em analise" conta quem
        abriu analise no periodo e ainda nao terminou; "analisados" conta
        quem terminou (data_fim) dentro do periodo."""
        return db.query("""
            SELECT u.nome,
                   COUNT(*) FILTER (WHERE ap.data_inicio::date BETWEEN %s AND %s
                                           AND ap.data_fim IS NULL) AS em_analise,
                   COUNT(*) FILTER (WHERE ap.data_fim::date BETWEEN %s AND %s) AS analisados
            FROM analises_prontuario ap
            JOIN usuarios u ON u.id = ap.usuario_id
            WHERE ap.etapa = %s
            GROUP BY u.nome
            ORDER BY u.nome
        """, (data_inicio, data_fim, data_inicio, data_fim, etapa))

    def buscar_analisados_por_dia(etapa, data_inicio, data_fim):
        """Quantidade de analises concluidas (data_fim) por dia e por
        usuario, dentro do periodo - para o grafico de barras empilhadas
        (uma faixa por usuario) com uma linha de total por dia."""
        return db.query("""
            SELECT to_char(ap.data_fim, 'YYYY-MM-DD') AS dia, u.nome AS usuario,
                   COUNT(*) AS total
            FROM analises_prontuario ap
            JOIN usuarios u ON u.id = ap.usuario_id
            WHERE ap.etapa = %s AND ap.data_fim::date BETWEEN %s AND %s
            GROUP BY dia, usuario
            ORDER BY dia, usuario
        """, (etapa, data_inicio, data_fim))

    def buscar_producao_usuarios_contas_medicas(data_inicio, data_fim):
        """Producao por usuario em Contas Medicas. "em_analise" e a carteira
        ATUAL (nao depende do periodo): prontuarios em Faturamento, Auditoria,
        Conferencia de Nota e Digitacao atribuidos ao usuario, com a mesma
        regra de responsavel_atual_prontuario. "p_auditoria" e
        "p_conferencia_nota" tambem sao estado atual: prontuarios que o
        usuario enviou para essas etapas e que ainda estao nelas (devolvido
        ao Faturamento, volta a contar em "em_analise" de quem o tinha).
        "devolvidos", "faturados" e "nao_faturados" sao os prontuarios que ele
        moveu, no periodo, de Auditoria/Conferencia de Nota para o
        Faturamento, para Digitacao e para Nao Faturado (cada prontuario conta
        uma vez; troca de responsavel, origem = destino, nao e envio)."""
        return db.query("""
            WITH atribuidos AS (
                SELECT CASE p.status_atual
                           WHEN 'auditoria' THEN p.auditoria_analisado_usuario_id
                           WHEN 'conferencia_nota' THEN p.conferencia_nota_analisado_usuario_id
                           ELSE (SELECT m.usuario_id FROM movimentacoes m
                                 WHERE m.prontuario_id = p.id AND m.destino = p.status_atual
                                   AND (p.status_atual <> 'pronto_faturamento'
                                        OR m.origem NOT IN ('auditoria', 'conferencia_nota'))
                                 ORDER BY m.data_movimentacao DESC, m.id DESC LIMIT 1)
                       END AS usuario_id
                FROM prontuarios p
                WHERE p.status_atual IN ('pronto_faturamento', 'auditoria', 'conferencia_nota', 'digitacao')
            ), carteira AS (
                SELECT usuario_id, COUNT(*) AS em_analise FROM atribuidos GROUP BY usuario_id
            ), remetentes AS (
                SELECT p.status_atual,
                       (SELECT m.usuario_id FROM movimentacoes m
                        WHERE m.prontuario_id = p.id AND m.destino = p.status_atual
                          AND m.origem <> m.destino
                        ORDER BY m.data_movimentacao DESC, m.id DESC LIMIT 1) AS usuario_id
                FROM prontuarios p
                WHERE p.status_atual IN ('auditoria', 'conferencia_nota')
            ), aguardando AS (
                SELECT usuario_id,
                       COUNT(*) FILTER (WHERE status_atual = 'auditoria') AS p_auditoria,
                       COUNT(*) FILTER (WHERE status_atual = 'conferencia_nota') AS p_conferencia_nota
                FROM remetentes GROUP BY usuario_id
            ), envios AS (
                SELECT usuario_id,
                       COUNT(DISTINCT prontuario_id) FILTER (WHERE destino = 'pronto_faturamento') AS devolvidos,
                       COUNT(DISTINCT prontuario_id) FILTER (WHERE destino = 'digitacao') AS faturados,
                       COUNT(DISTINCT prontuario_id) FILTER (WHERE destino = 'nao_faturado') AS nao_faturados
                FROM movimentacoes
                WHERE origem <> destino
                  AND (destino IN ('digitacao', 'nao_faturado')
                       OR (destino = 'pronto_faturamento' AND origem IN ('auditoria', 'conferencia_nota')))
                  AND data_movimentacao >= %s AND data_movimentacao < %s
                GROUP BY usuario_id
            )
            SELECT u.nome, COALESCE(c.em_analise, 0) AS em_analise,
                   COALESCE(a.p_auditoria, 0) AS p_auditoria,
                   COALESCE(a.p_conferencia_nota, 0) AS p_conferencia_nota,
                   COALESCE(e.devolvidos, 0) AS devolvidos,
                   COALESCE(e.faturados, 0) AS faturados, COALESCE(e.nao_faturados, 0) AS nao_faturados
            FROM usuarios u
            LEFT JOIN carteira c ON c.usuario_id = u.id
            LEFT JOIN aguardando a ON a.usuario_id = u.id
            LEFT JOIN envios e ON e.usuario_id = u.id
            WHERE c.usuario_id IS NOT NULL OR a.usuario_id IS NOT NULL OR e.usuario_id IS NOT NULL
            ORDER BY u.nome
        """, (data_inicio, data_fim + timedelta(days=1)))

    def buscar_producao_contas_medicas_por_dia(data_inicio, data_fim):
        """Producao diaria de Contas Medicas por usuario, em prontuarios
        distintos no dia. "tipo": "digitacao" = enviados para Digitacao;
        "auditoria"/"conferencia_nota" = devolvidos ao Faturamento a partir
        dessas etapas; "faturado" = marcados como Faturado a partir da
        Digitacao. Inclui o perfil, para o grafico so dos faturistas."""
        return db.query("""
            SELECT to_char(m.data_movimentacao, 'YYYY-MM-DD') AS dia, u.nome AS usuario, u.perfil AS perfil,
                   CASE m.destino WHEN 'digitacao' THEN 'digitacao' WHEN 'finalizado' THEN 'faturado'
                        ELSE m.origem END AS tipo,
                   COUNT(DISTINCT m.prontuario_id) AS total
            FROM movimentacoes m
            JOIN usuarios u ON u.id = m.usuario_id
            WHERE ((m.destino = 'digitacao' AND m.origem <> 'digitacao')
                   OR (m.destino = 'pronto_faturamento' AND m.origem IN ('auditoria', 'conferencia_nota'))
                   OR (m.destino = 'finalizado' AND m.origem = 'digitacao'))
              AND m.data_movimentacao >= %s AND m.data_movimentacao < %s
            GROUP BY 1, 2, 3, 4
            ORDER BY 1, 2, 4
        """, (data_inicio, data_fim + timedelta(days=1)))

    def buscar_envios_contas_medicas_por_dia(data_inicio, data_fim):
        """Prontuarios enviados pelo SOP para Contas Medicas por dia do envio
        (dentro do periodo), separados em entrega confirmada e nao
        confirmada. A confirmacao so existe no estado atual do prontuario
        (recebido_contas_medicas_em, zerado a cada nova chegada), entao um
        envio e "nao confirmado" quando e a ultima movimentacao do
        prontuario, ele continua em contas_medicas e a entrega nao foi
        confirmada; se o prontuario ja seguiu no fluxo depois do envio, o
        envio conta como recebido."""
        return db.query("""
            SELECT to_char(e.data_movimentacao, 'YYYY-MM-DD') AS dia,
                   COUNT(*) FILTER (WHERE NOT e.pendente) AS confirmados,
                   COUNT(*) FILTER (WHERE e.pendente) AS nao_confirmados
            FROM (
                SELECT m.data_movimentacao,
                       (p.status_atual = 'contas_medicas'
                        AND p.recebido_contas_medicas_em IS NULL
                        AND NOT EXISTS (SELECT 1 FROM movimentacoes m2
                                        WHERE m2.prontuario_id = m.prontuario_id AND m2.id > m.id)
                       ) AS pendente
                FROM movimentacoes m
                JOIN prontuarios p ON p.id = m.prontuario_id
                WHERE m.destino = 'contas_medicas' AND m.origem = 'sop'
                  AND m.data_movimentacao >= %s AND m.data_movimentacao < %s
            ) e
            GROUP BY dia
            ORDER BY dia
        """, (data_inicio, data_fim + timedelta(days=1)))

    @app.route("/api/painel-monitoramento-sop/envios-contas-medicas", methods=["GET"])
    @login_required
    def api_relatorio_envios_contas_medicas():
        """Relatorio dos prontuarios enviados pelo SOP para Contas Medicas
        em um dia (?data=AAAA-MM-DD, padrao hoje), um por envio. "Recebido
        por/em" vem da confirmacao de entrega, que so existe no estado atual
        do prontuario (zerada a cada nova chegada em contas_medicas): so e
        preenchida quando este envio e a ultima chegada do prontuario em
        Contas Medicas."""
        dia = v.data_iso(request.args.get("data"), "data") or agora_local().date()
        rows = db.query("""
            SELECT p.id, p.numero_prontuario, p.paciente_nome, p.data_internacao, p.data_alta,
                   p.destino, p.integra_isn_internacao, p.integra_isn_internacao_leito,
                   ue.nome AS enviado_por, m.data_movimentacao AS enviado_em,
                   CASE WHEN e.ultima THEN ur.nome END AS recebido_por,
                   CASE WHEN e.ultima THEN p.recebido_contas_medicas_em END AS recebido_em
            FROM movimentacoes m
            JOIN prontuarios p ON p.id = m.prontuario_id
            LEFT JOIN usuarios ue ON ue.id = m.usuario_id
            LEFT JOIN usuarios ur ON ur.id = p.recebido_contas_medicas_usuario_id
            CROSS JOIN LATERAL (
                SELECT NOT EXISTS (SELECT 1 FROM movimentacoes m2
                                   WHERE m2.prontuario_id = m.prontuario_id
                                     AND m2.destino = 'contas_medicas' AND m2.id > m.id) AS ultima
            ) e
            WHERE m.destino = 'contas_medicas' AND m.origem = 'sop'
              AND m.data_movimentacao >= %s AND m.data_movimentacao < %s
            ORDER BY m.data_movimentacao, m.id
        """, (dia, dia + timedelta(days=1)))
        anexar_isn_internacao(rows)
        for r in rows:
            for campo in ("integra_isn_internacao", "integra_isn_internacao_leito"):
                r.pop(campo, None)
        return jsonify({"data": dia.isoformat(), "prontuarios": rows})

    @app.route("/api/painel-monitoramento-sop", methods=["GET"])
    @login_required
    def api_painel_monitoramento_sop():
        data_inicio, data_fim = periodo_painel_monitoramento()
        return jsonify({
            "por_status": montar_resumo_status_prontuarios(),
            "usuarios": buscar_usuarios_analise("sop", data_inicio, data_fim),
            "por_dia": buscar_analisados_por_dia("sop", data_inicio, data_fim),
            "envios_contas_medicas": buscar_envios_contas_medicas_por_dia(data_inicio, data_fim),
            "data_inicio": data_inicio.isoformat(), "data_fim": data_fim.isoformat(),
        })

    @app.route("/api/painel-monitoramento-contas-medicas", methods=["GET"])
    @login_required
    def api_painel_monitoramento_contas_medicas():
        data_inicio, data_fim = periodo_painel_monitoramento()
        return jsonify({
            "por_status": montar_resumo_status_prontuarios(),
            "usuarios": buscar_producao_usuarios_contas_medicas(data_inicio, data_fim),
            "por_dia": buscar_producao_contas_medicas_por_dia(data_inicio, data_fim),
            "data_inicio": data_inicio.isoformat(), "data_fim": data_fim.isoformat(),
        })

    # -----------------------------------------------------------
    # Contexto global para os templates
    # -----------------------------------------------------------
    @app.context_processor
    def inject_globals():
        if session.get("perfil") == "admin":
            paginas_permitidas = [chave for chave, _ in PAGINAS_SELECIONAVEIS]
            sessoes_permitidas = [chave for lista in SESSOES_SELECIONAVEIS.values() for chave, _ in lista]
        else:
            paginas_permitidas = session.get("paginas_permitidas") or []
            sessoes_permitidas = sessoes_efetivas_permitidas(session.get("sessoes_permitidas") or [])
        return {
            "usuario_nome": session.get("nome"),
            "usuario_perfil": session.get("perfil"),
            "paginas_permitidas": paginas_permitidas,
            "sessoes_permitidas": sessoes_permitidas,
            "somente_leitura": bool(session.get("somente_leitura")),
            "abas_cadastros": abas_cadastros_permitidas(paginas_permitidas, session.get("perfil")),
            "paginas_cadastros": PAGINAS_CADASTROS,
            "status_label": STATUS_LABEL,
            "ambiente_homolog": os.environ.get("AMBIENTE", "").strip().lower() == "homolog",
            "url_homologacao": _url_homologacao(),
            "logo_paginas": os.environ.get("LOGO_PAGINAS_ARQUIVO", "").strip() or "logo-hm-nova.png",
            "logo_carregamento": os.environ.get("LOGO_CARREGAMENTO_ARQUIVO", "").strip() or "logo-hm-nova.png",
        }


app = create_app()

if __name__ == "__main__":
    # O modo debug do Flask abre um console Python no navegador quando ocorre
    # um erro: so liga com FLASK_DEBUG=1 e, nesse caso, apenas nesta maquina.
    modo_debug = os.environ.get("FLASK_DEBUG", "").strip().lower() in ("1", "true")
    app.run(debug=modo_debug, host="127.0.0.1" if modo_debug else "0.0.0.0", port=5500)
