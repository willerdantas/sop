/**
 * profissionais.js - consulta dos profissionais do sistema hospitalar
 * (t_profissional), com busca local. So o CNS e o CBO sao editados aqui.
 */

const LIMITE_LINHAS = 500;
let PROFISSIONAIS = [];
let profissionalEmEdicao = null;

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
  const { nome, conselho, numero_conselho: numero, cns, cbo } = profissionalEmEdicao;
  document.getElementById("texto-profissional").textContent = [nome, [conselho, numero].filter(Boolean).join(" ")].filter(Boolean).join(" · ");
  document.getElementById("profissional-cns").value = cns || "";
  document.getElementById("profissional-cbo").value = cbo || "";
  abrirModal("modal-profissional");
}

async function salvarProfissional(ev) {
  ev.preventDefault();
  try {
    const salvo = await apiFetch(`/api/profissionais/${profissionalEmEdicao.isn_profissional}`, {
      method: "PUT",
      body: JSON.stringify({
        cns: document.getElementById("profissional-cns").value,
        cbo: document.getElementById("profissional-cbo").value,
      }),
    });
    Object.assign(profissionalEmEdicao, { cns: salvo.cns, cbo: salvo.cbo });
    fecharModal("modal-profissional");
    renderizar();
  } catch (e) {
    alert(e.message);
  }
}

function normalizar(texto) {
  return String(texto || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
}

function renderizar() {
  const tbody = document.getElementById("tbody-profissionais");
  const termo = normalizar(document.getElementById("busca-profissional").value.trim());
  const filtrados = termo
    ? PROFISSIONAIS.filter((p) => normalizar(`${p.nome} ${p.conselho || ""} ${p.numero_conselho || ""} ${p.cns || ""} ${p.cbo || ""}`).includes(termo))
    : PROFISSIONAIS;
  document.getElementById("total-profissionais").textContent = filtrados.length;

  if (!filtrados.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Nenhum profissional encontrado.</td></tr>`;
    return;
  }
  const linhas = filtrados.slice(0, LIMITE_LINHAS).map((p) => `
    <tr>
      <td>${esc(p.isn_profissional ?? "-")}</td>
      <td><strong>${esc(p.nome)}</strong></td>
      <td>${esc(p.conselho || "-")}</td>
      <td>${esc(p.numero_conselho || "-")}</td>
      <td>${esc(p.cns || "-")}</td>
      <td>${esc(p.cbo || "-")}</td>
      <td class="acao-edicao"><button type="button" class="btn btn-outline btn-sm btn-editar-profissional" data-isn="${esc(p.isn_profissional)}">Editar</button></td>
    </tr>
  `).join("");
  const aviso = filtrados.length > LIMITE_LINHAS
    ? `<tr><td colspan="7" class="vazio-estado">Mostrando ${LIMITE_LINHAS} de ${filtrados.length}. Use a busca para refinar.</td></tr>`
    : "";
  tbody.innerHTML = linhas + aviso;
}
