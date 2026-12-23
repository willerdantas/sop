/**
 * main.js
 * - Controla a sidebar recolhivel (expande ao clicar, some os labels quando recolhida)
 * - Controla o overlay de carregamento com a logo, exibido na transicao entre paginas
 * - Utilitarios de fetch/JSON usados pelas paginas do sistema
 */

document.addEventListener("DOMContentLoaded", () => {
  initSidebar();
  initPageTransition();
  initUserMenu();
  initModals();
  initToggleAnamneseAih();
});

/** AIH (analises SOP, Contas Medicas e Unidade): clicar em qualquer linha
 * da AIH mostra/esconde a anamnese (renderizada pelo servidor, escondida).
 * Delegado no document: vale tambem para a AIH carregada depois (tela de
 * analise carregada por partes). */
function initToggleAnamneseAih() {
  document.addEventListener("click", (ev) => {
    const linha = ev.target.closest(".linha-aih");
    if (!linha) return;
    const anamnese = linha.parentElement.querySelector(".linha-anamnese-aih");
    if (!anamnese) return;
    anamnese.style.display = anamnese.style.display === "none" ? "" : "none";
  });
}

/* ---------------------------------------------------------
 * MODAIS GENERICOS
 * --------------------------------------------------------- */
function initModals() {
  document.querySelectorAll("[data-fechar-modal]").forEach((el) => {
    el.addEventListener("click", () => {
      fecharModal(el.getAttribute("data-fechar-modal"));
    });
  });
  document.querySelectorAll(".modal-fundo").forEach((fundo) => {
    fundo.addEventListener("click", (ev) => {
      if (ev.target === fundo) fundo.classList.remove("aberto");
    });
  });
}

function abrirModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.add("aberto");
}

function fecharModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.remove("aberto");
}

/* ---------------------------------------------------------
 * SIDEBAR
 * --------------------------------------------------------- */
function initSidebar() {
  const sidebar = document.querySelector(".sidebar");
  const toggleBtn = document.querySelector(".sidebar-toggle");
  if (!sidebar || !toggleBtn) return;

  // Restaura preferencia salva
  const salvo = localStorage.getItem("sidebar-expandida");
  if (salvo === "true") sidebar.classList.add("expandida");

  toggleBtn.addEventListener("click", () => {
    sidebar.classList.toggle("expandida");
    localStorage.setItem("sidebar-expandida", sidebar.classList.contains("expandida"));
  });
}

/* ---------------------------------------------------------
 * TRANSICAO ENTRE PAGINAS (overlay com logo)
 * --------------------------------------------------------- */
function initPageTransition() {
  const overlay = document.getElementById("loading-overlay");
  if (!overlay) return;

  // Ao carregar a pagina, esconde o overlay suavemente (com um pequeno
  // atraso minimo para a animacao nao "piscar" em conexoes rapidas).
  window.addEventListener("load", () => {
    setTimeout(() => overlay.classList.add("hidden"), 280);
  });
  // Voltar pelo navegador (pagina restaurada do cache): o overlay mostrado
  // ao sair nao pode ficar na frente da pagina.
  window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) overlay.classList.add("hidden");
  });

  // Intercepta cliques em links internos de navegacao para mostrar
  // o overlay antes de trocar de pagina.
  document.querySelectorAll("a[data-nav]").forEach((link) => {
    link.addEventListener("click", (ev) => {
      const href = link.getAttribute("href");
      if (!href || href.startsWith("#") || link.target === "_blank") return;

      ev.preventDefault();
      overlay.classList.remove("hidden");
      setTimeout(() => {
        window.location.href = href;
      }, 320);
    });
  });

  // Formularios tambem podem disparar o overlay (ex: login, salvar e voltar)
  document.querySelectorAll("form[data-nav-loading]").forEach((form) => {
    form.addEventListener("submit", () => {
      overlay.classList.remove("hidden");
    });
  });
}

/** Mostra a logo de carregamento e so entao troca de pagina (usado nos
 * botoes "Analisar", que abrem a tela de analise). */
function navegarComCarregamento(url) {
  mostrarOverlayCarregamento();
  setTimeout(() => { window.location.href = url; }, 60);
}

function mostrarOverlayCarregamento() {
  const overlay = document.getElementById("loading-overlay");
  if (overlay) overlay.classList.remove("hidden");
}

function esconderOverlayCarregamento() {
  const overlay = document.getElementById("loading-overlay");
  if (overlay) overlay.classList.add("hidden");
}

/* ---------------------------------------------------------
 * MENU DE USUARIO (logout)
 * --------------------------------------------------------- */
function initUserMenu() {
  const chip = document.querySelector(".usuario-chip");
  if (!chip) return;
  chip.addEventListener("click", () => {
    if (confirm("Deseja sair do sistema?")) {
      window.location.href = "/logout";
    }
  });
}

/* ---------------------------------------------------------
 * UTILITARIOS COMPARTILHADOS
 * --------------------------------------------------------- */
/**
 * Escapa um valor para ser inserido em HTML (conteudo ou atributo entre
 * aspas). TODO dado vindo do servidor/usuario interpolado em innerHTML
 * deve passar por aqui, senao um nome como <img src=x onerror=...>
 * executaria codigo no navegador de quem abrir a tela (XSS).
 */
