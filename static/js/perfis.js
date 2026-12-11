/**
 * perfis.js - CRUD de perfis de acesso (quais paginas cada perfil pode ver)
 */

document.addEventListener("DOMContentLoaded", () => {
  carregar();

  document.getElementById("btn-novo-perfil").addEventListener("click", () => {
    const form = document.getElementById("form-perfil");
    form.reset();
    form.querySelector('[name="id"]').value = "";
    form.querySelector('[name="nome"]').disabled = false;
    document.getElementById("aviso-nome-fixo").style.display = "none";
    document.getElementById("campo-ativo-perfil").style.display = "none";
    document.getElementById("titulo-modal-perfil").textContent = "Novo Perfil";
    abrirModal("modal-perfil");
  });

  document.getElementById("form-perfil").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const id = form.querySelector('[name="id"]').value;
    const paginas = Array.from(form.querySelectorAll('input[name="paginas"]:checked')).map((el) => el.value);
    const sessoes = Array.from(form.querySelectorAll('input[name="sessoes"]:checked')).map((el) => el.value);
    const permissoes = Array.from(form.querySelectorAll('input[name="permissoes"]:checked')).map((el) => el.value);

    try {
      if (id) {
        const ativo = form.querySelector('[name="ativo"]').checked;
        await apiFetch(`/api/perfis/${id}`, { method: "PUT", body: JSON.stringify({ paginas, sessoes, permissoes, ativo }) });
      } else {
        const nome = form.querySelector('[name="nome"]').value.trim();
        await apiFetch("/api/perfis", { method: "POST", body: JSON.stringify({ nome, paginas, sessoes, permissoes }) });
      }
      fecharModal("modal-perfil");
      carregar();
    } catch (e) {
      alert(e.message);
    }
  });
});

async function carregar() {
  const tbody = document.getElementById("tbody-perfis");
  try {
    const lista = await apiFetch("/api/perfis");
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Nenhum perfil cadastrado.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((p) => `
      <tr>
        <td><strong>${esc(p.nome)}</strong>${p.protegido ? ' <span class="badge badge-unidade">Protegido</span>' : ""}</td>
        <td>${p.paginas.length ? esc(p.paginas.join(", ")) : '<span class="texto-suave">nenhuma</span>'}</td>
        <td>${p.nome === "admin" ? '<span class="texto-suave">todas</span>'
          : (p.permissoes || []).length ? esc(p.permissoes.map(rotuloPermissao).join(", "))
          : '<span class="texto-suave">nenhuma</span>'}</td>
        <td>${p.ativo ? '<span class="badge badge-ok">Ativo</span>' : '<span class="badge badge-pendencia">Inativo</span>'}</td>
        <td class="acoes-linha">
          ${p.protegido ? "" : `
            <button class="btn btn-outline btn-sm" onclick='editarPerfil(${argJs(p)})'>Editar</button>
            <button class="btn btn-perigo btn-sm" onclick="alternarPerfil(${esc(p.id)})">${esc(p.ativo ? "Desativar" : "Reativar")}</button>
          `}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="5" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function editarPerfil(perfil) {
  const form = document.getElementById("form-perfil");
  form.reset();
  form.querySelector('[name="id"]').value = perfil.id;
  form.querySelector('[name="nome"]').value = perfil.nome;
  form.querySelector('[name="nome"]').disabled = true;
  document.getElementById("aviso-nome-fixo").style.display = "block";

  form.querySelectorAll('input[name="paginas"]').forEach((el) => {
    el.checked = perfil.paginas.includes(el.value);
  });
  form.querySelectorAll('input[name="sessoes"]').forEach((el) => {
    el.checked = perfil.sessoes.includes(el.value);
  });
  form.querySelectorAll('input[name="permissoes"]').forEach((el) => {
    el.checked = (perfil.permissoes || []).includes(el.value);
  });

  document.getElementById("campo-ativo-perfil").style.display = "block";
  form.querySelector('[name="ativo"]').checked = perfil.ativo;

  document.getElementById("titulo-modal-perfil").textContent = "Editar Perfil";
  abrirModal("modal-perfil");
}

/** Rotulo de uma permissao especial (o mesmo da caixa no modal). */
function rotuloPermissao(chave) {
  const caixa = Array.from(document.querySelectorAll('#form-perfil input[name="permissoes"]'))
    .find((el) => el.value === chave);
  return caixa ? caixa.parentElement.textContent.trim() : chave;
}

async function alternarPerfil(id) {
  if (!confirm("Confirmar alteração de status deste perfil?")) return;
  try {
    await apiFetch(`/api/perfis/${id}`, { method: "DELETE" });
    carregar();
  } catch (e) {
    alert(e.message);
  }
}
