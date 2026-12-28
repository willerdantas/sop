/**
 * sigtap.js - aba "Consulta SIGTAP" da pagina Procedimentos (Cadastros).
 * Consulta a Tabela Unificada SIGTAP no banco de procedimentos (ver
 * sigtap.py): filtros por competencia, grupo, sub-grupo e forma de
 * organizacao, busca por codigo ou nome e o detalhe do procedimento
 * (atributos, valores, descricao e as relacoes: CID, CBO, habilitacao...).
 * Os procedimentos dos prontuarios (Contas Medicas) sao buscados nesta
 * mesma tabela (ver analise_c_medicas.js).
 *
 * Tambem e usado pela aba flutuante (canto inferior direito, base.html):
 * fica todo dentro de uma funcao para nao colidir com os nomes globais das
 * outras paginas e so inicia ao abrir a aba (iniciarConsultaSigtap).
 */
(function () {
"use strict";

const SIGTAP = { filtros: null, pagina: 1, codigoAberto: null, iniciado: false };

/** Liga os filtros e carrega a consulta (uma vez so). */
function iniciarConsultaSigtap() {
  if (SIGTAP.iniciado || !document.getElementById("painel-sigtap")) return;
  SIGTAP.iniciado = true;
  carregarFiltrosSigtap();

  document.getElementById("sigtap-competencia").addEventListener("change", (ev) => {
    carregarFiltrosSigtap(ev.target.value);
  });
  document.getElementById("sigtap-grupo").addEventListener("change", () => {
    preencherSubgrupos();
    preencherFormas();
    buscarSigtap(1);
  });
  document.getElementById("sigtap-subgrupo").addEventListener("change", () => {
    preencherFormas();
    buscarSigtap(1);
  });
  document.getElementById("sigtap-forma").addEventListener("change", () => buscarSigtap(1));
  let timer;
  document.getElementById("sigtap-busca").addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => buscarSigtap(1), 300);
  });
  // Limpar: volta grupo/sub-grupo/forma/busca ao inicio e a competencia
  // para a mais recente (a primeira da lista), e fecha o detalhe aberto.
  const limpar = document.getElementById("btn-sigtap-limpar");
  if (limpar) limpar.addEventListener("click", () => {
    clearTimeout(timer);
    document.getElementById("sigtap-busca").value = "";
    document.getElementById("sigtap-grupo").value = "";
    document.getElementById("sigtap-detalhe").style.display = "none";
    SIGTAP.codigoAberto = null;
    const comp = document.getElementById("sigtap-competencia");
    const maisRecente = comp.options.length ? comp.options[0].value : "";
    if (comp.value !== maisRecente) {
      carregarFiltrosSigtap(maisRecente);  // recarrega as listas e a busca
      return;
    }
    preencherSubgrupos();
    preencherFormas();
    buscarSigtap(1);
  });
  document.getElementById("btn-sigtap-anterior").addEventListener("click", () => buscarSigtap(SIGTAP.pagina - 1));
  document.getElementById("btn-sigtap-proxima").addEventListener("click", () => buscarSigtap(SIGTAP.pagina + 1));

  document.getElementById("tbody-sigtap").addEventListener("click", (ev) => {
    const linha = ev.target.closest("tr[data-codigo]");
    if (linha) abrirDetalheSigtap(linha.dataset.codigo);
  });
  document.getElementById("tbody-sigtap").addEventListener("keydown", (ev) => {
    const linha = ev.target.closest("tr[data-codigo]");
    if (linha && ev.key === "Enter") abrirDetalheSigtap(linha.dataset.codigo);
  });
  document.getElementById("sigtap-detalhe").addEventListener("click", (ev) => {
    if (ev.target.closest("#btn-sigtap-fechar")) {
      document.getElementById("sigtap-detalhe").style.display = "none";
      SIGTAP.codigoAberto = null;
      marcarLinhaAberta();
    }
  });
}

