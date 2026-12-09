/**
 * contas_medicas.js
 * Oito abas (quais aparecem depende do perfil/sessoes liberadas): enviados
 * pelo SOP, devolvidos pelo NAC, em contas medicas, em faturamento, em
 * auditoria, faturados, nao faturados e arquivado. Cada aba e paginada no
 * navegador a partir da lista completa ja carregada (ver paginar() em
 * main.js).
 */

function badgePendencias(p) {
  const badge = p.pendencias_abertas > 0
    ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
    : `<span class="badge badge-ok">Sem pendência</span>`;
  const notaFiscal = p.tem_pendencia_nota_fiscal
    ? ` <span class="badge badge-nota-fiscal">Nota Fiscal</span>`
    : "";
  return badge + notaFiscal;
}

const CM_PAGINAS = {};
const CM_CACHE = {};

document.addEventListener("DOMContentLoaded", () => {
  configurarAbas();
  carregarTudo();

  [
    "aguardando", "devolvido-nac", "contas", "faturamento", "auditoria",
    "faturados", "nao-faturado", "arquivado",
  ].forEach((aba) => {
    const btnAnterior = document.getElementById(`btn-${aba}-anterior`);
    const btnProxima = document.getElementById(`btn-${aba}-proxima`);
    if (btnAnterior) btnAnterior.addEventListener("click", () => renderizarAba(aba, (CM_PAGINAS[aba] || 1) - 1));
    if (btnProxima) btnProxima.addEventListener("click", () => renderizarAba(aba, (CM_PAGINAS[aba] || 1) + 1));
  });

  let timerBusca;
  ["filtro-nome", "filtro-numero", "filtro-data-inicio", "filtro-data-fim"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(timerBusca);
      timerBusca = setTimeout(carregarTudo, 350);
    });
  });

  document.getElementById("btn-novo-prontuario-contas").addEventListener("click", () => {
    document.getElementById("form-buscar-internacao-contas").reset();
    document.getElementById("tbody-busca-internacoes-contas").innerHTML =
      `<tr><td colspan="7" class="vazio-estado">Informe o número do prontuário e clique em Buscar.</td></tr>`;
    abrirModal("modal-novo-prontuario-contas");
  });

  document.getElementById("form-buscar-internacao-contas").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    await buscarInternacoesPorProntuarioContas();
  });
});


