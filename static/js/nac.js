/**
 * nac.js - Prontuários arquivados (NAC)
 * Lista prontuarios com status "nac" e permite confirmar o recebimento
 * fisico. Mesma mecanica de custodia da tela Unidade, sem a secao de
 * pendencias (o NAC e um estagio de arquivamento, nao de conferencia).
 * Duas abas (Enviado para o NAC / No NAC), cada uma com paginacao
 * client-side (os dados completos ja vem numa unica chamada).
 */

let enviadosNacPaginaAtual = 1;
let nacPaginaAtual = 1;
let enviadosNacCache = [];
let nacCache = [];

document.addEventListener("DOMContentLoaded", () => {
  configurarAbas();
  carregarNac();

  document.getElementById("btn-enviados-nac-anterior").addEventListener("click", () => renderizarEnviadosNac(enviadosNacPaginaAtual - 1));
  document.getElementById("btn-enviados-nac-proxima").addEventListener("click", () => renderizarEnviadosNac(enviadosNacPaginaAtual + 1));
  document.getElementById("btn-nac-anterior").addEventListener("click", () => renderizarTabelaNac(nacPaginaAtual - 1));
  document.getElementById("btn-nac-proxima").addEventListener("click", () => renderizarTabelaNac(nacPaginaAtual + 1));

  let timerBusca;
  ["filtro-nome", "filtro-numero", "filtro-data-inicio", "filtro-data-fim"].forEach((id) => {
    document.getElementById(id).addEventListener("input", () => {
      clearTimeout(timerBusca);
      timerBusca = setTimeout(carregarNac, 350);
    });
  });
});

async function carregarNac() {
  const nome = document.getElementById("filtro-nome").value.trim();
  const numero = document.getElementById("filtro-numero").value.trim();
  const dataInicio = document.getElementById("filtro-data-inicio").value;
  const dataFim = document.getElementById("filtro-data-fim").value;

  const params = new URLSearchParams({ status: "nac" });
  if (nome) params.set("nome", nome);
  if (numero) params.set("numero", numero);
  if (dataInicio) params.set("data_inicio", dataInicio);
  if (dataFim) params.set("data_fim", dataFim);

  const tbody = document.getElementById("tbody-nac");
  const tbodyEnviados = document.getElementById("tbody-enviados-nac");
  try {
    const lista = await apiFetch(`/api/prontuarios?${params.toString()}`);
    enviadosNacCache = lista.filter((p) => !p.recebido_nac_em);
    nacCache = lista.filter((p) => p.recebido_nac_em);

    renderizarEnviadosNac(1);
    renderizarTabelaNac(1);
    document.getElementById("kpi-total-nac").textContent = nacCache.length;

    direcionarAbaConformeBusca(!!(nome || numero), {
      "enviados-nac": enviadosNacCache.length,
      "nac": nacCache.length,
    }, ["enviados-nac", "nac"]);
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
    tbodyEnviados.innerHTML = `<tr><td colspan="9" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function renderizarEnviadosNac(pagina) {
  const tbody = document.getElementById("tbody-enviados-nac");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(enviadosNacCache, pagina);
  enviadosNacPaginaAtual = paginaAtual;
  atualizarControlesPaginacao("enviados-nac", paginaAtual, totalPaginas);
  definirContadorAba("enviados-nac", enviadosNacCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Nenhum prontuário aguardando confirmação.</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map((p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td class="acoes-linha">
        <button class="acao-edicao btn btn-primario btn-sm" onclick="confirmarRecebimentoNac(${esc(p.id)})">Recebido</button>
      </td>
    </tr>
  `).join("");
}

async function confirmarRecebimentoNac(id) {
  if (!confirm("Confirmar que este prontuário foi recebido fisicamente no NAC?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/confirmar-recebimento-nac`, { method: "POST" });
    carregarNac();
  } catch (e) {
    alert(e.message);
  }
}

function renderizarTabelaNac(pagina) {
  const tbody = document.getElementById("tbody-nac");
  const { itens, pagina: paginaAtual, totalPaginas } = paginar(nacCache, pagina);
  nacPaginaAtual = paginaAtual;
  atualizarControlesPaginacao("nac", paginaAtual, totalPaginas);
  definirContadorAba("nac", nacCache.length);

  if (!itens.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Nenhum prontuário no NAC no momento.</td></tr>`;
    return;
  }

  tbody.innerHTML = itens.map((p) => `
    <tr>
      <td>${esc(p.isn_internacao || "-")}</td>
      <td><strong>${esc(p.numero_prontuario)}</strong>${etiqueta24h(p.internacao_total_dias)}</td>
      <td>${esc(p.paciente_nome)}</td>
      <td>${esc(p.unidade_nome || "-")}</td>
      <td>${esc(formatarDataSimples(p.data_internacao))}</td>
      <td>${esc(formatarDataSimples(p.data_alta))}</td>
      <td>${badgeDestino(p.destino)}</td>
      <td>
        ${esc(p.localizacao_fisica || "-")}
        <button class="acao-edicao btn btn-ghost btn-sm" style="margin-left:6px;" type="button"
                onclick="editarLocalizacaoFisicaNac(${esc(p.id)}, ${argJs(p.localizacao_fisica || "")})">Editar</button>
      </td>
      <td>${esc(formatarData(p.atualizado_em))}</td>
      <td class="acoes-linha">
        <button class="acao-edicao btn btn-verde-agua btn-sm" onclick="devolverParaContasMedicas(${esc(p.id)})">Devolver p/ Contas Médicas</button>
      </td>
    </tr>
  `).join("");
}

async function editarLocalizacaoFisicaNac(id, atual) {
  const nova = prompt("Localização física do prontuário:", atual || "");
  if (nova === null) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/localizacao-fisica`, {
      method: "PUT",
      body: JSON.stringify({ localizacao_fisica: nova }),
    });
    carregarNac();
  } catch (e) {
    alert(e.message);
  }
}

async function devolverParaContasMedicas(id) {
  if (!confirm("Devolver este prontuário para Contas Médicas?")) return;
  try {
    await apiFetch(`/api/prontuarios/${id}/mover`, {
      method: "POST",
      body: JSON.stringify({ destino: "contas_medicas", observacao: "Devolvido pelo NAC" }),
    });
    carregarNac();
  } catch (e) {
    alert(e.message);
  }
}
