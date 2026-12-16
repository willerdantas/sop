/**
 * unidade.js - Prontuários ainda na Unidade de origem
 * Lista prontuarios com status "unidade" e permite envia-los ao SOP.
 * Tres abas (Pendencias / Enviados / Na Unidade), cada uma paginada no
 * navegador a partir dos dados ja carregados.
 */

let pendenciasUnidadePaginaAtual = 1;
let enviadosUnidadePaginaAtual = 1;
let unidadePaginaAtual = 1;
let pendenciasUnidadeCache = [];
let enviadosUnidadeCache = [];
let unidadeCache = [];

document.addEventListener("DOMContentLoaded", () => {
  configurarAbas();
  carregarUnidade();
  carregarPendenciasUnidade();

  document.getElementById("btn-pendencias-unidade-anterior").addEventListener("click", () => renderizarPendenciasUnidade(pendenciasUnidadePaginaAtual - 1));
  document.getElementById("btn-pendencias-unidade-proxima").addEventListener("click", () => renderizarPendenciasUnidade(pendenciasUnidadePaginaAtual + 1));
  document.getElementById("btn-enviados-unidade-anterior").addEventListener("click", () => renderizarEnviados(enviadosUnidadePaginaAtual - 1));
  document.getElementById("btn-enviados-unidade-proxima").addEventListener("click", () => renderizarEnviados(enviadosUnidadePaginaAtual + 1));
  document.getElementById("btn-unidade-anterior").addEventListener("click", () => renderizarTabela(unidadePaginaAtual - 1));
  document.getElementById("btn-unidade-proxima").addEventListener("click", () => renderizarTabela(unidadePaginaAtual + 1));

  let timerBusca;
  ["filtro-nome", "filtro-numero", "filtro-data-inicio", "filtro-data-fim"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(timerBusca);
      timerBusca = setTimeout(carregarUnidade, 350);
    });
  });
});

async function carregarUnidade() {
  const nome = document.getElementById("filtro-nome").value.trim();
  const numero = document.getElementById("filtro-numero").value.trim();
  const dataInicio = document.getElementById("filtro-data-inicio").value;
  const dataFim = document.getElementById("filtro-data-fim").value;

  const params = new URLSearchParams({ status: "unidade" });
  if (nome) params.set("nome", nome);
  if (numero) params.set("numero", numero);
  if (dataInicio) params.set("data_inicio", dataInicio);
  if (dataFim) params.set("data_fim", dataFim);

  const tbody = document.getElementById("tbody-unidade");
  const tbodyEnviados = document.getElementById("tbody-enviados-unidade");
  try {
    const lista = await apiFetch(`/api/prontuarios?${params.toString()}`);
    enviadosUnidadeCache = lista.filter((p) => !p.recebido_unidade_em);
    unidadeCache = lista.filter((p) => p.recebido_unidade_em);

    renderizarEnviados(1);
    renderizarTabela(1);
    atualizarKpis(unidadeCache);

    direcionarAbaConformeBusca(!!(nome || numero), {
      "enviados": enviadosUnidadeCache.length,
      "unidade": unidadeCache.length,
    }, ["enviados", "unidade"]);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
    tbodyEnviados.innerHTML = `<tr><td colspan="7" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarEnviados(pagina) {
  const tbody = document.getElementById("tbody-enviados-unidade");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(enviadosUnidadeCache, pagina);
  enviadosUnidadePaginaAtual = paginaAtual;
  atualizarControlesPaginacao("enviados-unidade", paginaAtual, totalPaginas);
  definirContadorAba("enviados", enviadosUnidadeCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Nenhum prontuário aguardando confirmação.</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map((p) => `
    <tr>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${p.pendencias_abertas > 0
          ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
          : `<span class="badge badge-ok">Sem pendência</span>`}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        <button class="acao-edicao btn btn-primario btn-sm" onclick="confirmarRecebimentoUnidade(${esc(p.id)})">Recebido</button>
      </td>
    </tr>
  `).join("");
}

async function confirmarRecebimentoUnidade(id) {
  if (!confirm("Confirmar que este prontuário foi recebido fisicamente na unidade?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/confirmar-recebimento-unidade`, { method: "POST" });
    carregarUnidade();
  } catch (e) {
    alert(e.message);
  }
}

