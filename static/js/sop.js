/**
 * sop.js - Serviço de Organização de Prontuários
 * Lista prontuarios com status "sop", permite cadastrar novos
 * e move-los para "contas_medicas" quando conferidos.
 * Cinco abas (Altas / Devolvidos / SOP / Enviados Unidade / Enviados Contas
 * Medicas). Altas e paginada no servidor (dado vem direto do sistema
 * hospitalar, pode ser grande); as demais sao paginadas no navegador a
 * partir da lista ja carregada.
 */

let altasCache = {};
let altasPaginaAtual = 1;
let altasTotal = 0;

let devolvidosCache = [];
let sopCache = [];
let enviadosUnidadeCache = [];
let enviadosContasCache = [];
let devolvidosPaginaAtual = 1;
let sopPaginaAtual = 1;
let enviadosUnidadePaginaAtual = 1;
let enviadosContasPaginaAtual = 1;

document.addEventListener("DOMContentLoaded", () => {
  configurarAbas();
  configurarSelecaoLoteSOP();
  // Seta de ordenacao em cada coluna: as abas paginadas redesenham a lista
  // inteira ordenada (1a pagina); Altas e ordenada no servidor.
  configurarOrdenacaoTabelas({
    "tbody-altas": () => carregarAltas(1),
    "tbody-devolvidos": () => renderizarDevolvidos(1),
    "tbody-sop": () => renderizarTabela(1),
    "tbody-enviados-unidade": () => renderizarEnviadosUnidade(1),
    "tbody-enviados-contas": () => renderizarEnviadosContas(1),
  });
  carregarSOP();
  carregarAltas(1);
  carregarDevolvidos();
  carregarEnviadosUnidade();
  carregarEnviadosContas();

  document.getElementById("btn-altas-anterior").addEventListener("click", () => carregarAltas(altasPaginaAtual - 1));
  document.getElementById("btn-altas-proxima").addEventListener("click", () => carregarAltas(altasPaginaAtual + 1));
  document.getElementById("filtro-prazo-altas").addEventListener("change", () => carregarAltas(1));

  document.getElementById("btn-devolvidos-anterior").addEventListener("click", () => renderizarDevolvidos(devolvidosPaginaAtual - 1));
  document.getElementById("btn-devolvidos-proxima").addEventListener("click", () => renderizarDevolvidos(devolvidosPaginaAtual + 1));
  document.getElementById("btn-sop-anterior").addEventListener("click", () => renderizarTabela(sopPaginaAtual - 1));
  document.getElementById("btn-sop-proxima").addEventListener("click", () => renderizarTabela(sopPaginaAtual + 1));
  document.getElementById("btn-enviados-unidade-anterior").addEventListener("click", () => renderizarEnviadosUnidade(enviadosUnidadePaginaAtual - 1));
  document.getElementById("btn-enviados-unidade-proxima").addEventListener("click", () => renderizarEnviadosUnidade(enviadosUnidadePaginaAtual + 1));
  document.getElementById("btn-enviados-contas-anterior").addEventListener("click", () => renderizarEnviadosContas(enviadosContasPaginaAtual - 1));
  document.getElementById("btn-enviados-contas-proxima").addEventListener("click", () => renderizarEnviadosContas(enviadosContasPaginaAtual + 1));

  document.getElementById("btn-novo-prontuario").addEventListener("click", () => {
    document.getElementById("form-buscar-internacao").reset();
    document.getElementById("tbody-busca-internacoes").innerHTML =
      `<tr><td colspan="7" class="vazio-estado">Informe o número do prontuário e clique em Buscar.</td></tr>`;
    abrirModal("modal-novo-prontuario");
  });

  document.getElementById("form-registrar-alta").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const dados = Object.fromEntries(new FormData(form).entries());
    const isn = dados.isn_internacao_leito;
    delete dados.isn_internacao_leito;

    try {
      await apiFetch(`/api/altas/${isn}/registrar`, { method: "POST", body: JSON.stringify(dados) });
      fecharModal("modal-registrar-alta");
      form.reset();
      carregarAltas(altasPaginaAtual);
      carregarSOP();
    } catch (e) {
      alert(e.message);
    }
  });

  document.getElementById("form-buscar-internacao").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    await buscarInternacoesPorProntuario();
  });

  let timerBusca;
  ["filtro-nome", "filtro-numero", "filtro-data-inicio", "filtro-data-fim"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(timerBusca);
      timerBusca = setTimeout(carregarTudoFiltrado, 350);
    });
  });
});

