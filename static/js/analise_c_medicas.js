/**
 * analise_c_medicas.js
 * Pagina de analise de um prontuario a partir de Contas Medicas: registra
 * pendencias, confirma/devolve pendencias resolvidas pela Unidade e permite
 * devolver o prontuario para o SOP.
 */

let pendenciasAbertasCount = 0;

// Codigo SIGTAP (10 digitos) escolhido no modal "Incluir Procedimento".
let procedimentoSelecionadoCodigo = null;

document.addEventListener("DOMContentLoaded", () => {
  carregarPartesAnalise();
  carregarPendencias();
  carregarHistorico();
  configurarBuscaProfissional();
  configurarToggleItensPrescricao();
  configurarFiltroHistoricoExames();
  configurarAih();
  configurarResponsaveis();
  configurarEdicaoLocalizacaoFisica();
  configurarInserirExameResumo();
  configurarIncluirPrescricaoResumo();
  configurarOpms();
  configurarEnderecoPaciente();

  const btnNovaPendencia = document.getElementById("btn-nova-pendencia");
  if (btnNovaPendencia) {
    btnNovaPendencia.addEventListener("click", () => {
      carregarProfissionaisCadastrados().catch(() => {});
      limparBuscaProfissional();
      carregarPrescricoesPendencia(PRONTUARIO_ID);
      carregarEvolucoesPendencia(PRONTUARIO_ID);
      carregarExamesPendencia(PRONTUARIO_ID);
      abrirModal("modal-nova-pendencia");
    });
  }

  document.getElementById("form-nova-pendencia").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    // Profissional e opcional, mas se algo foi digitado tem que ser escolhido na lista.
    if (document.getElementById("input-busca-profissional").value.trim()
        && !document.getElementById("input-profissional-selecionado").value) {
      alert("Selecione o profissional na lista de resultados ou apague o campo.");
      return;
    }
    const form = ev.target;
    const dados = Object.fromEntries(new FormData(form).entries());
    dados.prontuario_id = PRONTUARIO_ID;

    try {
      await apiFetch("/api/pendencias", { method: "POST", body: JSON.stringify(dados) });
      fecharModal("modal-nova-pendencia");
      form.reset();
      limparBuscaProfissional();
      carregarPendencias();
    } catch (e) {
      alert(e.message);
    }
  });

  const btnEnviarSop = document.getElementById("btn-enviar-sop");
  if (btnEnviarSop) {
    btnEnviarSop.addEventListener("click", async () => {
      if (!confirm("Confirmar envio deste prontuário para o SOP?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "sop", observacao: "Devolvido pela equipe de Contas Médicas" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnEnviarAuditoria = document.getElementById("btn-enviar-auditoria");
  if (btnEnviarAuditoria) {
    btnEnviarAuditoria.addEventListener("click", async () => {
      if (!confirm("Confirmar envio deste prontuário para Auditoria?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "auditoria", observacao: "Enviado para auditoria" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnEnviarConferenciaNota = document.getElementById("btn-enviar-conferencia-nota");
  if (btnEnviarConferenciaNota) {
    btnEnviarConferenciaNota.addEventListener("click", async () => {
      if (!confirm("Confirmar envio deste prontuário para Conferência de Nota?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "conferencia_nota", observacao: "Enviado para conferência de nota" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnDevolverFaturamentoConferencia = document.getElementById("btn-devolver-faturamento-conferencia");
  if (btnDevolverFaturamentoConferencia) {
    btnDevolverFaturamentoConferencia.addEventListener("click", async () => {
      if (!confirm("Confirmar devolução deste prontuário para o Faturamento?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "pronto_faturamento", observacao: "Devolvido pela Conferência de Nota para o Faturamento" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnEnviarDigitacao = document.getElementById("btn-enviar-digitacao");
  if (btnEnviarDigitacao) {
    btnEnviarDigitacao.addEventListener("click", async () => {
      if (!confirm("Confirmar envio deste prontuário para Digitação?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "digitacao", observacao: "Enviado para digitação" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  // Em Digitacao: devolve para o Faturamento, para quem enviou para a digitacao.
  const btnDevolverFaturamentoDigitacao = document.getElementById("btn-devolver-faturamento-digitacao");
  if (btnDevolverFaturamentoDigitacao) {
    btnDevolverFaturamentoDigitacao.addEventListener("click", async () => {
      if (!confirm("Devolver este prontuário da Digitação para o Faturamento, para quem o enviou?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/devolver-para-faturamento`, { method: "POST" });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnProntuarioFaturado = document.getElementById("btn-prontuario-faturado");
  if (btnProntuarioFaturado) {
    btnProntuarioFaturado.addEventListener("click", async () => {
      if (!confirm("Confirmar que este prontuário foi faturado? Isso finaliza o processo.")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "finalizado", observacao: "Prontuário faturado" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnProntuarioNaoFaturado = document.getElementById("btn-prontuario-nao-faturado");
  if (btnProntuarioNaoFaturado) {
    btnProntuarioNaoFaturado.addEventListener("click", async () => {
      if (!confirm("Confirmar que este prontuário não será faturado?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "nao_faturado", observacao: "Prontuário marcado como não faturado" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  const btnEnviarFaturamento = document.getElementById("btn-enviar-faturamento");
  if (btnEnviarFaturamento) {
    btnEnviarFaturamento.addEventListener("click", async () => {
      if (!confirm("Confirmar envio deste prontuário de volta para o Faturamento?")) return;

      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/mover`, {
          method: "POST",
          body: JSON.stringify({ destino: "pronto_faturamento", observacao: "Devolvido pela Auditoria para o Faturamento" }),
        });
        window.location.href = "/contas-medicas";
      } catch (e) {
        alert(e.message);
      }
    });
  }

  // As competencias chegam depois (tela carregada por partes): os eventos
  // abaixo sao delegados no document e valem para qualquer competencia.

  // Tabela "Dias de Internacao (Faturamento)" por competencia: cada input
  // e um tipo de diaria cadastrado em Clinicas; a ultima linha e a diaria
  // de acompanhante. Enquanto nao for ajustada, ela acompanha ao vivo a
  // soma dos tipos marcados com acompanhante; digitar um valor a ajusta
  // (data-ajustada="1") e apagar o campo volta a usar a soma.
  // Resumo de Exames: exclamacao vermelha quando a quantidade passa da
  // Quantidade Maxima do procedimento (data-maximo; vazio = sem maximo).
  // Exames com nomes diferentes e o mesmo codigo SIGTAP somam juntos no
  // bloco (AIH): todos os do codigo ganham ou perdem a exclamacao.
  document.addEventListener("input", (ev) => {
    const input = ev.target.closest && ev.target.closest(".input-quantidade-exame");
    if (!input) return;
    const alerta = input.parentElement.querySelector(".alerta-quantidade-exame");
    if (!alerta) return;
    const bloco = input.closest('[id^="resumo-exames-"]') || document;
    const mesmos = [...bloco.querySelectorAll(".alerta-quantidade-exame")]
      .filter((a) => a.dataset.codigoSigtap === alerta.dataset.codigoSigtap);
    const total = mesmos.reduce((soma, a) => {
      const campo = a.parentElement.querySelector(".input-quantidade-exame");
      return soma + (Number(campo ? campo.value : a.dataset.quantidade) || 0);
    }, 0);
    mesmos.forEach((a) => { a.hidden = !(total > Number(a.dataset.maximo)); });
  });

  document.addEventListener("input", (ev) => {
    if (!ev.target.closest) return;
    const tabela = ev.target.closest('[id^="tabela-dias-tipo-"]');
    if (!tabela) return;
    const competencia = tabela.id.replace("tabela-dias-tipo-", "");
    const acompanhante = ev.target.closest(".input-diaria-acompanhante, .input-diaria-acompanhante-mes");
    if (acompanhante) {
      acompanhante.dataset.ajustada = acompanhante.value.trim() === "" ? "0" : "1";
      if (acompanhante.dataset.ajustada === "0" && acompanhante.dataset.mes) {
        recalcularAcompanhanteMes(tabela, acompanhante.dataset.mes);
      }
      return;
    }
    // Permanencia Maior editavel: digitar grava um valor ajustado; apagar o
    // campo volta ao calculado.
    const permanencia = ev.target.closest(".input-permanencia-maior");
    if (permanencia) {
      permanencia.dataset.ajustada = permanencia.value.trim() === "" ? "0" : "1";
      if (permanencia.dataset.ajustada === "0") recalcularPermanenciaMaior(competencia);
      return;
    }
    const diasTipo = ev.target.closest(".input-dias-tipo-diaria");
    if (diasTipo) {
      recalcularDiariaAcompanhante(competencia);
      recalcularPermanenciaMaior(competencia);
      if (diasTipo.dataset.mes) recalcularAcompanhanteMes(tabela, diasTipo.dataset.mes);
    }
  });

  // Diaria de acompanhante com quebra por competencia: em cada mes, enquanto
  // nao for ajustada, e a base (tipos sem quebra, data-base) mais os dias dos
  // tipos com acompanhante quebrados naquele mes.
  function recalcularAcompanhanteMes(tabela, mes) {
    const input = [...tabela.querySelectorAll(".input-diaria-acompanhante-mes")].find((i) => i.dataset.mes === mes);
    if (!input || input.dataset.ajustada === "1") return;
    let total = Number(input.dataset.base) || 0;
    tabela.querySelectorAll(".input-dias-tipo-diaria").forEach((i) => {
      if (i.dataset.mes === mes && i.dataset.acompanhante === "1") total += Number(i.value) || 0;
    });
    input.value = total;
  }

  // Permanencia Maior: diarias com acompanhante acima de 2x a media de
  // permanencia do procedimento da AIH (so aparece quando passa).
  function recalcularPermanenciaMaior(competencia) {
    const linha = document.getElementById(`linha-permanencia-maior-${competencia}`);
    if (!linha) return;
    const media = Number(linha.dataset.media);
    if (!Number.isFinite(media)) return;
    const input = linha.querySelector(".input-permanencia-maior");
    if (input && input.dataset.ajustada === "1") return;  // ajustada na mao: nao recalcula
    const dias = Math.max(0, somaDiariaAcompanhante(competencia) - 2 * media);
    if (input && document.activeElement !== input) input.value = dias;
    linha.hidden = dias <= 0 && document.activeElement !== input;
  }

  function somaDiariaAcompanhante(competencia) {
    const tabela = document.getElementById(`tabela-dias-tipo-${competencia}`);
    let total = 0;
    tabela.querySelectorAll(".input-dias-tipo-diaria").forEach((input) => {
      if (input.dataset.acompanhante === "1") total += Number(input.value) || 0;
    });
    return total;
  }

  function recalcularDiariaAcompanhante(competencia) {
    const total = somaDiariaAcompanhante(competencia);
    const input = document.getElementById(`input-diaria-acompanhante-${competencia}`);
    if (input && input.dataset.ajustada !== "1") input.value = total;
  }

  document.addEventListener("click", async (ev) => {
    // Um botao "Salvar Valores" por competencia (data-competencia identifica
    // a tabela correspondente, sufixada com a mesma chave).
    const btnValores = ev.target.closest(".btn-salvar-valores-faturamento");
    if (btnValores) {
      const competencia = btnValores.dataset.competencia;
      const tabela = document.getElementById(`tabela-dias-tipo-${competencia}`);
      const dias_por_tipo = {};
      tabela.querySelectorAll(".input-dias-tipo-diaria").forEach((input) => {
        dias_por_tipo[input.dataset.tipoDiariaId] = input.value;
      });
      // Caixas de confirmacao: desmarcada = deduzida dos relatorios.
      const confirmados = {};
      tabela.querySelectorAll(".check-dias-confirmado").forEach((check) => {
        confirmados[check.dataset.tipoDiariaId] = check.checked;
      });
      const inputAcompanhante = document.getElementById(`input-diaria-acompanhante-${competencia}`);
      const ajustada = !!inputAcompanhante && inputAcompanhante.dataset.ajustada === "1";
      const checkAcompanhante = document.getElementById(`check-diaria-acompanhante-${competencia}`);
      const inputPermanencia = document.getElementById(`input-permanencia-maior-${competencia}`);
      const checkPermanencia = document.getElementById(`check-permanencia-maior-${competencia}`);
      const corpo = { dias_por_tipo, confirmados };
      // Sem quebra: uma linha de acompanhante no bloco (null = soma dos tipos).
      if (inputAcompanhante) corpo.diaria_acompanhante = ajustada ? inputAcompanhante.value : null;
      if (checkAcompanhante) corpo.diaria_acompanhante_confirmado = checkAcompanhante.checked;
      // Com quebra por competencia: um valor e uma caixa por mes.
      const meses = tabela.querySelectorAll(".input-diaria-acompanhante-mes");
      if (meses.length) {
        corpo.diaria_acompanhante_meses = {};
        corpo.diaria_acompanhante_confirmado_meses = {};
        meses.forEach((i) => { corpo.diaria_acompanhante_meses[i.dataset.mes] = i.dataset.ajustada === "1" ? i.value : null; });
        tabela.querySelectorAll(".check-diaria-acompanhante-mes").forEach((c) => {
          corpo.diaria_acompanhante_confirmado_meses[c.dataset.mes] = c.checked;
        });
      }
      if (inputPermanencia) {
        corpo.permanencia_maior = inputPermanencia.dataset.ajustada === "1" ? inputPermanencia.value : null;
      }
      if (checkPermanencia) corpo.permanencia_maior_confirmado = checkPermanencia.checked;
      if (!Object.keys(dias_por_tipo).length && !ajustada && !inputPermanencia && !meses.length
          && (!checkAcompanhante || checkAcompanhante.checked)) {
        alert("Nenhuma clínica deste mês tem tipo de diária cadastrado. Classifique as clínicas na tela Clínicas "
          + "ou informe a quantidade da Diária de Acompanhante.");
        return;
      }
      try {
        const resultado = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/valores-faturamento/${competencia}`, {
          method: "PUT",
          // null = sem ajuste: a diaria de acompanhante volta a ser a soma dos
          // tipos e a Permanencia Maior volta a ser calculada.
          body: JSON.stringify(corpo),
        });
        if (inputAcompanhante) {
          inputAcompanhante.value = resultado.diaria_acompanhante;
          inputAcompanhante.dataset.ajustada = resultado.diaria_acompanhante_ajustada ? "1" : "0";
        }
        if (inputPermanencia) {
          inputPermanencia.dataset.ajustada = resultado.permanencia_maior_ajustada ? "1" : "0";
          if (resultado.permanencia_maior_ajustada) inputPermanencia.value = resultado.permanencia_maior;
          else recalcularPermanenciaMaior(competencia);
        }
        alert("Valores salvos.");
      } catch (e) {
        alert(e.message);
      }
      return;
    }

    // Um botao "Salvar Quantidades" por competencia, para o Resumo de Exames:
    // cada input e um exame (isn_exame), identificado pela mesma chave de
    // competencia do container "resumo-exames-<competencia>".
    const btnExames = ev.target.closest(".btn-salvar-quantidade-exames");
    if (btnExames) {
      const competencia = btnExames.dataset.competencia;
      const container = document.getElementById(`resumo-exames-${competencia}`);
      const quantidade_exames = {};
      container.querySelectorAll(".input-quantidade-exame").forEach((input) => {
        // data-chave: "isn" ou "isn@AAAA-MM" (mes, quebra por competencia).
        quantidade_exames[input.dataset.chave || input.dataset.isnExame] = input.value;
      });
      if (!Object.keys(quantidade_exames).length) {
        alert("Nenhum exame editável neste período.");
        return;
      }
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/quantidade-exames/${competencia}`, {
          method: "PUT",
          body: JSON.stringify({ quantidade_exames }),
        });
        alert("Quantidades salvas.");
      } catch (e) {
        alert(e.message);
      }
      return;
    }

    // Um botao "Salvar Quantidades" por competencia, para o Resumo de
    // Prescrição: cada input e uma palavra-chave (palavra_chave_id).
    const btnPrescricao = ev.target.closest(".btn-salvar-quantidade-prescricao");
    if (btnPrescricao) {
      const competencia = btnPrescricao.dataset.competencia;
      const container = document.getElementById(`resumo-prescricao-${competencia}`);
      const quantidade_prescricao = {};
      container.querySelectorAll(".input-quantidade-prescricao").forEach((input) => {
        quantidade_prescricao[input.dataset.chave || input.dataset.palavraChaveId] = input.value;
      });
      if (!Object.keys(quantidade_prescricao).length) {
        alert("Nenhuma palavra-chave encontrada neste período.");
        return;
      }
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/quantidade-prescricao/${competencia}`, {
          method: "PUT",
          body: JSON.stringify({ quantidade_prescricao }),
        });
        alert("Quantidades salvas.");
      } catch (e) {
        alert(e.message);
      }
      return;
    }

    // Resumo de Evolução: um botao "Salvar Quantidades" por competencia,
    // cada input e uma palavra-chave de evolucao (palavra_chave_id).
    const btnEvolucao = ev.target.closest(".btn-salvar-quantidade-evolucao");
    if (btnEvolucao) {
      const competencia = btnEvolucao.dataset.competencia;
      const container = document.getElementById(`resumo-evolucao-${competencia}`);
      const quantidade_evolucao = {};
      container.querySelectorAll(".input-quantidade-evolucao").forEach((input) => {
        quantidade_evolucao[input.dataset.chave || input.dataset.palavraChaveId] = input.value;
      });
      if (!Object.keys(quantidade_evolucao).length) {
        alert("Nenhuma palavra-chave encontrada neste período.");
        return;
      }
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/quantidade-evolucao/${competencia}`, {
          method: "PUT",
          body: JSON.stringify({ quantidade_evolucao }),
        });
        alert("Quantidades salvas.");
      } catch (e) {
        alert(e.message);
      }
      return;
    }

    // Um botao "Incluir ..." por competencia e por tipo (Procedimento
    // Cirurgico, Procedimento Clinico, Procedimentos): abre o mesmo modal,
    // marcando em qual competencia e secao o procedimento deve entrar.
    // Editar: o mesmo modal, preenchido com a linha; a secao (tipo) nao muda.
    const btnEditarProc = ev.target.closest(".btn-editar-procedimento");
    if (btnEditarProc) {
      const p = JSON.parse(btnEditarProc.dataset.procedimento || "{}");
      const tbody = btnEditarProc.closest(".tbody-procedimentos-competencia");
      const tipo = p.tipo || (tbody && tbody.dataset.tipo) || "geral";
      document.getElementById("form-incluir-procedimento").reset();
      document.getElementById("input-procedimento-id").value = p.id;
      document.getElementById("input-competencia-procedimento").value = tbody ? tbody.dataset.competencia : "";
      const campoTipo = document.getElementById("input-tipo-procedimento");
      if (campoTipo) campoTipo.value = tipo;
      const tituloModal = document.getElementById("titulo-modal-incluir-procedimento");
      if (tituloModal) tituloModal.textContent = `Editar ${ROTULO_PROCEDIMENTO_POR_TIPO[tipo] || "Procedimento"}`;
      const btnIncluirSecao = btnEditarProc.closest("details")?.querySelector(".btn-incluir-procedimento");
      document.getElementById("texto-competencia-procedimento").textContent =
        btnIncluirSecao ? btnIncluirSecao.dataset.competenciaRotulo : "-";
      document.getElementById("input-data-procedimento").value = p.data_iso || "";
      selecionarProcedimento(String(p.codigo || "").replace(/\D/g, ""), `${p.codigo} - ${p.descricao || ""}`);
      const inputProf = document.getElementById("profissional-procedimento");
      limparBuscaMedico(inputProf);
      if (p.isn_profissional) {
        inputProf.value = p.profissional || "";
        inputProf.dataset.isn = p.isn_profissional;
        mostrarCadastroMedico("procedimento", p.isn_profissional, { cns: p.profissional_cns, cbo: p.profissional_cbo });
      }
      prepararCamposCirurgico(tipo, p);
      document.getElementById("input-quantidade-procedimento").value = p.quantidade || 1;
      const salvar = document.getElementById("btn-salvar-procedimento");
      if (salvar) salvar.textContent = "Salvar";
      abrirModal("modal-incluir-procedimento");
      return;
    }

    const btnProcedimento = ev.target.closest(".btn-incluir-procedimento");
    if (btnProcedimento) {
      document.getElementById("form-incluir-procedimento").reset();
      const campoId = document.getElementById("input-procedimento-id");
      if (campoId) campoId.value = "";
      const salvar = document.getElementById("btn-salvar-procedimento");
      if (salvar) salvar.textContent = "Incluir";
      document.getElementById("input-procedimento-codigo").value = "";
      limparBuscaMedico(document.getElementById("profissional-procedimento"));
      document.getElementById("input-competencia-procedimento").value = btnProcedimento.dataset.competencia;
      const tipo = btnProcedimento.dataset.tipo || "geral";
      prepararCamposCirurgico(tipo, {});
      const campoTipo = document.getElementById("input-tipo-procedimento");
      if (campoTipo) campoTipo.value = tipo;
      const tituloModal = document.getElementById("titulo-modal-incluir-procedimento");
      if (tituloModal) {
        tituloModal.textContent = tipo === "geral" ? "Incluir Procedimento" : `Incluir ${btnProcedimento.dataset.tipoRotulo}`;
      }
      document.getElementById("texto-competencia-procedimento").textContent = btnProcedimento.dataset.competenciaRotulo;
      // Data: comeca no inicio da AIH (ou hoje, sem AIH); define em qual AIH o procedimento entra.
      document.getElementById("input-data-procedimento").value =
        btnProcedimento.dataset.dataPadrao || new Date().toLocaleDateString("sv-SE");
      document.getElementById("resultados-procedimento").innerHTML = "";
      procedimentoSelecionadoCodigo = null;
      abrirModal("modal-incluir-procedimento");
    }
  });

  // Busca na Tabela Unificada SIGTAP (banco de procedimentos), na
  // competencia do item: codigo (com ou sem pontos) ou nome sem acento.
  let timerBuscaProcedimento;
  document.getElementById("input-busca-procedimento").addEventListener("input", () => {
    procedimentoSelecionadoCodigo = null;
    document.getElementById("input-procedimento-codigo").value = "";
    clearTimeout(timerBuscaProcedimento);
    const valor = document.getElementById("input-busca-procedimento").value.trim();
    const resultados = document.getElementById("resultados-procedimento");
    if (!valor) {
      resultados.innerHTML = "";
      return;
    }
    timerBuscaProcedimento = setTimeout(async () => {
      // Competencia da SIGTAP = mes da data do procedimento (AAAAMM).
      const competencia = document.getElementById("input-data-procedimento").value.slice(0, 7).replace("-", "");
      const params = new URLSearchParams({ q: valor });
      if (competencia) params.set("competencia", competencia);
      try {
        const dados = await apiFetchMaisRecente("busca-procedimento-sigtap", `/api/sigtap/procedimentos?${params}`);
        if (!dados) return;
        if (!dados.itens.length) {
          resultados.innerHTML = `<div>Nenhum procedimento encontrado na tabela SIGTAP.</div>`;
          return;
        }
        resultados.innerHTML = dados.itens.map((p) => `
          <div class="item-resultado-procedimento" data-codigo="${esc(p.codigo)}"
               data-rotulo="${esc(`${p.codigo_formatado} - ${p.nome}`)}" tabindex="0"
               style="padding:6px 0; cursor:pointer; border-bottom:1px solid var(--cor-borda);">
            <strong>${esc(p.codigo_formatado)}</strong> · ${esc(p.nome)}
          </div>
        `).join("") + (dados.total > dados.itens.length
          ? `<div style="padding:6px 0;">Mostrando ${dados.itens.length} de ${dados.total}. Refine a busca.</div>` : "");
      } catch (e) {
        resultados.innerHTML = `<div>Erro ao buscar na SIGTAP: ${esc(e.message)}</div>`;
      }
    }, 300);
  });

  const resultadosProcedimento = document.getElementById("resultados-procedimento");
  const escolherProcedimento = (ev) => {
    const item = ev.target.closest(".item-resultado-procedimento");
    if (item && (ev.type === "click" || ev.key === "Enter")) {
      ev.preventDefault();
      selecionarProcedimento(item.dataset.codigo, item.dataset.rotulo);
    }
  };
  resultadosProcedimento.addEventListener("click", escolherProcedimento);
  resultadosProcedimento.addEventListener("keydown", escolherProcedimento);

  // Incluir: o servidor devolve o item ja formatado e a linha entra na
  // tabela da competencia, sem recarregar a pagina nem as competencias.
  document.getElementById("form-incluir-procedimento").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!procedimentoSelecionadoCodigo) {
      alert("Selecione um procedimento na lista de resultados.");
      return;
    }
    const tipo = (document.getElementById("input-tipo-procedimento") || {}).value || "geral";
    const isnProfissional = document.getElementById("profissional-procedimento").dataset.isn;
    if (!isnProfissional) {
      alert(`Selecione o ${tipo === "cirurgico" ? "cirurgião" : "profissional"} na lista de resultados.`);
      return;
    }
    // Anestesista (so cirurgico, opcional): digitado sem escolher nao vale.
    const inputAnest = document.getElementById("profissional-anestesista");
    if (tipo === "cirurgico" && inputAnest && inputAnest.value.trim() && !inputAnest.dataset.isn) {
      alert("Selecione o anestesista na lista de resultados (ou apague o campo).");
      inputAnest.focus();
      return;
    }
    const botao = ev.target.querySelector('button[type="submit"]');
    const competencia = document.getElementById("input-competencia-procedimento").value;
    if (botao) botao.disabled = true;
    const idEdicao = (document.getElementById("input-procedimento-id") || {}).value || "";
    try {
      const resposta = await apiFetch(idEdicao
        ? `/api/prontuarios/${PRONTUARIO_ID}/procedimentos/${Number(idEdicao)}`
        : `/api/prontuarios/${PRONTUARIO_ID}/procedimentos`, {
        method: idEdicao ? "PUT" : "POST",
        body: JSON.stringify({
          codigo: procedimentoSelecionadoCodigo,
          isn_profissional: isnProfissional,
          quantidade: document.getElementById("input-quantidade-procedimento").value || 1,
          data: document.getElementById("input-data-procedimento").value,
          tipo,
          isn_anestesista: tipo === "cirurgico" && inputAnest ? (inputAnest.dataset.isn || null) : null,
          // CBO da linha escolhida na busca (o profissional pode ter varios).
          profissional_cbo: (document.getElementById("cbo-procedimento") || {}).value || null,
          anestesista_cbo: tipo === "cirurgico" && inputAnest && inputAnest.dataset.isn
            ? ((document.getElementById("cbo-anestesista") || {}).value || null) : null,
        }),
      });
      if (idEdicao) {
        // Tira a linha antiga (a nova data pode cair em outra AIH).
        const antiga = document.querySelector(`tr[data-procedimento-id="${Number(idEdicao)}"]`);
        const tbodyAntigo = antiga && antiga.closest(".tbody-procedimentos-competencia");
        if (antiga) antiga.remove();
        if (tbodyAntigo) atualizarContadorProcedimentos(tbodyAntigo);
      }
      inserirLinhaProcedimento(resposta.procedimento, competencia, tipo);
      fecharModal("modal-incluir-procedimento");
      procedimentoSelecionadoCodigo = null;
    } catch (e) {
      alert(e.message);
    } finally {
      if (botao) botao.disabled = false;
    }
  });

  // Excluir: tira a linha da competencia, sem recarregar.
  document.addEventListener("click", async (ev) => {
    const botao = ev.target.closest(".btn-excluir-procedimento");
    if (!botao) return;
    if (!confirm("Excluir este procedimento do prontuário?")) return;
    botao.disabled = true;
    try {
      await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/procedimentos/${botao.dataset.itemId}`, { method: "DELETE" });
      const tbody = botao.closest(".tbody-procedimentos-competencia");
      botao.closest("tr").remove();
      if (tbody) atualizarContadorProcedimentos(tbody);
    } catch (e) {
      botao.disabled = false;
      alert(e.message);
    }
  });
});

/**
 * Botao "Inserir Exame" do Resumo de Exames (um por competencia): abre um
 * modal com os exames marcados na aba Exames de Cadastros, filtrados no
 * navegador a cada tecla (nome, codigo ou classificacao, sem acento), menos
 * os que ja estao no resumo daquela competencia.
 */
const INSERIR_EXAME = { lista: null, competencia: null, selecionado: null };

function normalizarBuscaExame(texto) {
  return String(texto || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

function renderizarResultadosExameResumo() {
  const resultados = document.getElementById("resultados-exame-resumo");
  if (!INSERIR_EXAME.lista) {
    resultados.innerHTML = "<div>Carregando exames...</div>";
    return;
  }
  const container = document.getElementById(`resumo-exames-${INSERIR_EXAME.competencia}`);
  const jaNoResumo = new Set(
    [...(container ? container.querySelectorAll(".input-quantidade-exame") : [])].map((i) => i.dataset.isnExame));
  const termos = normalizarBuscaExame(document.getElementById("input-busca-exame-resumo").value)
    .split(/\s+/).filter(Boolean);
  const disponiveis = INSERIR_EXAME.lista.filter((ex) => !jaNoResumo.has(String(ex.isn_exame)));
  const filtrados = disponiveis.filter((ex) => termos.every((t) => ex._busca.includes(t)));
  if (!INSERIR_EXAME.lista.length) {
    resultados.innerHTML = "<div>Nenhum exame marcado em Cadastros > Exames.</div>";
    return;
  }
  if (!filtrados.length) {
    resultados.innerHTML = `<div>${disponiveis.length ? "Nenhum exame encontrado." : "Todos os exames marcados já estão neste resumo."}</div>`;
    return;
  }
  resultados.innerHTML = filtrados.slice(0, 100).map((ex) => `
    <div class="item-resultado-exame-resumo${INSERIR_EXAME.selecionado === ex.isn_exame ? " selecionado" : ""}"
         data-isn-exame="${esc(ex.isn_exame)}"
         style="padding:6px 0; cursor:pointer; border-bottom:1px solid var(--cor-borda);">
      <strong>${esc(ex.isn_exame)}</strong> · ${esc(ex.dsc_exame || "Sem nome")}
      <span class="texto-suave"> · ${esc(ex.classificacao || "Sem classificação")}</span>
    </div>`).join("")
    + (filtrados.length > 100 ? `<div>Mais ${filtrados.length - 100} exame(s): refine a busca.</div>` : "");
}

function configurarInserirExameResumo() {
  const form = document.getElementById("form-inserir-exame-resumo");
  if (!form) return;
  const inputBusca = document.getElementById("input-busca-exame-resumo");

  document.addEventListener("click", async (ev) => {
    const btnInserir = ev.target.closest(".btn-inserir-exame-resumo");
    if (btnInserir) {
      form.reset();
      INSERIR_EXAME.competencia = btnInserir.dataset.competencia;
      INSERIR_EXAME.selecionado = null;
      document.getElementById("input-competencia-exame-resumo").value = INSERIR_EXAME.competencia;
      document.getElementById("texto-competencia-exame-resumo").textContent = btnInserir.dataset.competenciaRotulo;
      abrirModal("modal-inserir-exame-resumo");
      renderizarResultadosExameResumo();
      if (!INSERIR_EXAME.lista) {
        try {
          const lista = await apiFetch("/api/exames/marcados");
          INSERIR_EXAME.lista = lista.map((ex) => ({
            ...ex, _busca: normalizarBuscaExame(`${ex.isn_exame} ${ex.dsc_exame} ${ex.classificacao || ""}`),
          }));
          renderizarResultadosExameResumo();
        } catch (e) {
          document.getElementById("resultados-exame-resumo").innerHTML =
            `<div>Erro ao carregar exames: ${esc(e.message)}</div>`;
        }
      }
      inputBusca.focus();
      return;
    }

    const item = ev.target.closest(".item-resultado-exame-resumo");
    if (item) {
      INSERIR_EXAME.selecionado = Number(item.dataset.isnExame);
      const ex = INSERIR_EXAME.lista.find((e) => e.isn_exame === INSERIR_EXAME.selecionado);
      inputBusca.value = ex ? `${ex.isn_exame} - ${ex.dsc_exame}` : "";
      document.getElementById("resultados-exame-resumo").innerHTML = "";
      return;
    }

    const btnRemover = ev.target.closest(".btn-remover-exame-inserido");
    if (btnRemover) {
      if (!confirm("Remover este exame inserido do Resumo de Exames?")) return;
      try {
        await apiFetch(
          `/api/prontuarios/${PRONTUARIO_ID}/exames-inseridos/${btnRemover.dataset.competencia}/${btnRemover.dataset.isnExame}`,
          { method: "DELETE" });
        window.location.reload();
      } catch (e) {
        alert(e.message);
      }
    }
  });

  inputBusca.addEventListener("input", () => {
    INSERIR_EXAME.selecionado = null;
    renderizarResultadosExameResumo();
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (!INSERIR_EXAME.selecionado) {
      alert("Selecione um exame na lista de resultados.");
      return;
    }
    try {
      await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/exames-inseridos/${INSERIR_EXAME.competencia}`, {
        method: "POST",
        body: JSON.stringify({
          isn_exame: INSERIR_EXAME.selecionado,
          quantidade: document.getElementById("input-quantidade-exame-resumo").value || 1,
        }),
      });
      // O resumo e renderizado no servidor: recarrega para o exame aparecer.
      window.location.reload();
    } catch (e) {
      alert(e.message);
    }
  });
}

/**
 * Botao "Incluir" do Resumo de Prescricao (um por AIH): so palavras-chave
 * cadastradas e ativas (Cadastros > Prescricoes). Palavra-chave com quebra
 * por competencia pede o mes (competencias do periodo da AIH, data-meses).
 */
const INCLUIR_PRESCRICAO = { lista: null, competencia: null, meses: [] };

const rotuloMesBr = (mes) => (mes ? mes.split("-").reverse().join("/") : "-");

function atualizarCampoMesPrescricao() {
  const select = document.getElementById("select-palavra-prescricao-resumo");
  const pc = (INCLUIR_PRESCRICAO.lista || []).find((p) => String(p.id) === select.value);
  const campo = document.getElementById("campo-mes-prescricao-resumo");
  const comQuebra = !!(pc && pc.quebra_competencia);
  campo.hidden = !comQuebra;
  document.getElementById("select-mes-prescricao-resumo").required = comQuebra;
}

function preencherPalavrasPrescricao() {
  const select = document.getElementById("select-palavra-prescricao-resumo");
  const lista = INCLUIR_PRESCRICAO.lista || [];
  select.innerHTML = `<option value="">${lista.length ? "Selecione" : "Nenhuma palavra-chave cadastrada"}</option>`
    + lista.map((p) => `<option value="${esc(p.id)}">${esc(p.palavra)}${p.codigo ? ` (${esc(p.codigo)})` : ""}`
      + `${p.quebra_competencia ? " · quebra por competência" : ""}</option>`).join("");
  atualizarCampoMesPrescricao();
}

function configurarIncluirPrescricaoResumo() {
  const form = document.getElementById("form-incluir-prescricao-resumo");
  if (!form) return;

  document.addEventListener("click", async (ev) => {
    const btn = ev.target.closest(".btn-incluir-prescricao-resumo");
    if (btn) {
      form.reset();
      INCLUIR_PRESCRICAO.competencia = btn.dataset.competencia;
      try {
        INCLUIR_PRESCRICAO.meses = JSON.parse(btn.dataset.meses || "[]");
      } catch (e) {
        INCLUIR_PRESCRICAO.meses = [];
      }
      document.getElementById("texto-competencia-prescricao-resumo").textContent = btn.dataset.competenciaRotulo;
      document.getElementById("select-mes-prescricao-resumo").innerHTML = INCLUIR_PRESCRICAO.meses
        .map((m) => `<option value="${esc(m)}">${esc(rotuloMesBr(m))}</option>`).join("");
      abrirModal("modal-incluir-prescricao-resumo");
      if (!INCLUIR_PRESCRICAO.lista) {
        try {
          INCLUIR_PRESCRICAO.lista = await apiFetch("/api/palavras-chave-prescricao/ativas");
        } catch (e) {
          INCLUIR_PRESCRICAO.lista = null;
          document.getElementById("select-palavra-prescricao-resumo").innerHTML =
            `<option value="">Erro ao carregar: ${esc(e.message)}</option>`;
          return;
        }
      }
      preencherPalavrasPrescricao();
      return;
    }

    const remover = ev.target.closest(".btn-remover-prescricao-inserida");
    if (remover) {
      if (!confirm("Remover esta palavra-chave incluída do Resumo de Prescrição?")) return;
      const mes = remover.dataset.mes ? `?mes=${encodeURIComponent(remover.dataset.mes)}` : "";
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/prescricao-inseridas/${remover.dataset.competencia}`
          + `/${remover.dataset.palavraChaveId}${mes}`, { method: "DELETE" });
        window.location.reload();
      } catch (e) {
        alert(e.message);
      }
    }
  });

  document.getElementById("select-palavra-prescricao-resumo").addEventListener("change", atualizarCampoMesPrescricao);

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const palavra = document.getElementById("select-palavra-prescricao-resumo").value;
    if (!palavra) {
      alert("Selecione uma palavra-chave cadastrada.");
      return;
    }
    const corpo = {
      palavra_chave_id: palavra,
      quantidade: document.getElementById("input-quantidade-prescricao-resumo").value || 1,
    };
    if (!document.getElementById("campo-mes-prescricao-resumo").hidden) {
      corpo.mes = document.getElementById("select-mes-prescricao-resumo").value;
    }
    try {
      await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/prescricao-inseridas/${INCLUIR_PRESCRICAO.competencia}`, {
        method: "POST",
        body: JSON.stringify(corpo),
      });
      // O resumo e renderizado no servidor: recarrega para a linha aparecer.
      window.location.reload();
    } catch (e) {
      alert(e.message);
    }
  });
}

function selecionarProcedimento(codigo, rotulo) {
  procedimentoSelecionadoCodigo = codigo;
  document.getElementById("input-procedimento-codigo").value = codigo;
  document.getElementById("input-busca-procedimento").value = rotulo;
  document.getElementById("resultados-procedimento").innerHTML = "";
}

/** tbody da tabela de procedimentos de um bloco da analise (AIH: "AIH<id>",
 * "INTERNACAO" ou "FORA") e de um tipo (cirurgico, clinico ou geral). */
function tbodyProcedimentos(competencia, tipo = "geral") {
  return [...document.querySelectorAll(".tbody-procedimentos-competencia")]
    .find((tb) => tb.dataset.competencia === competencia && (tb.dataset.tipo || "geral") === tipo) || null;
}

/** Procedimento Cirurgico: o profissional vira "Cirurgiao" e aparece o
 * anestesista (opcional, com CNS e CBO); nas outras secoes, escondido e vazio.
 * p: o procedimento em edicao ({} ao incluir). */
function prepararCamposCirurgico(tipo, p) {
  const cirurgico = tipo === "cirurgico";
  const label = document.getElementById("label-profissional-procedimento");
  if (label) label.textContent = cirurgico ? "Cirurgião *" : "Profissional *";
  const inputProf = document.getElementById("profissional-procedimento");
  if (inputProf) inputProf.placeholder = `Busque ${cirurgico ? "o cirurgião " : ""}por nome, CRM, CBO ou CNS`;
  document.querySelectorAll(".campo-anestesista").forEach((el) => { el.hidden = !cirurgico; });
  const inputAnest = document.getElementById("profissional-anestesista");
  if (!inputAnest) return;
  limparBuscaMedico(inputAnest);
  if (cirurgico && p.isn_anestesista) {
    inputAnest.value = p.anestesista || "";
    inputAnest.dataset.isn = p.isn_anestesista;
    mostrarCadastroMedico("anestesista", p.isn_anestesista, { cns: p.anestesista_cns, cbo: p.anestesista_cbo });
  }
}

const ROTULO_PROCEDIMENTO_POR_TIPO = {
  cirurgico: "Procedimento Cirúrgico",
  clinico: "Procedimento Clínico",
  geral: "Procedimento",
};

/** Dados que o botao Editar leva para preencher o modal (os mesmos do template). */
function dadosEdicaoProcedimento(p) {
  return {
    id: p.id, data_iso: p.data_iso || "", codigo: p.codigo, descricao: p.descricao, quantidade: p.quantidade,
    tipo: p.tipo, isn_profissional: p.isn_profissional, profissional: p.profissional,
    profissional_cns: p.profissional_cns, profissional_cbo: p.profissional_cbo,
    isn_anestesista: p.isn_anestesista, anestesista: p.anestesista,
    anestesista_cns: p.anestesista_cns, anestesista_cbo: p.anestesista_cbo,
  };
}

const VAZIO_PROCEDIMENTO_POR_TIPO = {
  cirurgico: "Nenhum procedimento cirúrgico incluído neste período.",
  clinico: "Nenhum procedimento clínico incluído neste período.",
  geral: "Nenhum procedimento incluído neste período.",
};

/** Atualiza o "N procedimento(s)" da secao (competencia + tipo) e a linha de vazio. */
function atualizarContadorProcedimentos(tbody) {
  const tipo = tbody.dataset.tipo || "geral";
  const total = tbody.querySelectorAll("tr[data-procedimento-id]").length;
  const contador = [...document.querySelectorAll(".contador-procedimentos")]
    .find((el) => el.dataset.competencia === tbody.dataset.competencia && (el.dataset.tipo || "geral") === tipo);
  if (contador) contador.textContent = total;
  const vazio = tbody.querySelector(".linha-sem-procedimento");
  if (total && vazio) vazio.remove();
  if (!total && !vazio) {
    tbody.insertAdjacentHTML("beforeend",
      `<tr class="linha-sem-procedimento"><td colspan="${tipo === "cirurgico" ? 11 : 8}" class="vazio-estado">${esc(VAZIO_PROCEDIMENTO_POR_TIPO[tipo] || VAZIO_PROCEDIMENTO_POR_TIPO.geral)}</td></tr>`);
  }
}

/** Coloca o procedimento incluido no topo da tabela da AIH em que ele entra
 * pela data (p.bloco, calculado no servidor), no mesmo formato do servidor.
 * Se essa AIH nao estiver na tela (ex.: data fora de todas as AIH e ainda
 * sem o bloco "Fora do período"), recarrega a pagina. */
function inserirLinhaProcedimento(p, competencia, tipo) {
  const tbody = tbodyProcedimentos(p.bloco || competencia, p.tipo || tipo || "geral");
  if (!tbody) {
    window.location.reload();
    return;
  }
  const podeEditar = tbody.dataset.podeEditar === "sim";
  tbody.insertAdjacentHTML("afterbegin", `
    <tr data-procedimento-id="${esc(p.id)}">
      <td>${esc(p.data_br || "-")}</td>
      <td><strong>${esc(p.codigo)}</strong></td>
      <td>${esc(p.descricao)}</td>
      <td>${esc(p.quantidade)}</td>
      <td>${esc(p.profissional)}</td>
      <td>${esc(p.profissional_cns || "-")}</td>
      <td>${esc(p.profissional_cbo || "-")}</td>
      ${(tbody.dataset.tipo || "geral") === "cirurgico" ? `
      <td>${esc(p.anestesista || "-")}</td>
      <td>${esc(p.anestesista_cns || "-")}</td>
      <td>${esc(p.anestesista_cbo || "-")}</td>` : ""}
      <td class="acoes-linha">${podeEditar
        ? `<button type="button" class="acao-edicao btn btn-outline btn-sm btn-editar-procedimento"
                   data-procedimento="${esc(JSON.stringify(dadosEdicaoProcedimento(p)))}">Editar</button>
           <button type="button" class="acao-edicao btn btn-perigo btn-sm btn-excluir-procedimento" data-item-id="${esc(p.id)}">Excluir</button>`
        : "-"}</td>
    </tr>`);
  atualizarContadorProcedimentos(tbody);
  const secao = tbody.closest("details");
  if (secao) secao.open = true;
}

function acoesPendencia(p) {
  if (p.status === "aberta" || p.status === "em_analise") {
    return `<button class="acao-edicao btn btn-primario btn-sm" onclick="resolverPendencia(${esc(p.id)})">Resolver</button>`;
  }
  if (p.status === "resolvida") {
    const info = `<div class="texto-suave" style="margin-bottom:6px;">
      ${esc(p.usuario_resolucao_nome || "-")} · ${esc(formatarData(p.data_resolucao))}
    </div>`;
    return `${info}
      <button class="acao-edicao btn btn-primario btn-sm" onclick="confirmarPendencia(${esc(p.id)})">Confirmar</button>
      <button class="acao-edicao btn btn-perigo btn-sm" onclick="devolverPendencia(${esc(p.id)})">Devolver</button>`;
  }
  // confirmada
  return `<span class="texto-suave">${esc(p.usuario_resolucao_nome || "-")} · ${esc(formatarData(p.data_resolucao))}</span>`;
}

async function carregarPendencias() {
  const tbody = document.getElementById("tbody-pendencias-analise");
  try {
    const lista = await apiFetch(`/api/pendencias?prontuario_id=${PRONTUARIO_ID}`);
    pendenciasAbertasCount = lista.filter(p => p.status !== "confirmada").length;
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Nenhuma pendência registrada para este prontuário.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td>${esc(p.tipo_descricao || "-")}</td>
        <td>${esc(p.unidade_nome || "-")}</td>
        <td>${esc(p.profissional || "-")}</td>
        <td>${esc(formatarDataSimples(p.data_ocorrencia))}</td>
        <td>${badgeCriticidade(p.criticidade)}</td>
        <td style="max-width:320px;">${esc(p.descricao)}</td>
        <td>${badgeStatusPendencia(p.status)}</td>
        <td>${esc(formatarData(p.data_abertura))}</td>
        <td>${formatarTimerHorasUteis(p.horas_uteis_desde_abertura)}</td>
        <td class="acoes-linha">${acoesPendencia(p)}</td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="10" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

async function resolverPendencia(id) {
  if (!confirm("Confirmar resolução desta pendência?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/resolver`, { method: "POST" });
    carregarPendencias();
  } catch (e) {
    alert(e.message);
  }
}

async function confirmarPendencia(id) {
  if (!confirm("Confirmar e finalizar esta pendência?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/confirmar`, { method: "POST" });
    carregarPendencias();
  } catch (e) {
    alert(e.message);
  }
}

async function devolverPendencia(id) {
  if (!confirm("Devolver esta pendência para a Unidade resolver novamente?")) return;
  try {
    await apiFetch(`/api/pendencias/${id}/devolver`, { method: "POST" });
    carregarPendencias();
  } catch (e) {
    alert(e.message);
  }
}

async function carregarHistorico() {
  const container = document.getElementById("conteudo-historico");
  try {
    const historico = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/historico`);
    if (!historico.length) {
      container.innerHTML = '<p class="vazio-estado">Sem movimentações registradas.</p>';
      return;
    }
    container.innerHTML = historico.map(h => `
      <div style="padding:10px 0; border-bottom:1px solid var(--cor-borda);">
        <strong>${badgeStatus(h.origem)} → ${badgeStatus(h.destino)}</strong>
        <div class="texto-suave" style="margin-top:4px;">${esc(formatarData(h.data_movimentacao))} · ${esc(h.usuario_nome || "Sistema")}</div>
        ${h.observacao ? `<div style="margin-top:4px;">${esc(h.observacao)}</div>` : ""}
      </div>
    `).join("");
  } catch (e) {
    container.innerHTML = `<p class="vazio-estado">Erro: ${esc(e.message)}</p>`;
  }
}

/** Filtro em tempo real do Histórico de Exames: digitar esconde as linhas
 * da tabela (de uma competencia) cujo texto nao contem o termo digitado. */
function configurarFiltroHistoricoExames() {
  // Delegado no document: as competencias chegam depois (tela carregada
  // por partes).
  document.addEventListener("input", (ev) => {
    const input = ev.target.closest && ev.target.closest(".input-filtro-historico-exames");
    if (!input) return;
    const competencia = input.dataset.competencia;
    const tbody = document.getElementById(`tbody-historico-exames-${competencia}`);
    const vazio = document.querySelector(
      `.vazio-estado-filtro-historico-exames[data-competencia="${competencia}"]`
    );
    if (!tbody) return;
    const termo = input.value.trim().toLowerCase();
    let visiveis = 0;
    Array.from(tbody.querySelectorAll("tr")).forEach((linha) => {
      const corresponde = !termo || linha.textContent.toLowerCase().includes(termo);
      linha.style.display = corresponde ? "" : "none";
      if (corresponde) visiveis += 1;
    });
    if (vazio) vazio.style.display = visiveis === 0 ? "" : "none";
  });
}

/** AIHs do prontuario (varias, cada uma com numero e periodo): incluir,
 * editar e excluir pelo modal. A analise e separada por AIH, entao depois de
 * gravar a pagina e recarregada. Eventos delegados: a secao chega depois
 * (tela carregada por partes). */
function configurarAih() {
  const form = () => document.getElementById("form-aih");
  const CAMPOS_PROC_AIH = ["solicitado", "realizado"];
  // Procedimentos ja lancados no prontuario: sugeridos primeiro na busca
  // dos procedimentos da AIH (lidos de novo a cada abertura do modal).
  let procedimentosLancados = null;
  const abrir = (titulo, valores, procs = {}) => {
    const f = form();
    f.reset();
    Object.entries(valores).forEach(([nome, valor]) => { f.querySelector(`[name="${nome}"]`).value = valor || ""; });
    CAMPOS_PROC_AIH.forEach((campo) => {
      // Hidden nao volta com reset(): define sempre. (Sem os campos - pagina
      // antiga ainda em memoria no servidor -, o modal abre do jeito antigo.)
      const p = procs[campo] || {};
      const oculto = document.getElementById(`aih-proc-${campo}`);
      const busca = document.getElementById(`aih-proc-${campo}-busca`);
      const resultados = document.getElementById(`aih-proc-${campo}-resultados`);
      if (oculto) oculto.value = p.codigo || "";
      if (busca) busca.value = p.rotulo || "";
      if (resultados) resultados.innerHTML = "";
    });
    // Itens de Cadastros > AIH: o ja gravado na AIH pode estar desativado
    // (fora da lista); entao entra como opcao para nao se perder ao salvar.
    f.querySelectorAll(".select-cadastro-aih").forEach((select) => {
      select.querySelectorAll("option[data-inativo]").forEach((o) => o.remove());
      const item = (procs.itens || {})[select.name] || {};
      if (item.id && ![...select.options].some((o) => o.value === String(item.id))) {
        const opcao = new Option(`${item.rotulo || item.id} (desativado)`, item.id);
        opcao.dataset.inativo = "1";
        select.add(opcao);
      }
      select.value = item.id || "";
    });
    // CID principal: vazio = o da internacao (mostrado como padrao).
    const cid = procs.cid || {};
    const cidOculto = document.getElementById("aih-cid");
    const cidBusca = document.getElementById("aih-cid-busca");
    if (cidOculto && cidBusca) {
      const daInternacao = (document.getElementById("tabela-aihs") || { dataset: {} }).dataset.cidInternacao || "";
      cidOculto.value = cid.id || "";
      cidBusca.value = cid.id ? (cid.rotulo || "") : "";
      cidBusca.placeholder = daInternacao || "Código ou descrição do CID10";
      document.getElementById("aih-cid-padrao").textContent = daInternacao
        ? `Vazio = CID principal da internação (${daInternacao}).` : "Vazio = sem CID principal na internação.";
      document.getElementById("aih-cid-resultados").innerHTML = "";
    }
    procedimentosLancados = null;
    document.getElementById("titulo-modal-aih").textContent = titulo;
    abrirModal("modal-aih");
  };
  const carregarLancados = async () => {
    if (procedimentosLancados) return procedimentosLancados;
    try {
      const lista = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/procedimentos`);
      const porCodigo = new Map();
      (lista || []).forEach((p) => {
        const codigo = String(p.codigo || "").replace(/\D/g, "");
        if (codigo.length === 10 && !porCodigo.has(codigo)) {
          porCodigo.set(codigo, { codigo, rotulo: `${p.codigo} - ${p.descricao || ""}` });
        }
      });
      procedimentosLancados = [...porCodigo.values()];
    } catch (e) {
      procedimentosLancados = [];
    }
    return procedimentosLancados;
  };
  const semAcento = (s) => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const itemProcAih = (p) => `
    <div class="item-resultado-proc-aih" data-codigo="${esc(p.codigo)}" data-rotulo="${esc(p.rotulo)}" tabindex="0"
         style="padding:6px 0; cursor:pointer; border-bottom:1px solid var(--cor-borda);">${esc(p.rotulo)}</div>`;
  const timersProcAih = {};
  const buscarProcAih = (busca) => {
    const campo = busca.dataset.alvo;
    const resultados = document.getElementById(`${campo}-resultados`);
    clearTimeout(timersProcAih[campo]);
    timersProcAih[campo] = setTimeout(async () => {
      const termo = busca.value.trim();
      const termoDigitos = termo.replace(/\D/g, "");
      const lancados = (await carregarLancados()).filter((p) => !termo
        || (termoDigitos && p.codigo.includes(termoDigitos)) || semAcento(p.rotulo).includes(semAcento(termo)));
      let html = lancados.length
        ? `<div class="texto-suave" style="padding:4px 0;"><strong>Lançados no prontuário</strong></div>${lancados.map(itemProcAih).join("")}`
        : "";
      if (termo) {
        // SIGTAP na competencia da internacao da AIH (AAAAMM).
        const params = new URLSearchParams({ q: termo });
        const competencia = document.getElementById("aih-data-internacao").value.slice(0, 7).replace("-", "");
        if (competencia) params.set("competencia", competencia);
        try {
          const dados = await apiFetchMaisRecente(`busca-sigtap-${campo}`, `/api/sigtap/procedimentos?${params}`);
          if (!dados) return;
          html += `<div class="texto-suave" style="padding:4px 0;"><strong>Tabela SIGTAP</strong></div>`;
          html += dados.itens.length
            ? dados.itens.map((p) => itemProcAih({ codigo: p.codigo, rotulo: `${p.codigo_formatado} - ${p.nome}` })).join("")
              + (dados.total > dados.itens.length
                ? `<div style="padding:6px 0;">Mostrando ${dados.itens.length} de ${dados.total}. Refine a busca.</div>` : "")
            : `<div>Nenhum procedimento encontrado na tabela SIGTAP.</div>`;
        } catch (e) {
          html += `<div>Erro ao buscar na SIGTAP: ${esc(e.message)}</div>`;
        }
      }
      if (busca.value.trim() !== termo) return; // digitou de novo enquanto buscava
      resultados.innerHTML = html;
    }, 300);
  };
  document.addEventListener("input", (ev) => {
    if (!ev.target.classList || !ev.target.classList.contains("busca-proc-aih")) return;
    document.getElementById(ev.target.dataset.alvo).value = "";
    buscarProcAih(ev.target);
  });
  document.addEventListener("focusin", (ev) => {
    // Ao entrar no campo vazio, mostra os procedimentos ja lancados.
    if (ev.target.classList && ev.target.classList.contains("busca-proc-aih") && !ev.target.value.trim()) {
      buscarProcAih(ev.target);
    }
  });
  const escolherProcAih = (ev) => {
    const item = ev.target.closest && ev.target.closest(".item-resultado-proc-aih");
    if (!item || !(ev.type === "click" || ev.key === "Enter")) return;
    ev.preventDefault();
    const caixa = item.closest(".campo-proc-aih");
    caixa.querySelector('input[type="hidden"]').value = item.dataset.codigo;
    caixa.querySelector(".busca-proc-aih").value = item.dataset.rotulo;
    caixa.querySelector(".resultados-proc-aih").innerHTML = "";
  };
  document.addEventListener("keydown", escolherProcAih);
  document.addEventListener("input", (ev) => {
    if (ev.target.id === "aih-numero") ev.target.value = ev.target.value.replace(/\D/g, "");
  });
  // CID principal: so os CIDs permitidos pelo procedimento da AIH no modal
  // (realizado; sem ele, o solicitado), na competencia da internacao da AIH
  // (/api/cid10/permitidos). Sem essa lista (sem procedimento, procedimento
  // sem CID na SIGTAP ou SIGTAP fora), busca em todo o CID10 (/api/cid10/buscar).
  const itemCidAih = (c) => `
    <div class="item-resultado-cid-aih" data-isn="${esc(c.isn_cid10)}" data-rotulo="${esc(`${c.cod_cid10} - ${c.dsc_cid10 || ""}`)}"
         tabindex="0" style="padding:6px 0; cursor:pointer; border-bottom:1px solid var(--cor-borda);">
      <strong>${esc(c.cod_cid10)}</strong> - ${esc(c.dsc_cid10 || "")}
    </div>`;
  const procedimentoDaAih = () => {
    for (const campo of ["realizado", "solicitado"]) {
      const codigo = (document.getElementById(`aih-proc-${campo}`) || {}).value;
      if (codigo) {
        return { codigo, rotulo: (document.getElementById(`aih-proc-${campo}-busca`) || {}).value || codigo };
      }
    }
    return null;
  };
  const AVISO_SEM_LISTA = {
    sem_procedimento: "AIH sem procedimento: busca em todos os CIDs.",
    sem_lista: "Procedimento sem lista de CIDs na SIGTAP: busca em todos os CIDs.",
    sigtap_indisponivel: "SIGTAP indisponível: busca em todos os CIDs.",
  };
  let timerCidAih;
  const buscarCidAih = (busca) => {
    const resultados = document.getElementById("aih-cid-resultados");
    clearTimeout(timerCidAih);
    timerCidAih = setTimeout(async () => {
      const termo = busca.value.trim();
      const proc = procedimentoDaAih();
      const atual = () => busca.value.trim() === termo;
      try {
        let motivo = "sem_procedimento";
        if (proc) {
          const params = new URLSearchParams({ procedimento: proc.codigo, q: termo });
          const competencia = (document.getElementById("aih-data-internacao").value || "").slice(0, 7).replace("-", "");
          if (competencia) params.set("competencia", competencia);
          const dados = await apiFetchMaisRecente("busca-cid-aih", `/api/cid10/permitidos?${params}`);
          if (!dados || !atual()) return;
          if (dados.restrito) {
            resultados.innerHTML = `<div class="texto-suave" style="padding:4px 0;"><strong>CIDs permitidos pelo procedimento ${esc(proc.rotulo)}</strong></div>`
              + (dados.itens.length ? dados.itens.map(itemCidAih).join("") : "<div>Nenhum CID permitido encontrado.</div>")
              + (dados.mais ? `<div style="padding:6px 0;">Mostrando ${dados.itens.length}. Digite para refinar.</div>` : "");
            return;
          }
          motivo = dados.motivo || "sem_lista";
        }
        if (termo.length < 2) {
          resultados.innerHTML = `<div class="texto-suave" style="padding:4px 0;">${esc(AVISO_SEM_LISTA[motivo] || "")}</div>`;
          return;
        }
        const lista = await apiFetchMaisRecente("busca-cid-aih", `/api/cid10/buscar?q=${encodeURIComponent(termo)}`);
        if (!lista || !atual()) return;
        resultados.innerHTML = `<div class="texto-suave" style="padding:4px 0;">${esc(AVISO_SEM_LISTA[motivo] || "")}</div>`
          + (lista.length ? lista.map(itemCidAih).join("") : "<div>Nenhum CID10 encontrado.</div>");
      } catch (e) {
        resultados.innerHTML = `<div>Erro: ${esc(e.message)}</div>`;
      }
    }, 300);
  };
  document.addEventListener("input", (ev) => {
    if (ev.target.id !== "aih-cid-busca") return;
    document.getElementById("aih-cid").value = "";
    buscarCidAih(ev.target);
  });
  document.addEventListener("focusin", (ev) => {
    // Ao entrar no campo vazio, ja mostra a lista dos CIDs permitidos.
    if (ev.target.id === "aih-cid-busca" && !ev.target.value.trim()) buscarCidAih(ev.target);
  });
  const escolherCidAih = (ev) => {
    const item = ev.target.closest && ev.target.closest(".item-resultado-cid-aih");
    if (!item || !(ev.type === "click" || ev.key === "Enter")) return false;
    ev.preventDefault();
    document.getElementById("aih-cid").value = item.dataset.isn;
    document.getElementById("aih-cid-busca").value = item.dataset.rotulo;
    document.getElementById("aih-cid-resultados").innerHTML = "";
    return true;
  };
  document.addEventListener("keydown", escolherCidAih);
  document.addEventListener("click", async (ev) => {
    if (ev.target.closest(".item-resultado-proc-aih")) {
      escolherProcAih(ev);
      return;
    }
    if (escolherCidAih(ev)) return;
    const incluir = ev.target.closest(".btn-incluir-aih");
    if (incluir) {
      // Primeira AIH: sugere as datas do prontuario.
      const temAih = document.querySelector("#tabela-aihs tr[data-aih-id]");
      abrir("Incluir AIH", temAih ? { id: "" } : {
        id: "", data_internacao: incluir.dataset.internacao, data_alta: incluir.dataset.alta,
      });
      return;
    }
    const editar = ev.target.closest(".btn-editar-aih");
    if (editar) {
      abrir("Editar AIH", {
        id: editar.dataset.id, numero: editar.dataset.numero,
        data_internacao: editar.dataset.internacao, data_alta: editar.dataset.alta,
      }, {
        solicitado: { codigo: editar.dataset.solicitado, rotulo: editar.dataset.solicitadoRotulo },
        realizado: { codigo: editar.dataset.realizado, rotulo: editar.dataset.realizadoRotulo },
        cid: { id: editar.dataset.cid, rotulo: editar.dataset.cidRotulo },
        itens: {
          especialidade_id: { id: editar.dataset.especialidade, rotulo: editar.dataset.especialidadeRotulo },
          carater_atendimento_id: { id: editar.dataset.caraterAtendimento, rotulo: editar.dataset.caraterAtendimentoRotulo },
          motivo_saida_id: { id: editar.dataset.motivoSaida, rotulo: editar.dataset.motivoSaidaRotulo },
        },
      });
      return;
    }
    const excluir = ev.target.closest(".btn-excluir-aih");
    if (excluir) {
      if (!confirm(`Excluir a AIH ${excluir.dataset.numero}? Os ajustes salvos na análise para ela serão apagados.`)) return;
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/aihs/${excluir.dataset.id}`, { method: "DELETE" });
        window.location.reload();
      } catch (e) {
        alert(e.message);
      }
    }
  });
  document.addEventListener("submit", async (ev) => {
    // getAttribute: o form tem um campo name="id", e form.id devolveria esse
    // campo (nao o texto "form-aih"), deixando o form ir como GET nativo.
    if (ev.target.getAttribute("id") !== "form-aih") return;
    ev.preventDefault();
    const dados = Object.fromEntries(new FormData(ev.target).entries());
    // Datas da AIH so dentro da internacao do paciente (min/max dos campos).
    for (const campo of ["aih-data-internacao", "aih-data-alta"]) {
      const el = document.getElementById(campo);
      if (el && el.value && ((el.min && el.value < el.min) || (el.max && el.value > el.max))) {
        const br = (d) => (d ? d.split("-").reverse().join("/") : "-");
        alert(`As datas da AIH devem estar entre a internação (${br(el.min)}) e a alta (${br(el.max)}) do paciente.`);
        el.focus();
        return;
      }
    }
    // Procedimento digitado sem escolher na lista: nao grava texto solto.
    for (const campo of CAMPOS_PROC_AIH) {
      const busca = document.getElementById(`aih-proc-${campo}-busca`);
      if (busca && busca.value.trim() && !document.getElementById(`aih-proc-${campo}`).value) {
        alert(`Selecione o procedimento ${campo} na lista de resultados (ou apague o campo).`);
        busca.focus();
        return;
      }
    }
    // CID digitado sem escolher na lista: nao grava texto solto.
    const cidBusca = document.getElementById("aih-cid-busca");
    if (cidBusca && cidBusca.value.trim() && !document.getElementById("aih-cid").value) {
      alert("Selecione o CID principal na lista de resultados (ou apague o campo para usar o da internação).");
      cidBusca.focus();
      return;
    }
    const id = dados.id;
    delete dados.id;
    try {
      await apiFetch(id ? `/api/prontuarios/${PRONTUARIO_ID}/aihs/${id}` : `/api/prontuarios/${PRONTUARIO_ID}/aihs`, {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(dados),
      });
      window.location.reload();
    } catch (e) {
      alert(e.message);
    }
  });
}

/** CNS e CBO do profissional escolhido, nos campos cns-<tipo> e cbo-<tipo>
 * que existirem (so leitura: vem do cadastro de Profissionais). */
function mostrarCadastroMedico(tipo, isn, dados) {
  ["cns", "cbo"].forEach((nome) => {
    const campo = document.getElementById(`${nome}-${tipo}`);
    if (!campo) return;
    campo.value = (dados && dados[nome]) || "";
    campo.placeholder = isn ? "Não cadastrado" : "";
  });
}

function limparBuscaMedico(input) {
  const campo = input.closest(".campo-medico");
  const resultados = campo.querySelector(".resultados-medico");
  input.value = "";
  input.dataset.isn = "";
  resultados.hidden = true;
  resultados.innerHTML = "";
  mostrarCadastroMedico(campo.dataset.tipo, "", null);
}

/** Campos de busca de profissional (.campo-medico): os tres Responsaveis (so
 * CRM, /api/medicos/buscar) e o de Incluir Procedimento (data-busca com
 * outra rota: qualquer conselho). data-isn guarda o escolhido na lista;
 * digitar de novo desfaz a escolha. */
function configurarResponsaveis() {
  const timers = {};
  const lista = (input) => input.closest(".campo-medico").querySelector(".resultados-medico");
  const tipoDe = (input) => input.closest(".campo-medico").dataset.tipo;
  const fechar = (div) => { div.hidden = true; div.innerHTML = ""; };

  document.addEventListener("input", (ev) => {
    const input = ev.target;
    if (!input.classList || !input.classList.contains("input-busca-medico")) return;
    const tipo = tipoDe(input);
    input.dataset.isn = "";
    mostrarCadastroMedico(tipo, "", null);
    clearTimeout(timers[tipo]);
    const termo = input.value.trim();
    if (termo.length < 2) {
      fechar(lista(input));
      return;
    }
    timers[tipo] = setTimeout(async () => {
      const div = lista(input);
      const rota = input.closest(".campo-medico").dataset.busca || "/api/medicos/buscar";
      const mostrar = (html) => { div.innerHTML = html; div.hidden = false; };
      // Profissional do procedimento: so os com CBO compativel com o
      // procedimento escolhido (na competencia da data).
      let filtro = "";
      if (tipo === "procedimento") {
        if (!procedimentoSelecionadoCodigo) {
          mostrar("<div>Selecione o procedimento antes do profissional.</div>");
          return;
        }
        const data = (document.getElementById("input-data-procedimento") || {}).value || "";
        filtro = `&procedimento=${encodeURIComponent(procedimentoSelecionadoCodigo)}&data=${encodeURIComponent(data)}`;
      }
      try {
        const medicos = await apiFetchMaisRecente(`medico-${tipo}`, `${rota}?q=${encodeURIComponent(termo)}${filtro}`);
        // Descarta a resposta se o campo mudou (ou um medico foi escolhido) enquanto ela vinha.
        if (!medicos || input.value.trim() !== termo || input.dataset.isn) return;
        mostrar(medicos.length
          ? medicos.map((m) => `<div class="item-resultado-medico" tabindex="0" data-isn="${esc(m.isn_profissional)}" data-cns="${esc(m.cns || "")}" data-cbo="${esc(m.cbo || "")}">${esc(m.rotulo)}</div>`).join("")
          : `<div>${tipo === "procedimento" ? "Nenhum profissional com CNS e CBO compatível com o procedimento encontrado."
            : tipo === "anestesista" ? "Nenhum profissional com CNS e CBO encontrado." : "Nenhum médico com CRM encontrado."}</div>`);
      } catch (e) {
        mostrar(`<div>Erro: ${esc(e.message)}</div>`);
      }
    }, 300);
  });

  const escolher = (item) => {
    const input = item.closest(".campo-medico").querySelector(".input-busca-medico");
    input.value = item.textContent;
    input.dataset.isn = item.dataset.isn;
    mostrarCadastroMedico(tipoDe(input), item.dataset.isn, item.dataset);
    fechar(lista(input));
  };
  document.addEventListener("click", (ev) => {
    const item = ev.target.closest(".item-resultado-medico");
    if (item) escolher(item);
    const campoAtual = ev.target.closest(".campo-medico");
    document.querySelectorAll(".resultados-medico:not([hidden])").forEach((div) => {
      if (div.closest(".campo-medico") !== campoAtual) fechar(div);
    });
  });
  document.addEventListener("keydown", (ev) => {
    const item = ev.target.closest && ev.target.closest(".item-resultado-medico");
    if (item && ev.key === "Enter") {
      ev.preventDefault();
      escolher(item);
    }
  });

  document.addEventListener("submit", async (ev) => {
    if (ev.target.id !== "form-responsaveis") return;
    ev.preventDefault();
    const inputs = [...ev.target.querySelectorAll(".input-busca-medico")];
    const semEscolha = inputs.find((i) => i.value.trim() && !i.dataset.isn);
    if (semEscolha) {
      alert("Selecione o médico na lista de resultados ou apague o campo.");
      semEscolha.focus();
      return;
    }
    try {
      const salvos = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/responsaveis`, {
        method: "PUT",
        body: JSON.stringify(Object.fromEntries(inputs.map((i) => [tipoDe(i), i.dataset.isn || null]))),
      });
      salvos.forEach((r) => {
        const input = document.getElementById(`medico-${r.tipo}`);
        input.value = r.nome;
        input.dataset.isn = r.isn_profissional || "";
        mostrarCadastroMedico(r.tipo, r.isn_profissional, r);
      });
      alert("Responsáveis salvos.");
    } catch (e) {
      alert(e.message);
    }
  });
}

/**
 * OPMS (abaixo de Procedimentos, uma tabela por AIH). "Incluir OPMS" abre o
 * modal vazio; "Editar" abre o mesmo modal com a linha. "Buscar" consulta o
 * lote no banco de materiais e preenche produto, codigo, validade, CNPJ,
 * fornecedor e a nota (tudo continua editavel); lote nao encontrado: os
 * campos sao preenchidos a mao. A data de utilizacao e digitada pelo usuario,
 * so entre a internacao e a alta (min/max do campo), e define a AIH.
 * No da nota, serie e emissao sao opcionais.
 */
const CAMPOS_OPMS = {
  lote: "opms-lote", produto: "opms-produto", codigo: "opms-codigo", validade: "opms-validade",
  cnpj: "opms-cnpj", fornecedor: "opms-fornecedor", nota_fiscal: "opms-nota-fiscal",
  serie: "opms-serie", emissao: "opms-emissao", data_utilizacao: "opms-data-utilizacao",
  tipo_movimentacao: "opms-tipo-movimentacao",
};
const OPCIONAIS_OPMS = new Set(["nota_fiscal", "serie", "emissao", "tipo_movimentacao"]);
let lotesOpmsEncontrados = [];
let loteOpmsEscolhido = null;

function preencherOpms(item) {
  for (const campo of ["lote", "produto", "codigo", "validade", "cnpj", "fornecedor", "nota_fiscal", "serie", "emissao",
    "tipo_movimentacao"]) {
    // So sobrescreve com o que veio da consulta; campo vazio no banco fica para digitar.
    if (item[campo]) document.getElementById(CAMPOS_OPMS[campo]).value = item[campo];
  }
  if (item.codigo) {
    CODIGO_OPMS.validado = "";
    validarCodigoOpms();
  }
}

/* Codigo da OPMS: so codigos da tabela SIGTAP (banco de procedimentos). A
 * busca (codigo ou nome) lista os procedimentos; escolhido, o campo fica so
 * com o codigo (10 digitos, sem a descricao). O servidor confere de novo. */
const CODIGO_OPMS = { validado: "", timer: null };

function competenciaUsoOpms() {
  return document.getElementById("opms-data-utilizacao").value.slice(0, 7).replace("-", "");
}

function statusCodigoOpms(classe, texto) {
  const status = document.getElementById("status-codigo-opms");
  if (!status) return;
  status.textContent = texto;
  status.classList.toggle("status-codigo-ok", classe === "ok");
  status.classList.toggle("status-codigo-erro", classe === "erro");
}

async function procurarSigtapOpms(termo) {
  const params = new URLSearchParams({ q: termo });
  const competencia = competenciaUsoOpms();
  if (competencia) params.set("competencia", competencia);
  return apiFetchMaisRecente("busca-codigo-opms", `/api/sigtap/procedimentos?${params}`);
}

/** Confere o codigo do campo na SIGTAP: true (existe; o campo fica so com os
 * 10 digitos), false (nao existe ou incompleto) ou null (nao foi possivel
 * consultar; o servidor confere ao salvar). */
async function validarCodigoOpms() {
  const campo = document.getElementById("opms-codigo");
  const digitos = campo.value.replace(/\D/g, "");
  if (!campo.value.trim()) { statusCodigoOpms("", ""); return false; }
  if (digitos.length !== 10 || /[a-z]/i.test(campo.value)) {
    statusCodigoOpms("erro", "Escolha um código da tabela de procedimentos (SIGTAP).");
    return false;
  }
  if (CODIGO_OPMS.validado === digitos) return true;
  let dados;
  try {
    dados = await procurarSigtapOpms(digitos);
  } catch (e) {
    statusCodigoOpms("erro", `Não foi possível conferir o código na SIGTAP: ${e.message}`);
    return null;
  }
  if (!dados) return CODIGO_OPMS.validado === digitos;  // outra busca mais nova
  if (campo.value.replace(/\D/g, "") !== digitos) return false;  // mudou enquanto consultava
  if ((dados.itens || []).some((p) => String(p.codigo).replace(/\D/g, "") === digitos)) {
    campo.value = digitos;
    CODIGO_OPMS.validado = digitos;
    statusCodigoOpms("ok", "Código encontrado na tabela de procedimentos (SIGTAP).");
    return true;
  }
  statusCodigoOpms("erro", "Código não encontrado na tabela de procedimentos (SIGTAP).");
  return false;
}

/* Fornecedor e CNPJ da OPMS: busca textual em pessoa/pessoajuridica do
 * banco de materiais (/api/materiais/fornecedores). Digitar o nome lista os
 * fornecedores; digitar o CNPJ lista pelo CNPJ. Escolher um preenche os dois
 * campos (editar o fornecedor altera o CNPJ e vice-versa). Com um unico
 * resultado exato (CNPJ completo ou o nome inteiro), preenche sozinho. */
function configurarFornecedorOpms() {
  const campos = { fornecedor: document.getElementById("opms-fornecedor"), cnpj: document.getElementById("opms-cnpj") };
  const listas = { fornecedor: document.getElementById("resultados-fornecedor-opms"), cnpj: document.getElementById("resultados-cnpj-opms") };
  if (!campos.fornecedor || !campos.cnpj || !listas.fornecedor || !listas.cnpj) return;
  const timers = {};
  const fechar = (origem) => { listas[origem].innerHTML = ""; };
  const aplicar = (item, origem) => {
    campos.fornecedor.value = item.fornecedor;
    campos.cnpj.value = item.cnpj;
    fechar("fornecedor"); fechar("cnpj");
    if (origem) campos[origem].focus();
  };
  const exato = (item, origem, termo) => (origem === "cnpj"
    ? item.cnpj.replace(/\D/g, "") === termo.replace(/\D/g, "")
    : item.fornecedor.trim().toLowerCase() === termo.trim().toLowerCase());
  Object.keys(campos).forEach((origem) => {
    const campo = campos[origem]; const lista = listas[origem];
    campo.addEventListener("input", () => {
      clearTimeout(timers[origem]);
      timers[origem] = setTimeout(async () => {
        const termo = campo.value.trim();
        const minimo = origem === "cnpj" ? termo.replace(/\D/g, "").length : termo.replace(/\W/g, "").length;
        if (minimo < 3) { fechar(origem); return; }
        let dados;
        try {
          dados = await apiFetchMaisRecente(`busca-fornecedor-${origem}`,
            `/api/materiais/fornecedores?${new URLSearchParams({ q: termo })}`);
        } catch (e) {
          lista.innerHTML = `<div class="vazio-estado">Erro ao buscar o fornecedor: ${esc(e.message)}</div>`;
          return;
        }
        if (!dados || campo.value.trim() !== termo) return;
        const itens = dados.itens || [];
        const iguais = itens.filter((i) => exato(i, origem, termo));
        if (iguais.length === 1 && (origem !== "cnpj" || termo.replace(/\D/g, "").length === 14)) {
          // Resultado exato e unico: preenche o outro campo sem precisar escolher.
          const outro = origem === "cnpj" ? "fornecedor" : "cnpj";
          campos[outro].value = iguais[0][outro];
          if (origem === "cnpj") campo.value = iguais[0].cnpj;
          fechar(origem);
          return;
        }
        lista.innerHTML = itens.length
          ? itens.map((i, n) => `
              <div class="item-resultado-fornecedor-opms" role="option" tabindex="0" data-indice="${n}">
                <strong>${esc(i.fornecedor)}</strong> - ${esc(i.cnpj || "sem CNPJ")}</div>`).join("")
          : `<div class="vazio-estado">Nenhum fornecedor encontrado.</div>`;
        lista._itens = itens;
      }, 300);
    });
    campo.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && lista.innerHTML) { ev.stopPropagation(); fechar(origem); }
      if (ev.key === "ArrowDown") {
        const primeiro = lista.querySelector(".item-resultado-fornecedor-opms");
        if (primeiro) { ev.preventDefault(); primeiro.focus(); }
      }
    });
    const escolher = (ev) => {
      const item = ev.target.closest(".item-resultado-fornecedor-opms");
      if (!item) return;
      if (ev.type === "keydown") {
        if (ev.key === "ArrowDown" && item.nextElementSibling) { ev.preventDefault(); item.nextElementSibling.focus(); return; }
        if (ev.key === "ArrowUp") { ev.preventDefault(); (item.previousElementSibling || campo).focus(); return; }
        if (ev.key !== "Enter" && ev.key !== " ") return;
      }
      ev.preventDefault();
      aplicar((lista._itens || [])[Number(item.dataset.indice)] || {}, origem);
    };
    lista.addEventListener("click", escolher);
    lista.addEventListener("keydown", escolher);
  });
}

function configurarCodigoOpms() {
  const campo = document.getElementById("opms-codigo");
  const lista = document.getElementById("resultados-codigo-opms");
  if (!campo || !lista) return;
  const fecharLista = () => { lista.innerHTML = ""; };
  const escolher = (item) => {
    campo.value = item.dataset.codigo;
    CODIGO_OPMS.validado = item.dataset.codigo;
    statusCodigoOpms("ok", "Código encontrado na tabela de procedimentos (SIGTAP).");
    fecharLista();
    campo.focus();
  };
  campo.addEventListener("input", () => {
    CODIGO_OPMS.validado = "";
    statusCodigoOpms("", "");
    clearTimeout(CODIGO_OPMS.timer);
    CODIGO_OPMS.timer = setTimeout(async () => {
      const termo = campo.value.trim();
      if (termo.replace(/\W/g, "").length < 3) { fecharLista(); return; }
      let dados;
      try {
        dados = await procurarSigtapOpms(termo);
      } catch (e) {
        lista.innerHTML = `<div class="vazio-estado">Erro ao buscar na SIGTAP: ${esc(e.message)}</div>`;
        return;
      }
      if (!dados || campo.value.trim() !== termo) return;
      lista.innerHTML = dados.itens.length
        ? dados.itens.map((p) => `
            <div class="item-resultado-codigo-opms" role="option" tabindex="0" data-codigo="${esc(String(p.codigo).replace(/\D/g, ""))}">
              <strong>${esc(p.codigo_formatado || p.codigo)}</strong> - ${esc(p.nome || "")}</div>`).join("")
          + (dados.total > dados.itens.length
            ? `<div class="texto-suave">Mostrando ${dados.itens.length} de ${dados.total}. Refine a busca.</div>` : "")
        : `<div class="vazio-estado">Nenhum procedimento encontrado na tabela SIGTAP.</div>`;
      const exato = termo.replace(/\D/g, "");
      if (exato.length === 10 && !/[a-z]/i.test(termo)) validarCodigoOpms();
    }, 300);
  });
  campo.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && lista.innerHTML) { ev.stopPropagation(); fecharLista(); }
    if (ev.key === "ArrowDown") {
      const primeiro = lista.querySelector(".item-resultado-codigo-opms");
      if (primeiro) { ev.preventDefault(); primeiro.focus(); }
    }
  });
  campo.addEventListener("blur", () => { if (campo.value.trim()) setTimeout(validarCodigoOpms, 200); });
  lista.addEventListener("click", (ev) => {
    const item = ev.target.closest(".item-resultado-codigo-opms");
    if (item) escolher(item);
  });
  lista.addEventListener("keydown", (ev) => {
    const item = ev.target.closest(".item-resultado-codigo-opms");
    if (!item) return;
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); escolher(item); }
    if (ev.key === "ArrowDown" && item.nextElementSibling) { ev.preventDefault(); item.nextElementSibling.focus(); }
    if (ev.key === "ArrowUp") { ev.preventDefault(); (item.previousElementSibling || campo).focus(); }
  });
  // A competencia da SIGTAP segue a data de utilizacao: confere de novo.
  document.getElementById("opms-data-utilizacao").addEventListener("change", () => {
    CODIGO_OPMS.validado = "";
    if (campo.value.trim()) validarCodigoOpms();
  });
}

const dataBrOpms = (d) => (d ? d.split("-").reverse().join("/") : "-");

/** Produto/lote escolhido: preenche o formulario e, se o lote tem mais de
 * uma nota, lista as notas para o usuario escolher qual sera utilizada
 * (todas, inclusive as emitidas depois da data de utilizacao, que so
 * ficam sinalizadas). A primeira (a preferida) ja vem preenchida. */
function selecionarLoteOpms(item) {
  preencherOpms(item);
  loteOpmsEscolhido = item;
  if ((item.notas || []).length > 1) {
    renderizarNotasOpms();
    return;
  }
  document.getElementById("resultado-lote-opms").textContent =
    "Dados do lote preenchidos. Confira e edite se precisar.";
}

function renderizarNotasOpms() {
  const notas = (loteOpmsEscolhido && loteOpmsEscolhido.notas) || [];
  const valor = (campo) => document.getElementById(CAMPOS_OPMS[campo]).value.trim();
  const uso = valor("data_utilizacao");
  const atual = [valor("nota_fiscal"), valor("serie"), valor("emissao")].join("|");
  document.getElementById("resultado-lote-opms").innerHTML =
    `<div>Este lote tem ${notas.length} notas. Escolha a nota que será utilizada:</div>` +
    notas.map((n, i) => {
      const escolhida = [n.nota_fiscal, n.serie, n.emissao || ""].join("|") === atual;
      const posterior = uso && n.emissao && n.emissao > uso;
      return `
        <div class="item-nota-opms${escolhida ? " selecionada" : ""}" data-indice-nota="${i}" tabindex="0"
             role="button" aria-pressed="${escolhida}">
          ${escolhida ? "&#10003; " : ""}NF <strong>${esc(n.nota_fiscal || "-")}</strong>
          · série ${esc(n.serie || "-")} · emissão ${esc(dataBrOpms(n.emissao))}
          ${n.tipo_movimentacao ? ` · ${esc(n.tipo_movimentacao)}` : ""}
          ${posterior ? `<span class="badge badge-media">emissão após a data de utilização</span>` : ""}
        </div>`;
    }).join("");
}

async function buscarLoteOpms() {
  const lote = document.getElementById("opms-lote").value.trim();
  const resultado = document.getElementById("resultado-lote-opms");
  loteOpmsEscolhido = null;
  if (!lote) {
    resultado.textContent = "Informe o lote.";
    return;
  }
  resultado.textContent = "Buscando...";
  try {
    const dados = await apiFetch(`/api/materiais/lotes?${new URLSearchParams({ lote })}`);
    lotesOpmsEncontrados = dados.itens || [];
    if (!lotesOpmsEncontrados.length) {
      resultado.textContent = "Lote não encontrado no banco de materiais: preencha os dados manualmente.";
      return;
    }
    if (lotesOpmsEncontrados.length === 1) {
      selecionarLoteOpms(lotesOpmsEncontrados[0]);
      return;
    }
    preencherOpms(lotesOpmsEncontrados[0]);
    resultado.innerHTML = `<div>${lotesOpmsEncontrados.length} produtos com este lote. Escolha:</div>` +
      lotesOpmsEncontrados.map((it, i) => {
        const qtd = (it.notas || []).length;
        return `
        <div class="item-resultado-lote-opms" data-indice="${i}" tabindex="0"
             style="padding:6px 0; cursor:pointer; border-bottom:1px solid var(--cor-borda);">
          <strong>${esc(it.codigo || "-")}</strong> · ${esc(it.produto)} · ${esc(it.fornecedor || "-")}
          · validade ${esc(dataBrOpms(it.validade))}${qtd > 1 ? ` · ${qtd} notas` : ""}
        </div>`;
      }).join("");
  } catch (e) {
    resultado.textContent = `Não foi possível consultar o lote (${e.message}). Preencha os dados manualmente.`;
  }
}

function tbodyOpms(competencia) {
  return [...document.querySelectorAll(".tbody-opms-competencia")]
    .find((tb) => tb.dataset.competencia === competencia) || null;
}

function atualizarContadorOpms(tbody) {
  const total = tbody.querySelectorAll("tr[data-opms-id]").length;
  const contador = [...document.querySelectorAll(".contador-opms")]
    .find((el) => el.dataset.competencia === tbody.dataset.competencia);
  if (contador) contador.textContent = total;
  const vazio = tbody.querySelector(".linha-sem-opms");
  if (total && vazio) vazio.remove();
  if (!total && !vazio) {
    tbody.insertAdjacentHTML("beforeend",
      `<tr class="linha-sem-opms"><td colspan="12" class="vazio-estado">Nenhuma OPMS incluída neste período.</td></tr>`);
  }
  verificarCompatibilidadeOpms(tbody);
}

/* Compatibilidade das OPMS com o procedimento da AIH (tabela de
 * compatibilidades da SIGTAP, ver compatibilidades.py):
 * - "!" vermelho: o codigo da OPMS nao e compativel com o procedimento;
 * - "!" amarelo: compativel, mas ha mais OPMS desse codigo na AIH do que a
 *   quantidade permitida (0/sem valor na tabela = sem limite).
 * Respostas guardadas por procedimento+codigo; refeito a cada inclusao,
 * edicao ou exclusao (atualizarContadorOpms). */
const COMPAT_OPMS = { cache: {}, seq: new WeakMap() };

/** Codigo da OPMS da linha, so os digitos ("07.02.05.034-2" = "0702050342"). */
function codigoOpmsDaLinha(tr) {
  try { return String(JSON.parse(tr.dataset.opms).codigo || "").replace(/\D/g, ""); } catch (e) { return ""; }
}

async function verificarCompatibilidadeOpms(tbody) {
  const linhas = [...tbody.querySelectorAll("tr[data-opms-id]")];
  linhas.forEach((tr) => tr.querySelectorAll(".alerta-compat-opms").forEach((el) => el.remove()));
  const procedimento = (tbody.dataset.procedimentoAih || "").replace(/\D/g, "");
  if (!procedimento || !linhas.length) return;
  const seq = (COMPAT_OPMS.seq.get(tbody) || 0) + 1;
  COMPAT_OPMS.seq.set(tbody, seq);
  const chave = (codigo) => `${procedimento}|${codigo}`;
  const codigos = [...new Set(linhas.map(codigoOpmsDaLinha).filter(Boolean))];
  const faltando = codigos.filter((c) => !(chave(c) in COMPAT_OPMS.cache));
  if (faltando.length) {
    try {
      const params = new URLSearchParams({ procedimento, codigos: faltando.join(",") });
      const dados = await apiFetch(`/api/sigtap/compatibilidade-opms?${params}`);
      Object.entries(dados.codigos || {}).forEach(([c, r]) => { COMPAT_OPMS.cache[chave(c)] = r; });
    } catch (e) {
      return;  // sem a tabela de compatibilidades: nao marca nada
    }
  }
  if (COMPAT_OPMS.seq.get(tbody) !== seq) return;  // a tabela mudou enquanto consultava
  const quantidade = {};
  linhas.forEach((tr) => { const c = codigoOpmsDaLinha(tr); quantidade[c] = (quantidade[c] || 0) + 1; });
  const rotulo = tbody.dataset.procedimentoAihRotulo || procedimento;
  linhas.forEach((tr) => {
    const codigo = codigoOpmsDaLinha(tr);
    const r = COMPAT_OPMS.cache[chave(codigo)];
    const celula = tr.querySelector(".celula-codigo-opms");
    if (!r || !celula) return;
    let classe = "", msg = "";
    if (!r.compativel) {
      classe = "alerta-vermelho";
      msg = `OPMS ${codigo} não é compatível com o procedimento da AIH ${rotulo}`;
    } else if (r.quantidade_permitida && quantidade[codigo] > r.quantidade_permitida) {
      classe = "alerta-amarelo";
      msg = `${quantidade[codigo]} OPMS ${codigo} nesta AIH: mais que a quantidade permitida (${r.quantidade_permitida}) `
        + `para o procedimento ${rotulo}`;
    }
    if (classe) {
      celula.insertAdjacentHTML("beforeend",
        `<span class="${classe} alerta-compat-opms" role="img" aria-label="${esc(msg)}" title="${esc(msg)}">!</span>`);
    }
  });
}

// As AIHs (e as OPMS) chegam com a parte "competencias" (ou ja vem na
// pagina, quando ela nao e carregada por partes).
const verificarTodasOpms = () => document.querySelectorAll(".tbody-opms-competencia").forEach(verificarCompatibilidadeOpms);
document.addEventListener("analise:parte-carregada", (ev) => {
  if (ev.detail && ev.detail.parte === "competencias") verificarTodasOpms();
});
document.addEventListener("DOMContentLoaded", verificarTodasOpms);

/** Valores da linha para o modal de edicao (AAAA-MM-DD nas datas). */
function dadosLinhaOpms(o) {
  return {
    id: o.id, data_utilizacao: o.data_utilizacao_iso, lote: o.lote, produto: o.produto, codigo: o.codigo,
    validade: o.validade_iso, cnpj: o.cnpj, fornecedor: o.fornecedor, nota_fiscal: o.nota_fiscal || "",
    serie: o.serie || "", emissao: o.emissao_iso || "", tipo_movimentacao: o.tipo_movimentacao || "",
  };
}

/** Ordem das OPMS na tabela: pelo codigo (so os digitos), depois pela data
 * de utilizacao (AAAA-MM-DD) - a mesma da consulta no servidor. */
function chaveOrdemOpms(dados) {
  return `${String(dados.codigo || "").replace(/\D/g, "").padEnd(30, " ")}|${dados.data_utilizacao || ""}`;
}

/** Coloca a OPMS na tabela da AIH em que ela entra (o.bloco, pela data de
 * utilizacao), na posicao do codigo. Sem essa AIH na tela, recarrega a pagina. */
function inserirLinhaOpms(o, competencia) {
  const tbody = tbodyOpms(o.bloco || competencia);
  if (!tbody) {
    window.location.reload();
    return;
  }
  const podeEditar = tbody.dataset.podeEditar === "sim";
  const chave = chaveOrdemOpms(dadosLinhaOpms(o));
  const depois = [...tbody.querySelectorAll("tr[data-opms-id]")]
    .find((tr) => { try { return chaveOrdemOpms(JSON.parse(tr.dataset.opms)) > chave; } catch (e) { return false; } });
  const molde = document.createElement("tbody");
  molde.innerHTML = `
    <tr data-opms-id="${esc(o.id)}" data-opms="${esc(JSON.stringify(dadosLinhaOpms(o)))}">
      <td>${esc(o.data_utilizacao_br)}</td>
      <td>${esc(o.lote)}</td>
      <td>${esc(o.produto)}</td>
      <td class="celula-codigo-opms"><strong>${esc(o.codigo)}</strong></td>
      <td>${esc(o.validade_br)}</td>
      <td>${esc(o.cnpj)}</td>
      <td>${esc(o.fornecedor)}</td>
      <td>${esc(o.nota_fiscal || "-")}</td>
      <td>${esc(o.serie || "-")}</td>
      <td>${esc(o.emissao_br || "-")}</td>
      <td>${esc(o.tipo_movimentacao || "-")}</td>
      <td class="acoes-linha">${podeEditar
        ? `<button type="button" class="acao-edicao btn btn-outline btn-sm btn-editar-opms" data-item-id="${esc(o.id)}">Editar</button>
           <button type="button" class="acao-edicao btn btn-perigo btn-sm btn-excluir-opms" data-item-id="${esc(o.id)}">Excluir</button>`
        : "-"}</td>
    </tr>`;
  tbody.insertBefore(molde.querySelector("tr"), depois || null);
  atualizarContadorOpms(tbody);
  const secao = tbody.closest("details");
  if (secao) secao.open = true;
}

function configurarOpms() {
  const form = document.getElementById("form-incluir-opms");
  if (!form) return;
  let competenciaOpms = null;
  configurarCodigoOpms();
  configurarFornecedorOpms();

  const abrirModalOpms = (titulo, rotuloAih, dados) => {
    form.reset();
    lotesOpmsEncontrados = [];
    loteOpmsEscolhido = null;
    document.getElementById("opms-id").value = dados ? dados.id : "";
    document.getElementById("titulo-modal-opms").textContent = titulo;
    document.getElementById("btn-salvar-opms").textContent = dados ? "Salvar" : "Incluir";
    document.getElementById("texto-competencia-opms").textContent = rotuloAih || "-";
    document.getElementById("resultado-lote-opms").textContent = "";
    document.getElementById("resultados-codigo-opms").innerHTML = "";
    document.getElementById("resultados-fornecedor-opms").innerHTML = "";
    document.getElementById("resultados-cnpj-opms").innerHTML = "";
    CODIGO_OPMS.validado = "";
    statusCodigoOpms("", "");
    // A data de utilizacao NAO vem preenchida ao incluir: o usuario informa.
    if (dados) {
      for (const [campo, id] of Object.entries(CAMPOS_OPMS)) document.getElementById(id).value = dados[campo] || "";
      validarCodigoOpms();
    }
    abrirModal("modal-incluir-opms");
    document.getElementById(dados ? "opms-data-utilizacao" : "opms-lote").focus();
  };

  document.addEventListener("click", async (ev) => {
    const btnIncluir = ev.target.closest(".btn-incluir-opms");
    if (btnIncluir) {
      competenciaOpms = btnIncluir.dataset.competencia;
      abrirModalOpms("Incluir OPMS", btnIncluir.dataset.competenciaRotulo, null);
      return;
    }
    const btnEditar = ev.target.closest(".btn-editar-opms");
    if (btnEditar) {
      const linha = btnEditar.closest("tr");
      const tbody = btnEditar.closest(".tbody-opms-competencia");
      competenciaOpms = tbody ? tbody.dataset.competencia : null;
      const botaoIncluir = [...document.querySelectorAll(".btn-incluir-opms")]
        .find((b) => b.dataset.competencia === competenciaOpms);
      let dados;
      try {
        dados = JSON.parse(linha.dataset.opms);
      } catch (e) {
        alert("Não foi possível ler os dados desta OPMS. Recarregue a página.");
        return;
      }
      abrirModalOpms("Editar OPMS", botaoIncluir ? botaoIncluir.dataset.competenciaRotulo : "", dados);
      return;
    }
    const btnExcluir = ev.target.closest(".btn-excluir-opms");
    if (btnExcluir) {
      if (!confirm("Excluir esta OPMS do prontuário?")) return;
      btnExcluir.disabled = true;
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/opms/${btnExcluir.dataset.itemId}`, { method: "DELETE" });
        const tbody = btnExcluir.closest(".tbody-opms-competencia");
        btnExcluir.closest("tr").remove();
        if (tbody) atualizarContadorOpms(tbody);
      } catch (e) {
        btnExcluir.disabled = false;
        alert(e.message);
      }
    }
  });

  document.getElementById("btn-buscar-lote-opms").addEventListener("click", buscarLoteOpms);
  document.getElementById("opms-lote").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      buscarLoteOpms();
    }
  });
  const resultado = document.getElementById("resultado-lote-opms");
  const escolher = (ev) => {
    if (!(ev.type === "click" || ev.key === "Enter" || ev.key === " ")) return;
    const nota = ev.target.closest(".item-nota-opms");
    if (nota && loteOpmsEscolhido) {
      ev.preventDefault();
      const n = loteOpmsEscolhido.notas[Number(nota.dataset.indiceNota)] || {};
      // A nota escolhida substitui as tres (inclusive campo vazio).
      document.getElementById(CAMPOS_OPMS.nota_fiscal).value = n.nota_fiscal || "";
      document.getElementById(CAMPOS_OPMS.serie).value = n.serie || "";
      document.getElementById(CAMPOS_OPMS.emissao).value = n.emissao || "";
      document.getElementById(CAMPOS_OPMS.tipo_movimentacao).value = n.tipo_movimentacao || "";
      renderizarNotasOpms();
      const marcada = resultado.querySelector(`.item-nota-opms[data-indice-nota="${nota.dataset.indiceNota}"]`);
      if (marcada) marcada.focus();
      return;
    }
    const item = ev.target.closest(".item-resultado-lote-opms");
    if (!item || ev.key === " ") return;
    ev.preventDefault();
    selecionarLoteOpms(lotesOpmsEncontrados[Number(item.dataset.indice)] || {});
  };
  resultado.addEventListener("click", escolher);
  resultado.addEventListener("keydown", escolher);
  // A sinalizacao "emissao apos a data de utilizacao" acompanha a data digitada.
  document.getElementById("opms-data-utilizacao").addEventListener("change", () => {
    if (resultado.querySelector(".item-nota-opms")) renderizarNotasOpms();
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const corpo = {};
    for (const [campo, id] of Object.entries(CAMPOS_OPMS)) {
      corpo[campo] = document.getElementById(id).value.trim();
      if (!corpo[campo] && !OPCIONAIS_OPMS.has(campo)) {
        alert("Preencha os campos obrigatórios da OPMS (*).");
        document.getElementById(id).focus();
        return;
      }
    }
    // Data de utilizacao so entre a internacao e a alta (min/max do campo).
    const campoUso = document.getElementById("opms-data-utilizacao");
    if ((campoUso.min && corpo.data_utilizacao < campoUso.min) || (campoUso.max && corpo.data_utilizacao > campoUso.max)) {
      const br = (d) => (d ? d.split("-").reverse().join("/") : "-");
      alert(`A data de utilização deve estar entre a internação (${br(campoUso.min)}) e a alta (${br(campoUso.max)}).`);
      campoUso.focus();
      return;
    }
    if (corpo.cnpj.replace(/\D/g, "").length !== 14) {
      alert("O CNPJ deve ter 14 dígitos.");
      document.getElementById("opms-cnpj").focus();
      return;
    }
    // Codigo so da tabela SIGTAP (false: fora da tabela; null: nao conferiu,
    // o servidor confere ao salvar).
    if (await validarCodigoOpms() === false) {
      alert("O código da OPMS não está na tabela de procedimentos (SIGTAP). Escolha um código da lista.");
      document.getElementById("opms-codigo").focus();
      return;
    }
    corpo.codigo = document.getElementById("opms-codigo").value.trim();
    const id = document.getElementById("opms-id").value;
    const botao = document.getElementById("btn-salvar-opms");
    botao.disabled = true;
    try {
      const resposta = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/opms${id ? `/${id}` : ""}`, {
        method: id ? "PUT" : "POST", body: JSON.stringify(corpo),
      });
      if (id) {
        // Editada: sai da tabela atual e entra na da AIH da (nova) data.
        const antiga = document.querySelector(`tr[data-opms-id="${Number(id)}"]`);
        const tbodyAntigo = antiga && antiga.closest(".tbody-opms-competencia");
        if (antiga) antiga.remove();
        if (tbodyAntigo) atualizarContadorOpms(tbodyAntigo);
      }
      inserirLinhaOpms(resposta.opms, competenciaOpms);
      fecharModal("modal-incluir-opms");
    } catch (e) {
      alert(e.message);
    } finally {
      botao.disabled = false;
    }
  });
}

/* ---------------------------------------------------------
 * ENDERECO DO PACIENTE (Dados do Prontuario)
 * Vem de t_internacao (sistema hospitalar) ou, se ja editado, do SOP;
 * valores atuais em data-* de #dados-endereco (chega com a parte "dados",
 * por isso os cliques sao delegados no document). O CEP preenche os demais
 * campos via /api/cep/<cep> (ViaCEP, consultado pelo servidor).
 * --------------------------------------------------------- */
const CAMPOS_ENDERECO_PACIENTE = ["cep", "logradouro", "endereco", "numero", "complemento", "bairro", "municipio", "uf"];
const ORIGEM_ENDERECO = { sop: "(editado no SOP)", internacao: "(da internação no sistema hospitalar)" };

/** Campo do formulario de endereco pelo name. */
function campoEndereco(form, nome) {
  return form.elements.namedItem(nome);
}

function formatarCep(valor) {
  const digitos = String(valor || "").replace(/\D/g, "").slice(0, 8);
  return digitos.length > 5 ? `${digitos.slice(0, 5)}-${digitos.slice(5)}` : digitos;
}

/** Mostra o endereco salvo em Dados do Prontuario e guarda nos data-*. */
function mostrarEnderecoPaciente(endereco) {
  const bloco = document.getElementById("dados-endereco");
  if (!bloco) return;
  CAMPOS_ENDERECO_PACIENTE.forEach((campo) => {
    const valor = endereco[campo] || "";
    bloco.dataset[campo] = valor;
    const span = bloco.querySelector(`[data-campo-endereco="${campo}"]`);
    if (span) span.textContent = (campo === "cep" ? formatarCep(valor) : valor) || "-";
  });
  const origem = document.getElementById("origem-endereco");
  if (origem) origem.textContent = ORIGEM_ENDERECO[endereco.origem] || "";
}

let _ultimoCepBuscado = "";
async function buscarEnderecoPorCep(form, { forcar = false } = {}) {
  const status = document.getElementById("status-busca-cep");
  const cep = campoEndereco(form, "cep").value.replace(/\D/g, "");
  if (cep.length !== 8) {
    status.textContent = "Digite os 8 números do CEP.";
    return;
  }
  if (!forcar && cep === _ultimoCepBuscado) return;
  _ultimoCepBuscado = cep;
  const botao = document.getElementById("btn-buscar-cep");
  botao.disabled = true;
  status.textContent = "Buscando CEP...";
  try {
    const dados = await apiFetch(`/api/cep/${cep}`);
    if (campoEndereco(form, "cep").value.replace(/\D/g, "") !== cep) return; // CEP mudou durante a busca
    // Troca logradouro, endereco, bairro, municipio e UF pelos do CEP (vazio
    // se o CEP for geral do municipio); numero e complemento digitados ficam.
    ["logradouro", "endereco", "bairro", "municipio", "uf"].forEach((campo) => {
      campoEndereco(form, campo).value = dados[campo] || "";
    });
    if (dados.complemento && !campoEndereco(form, "complemento").value) {
      campoEndereco(form, "complemento").value = dados.complemento;
    }
    status.textContent = dados.endereco ? "Endereço preenchido pelo CEP." :
      "CEP geral do município: preencha o endereço.";
    campoEndereco(form, dados.endereco ? "numero" : "endereco").focus();
  } catch (e) {
    _ultimoCepBuscado = "";
    status.textContent = e.message;
  } finally {
    botao.disabled = false;
  }
}

function configurarEnderecoPaciente() {
  const form = document.getElementById("form-endereco");
  if (!form) return;
  const cepInput = campoEndereco(form, "cep");

  document.addEventListener("click", (ev) => {
    if (!ev.target.closest("#btn-editar-endereco")) return;
    const bloco = document.getElementById("dados-endereco");
    if (!bloco) return;
    CAMPOS_ENDERECO_PACIENTE.forEach((campo) => {
      const valor = bloco.dataset[campo] || "";
      campoEndereco(form, campo).value = campo === "cep" ? formatarCep(valor) : valor;
    });
    _ultimoCepBuscado = cepInput.value.replace(/\D/g, "");
    document.getElementById("status-busca-cep").textContent = "";
    abrirModal("modal-endereco");
    cepInput.focus();
  });

  cepInput.addEventListener("input", () => {
    cepInput.value = formatarCep(cepInput.value);
    // Busca sozinho ao completar os 8 numeros.
    if (cepInput.value.replace(/\D/g, "").length === 8) buscarEnderecoPorCep(form);
  });
  cepInput.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      buscarEnderecoPorCep(form, { forcar: true });
    }
  });
  document.getElementById("btn-buscar-cep").addEventListener("click", () =>
    buscarEnderecoPorCep(form, { forcar: true }));

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const corpo = Object.fromEntries(CAMPOS_ENDERECO_PACIENTE.map((campo) => [campo, campoEndereco(form, campo).value]));
    const botao = form.querySelector('button[type="submit"]');
    botao.disabled = true;
    try {
      const salvo = await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/endereco`, {
        method: "PUT", body: JSON.stringify(corpo),
      });
      mostrarEnderecoPaciente(salvo);
      fecharModal("modal-endereco");
    } catch (e) {
      alert(e.message);
    } finally {
      botao.disabled = false;
    }
  });
}

/* ---------------------------------------------------------
 * Hemocomponentes e Cateter (contadores por AIH) e Estomaterapia e
 * Hemodialise (inclusoes com data), abaixo das OPMS. Catalogo e regra do
 * EXAMES PRE-TRANSFUSIONAIS I (soma) em hemocomponentes.py.
 * --------------------------------------------------------- */
const SOMA_PRE_TRANSFUSIONAIS_I = ["0306020068", "0306020106", "0306020084", "0306020076"];

/** Recalcula o pre-transfusional I e o total do resumo de um grupo. */
function atualizarGrupoItensContador(grupo) {
  const inputs = [...grupo.querySelectorAll(".input-quantidade-item")];
  const valor = (input) => Math.max(0, parseInt(input.value, 10) || 0);
  const calculado = inputs.find((i) => i.classList.contains("calculado"));
  if (calculado) {
    calculado.value = inputs
      .filter((i) => SOMA_PRE_TRANSFUSIONAIS_I.includes(i.dataset.codigo))
      .reduce((s, i) => s + valor(i), 0);
  }
  const total = grupo.querySelector(".total-itens-contador");
  if (total) total.textContent = inputs.reduce((s, i) => s + valor(i), 0);
}

function configurarItensFaturamento() {
  const modal = document.getElementById("modal-item-datado");
  const form = document.getElementById("form-item-datado");
  if (!modal || !form) return;

  document.addEventListener("input", (ev) => {
    const input = ev.target;
    if (!input.classList || !input.classList.contains("input-quantidade-item")) return;
    const grupo = input.closest(".grupo-itens-contador");
    if (grupo) atualizarGrupoItensContador(grupo);
  });

  const abrir = (botao, item) => {
    form.reset();
    const d = botao.dataset;
    document.getElementById("item-datado-id").value = item ? item.id : "";
    document.getElementById("item-datado-grupo").value = d.grupo;
    document.getElementById("titulo-modal-item-datado").textContent =
      `${item ? "Editar" : "Incluir"} ${d.nome} (${d.titulo})`;
    document.getElementById("texto-competencia-item-datado").textContent = d.competenciaRotulo || "-";
    document.getElementById("label-item-datado-data").textContent = `${d.rotuloData} *`;
    document.getElementById("item-datado-data").value = item ? item.data : "";
    document.getElementById("item-datado-quantidade").value = item ? item.quantidade : 1;
    document.getElementById("btn-salvar-item-datado").textContent = item ? "Salvar" : "Incluir";
    abrirModal("modal-item-datado");
  };

  document.addEventListener("click", async (ev) => {
    const btnSalvar = ev.target.closest(".btn-salvar-quantidade-itens");
    if (btnSalvar) {
      const grupo = btnSalvar.closest(".grupo-itens-contador");
      const quantidades = {};
      let invalido = null;
      grupo.querySelectorAll(".input-quantidade-item:not(.calculado)").forEach((input) => {
        const n = Number(input.value);
        if (input.value === "" || !Number.isInteger(n) || n < 0 || n > 999) invalido = invalido || input;
        quantidades[input.dataset.codigo] = input.value;
      });
      if (invalido) {
        alert("Informe uma quantidade inteira entre 0 e 999.");
        invalido.focus();
        return;
      }
      btnSalvar.disabled = true;
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/quantidade-itens/${encodeURIComponent(btnSalvar.dataset.competencia)}`, {
          method: "PUT",
          body: JSON.stringify({ quantidades }),
        });
        alert("Quantidades salvas.");
      } catch (e) {
        alert(e.message);
      } finally {
        btnSalvar.disabled = false;
      }
      return;
    }
    const btnIncluir = ev.target.closest(".btn-incluir-item-datado");
    if (btnIncluir) {
      abrir(btnIncluir, null);
      return;
    }
    const btnEditar = ev.target.closest(".btn-editar-item-datado");
    if (btnEditar) {
      abrir(btnEditar, { id: btnEditar.dataset.itemId, data: btnEditar.dataset.data, quantidade: btnEditar.dataset.quantidade });
      return;
    }
    const btnExcluir = ev.target.closest(".btn-excluir-item-datado");
    if (btnExcluir) {
      if (!confirm("Excluir esta inclusão do prontuário?")) return;
      btnExcluir.disabled = true;
      try {
        await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/itens-datados/${btnExcluir.dataset.itemId}`, { method: "DELETE" });
        window.location.reload();
      } catch (e) {
        btnExcluir.disabled = false;
        alert(e.message);
      }
    }
  });

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const id = document.getElementById("item-datado-id").value;
    const corpo = {
      data: document.getElementById("item-datado-data").value,
      quantidade: document.getElementById("item-datado-quantidade").value,
    };
    if (!id) corpo.grupo = document.getElementById("item-datado-grupo").value;
    const botao = document.getElementById("btn-salvar-item-datado");
    botao.disabled = true;
    try {
      await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/itens-datados${id ? `/${id}` : ""}`, {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(corpo),
      });
      // A data pode mudar a AIH do item: recarrega para ele aparecer no lugar certo.
      window.location.reload();
    } catch (e) {
      botao.disabled = false;
      alert(e.message);
    }
  });
}

document.addEventListener("DOMContentLoaded", configurarItensFaturamento);