function esc(valor) {
  if (valor === null || valor === undefined) return "";
  return String(valor)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
    .replace(/`/g, "&#96;");
}

/** Valor para usar como argumento de funcao em onclick="...": JSON escapado para atributo. */
function argJs(valor) {
  return esc(JSON.stringify(valor === undefined ? null : valor));
}

/** Etiqueta colorida do destino da alta (Residência, Outro hospital,
 * Óbito), no mesmo padrao usado na lista de Altas do SOP. */
const DESTINO_BADGE_CLASSE = {
  "Residência": "badge-ok",
  "Outro hospital": "badge-media",
  "Óbito": "badge-pendencia",
};

function badgeDestino(destino) {
  if (!destino) return "-";
  return `<span class="badge ${DESTINO_BADGE_CLASSE[destino] || "badge-unidade"}">${esc(destino)}</span>`;
}

function tokenCsrf() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute("content") : "";
}

async function apiFetch(url, options = {}) {
  const resp = await fetch(url, {
    credentials: "same-origin",
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-CSRFToken": tokenCsrf(),
      ...(options.headers || {}),
    },
  });
  let payload = null;
  try { payload = await resp.json(); } catch (e) { /* resposta sem corpo */ }

  if (!resp.ok) {
    const erro = new Error((payload && payload.erro) || `Erro HTTP ${resp.status}`);
    erro.payload = payload;
    erro.status = resp.status;
    throw erro;
  }
  return payload;
}

/** Como apiFetch, mas para listas recarregadas pelos filtros: se outra
 * chamada com a mesma 'chave' comecar antes desta terminar, devolve null
 * (resposta desatualizada) para que quem chamou nao sobrescreva a tela com
 * o resultado de uma busca antiga. */
const _ultimaRequisicaoPorChave = {};
async function apiFetchMaisRecente(chave, url, options = {}) {
  const id = (_ultimaRequisicaoPorChave[chave] || 0) + 1;
  _ultimaRequisicaoPorChave[chave] = id;
  try {
    const dados = await apiFetch(url, options);
    return _ultimaRequisicaoPorChave[chave] === id ? dados : null;
  } catch (e) {
    if (_ultimaRequisicaoPorChave[chave] !== id) return null;
    throw e;
  }
}

function formatarData(isoString) {
  if (!isoString) return "-";
  const d = new Date(isoString);
  // O backend serializa datetimes "naive" do Postgres (hora local, sem fuso)
  // como string RFC 1123 terminada em "GMT" (comportamento padrao do Flask),
  // sem na verdade converter nada. Aqui forcamos a leitura de volta em UTC
  // para recuperar exatamente a hora local gravada no banco, sem aplicar o
  // fuso do navegador por cima (o que deslocaria a hora de novo).
  if (isNaN(d)) return "-";
  return `${formatarDataSimples(isoString)} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
}

/** Data no padrao brasileiro dd/mm/aa (lida em UTC, ver formatarData). */
function formatarDataSimples(dateString) {
  if (!dateString) return "-";
  const d = new Date(dateString);
  if (isNaN(d)) return "-";
  const dois = (n) => String(n).padStart(2, "0");
  return `${dois(d.getUTCDate())}/${dois(d.getUTCMonth() + 1)}/${dois(d.getUTCFullYear() % 100)}`;
}

/** Hora hh:mm a partir de "14:30", "14:30:00" etc. */
function formatarHora(hora) {
  if (!hora) return "";
  const partes = String(hora).trim().split(":");
  if (partes.length < 2) return String(hora).trim();
  return `${partes[0].padStart(2, "0")}:${partes[1].padStart(2, "0")}`;
}

/** Etiqueta "24h" (fundo amarelo, letra vermelha) para internacao com
 * tempo total de 0 dias (entrada e alta no mesmo dia). */
function etiqueta24h(diasInternacao) {
  return diasInternacao === 0
    ? ` <span class="badge badge-24h" title="Internação de menos de um dia">24h</span>`
    : "";
}

/** Exclamacao da Data de Alta x relatorio de alta (situacao_alta, ver
 * situacao_alta_relatorio no backend): vermelha = sem relatorio de alta;
 * amarela = alta diferente da alta programada do relatorio de alta. */
function etiquetaAltaRelatorio(item) {
  const situacao = item && item.situacao_alta;
  let classe, msg;
  if (situacao === "sem_relatorio") {
    classe = "alerta-vermelho";
    msg = "Prontuário com data de alta e sem relatório de alta";
  } else if (situacao === "diferente") {
    classe = "alerta-amarelo";
    msg = item.alta_programada
      ? `Data de alta diferente da alta programada (${formatarDataSimples(item.alta_programada)}) do relatório de alta`
      : "Relatório de alta sem data de alta programada";
  } else {
    return "";
  }
  return ` <span class="${classe} alerta-alta-programada" role="img" aria-label="${esc(msg)}" title="${esc(msg)}">!</span>`;
}

/** Etiquetas HEMODINÂMICA/CENTRO CIRÚRGICO para prontuarios cuja internacao
 * teve passagem por essas clinicas (ver anexar_clinicas_especiais no backend). */
function etiquetaClinicasEspeciais(p) {
  let html = "";
  if (p.passou_hemodinamica) {
    html += ` <span class="badge badge-hemodinamica" title="Passagem pela clínica de Hemodinâmica durante a internação">HEMODINÂMICA</span>`;
  }
  if (p.passou_centro_cirurgico) {
    html += ` <span class="badge badge-centro-cirurgico" title="Passagem pelo Centro Cirúrgico durante a internação">CENTRO CIRÚRGICO</span>`;
  }
  return html;
}

/** Etiquetas 24h/HEMODINÂMICA/CENTRO CIRÚRGICO do prontuario, uma abaixo da
 * outra quando houver mais de uma. */
function etiquetasInternacao(p) {
  const tags = [];
  if (p.internacao_total_dias === 0) {
    tags.push(`<span class="badge badge-24h" title="Internação de menos de um dia">24h</span>`);
  }
  if (p.passou_hemodinamica) {
    tags.push(`<span class="badge badge-hemodinamica" title="Passagem pela clínica de Hemodinâmica durante a internação">HEMODINÂMICA</span>`);
  }
  if (p.passou_centro_cirurgico) {
    tags.push(`<span class="badge badge-centro-cirurgico" title="Passagem pelo Centro Cirúrgico durante a internação">CENTRO CIRÚRGICO</span>`);
  }
  if (!tags.length) return "";
  return `<div style="display:flex; flex-direction:column; align-items:flex-start; gap:2px; margin-top:4px;">${tags.join("")}</div>`;
}

/**
 * Formata um total de horas uteis (ja descontando sabados/domingos, calculado
 * no backend) como "Xh YYmin", colorindo em vermelho piscando acima de
 * limiteCritico e (se informado) em laranja acima de limiteAlerta.
 */
function formatarTimer(horas, limiteCritico, limiteAlerta) {
  if (horas === null || horas === undefined) return "-";

  const horasInt = Math.floor(horas);
  const minutos = Math.round((horas - horasInt) * 60);
  const texto = `${horasInt}h ${String(minutos).padStart(2, "0")}min`;

  let classe = "timer-normal";
  if (limiteCritico != null && horas > limiteCritico) classe = "timer-critico";
  else if (limiteAlerta != null && horas > limiteAlerta) classe = "timer-alerta";

  return `<span class="timer-alta ${classe}">${texto}</span>`;
}

/** Timer de Altas/Pendencias: laranja acima de 12h, vermelho piscando acima de 24h. */
function formatarTimerHorasUteis(horas) {
  return formatarTimer(horas, 24, 12);
}

/** Timer de tempo no SOP: vermelho piscando acima de 48h, sem alerta intermediario. */
function formatarTimerSOP(horas) {
  return formatarTimer(horas, 48, null);
}

/**
 * Etiqueta de dias desde a alta do prontuario:
 * ate 30d verde/branco, 30-60d amarelo/preto, 60-80d laranja/preto,
 * 80-90d vermelho/branco, acima de 90d preto/branco.
 */
function badgeDiasAlta(dias) {
  if (dias === null || dias === undefined) return "-";

  let fundo, cor;
  if (dias <= 30) { fundo = "#2E7D32"; cor = "#fff"; }
  else if (dias <= 60) { fundo = "#F2C94C"; cor = "#000"; }
  else if (dias <= 80) { fundo = "#F2994A"; cor = "#000"; }
  else if (dias <= 90) { fundo = "#D64545"; cor = "#fff"; }
  else { fundo = "#000"; cor = "#fff"; }

  return `<span class="badge" style="background:${fundo}; color:${cor};">${esc(dias)} dia${dias === 1 ? "" : "s"}</span>`;
}

const STATUS_BADGE_CLASSE = {
  unidade: "badge-unidade",
  sop: "badge-sop",
  contas_medicas: "badge-contas",
  pronto_faturamento: "badge-faturamento",
  auditoria: "badge-auditoria",
  conferencia_nota: "badge-conferencia-nota",
  digitacao: "badge-digitacao",
  finalizado: "badge-finalizado",
  nac: "badge-nac",
  nao_faturado: "badge-nao-faturado",
};

const STATUS_LABEL_JS = {
  unidade: "Na Unidade",
  sop: "SOP",
  contas_medicas: "Contas Medicas",
  pronto_faturamento: "Prontuario em Faturamento",
  auditoria: "Auditoria",
  conferencia_nota: "Conferência de Nota",
  digitacao: "Em Digitação",
  finalizado: "Finalizado",
  nac: "NAC",
  nao_faturado: "Não Faturado",
};

function badgeStatus(status) {
  const classe = STATUS_BADGE_CLASSE[status] || "badge-unidade";
  const label = esc(STATUS_LABEL_JS[status] || status);
  return `<span class="badge ${classe}">${label}</span>`;
}

function badgeCriticidade(criticidade) {
  const mapa = { alta: "badge-critica", media: "badge-media", baixa: "badge-baixa" };
  return `<span class="badge ${mapa[criticidade] || "badge-media"}">${esc(criticidade || "-")}</span>`;
}

function badgeStatusPendencia(status) {
  const mapa = {
    aberta: '<span class="badge badge-pendencia">Aberta</span>',
    em_analise: '<span class="badge badge-media">Em análise</span>',
    resolvida: '<span class="badge badge-media">Resolvida (aguardando SOP)</span>',
    confirmada: '<span class="badge badge-ok">Confirmada</span>',
  };
  return mapa[status] || esc(status);
}

/**
 * Campo de busca de profissional cadastrado (usado no registro de
 * pendencias no SOP e em Contas Medicas). So aceita um profissional
 * selecionado na lista de resultados - texto livre nao e submetido.
 * Espera os elementos #input-busca-profissional, #input-profissional-selecionado
 * e #resultados-profissional. A lista de nomes (PROFISSIONAIS_CADASTRADOS)
 * vem de /api/profissionais/nomes so quando for usada (pode ter milhares de
 * nomes e deixava a abertura da tela de analise lenta).
 */
let PROFISSIONAIS_CADASTRADOS = null;
let _promessaProfissionais = null;
function carregarProfissionaisCadastrados() {
  if (!_promessaProfissionais) {
    _promessaProfissionais = apiFetch("/api/profissionais/nomes")
      .then((lista) => (PROFISSIONAIS_CADASTRADOS = lista || []))
      .catch((e) => { _promessaProfissionais = null; throw e; });
  }
  return _promessaProfissionais;
}

let _buscaProfissionalLigada = false;
function configurarBuscaProfissional() {
  // Delegado no document (uma vez so): o campo pode chegar depois, com o
  // formulario de pendencia (tela de analise carregada por partes).
  if (_buscaProfissionalLigada) return;
  _buscaProfissionalLigada = true;
  document.addEventListener("input", async (ev) => {
    if (!ev.target || ev.target.id !== "input-busca-profissional") return;
    const inputBusca = ev.target;
    const inputSelecionado = document.getElementById("input-profissional-selecionado");
    const resultados = document.getElementById("resultados-profissional");
    if (!inputSelecionado || !resultados) return;
    inputSelecionado.value = "";
    // Sem acento e sem diferenciar maiusculas; a lista vem do sistema
    // hospitalar e pode ter milhares de nomes, entao mostra so os primeiros.
    const semAcento = (t) => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const digitado = inputBusca.value.trim();
    const valor = semAcento(digitado);
    if (!valor) {
      resultados.innerHTML = "";
      return;
    }
    if (PROFISSIONAIS_CADASTRADOS === null) {
      resultados.textContent = "Carregando profissionais...";
      try {
        await carregarProfissionaisCadastrados();
      } catch (e) {
        resultados.textContent = `Erro ao carregar profissionais: ${e.message}`;
        return;
      }
      if (inputBusca.value.trim() !== digitado) return; // outra digitacao ja tratou
    }
    const encontrados = PROFISSIONAIS_CADASTRADOS.filter((nome) => semAcento(nome).includes(valor));
    if (!encontrados.length) {
      resultados.innerHTML = `<div>Nenhum profissional encontrado.</div>`;
      return;
    }
    const MAXIMO = 30;
    resultados.innerHTML = encontrados.slice(0, MAXIMO).map((nome) => `
      <div style="padding:6px 0; cursor:pointer; border-bottom:1px solid var(--cor-borda);"
           onclick="selecionarProfissional(${argJs(nome)})">${esc(nome)}</div>
    `).join("") + (encontrados.length > MAXIMO
      ? `<div>Mais ${encontrados.length - MAXIMO} resultado(s): continue digitando para refinar.</div>` : "");
  });
}

function selecionarProfissional(nome) {
  document.getElementById("input-busca-profissional").value = nome;
  document.getElementById("input-profissional-selecionado").value = nome;
  document.getElementById("resultados-profissional").innerHTML = "";
}

function limparBuscaProfissional() {
  const inputBusca = document.getElementById("input-busca-profissional");
  if (!inputBusca) return;
  inputBusca.value = "";
  document.getElementById("input-profissional-selecionado").value = "";
  document.getElementById("resultados-profissional").innerHTML = "";
}

/* ---------------------------------------------------------
 * ENVIO PARA A UNIDADE (SOP e Analise)
 * Abre um modal para escolher a unidade de destino: unidades do
 * historico de internacao do prontuario + unidades locais cadastradas.
 * aoConcluir() roda depois do envio com sucesso.
 * --------------------------------------------------------- */
async function enviarProntuarioParaUnidade(prontuarioId, aoConcluir) {
  let dados;
  try {
    dados = await apiFetch(`/api/prontuarios/${encodeURIComponent(prontuarioId)}/unidades-envio`);
  } catch (e) {
    alert(e.message);
    return;
  }
  if (!dados.unidades.length) {
    alert("Nenhuma unidade disponível para este prontuário. Cadastre a unidade em Unidades.");
    return;
  }

  let modal = document.getElementById("modal-enviar-unidade");
  if (!modal) {
    modal = document.createElement("div");
    modal.className = "modal-fundo";
    modal.id = "modal-enviar-unidade";
    modal.innerHTML = `
      <div class="modal-caixa">
        <h3>Enviar para a Unidade</h3>
        <form id="form-enviar-unidade">
          <div class="campo">
            <label for="select-unidade-envio">Unidade de destino *</label>
            <select id="select-unidade-envio" required></select>
            <small class="texto-suave">Unidades do histórico de internação do prontuário e unidades cadastradas no sistema.</small>
          </div>
          <div class="campo">
            <label for="obs-unidade-envio">Observação</label>
            <textarea id="obs-unidade-envio" rows="2" maxlength="1000"></textarea>
          </div>
          <div class="form-acoes">
            <button type="button" class="btn btn-ghost" id="btn-cancelar-envio-unidade">Cancelar</button>
            <button type="submit" class="btn btn-primario">Enviar</button>
          </div>
        </form>
      </div>`;
    document.body.appendChild(modal);
    modal.addEventListener("click", (ev) => { if (ev.target === modal) fecharModal(modal.id); });
    document.getElementById("btn-cancelar-envio-unidade").addEventListener("click", () => fecharModal(modal.id));
  }

  const select = document.getElementById("select-unidade-envio");
  const placeholder = `<option value="">Selecione</option>`;
  select.innerHTML = placeholder + dados.unidades.map((u) =>
    `<option value="${esc(u.id)}" ${u.id === dados.atual ? "selected" : ""}>${esc(u.nome)}${u.id < 0 ? " (cadastrada no sistema)" : ""}</option>`
  ).join("");
  document.getElementById("obs-unidade-envio").value = "";

  // Recria o form para nao acumular handlers de envios anteriores.
  const formAntigo = document.getElementById("form-enviar-unidade");
  const form = formAntigo.cloneNode(true);
  formAntigo.replaceWith(form);
  form.querySelector("#select-unidade-envio").value = select.value;
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const unidadeId = form.querySelector("#select-unidade-envio").value;
    if (!unidadeId) return;
    const botao = form.querySelector('button[type="submit"]');
    botao.disabled = true;
    try {
      await apiFetch(`/api/prontuarios/${encodeURIComponent(prontuarioId)}/mover`, {
        method: "POST",
        body: JSON.stringify({
          destino: "unidade",
          unidade_id: Number(unidadeId),
          observacao: form.querySelector("#obs-unidade-envio").value.trim(),
        }),
      });
      fecharModal("modal-enviar-unidade");
      if (aoConcluir) aoConcluir();
    } catch (e) {
      alert(e.message);
    } finally {
      botao.disabled = false;
    }
  });
  form.querySelector("#btn-cancelar-envio-unidade").addEventListener("click", () => fecharModal("modal-enviar-unidade"));
  abrirModal("modal-enviar-unidade");
}

