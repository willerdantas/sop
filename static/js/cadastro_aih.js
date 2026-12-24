/**
 * cadastro_aih.js - Cadastros > AIH: Especialidade, Carater de Atendimento e
 * Motivo da Saida (uma secao por tipo; itens usados na AIH em Analisar
 * Contas Medicas). Desativar nao exclui: o item fica nas AIHs que ja o usam.
 * Secao Logradouro: logradouro e codigo de cada isn_tipo_logradouro de
 * t_internacao (sistema hospitalar).
 */

document.addEventListener("DOMContentLoaded", () => {
  carregarItensAih();
  configurarLogradourosAih();

  document.addEventListener("click", async (ev) => {
    const novo = ev.target.closest(".btn-novo-item-aih");
    if (novo) {
      abrirItemAih(novo.dataset.tipo, novo.dataset.rotulo, {});
      return;
    }
    const editar = ev.target.closest(".btn-editar-item-aih");
    if (editar) {
      const secao = editar.closest(".secao-cadastro-aih");
      abrirItemAih(secao.dataset.tipo, secao.dataset.rotulo, {
        id: editar.dataset.id, codigo: editar.dataset.codigo, descricao: editar.dataset.descricao,
      });
      return;
    }
    const ativo = ev.target.closest(".btn-ativo-item-aih");
    if (ativo) {
      const ativar = ativo.dataset.ativar === "1";
      if (!confirm(ativar ? "Ativar este item?" : "Desativar este item? Ele sai da lista da AIH, mas continua nas AIHs que já o usam.")) return;
      try {
        await apiFetch(`/api/cadastro-aih/${ativo.dataset.id}/ativo`, {
          method: "PUT", body: JSON.stringify({ ativo: ativar }),
        });
        carregarItensAih();
      } catch (e) {
        alert(e.message);
      }
    }
  });

  document.getElementById("form-item-aih").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const dados = Object.fromEntries(new FormData(ev.target).entries());
    const id = dados.id;
    delete dados.id;
    try {
      if (id) {
        delete dados.tipo;
        await apiFetch(`/api/cadastro-aih/${id}`, { method: "PUT", body: JSON.stringify(dados) });
      } else {
        await apiFetch("/api/cadastro-aih", { method: "POST", body: JSON.stringify(dados) });
      }
      fecharModal("modal-item-aih");
      carregarItensAih();
    } catch (e) {
      alert(e.message);
    }
  });
});

function abrirItemAih(tipo, rotulo, item) {
  const form = document.getElementById("form-item-aih");
  form.reset();
  form.querySelector('[name="id"]').value = item.id || "";
  form.querySelector('[name="tipo"]').value = tipo;
  form.querySelector('[name="codigo"]').value = item.codigo || "";
  form.querySelector('[name="descricao"]').value = item.descricao || "";
  document.getElementById("titulo-modal-item-aih").textContent = `${item.id ? "Editar" : "Incluir"} ${rotulo}`;
  abrirModal("modal-item-aih");
}

