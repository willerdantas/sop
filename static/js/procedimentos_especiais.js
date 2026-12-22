/**
 * Procedimentos Especiais (Contas Medicas): caixa de confirmacao de cada
 * exame e prescricao. Cada clique grava na hora (desmarcado sai do relatorio
 * e das quantidades dos resumos da analise) e recarrega os resumos da pagina.
 * Depende de main.js (apiFetch) e da constante PRONTUARIO_ID do template.
 */

async function recarregarResumosEspeciais() {
  const atual = document.getElementById("resumos-especiais");
  if (!atual) return;
  try {
    const resposta = await fetch(window.location.href, { headers: { Accept: "text/html" } });
    if (!resposta.ok) return;
    const html = new DOMParser().parseFromString(await resposta.text(), "text/html");
    const novo = html.getElementById("resumos-especiais");
    if (novo) atual.replaceWith(novo);
  } catch (e) {
    // Os resumos ficam como estavam; o relatorio sai certo de qualquer forma.
  }
}

document.addEventListener("change", async (ev) => {
  const caixa = ev.target;
  if (!caixa.classList || !caixa.classList.contains("confirmacao-especial")) return;
  const confirmado = caixa.checked;
  caixa.disabled = true;
  try {
    await apiFetch(`/api/prontuarios/${PRONTUARIO_ID}/procedimentos-especiais/confirmacao`, {
      method: "PUT",
      body: JSON.stringify({ tipo: caixa.dataset.tipo, chave: caixa.dataset.chave, confirmado }),
    });
    caixa.closest("tr").classList.toggle("linha-desmarcada", !confirmado);
    recarregarResumosEspeciais();
  } catch (e) {
    caixa.checked = !confirmado;
    alert(e.message);
  } finally {
    caixa.disabled = false;
  }
});