function atualizarKpis(lista) {
  document.getElementById("kpi-total-unidade").textContent = lista.length;
  document.getElementById("kpi-sem-pendencia").textContent = lista.filter(p => p.pendencias_abertas == 0).length;
  document.getElementById("kpi-com-pendencia").textContent = lista.filter(p => p.pendencias_abertas > 0).length;
  document.getElementById("kpi-urgentes").textContent = lista.filter(p => p.prioridade === "urgente").length;
}

function renderizarTabela(pagina) {
  const tbody = document.getElementById("tbody-unidade");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(unidadeCache, pagina);
  unidadePaginaAtual = paginaAtual;
  atualizarControlesPaginacao("unidade", paginaAtual, totalPaginas);
  definirContadorAba("unidade", unidadeCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Nenhum prontuário na unidade no momento.</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map((p) => `
    <tr>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${p.prioridade === "urgente" ? '<span class="badge badge-pendencia">Urgente</span>' : "Normal"}</td>
      <td>${esc(p.localizacao_fisica || "-")}</td>
      <td>${p.pendencias_abertas > 0
          ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
          : `<span class="badge badge-ok">Sem pendência</span>`}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${formatarTimerHorasUteis(p.horas_uteis_na_unidade)}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
      <td class="acoes-linha">
        <button class="acao-edicao btn btn-primario btn-sm" onclick="enviarParaSOP(${esc(p.id)})">Enviar p/ SOP</button>
      </td>
    </tr>
  `).join("");
}

async function enviarParaSOP(id) {
  if (!confirm("Confirmar envio deste prontuário para o SOP?")) return;

  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "sop", observacao: "Enviado pela Unidade de origem" }),
    });
    carregarUnidade();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarPendenciasUnidade() {
  const tbody = document.getElementById("tbody-pendencias-unidade");
  try {
    const lista = await apiFetch("/api/pendencias?minha_unidade=1");
    pendenciasUnidadeCache = lista.filter((p) => p.status !== "confirmada");
    renderizarPendenciasUnidade(1);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarPendenciasUnidade(pagina) {
  const tbody = document.getElementById("tbody-pendencias-unidade");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(pendenciasUnidadeCache, pagina);
  pendenciasUnidadePaginaAtual = paginaAtual;
  atualizarControlesPaginacao("pendencias-unidade", paginaAtual, totalPaginas);
  definirContadorAba("pendencias", pendenciasUnidadeCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Nenhuma pendência pendente para esta unidade.</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map((p) => `
    <tr>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.tipo_descricao || "-")}</td>
      <td>${esc(p.profissional || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_ocorrencia))}</td>
      <td>${badgeCriticidade(p.criticidade)}</td>
      <td style="max-width:260px;">${esc(p.descricao)}</td>
      <td>${badgeStatusPendencia(p.status)}</td>
      <td>${formatarTimerHorasUteis(p.horas_uteis_desde_abertura)}</td>
      <td class="acoes-linha">
        ${p.status === "resolvida"
          ? `<span class="texto-suave">Aguardando confirmação do SOP</span>`
          : `<button class="acao-edicao btn btn-primario btn-sm" onclick="resolverPendenciaUnidade(${esc(p.id)})">Resolver</button>`}
      </td>
    </tr>
  `).join("");
}

async function resolverPendenciaUnidade(id) {
  if (!confirm("Confirmar resolução desta pendência?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/resolver`, { method: "POST" });
    carregarPendenciasUnidade();
  } catch (e) {
    alert(e.message);
  }
}