/* ---------------------------------------------------------
 * PRESCRICOES, EVOLUCOES E EXAMES NO REGISTRO DE PENDENCIA (Analise SOP e
 * Contas Medicas). Tres listas suspensas (nao canceladas) da internacao.
 * So uma origem por pendencia: escolher uma limpa e desabilita as outras
 * duas. A escolha preenche unidade (quando disponivel), profissional, data
 * e um resumo no inicio da descricao.
 * --------------------------------------------------------- */
const ORIGENS_PENDENCIA = { prescricoes: null, evolucoes: null, exames: null };

/** Uma entrada por select: chave em ORIGENS_PENDENCIA e como montar os
 * dados para preencherPendencia() a partir do item escolhido. */
const CONFIG_SELECTS_PENDENCIA = [
  { id: "select-prescricao-pendencia", chave: "prescricoes",
    montar: (p) => ({ isnClinica: p.isn_clinica, dataHora: p.dat_prescricao,
                       profissionalNome: p.profissional_nome, resumo: resumoPrescricao(p) }) },
  { id: "select-evolucao-pendencia", chave: "evolucoes",
    montar: (ev) => ({ isnClinica: ev.isn_clinica, dataHora: ev.dat_cadastro,
                        profissionalNome: ev.profissional_nome, resumo: resumoEvolucao(ev) }) },
  { id: "select-exame-pendencia", chave: "exames",
    montar: (ex) => ({ isnClinica: ex.isn_clinica, dataHora: ex.dat_solicitacao,
                        profissionalNome: ex.solicitante_nome, resumo: resumoExame(ex) }) },
];

function profissionalComConselho(nome, conselho, numero) {
  if (!nome) return "-";
  const registro = [conselho, numero].filter(Boolean).join(" ");
  return registro ? `${nome} (${registro})` : nome;
}

function resumoPrescricao(p) {
  return [
    `Prescrição ${p.tipo ? p.tipo + " " : ""}de ${formatarData(p.dat_prescricao)}`,
    `Prescritor: ${profissionalComConselho(p.profissional_nome, p.profissional_conselho, p.profissional_num_conselho)}`,
    `Aprazamento: ${profissionalComConselho(p.aprazamento_nome, p.aprazamento_conselho, p.aprazamento_num_conselho)}`,
    `Local: ${[p.dsc_clinica, p.dsc_enfermaria, p.dsc_leito].filter(Boolean).join(" / ") || "-"}`,
  ].join(" | ");
}

function resumoEvolucao(ev) {
  return [
    `Evolução de ${formatarData(ev.dat_cadastro)}`,
    `Profissional: ${profissionalComConselho(ev.profissional_nome, ev.profissional_conselho, ev.profissional_num_conselho)}`,
    `Clínica: ${ev.dsc_clinica || "-"}`,
  ].join(" | ");
}

function resumoExame(ex) {
  return [
    `Exame ${ex.dsc_exame || ""}${ex.classificacao ? ` (${ex.classificacao})` : ""} solicitado em ${formatarData(ex.dat_solicitacao)}`,
    `Clínica: ${ex.dsc_clinica || "-"}`,
    `Solicitante: ${profissionalComConselho(ex.solicitante_nome, ex.solicitante_conselho, ex.solicitante_num_conselho)}`,
    `Realização: ${profissionalComConselho(ex.realizacao_nome, ex.realizacao_conselho, ex.realizacao_num_conselho)}`,
  ].join(" | ");
}

/** Preenche uma lista suspensa (textContent: os nomes nao viram HTML). */
function montarSelectPendencia(select, itens, vazio, rotulo) {
  select.innerHTML = "";
  const primeira = document.createElement("option");
  primeira.value = "";
  primeira.textContent = itens.length ? "Nenhuma (não usar)" : vazio;
  select.appendChild(primeira);
  itens.forEach((item, i) => {
    const opt = document.createElement("option");
    opt.value = String(i);
    opt.textContent = rotulo(item);
    select.appendChild(opt);
  });
  select.disabled = !itens.length;
  select.value = "";
}