async function carregarItensAih() {
  const secoes = [...document.querySelectorAll(".secao-cadastro-aih")];
  try {
    const porTipo = await apiFetch("/api/cadastro-aih");
    secoes.forEach((secao) => {
      const tbody = document.getElementById(`tbody-aih-${secao.dataset.tipo}`);
      const itens = porTipo[secao.dataset.tipo] || [];
      tbody.innerHTML = itens.length ? itens.map((i) => `
        <tr>
          <td>${esc(i.codigo || "-")}</td>
          <td><strong>${esc(i.descricao)}</strong></td>
          <td>${i.ativo ? '<span class="badge badge-ok">Ativo</span>' : '<span class="badge badge-pendencia">Inativo</span>'}</td>
          <td class="acoes-linha">
            <button type="button" class="acao-edicao btn btn-outline btn-sm btn-editar-item-aih" data-id="${esc(i.id)}"
                    data-codigo="${esc(i.codigo || "")}" data-descricao="${esc(i.descricao)}">Editar</button>
            ${i.ativo
              ? `<button type="button" class="acao-edicao btn btn-perigo btn-sm btn-ativo-item-aih" data-id="${esc(i.id)}" data-ativar="0">Desativar</button>`
              : `<button type="button" class="acao-edicao btn btn-primario btn-sm btn-ativo-item-aih" data-id="${esc(i.id)}" data-ativar="1">Ativar</button>`}
          </td>
        </tr>`).join("")
        : `<tr><td colspan="4" class="vazio-estado">Nenhum item cadastrado.</td></tr>`;
    });
  } catch (e) {
    secoes.forEach((secao) => {
      document.getElementById(`tbody-aih-${secao.dataset.tipo}`).innerHTML =
        `<tr><td colspan="4" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
    });
  }
}

/* ---------------------------------------------------------
 * LOGRADOURO (isn_tipo_logradouro de t_internacao)
 * --------------------------------------------------------- */
function configurarLogradourosAih() {
  const form = document.getElementById("form-logradouro-aih");
  if (!form) return;
  carregarLogradourosAih();

  document.addEventListener("click", (ev) => {
    const botao = ev.target.closest(".btn-editar-logradouro-aih");
    if (!botao) return;
    form.reset();
    form.querySelector('[name="isn_tipo_logradouro"]').value = botao.dataset.isn;
    form.querySelector('[name="logradouro"]').value = botao.dataset.logradouro || "";
    form.querySelector('[name="codigo"]').value = botao.dataset.codigo || "";
    document.getElementById("texto-isn-tipo-logradouro").textContent = botao.dataset.isn;
    abrirModal("modal-logradouro-aih");
    form.querySelector('[name="logradouro"]').focus();
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const isn = form.querySelector('[name="isn_tipo_logradouro"]').value;
    const salvar = form.querySelector('button[type="submit"]');
    salvar.disabled = true;
    try {
      await apiFetch(`/api/cadastro-aih/logradouros/${encodeURIComponent(isn)}`, {
        method: "PUT",
        body: JSON.stringify({
          logradouro: form.querySelector('[name="logradouro"]').value,
          codigo: form.querySelector('[name="codigo"]').value,
        }),
      });
      fecharModal("modal-logradouro-aih");
      carregarLogradourosAih();
    } catch (e) {
      alert(e.message);
    } finally {
      salvar.disabled = false;
    }
  });
}

async function carregarLogradourosAih() {
  const tbody = document.getElementById("tbody-logradouro-aih");
  const aviso = document.getElementById("aviso-logradouro-aih");
  try {
    const { itens, aviso: textoAviso } = await apiFetch("/api/cadastro-aih/logradouros");
    aviso.hidden = !textoAviso;
    aviso.textContent = textoAviso || "";
    tbody.innerHTML = itens.length ? itens.map((i) => `
      <tr>
        <td>${esc(i.isn_tipo_logradouro)}</td>
        <td>${i.logradouro ? `<strong>${esc(i.logradouro)}</strong>` : '<span class="texto-suave">Não informado</span>'}</td>
        <td>${esc(i.codigo || "-")}</td>
        <td>${i.internacoes == null ? '<span class="texto-suave" title="Não encontrado em t_internacao">-</span>' : esc(i.internacoes)}</td>
        <td class="acoes-linha">
          <button type="button" class="acao-edicao btn btn-outline btn-sm btn-editar-logradouro-aih"
                  data-isn="${esc(i.isn_tipo_logradouro)}" data-logradouro="${esc(i.logradouro)}"
                  data-codigo="${esc(i.codigo)}">Editar</button>
        </td>
      </tr>`).join("")
      : '<tr><td colspan="5" class="vazio-estado">Nenhum tipo de logradouro encontrado em t_internacao.</td></tr>';
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}
