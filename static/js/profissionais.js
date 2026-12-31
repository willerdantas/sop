/**
 * profissionais.js - consulta dos profissionais do sistema hospitalar
 * (t_profissional), com busca local. So o CNS (um) e os CBOs (varios) sao
 * editados aqui; cada CBO aparece em uma linha da consulta, com o nome da
 * ocupacao (SIGTAP, tb_ocupacao).
 */

const LIMITE_LINHAS = 500;
// CBO: 6 letras/numeros, com pelo menos um numero (um nome de 6 letras nao e codigo).
const FORMATO_CBO = /^(?=.*\d)[0-9A-Z]{6}$/;
let PROFISSIONAIS = [];
let profissionalEmEdicao = null;
let cbosEmEdicao = [];
const NOMES_CBO = {};   // CBO -> nome (SIGTAP), da lista e das sugestoes
let sugestoesCbo = [];  // ultima lista de sugestoes mostrada
let timerCbo = null;

document.addEventListener("DOMContentLoaded", () => {
  carregar();
  document.querySelectorAll(".filtro-profissional").forEach((campo) => campo.addEventListener("input", renderizar));
  document.getElementById("tbody-profissionais").addEventListener("click", (ev) => {
    const botao = ev.target.closest(".btn-editar-profissional");
    if (botao) editarProfissional(botao.dataset.isn);
  });
  const form = document.getElementById("form-profissional");
  // CNS: so numeros. O campo do CBO e livre (codigo ou nome, para a busca).
  form.addEventListener("input", (ev) => {
    if (ev.target.id === "profissional-cns") ev.target.value = ev.target.value.replace(/\D/g, "");
  });
  const campoCbo = document.getElementById("profissional-cbo");
  campoCbo.addEventListener("input", agendarSugestoesCbo);
  // Enter no campo do CBO adiciona o CBO (nao salva o formulario).
  campoCbo.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      adicionarCboDigitado();
    }
  });
  document.getElementById("btn-adicionar-cbo").addEventListener("click", adicionarCboDigitado);
  const sugestoes = document.getElementById("sugestoes-cbo");
  sugestoes.addEventListener("click", (ev) => {
    const item = ev.target.closest(".item-sugestao-cbo");
    if (item) escolherSugestaoCbo(item);
  });
  sugestoes.addEventListener("keydown", (ev) => {
    const item = ev.target.closest(".item-sugestao-cbo");
    if (item && ev.key === "Enter") {
      ev.preventDefault();
      escolherSugestaoCbo(item);
    }
  });
  document.getElementById("lista-cbos-profissional").addEventListener("click", (ev) => {
    const botao = ev.target.closest(".btn-remover-cbo");
    if (!botao) return;
    cbosEmEdicao = cbosEmEdicao.filter((c) => c !== botao.dataset.cbo);
    renderizarCbosEdicao();
  });
  form.addEventListener("submit", salvarProfissional);
});

