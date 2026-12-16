/**
 * exportar.js - exportacao de tabelas para PDF e Excel.
 * Para tabelas sem paginacao, le a tabela ja exibida na tela (respeitando
 * os filtros aplicados), ignorando as colunas "Ações" e "Relatórios" e a linha de
 * "vazio-estado". Para tabelas paginadas (ex: Altas), quem chama deve
 * buscar todos os dados primeiro e usar gerarPDF/gerarExcel diretamente,
 * para nao exportar so a pagina atual.
 * Usa SheetJS (xlsx) e jsPDF + jspdf-autotable, carregados via CDN.
 */

function extrairDadosTabela(tbodyId) {
  const tbody = document.getElementById(tbodyId);
  const tabela = tbody.closest("table");
  const ths = Array.from(tabela.querySelectorAll("thead th"));
  const headers = ths.map((th) => th.textContent.trim());
  // Ignora "Ações", "Relatórios" e a coluna da caixa de selecao em lote (ver configurarSelecaoLote).
  const indicesValidos = headers
    .map((h, i) => (h === "Ações" || h === "Relatórios" || ths[i].classList.contains("col-selecao") ? -1 : i))
    .filter((i) => i !== -1);
  const cabecalhos = indicesValidos.map((i) => headers[i]);

  const linhas = Array.from(tbody.querySelectorAll("tr"))
    .filter((tr) => tr.children.length > 1)
    .map((tr) => {
      const celulas = Array.from(tr.querySelectorAll("td"));
      return indicesValidos.map((i) => (celulas[i] ? celulas[i].textContent.trim().replace(/\s+/g, " ") : ""));
    });

  return { cabecalhos, linhas };
}

function gerarExcel(cabecalhos, linhas, nomeArquivo) {
  if (!linhas.length) {
    alert("Nenhum dado para exportar.");
    return;
  }
  const planilha = XLSX.utils.aoa_to_sheet([cabecalhos, ...linhas]);
  const livro = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(livro, planilha, "Dados");
  XLSX.writeFile(livro, `${nomeArquivo}.xlsx`);
}

function gerarPDF(cabecalhos, linhas, titulo, nomeArquivo) {
  if (!linhas.length) {
    alert("Nenhum dado para exportar.");
    return;
  }
  montarDocPDF(cabecalhos, linhas, titulo).save(`${nomeArquivo}.pdf`);
}

/** Gera o PDF da tabela e abre em nova aba ja com a janela de impressao;
 * se o navegador bloquear a nova aba, baixa o arquivo. */
function imprimirPDF(tbodyId, titulo, nomeArquivo) {
  const { cabecalhos, linhas } = extrairDadosTabela(tbodyId);
  if (!linhas.length) {
    alert("Nenhum dado para imprimir.");
    return;
  }
  const doc = montarDocPDF(cabecalhos, linhas, titulo);
  doc.autoPrint();
  const aba = window.open(doc.output("bloburl"), "_blank");
  if (!aba) doc.save(`${nomeArquivo || "relatorio"}.pdf`);
}

function montarDocPDF(cabecalhos, linhas, titulo) {
  const { jsPDF } = window.jspdf;
  const doc = new jsPDF({ orientation: "landscape" });
  doc.setFontSize(14);
  doc.text(titulo, 14, 15);
  doc.setFontSize(9);
  const agora = new Date();
  const dois = (n) => String(n).padStart(2, "0");
  doc.text(`${dois(agora.getDate())}/${dois(agora.getMonth() + 1)}/${dois(agora.getFullYear() % 100)} `
    + `${dois(agora.getHours())}:${dois(agora.getMinutes())}`, 14, 21);
  doc.autoTable({
    head: [cabecalhos],
    body: linhas,
    startY: 26,
    styles: { fontSize: 8 },
    headStyles: { fillColor: [0, 128, 128] },
  });
  return doc;
}

function exportarExcel(tbodyId, nomeArquivo) {
  const { cabecalhos, linhas } = extrairDadosTabela(tbodyId);
  gerarExcel(cabecalhos, linhas, nomeArquivo);
}

function exportarPDF(tbodyId, titulo, nomeArquivo) {
  const { cabecalhos, linhas } = extrairDadosTabela(tbodyId);
  gerarPDF(cabecalhos, linhas, titulo, nomeArquivo);
}