async function carregarListaPendencia(selectId, chave, url, vazio, rotulo) {
  const select = document.getElementById(selectId);
  if (!select) return;
  try {
    if (ORIGENS_PENDENCIA[chave] === null) {
      ORIGENS_PENDENCIA[chave] = await apiFetch(url);
    }
    montarSelectPendencia(select, ORIGENS_PENDENCIA[chave], vazio, rotulo);
  } catch (e) {
    select.innerHTML = "";
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = `Erro ao carregar: ${e.message}`;
    select.appendChild(opt);
    select.disabled = true;
  }
  atualizarDisponibilidadeSelectsPendencia();
}

/** So uma origem por pendencia: enquanto uma lista estiver com algo
 * escolhido, as outras ficam desabilitadas (alem de limpas), para a regra
 * ficar visivel e nao so "silenciosa" ao trocar de escolha. */
function atualizarDisponibilidadeSelectsPendencia() {
  const selects = CONFIG_SELECTS_PENDENCIA
    .map((cfg) => document.getElementById(cfg.id))
    .filter(Boolean);
  if (!selects.length) return;
  const algumEscolhido = selects.some((s) => s.value !== "");
  selects.forEach((sel, i) => {
    const temItens = (ORIGENS_PENDENCIA[CONFIG_SELECTS_PENDENCIA[i].chave] || []).length > 0;
    sel.disabled = !temItens || (algumEscolhido && sel.value === "");
  });
}

function carregarPrescricoesPendencia(prontuarioId) {
  ligarSelectsPendencia();
  return carregarListaPendencia(
    "select-prescricao-pendencia", "prescricoes",
    `/api/prontuarios/${encodeURIComponent(prontuarioId)}/prescricoes`,
    "Nenhuma prescrição (não cancelada) nesta internação",
    (p) => [formatarData(p.dat_prescricao), p.tipo || "Prescrição",
            profissionalComConselho(p.profissional_nome, p.profissional_conselho, p.profissional_num_conselho),
            [p.dsc_clinica, p.dsc_enfermaria, p.dsc_leito].filter(Boolean).join(" / ")]
      .filter(Boolean).join(" · "));
}

function carregarEvolucoesPendencia(prontuarioId) {
  ligarSelectsPendencia();
  return carregarListaPendencia(
    "select-evolucao-pendencia", "evolucoes",
    `/api/prontuarios/${encodeURIComponent(prontuarioId)}/evolucoes`,
    "Nenhuma evolução concluída nesta internação",
    (ev) => [formatarData(ev.dat_cadastro),
             profissionalComConselho(ev.profissional_nome, ev.profissional_conselho, ev.profissional_num_conselho),
             ev.dsc_clinica].filter(Boolean).join(" · "));
}

function carregarExamesPendencia(prontuarioId) {
  ligarSelectsPendencia();
  return carregarListaPendencia(
    "select-exame-pendencia", "exames",
    `/api/prontuarios/${encodeURIComponent(prontuarioId)}/exames-pendencia`,
    "Nenhum exame (não cancelado) nesta internação",
    (ex) => [formatarData(ex.dat_solicitacao), ex.dsc_exame || "Exame", ex.classificacao, ex.dsc_clinica,
             profissionalComConselho(ex.solicitante_nome, ex.solicitante_conselho, ex.solicitante_num_conselho)]
      .filter(Boolean).join(" · "));
}

/** Liga (uma vez) os eventos das listas: so uma origem por pendencia. */
function ligarSelectsPendencia() {
  const selects = CONFIG_SELECTS_PENDENCIA
    .map((cfg) => document.getElementById(cfg.id))
    .filter(Boolean);
  if (!selects.length || selects[0].dataset.ligado) return;
  selects.forEach((sel) => { sel.dataset.ligado = "1"; });

  CONFIG_SELECTS_PENDENCIA.forEach((cfg) => {
    const sel = document.getElementById(cfg.id);
    if (!sel) return;
    sel.addEventListener("change", () => {
      CONFIG_SELECTS_PENDENCIA.forEach((outro) => {
        if (outro.id === cfg.id) return;
        const outroSel = document.getElementById(outro.id);
        if (outroSel) outroSel.value = "";
      });
      atualizarDisponibilidadeSelectsPendencia();
      const item = sel.value === "" ? null : (ORIGENS_PENDENCIA[cfg.chave] || [])[Number(sel.value)];
      if (!item) { removerResumoPendencia(); return; }
      preencherPendencia(cfg.montar(item));
    });
  });
}

/** Tira da descricao o resumo colocado pela ultima escolha (se ainda estiver la). */
function removerResumoPendencia() {
  const area = document.querySelector('#form-nova-pendencia [name="descricao"]');
  if (!area) return;
  const resumo = area.dataset.resumoOrigem;
  if (resumo && area.value.startsWith(resumo)) {
    area.value = area.value.slice(resumo.length).replace(/^\n/, "");
  }
  delete area.dataset.resumoOrigem;
}

/** Preenche o formulario de pendencia: unidade (se for uma das opcoes),
 * data da ocorrencia, profissional (se estiver na lista) e um resumo no
 * inicio da descricao (trocado, e nao repetido, a cada nova escolha). */
function preencherPendencia({ isnClinica, dataHora, profissionalNome, resumo }) {
  const form = document.getElementById("form-nova-pendencia");
  if (!form) return;

  const selUnidade = form.querySelector('[name="unidade_id"]');
  if (isnClinica !== null && isnClinica !== undefined
      && selUnidade.querySelector(`option[value="${isnClinica}"]`)) {
    selUnidade.value = String(isnClinica);
  }

  const d = new Date(dataHora);
  if (dataHora && !isNaN(d)) {
    const dois = (n) => String(n).padStart(2, "0");
    form.querySelector('[name="data_ocorrencia"]').value =
      `${d.getUTCFullYear()}-${dois(d.getUTCMonth() + 1)}-${dois(d.getUTCDate())}`;
  }

  if (profissionalNome) {
    carregarProfissionaisCadastrados()
      .then((lista) => { if (lista.includes(profissionalNome)) selecionarProfissional(profissionalNome); })
      .catch(() => { /* sem lista: o profissional fica para o usuario escolher */ });
  }

  removerResumoPendencia();
  const area = form.querySelector('[name="descricao"]');
  area.value = area.value ? `${resumo}\n${area.value}` : `${resumo}\n`;
  area.dataset.resumoOrigem = resumo;
}

/** Clicar numa linha de prescricao mostra/esconde a linha com os itens
 * (renderizada pelo servidor, ja escondida por padrao). Usado em
 * analise.html (SOP) e analise_c_medicas.html (Contas Medicas). */
let _toggleItensPrescricaoLigado = false;
function configurarToggleItensPrescricao() {
  // Delegado no document (uma vez so): vale para linhas carregadas depois.
  if (_toggleItensPrescricaoLigado) return;
  _toggleItensPrescricaoLigado = true;
  document.addEventListener("click", (ev) => {
    const linha = ev.target.closest(".linha-prescricao");
    if (!linha) return;
    const linhaItens = linha.nextElementSibling;
    if (!linhaItens || !linhaItens.classList.contains("linha-itens-prescricao")) return;
    linhaItens.style.display = linhaItens.style.display === "none" ? "" : "none";
  });
  configurarToggleTextoEvolucao();
}

/** Escreve "texto" na "caixa" com cada ocorrencia das "palavras" (palavra
 * inteira, sem diferenciar maiusculas - mesma regra do servidor em
 * classificar_item_prescricao) dentro de <mark class="item-faturamento">.
 * Monta os nos um a um (sem innerHTML): o texto vem do sistema hospitalar. */
function destacarPalavrasChave(caixa, texto, palavras) {
  caixa.textContent = "";
  const lista = (palavras || []).filter(Boolean)
    .map((p) => p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!lista.length) {
    caixa.textContent = texto;
    return;
  }
  const re = new RegExp(`(?<![\\p{L}\\p{N}_])(?:${lista.join("|")})(?![\\p{L}\\p{N}_])`, "giu");
  let inicio = 0;
  for (const m of texto.matchAll(re)) {
    if (m.index > inicio) caixa.appendChild(document.createTextNode(texto.slice(inicio, m.index)));
    const marca = document.createElement("mark");
    marca.className = "item-faturamento";
    marca.textContent = m[0];
    caixa.appendChild(marca);
    inicio = m.index + m[0].length;
  }
  if (inicio < texto.length) caixa.appendChild(document.createTextNode(texto.slice(inicio)));
}

/** Clicar numa linha de evolucao mostra/esconde o texto da evolucao. O
 * texto so e buscado no servidor na primeira vez que a linha e aberta
 * (pode ser grande); depois fica guardado na propria linha. */