async function carregar() {
  const tbody = document.getElementById("tbody-profissionais");
  try {
    PROFISSIONAIS = await apiFetch("/api/profissionais");
    PROFISSIONAIS.forEach((p) => Object.assign(NOMES_CBO, p.cbos_nomes || {}));
    renderizar();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function editarProfissional(isn) {
  profissionalEmEdicao = PROFISSIONAIS.find((p) => String(p.isn_profissional) === isn);
  if (!profissionalEmEdicao) return;
  const { nome, conselho, numero_conselho: numero, cns, cbos } = profissionalEmEdicao;
  document.getElementById("texto-profissional").textContent = [nome, [conselho, numero].filter(Boolean).join(" ")].filter(Boolean).join(" · ");
  document.getElementById("profissional-cns").value = cns || "";
  document.getElementById("profissional-cbo").value = "";
  fecharSugestoesCbo();
  cbosEmEdicao = [...(cbos || [])];
  renderizarCbosEdicao();
  abrirModal("modal-profissional");
}

function rotuloCbo(cbo) {
  return NOMES_CBO[cbo] ? `${cbo} - ${NOMES_CBO[cbo]}` : cbo;
}

function renderizarCbosEdicao() {
  const lista = document.getElementById("lista-cbos-profissional");
  lista.innerHTML = cbosEmEdicao.length
    ? cbosEmEdicao.map((c) => `
      <li class="item-cbo-profissional" style="display:inline-flex;align-items:center;gap:4px;border:1px solid #D5DADD;border-radius:4px;padding:2px 4px 2px 8px;">
        <span>${esc(rotuloCbo(c))}</span>
        <button type="button" class="btn btn-ghost btn-sm btn-remover-cbo" data-cbo="${esc(c)}" title="Remover o CBO ${esc(c)}" aria-label="Remover o CBO ${esc(c)}">×</button>
      </li>`).join("")
    : `<li class="texto-suave">Nenhum CBO cadastrado.</li>`;
}

function fecharSugestoesCbo() {
  clearTimeout(timerCbo);
  sugestoesCbo = [];
  const div = document.getElementById("sugestoes-cbo");
  div.hidden = true;
  div.innerHTML = "";
}

/** Sugestoes da SIGTAP (codigo ou nome) enquanto digita. */
function agendarSugestoesCbo() {
  const campo = document.getElementById("profissional-cbo");
  const div = document.getElementById("sugestoes-cbo");
  clearTimeout(timerCbo);
  sugestoesCbo = [];
  const termo = campo.value.trim();
  if (termo.length < 2) {
    div.hidden = true;
    div.innerHTML = "";
    return;
  }
  timerCbo = setTimeout(async () => {
    let html;
    try {
      const lista = await apiFetch(`/api/profissionais/cbos?q=${encodeURIComponent(termo)}`);
      if (campo.value.trim() !== termo) return;  // mudou enquanto a resposta vinha
      sugestoesCbo = lista || [];
      sugestoesCbo.forEach((o) => { if (o.nome) NOMES_CBO[o.codigo] = o.nome; });
      html = sugestoesCbo.length
        ? sugestoesCbo.map((o) => `<div class="item-resultado-medico item-sugestao-cbo" tabindex="0" data-cbo="${esc(o.codigo)}">${esc(o.codigo)} - ${esc(o.nome || "")}</div>`).join("")
        : "<div>Nenhum CBO encontrado na SIGTAP.</div>";
    } catch (e) {
      if (campo.value.trim() !== termo) return;
      html = `<div>Erro: ${esc(e.message)}</div>`;
    }
    div.innerHTML = html;
    div.hidden = false;
  }, 300);
}

function incluirCbo(cbo) {
  if (!cbosEmEdicao.includes(cbo)) cbosEmEdicao.push(cbo);
  document.getElementById("profissional-cbo").value = "";
  fecharSugestoesCbo();
  renderizarCbosEdicao();
}

function escolherSugestaoCbo(item) {
  incluirCbo(item.dataset.cbo);
}

/** Passa o CBO digitado para a lista: o codigo (6 caracteres) ou, se for
 * um nome, a primeira sugestao da SIGTAP. false se nao der. */
function adicionarCboDigitado() {
  const campo = document.getElementById("profissional-cbo");
  const texto = campo.value.trim();
  if (!texto) return true;
  const codigo = texto.replace(/[\s.\-]/g, "").toUpperCase();
  if (FORMATO_CBO.test(codigo)) {
    incluirCbo(codigo);
    return true;
  }
  if (sugestoesCbo.length) {
    incluirCbo(sugestoesCbo[0].codigo);
    return true;
  }
  alert("Escolha o CBO na lista ou digite o código (6 letras ou números).");
  campo.focus();
  return false;
}

async function salvarProfissional(ev) {
  ev.preventDefault();
  // CBO digitado sem clicar em Adicionar tambem vale.
  if (!adicionarCboDigitado()) return;
  try {
    const salvo = await apiFetch(`/api/profissionais/${profissionalEmEdicao.isn_profissional}`, {
      method: "PUT",
      body: JSON.stringify({
        cns: document.getElementById("profissional-cns").value,
        cbos: cbosEmEdicao,
      }),
    });
    Object.assign(NOMES_CBO, salvo.cbos_nomes || {});
    Object.assign(profissionalEmEdicao, { cns: salvo.cns, cbos: salvo.cbos, cbos_nomes: salvo.cbos_nomes || {} });
    fecharModal("modal-profissional");
    renderizar();
  } catch (e) {
    alert(e.message);
  }
}

function normalizar(texto) {
  return String(texto || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

/** Uma linha por CBO do profissional (sem CBO, uma linha com "-"). */
function linhasDaConsulta() {
  return PROFISSIONAIS.flatMap((p) => ((p.cbos && p.cbos.length) ? p.cbos : [null]).map((cbo) => ({ p, cbo })));
}

/** Texto de cada filtro (data-campo) da linha: nome, conselho, numero, cns
 * e cbo (codigo e nome da ocupacao). */
const TEXTO_FILTRO = {
  nome: ({ p }) => p.nome,
  conselho: ({ p }) => p.conselho,
  numero: ({ p }) => p.numero_conselho,
  cns: ({ p }) => p.cns,
  cbo: ({ cbo }) => (cbo ? `${cbo} ${NOMES_CBO[cbo] || ""}` : ""),
};

/** Os filtros preenchidos valem juntos; o nome aceita as palavras em
 * qualquer ordem, os outros sao "contem". */
function filtrosAtivos() {
  return [...document.querySelectorAll(".filtro-profissional")]
    .map((campo) => ({ campo: campo.dataset.campo, termo: normalizar(campo.value.trim()) }))
    .filter((f) => f.termo && TEXTO_FILTRO[f.campo]);
}

function linhaPassa(linha, filtros) {
  return filtros.every(({ campo, termo }) => {
    const texto = normalizar(TEXTO_FILTRO[campo](linha));
    return campo === "nome" ? termo.split(/\s+/).every((palavra) => texto.includes(palavra)) : texto.includes(termo);
  });
}

function renderizar() {
  const tbody = document.getElementById("tbody-profissionais");
  const filtros = filtrosAtivos();
  const todas = linhasDaConsulta();
  const filtradas = filtros.length ? todas.filter((linha) => linhaPassa(linha, filtros)) : todas;
  document.getElementById("total-profissionais").textContent = new Set(filtradas.map(({ p }) => p.isn_profissional)).size;

  if (!filtradas.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Nenhum profissional encontrado.</td></tr>`;
    return;
  }
  const linhas = filtradas.slice(0, LIMITE_LINHAS).map(({ p, cbo }) => `
    <tr>
      <td>${esc(p.isn_profissional ?? "-")}</td>
      <td><strong>${esc(p.nome)}</strong></td>
      <td>${esc(p.conselho || "-")}</td>
      <td>${esc(p.numero_conselho || "-")}</td>
      <td>${esc(p.cns || "-")}</td>
      <td>${cbo ? `${esc(cbo)}${NOMES_CBO[cbo] ? `<br><span class="texto-suave nome-cbo">${esc(NOMES_CBO[cbo])}</span>` : ""}` : "-"}</td>
      <td class="acao-edicao"><button type="button" class="btn btn-outline btn-sm btn-editar-profissional" data-isn="${esc(p.isn_profissional)}">Editar</button></td>
    </tr>
  `).join("");
  const aviso = filtradas.length > LIMITE_LINHAS
    ? `<tr><td colspan="7" class="vazio-estado">Mostrando ${LIMITE_LINHAS} de ${filtradas.length}. Use a busca para refinar.</td></tr>`
    : "";
  tbody.innerHTML = linhas + aviso;
}
