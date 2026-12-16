/**
 * analise.js
 * Pagina de analise de um prontuario especifico: registra pendencias,
 * mostra historico de movimentacao e permite avancar para contas medicas.
 */

let pendenciasAbertasCount = 0;

document.addEventListener("DOMContentLoaded", () => {
  carregarPartesAnalise();
  carregarPendencias();
  carregarHistorico();
  configurarBuscaProfissional();
  configurarToggleItensPrescricao();
  configurarFiltroHistoricoExames();
  configurarEdicaoLocalizacaoFisica();

  document.getElementById("btn-nova-pendencia").addEventListener("click", () => {
    carregarProfissionaisCadastrados().catch(() => {});
    limparBuscaProfissional();
    carregarPrescricoesPendencia(PRONTUARIO_ID);
    carregarEvolucoesPendencia(PRONTUARIO_ID);
    carregarExamesPendencia(PRONTUARIO_ID);
    abrirModal("modal-nova-pendencia");
  });

  document.getElementById("form-nova-pendencia").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    // Profissional e opcional, mas se algo foi digitado tem que ser escolhido na lista.
    if (document.getElementById("input-busca-profissional").value.trim()
        && !document.getElementById("input-profissional-selecionado").value) {
      alert("Selecione o profissional na lista de resultados ou apague o campo.");
      return;
    }
    const form = ev.target;
    const dados = Object.fromEntries(new FormData(form).entries());
    dados.prontuario_id = PRONTUARIO_ID;

    try {
      await apiFetch("/api/pendencias", { method: "POST", body: JSON.stringify(dados) });
      fecharModal("modal-nova-pendencia");
      form.reset();
      limparBuscaProfissional();
      carregarPendencias();
    } catch (e) {
      alert(e.message);
    }
  });

  const btnEnviarContas = document.getElementById("btn-enviar-contas");
  if (btnEnviarContas) {
    btnEnviarContas.addEventListener("click", async () => {
      if (pendenciasAbertasCount > 0) {
        alert("Este prontuário possui pendências abertas. Resolva-as antes de enviar para Contas Médicas.");
        return;
      }
      if (!confirm("Confirmar envio deste prontuário para Contas Médicas?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "contas_medicas", observacao: "Conferido pelo SOP" }),
        });
        window.location.href = "/sop";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnEnviarUnidade = document.getElementById("btn-enviar-unidade");
  if (btnEnviarUnidade) {
    btnEnviarUnidade.addEventListener("click", () => {
      enviarProntuarioParaUnidade(PRONTUARIO_ID, () => { window.location.href = "/sop"; });
    });
  }

  const btnEnviarSop = document.getElementById("btn-enviar-sop");
  if (btnEnviarSop) {
    btnEnviarSop.addEventListener("click", async () => {
      if (!confirm("Confirmar envio deste prontuário para o SOP?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "sop", observacao: "Enviado pela Unidade de origem" }),
        });
        window.location.href = "/unidade";
      } catch (e) {
        alert(e.message);
      }
    });
  }
});

function acoesPendencia(p) {
  if (p.status === "aberta" || p.status === "em_analise") {
    return `<button class="acao-edicao btn btn-primario btn-sm" onclick="resolverPendencia(${esc(p.id)})">Resolver</button>`;
  }
  if (p.status === "resolvida") {
    const info = `<div class="texto-suave" style="margin-bottom:6px;">
      ${esc(p.usuario_resolucao_nome || "-")} · ${esc(formatarData(p.data_resolucao))}
    </div>`;
    if (USUARIO_PERFIL === "operador") return info;
    return `${info}
      <button class="acao-edicao btn btn-primario btn-sm" onclick="confirmarPendencia(${esc(p.id)})">Confirmar</button>
      <button class="acao-edicao btn btn-perigo btn-sm" onclick="devolverPendencia(${esc(p.id)})">Devolver</button>`;
  }
  // confirmada
  return `<span class="texto-suave">${esc(p.usuario_resolucao_nome || "-")} · ${esc(formatarData(p.data_resolucao))}</span>`;
}

async function carregarPendencias() {
  const tbody = document.getElementById("tbody-pendencias-analise");
  try {
    const lista = await apiFetch(`/api/pendencias?prontuario_id=${PRONTUARIO_ID}`);
    pendenciasAbertasCount = lista.filter(p => p.status !== "confirmada").length;
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Nenhuma pendência registrada para este prontuário.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td>${esc(p.tipo_descricao || "-")}</td>
        <td>${esc(p.unidade_nome || "-")}</td>
        <td>${esc(p.profissional || "-")}</td>
        <td>${esc(formatarDataSimples(p.data_ocorrencia))}</td>
        <td>${badgeCriticidade(p.criticidade)}</td>
        <td style="max-width:320px;">${esc(p.descricao)}</td>
        <td>${badgeStatusPendencia(p.status)}</td>
        <td>${esc(formatarData(p.data_abertura))}</td>
        <td>${formatarTimerHorasUteis(p.horas_uteis_desde_abertura)}</td>
        <td class="acoes-linha">${acoesPendencia(p)}</td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

async function resolverPendencia(id) {
  if (!confirm("Confirmar resolução desta pendência?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/resolver`, { method: "POST" });
    carregarPendencias();
  } catch (e) {
    alert(e.message);
  }
}

async function confirmarPendencia(id) {
  if (!confirm("Confirmar e finalizar esta pendência?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/confirmar`, { method: "POST" });
    carregarPendencias();
  } catch (e) {
    alert(e.message);
  }
}

async function devolverPendencia(id) {
  if (!confirm("Devolver esta pendência para a Unidade resolver novamente?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/devolver`, { method: "POST" });
    carregarPendencias();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarHistorico() {
  const container = document.getElementById("conteudo-historico");
  try {
    const historico = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/historico`);
    if (!historico.length) {
      container.innerHTML = '<p class="vazio-estado">Sem movimentações registradas.</p>';
      return;
    }
    container.innerHTML = historico.map(h => `
      <div style="padding:10px 0; border-bottom:1px solid var(--cor-borda);">
        <strong>${badgeStatus(h.origem)} → ${badgeStatus(h.destino)}</strong>
        <div class="texto-suave" style="margin-top:4px;">${esc(formatarData(h.data_movimentacao))} · ${esc(h.usuario_nome || "Sistema")}</div>
        ${h.observacao ? `<div style="margin-top:4px;">${esc(h.observacao)}</div>` : ""}
      </div>
    `).join("");
  } catch (e) {
    container.innerHTML = `<p class="vazio-estado">Erro: ${esc(e.message)}</p>`;
  }
}

/** Filtro em tempo real do Histórico de Exames: digitar esconde as linhas
 * da tabela cujo texto nao contem o termo digitado. */
function configurarFiltroHistoricoExames() {
  // Delegado no document: a tabela de exames chega depois (tela carregada
  // por partes).
  document.addEventListener("input", (ev) => {
    if (!ev.target || ev.target.id !== "filtro-historico-exames") return;
    const input = ev.target;
    const tbody = document.getElementById("tbody-historico-exames");
    const vazio = document.getElementById("vazio-filtro-historico-exames");
    if (!tbody) return;
    const linhas = Array.from(tbody.querySelectorAll("tr"));
    const termo = input.value.trim().toLowerCase();
    let visiveis = 0;
    linhas.forEach((linha) => {
      const corresponde = !termo || linha.textContent.toLowerCase().includes(termo);
      linha.style.display = corresponde ? "" : "none";
      if (corresponde) visiveis += 1;
    });
    if (vazio) vazio.style.display = visiveis === 0 ? "" : "none";
  });
}

