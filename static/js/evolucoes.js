/**
 * evolucoes.js - catalogo de palavras-chave de evolucao (palavra + conselho
 * do profissional). Na analise de Contas Medicas, a evolucao de um
 * profissional do conselho cujo texto contenha a palavra e destacada.
 */

document.addEventListener("DOMContentLoaded", () => {
  carregarPalavrasChaveEvolucao();
  carregarConselhos();

  document.querySelectorAll(".aba-botao[data-aba]").forEach((botao) => {
    botao.addEventListener("click", () => alternarAbaEvolucoes(botao.dataset.aba));
  });

  document.getElementById("form-busca-evolucoes").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    await buscarEvolucoes();
  });

  document.getElementById("btn-nova-palavra-chave-evolucao").addEventListener("click", () => {
    const form = document.getElementById("form-palavra-chave-evolucao");
    form.reset();
    form.querySelector('[name="id"]').value = "";
    document.getElementById("titulo-modal-palavra-chave-evolucao").textContent = "Nova Palavra-chave";
    abrirModal("modal-palavra-chave-evolucao");
  });

  document.getElementById("form-palavra-chave-evolucao").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const dados = Object.fromEntries(new FormData(ev.target).entries());
    const id = dados.id;
    delete dados.id;
    dados.quebra_competencia = ev.target.querySelector('[name="quebra_competencia"]').checked;
    dados.conselho = (dados.conselho || "").trim().toUpperCase();

    try {
      if (id) {
        await apiFetch(`/api/palavras-chave-evolucao/${id}`, { method: "PUT", body: JSON.stringify({ ...dados, ativo: true }) });
      } else {
        await apiFetch("/api/palavras-chave-evolucao", { method: "POST", body: JSON.stringify(dados) });
      }
      fecharModal("modal-palavra-chave-evolucao");
      carregarPalavrasChaveEvolucao();
    } catch (e) {
      alert(e.message);
    }
  });
});

/** Sugestoes do campo Conselho (t_conselho do sistema hospitalar). Se a
 * consulta falhar, o campo continua aceitando texto livre. */
async function carregarConselhos() {
  try {
    const lista = await apiFetch("/api/conselhos");
    document.getElementById("lista-conselhos").innerHTML =
      lista.map((c) => `<option value="${esc(c)}"></option>`).join("");
  } catch (e) {
    /* sem sugestoes */
  }
}

async function carregarPalavrasChaveEvolucao() {
  const tbody = document.getElementById("tbody-palavras-chave-evolucao");
  try {
    const lista = await apiFetch("/api/palavras-chave-evolucao");
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Nenhuma palavra-chave cadastrada.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td><strong>${esc(p.conselho)}</strong></td>
        <td>${esc(p.palavra)}</td>
        <td>${esc(p.codigo || "-")}</td>
        <td>${p.quebra_competencia ? "Sim" : "Não"}</td>
        <td>${p.ativo ? '<span class="badge badge-ok">Ativa</span>' : '<span class="badge badge-pendencia">Inativa</span>'}</td>
        <td class="acoes-linha">
          <button class="acao-edicao btn btn-outline btn-sm" onclick='editarPalavraChaveEvolucao(${argJs(p)})'>Editar</button>
          ${p.ativo
            ? `<button class="acao-edicao btn btn-perigo btn-sm" onclick="desativarPalavraChaveEvolucao(${esc(p.id)})">Desativar</button>`
            : `<button class="acao-edicao btn btn-primario btn-sm" onclick="ativarPalavraChaveEvolucao(${esc(p.id)})">Ativar</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function editarPalavraChaveEvolucao(palavra) {
  const form = document.getElementById("form-palavra-chave-evolucao");
  form.reset();
  form.querySelector('[name="id"]').value = palavra.id;
  form.querySelector('[name="conselho"]').value = palavra.conselho || "";
  form.querySelector('[name="palavra"]').value = palavra.palavra || "";
  form.querySelector('[name="codigo"]').value = palavra.codigo || "";
  form.querySelector('[name="quebra_competencia"]').checked = !!palavra.quebra_competencia;
  document.getElementById("titulo-modal-palavra-chave-evolucao").textContent = "Editar Palavra-chave";
  abrirModal("modal-palavra-chave-evolucao");
}

async function desativarPalavraChaveEvolucao(id) {
  if (!confirm("Desativar esta palavra-chave?")) return;
  try {
    await apiFetch(`/api/palavras-chave-evolucao/${id}`, { method: "DELETE" });
    carregarPalavrasChaveEvolucao();
  } catch (e) {
    alert(e.message);
  }
}

async function ativarPalavraChaveEvolucao(id) {
  if (!confirm("Ativar esta palavra-chave?")) return;
  try {
    await apiFetch(`/api/palavras-chave-evolucao/${id}/ativar`, { method: "POST" });
    carregarPalavrasChaveEvolucao();
  } catch (e) {
    alert(e.message);
  }
}

function alternarAbaEvolucoes(aba) {
  document.querySelectorAll(".aba-botao[data-aba]").forEach((botao) => {
    botao.classList.toggle("ativa", botao.dataset.aba === aba);
  });
  document.getElementById("aba-palavras-chave").style.display = aba === "palavras-chave" ? "" : "none";
  document.getElementById("aba-consulta-evolucoes").style.display = aba === "consulta-evolucoes" ? "" : "none";
}

/** Consulta livre nas evolucoes do sistema hospitalar (ultimos 90 dias). O
 * trecho vem do servidor como texto e o termo e destacado montando os nos
 * (destacarPalavrasChave, main.js), sem innerHTML. */
async function buscarEvolucoes() {
  const termo = document.getElementById("input-busca-evolucoes").value.trim();
  const conselho = document.getElementById("input-busca-evolucoes-conselho").value.trim().toUpperCase();
  const card = document.getElementById("card-resultado-evolucoes");
  const tbody = document.getElementById("tbody-busca-evolucoes");
  if (!termo) return;

  card.style.display = "";
  tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Buscando...</td></tr>`;
  try {
    const params = new URLSearchParams({ termo });
    if (conselho) params.set("conselho", conselho);
    const lista = await apiFetch(`/api/evolucoes/buscar?${params}`);
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Nenhuma evolução encontrada nos últimos 90 dias com esse termo.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((e) => `
      <tr>
        <td>${esc(formatarData(e.dat_cadastro))}</td>
        <td><strong>${esc(e.num_prontuario || "-")}</strong></td>
        <td>${esc(e.paciente_nome || "-")}</td>
        <td>${esc(e.dsc_clinica || "-")}</td>
        <td>${esc(profissionalComConselho(e.profissional_nome, e.profissional_conselho, e.profissional_num_conselho))}</td>
        <td class="trecho-evolucao" style="white-space:pre-wrap; min-width:320px;"></td>
      </tr>
    `).join("");
    tbody.querySelectorAll(".trecho-evolucao").forEach((td, i) => {
      destacarPalavrasChave(td, lista[i].trecho || "", [termo]);
    });
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Erro ao buscar: ${esc(e.message)}</td></tr>`;
  }
}
