/**
 * exames.js - aba "Exames" de Cadastros.
 * Carrega uma vez todos os exames de t_exame (/api/exames) e filtra no
 * navegador a cada tecla (nome, codigo ou classificacao, sem diferenciar
 * acento/maiuscula), alem dos filtros de classificacao e situacao. Cada caixa marca/desmarca o exame para o relatorio de
 * Contas Medicas (/api/exames/relatorio). A caixa "Quebra por Competência"
 * (so nos marcados) faz o exame sair em uma linha por mes dentro da AIH
 * (/api/exames/quebra-competencia).
 */

const EXAMES = { todos: [], filtrados: [], pagina: 1 };
const EXAMES_POR_PAGINA = 50;

document.addEventListener("DOMContentLoaded", () => {
  carregarExames();

  document.getElementById("filtro-busca-exame").addEventListener("input", () => aplicarFiltroExames());
  document.getElementById("filtro-situacao-exame").addEventListener("change", () => aplicarFiltroExames());
  document.getElementById("filtro-classificacao-exame").addEventListener("change", () => aplicarFiltroExames());
  document.getElementById("btn-exames-anterior").addEventListener("click", () => renderizarExames(EXAMES.pagina - 1));
  document.getElementById("btn-exames-proxima").addEventListener("click", () => renderizarExames(EXAMES.pagina + 1));
  document.getElementById("btn-marcar-exibidos").addEventListener("click", () => marcarExibidos(true));
  document.getElementById("btn-desmarcar-exibidos").addEventListener("click", () => marcarExibidos(false));

  document.getElementById("tbody-exames").addEventListener("change", (ev) => {
    const quebra = ev.target.closest("input[data-quebra-isn]");
    if (quebra) {
      marcarQuebraExame(Number(quebra.dataset.quebraIsn), quebra.checked, quebra);
      return;
    }
    const caixa = ev.target.closest("input[data-isn-exame]");
    if (caixa) marcarExames([Number(caixa.dataset.isnExame)], caixa.checked, caixa);
  });
});

