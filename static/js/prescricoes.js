/**
 * prescricoes.js - catalogo de palavras-chave usadas para sinalizar, por
 * substring (sem diferenciar caixa), itens de prescricao para faturamento
 * na analise de Contas Medicas e no relatorio de auditoria.
 */

document.addEventListener("DOMContentLoaded", () => {
  carregar();

  document.getElementById("btn-nova-palavra-chave").addEventListener("click", () => {
    const form = document.getElementById("form-palavra-chave-prescricao");
    form.reset();
    form.querySelector('[name="id"]').value = "";
    document.getElementById("titulo-modal-palavra-chave-prescricao").textContent = "Nova Palavra-chave";
    abrirModal("modal-palavra-chave-prescricao");
  });

  document.getElementById("form-palavra-chave-prescricao").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const dados = Object.fromEntries(new FormData(form).entries());
    const id = dados.id;
    delete dados.id;

    try {
      if (id) {
        await apiFetch(`/api/palavras-chave-prescricao/${id}`, { method: "PUT", body: JSON.stringify({ ...dados, ativo: true }) });
      } else {
        await apiFetch("/api/palavras-chave-prescricao", { method: "POST", body: JSON.stringify(dados) });
      }
      fecharModal("modal-palavra-chave-prescricao");
      carregar();
    } catch (e) {
      alert(e.message);
    }
  });
});

async function carregar() {
  const tbody = document.getElementById("tbody-palavras-chave-prescricao");
  try {
    const lista = await apiFetch("/api/palavras-chave-prescricao");
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="vazio-estado">Nenhuma palavra-chave cadastrada.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td><strong>${esc(p.palavra)}</strong></td>
        <td>${esc(p.codigo || "-")}</td>
        <td>${p.ativo ? '<span class="badge badge-ok">Ativa</span>' : '<span class="badge badge-pendencia">Inativa</span>'}</td>
        <td class="acoes-linha">
          <button class="btn btn-outline btn-sm" onclick='editarPalavraChave(${argJs(p)})'>Editar</button>
          ${p.ativo
            ? `<button class="btn btn-perigo btn-sm" onclick="excluirPalavraChave(${esc(p.id)})">Desativar</button>`
            : `<button class="btn btn-primario btn-sm" onclick="ativarPalavraChave(${esc(p.id)})">Ativar</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function editarPalavraChave(palavra) {
  const form = document.getElementById("form-palavra-chave-prescricao");
  form.reset();
  form.querySelector('[name="id"]').value = palavra.id;
  form.querySelector('[name="palavra"]').value = palavra.palavra || "";
  form.querySelector('[name="codigo"]').value = palavra.codigo || "";
  document.getElementById("titulo-modal-palavra-chave-prescricao").textContent = "Editar Palavra-chave";
  abrirModal("modal-palavra-chave-prescricao");
}

async function excluirPalavraChave(id) {
  if (!confirm("Desativar esta palavra-chave?")) return;
  try {
    await apiFetch(`/api/palavras-chave-prescricao/${id}`, { method: "DELETE" });
    carregar();
  } catch (e) {
    alert(e.message);
  }
}

async function ativarPalavraChave(id) {
  if (!confirm("Ativar esta palavra-chave?")) return;
  try {
    await apiFetch(`/api/palavras-chave-prescricao/${id}/ativar`, { method: "POST" });
    carregar();
  } catch (e) {
    alert(e.message);
  }
}