/** Aba flutuante: o botao (folha de papel) abre/fecha o painel com a
 * consulta; a consulta so carrega na primeira abertura. Esc fecha. */
function configurarAbaFlutuante() {
  const botao = document.getElementById("btn-sigtap-flutuante");
  const painel = document.getElementById("sigtap-flutuante");
  if (!botao || !painel || botao.dataset.ligado) return;
  botao.dataset.ligado = "1";  // liga uma vez so
  const abrir = (aberto) => {
    painel.hidden = !aberto;
    botao.setAttribute("aria-expanded", String(aberto));
    botao.classList.toggle("ativo", aberto);
    if (aberto) {
      iniciarConsultaSigtap();
      const busca = document.getElementById("sigtap-busca");
      if (busca) busca.focus();
    }
  };
  botao.addEventListener("click", () => abrir(painel.hidden));
  painel.addEventListener("click", (ev) => {
    if (ev.target.closest("#btn-sigtap-flutuante-fechar")) { abrir(false); botao.focus(); }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !painel.hidden) { abrir(false); botao.focus(); }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  configurarAbaFlutuante();
  configurarAbasSigtap();
  // Pagina Procedimentos: a consulta ja aparece aberta.
  if (!document.getElementById("sigtap-flutuante")) iniciarConsultaSigtap();
});

/* ---------------------------------------------------------------
 * Abas Procedimentos | Compatibilidades
 * --------------------------------------------------------------- */
const COMPAT = { pagina: 1, iniciado: false, seq: 0 };

/** Troca entre as abas (clique e setas esquerda/direita). A aba
 * Compatibilidades so liga os filtros na primeira vez que abre. */
function configurarAbasSigtap() {
  const abas = [...document.querySelectorAll("[data-aba-sigtap]")];
  if (!abas.length) return;
  const mostrar = (nome) => {
    abas.forEach((aba) => {
      const ativa = aba.dataset.abaSigtap === nome;
      aba.classList.toggle("ativa", ativa);
      aba.setAttribute("aria-selected", String(ativa));
      aba.tabIndex = ativa ? 0 : -1;
      const painel = document.getElementById(aba.getAttribute("aria-controls"));
      if (painel) painel.hidden = !ativa;
    });
    if (nome === "compatibilidades") {
      iniciarCompatibilidades();
      document.getElementById("compat-busca").focus();
    }
  };
  abas.forEach((aba, i) => {
    aba.addEventListener("click", () => mostrar(aba.dataset.abaSigtap));
    aba.addEventListener("keydown", (ev) => {
      if (ev.key !== "ArrowRight" && ev.key !== "ArrowLeft") return;
      const proxima = abas[(i + (ev.key === "ArrowRight" ? 1 : abas.length - 1)) % abas.length];
      proxima.focus();
      mostrar(proxima.dataset.abaSigtap);
    });
  });
}

function iniciarCompatibilidades() {
  if (COMPAT.iniciado || !document.getElementById("painel-compatibilidades")) return;
  COMPAT.iniciado = true;
  let timer;
  const busca = document.getElementById("compat-busca");
  busca.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => buscarCompatibilidades(1), 350);
  });
  busca.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { clearTimeout(timer); buscarCompatibilidades(1); }
  });
  document.getElementById("compat-tipo").addEventListener("change", () => buscarCompatibilidades(1));
  document.getElementById("btn-compat-limpar").addEventListener("click", () => {
    clearTimeout(timer);
    busca.value = "";
    document.getElementById("compat-tipo").value = "";
    buscarCompatibilidades(1);
    busca.focus();
  });
  document.getElementById("btn-compat-anterior").addEventListener("click", () => buscarCompatibilidades(COMPAT.pagina - 1));
  document.getElementById("btn-compat-proxima").addEventListener("click", () => buscarCompatibilidades(COMPAT.pagina + 1));
}

