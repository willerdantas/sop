/**
 * usuarios.js - Criacao e gestao de usuarios do sistema
 */

document.addEventListener("DOMContentLoaded", () => {
  carregar();

  document.getElementById("btn-novo-usuario").addEventListener("click", () => {
    const form = document.getElementById("form-usuario");
    form.reset();
    form.querySelector('[name="id"]').value = "";
    document.getElementById("input-senha-usuario").required = false;
    document.getElementById("input-senha-usuario").placeholder = "Em branco: o usuário cria no primeiro acesso";
    document.getElementById("rotulo-senha-obrig").textContent = "";
    document.getElementById("campo-resetar-senha").style.display = "none";
    document.getElementById("input-login-usuario").disabled = false;
    document.getElementById("titulo-modal-usuario").textContent = "Novo Usuário";
    abrirModal("modal-usuario");
  });

  document.getElementById("form-usuario").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const dados = Object.fromEntries(new FormData(form).entries());
    const id = dados.id;
    delete dados.id;
    delete dados.unidade_ids;
    dados.ativo = true;
    dados.unidade_ids = Array.from(form.querySelectorAll('input[name="unidade_ids"]:checked')).map((el) => Number(el.value));
    if (!dados.tela_inicial) dados.tela_inicial = null;
    if (!dados.senha) delete dados.senha;
    dados.resetar_senha = Boolean(id) && form.querySelector('[name="resetar_senha"]').checked;
    if (dados.resetar_senha && dados.senha) {
      alert("Informe uma nova senha ou marque \"Resetar senha\", não os dois.");
      return;
    }

    try {
      if (id) {
        await apiFetch(`/api/usuarios/${id}`, { method: "PUT", body: JSON.stringify(dados) });
      } else {
        await apiFetch("/api/usuarios", { method: "POST", body: JSON.stringify(dados) });
      }
      fecharModal("modal-usuario");
      carregar();
    } catch (e) {
      alert(e.message);
    }
  });

  document.getElementById("btn-importar-usuarios").addEventListener("click", importarUsuarios);
});

async function importarUsuarios() {
  if (!confirm("Importar os usuários do sistema hospitalar?\n\n"
    + "Os novos entram inativos e com a senha em branco: associe o perfil e ative cada um. "
    + "No primeiro acesso o usuário cria a própria senha.")) return;
  const botao = document.getElementById("btn-importar-usuarios");
  botao.disabled = true;
  try {
    const r = await apiFetch("/api/usuarios/importar-sistema-hospitalar", { method: "POST" });
    let msg = `Usuários no sistema hospitalar: ${r.total_sistema_hospitalar}\n`
      + `Novos importados (inativos): ${r.novos}\n`
      + `Atualizados: ${r.atualizados}`;
    if (r.conflitos.length) {
      msg += `\n\nNão importados - login já usado por um usuário criado no SOP (${r.conflitos.length}):\n`
        + r.conflitos.slice(0, 20).join(", ") + (r.conflitos.length > 20 ? ", ..." : "");
    }
    if (r.ignorados.length) {
      msg += `\n\nIgnorados - duplicados ou longos demais (${r.ignorados.length}):\n`
        + r.ignorados.slice(0, 20).join(", ") + (r.ignorados.length > 20 ? ", ..." : "");
    }
    alert(msg);
    carregar();
  } catch (e) {
    alert("Erro ao importar: " + e.message);
  } finally {
    botao.disabled = false;
  }
}

async function carregar() {
  const tbody = document.getElementById("tbody-usuarios");
  try {
    const lista = await apiFetch("/api/usuarios");
    if (!lista.length) {
      tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Nenhum usuário cadastrado.</td></tr>`;
      return;
    }
    tbody.innerHTML = lista.map((u) => `
      <tr>
        <td><strong>${esc(u.nome)}</strong></td>
        <td>${esc(u.login)}</td>
        <td>${u.integra_usuario
          ? `<span class="badge" title="Usuário ${esc(u.integra_usuario)} do sistema hospitalar">Sistema hospitalar</span>`
          : "SOP"}</td>
        <td>${esc(u.email || "-")}</td>
        <td>${esc(rotuloPerfil(u.perfil))}</td>
        <td>${esc(u.unidade_nome || "-")}</td>
        <td>${u.ativo ? '<span class="badge badge-ok">Ativo</span>' : '<span class="badge badge-pendencia">Inativo</span>'}
            ${u.senha_pendente ? '<span class="badge" title="O usuário cria a senha no próximo acesso">Senha em branco</span>' : ""}</td>
        <td>${esc(u.ultimo_login ? formatarData(u.ultimo_login) : "Nunca acessou")}</td>
        <td class="acoes-linha">
          <button class="btn btn-outline btn-sm" onclick='editarUsuario(${argJs(u)})'>Editar</button>
          ${u.ativo
            ? `<button class="btn btn-perigo btn-sm" onclick="excluirUsuario(${esc(u.id)})">Desativar</button>`
            : `<button class="btn btn-primario btn-sm" onclick="ativarUsuario(${esc(u.id)})">Ativar</button>`}
        </td>
      </tr>
    `).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

function rotuloPerfil(perfil) {
  const mapa = {
    admin: "Administrador", sop: "SOP",
    contas_medicas: "Contas Médicas", operador: "Operador",
  };
  return mapa[perfil] || perfil;
}

function editarUsuario(usuario) {
  const form = document.getElementById("form-usuario");
  form.querySelector('[name="id"]').value = usuario.id;
  form.querySelector('[name="nome"]').value = usuario.nome || "";
  form.querySelector('[name="login"]').value = usuario.login || "";
  form.querySelector('[name="email"]').value = usuario.email || "";
  form.querySelector('[name="perfil"]').value = usuario.perfil || "operador";
  form.querySelector('[name="tela_inicial"]').value = usuario.tela_inicial || "";
  const unidadeIds = (usuario.unidade_ids || []).map(String);
  form.querySelectorAll('input[name="unidade_ids"]').forEach((el) => {
    el.checked = unidadeIds.includes(el.value);
  });

  document.getElementById("input-senha-usuario").value = "";
  document.getElementById("input-senha-usuario").required = false;
  document.getElementById("input-senha-usuario").placeholder = "Deixe em branco para manter a atual";
  document.getElementById("rotulo-senha-obrig").textContent = "";
  form.querySelector('[name="resetar_senha"]').checked = false;
  document.getElementById("campo-resetar-senha").style.display = "flex";
  document.getElementById("input-login-usuario").disabled = true;

  document.getElementById("titulo-modal-usuario").textContent = "Editar Usuário";
  abrirModal("modal-usuario");
}

async function excluirUsuario(id) {
  if (!confirm("Desativar este usuário?")) return;
  try {
    await apiFetch(`/api/usuarios/${id}`, { method: "DELETE" });
    carregar();
  } catch (e) {
    alert(e.message);
  }
}

async function ativarUsuario(id) {
  if (!confirm("Ativar este usuário?")) return;
  try {
    await apiFetch(`/api/usuarios/${id}/ativar`, { method: "POST" });
    carregar();
  } catch (e) {
    alert(e.message);
  }
}
