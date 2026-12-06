/**
 * pacientes_internados.js
 * Pacientes atualmente internados (sem alta registrada no sistema
 * hospitalar), com a clinica/enfermaria/leito atual e o total de dias
 * internado. Busca so uma vez; o filtro e aplicado no navegador. Clicar
 * numa internacao abre, abaixo da linha, a AIH e o(s) Relatorio(s) de Alta
 * (buscados sob demanda e guardados em cache por isn_internacao).
 */

let pacientesInternadosCache = [];
const detalhesInternacaoCache = {};

document.addEventListener("DOMContentLoaded", () => {
  carregarPacientesInternados();

  let timerBusca;
  document.getElementById("filtro-busca").addEventListener("input", () => {
    clearTimeout(timerBusca);
    timerBusca = setTimeout(aplicarFiltroPacientesInternados, 250);
  });

  document.getElementById("filtro-clinica").addEventListener("change", aplicarFiltroPacientesInternados);

  document.getElementById("tbody-pacientes-internados").addEventListener("click", (ev) => {
    const linha = ev.target.closest(".linha-paciente-internado");
    if (!linha) return;
    alternarDetalhesInternacao(linha);
  });
});

async function carregarPacientesInternados() {
  const tbody = document.getElementById("tbody-pacientes-internados");
  try {
    pacientesInternadosCache = await apiFetch("/api/pacientes-internados");
    preencherFiltroClinica();
    aplicarFiltroPacientesInternados();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
    document.getElementById("kpi-total-internados").textContent = "--";
  }
}

function preencherFiltroClinica() {
  const select = document.getElementById("filtro-clinica");
  const clinicas = [...new Set(pacientesInternadosCache.map((p) => p.dsc_clinica).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, "pt-BR"));
  select.innerHTML = `<option value="">Todas</option>` +
    clinicas.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
}

function aplicarFiltroPacientesInternados() {
  const termo = document.getElementById("filtro-busca").value.trim().toLowerCase();
  const clinica = document.getElementById("filtro-clinica").value;

  let lista = pacientesInternadosCache;
  if (clinica) {
    lista = lista.filter((p) => p.dsc_clinica === clinica);
  }
  if (termo) {
    lista = lista.filter((p) => [
      p.paciente_nome, p.num_prontuario, p.dsc_clinica, p.dsc_enfermaria, p.dsc_leito,
    ].some((campo) => (campo || "").toLowerCase().includes(termo)));
  }

  document.getElementById("kpi-total-internados").textContent = pacientesInternadosCache.length;
  renderizarPacientesInternados(lista);
}