async function buscarInternacoesPorProntuarioContas() {
  const numero = document.getElementById("busca-numero-prontuario-contas").value.trim();
  const tbody = document.getElementById("tbody-busca-internacoes-contas");
  if (!numero) return;

  tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Buscando...</td></tr>`;
  try {
    const lista = await apiFetch(`/api/internacoes/buscar?numero=${encodeURIComponent(numero)}`);
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Nenhuma internação encontrada para este número de prontuário.</td></tr>`;
      return;
    }

    tbody.innerHTML = lista.map((i) => `
      <tr>
        <td>${esc(i.isn_internacao)}</td>
        <td>${esc(i.paciente_nome)}</td>
        <td>${esc(formatarDataSimples(i.dat_internacao))}</td>
        <td>${i.dat_alta ? formatarDataSimples(i.dat_alta) : '<span class="texto-suave">em andamento</span>'}</td>
        <td>${badgeDestino(i.dsc_destino)}</td>
        <td>${esc(i.dsc_motivo_alta || "-")}</td>
        <td class="acoes-linha">
          ${i.status_atual
            ? badgeStatus(i.status_atual)
            : `<button class="btn btn-laranja btn-sm" onclick="registrarInternacaoContas(${esc(i.isn_internacao_leito)})">Registrar em Contas Médicas</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Erro ao buscar: ${esc(e.message)}</td></tr>`;
  }
}

async function registrarInternacaoContas(isnInternacaoLeito) {
  if (!confirm("Confirmar o registro desta internação diretamente em Contas Médicas?")) return;
  try {
    await apiFetch(`/api/internacoes/${isnInternacaoLeito}/registrar-contas-medicas`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    await buscarInternacoesPorProntuarioContas();
    carregarContas();
  } catch (e) {
    alert(e.message);
  }
}

function construirParamsFiltro(status) {
  const nome = document.getElementById("filtro-nome").value.trim();
  const numero = document.getElementById("filtro-numero").value.trim();
  const dataInicio = document.getElementById("filtro-data-inicio").value;
  const dataFim = document.getElementById("filtro-data-fim").value;

  const params = new URLSearchParams({ status });
  if (nome) params.set("nome", nome);
  if (numero) params.set("numero", numero);
  if (dataInicio) params.set("data_inicio", dataInicio);
  if (dataFim) params.set("data_fim", dataFim);
  return params;
}

function temFiltroCM() {
  return ["filtro-nome", "filtro-numero", "filtro-data-inicio", "filtro-data-fim"]
    .some((id) => document.getElementById(id).value.trim());
}

/** Lista de um status com os filtros do topo; null se uma busca mais nova
 * da mesma aba ja substituiu esta (ver apiFetchMaisRecente). */
function buscarListaCM(chave, status) {
  return apiFetchMaisRecente(`cm-${chave}`, `/api/prontuarios?${construirParamsFiltro(status).toString()}`);
}

/** Em caso de erro a aba fica vazia (sem dados antigos de outra busca),
 * com contador zerado e a mensagem do erro. */
function falhaAbaCM(aba, e) {
  CM_CACHE[aba] = [];
  renderizarAba(aba, 1);
  const tbody = document.getElementById(`tbody-${aba}`);
  if (tbody) {
    tbody.innerHTML = `<tr><td colspan="${CM_COLSPAN[aba]}" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function definirKpiCM(id, valor) {
  const kpi = document.getElementById(id);
  if (kpi) kpi.textContent = valor;
}

let geracaoFiltroCM = 0;
async function carregarTudo() {
  const geracao = ++geracaoFiltroCM;
  await Promise.all([
    carregarAguardando(),
    carregarContas(),
    carregarFaturamento(),
    carregarAuditoria(),
    carregarFaturados(),
    carregarNaoFaturado(),
    carregarArquivado(),
  ]);
  if (geracao !== geracaoFiltroCM) return;

  const nome = document.getElementById("filtro-nome").value.trim();
  const numero = document.getElementById("filtro-numero").value.trim();
  const contagens = Object.fromEntries(
    Object.keys(CM_CACHE).map((aba) => [aba, CM_CACHE[aba].length])
  );
  direcionarAbaConformeBusca(!!(nome || numero), contagens,
    ["aguardando", "devolvido-nac", "contas", "faturamento", "auditoria", "faturados", "nao-faturado", "arquivado"]);
}

/** Pagina (client-side) e renderiza a aba 'aba' a partir de CM_CACHE[aba],
 * usando a funcao de linha ja registrada para ela (ver as 7 funcoes
 * linha<Aba> abaixo). */
function renderizarAba(aba, pagina) {
  const tbody = document.getElementById(`tbody-${aba}`);
  if (!tbody) return;
  const lista = CM_CACHE[aba] || [];
  // Quem tem mais dias desde a alta (mais tempo esperando) aparece primeiro.
  lista.sort((a, b) => (b.dias_desde_alta ?? -1) - (a.dias_desde_alta ?? -1));
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(lista, pagina);
  CM_PAGINAS[aba] = paginaAtual;
  atualizarControlesPaginacao(aba, paginaAtual, totalPaginas);
  definirContadorAba(aba, lista.length);

  if (!itens.length) {
    const mensagem = temFiltroCM()
      ? "Nenhum prontuário encontrado para os filtros informados."
      : CM_MENSAGEM_VAZIO[aba];
    tbody.innerHTML = `<tr><td colspan="${CM_COLSPAN[aba]}" class="vazio-estado">${esc(mensagem)}</td></tr>`;
    return;
  }
  tbody.innerHTML = itens.map(CM_LINHA[aba]).join("");
}

const CM_COLSPAN = {
  "aguardando": 11,
  "devolvido-nac": 11,
  "contas": 12,
  "faturamento": 12,
  "auditoria": 12,
  "faturados": 10,
  "nao-faturado": 10,
  "arquivado": 11,
};

const CM_MENSAGEM_VAZIO = {
  "aguardando": "Nenhum prontuário aguardando confirmação.",
  "devolvido-nac": "Nenhum prontuário devolvido pelo NAC aguardando confirmação.",
  "contas": "Nenhum prontuário confirmado em Contas Médicas.",
  "faturamento": "Nenhum prontuário pronto para faturamento.",
  "auditoria": "Nenhum prontuário em auditoria.",
  "faturados": "Nenhum prontuário faturado ainda.",
  "nao-faturado": "Nenhum prontuário não faturado.",
  "arquivado": "Nenhum prontuário arquivado ainda.",
};

const CM_LINHA = {
  "aguardando": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgePendencias(p)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        <button class="btn btn-primario btn-sm" onclick="confirmarRecebimento(${esc(p.id)})">Confirmar Entrega</button>
      </td>
    </tr>
  `,
  "devolvido-nac": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgePendencias(p)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        <button class="btn btn-primario btn-sm" onclick="confirmarRecebimento(${esc(p.id)})">Confirmar Entrega</button>
      </td>
    </tr>
  `,
  "contas": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgePendencias(p)}</td>
      <td>${esc(formatarData(p.recebido_contas_medicas_em))}</td>
      <td>${esc(p.recebido_contas_medicas_usuario_nome || "-")}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        <button class="btn btn-outline btn-sm" onclick="analisarEMigrarFaturamento(${esc(p.id)})">Analisar</button>
      </td>
    </tr>
  `,
  "faturamento": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgePendencias(p)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${esc(p.faturamento_usuario_nome || "-")}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        ${USUARIO_PERFIL === "auditor_c_med" ? "-" : `
        <button class="btn btn-outline btn-sm" onclick="navegarComCarregamento('/analise_c_medicas/${esc(p.id)}')">Analisar</button>
        <button class="btn btn-verde-agua btn-sm" onclick="devolverParaSOP(${esc(p.id)})">Devolver p/ SOP</button>
        <button class="btn btn-primario btn-sm" onclick="enviarParaAuditoria(${esc(p.id)})">Enviar para Auditoria</button>
        <button class="btn btn-secundario btn-sm" onclick="prontuarioFaturado(${esc(p.id)})">Prontuário Faturado</button>
        <button class="btn btn-laranja btn-sm" onclick="prontuarioNaoFaturado(${esc(p.id)})">Prontuário Não Faturado</button>
        `}
      </td>
    </tr>
  `,
  "auditoria": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${esc(p.auditoria_analisado_em ? formatarData(p.auditoria_analisado_em) : "-")}</td>
      <td>${esc(p.auditoria_analisado_usuario_nome || "-")}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        ${USUARIO_PERFIL === "faturista" ? "-" : `
        <button class="btn btn-outline btn-sm" onclick="analisarAuditoria(${esc(p.id)})">Analisar</button>
        <button class="btn btn-primario btn-sm" onclick="enviarParaFaturamento(${esc(p.id)})">Enviar para Faturamento</button>
        `}
      </td>
    </tr>
  `,
  "faturados": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${esc(p.finalizado_usuario_nome || "-")}</td>
      <td class="acoes-linha">
        <button class="btn btn-outline btn-sm" onclick="navegarComCarregamento('/analise_c_medicas/${esc(p.id)}')">Analisar</button>
        <button class="btn btn-verde-agua btn-sm" onclick="devolverParaFaturamento(${esc(p.id)})">Devolver p/ Faturamento</button>
        <button class="btn btn-secundario btn-sm" onclick="arquivarProntuario(${esc(p.id)})">Arquivar</button>
      </td>
    </tr>
  `,
  "nao-faturado": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${esc(p.nao_faturado_usuario_nome || "-")}</td>
      <td class="acoes-linha">
        <button class="btn btn-outline btn-sm" onclick="navegarComCarregamento('/analise_c_medicas/${esc(p.id)}')">Analisar</button>
        <button class="btn btn-verde-agua btn-sm" onclick="devolverParaFaturamento(${esc(p.id)})">Devolver p/ Faturamento</button>
        <button class="btn btn-secundario btn-sm" onclick="arquivarProntuario(${esc(p.id)})">Arquivar</button>
      </td>
    </tr>
  `,
  "arquivado": (p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${esc(p.nac_usuario_nome || "-")}</td>
      <td>${p.recebido_nac_em
          ? `<span class="badge badge-ok">Recebido ${esc(formatarData(p.recebido_nac_em))}</span>`
          : `<span class="badge badge-media">Aguardando confirmação</span>`}</td>
      <td class="acoes-linha">
        <button class="btn btn-outline btn-sm" onclick="navegarComCarregamento('/analise_c_medicas/${esc(p.id)}')">Analisar</button>
      </td>
    </tr>
  `,
};