/** Acoes em lote (caixa de selecao por prontuario + "selecionar todos da
 * pagina") nas abas que tem acao por linha: Altas, Devolvidos e SOP. As
 * abas Enviados (Unidade / Contas Medicas) sao so consulta. */
function configurarSelecaoLoteSOP() {
  configurarSelecaoLote("altas", [{
    rotulo: "Registrar no Fluxo",
    classe: "btn-laranja",
    antes: (ids) => {
      const form = document.getElementById("form-registrar-altas-lote");
      form.reset();
      document.getElementById("altas-lote-quantidade").textContent = `${ids.length} alta(s) selecionada(s).`;
      return formularioModalLote("modal-registrar-altas-lote", "form-registrar-altas-lote");
    },
    executar: (isn, dados) => apiFetch(`/api/altas/${encodeURIComponent(isn)}/registrar`, {
      method: "POST", body: JSON.stringify(dados),
    }),
    aoConcluir: () => { carregarAltas(altasPaginaAtual); carregarSOP(); },
  }]);
  configurarSelecaoLote("devolvidos", [{
    rotulo: "Confirmar Recebimento",
    classe: "btn-primario",
    confirmar: "Confirmar o recebimento de {n} prontuário(s) devolvido(s)?",
    executar: (id) => apiFetch(`/api/prontuarios/${encodeURIComponent(id)}/confirmar-recebimento-sop`, { method: "POST" }),
    aoConcluir: () => { carregarDevolvidos(); carregarSOP(); },
  }]);
  configurarSelecaoLote("sop", [{
    rotulo: "Enviar p/ Unidade",
    classe: "btn-outline",
    antes: escolherUnidadeEnvioLote,
    executar: enviarParaUnidadeLote,
    aoConcluir: () => { carregarSOP(); carregarEnviadosUnidade(); },
  }, {
    rotulo: "Enviar p/ Contas Médicas",
    classe: "btn-primario",
    confirmar: "Confirmar envio de {n} prontuário(s) para Contas Médicas? Os que tiverem pendência aberta não serão enviados.",
    executar: (id) => apiFetch(`/api/prontuarios/${encodeURIComponent(id)}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "contas_medicas", observacao: "Conferido pelo SOP" }),
    }),
    aoConcluir: () => { carregarSOP(); carregarEnviadosContas(); },
  }]);
}

/** Le os filtros do topo (nome/numero/data), comuns a todas as abas exceto Altas. */
function obterFiltrosSOP() {
  return {
    nome: document.getElementById("filtro-nome").value.trim(),
    numero: document.getElementById("filtro-numero").value.trim(),
    dataInicio: document.getElementById("filtro-data-inicio").value,
    dataFim: document.getElementById("filtro-data-fim").value,
  };
}

function construirParamsSOP(extra) {
  const { nome, numero, dataInicio, dataFim } = obterFiltrosSOP();
  const params = new URLSearchParams(extra);
  if (nome) params.set("nome", nome);
  if (numero) params.set("numero", numero);
  if (dataInicio) params.set("data_inicio", dataInicio);
  if (dataFim) params.set("data_fim", dataFim);
  return params;
}

function temFiltroSOP() {
  const { nome, numero, dataInicio, dataFim } = obterFiltrosSOP();
  return !!(nome || numero || dataInicio || dataFim);
}

/** Mensagem de lista vazia: com filtro preenchido deixa claro que a
 * pesquisa nao encontrou nada nesta aba. */
function mensagemVazioSOP(semFiltro) {
  return temFiltroSOP() ? "Nenhum prontuário encontrado para os filtros informados." : semFiltro;
}

/** Recarrega todas as abas (e os indicadores) com os filtros de
 * nome/numero/data e direciona para a aba onde o prontuario pesquisado
 * estiver. Aba sem resultado fica com a lista vazia. */
let geracaoFiltroSOP = 0;
async function carregarTudoFiltrado() {
  const geracao = ++geracaoFiltroSOP;
  await Promise.all([
    carregarAltas(1), carregarSOP(), carregarDevolvidos(), carregarEnviadosUnidade(), carregarEnviadosContas(),
  ]);
  if (geracao !== geracaoFiltroSOP) return;
  const { nome, numero } = obterFiltrosSOP();
  direcionarAbaConformeBusca(!!(nome || numero), {
    "altas": altasTotal,
    "devolvidos": devolvidosCache.length,
    "sop": sopCache.length,
    "enviados-unidade": enviadosUnidadeCache.length,
    "enviados-contas": enviadosContasCache.length,
  }, ["altas", "devolvidos", "sop", "enviados-unidade", "enviados-contas"]);
}

async function carregarSOP() {
  const params = construirParamsSOP({ status: "sop", aguardando_sop: "0" });
  const tbody = document.getElementById("tbody-sop");
  try {
    const lista = await apiFetchMaisRecente("sop", `/api/prontuarios?${params.toString()}`);
    if (lista === null) return;
    sopCache = lista;
    renderizarTabela(1);
    atualizarKpis(sopCache);
  } catch (e) {
    sopCache = [];
    renderizarTabela(1);
    atualizarKpis(sopCache);
    tbody.innerHTML = `<tr><td colspan="12" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function atualizarKpis(lista) {
  document.getElementById("kpi-total-sop").textContent = lista.length;
  document.getElementById("kpi-sem-pendencia").textContent = lista.filter(p => p.pendencias_abertas == 0).length;
  document.getElementById("kpi-com-pendencia").textContent = lista.filter(p => p.pendencias_abertas > 0).length;
  document.getElementById("kpi-urgentes").textContent = lista.filter(p => p.prioridade === "urgente").length;
}

async function buscarInternacoesPorProntuario() {
  const numero = document.getElementById("busca-numero-prontuario").value.trim();
  const tbody = document.getElementById("tbody-busca-internacoes");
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
        <td>${i.dat_alta ? formatarDataSimples(i.dat_alta) + etiquetaAltaRelatorio(i) : '<span class="texto-suave">em andamento</span>'}</td>
        <td>${badgeDestino(i.dsc_destino)}</td>
        <td>${esc(i.dsc_motivo_alta || "-")}</td>
        <td class="acoes-linha">
          ${i.status_atual
            ? badgeStatus(i.status_atual)
            : `<button class="acao-edicao btn btn-laranja btn-sm" onclick="registrarInternacao(${esc(i.isn_internacao_leito)})">Registrar no Fluxo</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Erro ao buscar: ${esc(e.message)}</td></tr>`;
  }
}

async function registrarInternacao(isnInternacaoLeito) {
  if (!confirm("Confirmar o registro desta internação no fluxo?")) return;
  try {
    await apiFetch(`/api/internacoes/${isnInternacaoLeito}/registrar`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    await buscarInternacoesPorProntuario();
    carregarSOP();
  } catch (e) {
    alert(e.message);
  }
}

function renderizarTabela(pagina) {
  const tbody = document.getElementById("tbody-sop");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(ordenarParaTela("tbody-sop", sopCache, linhaSop), pagina);
  sopPaginaAtual = paginaAtual;
  atualizarControlesPaginacao("sop", paginaAtual, totalPaginas);
  definirContadorAba("sop", sopCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="12" class="vazio-estado">${esc(mensagemVazioSOP("Nenhum prontuário no SOP no momento."))}</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map(linhaSop).join("");
}

function linhaSop(p) {
  return `
    <tr>
      ${celulaSelecaoLote("sop", p.id, p.numero_prontuario)}
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}${etiquetaAltaRelatorio(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${p.prioridade === "urgente" ? '<span class="badge badge-pendencia">Urgente</span>' : "Normal"}</td>
      <td>${esc(p.localizacao_fisica || "-")}</td>
      <td>${p.pendencias_abertas > 0
          ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
          : `<span class="badge badge-ok">Sem pendência</span>`}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${formatarTimerSOP(p.horas_uteis_no_sop)}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        <button class="btn btn-outline btn-sm" onclick="navegarComCarregamento('/analise/${esc(p.id)}')">Analisar</button>
        <button class="acao-edicao btn btn-outline btn-sm" onclick="enviarParaUnidade(${esc(p.id)})">Enviar p/ Unidade</button>
        <button class="acao-edicao btn btn-primario btn-sm" onclick="enviarParaContasMedicas(${esc(p.id)}, ${esc(p.pendencias_abertas)})">
          Enviar p/ Contas Médicas
        </button>
      </td>
    </tr>
  `;
}

function enviarParaUnidade(id) {
  enviarProntuarioParaUnidade(id, () => { carregarSOP(); carregarEnviadosUnidade(); });
}

async function enviarParaContasMedicas(id, pendenciasAbertas) {
  if (pendenciasAbertas > 0) {
    alert("Este prontuário possui pendências abertas. Resolva-as na página de Análise antes de enviar.");
    return;
  }
  if (!confirm("Confirmar envio deste prontuário para Contas Médicas?")) return;

  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "contas_medicas", observacao: "Conferido pelo SOP" }),
    });
    carregarSOP();
  } catch (e) {
    alert(e.message);
  }
}

function formatarHorasTexto(horas) {
  if (horas === null || horas === undefined) return "-";
  const horasInt = Math.floor(horas);
  const minutos = Math.round((horas - horasInt) * 60);
  return `${horasInt}h ${String(minutos).padStart(2, "0")}min`;
}

/** Parametros da aba Altas: prazo proprio + filtros do topo (nome/numero/data). */
function construirParamsAltas(extra) {
  const params = construirParamsSOP(extra);
  const prazo = document.getElementById("filtro-prazo-altas").value;
  if (prazo) params.set("prazo", prazo);
  return paramsOrdenacao("tbody-altas", params);
}

async function buscarTodasAltasParaExportar() {
  const params = construirParamsAltas({ exportar: "1" });

  const resp = await apiFetch(`/api/altas?${params.toString()}`);
  const cabecalhos = [
    "Nº Internação", "Nº Prontuário", "Paciente", "Unidade", "Internação",
    "Alta", "Destino", "Motivo Alta", "Tempo", "Dias desde Alta",
  ];
  const linhas = resp.itens.map((a) => [
    a.isn_internacao,
    a.num_prontuario || "não informado",
    a.paciente_nome,
    a.unidade_nome || "-",
    formatarDataSimples(a.dat_internacao),
    `${formatarDataSimples(a.dat_alta)}${a.hor_alta ? " " + formatarHora(a.hor_alta) : ""}`,
    a.dsc_destino || "-",
    a.dsc_motivo_alta || "-",
    formatarHorasTexto(a.horas_uteis_desde_alta),
    a.dias_desde_alta !== null && a.dias_desde_alta !== undefined ? `${a.dias_desde_alta} dia(s)` : "-",
  ]);
  return { cabecalhos, linhas };
}

async function exportarAltasPDF() {
  try {
    const { cabecalhos, linhas } = await buscarTodasAltasParaExportar();
    gerarPDF(cabecalhos, linhas, "Altas", "altas");
  } catch (e) {
    alert("Erro ao buscar dados para exportar: " + e.message);
  }
}

async function exportarAltasExcel() {
  try {
    const { cabecalhos, linhas } = await buscarTodasAltasParaExportar();
    gerarExcel(cabecalhos, linhas, "altas");
  } catch (e) {
    alert("Erro ao buscar dados para exportar: " + e.message);
  }
}

async function carregarAltas(pagina) {
  const tbody = document.getElementById("tbody-altas");
  const contador = document.getElementById("contador-altas");
  const paginacao = document.getElementById("paginacao-altas");
  try {
    const resp = await apiFetchMaisRecente("altas", `/api/altas?${construirParamsAltas({ pagina }).toString()}`);
    if (resp === null) return;
    const lista = resp.itens;
    altasPaginaAtual = resp.pagina;
    altasTotal = resp.total;
    altasCache = Object.fromEntries(lista.map((a) => [a.isn_internacao_leito, a]));
    contador.textContent = `${resp.total} pendente(s)`;
    document.getElementById("kpi-total-altas").textContent = resp.total;
    definirContadorAba("altas", resp.total);

    paginacao.style.display = resp.total_paginas > 1 ? "flex" : "none";
    document.getElementById("altas-pagina-info").textContent = `Página ${resp.pagina} de ${resp.total_paginas}`;
    document.getElementById("btn-altas-anterior").disabled = resp.pagina <= 1;
    document.getElementById("btn-altas-proxima").disabled = resp.pagina >= resp.total_paginas;

    if (!lista.length) {
      const semFiltro = document.getElementById("filtro-prazo-altas").value
        ? "Nenhuma alta pendente neste prazo."
        : "Nenhuma alta pendente de registro.";
      tbody.innerHTML = `<tr><td colspan="12" class="vazio-estado">${esc(mensagemVazioSOP(semFiltro))}</td></tr>`;
      return;
    }

    tbody.innerHTML = lista.map((a) => `
      <tr>
        ${celulaSelecaoLote("altas", a.isn_internacao_leito, a.num_prontuario || a.isn_internacao,
          !!a.num_prontuario, "Sem número de prontuário no sistema hospitalar")}
        <td>${esc(a.isn_internacao)}</td>
        <td>${a.num_prontuario ? esc(a.num_prontuario) : '<span class="texto-suave">não informado</span>'}${etiqueta24h(a.internacao_total_dias)}</td>
        <td>${esc(a.paciente_nome)}</td>
        <td>${esc(a.unidade_nome || "-")}</td>
        <td>${esc(formatarDataSimples(a.dat_internacao))}</td>
        <td>${esc(formatarDataSimples(a.dat_alta))}${esc(a.hor_alta ? " " + formatarHora(a.hor_alta) : "")}${etiquetaAltaRelatorio(a)}</td>
        <td><span class="badge ${esc(DESTINO_BADGE_CLASSE[a.dsc_destino] || "badge-unidade")}">${esc(a.dsc_destino || "-")}</span></td>
        <td>${esc(a.dsc_motivo_alta || "-")}</td>
        <td>${formatarTimerHorasUteis(a.horas_uteis_desde_alta)}</td>
        <td>${badgeDiasAlta(a.dias_desde_alta)}</td>
        <td class="acoes-linha">
          ${a.num_prontuario
            ? `<button class="acao-edicao btn btn-laranja btn-sm" onclick="abrirModalRegistrarAlta(${esc(a.isn_internacao_leito)})">Registrar no Fluxo</button>`
            : `<button class="acao-edicao btn btn-ghost btn-sm" disabled title="Sem número de prontuário no sistema hospitalar">Registrar no Fluxo</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    altasCache = {};
    altasTotal = 0;
    contador.textContent = "0 pendente(s)";
    document.getElementById("kpi-total-altas").textContent = 0;
    definirContadorAba("altas", 0);
    paginacao.style.display = "none";
    tbody.innerHTML = `<tr><td colspan="12" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function abrirModalRegistrarAlta(isn) {
  const a = altasCache[isn];
  if (!a) return;

  if (!a.num_prontuario) {
    alert("Esta alta não possui número de prontuário informado no sistema hospitalar e não pode ser registrada no fluxo.");
    return;
  }

  document.getElementById("alta-paciente-nome").textContent = a.paciente_nome || "-";
  document.getElementById("alta-unidade-nome").textContent = a.unidade_nome || "-";
  document.getElementById("alta-data-internacao").textContent = formatarDataSimples(a.dat_internacao);
  document.getElementById("alta-data-alta").textContent = `${formatarDataSimples(a.dat_alta)}${a.hor_alta ? " " + formatarHora(a.hor_alta) : ""}`;
  document.getElementById("alta-numero-prontuario").textContent = a.num_prontuario;
  document.getElementById("alta-destino").textContent = a.dsc_destino || "-";
  document.getElementById("alta-motivo").textContent = a.dsc_motivo_alta || "-";

  const form = document.getElementById("form-registrar-alta");
  form.reset();
  form.querySelector('[name="isn_internacao_leito"]').value = a.isn_internacao_leito;

  abrirModal("modal-registrar-alta");
}

async function carregarDevolvidos() {
  const params = construirParamsSOP({ status: "sop", aguardando_sop: "1" });
  const tbody = document.getElementById("tbody-devolvidos");
  try {
    const lista = await apiFetchMaisRecente("devolvidos", `/api/prontuarios?${params.toString()}`);
    if (lista === null) return;
    devolvidosCache = lista;
    renderizarDevolvidos(1);
  } catch (e) {
    devolvidosCache = [];
    renderizarDevolvidos(1);
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarDevolvidos(pagina) {
  const tbody = document.getElementById("tbody-devolvidos");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(ordenarParaTela("tbody-devolvidos", devolvidosCache, linhaDevolvido), pagina);
  devolvidosPaginaAtual = paginaAtual;
  atualizarControlesPaginacao("devolvidos", paginaAtual, totalPaginas);
  definirContadorAba("devolvidos", devolvidosCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">${esc(mensagemVazioSOP("Nenhum prontuário devolvido aguardando recebimento."))}</td></tr>`;
    return;
  }
  tbody.innerHTML = itens.map(linhaDevolvido).join("");
}

const ORIGEM_DEVOLVIDO = { unidade: "Unidade", contas_medicas: "Contas Médicas" };

function linhaDevolvido(p) {
  return `
    <tr>
      ${celulaSelecaoLote("devolvidos", p.id, p.numero_prontuario)}
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}${etiquetaAltaRelatorio(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td><span class="badge badge-media">${esc(ORIGEM_DEVOLVIDO[p.devolvido_sop_por] || p.devolvido_sop_por || "-")}</span></td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td>${p.pendencias_abertas > 0
          ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
          : `<span class="badge badge-ok">Sem pendência</span>`}</td>
      <td>${esc(formatarData(p.entrou_sop_em || p.atualizado_em))}</td>
      <td class="acoes-linha">
        <button class="acao-edicao btn btn-primario btn-sm" onclick="confirmarRecebimentoSop(${esc(p.id)})">Confirmar Recebimento</button>
      </td>
    </tr>
  `;
}

async function confirmarRecebimentoSop(id) {
  if (!confirm("Confirmar o recebimento deste prontuário devolvido?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/confirmar-recebimento-sop`, { method: "POST" });
    carregarDevolvidos();
    carregarSOP();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarEnviadosUnidade() {
  const params = construirParamsSOP({ status: "unidade" });
  const tbody = document.getElementById("tbody-enviados-unidade");
  try {
    const lista = await apiFetchMaisRecente("enviados-unidade", `/api/prontuarios?${params.toString()}`);
    if (lista === null) return;
    // Quem esta ha mais tempo na unidade aparece primeiro.
    lista.sort((a, b) => (b.horas_uteis_desde_envio_unidade ?? -1) - (a.horas_uteis_desde_envio_unidade ?? -1));
    enviadosUnidadeCache = lista;
    renderizarEnviadosUnidade(1);
  } catch (e) {
    enviadosUnidadeCache = [];
    renderizarEnviadosUnidade(1);
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarEnviadosUnidade(pagina) {
  const tbody = document.getElementById("tbody-enviados-unidade");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(ordenarParaTela("tbody-enviados-unidade", enviadosUnidadeCache, linhaEnviadoUnidade), pagina);
  enviadosUnidadePaginaAtual = paginaAtual;
  atualizarControlesPaginacao("enviados-unidade", paginaAtual, totalPaginas);
  definirContadorAba("enviados-unidade", enviadosUnidadeCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">${esc(mensagemVazioSOP("Nenhum prontuário enviado para a Unidade."))}</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map(linhaEnviadoUnidade).join("");
}

function linhaEnviadoUnidade(p) {
  return `
    <tr>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}${etiquetaAltaRelatorio(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td>${formatarTimerHorasUteis(p.horas_uteis_desde_envio_unidade)}</td>
      <td data-ordem="${esc(p.recebido_unidade_em ? formatarData(p.recebido_unidade_em) : "")}">${p.recebido_unidade_em
          ? `<span class="badge badge-ok">Recebido ${esc(formatarData(p.recebido_unidade_em))}</span>`
          : `<span class="badge badge-media">Aguardando confirmação</span>`}</td>
      <td>${p.pendencias_abertas > 0
          ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
          : `<span class="badge badge-ok">Sem pendência</span>`}</td>
      <td>${esc(formatarData(p.enviado_unidade_em || p.atualizado_em))}</td>
    </tr>
  `;
}

async function carregarEnviadosContas() {
  const params = construirParamsSOP({ status: "contas_medicas" });
  const tbody = document.getElementById("tbody-enviados-contas");
  try {
    const lista = await apiFetchMaisRecente("enviados-contas", `/api/prontuarios?${params.toString()}`);
    if (lista === null) return;
    enviadosContasCache = lista;
    renderizarEnviadosContas(1);
  } catch (e) {
    enviadosContasCache = [];
    renderizarEnviadosContas(1);
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarEnviadosContas(pagina) {
  const tbody = document.getElementById("tbody-enviados-contas");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(ordenarParaTela("tbody-enviados-contas", enviadosContasCache, linhaEnviadoContas), pagina);
  enviadosContasPaginaAtual = paginaAtual;
  atualizarControlesPaginacao("enviados-contas", paginaAtual, totalPaginas);
  definirContadorAba("enviados-contas", enviadosContasCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">${esc(mensagemVazioSOP("Nenhum prontuário enviado para Contas Médicas ainda."))}</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map(linhaEnviadoContas).join("");
}

function linhaEnviadoContas(p) {
  return `
    <tr>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}${etiquetaAltaRelatorio(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${p.pendencias_abertas > 0
          ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
          : `<span class="badge badge-ok">Sem pendência</span>`}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
    </tr>
  `;
}
