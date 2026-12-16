/**
 * painel_monitoramento.js
 * Quantidade de prontuarios por status (sempre atual, sem filtro de data),
 * totais por usuario e grafico diario de prontuarios analisados.
 * Compartilhado pelas paginas de monitoramento do SOP e de Contas Medicas -
 * cada uma define PAINEL_MONITORAMENTO_URL com seu endpoint (Contas Medicas
 * define tambem COLUNAS_USUARIOS_MONITORAMENTO, os totais da tabela).
 */

const DIAS_PERIODO_PADRAO = 30;

document.addEventListener("DOMContentLoaded", () => {
  aplicarPeriodoPadrao();
  carregarPainelMonitoramento();

  document.getElementById("btn-aplicar-filtro-periodo").addEventListener("click", carregarPainelMonitoramento);
  document.getElementById("btn-resetar-filtro-periodo").addEventListener("click", () => {
    aplicarPeriodoPadrao();
    carregarPainelMonitoramento();
  });

  // Relatorio de envios para Contas Medicas (so no Monitoramento SOP).
  const campoDataRelatorio = document.getElementById("relatorio-envios-data");
  if (campoDataRelatorio) {
    campoDataRelatorio.value = formatarDataInput(new Date());
    document.getElementById("btn-gerar-relatorio-envios").addEventListener("click", gerarRelatorioEnviosCM);
    document.getElementById("btn-imprimir-relatorio-envios").addEventListener("click", () => {
      const data = document.getElementById("tbody-relatorio-envios").dataset.dataRelatorio || "";
      imprimirPDF("tbody-relatorio-envios",
        `Prontuários Enviados para Contas Médicas${data ? ` - ${data}` : ""}`,
        `envios_contas_medicas${data ? `_${data.split("/").reverse().join("-")}` : ""}`);
    });
  }
});

/** Lista dos prontuarios enviados pelo SOP para Contas Medicas na data
 * escolhida, com exportacao para PDF/Excel. */