function configurarToggleTextoEvolucao() {
  document.addEventListener("click", async (ev) => {
    const linha = ev.target.closest(".linha-evolucao");
    if (!linha) return;
    {
      const linhaTexto = linha.nextElementSibling;
      if (!linhaTexto || !linhaTexto.classList.contains("linha-texto-evolucao")) return;
      const abrir = linhaTexto.style.display === "none";
      linhaTexto.style.display = abrir ? "" : "none";
      if (!abrir || linha.dataset.carregado === "1" || linha.dataset.carregando === "1") return;

      const caixa = linhaTexto.querySelector(".texto-evolucao");
      const isn = linha.dataset.isnEvolucao;
      if (!isn) {
        caixa.textContent = "Texto indisponível para esta evolução.";
        return;
      }
      linha.dataset.carregando = "1";
      caixa.textContent = "Carregando...";
      try {
        const r = await apiFetch(
          `/api/prontuarios/${encodeURIComponent(linha.dataset.prontuarioId)}/evolucoes/${encodeURIComponent(isn)}/texto`);
        const texto = (r.texto || "").trim();
        if (texto) {
          destacarPalavrasChave(caixa, texto, JSON.parse(linha.dataset.palavrasChave || "[]"));
        } else {
          caixa.textContent = "Evolução sem texto.";
        }
        linha.dataset.carregado = "1";
      } catch (e) {
        caixa.textContent = `Erro ao carregar: ${e.message}`;
      } finally {
        delete linha.dataset.carregando;
      }
    }
  });
}

/* ---------------------------------------------------------
 * Abas (Unidade, SOP, Contas Medicas, NAC): cada secao da pagina vira uma
 * aba (.aba-botao/.aba-painel, ligadas por data-aba), com a quantidade de
 * itens ao lado do nome. Troca de aba e so exibir/escoder - sem recarregar
 * a pagina nem buscar dados de novo.
 * --------------------------------------------------------- */

/** Liga os cliques dos botoes de aba da pagina (so deve haver um grupo de
 * abas por pagina). Chame uma vez no DOMContentLoaded. */
function configurarAbas() {
  const botoes = document.querySelectorAll(".aba-botao");
  botoes.forEach((botao) => {
    botao.addEventListener("click", () => ativarAba(botao.dataset.aba));
  });
  // Paginas onde as abas sao condicionais por perfil (ex: Contas Medicas):
  // nenhum botao vem marcado como ativo no HTML - abre o primeiro disponivel.
  if (botoes.length && !document.querySelector(".aba-botao.ativa")) {
    ativarAba(botoes[0].dataset.aba);
  }
}

/** Mostra o painel da aba e escode os demais, marcando o botao correspondente como ativo. */
function ativarAba(aba) {
  document.querySelectorAll(".aba-botao").forEach((botao) => {
    botao.classList.toggle("ativa", botao.dataset.aba === aba);
  });
  document.querySelectorAll(".aba-painel").forEach((painel) => {
    painel.style.display = painel.dataset.aba === aba ? "" : "none";
  });
}

/** Atualiza a quantidade exibida ao lado do nome de uma aba. */
function definirContadorAba(aba, total) {
  const elemento = document.getElementById(`contador-aba-${aba}`);
  if (elemento) elemento.textContent = total;
}

/** Depois de carregar (e filtrar) os dados de todas as abas da pagina, abre
 * a primeira aba (na ordem de 'abas') que tiver resultado, para quando o
 * usuario pesquisar por nome/numero ser levado direto a aba onde o
 * prontuario esta. 'contagens' e um objeto {aba: quantidade}. So direciona
 * quando ha um termo de busca preenchido (nome e/ou numero) - sem busca,
 * a aba atual e preservada. */
function direcionarAbaConformeBusca(temBusca, contagens, abas) {
  if (!temBusca) return;
  for (const aba of abas) {
    if ((contagens[aba] || 0) > 0) {
      ativarAba(aba);
      return;
    }
  }
}

/** Fatia 'lista' na pagina pedida (1-indexado), no tamanho 'porPagina'. */
function paginar(lista, pagina, porPagina = 10) {
  const totalPaginas = Math.max(1, Math.ceil(lista.length / porPagina));
  const paginaSegura = Math.min(Math.max(1, pagina || 1), totalPaginas);
  const inicio = (paginaSegura - 1) * porPagina;
  return { itens: lista.slice(inicio, inicio + porPagina), pagina: paginaSegura, totalPaginas, total: lista.length };
}

/** Atualiza os controles Anterior/Pagina X de Y/Proxima de uma paginacao
 * (mesmos ids usados pela secao "Altas" do SOP: paginacao-<prefixo>,
 * <prefixo>-pagina-info, btn-<prefixo>-anterior, btn-<prefixo>-proxima). */
function atualizarControlesPaginacao(prefixo, pagina, totalPaginas) {
  const paginacao = document.getElementById(`paginacao-${prefixo}`);
  if (!paginacao) return;
  paginacao.style.display = totalPaginas > 1 ? "flex" : "none";
  const info = document.getElementById(`${prefixo}-pagina-info`);
  if (info) info.textContent = `Página ${pagina} de ${totalPaginas}`;
  const anterior = document.getElementById(`btn-${prefixo}-anterior`);
  if (anterior) anterior.disabled = pagina <= 1;
  const proxima = document.getElementById(`btn-${prefixo}-proxima`);
  if (proxima) proxima.disabled = pagina >= totalPaginas;
}

/* ---------------------------------------------------------
 * SELECAO EM LOTE (abas do SOP e de Contas Medicas)
 * configurarSelecaoLote(aba, acoes) poe uma caixa de selecao no cabecalho
 * da tabela #tbody-<aba> (marca/desmarca todos da pagina exibida) e uma
 * barra acima da tabela com a quantidade selecionada e os botoes das acoes.
 * Cada linha recebe sua caixa por celulaSelecaoLote(aba, id, rotulo) no
 * render da aba. A selecao fica guardada por aba (em memoria, so enquanto
 * a tela estiver aberta): trocar de pagina, buscar/filtrar ou recarregar a
 * aba mantem os itens ja marcados, inclusive os que nao aparecem na pagina
 * ou na busca atual; cada aba tem a sua selecao, sem misturar com as outras.
 * A selecao e limpa por "Limpar selecao" ou depois de rodar uma acao.
 * Cada acao: { rotulo, classe, confirmar: "texto com {n}" | antes(ids) ->
 * dados|null, executar(id, dados) -> Promise, aoConcluir() }. As acoes
 * rodam uma por vez (mesmas rotas e validacoes do servidor que a acao da
 * linha) e, no fim, um resumo lista as que falharam.
 * --------------------------------------------------------- */
const _SELECAO_LOTE = {};

/** Perfil sem a permissao "Incluir e editar" (classe posta no <body> pelo
 * base.html). Os botoes de gravacao tem a classe .acao-edicao e somem por
 * CSS; o servidor recusa a gravacao de qualquer forma. */
function somenteLeitura() {
  return document.body.classList.contains("somente-leitura");
}

/** Celula <td> com a caixa de selecao da linha; "" se a aba nao tem acao em
 * lote (ex: perfil sem acao nesta aba). 'habilitado' false deixa a caixa
 * desabilitada (linha em que a acao nao se aplica), com 'motivo' no title. */
function celulaSelecaoLote(aba, id, rotulo, habilitado = true, motivo = "") {
  const estado = _SELECAO_LOTE[aba];
  if (!estado) return "";
  const chave = String(id);
  // Linha em que a acao deixou de se aplicar sai da selecao.
  if (!habilitado) estado.selecionados.delete(chave);
  const marcado = habilitado && estado.selecionados.has(chave);
  if (marcado) estado.selecionados.set(chave, String(rotulo ?? chave));
  const atributos = (habilitado ? "" : ` disabled title="${esc(motivo)}"`) + (marcado ? " checked" : "");
  return `<td class="col-selecao"><input type="checkbox" class="selecao-lote-linha"
    value="${esc(id)}" data-rotulo="${esc(rotulo)}"
    aria-label="Selecionar prontuário ${esc(rotulo)}"${atributos}></td>`;
}

