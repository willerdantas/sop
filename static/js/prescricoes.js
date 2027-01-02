/**
 * prescricoes.js - catalogo de palavras-chave usadas para sinalizar, por
 * substring (sem diferenciar caixa), itens de prescricao para faturamento
 * na analise de Contas Medicas e no relatorio de auditoria.
 */

document.addEventListener("DOMContentLoaded", () => {
  carregar();

  document.querySelectorAll(".aba-botao").forEach((botao) => {
    botao.addEventListener("click", () => alternarAbaPrescricoes(botao.dataset.aba));
  });

  document.getElementById("form-busca-prescricoes").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    await buscarPrescricoes();
  });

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
    dados.quebra_competencia = ev.target.querySelector('[name="quebra_competencia"]').checked;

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
      tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Nenhuma palavra-chave cadastrada.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td><strong>${esc(p.palavra)}</strong></td>
        <td>${esc(p.codigo || "-")}</td>
        <td>${p.quebra_competencia ? "Sim" : "Não"}</td>
        <td>${p.ativo ? '<span class="badge badge-ok">Ativa</span>' : '<span class="badge badge-pendencia">Inativa</span>'}</td>
        <td class="acoes-linha">
          <button class="acao-edicao btn btn-outline btn-sm" onclick='editarPalavraChave(${argJs(p)})'>Editar</button>
          ${p.ativo
            ? `<button class="acao-edicao btn btn-perigo btn-sm" onclick="excluirPalavraChave(${esc(p.id)})">Desativar</button>`
            : `<button class="acao-edicao btn btn-primario btn-sm" onclick="ativarPalavraChave(${esc(p.id)})">Ativar</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function editarPalavraChave(palavra) {
  const form = document.getElementById("form-palavra-chave-prescricao");
  form.reset();
  form.querySelector('[name="id"]').value = palavra.id;
  form.querySelector('[name="palavra"]').value = palavra.palavra || "";
  form.querySelector('[name="codigo"]').value = palavra.codigo || "";
  form.querySelector('[name="quebra_competencia"]').checked = !!palavra.quebra_competencia;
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

function alternarAbaPrescricoes(aba) {
  document.querySelectorAll(".aba-botao").forEach((botao) => {
    botao.classList.toggle("ativa", botao.dataset.aba === aba);
  });
  document.getElementById("aba-palavras-chave").style.display = aba === "palavras-chave" ? "" : "none";
  document.getElementById("aba-consulta-prescricoes").style.display = aba === "consulta-prescricoes" ? "" : "none";
}

async function buscarPrescricoes() {
  const termo = document.getElementById("input-busca-prescricoes").value.trim();
  const card = document.getElementById("card-resultado-prescricoes");
  const tbody = document.getElementById("tbody-busca-prescricoes");
  if (!termo) return;

  card.style.display = "";
  tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Buscando...</td></tr>`;
  try {
    const lista = await apiFetch(`/api/prescricoes/buscar?termo=${encodeURIComponent(termo)}`);
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Nenhuma prescrição encontrada nos últimos 90 dias com esse termo.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td>${esc(formatarData(p.dat_prescricao))}</td>
        <td><strong>${esc(p.num_prontuario || "-")}</strong></td>
        <td>${esc(p.paciente_nome || "-")}</td>
        <td>${esc(p.dsc_clinica || "-")}</td>
        <td>${esc(p.dsc_prescricao || "-")}</td>
        <td>${esc(profissionalComConselho(p.profissional_nome, p.profissional_conselho, p.profissional_num_conselho))}</td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Erro ao buscar: ${esc(e.message)}</td></tr>`;
  }
}