async function carregarAguardando() {
  const tbody = document.getElementById("tbody-aguardando");
  const tbodyNac = document.getElementById("tbody-devolvido-nac");
  if (!tbody && !tbodyNac) return;
  const contador = document.getElementById("contador-aguardando");
  const contadorNac = document.getElementById("contador-devolvido-nac");
  try {
    const lista = await buscarListaCM("aguardando", "contas_medicas");
    if (lista === null) return;
    const semConfirmacao = lista.filter((p) => !p.recebido_contas_medicas_em);
    // Mesma logica para os dois: quem enviou por ultimo para contas_medicas
    // foi o SOP ou o NAC (origem_contas_medicas), cada um na sua aba.
    CM_CACHE["aguardando"] = semConfirmacao.filter((p) => p.origem_contas_medicas !== "nac");
    CM_CACHE["devolvido-nac"] = semConfirmacao.filter((p) => p.origem_contas_medicas === "nac");
    if (contador) contador.textContent = `${CM_CACHE["aguardando"].length} pendente(s)`;
    if (contadorNac) contadorNac.textContent = `${CM_CACHE["devolvido-nac"].length} pendente(s)`;
    renderizarAba("aguardando", 1);
    renderizarAba("devolvido-nac", 1);
  } catch (e) {
    if (contador) contador.textContent = "0 pendente(s)";
    if (contadorNac) contadorNac.textContent = "0 pendente(s)";
    falhaAbaCM("aguardando", e);
    falhaAbaCM("devolvido-nac", e);
  }
}

