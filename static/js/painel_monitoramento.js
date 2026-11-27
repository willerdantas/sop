/**
 * painel_monitoramento.js
 * Quantidade de prontuarios por status (sempre atual, sem filtro de data),
 * totais por usuario no periodo filtrado (em andamento/concluidas) e
 * grafico diario de prontuarios analisados. Compartilhado pelas paginas de
 * monitoramento do SOP e de Contas Medicas - cada uma define
 * PAINEL_MONITORAMENTO_URL com seu endpoint.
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
});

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
  const rotulo = document.getElementById("rotulo-periodo-usuarios");
  if (rotulo && dataInicio && dataFim) {
    rotulo.textContent = `· ${formatarDataSimples(dataInicio)} a ${formatarDataSimples(dataFim)}`;
  }

  const tbody = document.getElementById("tbody-usuarios-monitoramento");
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="3" class="vazio-estado">Nenhuma análise registrada neste período.</td></tr>`;
    return;
  }
  tbody.innerHTML = lista.map((u) => `
    <tr>
      <td><strong>${esc(u.nome)}</strong></td>
      <td>${esc(u.em_analise)}</td>
      <td>${esc(u.analisados)}</td>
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
 * no canvas indicado por "canvasId" (destroi e recria a cada chamada). */
function montarGraficoPorDia(canvasId, linhas) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || typeof Chart === "undefined") return;

  if (graficosAnalisesDia[canvasId]) {
    graficosAnalisesDia[canvasId].destroy();
    graficosAnalisesDia[canvasId] = null;
  }
  if (!linhas.length) {
    canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
    return;
  }

  const dias = [...new Set(linhas.map((l) => l.dia))].sort();
  const usuarios = [...new Set(linhas.map((l) => l.usuario))].sort();
  const mapa = new Map(linhas.map((l) => [`${l.dia}|${l.usuario}`, l.total]));

  const totalMaximo = Math.max(
    ...dias.map((dia) => usuarios.reduce((soma, usuario) => soma + (mapa.get(`${dia}|${usuario}`) || 0), 0)),
    1
  );

  const datasetsUsuarios = usuarios.map((usuario, i) => ({
    type: "bar",
    label: usuario,
    data: dias.map((dia) => mapa.get(`${dia}|${usuario}`) || 0),
    backgroundColor: CORES_GRAFICO_USUARIOS[i % CORES_GRAFICO_USUARIOS.length],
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

/** SOP tem um unico grafico com todos os usuarios; Contas Medicas separa em
 * dois (faturista/auditor_c_med), um grafico por perfil. */
function renderizarGraficoPorDia(linhas) {
  if (document.getElementById("grafico-analises-dia")) {
    montarGraficoPorDia("grafico-analises-dia", linhas);
  }
  if (document.getElementById("grafico-analises-dia-faturista")) {
    montarGraficoPorDia("grafico-analises-dia-faturista", linhas.filter((l) => l.perfil === "faturista"));
  }
  if (document.getElementById("grafico-analises-dia-auditor")) {
    montarGraficoPorDia("grafico-analises-dia-auditor", linhas.filter((l) => l.perfil === "auditor_c_med"));
  }
}