/** Minusculas e sem acento, para a busca. */
function normalizarExame(texto) {
  return String(texto || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

async function carregarExames() {
  const tbody = document.getElementById("tbody-exames");
  try {
    const lista = await apiFetch("/api/exames");
    EXAMES.todos = lista.map((ex) => ({
      ...ex,
      // Busca tambem pelo codigo SIGTAP (com ou sem pontos).
      _busca: normalizarExame(`${ex.isn_exame} ${ex.dsc_exame} ${ex.classificacao || ""} ${ex.codigo_sigtap || ""} ${ex.codigo_sigtap_formatado || ""}`),
    }));
    preencherFiltroClassificacao();
    aplicarFiltroExames();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">Erro ao carregar os exames: ${esc(e.message)}</td></tr>`;
    document.getElementById("contador-exames").textContent = "Erro";
  }
}

/** Valor do filtro para exames sem classificacao (nao colide com nomes reais). */
const SEM_CLASSIFICACAO = "__sem_classificacao__";

/** Opcoes do filtro de classificacao: as classificacoes presentes na lista,
 *  em ordem alfabetica, com a quantidade de exames de cada uma. */
function preencherFiltroClassificacao() {
  const select = document.getElementById("filtro-classificacao-exame");
  const contagem = new Map();
  EXAMES.todos.forEach((ex) => {
    const chave = ex.classificacao || SEM_CLASSIFICACAO;
    contagem.set(chave, (contagem.get(chave) || 0) + 1);
  });
  const nomes = [...contagem.keys()].filter((c) => c !== SEM_CLASSIFICACAO)
    .sort((a, b) => a.localeCompare(b, "pt-BR"));
  const opcoes = nomes.map((c) => `<option value="${esc(c)}">${esc(c)} (${contagem.get(c)})</option>`);
  if (contagem.has(SEM_CLASSIFICACAO)) {
    opcoes.push(`<option value="${SEM_CLASSIFICACAO}">Sem classificação (${contagem.get(SEM_CLASSIFICACAO)})</option>`);
  }
  select.innerHTML = `<option value="">Todas</option>${opcoes.join("")}`;
}

function aplicarFiltroExames() {
  const termos = normalizarExame(document.getElementById("filtro-busca-exame").value).split(/\s+/).filter(Boolean);
  const situacao = document.getElementById("filtro-situacao-exame").value;
  const classificacao = document.getElementById("filtro-classificacao-exame").value;
  EXAMES.filtrados = EXAMES.todos.filter((ex) => {
    if (situacao === "marcados" && !ex.no_relatorio) return false;
    if (situacao === "nao-marcados" && ex.no_relatorio) return false;
    if (classificacao === SEM_CLASSIFICACAO) {
      if (ex.classificacao) return false;
    } else if (classificacao && ex.classificacao !== classificacao) {
      return false;
    }
    // Todas as palavras digitadas precisam aparecer (em qualquer ordem).
    return termos.every((t) => ex._busca.includes(t));
  });
  renderizarExames(1);
}

function atualizarResumoExames() {
  const marcados = EXAMES.todos.filter((ex) => ex.no_relatorio).length;
  document.getElementById("kpi-exames-marcados").textContent = marcados;
  document.getElementById("aviso-nenhum-marcado").style.display = marcados === 0 && EXAMES.todos.length ? "" : "none";
  const n = EXAMES.filtrados.length;
  document.getElementById("contador-exames").textContent =
    n === EXAMES.todos.length ? `${n} exame(s)` : `${n} de ${EXAMES.todos.length} exame(s)`;
  document.getElementById("btn-marcar-exibidos").disabled = !EXAMES.filtrados.some((ex) => !ex.no_relatorio);
  document.getElementById("btn-desmarcar-exibidos").disabled = !EXAMES.filtrados.some((ex) => ex.no_relatorio);
}

function renderizarExames(pagina) {
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(EXAMES.filtrados, pagina, EXAMES_POR_PAGINA);
  EXAMES.pagina = paginaAtual;
  atualizarControlesPaginacao("exames", paginaAtual, totalPaginas);
  atualizarResumoExames();

  const tbody = document.getElementById("tbody-exames");
  if (!itens.length) {
    const msg = EXAMES.todos.length
      ? "Nenhum exame encontrado para a busca."
      : "Nenhum exame cadastrado no sistema hospitalar.";
    tbody.innerHTML = `<tr><td colspan="7" class="vazio-estado">${esc(msg)}</td></tr>`;
    return;
  }
  tbody.innerHTML = itens.map(linhaExame).join("");
}

function linhaExame(ex) {
  const id = `exame-relatorio-${ex.isn_exame}`;
  const marcadoPor = ex.no_relatorio
    ? `${esc(ex.marcado_por_nome || "-")}<div class="texto-suave">${esc(formatarData(ex.marcado_em))}</div>`
    : "-";
  return `
    <tr${ex.no_relatorio ? ' class="exame-no-relatorio"' : ""}>
      <td><input type="checkbox" id="${id}" data-isn-exame="${esc(ex.isn_exame)}"${ex.no_relatorio ? " checked" : ""}${somenteLeitura() ? " disabled" : ""}
           aria-label="Incluir ${esc(ex.dsc_exame || "exame")} no relatório"></td>
      <td>${esc(ex.isn_exame)}</td>
      <td><label for="${id}" style="cursor:pointer;"><strong>${esc(ex.dsc_exame || "Sem nome")}</strong></label></td>
      <td>${esc(ex.codigo_sigtap_formatado || "-")}</td>
      <td>${esc(ex.classificacao || "Sem classificação")}</td>
      <td><input type="checkbox" data-quebra-isn="${esc(ex.isn_exame)}"${ex.quebra_competencia ? " checked" : ""}${!ex.no_relatorio || somenteLeitura() ? " disabled" : ""}
           title="${ex.no_relatorio ? "Uma linha por mês (competência) dentro da AIH" : "Marque o exame para o relatório antes"}"
           aria-label="Quebra por competência de ${esc(ex.dsc_exame || "exame")}"></td>
      <td>${marcadoPor}</td>
    </tr>
  `;
}

/** Grava a marcacao; em caso de erro desfaz a caixa e avisa. */
async function marcarExames(isns, noRelatorio, caixa) {
  if (caixa) caixa.disabled = true;
  try {
    await apiFetch("/api/exames/relatorio", {
      method: "POST",
      body: JSON.stringify({ isn_exames: isns, no_relatorio: noRelatorio }),
    });
  } catch (e) {
    if (caixa) { caixa.checked = !noRelatorio; caixa.disabled = false; }
    alert(`Não foi possível salvar: ${e.message}`);
    return false;
  }
  const alvo = new Set(isns);
  const agora = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toUTCString();
  EXAMES.todos.forEach((ex) => {
    if (!alvo.has(ex.isn_exame) || ex.no_relatorio === noRelatorio) return;
    ex.no_relatorio = noRelatorio;
    // Desmarcar apaga a marcacao (e a quebra por competencia junto).
    if (!noRelatorio) ex.quebra_competencia = false;
    ex.marcado_em = noRelatorio ? agora : null;
    ex.marcado_por_nome = noRelatorio ? (USUARIO_NOME_EXAMES || "Você") : null;
  });
  // Com o filtro "Só os marcados/não marcados" a linha pode sair da lista.
  if (document.getElementById("filtro-situacao-exame").value) {
    const pagina = EXAMES.pagina;
    aplicarFiltroExames();
    renderizarExames(pagina);
  } else {
    renderizarExames(EXAMES.pagina);
  }
  return true;
}

async function marcarExibidos(noRelatorio) {
  const alvo = EXAMES.filtrados.filter((ex) => ex.no_relatorio !== noRelatorio).map((ex) => ex.isn_exame);
  if (!alvo.length) return;
  const acao = noRelatorio ? "Marcar" : "Desmarcar";
  if (!confirm(`${acao} ${alvo.length} exame(s) exibido(s) para o relatório?`)) return;
  await marcarExames(alvo, noRelatorio, null);
}

/** Liga/desliga a quebra por competencia de um exame marcado; em caso de
 * erro desfaz a caixa e avisa. */
async function marcarQuebraExame(isn, quebra, caixa) {
  caixa.disabled = true;
  try {
    await apiFetch("/api/exames/quebra-competencia", {
      method: "POST",
      body: JSON.stringify({ isn_exames: [isn], quebra_competencia: quebra }),
    });
    const ex = EXAMES.todos.find((e) => e.isn_exame === isn);
    if (ex) ex.quebra_competencia = quebra;
  } catch (e) {
    caixa.checked = !quebra;
    alert(`Não foi possível salvar: ${e.message}`);
  } finally {
    caixa.disabled = false;
  }
}