function renderizarPacientesInternados(lista) {
  const tbody = document.getElementById("tbody-pacientes-internados");
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Nenhum paciente internado encontrado.</td></tr>`;
    return;
  }

  tbody.innerHTML = lista.map((p) => `
    <tr class="linha-clicavel linha-paciente-internado" data-isn-internacao="${esc(p.isn_internacao)}"
        title="Clique para ver AIH e Relatório de Alta">
      <td>${esc(p.isn_internacao)}</td>
      <td><strong>${esc(p.num_prontuario || "-")}</strong></td>
      <td>${esc(p.paciente_nome || "-")}</td>
      <td>${esc(p.dsc_clinica || "-")}</td>
      <td>${esc(p.dsc_enfermaria || "-")}</td>
      <td>${esc(p.dsc_leito || "-")}</td>
      <td>${badgeDiasAlta(p.dias_internado)}</td>
      <td>${esc(p.aih_total || 0)}</td>
      <td>${esc(p.relatorio_alta_total || 0)}</td>
    </tr>
    <tr class="linha-detalhes-internacao" style="display:none;">
      <td colspan="9" style="background:#F7F9FA;"></td>
    </tr>
  `).join("");
}

async function alternarDetalhesInternacao(linha) {
  const linhaDetalhes = linha.nextElementSibling;
  if (!linhaDetalhes || !linhaDetalhes.classList.contains("linha-detalhes-internacao")) return;

  if (linhaDetalhes.style.display !== "none") {
    linhaDetalhes.style.display = "none";
    return;
  }

  const isnInternacao = linha.dataset.isnInternacao;
  const celula = linhaDetalhes.querySelector("td");
  linhaDetalhes.style.display = "";

  if (detalhesInternacaoCache[isnInternacao]) {
    celula.innerHTML = montarHtmlDetalhesInternacao(detalhesInternacaoCache[isnInternacao]);
    return;
  }

  celula.innerHTML = `<span class="texto-suave">Carregando...</span>`;
  try {
    const detalhes = await apiFetch(`/api/pacientes-internados/${isnInternacao}/detalhes`);
    detalhesInternacaoCache[isnInternacao] = detalhes;
    celula.innerHTML = montarHtmlDetalhesInternacao(detalhes);
  } catch (e) {
    celula.innerHTML = `<span class="texto-suave">Erro ao carregar: ${esc(e.message)}</span>`;
  }
}

function montarHtmlDetalhesInternacao(detalhes) {
  return `
    <div style="padding:8px 4px;">
      <h4 style="margin:0 0 8px;">AIH</h4>
      ${montarTabelaAih(detalhes.aih)}
      <h4 style="margin:18px 0 8px;">Relatório de Alta</h4>
      ${montarTabelaRelatorioAlta(detalhes.relatorio_alta)}
    </div>
  `;
}

function montarTabelaAih(linhas) {
  if (!linhas || !linhas.length) {
    return `<p class="vazio-estado">Nenhuma AIH encontrada para esta internação.</p>`;
  }
  const primeira = linhas[0];
  const cids = linhas.filter((l) => l.cod_cid10 || l.dsc_cid10);
  return `
    <table class="tabela-padrao">
      <thead>
        <tr>
          <th>Data da Admissão</th>
          <th>Profissional</th>
          <th>CID</th>
        </tr>
      </thead>
      <tbody>
        ${cids.length ? cids.map((l) => `
          <tr>
            <td>${esc(formatarData(primeira.dat_admissao))}</td>
            <td>${esc(profissionalComConselho(primeira.profissional_nome, primeira.profissional_conselho, primeira.profissional_num_conselho))}</td>
            <td>${esc(l.cod_cid10 || "-")} ${esc(l.dsc_cid10 || "")}${l.primario === "S" ? ' <span class="badge badge-ok">Principal</span>' : ""}</td>
          </tr>
        `).join("") : `
          <tr>
            <td>${esc(formatarData(primeira.dat_admissao))}</td>
            <td>${esc(profissionalComConselho(primeira.profissional_nome, primeira.profissional_conselho, primeira.profissional_num_conselho))}</td>
            <td>-</td>
          </tr>
        `}
      </tbody>
    </table>
  `;
}

function montarTabelaRelatorioAlta(linhas) {
  if (!linhas || !linhas.length) {
    return `<p class="vazio-estado">Nenhum relatório de alta registrado para esta internação.</p>`;
  }
  return linhas.map((r) => `
    <div class="card-branco" style="margin-bottom:10px; box-shadow:none; border:1px solid var(--cor-borda);">
      ${r.dat_cancelamento ? `<span class="badge badge-cancelado" title="Cancelado em ${esc(formatarData(r.dat_cancelamento))}" style="margin-bottom:10px;">Cancelado</span>` : ""}
      <div class="form-grid">
        <div class="info-item">
          <label>Registrado em</label>
          <span>${esc(formatarData(r.dat_cadastro))}</span>
        </div>
        <div class="info-item">
          <label>Alta Programada</label>
          <span>${esc(formatarData(r.dat_programada))}</span>
        </div>
        <div class="info-item">
          <label>Motivo da Alta</label>
          <span>${esc(r.dsc_motivo_alta || "-")}</span>
        </div>
        <div class="info-item">
          <label>Clínica</label>
          <span>${esc(r.dsc_clinica || "-")}</span>
        </div>
        <div class="info-item">
          <label>Profissional</label>
          <span>${esc(profissionalComConselho(r.profissional_nome, r.profissional_conselho, r.profissional_num_conselho))}</span>
        </div>
        <div class="info-item">
          <label>CID Principal</label>
          <span>${esc(r.cod_cid10_principal || "-")} ${esc(r.dsc_cid10_principal || "")}</span>
        </div>
        <div class="info-item">
          <label>CID Secundário</label>
          <span>${esc(r.cod_cid10_secundario || "-")} ${esc(r.dsc_cid10_secundario || "")}</span>
        </div>
        <div class="info-item">
          <label>CID Terciário</label>
          <span>${esc(r.cod_cid10_terciario || "-")} ${esc(r.dsc_cid10_terciario || "")}</span>
        </div>
      </div>
      ${r.dsc_diagnostico ? `<p><strong>Diagnóstico:</strong> ${esc(r.dsc_diagnostico)}</p>` : ""}
      ${r.dsc_resumo_clinico ? `
      <details class="secao-recolhivel">
        <summary><strong>Resumo Clínico</strong></summary>
        <p style="margin-top:8px;">${esc(r.dsc_resumo_clinico)}</p>
      </details>` : ""}
      ${r.dsc_exames_realizados ? `
      <details class="secao-recolhivel">
        <summary><strong>Exames Realizados</strong></summary>
        <p style="margin-top:8px;">${esc(r.dsc_exames_realizados)}</p>
      </details>` : ""}
      ${r.dsc_sequelas_apresentadas ? `<p><strong>Sequelas Apresentadas:</strong> ${esc(r.dsc_sequelas_apresentadas)}</p>` : ""}
      ${r.dsc_justificativa_outros ? `<p><strong>Justificativa:</strong> ${esc(r.dsc_justificativa_outros)}</p>` : ""}
    </div>
  `).join("");
}