async function gerarRelatorioEnviosCM() {
  const data = document.getElementById("relatorio-envios-data").value;
  const tbody = document.getElementById("tbody-relatorio-envios");
  const rotulo = document.getElementById("rotulo-relatorio-envios");
  const exportar = document.getElementById("exportar-relatorio-envios");
  if (!data) {
    alert("Informe a data do envio.");
    return;
  }
  exportar.hidden = true;
  rotulo.textContent = "";
  tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Carregando...</td></tr>`;
  try {
    const dados = await apiFetch(`/api/painel-monitoramento-sop/envios-contas-medicas?data=${encodeURIComponent(data)}`);
    renderizarRelatorioEnviosCM(dados.prontuarios || [], dados.data);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Erro ao gerar o relatório: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarRelatorioEnviosCM(lista, data) {
  const tbody = document.getElementById("tbody-relatorio-envios");
  const rotulo = document.getElementById("rotulo-relatorio-envios");
  const [ano, mes, dia] = String(data || "").split("-");
  const dataBr = ano ? `${dia}/${mes}/${ano}` : "";
  rotulo.textContent = `${lista.length} prontuário(s) enviado(s) em ${dataBr}.`;
  tbody.dataset.dataRelatorio = dataBr;
  document.getElementById("exportar-relatorio-envios").hidden = !lista.length;
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Nenhum prontuário enviado para Contas Médicas em ${esc(dataBr)}.</td></tr>`;
    return;
  }
  tbody.innerHTML = lista.map((p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario || "-")}</strong></td>
      <td>${esc(p.paciente_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${esc(p.destino || "-")}</td>
      <td>${esc(p.enviado_por || "-")}</td>
      <td>${esc(formatarData(p.enviado_em))}</td>
      <td>${esc(p.recebido_por || "-")}</td>
      <td>${esc(p.recebido_em ? formatarData(p.recebido_em) : "-")}</td>
    </tr>`).join("");
}

function formatarDataInput(data) {
  const dois = (n) => String(n).padStart(2, "0");
  return `${data.getFullYear()}-${dois(data.getMonth() + 1)}-${dois(data.getDate())}`;
}

function aplicarPeriodoPadrao() {
  const hoje = new Date();
  const inicio = new Date(hoje);
  inicio.setDate(inicio.getDate() - DIAS_PERIODO_PADRAO);
  document.getElementById("filtro-data-fim").value = formatarDataInput(hoje);
  document.getElementById("filtro-data-inicio").value = formatarDataInput(inicio);
}

async function carregarPainelMonitoramento() {
  const dataInicio = document.getElementById("filtro-data-inicio").value;
  const dataFim = document.getElementById("filtro-data-fim").value;
  const params = new URLSearchParams();
  if (dataInicio) params.set("data_inicio", dataInicio);
  if (dataFim) params.set("data_fim", dataFim);

  try {
    const dados = await apiFetch(`${PAINEL_MONITORAMENTO_URL}?${params.toString()}`);
    renderizarStatus(dados.por_status);
    renderizarUsuarios(dados.usuarios, dados.data_inicio, dados.data_fim);
    renderizarGraficoPorDia(dados.por_dia);
    if (dados.envios_contas_medicas) {
      renderizarEnviosContasMedicas(dados.envios_contas_medicas, dados.data_inicio, dados.data_fim);
    }
  } catch (e) {
    document.getElementById("linha-kpis-status").innerHTML =
      `<div class="kpi-card"><div class="kpi-desc">Erro ao carregar: ${esc(e.message)}</div></div>`;
  }
}

function renderizarStatus(lista) {
  const container = document.getElementById("linha-kpis-status");
  container.innerHTML = lista.map((s) => `
    <div class="kpi-card">
      <div class="kpi-num">${esc(s.total)}</div>
      <div class="kpi-desc">${esc(s.label)}</div>
    </div>
  `).join("");
}

function renderizarUsuarios(lista, dataInicio, dataFim) {
  const colunas = typeof COLUNAS_USUARIOS_MONITORAMENTO !== "undefined"
    ? COLUNAS_USUARIOS_MONITORAMENTO : ["em_analise", "analisados"];
  const rotulo = document.getElementById("rotulo-periodo-usuarios");
  if (rotulo && dataInicio && dataFim) {
    rotulo.textContent = `· ${formatarDataSimples(dataInicio)} a ${formatarDataSimples(dataFim)}`;
  }

  const tbody = document.getElementById("tbody-usuarios-monitoramento");
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="${colunas.length + 1}" class="vazio-estado">Nenhuma análise registrada neste período.</td></tr>`;
    return;
  }
  tbody.innerHTML = lista.map((u) => `
    <tr>
      <td><strong>${esc(u.nome)}</strong></td>
      ${colunas.map((c) => `<td>${esc(u[c])}</td>`).join("")}
    </tr>
  `).join("");
}

const CORES_GRAFICO_USUARIOS = [
  "#00A1A2", "#EB600A", "#2E758C", "#F3A133", "#3BB5A3", "#53B7D9", "#9A6115", "#38464D",
];

if (typeof Chart !== "undefined" && typeof ChartDataLabels !== "undefined") {
  Chart.register(ChartDataLabels);
  Chart.defaults.set("plugins.datalabels", { display: false });
}

const graficosAnalisesDia = {};

/** Barras empilhadas (uma faixa por usuario) + linha de total por dia, com
 * os valores do total sempre visiveis (nao so ao passar o mouse). Desenha
 * no canvas indicado por "canvasId" (destroi e recria a cada chamada).
 * "todosUsuarios" fixa a cor de cada usuario entre os graficos da pagina. */