/** "Rotulo: 0303010037 - NOME" de um dos lados da compatibilidade. */
function linhaProcedimentoCompat(rotulo, codigo, nome) {
  const valor = [codigo, nome].filter(Boolean).join(" - ") || "-";
  return `<div><span class="compat-rotulo">${esc(rotulo)}:</span> <span class="compat-valor">${esc(valor)}</span></div>`;
}

function cartaoCompatibilidade(c) {
  const quantidade = c.quantidade === null || c.quantidade === undefined ? "-" : c.quantidade;
  return `
    <div class="compat-item">
      ${linhaProcedimentoCompat(c.principal_registro || "Procedimento Principal", c.principal_codigo, c.principal_nome)}
      ${linhaProcedimentoCompat(c.compativel_registro || "Procedimento Compatível", c.compativel_codigo, c.compativel_nome)}
      <div><span class="compat-rotulo">Tipo:</span> <span class="compat-valor">${esc(c.tipo_rotulo || "-")}</span>
        - <span class="compat-rotulo">Quantidade:</span> <span class="compat-valor">${esc(quantidade)}</span></div>
    </div>`;
}

async function buscarCompatibilidades(pagina) {
  const lista = document.getElementById("lista-compatibilidades");
  const contador = document.getElementById("compat-contador");
  const aviso = document.getElementById("compat-indisponivel");
  const termo = document.getElementById("compat-busca").value.trim();
  const params = new URLSearchParams({ q: termo, tipo: document.getElementById("compat-tipo").value, pagina: String(pagina || 1) });
  // So a busca mais recente atualiza a tela (digitacao rapida, Limpar).
  const seq = ++COMPAT.seq;
  if (!termo) {
    lista.innerHTML = "";
    contador.textContent = "Digite o código ou o nome do procedimento.";
    atualizarControlesPaginacao("compat", 1, 1);
    aviso.style.display = "none";
    return;
  }
  contador.textContent = "Consultando...";
  try {
    const dados = await apiFetch(`/api/sigtap/compatibilidades?${params}`);
    if (seq !== COMPAT.seq) return;
    aviso.style.display = "none";
    COMPAT.pagina = dados.pagina;
    atualizarControlesPaginacao("compat", dados.pagina, dados.paginas);
    if (dados.aviso) {
      contador.textContent = dados.aviso;
      lista.innerHTML = "";
      return;
    }
    contador.textContent = `${dados.total} compatibilidade(s)`;
    lista.innerHTML = dados.itens.length
      ? dados.itens.map(cartaoCompatibilidade).join("")
      : `<p class="vazio-estado">Nenhuma compatibilidade encontrada.</p>`;
  } catch (e) {
    if (seq !== COMPAT.seq) return;
    lista.innerHTML = "";
    contador.textContent = "-";
    aviso.textContent = `Consulta de compatibilidades indisponível: ${e.message}`;
    aviso.style.display = "";
    atualizarControlesPaginacao("compat", 1, 1);
  }
}

function mostrarIndisponivel(mensagem) {
  const aviso = document.getElementById("sigtap-indisponivel");
  aviso.textContent = mensagem
    ? `Consulta SIGTAP indisponível: ${mensagem} Confira o banco de procedimentos em Configuração do Banco.`
    : "";
  aviso.style.display = mensagem ? "" : "none";
}

function opcoes(lista, chave, vazio) {
  return `<option value="">${esc(vazio)}</option>` + lista.map((item) =>
    `<option value="${esc(item[chave])}">${esc(item[chave])} - ${esc(item.nome || "")}</option>`).join("");
}