async function confirmarRecebimento(id) {
  if (!confirm("Confirmar que este prontuário foi entregue fisicamente?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/confirmar-recebimento`, { method: "POST" });
    carregarAguardando();
    carregarContas();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarContas() {
  const tbody = document.getElementById("tbody-contas");
  if (!tbody) return;
  try {
    const lista = await buscarListaCM("contas", "contas_medicas");
    if (lista === null) return;
    CM_CACHE["contas"] = lista.filter((p) => p.recebido_contas_medicas_em);
    definirKpiCM("kpi-total-contas", lista.length);
    renderizarAba("contas", 1);
  } catch (e) {
    definirKpiCM("kpi-total-contas", 0);
    falhaAbaCM("contas", e);
  }
}

async function analisarEMigrarFaturamento(id) {
  mostrarOverlayCarregamento();
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "pronto_faturamento", observacao: "Movido para faturamento ao analisar" }),
    });
  } catch (e) {
    // Pendencias em aberto ou outro bloqueio: segue para a analise mesmo assim.
  }
  navegarComCarregamento(`/analise_c_medicas/${id}`);
}

async function carregarFaturamento() {
  const tbody = document.getElementById("tbody-faturamento");
  if (!tbody) return;
  try {
    const lista = await buscarListaCM("faturamento", "pronto_faturamento");
    if (lista === null) return;
    CM_CACHE["faturamento"] = lista;
    definirKpiCM("kpi-total-faturamento", lista.length);
    renderizarAba("faturamento", 1);
  } catch (e) {
    definirKpiCM("kpi-total-faturamento", 0);
    falhaAbaCM("faturamento", e);
  }
}