function montarGraficoPorDia(canvasId, linhas, todosUsuarios) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || typeof Chart === "undefined") return;

  if (graficosAnalisesDia[canvasId]) {
    graficosAnalisesDia[canvasId].destroy();
    graficosAnalisesDia[canvasId] = null;
  }
  let vazio = canvas.parentElement.querySelector(".grafico-vazio");
  if (!vazio) {
    vazio = document.createElement("p");
    vazio.className = "grafico-vazio vazio-estado";
    vazio.textContent = "Nenhum prontuário no período.";
    canvas.after(vazio);
  }
  vazio.hidden = linhas.length > 0;
  canvas.hidden = !linhas.length;
  if (!linhas.length) return;

  const dias = [...new Set(linhas.map((l) => l.dia))].sort();
  const usuarios = [...new Set(linhas.map((l) => l.usuario))].sort();
  const cores = todosUsuarios || usuarios;
  // Soma: o mesmo usuario pode ter mais de uma linha no dia (um por tipo).
  const mapa = new Map();
  linhas.forEach((l) => {
    const chave = `${l.dia}|${l.usuario}`;
    mapa.set(chave, (mapa.get(chave) || 0) + Number(l.total));
  });

  const totalMaximo = Math.max(
    ...dias.map((dia) => usuarios.reduce((soma, usuario) => soma + (mapa.get(`${dia}|${usuario}`) || 0), 0)),
    1
  );

  const datasetsUsuarios = usuarios.map((usuario) => ({
    type: "bar",
    label: usuario,
    data: dias.map((dia) => mapa.get(`${dia}|${usuario}`) || 0),
    backgroundColor: CORES_GRAFICO_USUARIOS[cores.indexOf(usuario) % CORES_GRAFICO_USUARIOS.length],
    stack: "dias",
    order: 2,
    maxBarThickness: 26,
    categoryPercentage: 0.5,
    barPercentage: 0.9,
  }));

  const datasetTotal = {
    type: "line",
    label: "Total",
    data: dias.map((dia) => usuarios.reduce((soma, usuario) => soma + (mapa.get(`${dia}|${usuario}`) || 0), 0)),
    borderColor: "#D32F2F",
    backgroundColor: "#D32F2F",
    borderWidth: 3,
    pointRadius: 4,
    pointBackgroundColor: "#D32F2F",
    pointBorderColor: "#fff",
    pointBorderWidth: 2,
    tension: 0.25,
    fill: false,
    order: 1,
    datalabels: {
      display: true,
      align: "top",
      anchor: "end",
      offset: 6,
      clip: false,
      color: "#fff",
      backgroundColor: "#D32F2F",
      borderRadius: 4,
      padding: { top: 3, bottom: 3, left: 6, right: 6 },
      font: { weight: "bold", size: 11 },
    },
  };

  graficosAnalisesDia[canvasId] = new Chart(canvas, {
    data: {
      labels: dias.map(formatarDataSimples),
      datasets: [...datasetsUsuarios, datasetTotal],
    },
    options: {
      responsive: true,
      layout: { padding: { top: 28 } },
      scales: {
        x: { stacked: true },
        y: { stacked: true, beginAtZero: true, suggestedMax: Math.ceil(totalMaximo * 1.15), ticks: { precision: 0 } },
      },
      plugins: { legend: { position: "bottom" } },
    },
  });
}

/* Envios do SOP para Contas Medicas por dia: barras empilhadas
 * Confirmado (base) / Nao confirmado (topo). Cores fixas por serie (nao
 * mudam com o filtro), validadas para daltonismo. */
const SERIES_ENVIOS_CM = [
  { chave: "confirmados", rotulo: "Recebimento confirmado", cor: "#00A1A2" },
  { chave: "nao_confirmados", rotulo: "Não confirmado", cor: "#EB600A" },
];
let graficoEnviosCM = null;

