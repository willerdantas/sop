/**
 * localizacao_prontuario.js
 * Busca prontuarios por nome do paciente e/ou numero do prontuario
 * (/api/prontuarios, mesmos dados da lista de Contas Medicas), mostra onde
 * cada internacao esta agora e, abaixo, o historico de movimentacao da
 * internacao selecionada (/api/prontuarios/<id>/historico).
 */

const LOCALIZACAO = { lista: [], pagina: 1, selecionadoId: null };

document.addEventListener("DOMContentLoaded", () => {
  let timerBusca;
  ["filtro-nome", "filtro-numero"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(timerBusca);
      timerBusca = setTimeout(buscarLocalizacao, 350);
    });
  });

  document.getElementById("form-localizacao").addEventListener("submit", (ev) => {
    ev.preventDefault();
    clearTimeout(timerBusca);
    buscarLocalizacao();
  });

  document.getElementById("btn-localizacao-anterior")
    .addEventListener("click", () => renderizarLocalizacao(LOCALIZACAO.pagina - 1));
  document.getElementById("btn-localizacao-proxima")
    .addEventListener("click", () => renderizarLocalizacao(LOCALIZACAO.pagina + 1));

  // Clique (ou Enter) em uma linha mostra o historico dela.
  const tbody = document.getElementById("tbody-localizacao");
  tbody.addEventListener("click", (ev) => {
    const linha = ev.target.closest("tr[data-prontuario-id]");
    if (linha) selecionarProntuarioLocalizacao(Number(linha.dataset.prontuarioId));
  });
  tbody.addEventListener("keydown", (ev) => {
    if (ev.key !== "Enter" && ev.key !== " ") return;
    const linha = ev.target.closest("tr[data-prontuario-id]");
    if (!linha) return;
    ev.preventDefault();
    selecionarProntuarioLocalizacao(Number(linha.dataset.prontuarioId));
  });
});

function termosLocalizacao() {
  return {
    nome: document.getElementById("filtro-nome").value.trim(),
    numero: document.getElementById("filtro-numero").value.trim(),
  };
}

function mensagemTabelaLocalizacao(texto) {
  document.getElementById("tbody-localizacao").innerHTML =
    `<tr><td colspan="12" class="vazio-estado">${esc(texto)}</td></tr>`;
}

async function buscarLocalizacao() {
  const { nome, numero } = termosLocalizacao();
  const contador = document.getElementById("contador-localizacao");
  const kpi = document.getElementById("kpi-total-encontrados");

  if (!nome && !numero) {
    // Invalida uma busca ainda em andamento, para ela nao repovoar a tela.
    _ultimaRequisicaoPorChave.localizacao = (_ultimaRequisicaoPorChave.localizacao || 0) + 1;
    LOCALIZACAO.lista = [];
    LOCALIZACAO.selecionadoId = null;
    kpi.textContent = "--";
    contador.textContent = "Informe o nome ou o número do prontuário.";
    mensagemTabelaLocalizacao("Informe o nome ou o número do prontuário para buscar.");
    atualizarControlesPaginacao("localizacao", 1, 1);
    esconderHistoricoLocalizacao();
    return;
  }

  contador.textContent = "Buscando...";
  const params = new URLSearchParams();
  if (nome) params.set("nome", nome);
  if (numero) params.set("numero", numero);

  let lista;
  try {
    lista = await apiFetchMaisRecente("localizacao", `/api/prontuarios?${params}`);
  } catch (e) {
    LOCALIZACAO.lista = [];
    kpi.textContent = "--";
    contador.textContent = "Erro na busca";
    mensagemTabelaLocalizacao(`Erro ao buscar: ${e.message}`);
    atualizarControlesPaginacao("localizacao", 1, 1);
    esconderHistoricoLocalizacao();
    return;
  }
  if (lista === null) return; // chegou uma busca mais nova

  // Mais recente primeiro: as internacoes de um mesmo paciente ficam
  // em ordem, da ultima para a primeira.
  // (datas chegam como "Mon, 02 Nov 2026 ..." - comparar como data, nao texto)
  const tempo = (data) => (data ? new Date(data).getTime() || 0 : 0);
  lista.sort((a, b) => tempo(b.data_internacao) - tempo(a.data_internacao) || b.id - a.id);
  LOCALIZACAO.lista = lista;
  kpi.textContent = lista.length;
  contador.textContent = `${lista.length} prontuário(s)`;

  const aindaNaLista = lista.some((p) => p.id === LOCALIZACAO.selecionadoId);
  if (!aindaNaLista) LOCALIZACAO.selecionadoId = lista.length ? lista[0].id : null;
  renderizarLocalizacao(1);

  if (LOCALIZACAO.selecionadoId) carregarHistoricoLocalizacao(LOCALIZACAO.selecionadoId);
  else esconderHistoricoLocalizacao();
}

function renderizarLocalizacao(pagina) {
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(LOCALIZACAO.lista, pagina);
  LOCALIZACAO.pagina = paginaAtual;
  atualizarControlesPaginacao("localizacao", paginaAtual, totalPaginas);

  if (!itens.length) {
    mensagemTabelaLocalizacao("Nenhum prontuário encontrado para a busca informada.");
    return;
  }
  document.getElementById("tbody-localizacao").innerHTML = itens.map(linhaLocalizacao).join("");
}