async function prontuarioFaturado(id) {
  if (!confirm("Confirmar que este prontuário foi faturado? Isso finaliza o processo.")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "finalizado", observacao: "Prontuário faturado" }),
    });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}

async function prontuarioNaoFaturado(id) {
  if (!confirm("Confirmar que este prontuário não será faturado?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "nao_faturado", observacao: "Prontuário marcado como não faturado" }),
    });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarFaturados() {
  const tbody = document.getElementById("tbody-faturados");
  if (!tbody) return;
  try {
    const lista = await buscarListaCM("faturados", "finalizado");
    if (lista === null) return;
    CM_CACHE["faturados"] = lista;
    renderizarAba("faturados", 1);
  } catch (e) {
    falhaAbaCM("faturados", e);
  }
}

async function devolverParaFaturamento(id) {
  if (!confirm("Devolver este prontuário para o Faturamento, para quem o marcou como Faturado/Não Faturado?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/devolver-para-faturamento`, { method: "POST" });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}

async function arquivarProntuario(id) {
  if (!confirm("Arquivar este prontuário? Ele será enviado para o NAC.")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "nac", observacao: "Arquivado por Contas Médicas" }),
    });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarNaoFaturado() {
  const tbody = document.getElementById("tbody-nao-faturado");
  if (!tbody) return;
  try {
    const lista = await buscarListaCM("nao-faturado", "nao_faturado");
    if (lista === null) return;
    CM_CACHE["nao-faturado"] = lista;
    renderizarAba("nao-faturado", 1);
  } catch (e) {
    falhaAbaCM("nao-faturado", e);
  }
}

async function carregarArquivado() {
  const tbody = document.getElementById("tbody-arquivado");
  if (!tbody) return;
  try {
    const lista = await buscarListaCM("arquivado", "nac");
    if (lista === null) return;
    CM_CACHE["arquivado"] = lista;
    renderizarAba("arquivado", 1);
  } catch (e) {
    falhaAbaCM("arquivado", e);
  }
}

async function devolverParaSOP(id) {
  if (!confirm("Confirmar devolução deste prontuário para o SOP?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "sop", observacao: "Devolvido pela equipe de Contas Médicas" }),
    });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}

async function enviarParaAuditoria(id) {
  if (!confirm("Confirmar envio deste prontuário para Auditoria?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "auditoria", observacao: "Enviado para auditoria" }),
    });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarAuditoria() {
  const tbody = document.getElementById("tbody-auditoria");
  if (!tbody) return;
  try {
    const lista = await buscarListaCM("auditoria", "auditoria");
    if (lista === null) return;
    CM_CACHE["auditoria"] = lista;
    definirKpiCM("kpi-total-auditoria", lista.length);
    renderizarAba("auditoria", 1);
  } catch (e) {
    definirKpiCM("kpi-total-auditoria", 0);
    falhaAbaCM("auditoria", e);
  }
}

async function analisarAuditoria(id) {
  mostrarOverlayCarregamento();
  try {
    await apiFetch(`/api/prontuarios/${id}/registrar-analise-auditoria`, { method: "POST" });
  } catch (e) {
    // Nao bloqueia a navegacao se o registro falhar.
  }
  navegarComCarregamento(`/analise_c_medicas/${id}`);
}

async function enviarParaFaturamento(id) {
  if (!confirm("Confirmar envio deste prontuário de volta para o Faturamento?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "pronto_faturamento", observacao: "Devolvido pela Auditoria para o Faturamento" }),
    });
    carregarTudo();
  } catch (e) {
    alert(e.message);
  }
}
