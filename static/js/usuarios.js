/**
 * usuarios.js - Criacao e gestao de usuarios do sistema
 *
 * Novo usuario = busca de um usuario especifico no sistema hospitalar:
 * nome e login (identificacao) vem de la; o admin escolhe perfil,
 * unidades e tela inicial. A senha fica em branco e o usuario a cria no
 * primeiro acesso.
 */

let resultadosBuscaIntegra = [];

document.addEventListener("DOMContentLoaded", () => {
  carregar();
  document.getElementById("input-filtro-usuarios").addEventListener("input", renderizarUsuarios);

  document.getElementById("btn-novo-usuario").addEventListener("click", () => {
    const form = document.getElementById("form-usuario");
    form.reset();
    form.querySelector('[name="id"]').value = "";
    form.querySelector('[name="usuario_importado"]').value = "";
    document.getElementById("bloco-busca-usuario-integra").style.display = "";
    document.getElementById("input-busca-usuario-integra").value = "";
    resultadosBuscaIntegra = [];
    mensagemBusca("Busque o usuário a ser importado.");
    document.getElementById("input-login-usuario").disabled = false;
    document.getElementById("campo-resetar-senha").style.display = "none";
    definirModoNovoUsuario("importado");
    document.getElementById("titulo-modal-usuario").textContent = "Novo Usuário";
    abrirModal("modal-usuario");
    document.getElementById("input-busca-usuario-integra").focus();
  });

  document.getElementById("btn-buscar-usuario-integra").addEventListener("click", buscarUsuarioIntegra);
  document.getElementById("btn-usuario-interno").addEventListener("click", () => {
    definirModoNovoUsuario("interno");
    document.getElementById("input-nome-usuario").focus();
  });
  document.getElementById("input-busca-usuario-integra").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      buscarUsuarioIntegra();
    }
  });
  document.getElementById("tbody-busca-usuario-integra").addEventListener("click", (ev) => {
    const botao = ev.target.closest("[data-indice]");
    if (botao) selecionarUsuarioIntegra(resultadosBuscaIntegra[Number(botao.dataset.indice)]);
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

    try {
      if (id) {
        delete dados.usuario_importado;
        if (!dados.senha) delete dados.senha;
        dados.resetar_senha = form.querySelector('[name="resetar_senha"]').checked;
        if (dados.resetar_senha && dados.senha) {
          alert("Informe uma nova senha ou marque \"Resetar senha\", não os dois.");
          return;
        }
        await apiFetch(`/api/usuarios/${id}`, { method: "PUT", body: JSON.stringify(dados) });
      } else {
        delete dados.resetar_senha;
        if (modoNovoUsuario === "interno") {
          // Usuario interno: nao consta no sistema hospitalar.
          delete dados.usuario_importado;
          if (!dados.senha) delete dados.senha;
        } else {
          if (!dados.usuario_importado) {
            alert("Busque e selecione o usuário do sistema hospitalar a ser importado, "
              + "ou clique em \"Criar usuário interno\" se ele não constar lá.");
            return;
          }
          delete dados.senha;
        }
        await apiFetch("/api/usuarios", { method: "POST", body: JSON.stringify(dados) });
      }
      fecharModal("modal-usuario");
      carregar();
    } catch (e) {
      alert(e.message);
    }
  });
});

function mensagemBusca(texto) {
  const tbody = document.getElementById("tbody-busca-usuario-integra");
  tbody.innerHTML = "";
  const tr = document.createElement("tr");
  const td = document.createElement("td");
  td.colSpan = 3;
  td.className = "vazio-estado";
  td.textContent = texto;
  tr.appendChild(td);
  tbody.appendChild(tr);
}

async function buscarUsuarioIntegra() {
  const termo = document.getElementById("input-busca-usuario-integra").value.trim();
  if (termo.length < 3) {
    mensagemBusca("Digite pelo menos 3 letras do login ou do nome.");
    return;
  }
  const botao = document.getElementById("btn-buscar-usuario-integra");
  botao.disabled = true;
  mensagemBusca("Buscando...");
  try {
    resultadosBuscaIntegra = await apiFetch(`/api/usuarios/sistema-hospitalar?q=${encodeURIComponent(termo)}`);
    if (!resultadosBuscaIntegra.length) {
      mensagemBusca("Nenhum usuário encontrado no sistema hospitalar. Se ele não constar lá, crie um usuário interno.");
      return;
    }
    const tbody = document.getElementById("tbody-busca-usuario-integra");
    tbody.innerHTML = "";
    resultadosBuscaIntegra.forEach((r, indice) => {
      const tr = document.createElement("tr");
      const tdNome = document.createElement("td");
      tdNome.textContent = r.nome || "-";
      const tdLogin = document.createElement("td");
      tdLogin.textContent = r.identificacao || "-";
      const tdAcao = document.createElement("td");
      if (r.situacao === "importado") {
        tdAcao.textContent = "Já cadastrado";
      } else if (r.situacao === "login_em_uso") {
        tdAcao.textContent = "Login já usado no SOP";
      } else {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "btn btn-outline btn-sm";
        b.textContent = "Selecionar";
        b.dataset.indice = String(indice);
        tdAcao.appendChild(b);
      }
      tr.append(tdNome, tdLogin, tdAcao);
      tbody.appendChild(tr);
    });
  } catch (e) {
    mensagemBusca("Erro na busca: " + e.message);
  } finally {
    botao.disabled = false;
  }
}