function configurarSelecaoLote(aba, acoes) {
  if (somenteLeitura()) return; // todas as acoes em lote gravam
  const tbody = document.getElementById(`tbody-${aba}`);
  const acoesValidas = (acoes || []).filter(Boolean);
  if (!tbody || !acoesValidas.length || _SELECAO_LOTE[aba]) return;
  const tabela = tbody.closest("table");
  // selecionados: id -> rotulo de todos os itens marcados nesta aba (de
  // qualquer pagina/busca), nao so os da pagina exibida.
  _SELECAO_LOTE[aba] = { acoes: acoesValidas, executando: false, selecionados: new Map() };

  const linhaCabecalho = tabela.querySelector("thead tr");
  const th = document.createElement("th");
  th.className = "col-selecao";
  th.innerHTML = `<input type="checkbox" class="selecao-lote-todos"
    title="Selecionar todos desta página" aria-label="Selecionar todos os prontuários desta página">`;
  linhaCabecalho.insertBefore(th, linhaCabecalho.firstChild);
  // Linha de "Carregando..." que ja veio no HTML: ocupa a coluna nova tambem.
  tbody.querySelectorAll("td[colspan]").forEach((td) => {
    td.colSpan = Number(td.colSpan) + 1;
  });

  const barra = document.createElement("div");
  barra.className = "barra-lote";
  barra.id = `barra-lote-${aba}`;
  barra.hidden = true;
  barra.innerHTML = `
    <span class="barra-lote-contagem"></span>
    <div class="acoes-linha">
      ${acoesValidas.map((a, i) =>
        `<button type="button" class="btn ${esc(a.classe || "btn-outline")} btn-sm" data-acao-lote="${i}">${esc(a.rotulo)}</button>`
      ).join("")}
      <button type="button" class="btn btn-ghost btn-sm" data-limpar-lote>Limpar seleção</button>
    </div>`;
  const wrap = tabela.closest(".tabela-wrap") || tabela;
  wrap.parentNode.insertBefore(barra, wrap);

  th.querySelector("input").addEventListener("change", (ev) => {
    tbody.querySelectorAll(".selecao-lote-linha:not(:disabled)").forEach((cb) => {
      cb.checked = ev.target.checked;
      registrarItemLote(aba, cb);
    });
    atualizarBarraLote(aba);
  });
  tbody.addEventListener("change", (ev) => {
    if (!ev.target.classList.contains("selecao-lote-linha")) return;
    registrarItemLote(aba, ev.target);
    atualizarBarraLote(aba);
  });
  barra.addEventListener("click", (ev) => {
    const botao = ev.target.closest("button");
    if (!botao) return;
    if (botao.hasAttribute("data-limpar-lote")) {
      limparSelecaoLote(aba);
    } else if (botao.dataset.acaoLote !== undefined) {
      executarAcaoLote(aba, acoesValidas[Number(botao.dataset.acaoLote)]);
    }
  });
  // Re-render do tbody (pagina, busca, recarga): as caixas ja vem marcadas
  // por celulaSelecaoLote; so atualiza cabecalho e barra.
  new MutationObserver(() => atualizarBarraLote(aba)).observe(tbody, { childList: true });
  atualizarBarraLote(aba);
}

/** Guarda/remove o item da caixa 'cb' na selecao da aba. */
function registrarItemLote(aba, cb) {
  const estado = _SELECAO_LOTE[aba];
  if (!estado) return;
  if (cb.checked && !cb.disabled) estado.selecionados.set(cb.value, cb.dataset.rotulo || cb.value);
  else estado.selecionados.delete(cb.value);
}

/** Caixas marcadas na pagina exibida da aba. */
function caixasSelecionadasLote(aba) {
  const tbody = document.getElementById(`tbody-${aba}`);
  return tbody ? Array.from(tbody.querySelectorAll(".selecao-lote-linha:checked:not(:disabled)")) : [];
}

/** Todos os ids selecionados na aba (de todas as paginas/buscas). */
function idsSelecionadosLote(aba) {
  const estado = _SELECAO_LOTE[aba];
  return estado ? Array.from(estado.selecionados.keys()) : [];
}

function limparSelecaoLote(aba) {
  const estado = _SELECAO_LOTE[aba];
  if (estado) estado.selecionados.clear();
  const tbody = document.getElementById(`tbody-${aba}`);
  if (tbody) tbody.querySelectorAll(".selecao-lote-linha").forEach((cb) => { cb.checked = false; });
  atualizarBarraLote(aba);
}

/** Sincroniza a caixa do cabecalho (marcada/parcial) e a barra de acoes. */
function atualizarBarraLote(aba) {
  const estado = _SELECAO_LOTE[aba];
  const tbody = document.getElementById(`tbody-${aba}`);
  if (!estado || !tbody) return;
  const habilitadas = tbody.querySelectorAll(".selecao-lote-linha:not(:disabled)");
  const marcadas = caixasSelecionadasLote(aba).length;
  const todos = tbody.closest("table").querySelector(".selecao-lote-todos");
  if (todos) {
    todos.checked = habilitadas.length > 0 && marcadas === habilitadas.length;
    todos.indeterminate = marcadas > 0 && marcadas < habilitadas.length;
    todos.disabled = habilitadas.length === 0 || estado.executando;
  }
  const barra = document.getElementById(`barra-lote-${aba}`);
  if (!barra || estado.executando) return;
  const total = estado.selecionados.size;
  const foraDaPagina = total - marcadas;
  barra.hidden = total === 0;
  barra.querySelector(".barra-lote-contagem").textContent =
    `${total} prontuário(s) selecionado(s)`
    + (foraDaPagina > 0 ? ` (${foraDaPagina} em outra página ou fora da busca atual)` : "");
}

/** Roda 'acao' para cada prontuario selecionado da aba, um por vez. */
async function executarAcaoLote(aba, acao) {
  const estado = _SELECAO_LOTE[aba];
  if (!estado || estado.executando || !acao) return;
  if (!estado.selecionados.size) return;
  const ids = idsSelecionadosLote(aba);
  const rotulos = Object.fromEntries(estado.selecionados);
  const caixas = Array.from(document.querySelectorAll(`#tbody-${aba} .selecao-lote-linha`));

  let dados = null;
  if (acao.antes) {
    dados = await acao.antes(ids);
    if (dados === null || dados === undefined) return;
  } else if (!confirm((acao.confirmar || "Aplicar a ação a {n} prontuário(s)?").replace("{n}", ids.length))) {
    return;
  }

  const barra = document.getElementById(`barra-lote-${aba}`);
  const contagem = barra.querySelector(".barra-lote-contagem");
  estado.executando = true;
  barra.querySelectorAll("button").forEach((b) => { b.disabled = true; });
  caixas.forEach((cb) => { cb.disabled = true; });
  atualizarBarraLote(aba);

  const falhas = [];
  for (let i = 0; i < ids.length; i++) {
    contagem.textContent = `Processando ${i + 1} de ${ids.length}...`;
    try {
      await acao.executar(ids[i], dados);
    } catch (e) {
      falhas.push(`- ${rotulos[ids[i]]}: ${e.message}`);
    }
  }

  estado.executando = false;
  estado.selecionados.clear();
  barra.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  caixas.forEach((cb) => { cb.disabled = false; cb.checked = false; });
  atualizarBarraLote(aba);
  if (falhas.length) {
    alert(`${ids.length - falhas.length} de ${ids.length} prontuário(s) concluído(s).\n`
      + `Não foi possível concluir:\n${falhas.join("\n")}`);
  }
  if (acao.aoConcluir) acao.aoConcluir();
}

/** Abre um modal com <form> e devolve uma Promise com os campos do form
 * (objeto) ao enviar, ou null se o modal for fechado sem enviar (Cancelar,
 * clique fora etc). Usado pelas acoes em lote que pedem dados antes. */
function formularioModalLote(modalId, formId) {
  return new Promise((resolve) => {
    const modal = document.getElementById(modalId);
    const formAntigo = document.getElementById(formId);
    // Clona o form para nao acumular handlers de usos anteriores.
    const form = formAntigo.cloneNode(true);
    formAntigo.replaceWith(form);
    form.querySelectorAll("[data-fechar-modal]").forEach((el) => {
      el.addEventListener("click", () => fecharModal(el.getAttribute("data-fechar-modal")));
    });
    let concluido = false;
    const observador = new MutationObserver(() => {
      if (!modal.classList.contains("aberto") && !concluido) {
        concluido = true;
        observador.disconnect();
        resolve(null);
      }
    });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      if (concluido) return;
      concluido = true;
      observador.disconnect();
      const dados = Object.fromEntries(new FormData(form).entries());
      fecharModal(modalId);
      resolve(dados);
    });
    abrirModal(modalId);
    observador.observe(modal, { attributes: true, attributeFilter: ["class"] });
  });
}

/** "Enviar p/ Unidade" em lote: busca as unidades de envio de cada
 * prontuario e oferece "unidade atual de cada prontuario" ou uma unidade
 * comum a todos. Devolve { unidade, observacao, atuais } ou null. */
async function escolherUnidadeEnvioLote(ids) {
  const opcoesPorId = {};
  const atuais = {};
  mostrarOverlayCarregamento();
  try {
    for (const id of ids) {
      const dados = await apiFetch(`/api/prontuarios/${encodeURIComponent(id)}/unidades-envio`);
      opcoesPorId[id] = dados.unidades;
      atuais[id] = dados.atual;
    }
  } catch (e) {
    alert(e.message);
    return null;
  } finally {
    esconderOverlayCarregamento();
  }
  const listas = Object.values(opcoesPorId);
  const comuns = listas.length
    ? listas[0].filter((u) => listas.every((l) => l.some((x) => x.id === u.id)))
    : [];

  let modal = document.getElementById("modal-enviar-unidade-lote");
  if (!modal) {
    modal = document.createElement("div");
    modal.className = "modal-fundo";
    modal.id = "modal-enviar-unidade-lote";
    modal.innerHTML = `
      <div class="modal-caixa">
        <h3>Enviar para a Unidade</h3>
        <p class="texto-suave modal-lote-quantidade"></p>
        <form id="form-enviar-unidade-lote">
          <div class="campo">
            <label for="select-unidade-envio-lote">Unidade de destino *</label>
            <select id="select-unidade-envio-lote" name="unidade" required></select>
            <small class="texto-suave">A lista mostra só as unidades disponíveis para todos os prontuários selecionados.</small>
          </div>
          <div class="campo">
            <label for="obs-unidade-envio-lote">Observação</label>
            <textarea id="obs-unidade-envio-lote" name="observacao" rows="2" maxlength="1000"></textarea>
          </div>
          <div class="form-acoes">
            <button type="button" class="btn btn-ghost" data-fechar-modal="modal-enviar-unidade-lote">Cancelar</button>
            <button type="submit" class="btn btn-primario">Enviar</button>
          </div>
        </form>
      </div>`;
    document.body.appendChild(modal);
    modal.addEventListener("click", (ev) => { if (ev.target === modal) fecharModal(modal.id); });
  }
  modal.querySelector(".modal-lote-quantidade").textContent = `${ids.length} prontuário(s) selecionado(s).`;
  document.getElementById("select-unidade-envio-lote").innerHTML =
    `<option value="atual">Unidade atual de cada prontuário</option>`
    + comuns.map((u) => `<option value="${esc(u.id)}">${esc(u.nome)}${u.id < 0 ? " (cadastrada no sistema)" : ""}</option>`).join("");
  document.getElementById("obs-unidade-envio-lote").value = "";

  const dados = await formularioModalLote("modal-enviar-unidade-lote", "form-enviar-unidade-lote");
  if (!dados) return null;
  return { unidade: dados.unidade, observacao: (dados.observacao || "").trim(), atuais };
}

