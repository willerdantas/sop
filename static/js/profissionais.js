/**
 * profissionais.js - consulta dos profissionais do sistema hospitalar
 * (t_profissional), com busca local. So o CNS (um) e os CBOs (varios) sao
 * editados aqui; cada CBO aparece em uma linha da consulta.
 */

const LIMITE_LINHAS = 500;
const FORMATO_CBO = /^[0-9A-Z]{6}$/;
let PROFISSIONAIS = [];
let profissionalEmEdicao = null;
let cbosEmEdicao = [];

document.addEventListener("DOMContentLoaded", () => {
  carregar();
  document.getElementById("busca-profissional").addEventListener("input", renderizar);
  document.getElementById("tbody-profissionais").addEventListener("click", (ev) => {
    const botao = ev.target.closest(".btn-editar-profissional");
    if (botao) editarProfissional(botao.dataset.isn);
  });
  const form = document.getElementById("form-profissional");
  // CNS: so numeros; CBO: letras e numeros, em maiusculas.
  form.addEventListener("input", (ev) => {
    const alvo = ev.target;
    alvo.value = alvo.id === "profissional-cbo"
      ? alvo.value.replace(/[^0-9a-z]/gi, "").toUpperCase()
      : alvo.value.replace(/\D/g, "");
  });
  // Enter no campo do CBO adiciona o CBO (nao salva o formulario).
  document.getElementById("profissional-cbo").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      adicionarCboDigitado();
    }
  });
  document.getElementById("btn-adicionar-cbo").addEventListener("click", adicionarCboDigitado);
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
  cbosEmEdicao = [...(cbos || [])];
  renderizarCbosEdicao();
  abrirModal("modal-profissional");
}

function renderizarCbosEdicao() {
  const lista = document.getElementById("lista-cbos-profissional");
  lista.innerHTML = cbosEmEdicao.length
    ? cbosEmEdicao.map((c) => `
      <li class="item-cbo-profissional" style="display:inline-flex;align-items:center;gap:4px;border:1px solid #D5DADD;border-radius:4px;padding:2px 4px 2px 8px;">
        <span>${esc(c)}</span>
        <button type="button" class="btn btn-ghost btn-sm btn-remover-cbo" data-cbo="${esc(c)}" title="Remover o CBO ${esc(c)}" aria-label="Remover o CBO ${esc(c)}">×</button>
      </li>`).join("")
    : `<li class="texto-suave">Nenhum CBO cadastrado.</li>`;
}

/** Passa o CBO digitado para a lista; false se ele estiver invalido. */
function adicionarCboDigitado() {
  const campo = document.getElementById("profissional-cbo");
  const cbo = campo.value.trim().toUpperCase();
  if (!cbo) return true;
  if (!FORMATO_CBO.test(cbo)) {
    alert("O CBO deve ter 6 caracteres (letras e números).");
    campo.focus();
    return false;
  }
  if (!cbosEmEdicao.includes(cbo)) cbosEmEdicao.push(cbo);
  campo.value = "";
  renderizarCbosEdicao();
  return true;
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
    Object.assign(profissionalEmEdicao, { cns: salvo.cns, cbos: salvo.cbos });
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

function renderizar() {
  const tbody = document.getElementById("tbody-profissionais");
  const termo = normalizar(document.getElementById("busca-profissional").value.trim());
  const todas = linhasDaConsulta();
  const filtradas = termo
    ? todas.filter(({ p, cbo }) => normalizar(`${p.nome} ${p.conselho || ""} ${p.numero_conselho || ""} ${p.cns || ""} ${cbo || ""}`).includes(termo))
    : todas;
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
      <td>${esc(cbo || "-")}</td>
      <td class="acao-edicao"><button type="button" class="btn btn-outline btn-sm btn-editar-profissional" data-isn="${esc(p.isn_profissional)}">Editar</button></td>
    </tr>
  `).join("");
  const aviso = filtradas.length > LIMITE_LINHAS
    ? `<tr><td colspan="7" class="vazio-estado">Mostrando ${LIMITE_LINHAS} de ${filtradas.length}. Use a busca para refinar.</td></tr>`
    : "";
  tbody.innerHTML = linhas + aviso;
}