async function carregarFiltrosSigtap(competencia = "") {
  const url = `/api/sigtap/filtros${competencia ? `?competencia=${encodeURIComponent(competencia)}` : ""}`;
  try {
    const dados = await apiFetchMaisRecente("sigtap-filtros", url);
    if (!dados) return;
    mostrarIndisponivel("");
    SIGTAP.filtros = dados;
    const selComp = document.getElementById("sigtap-competencia");
    selComp.innerHTML = dados.competencias.length
      ? dados.competencias.map((c) => `<option value="${esc(c.valor)}">${esc(c.rotulo)}</option>`).join("")
      : `<option value="">Única</option>`;
    selComp.value = dados.competencia || "";
    const selGrupo = document.getElementById("sigtap-grupo");
    const grupoAnterior = selGrupo.value;
    selGrupo.innerHTML = opcoes(dados.grupos, "co_grupo", "Todos");
    if (dados.grupos.some((g) => g.co_grupo === grupoAnterior)) selGrupo.value = grupoAnterior;
    preencherSubgrupos();
    preencherFormas();
    buscarSigtap(1);
    if (SIGTAP.codigoAberto) abrirDetalheSigtap(SIGTAP.codigoAberto);
  } catch (e) {
    mostrarIndisponivel(e.message);
    document.getElementById("tbody-sigtap").innerHTML =
      `<tr><td colspan="5" class="vazio-estado">Consulta SIGTAP indisponível.</td></tr>`;
    document.getElementById("sigtap-contador").textContent = "-";
  }
}

function preencherSubgrupos() {
  const grupo = document.getElementById("sigtap-grupo").value;
  const sel = document.getElementById("sigtap-subgrupo");
  const lista = grupo ? SIGTAP.filtros.subgrupos.filter((s) => s.co_grupo === grupo) : [];
  sel.innerHTML = opcoes(lista, "co_sub_grupo", "Todos");
  sel.disabled = !grupo;
}

function preencherFormas() {
  const grupo = document.getElementById("sigtap-grupo").value;
  const subgrupo = document.getElementById("sigtap-subgrupo").value;
  const sel = document.getElementById("sigtap-forma");
  const lista = grupo && subgrupo
    ? SIGTAP.filtros.formas.filter((f) => f.co_grupo === grupo && f.co_sub_grupo === subgrupo) : [];
  sel.innerHTML = opcoes(lista, "co_forma_organizacao", "Todas");
  sel.disabled = !(grupo && subgrupo);
}

function parametrosBusca(pagina) {
  const p = new URLSearchParams();
  const valores = {
    competencia: document.getElementById("sigtap-competencia").value,
    grupo: document.getElementById("sigtap-grupo").value,
    subgrupo: document.getElementById("sigtap-subgrupo").value,
    forma: document.getElementById("sigtap-forma").value,
    q: document.getElementById("sigtap-busca").value.trim(),
    pagina,
  };
  Object.entries(valores).forEach(([k, v]) => { if (v) p.set(k, v); });
  return p.toString();
}