function badgePendenciasLocalizacao(p) {
  const badge = p.pendencias_abertas > 0
    ? `<span class="badge badge-pendencia">${esc(p.pendencias_abertas)} aberta(s)</span>`
    : `<span class="badge badge-ok">Sem pendência</span>`;
  const notaFiscal = p.tem_pendencia_nota_fiscal
    ? ` <span class="badge badge-nota-fiscal">Nota Fiscal</span>`
    : "";
  return badge + notaFiscal;
}

function linhaLocalizacao(p) {
  const selecionado = p.id === LOCALIZACAO.selecionadoId;
  return `
    <tr data-prontuario-id="${esc(p.id)}" tabindex="0" class="linha-clicavel${selecionado ? " linha-selecionada" : ""}"
        aria-selected="${selecionado}" title="Ver histórico de movimentação">
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiquetasInternacao(p)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${badgeStatus(p.status_atual)}</td>
      <td>${esc(p.localizacao_fisica || "-")}</td>
      <td>${badgePendenciasLocalizacao(p)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td>${badgeDiasAlta(p.dias_desde_alta)}</td>
    </tr>
  `;
}

function selecionarProntuarioLocalizacao(id) {
  if (!id) return;
  LOCALIZACAO.selecionadoId = id;
  document.querySelectorAll("#tbody-localizacao tr[data-prontuario-id]").forEach((tr) => {
    const ativo = Number(tr.dataset.prontuarioId) === id;
    tr.classList.toggle("linha-selecionada", ativo);
    tr.setAttribute("aria-selected", String(ativo));
  });
  carregarHistoricoLocalizacao(id);
}

function esconderHistoricoLocalizacao() {
  _ultimaRequisicaoPorChave["historico-localizacao"] =
    (_ultimaRequisicaoPorChave["historico-localizacao"] || 0) + 1;
  document.getElementById("card-historico-localizacao").style.display = "none";
}

/** Setor de origem/destino de uma movimentacao: os status do fluxo e
 * "cadastro" (entrada do prontuario no fluxo). */
function badgeSetorLocalizacao(setor) {
  if (setor === "cadastro") return `<span class="badge badge-cadastro">Cadastro</span>`;
  return badgeStatus(setor);
}

/** "2d 4h", "5h 12min", "8min" a partir de milissegundos. */
function formatarPermanencia(ms) {
  if (ms === null || ms === undefined || isNaN(ms) || ms < 0) return "-";
  const minutosTotais = Math.floor(ms / 60000);
  const dias = Math.floor(minutosTotais / 1440);
  const horas = Math.floor((minutosTotais % 1440) / 60);
  const minutos = minutosTotais % 60;
  if (dias > 0) return `${dias}d ${horas}h`;
  if (horas > 0) return `${horas}h ${String(minutos).padStart(2, "0")}min`;
  return `${minutos}min`;
}

/** Agora na mesma "escala" das datas do backend (hora local lida como UTC,
 * ver formatarData em main.js). */
function agoraComoHoraLocalUtc() {
  return Date.now() - new Date().getTimezoneOffset() * 60000;
}

async function carregarHistoricoLocalizacao(id) {
  const card = document.getElementById("card-historico-localizacao");
  const tbody = document.getElementById("tbody-historico-localizacao");
  const titulo = document.getElementById("historico-localizacao-titulo");
  const p = LOCALIZACAO.lista.find((item) => item.id === id);

  card.style.display = "";
  titulo.textContent = p
    ? `Prontuário ${p.numero_prontuario} · ${p.paciente_nome}` +
      (p.isn_internacao ? ` · Internação ${p.isn_internacao}` : "")
    : "";
  tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Carregando...</td></tr>`;

  let historico;
  try {
    historico = await apiFetchMaisRecente("historico-localizacao", `/api/prontuarios/${id}/historico`);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Erro: ${esc(e.message)}</td></tr>`;
    return;
  }
  if (historico === null) return;

  if (!historico.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="vazio-estado">Sem movimentações registradas.</td></tr>`;
    return;
  }

  // A API devolve da mais recente para a mais antiga: a permanencia no
  // setor de destino vai ate a movimentacao seguinte (a anterior na lista);
  // a mais recente e o setor atual, contado ate agora.
  tbody.innerHTML = historico.map((h, i) => {
    const inicio = new Date(h.data_movimentacao).getTime();
    const fim = i === 0 ? agoraComoHoraLocalUtc() : new Date(historico[i - 1].data_movimentacao).getTime();
    const permanencia = formatarPermanencia(fim - inicio);
    return `
      <tr${i === 0 ? ' class="linha-setor-atual"' : ""}>
        <td>${esc(formatarData(h.data_movimentacao))}</td>
        <td>${badgeSetorLocalizacao(h.origem)}</td>
        <td>${badgeSetorLocalizacao(h.destino)}</td>
        <td>${esc(h.usuario_nome || "Sistema")}</td>
        <td>${esc(permanencia)}${i === 0 ? ' <span class="texto-suave">(setor atual)</span>' : ""}</td>
        <td>${esc(h.observacao || "-")}</td>
      </tr>
    `;
  }).join("");
}