function renderizarEnviosContasMedicas(linhas, dataInicio, dataFim) {
  const canvas = document.getElementById("grafico-envios-contas-medicas");
  if (!canvas) return;
  const rotulo = document.getElementById("rotulo-periodo-envios-cm");
  if (rotulo && dataInicio && dataFim) {
    rotulo.textContent = `· ${formatarDataSimples(dataInicio)} a ${formatarDataSimples(dataFim)}`;
  }

  const total = (chave) => linhas.reduce((soma, l) => soma + Number(l[chave] || 0), 0);
  const confirmados = total("confirmados");
  const naoConfirmados = total("nao_confirmados");
  document.getElementById("kpis-envios-cm").innerHTML = [
    [confirmados + naoConfirmados, "Enviados no período"],
    [confirmados, "Recebimento confirmado"],
    [naoConfirmados, "Não confirmados"],
  ].map(([n, desc]) => `
    <div class="kpi-card">
      <div class="kpi-num">${esc(n)}</div>
      <div class="kpi-desc">${esc(desc)}</div>
    </div>`).join("");

  document.getElementById("tbody-envios-cm").innerHTML = linhas.length
    ? linhas.map((l) => `
      <tr>
        <td>${esc(formatarDataSimples(l.dia))}</td>
        <td>${esc(l.confirmados)}</td>
        <td>${esc(l.nao_confirmados)}</td>
        <td><strong>${esc(Number(l.confirmados) + Number(l.nao_confirmados))}</strong></td>
      </tr>`).join("")
    : `<tr><td colspan="4" class="vazio-estado">Nenhum envio no período.</td></tr>`;

  if (graficoEnviosCM) {
    graficoEnviosCM.destroy();
    graficoEnviosCM = null;
  }
  const vazio = document.getElementById("vazio-envios-cm");
  vazio.hidden = linhas.length > 0;
  canvas.hidden = !linhas.length;
  if (!linhas.length || typeof Chart === "undefined") return;

  graficoEnviosCM = new Chart(canvas, {
    type: "bar",
    data: {
      labels: linhas.map((l) => formatarDataSimples(l.dia)),
      datasets: SERIES_ENVIOS_CM.map((s, i) => ({
        label: s.rotulo,
        data: linhas.map((l) => Number(l[s.chave] || 0)),
        backgroundColor: s.cor,
        // 2px de separacao (cor da superficie) entre os segmentos empilhados.
        borderColor: "#fff",
        borderWidth: { top: 2, right: 0, bottom: 0, left: 0 },
        borderRadius: i === SERIES_ENVIOS_CM.length - 1 ? { topLeft: 4, topRight: 4 } : 0,
        borderSkipped: false,
        stack: "envios",
        maxBarThickness: 26,
        categoryPercentage: 0.5,
        barPercentage: 0.9,
      })),
    },
    options: {
      responsive: true,
      interaction: { mode: "index", intersect: false },
      scales: {
        x: { stacked: true, grid: { display: false } },
        y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
      },
      plugins: {
        legend: { position: "bottom" },
        tooltip: {
          callbacks: {
            footer: (itens) => `Total: ${itens.reduce((soma, it) => soma + it.parsed.y, 0)}`,
          },
        },
      },
    },
  });
}

/** SOP tem um unico grafico com todos os usuarios. Contas Medicas tem o geral
 * e um por producao: faturista (enviados para Digitacao pelo perfil), auditor
 * e conferencia de nota (devolvidos ao Faturamento a partir dessas etapas) e
 * digitacao (marcados como Faturado a partir da Digitacao). */
function renderizarGraficoPorDia(linhas) {
  const todosUsuarios = [...new Set(linhas.map((l) => l.usuario))].sort();
  const montar = (canvasId, filtro) => montarGraficoPorDia(canvasId, linhas.filter(filtro), todosUsuarios);
  montar("grafico-analises-dia", () => true);
  montar("grafico-analises-dia-faturista", (l) => l.tipo === "digitacao" && l.perfil === "faturista");
  montar("grafico-analises-dia-auditor", (l) => l.tipo === "auditoria");
  montar("grafico-analises-dia-conferencia", (l) => l.tipo === "conferencia_nota");
  montar("grafico-analises-dia-digitacao", (l) => l.tipo === "faturado");
}