async function buscarSigtap(pagina) {
  const tbody = document.getElementById("tbody-sigtap");
  try {
    const dados = await apiFetchMaisRecente("sigtap-busca", `/api/sigtap/procedimentos?${parametrosBusca(pagina)}`);
    if (!dados) return;
    SIGTAP.pagina = dados.pagina;
    atualizarControlesPaginacao("sigtap", dados.pagina, dados.total_paginas);
    document.getElementById("sigtap-contador").textContent = `${dados.total} procedimento(s)`;
    if (!dados.itens.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Nenhum procedimento encontrado.</td></tr>`;
      return;
    }
    tbody.innerHTML = dados.itens.map((p) => `
      <tr class="linha-clicavel" tabindex="0" data-codigo="${esc(p.codigo)}">
        <td><strong>${esc(p.codigo_formatado)}</strong></td>
        <td>${esc(p.nome)}</td>
        <td>${esc(p.complexidade || "-")}</td>
        <td style="text-align:right;">${esc(p.valor_sa || "-")}</td>
        <td style="text-align:right;">${esc(p.total_hospitalar || "-")}</td>
      </tr>`).join("");
    marcarLinhaAberta();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Erro na consulta: ${esc(e.message)}</td></tr>`;
    document.getElementById("sigtap-contador").textContent = "-";
  }
}

function marcarLinhaAberta() {
  document.querySelectorAll("#tbody-sigtap tr[data-codigo]").forEach((tr) => {
    tr.classList.toggle("linha-selecionada", tr.dataset.codigo === SIGTAP.codigoAberto);
  });
}

function blocoLista(titulo, itens) {
  if (!itens.length) return "";
  return `
    <h4 class="sigtap-subtitulo">${esc(titulo)}</h4>
    <dl class="sigtap-atributos">
      ${itens.map((a) => `<div><dt>${esc(a.rotulo)}</dt><dd>${esc(a.valor || "-")}</dd></div>`).join("")}
    </dl>`;
}

/** Categoria "Atributos Complementares": fechada, mostra a lista (um por
 * linha) ao clicar. */
function blocoAtributosComplementares(lista) {
  if (!lista || !lista.length) return "";
  return `
    <details class="secao-recolhivel sigtap-complementares" style="margin-top:18px;">
      <summary><strong>Atributos Complementares</strong> &middot; ${lista.length}</summary>
      <ul class="sigtap-lista-complementares">
        ${lista.map((nome) => `<li>${esc(nome)}</li>`).join("")}
      </ul>
    </details>`;
}

function blocoSecao(secao) {
  const cabecalho = secao.colunas.map((c) => `<th>${esc(c.rotulo)}</th>`).join("");
  const linhas = secao.linhas.map((l) =>
    `<tr>${secao.colunas.map((c) => `<td>${esc(l[c.chave] ?? "-")}</td>`).join("")}</tr>`).join("");
  return `
    <details class="secao-recolhivel" style="margin-bottom:10px;">
      <summary><strong>${esc(secao.titulo)}</strong> &middot; ${secao.linhas.length}${secao.truncado ? "+" : ""} registro(s)</summary>
      <div class="tabela-wrap" style="margin-top:10px;">
        <table class="tabela-padrao"><thead><tr>${cabecalho}</tr></thead><tbody>${linhas}</tbody></table>
      </div>
      ${secao.truncado ? `<p class="texto-suave">Mostrando os primeiros ${secao.linhas.length} registros.</p>` : ""}
    </details>`;
}

async function abrirDetalheSigtap(codigo) {
  SIGTAP.codigoAberto = codigo;
  marcarLinhaAberta();
  const card = document.getElementById("sigtap-detalhe");
  card.style.display = "";
  card.innerHTML = `<p class="vazio-estado">Carregando o procedimento...</p>`;
  const competencia = document.getElementById("sigtap-competencia").value;
  const url = `/api/sigtap/procedimentos/${encodeURIComponent(codigo)}${competencia ? `?competencia=${encodeURIComponent(competencia)}` : ""}`;
  try {
    const p = await apiFetchMaisRecente("sigtap-detalhe", url);
    if (!p) return;
    card.innerHTML = `
      <div class="flex-entre">
        <div>
          <h3 style="margin-bottom:2px;">${esc(p.codigo_formatado)} - ${esc(p.nome)}</h3>
          ${p.competencia_rotulo ? `<span class="texto-suave">Competência ${esc(p.competencia_rotulo)}</span>` : ""}
        </div>
        <div class="acoes-linha">
          <button type="button" class="btn btn-ghost btn-sm" id="btn-sigtap-fechar">Fechar</button>
        </div>
      </div>
      ${blocoLista("Atributos", p.atributos)}
      ${blocoAtributosComplementares(p.atributos_complementares)}
      ${blocoLista("Valores", p.valores)}
      ${p.descricao ? `<h4 class="sigtap-subtitulo">Descrição</h4><p class="sigtap-descricao">${esc(p.descricao)}</p>` : ""}
      ${p.secoes.length ? `<h4 class="sigtap-subtitulo">Relacionamentos</h4>${p.secoes.map(blocoSecao).join("")}` : ""}`;
    card.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) {
    card.innerHTML = `<p class="vazio-estado">Não foi possível abrir o procedimento: ${esc(e.message)}</p>
      <button type="button" class="btn btn-ghost btn-sm" id="btn-sigtap-fechar">Fechar</button>`;
  }
}
})();