/**
 * "importado": nome/login vem do usuario selecionado na busca (travados),
 * sem senha (criada no primeiro acesso).
 * "interno": usuario que nao consta no sistema hospitalar - nome, login e
 * senha (opcional) digitados; usuario_importado fica vazio.
 */
let modoNovoUsuario = "importado";

function definirModoNovoUsuario(modo) {
  modoNovoUsuario = modo;
  const interno = modo === "interno";
  const form = document.getElementById("form-usuario");
  form.querySelector('[name="usuario_importado"]').value = "";
  const nome = document.getElementById("input-nome-usuario");
  const login = document.getElementById("input-login-usuario");
  nome.value = "";
  login.value = "";
  nome.readOnly = !interno;
  login.readOnly = !interno;
  nome.placeholder = interno ? "" : "Selecione um usuário na busca";
  login.placeholder = interno ? "letras, números, ponto, hífen, _ ou @" : "Selecione um usuário na busca";
  const senha = document.getElementById("input-senha-usuario");
  senha.value = "";
  senha.placeholder = "Em branco: o usuário cria no primeiro acesso";
  document.getElementById("campo-senha-usuario").style.display = interno ? "" : "none";
  document.getElementById("info-tipo-novo-usuario").textContent = interno
    ? "Usuário interno (não consta no sistema hospitalar)."
    : "Selecione um usuário do sistema hospitalar.";
}

function selecionarUsuarioIntegra(r) {
  if (!r) return;
  definirModoNovoUsuario("importado");
  document.getElementById("info-tipo-novo-usuario").textContent = "Usuário do sistema hospitalar selecionado.";
  const form = document.getElementById("form-usuario");
  form.querySelector('[name="usuario_importado"]').value = r.usuario;
  document.getElementById("input-nome-usuario").value = r.nome || r.identificacao;
  document.getElementById("input-login-usuario").value = r.identificacao;
  form.querySelector('[name="perfil"]').focus();
}

let usuariosCarregados = [];

/** Minusculas e sem acentos, para comparar "joão" com "JOAO". */
function normalizarBusca(texto) {
  return String(texto || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().trim();
}

async function carregar() {
  const tbody = document.getElementById("tbody-usuarios");
  try {
    usuariosCarregados = await apiFetch("/api/usuarios");
    renderizarUsuarios();
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Erro ao carregar: ${esc(e.message)}</td></tr>`;
  }
}

/** Mostra os usuarios carregados, filtrados pelo campo de pesquisa: cada
 *  palavra digitada precisa aparecer no nome ou no login. */
function renderizarUsuarios() {
  const tbody = document.getElementById("tbody-usuarios");
  if (!usuariosCarregados.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Nenhum usuário cadastrado.</td></tr>`;
    return;
  }
  const termos = normalizarBusca(document.getElementById("input-filtro-usuarios").value)
    .split(/\s+/).filter(Boolean);
  const lista = usuariosCarregados.filter((u) => {
    const alvo = normalizarBusca(`${u.nome} ${u.login}`);
    return termos.every((t) => alvo.includes(t));
  });
  if (!lista.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="vazio-estado">Nenhum usuário encontrado para esta pesquisa.</td></tr>`;
    return;
  }
  tbody.innerHTML = lista.map((u) => `
      <tr>
        <td><strong>${esc(u.nome)}</strong></td>
        <td>${esc(u.login)}</td>
        <td>${u.usuario_importado
          ? `<span class="badge" title="Usuário ${esc(u.usuario_importado)} do sistema hospitalar">Sistema hospitalar</span>`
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
  form.querySelector('[name="usuario_importado"]').value = "";
  form.querySelector('[name="nome"]').value = usuario.nome || "";
  form.querySelector('[name="login"]').value = usuario.login || "";
  form.querySelector('[name="email"]').value = usuario.email || "";
  form.querySelector('[name="perfil"]').value = usuario.perfil || "operador";
  form.querySelector('[name="tela_inicial"]').value = usuario.tela_inicial || "";
  const unidadeIds = (usuario.unidade_ids || []).map(String);
  form.querySelectorAll('input[name="unidade_ids"]').forEach((el) => {
    el.checked = unidadeIds.includes(el.value);
  });

  document.getElementById("bloco-busca-usuario-integra").style.display = "none";
  document.getElementById("input-nome-usuario").readOnly = false;
  document.getElementById("input-nome-usuario").placeholder = "";
  document.getElementById("campo-senha-usuario").style.display = "";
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