/** Envia um prontuario para a unidade escolhida em escolherUnidadeEnvioLote. */
function enviarParaUnidadeLote(id, escolha) {
  const unidadeId = escolha.unidade === "atual" ? escolha.atuais[id] : Number(escolha.unidade);
  if (unidadeId === null || unidadeId === undefined) {
    return Promise.reject(new Error("prontuário sem unidade atual definida"));
  }
  return apiFetch(`/api/prontuarios/${encodeURIComponent(id)}/mover`, {
    method: "POST",
    body: JSON.stringify({ destino: "unidade", unidade_id: unidadeId, observacao: escolha.observacao }),
  });
}

/** Liga o botao "Editar" da Localizacao Fisica na pagina de Analisar (SOP e
 * Contas Medicas/NAC - ver #localizacao-fisica-valor e
 * #btn-editar-localizacao-fisica nos templates). Exige um global
 * PRONTUARIO_ID (ja definido em analise.html/analise_c_medicas.html). */
let _edicaoLocalizacaoFisicaLigada = false;
function configurarEdicaoLocalizacaoFisica() {
  // Delegado no document (uma vez so): o botao pode chegar depois, com os
  // dados do prontuario (tela de analise carregada por partes).
  if (_edicaoLocalizacaoFisicaLigada) return;
  _edicaoLocalizacaoFisicaLigada = true;
  document.addEventListener("click", async (ev) => {
    if (!ev.target.closest("#btn-editar-localizacao-fisica")) return;
    const valorEl = document.getElementById("localizacao-fisica-valor");
    if (!valorEl) return;
    const nova = prompt("Localização física do prontuário:", valorEl.dataset.valor || "");
    if (nova === null) return;
    try {
      await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/localizacao-fisica`, {
        method: "PUT",
        body: JSON.stringify({ localizacao_fisica: nova }),
      });
      valorEl.textContent = nova || "-";
      valorEl.dataset.valor = nova;
    } catch (e) {
      alert(e.message);
    }
  });
}

/* ---------------------------------------------------------
 * TELA DE ANALISE CARREGADA POR PARTES (SOP e Contas Medicas)
 * A pagina chega so com o esqueleto: cada secao e um lugar
 * [data-parte-analise="<parte>"] com a logo animada (ver
 * templates/_analise_partes.html). Aqui cada secao e buscada em
 * /analise/<id>/parte/<tela>/<parte> e entra na pagina assim que chega,
 * sem esperar as outras. Usa os globais PRONTUARIO_ID, TELA_ANALISE e
 * PARTES_ANALISE (na ordem de carregamento) definidos no template.
 * --------------------------------------------------------- */

// Poucas por vez: cada secao usa uma conexao do pool do sistema hospitalar.
const CONCORRENCIA_PARTES_ANALISE = 3;

let _partesAnaliseIniciadas = false;
async function carregarPartesAnalise() {
  if (typeof PARTES_ANALISE === "undefined" || !PARTES_ANALISE.length) return;
  if (_partesAnaliseIniciadas) return;
  _partesAnaliseIniciadas = true;
  const total = PARTES_ANALISE.length;
  const fila = [...PARTES_ANALISE];
  let concluidas = 0;
  let falhas = 0;

  const atualizarProgresso = () => {
    const texto = document.getElementById("progresso-analise-texto");
    const barra = document.getElementById("progresso-analise-barra");
    if (texto) texto.textContent = `Carregando a análise: ${concluidas} de ${total} seções`;
    if (barra) barra.style.width = `${Math.round((concluidas / total) * 100)}%`;
  };
  atualizarProgresso();

  async function trabalhador() {
    while (fila.length) {
      const parte = fila.shift();
      if (!(await carregarParteAnalise(parte))) falhas += 1;
      concluidas += 1;
      atualizarProgresso();
    }
  }
  await Promise.all(Array.from({ length: Math.min(CONCORRENCIA_PARTES_ANALISE, total) }, trabalhador));

  const progresso = document.getElementById("progresso-analise");
  if (progresso) {
    if (falhas) {
      const texto = document.getElementById("progresso-analise-texto");
      if (texto) texto.textContent = `Análise carregada com ${falhas} seção(ões) com erro: use "Tentar novamente" na seção.`;
    } else {
      progresso.classList.add("concluido");
      setTimeout(() => progresso.remove(), 450);
    }
  }
  document.dispatchEvent(new CustomEvent("analise:concluida", { detail: { falhas } }));
}

/** Busca e coloca na pagina UMA secao. true se deu certo. */
async function carregarParteAnalise(parte) {
  // Nomes das partes sao fixos ([a-z_], ver TELAS_ANALISE em app.py).
  const lugar = document.querySelector(`[data-parte-analise="${parte}"]`);
  if (!lugar) return true;
  const url = `/analise/${encodeURIComponent(PRONTUARIO_ID)}/parte/`
    + `${encodeURIComponent(TELA_ANALISE)}/${encodeURIComponent(parte)}`;
  try {
    const resp = await fetch(url, { credentials: "same-origin" });
    // Sessao expirada: o servidor manda para o login; recarrega a pagina
    // inteira em vez de colocar a tela de login dentro da secao.
    if (resp.redirected && new URL(resp.url).pathname === "/login") {
      window.location.reload();
      return false;
    }
    const texto = await resp.text();
    if (!resp.ok) throw new Error(texto.trim().slice(0, 300) || `Erro HTTP ${resp.status}`);

    const molde = document.createElement("template");
    molde.innerHTML = texto;
    Array.from(molde.content.children).forEach((el) => el.classList.add("parte-analise-carregada"));
    lugar.replaceWith(molde.content);

    if (parte === "form_pendencia") {
      const botao = document.getElementById("btn-nova-pendencia");
      if (botao) { botao.disabled = false; botao.removeAttribute("title"); }
    }
    document.dispatchEvent(new CustomEvent("analise:parte-carregada", { detail: { parte } }));
    return true;
  } catch (e) {
    mostrarErroParteAnalise(lugar, parte, e.message);
    return false;
  }
}

/** Troca a logo de carregamento da secao por uma mensagem de erro com o
 * botao "Tentar novamente" (busca so aquela secao de novo). */
function mostrarErroParteAnalise(lugar, parte, mensagem) {
  const titulo = lugar.dataset.parteTitulo || parte;
  const conteudoOriginal = lugar.innerHTML;
  lugar.removeAttribute("aria-busy");
  lugar.innerHTML = "";
  const caixa = document.createElement("div");
  caixa.className = "parte-analise-erro";
  const texto = document.createElement("span");
  texto.textContent = `Não foi possível carregar ${titulo}: ${mensagem}`;
  const botao = document.createElement("button");
  botao.type = "button";
  botao.className = "btn btn-outline btn-sm";
  botao.textContent = "Tentar novamente";
  botao.addEventListener("click", async () => {
    lugar.innerHTML = conteudoOriginal;
    lugar.setAttribute("aria-busy", "true");
    await carregarParteAnalise(parte);
  });
  caixa.append(texto, botao);
  lugar.appendChild(caixa);
}

/* ---------------------------------------------------------------
 * Ordenacao das listas (abas do SOP e de Contas Medicas): uma seta ao lado
 * de cada titulo de coluna; clicar ordena a lista por aquela coluna
 * (crescente; clicar de novo, decrescente). Ordena a LISTA INTEIRA, nao so
 * a pagina exibida:
 * - listas paginadas no navegador: o renderizador passa a lista por
 *   ordenarParaTela(tbodyId, lista, linhaFn) antes de paginar; o valor de
 *   cada linha e o texto da celula da coluna, como aparece na tela;
 * - lista paginada no servidor (Altas): a coluna tem data-campo-ordenacao e
 *   o servidor ordena (paramsOrdenacao);
 * - demais tabelas (buscas sem paginacao): reordena as linhas na tela.
 * Vazios ("-") sempre no fim. Datas dd/mm/aa [hh:mm], tempos "12h 30min" e
 * numeros sao comparados como valor; o resto como texto (sem diferenciar
 * maiusculas/acentos, numeros dentro do texto em ordem numerica).
 * --------------------------------------------------------------- */
const _ORDENACAO = {};
const _CHAVES_ORDENACAO = new WeakMap();
const COLUNAS_SEM_ORDENACAO = /^(ações|relatórios)$/i;
const SETA_ORDENACAO = {
  nenhuma: '<svg viewBox="0 0 24 24" width="12" height="12" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="8 9 12 5 16 9"/><polyline points="8 15 12 19 16 15"/></svg>',
  asc: '<svg viewBox="0 0 24 24" width="12" height="12" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="19" x2="12" y2="5"/><polyline points="6 11 12 5 18 11"/></svg>',
  desc: '<svg viewBox="0 0 24 24" width="12" height="12" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><line x1="12" y1="5" x2="12" y2="19"/><polyline points="6 13 12 19 18 13"/></svg>',
};

/** Valor comparavel do texto de uma celula (null = vazio). */
function valorOrdenacao(texto) {
  const t = String(texto ?? "").replace(/\s+/g, " ").trim();
  if (!t || t === "-") return null;
  if (/^sem pend[eê]ncia/i.test(t)) return { n: 0 }; // coluna Pendencias: "N aberta(s)" / "Sem pendencia"
  let m = t.match(/^(\d{2})\/(\d{2})\/(\d{2}|\d{4})(?: (\d{2}):(\d{2}))?/);
  if (m) {
    const ano = m[3].length === 2 ? 2000 + Number(m[3]) : Number(m[3]);
    return { n: Date.UTC(ano, Number(m[2]) - 1, Number(m[1]), Number(m[4] || 0), Number(m[5] || 0)) };
  }
  m = t.match(/^(\d+)h (\d+)min/);
  if (m) return { n: Number(m[1]) * 60 + Number(m[2]) };
  m = t.match(/^-?\d+(?:,\d+)?(?=\s|$|[^\d/])/);
  if (m) return { n: Number(m[0].replace(",", ".")) };
  return { s: t };
}

/** Compara dois valores de valorOrdenacao: vazios no fim nos dois sentidos,
 * numeros antes de textos. */
function compararOrdenacao(a, b, direcao) {
  if (a === null || b === null) return a === b ? 0 : (a === null ? 1 : -1);
  let r;
  if ("n" in a && "n" in b) r = a.n - b.n;
  else if ("n" in a) r = -1;
  else if ("n" in b) r = 1;
  else r = a.s.localeCompare(b.s, "pt-BR", { numeric: true, sensitivity: "base" });
  return r * direcao;
}

function textoCelulaOrdenacao(td) {
  if (!td) return "";
  return td.dataset.ordem !== undefined ? td.dataset.ordem : td.textContent;
}

/** Indice (na linha) da coluna de rotulo 'rotulo' da tabela do tbody: o
 * cabecalho pode ganhar colunas depois (selecao em lote). */
function indiceColunaOrdenacao(tbody, rotulo) {
  const th = [...tbody.closest("table").querySelectorAll("thead th")]
    .find((x) => x.dataset.rotuloOrdenacao === rotulo);
  return th ? th.cellIndex : -1;
}

/** Lista (copia) na ordem escolhida para o tbody, ou a propria lista se
 * nenhuma coluna foi escolhida. linhaFn(item) devolve o <tr> do item. */
function ordenarParaTela(tbodyId, lista, linhaFn) {
  const estado = _ORDENACAO[tbodyId];
  const tbody = document.getElementById(tbodyId);
  if (!estado || estado.campo || !tbody || !Array.isArray(lista)) return lista;
  const indice = indiceColunaOrdenacao(tbody, estado.rotulo);
  if (indice < 0) return lista;
  const molde = document.createElement("template");
  const chave = (item) => {
    // Cache por item e coluna: as listas so mudam quando sao recarregadas.
    let porItem = typeof item === "object" && item ? _CHAVES_ORDENACAO.get(item) : null;
    const id = `${tbodyId}|${indice}`;
    if (porItem && id in porItem) return porItem[id];
    molde.innerHTML = `<table><tbody>${linhaFn(item)}</tbody></table>`;
    const tr = molde.content.querySelector("tr");
    const valor = valorOrdenacao(textoCelulaOrdenacao(tr && tr.cells[indice]));
    if (typeof item === "object" && item) {
      if (!porItem) { porItem = {}; _CHAVES_ORDENACAO.set(item, porItem); }
      porItem[id] = valor;
    }
    return valor;
  };
  return lista.map((item, i) => ({ item, i, v: chave(item) }))
    .sort((a, b) => compararOrdenacao(a.v, b.v, estado.direcao) || a.i - b.i)
    .map((x) => x.item);
}

/** Parametros de ordenacao para listas ordenadas no servidor (Altas). */
function paramsOrdenacao(tbodyId, params) {
  const estado = _ORDENACAO[tbodyId];
  if (estado && estado.campo) {
    params.set("ordem", estado.campo);
    params.set("direcao", estado.direcao === 1 ? "asc" : "desc");
  }
  return params;
}

/** Reordena as linhas ja exibidas (tabelas sem paginacao). */
function ordenarLinhasNaTela(tbody) {
  const estado = _ORDENACAO[tbody.id];
  if (!estado) return;
  const indice = indiceColunaOrdenacao(tbody, estado.rotulo);
  const linhas = [...tbody.rows];
  if (indice < 0 || linhas.length < 2 || linhas.some((tr) => tr.cells.length <= indice)) return;
  linhas.map((tr, i) => ({ tr, i, v: valorOrdenacao(textoCelulaOrdenacao(tr.cells[indice])) }))
    .sort((a, b) => compararOrdenacao(a.v, b.v, estado.direcao) || a.i - b.i)
    .forEach((x) => tbody.appendChild(x.tr));
}

function atualizarSetasOrdenacao(tabela, tbodyId) {
  const estado = _ORDENACAO[tbodyId];
  tabela.querySelectorAll("thead th[data-rotulo-ordenacao]").forEach((th) => {
    const ativa = estado && estado.rotulo === th.dataset.rotuloOrdenacao;
    const sentido = ativa ? (estado.direcao === 1 ? "asc" : "desc") : "nenhuma";
    const botao = th.querySelector(".btn-ordenar");
    botao.innerHTML = SETA_ORDENACAO[sentido];
    botao.classList.toggle("ativo", !!ativa);
    const rotulo = th.dataset.rotuloOrdenacao;
    botao.title = ativa
      ? `Ordenado por ${rotulo} (${sentido === "asc" ? "crescente" : "decrescente"}). Clique para inverter.`
      : `Ordenar por ${rotulo}`;
    botao.setAttribute("aria-label", botao.title);
    if (ativa) th.setAttribute("aria-sort", sentido === "asc" ? "ascending" : "descending");
    else th.removeAttribute("aria-sort");
  });
}

/**
 * Coloca a seta de ordenacao em cada coluna das tabelas .tabela-padrao da
 * tela (menos Acoes, Relatorios e a selecao em lote). 'rerender' e
 * {tbodyId: funcao} que redesenha a lista ja ordenada (listas paginadas);
 * tabela fora dele e reordenada na tela, inclusive a cada nova busca.
 */
function configurarOrdenacaoTabelas(rerender = {}) {
  document.querySelectorAll("table.tabela-padrao").forEach((tabela) => {
    const tbody = tabela.querySelector("tbody[id]");
    if (!tbody || tabela.dataset.ordenacaoLigada) return;
    tabela.dataset.ordenacaoLigada = "1";
    tabela.querySelectorAll("thead th").forEach((th) => {
      const rotulo = th.textContent.replace(/\s+/g, " ").trim();
      if (!rotulo || COLUNAS_SEM_ORDENACAO.test(rotulo) || th.classList.contains("col-selecao")) return;
      th.dataset.rotuloOrdenacao = rotulo;
      th.classList.add("th-ordenavel");
      const botao = document.createElement("button");
      botao.type = "button";
      botao.className = "btn-ordenar";
      th.appendChild(botao);
      botao.addEventListener("click", () => {
        const atual = _ORDENACAO[tbody.id];
        const direcao = atual && atual.rotulo === rotulo && atual.direcao === 1 ? -1 : 1;
        _ORDENACAO[tbody.id] = { rotulo, direcao, campo: th.dataset.campoOrdenacao || null };
        atualizarSetasOrdenacao(tabela, tbody.id);
        if (rerender[tbody.id]) rerender[tbody.id]();
        else ordenarLinhasNaTela(tbody);
      });
    });
    atualizarSetasOrdenacao(tabela, tbody.id);
    if (!rerender[tbody.id]) {
      // Nova busca redesenha o tbody: reaplica a ordem escolhida.
      const observador = new MutationObserver(() => {
        ordenarLinhasNaTela(tbody);
        observador.takeRecords(); // as mudancas da propria ordenacao
      });
      observador.observe(tbody, { childList: true });
    }
  });
}
