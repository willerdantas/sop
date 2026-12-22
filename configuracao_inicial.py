"""
Modo de configuracao inicial (banco de dados indisponivel)
----------------------------------------------------------
Se na inicializacao nao for possivel conectar aos bancos (sop e ISIVITA),
a app sobe mesmo assim, em "modo de configuracao": todas as paginas
redirecionam para /configuracao, onde:

1. Na primeira vez, um perfil administrador e aberto SEM senha e o
   usuario e obrigado a criar uma. Como nao ha banco, o hash da senha
   fica no .env (SETUP_ADMIN_SENHA_HASH).
2. Nas vezes seguintes, essa senha e pedida para entrar.
3. Na pagina de configuracao do banco ha uma linha por conexao (principal,
   pacientes, usuarios importados, procedimentos e materiais), cada uma com
   seus botoes "Testar conexao" (nao grava nada) e "Salvar" (grava so aquele
   banco, CIFRADO, no .env e tenta conectar; a app passa a usar o banco na
   hora, sem reiniciar - se a conexao falhar, continua com a anterior).

Com varios processos (ex: gunicorn -w 4), cada processo percebe a mudanca
no .env na proxima requisicao e reconecta sozinho.
"""
import os
from urllib.parse import quote, unquote, urlparse

from cryptography.fernet import Fernet
from dotenv import dotenv_values, set_key
from flask import (
    Blueprint, flash, jsonify, redirect, render_template, request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import db
import seguranca
from config import (
    SCHEMA_VALIDO, ler_integra_schema, ler_materiais_schema, ler_principal_schema,
    ler_procedimentos_schema, ler_url_materiais, ler_url_procedimentos, ler_url_usuarios,
    ler_urls_banco, ler_usuarios_integra,
)
from crypto_utils import cifrar

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Mesmo arquivo que app.py escolhe no load_dotenv: cada ambiente grava na
# sua propria configuracao, nunca na do outro.
_ARQUIVO_ENV = ".env.homolog" if os.environ.get("AMBIENTE", "").strip().lower() == "homolog" else ".env"
ENV_PATH = os.path.join(BASE_DIR, _ARQUIVO_ENV)
SCHEMA_PATH = os.path.join(BASE_DIR, "sql", "schema.sql")
CHAVE_HASH_SENHA = "SETUP_ADMIN_SENHA_HASH"
CHAVES_MONITORADAS = (
    "DATABASE_URL", "DATABASE_SCHEMA", "INTEGRA_DATABASE_URL", "INTEGRA_SCHEMA", "ENCRYPTION_KEY",
    "USUARIOS_DATABASE_URL", "INTEGRA_USUARIOS_SCHEMA", "INTEGRA_USUARIOS_TABELA",
    "PROCEDIMENTOS_DATABASE_URL", "PROCEDIMENTOS_SCHEMA",
    "MATERIAIS_DATABASE_URL", "MATERIAIS_SCHEMA", CHAVE_HASH_SENHA,
)
SENHA_TAMANHO_MINIMO = 8
CAMPOS_CONEXAO = ("host", "porta", "banco", "schema", "usuario", "senha")

# As conexoes da tela Configuracao do Banco (uma linha cada):
# (grupo, titulo, dica, chave da URL no .env, chave do schema no .env)
GRUPOS_BANCO = (
    ("principal", "Principal (SOP)",
     "Banco do próprio sistema de prontuários. Se o banco ou o schema não existirem, são criados com as tabelas ao salvar.",
     "DATABASE_URL", "DATABASE_SCHEMA"),
    ("integra", "Pacientes (ISIVITA)",
     "Sistema hospitalar: unidades, internações, altas, exames e pacientes. Somente leitura.",
     "INTEGRA_DATABASE_URL", "INTEGRA_SCHEMA"),
    ("usuarios", "Usuários importados",
     "Usuários do sistema hospitalar que podem ser importados na tela Usuários (colunas usuario, identificacao e nome). Somente leitura.",
     "USUARIOS_DATABASE_URL", "INTEGRA_USUARIOS_SCHEMA"),
    ("procedimentos", "Procedimentos (SIGTAP)",
     "Banco dos procedimentos (SIGTAP).",
     "PROCEDIMENTOS_DATABASE_URL", "PROCEDIMENTOS_SCHEMA"),
    ("materiais", "Materiais",
     "Banco dos materiais.",
     "MATERIAIS_DATABASE_URL", "MATERIAIS_SCHEMA"),
)
NOMES_GRUPOS = tuple(g[0] for g in GRUPOS_BANCO)

bp = Blueprint("configuracao", __name__, url_prefix="/configuracao")

# Senha da configuracao inicial: no maximo 5 erros a cada 15 minutos por IP.
_limitador_entrar = seguranca.LimitadorMemoria(maximo=5, janela_segundos=15 * 60)

_estado = {
    "ativo": False,          # True = banco indisponivel, app em modo de configuracao
    "erro": None,            # mensagem do ultimo erro de conexao
    "urls_tentadas": None,   # URLs usadas na ultima tentativa de conexao
    "env_snapshot": {},      # valores das CHAVES_MONITORADAS no .env
    "ao_conectar": None,     # callback executado quando o banco fica disponivel
    "app": None,
}


# ---------------------------------------------------------------
# Inicializacao / estado
# ---------------------------------------------------------------
def init_app(app, ao_conectar=None):
    """Registra o modo de configuracao e tenta conectar aos bancos.
    Deve ser chamado ANTES de registrar as demais rotas/before_request."""
    _estado["app"] = app
    _estado["ao_conectar"] = ao_conectar
    _estado["env_snapshot"] = _ler_env_monitorado()
    app.register_blueprint(bp)
    app.before_request(_redirecionar_para_configuracao)
    _conectar_bancos()


def _conectar_bancos():
    """Tenta abrir os pools com as URLs atuais. Liga/desliga o modo de
    configuracao conforme o resultado. Devolve True se conectou."""
    urls = ler_urls_banco()
    schema = ler_integra_schema()
    schema_principal = ler_principal_schema()
    _estado["urls_tentadas"] = _configuracao_conexoes()
    db.definir_banco_usuarios(ler_url_usuarios())
    db.definir_banco_procedimentos(ler_url_procedimentos(), ler_procedimentos_schema())
    db.definir_banco_materiais(ler_url_materiais(), ler_materiais_schema())
    # Cria o banco principal (e o schema) e/ou as tabelas, se faltarem. Se
    # falhar, o substituir_pools abaixo reporta o erro de conexao.
    _, acoes = db.preparar_banco(urls[0], SCHEMA_PATH, schema_principal)
    if acoes:
        print(f"[info] banco principal: {', '.join(acoes)}")
    try:
        db.substituir_pools(*urls, schema, schema_principal)
    except db.BancoIndisponivel as exc:
        # So entra em modo de configuracao se nao houver conexao funcionando
        # (numa reconfiguracao pelo admin, os pools anteriores continuam valendo).
        _estado.update(ativo=not db.pools_ativos(), erro=str(exc))
        print(f"[aviso] banco indisponivel - app em modo de configuracao: {exc}")
        return False

    _estado.update(ativo=False, erro=None)
    app = _estado["app"]
    app.config["DATABASE_URL"], app.config["INTEGRA_DATABASE_URL"] = urls
    app.config["INTEGRA_SCHEMA"] = schema
    if _estado["ao_conectar"]:
        with app.app_context():
            _estado["ao_conectar"]()
    return True


def _configuracao_conexoes():
    """O que, mudando, exige reconectar (comparado em _sincronizar_com_env)."""
    return (ler_urls_banco(), ler_integra_schema(), ler_principal_schema(), ler_url_usuarios(),
            ler_url_procedimentos(), ler_procedimentos_schema(), ler_url_materiais(), ler_materiais_schema())


def _ler_env_monitorado():
    if not os.path.isfile(ENV_PATH):
        return {}
    valores = dotenv_values(ENV_PATH)
    return {chave: valores.get(chave) for chave in CHAVES_MONITORADAS}


def _sincronizar_com_env():
    """Se o .env mudou (por outro processo ou editado a mao), aplica os
    novos valores e tenta conectar de novo caso as URLs tenham mudado."""
    atual = _ler_env_monitorado()
    if atual == _estado["env_snapshot"]:
        return
    _estado["env_snapshot"] = atual
    for chave, valor in atual.items():
        if valor is not None:
            os.environ[chave] = valor
    if _configuracao_conexoes() != _estado["urls_tentadas"]:
        _conectar_bancos()


def _gravar_env(valores, entre_aspas=()):
    """Grava chaves no .env (criando o arquivo se preciso) e no ambiente."""
    if not os.path.isfile(ENV_PATH):
        open(ENV_PATH, "a", encoding="utf-8").close()
    for chave, valor in valores.items():
        # Aspas simples impedem que "$" do hash seja interpretado como
        # variavel pelo docker compose (env_file).
        modo = "always" if chave in entre_aspas else "never"
        set_key(ENV_PATH, chave, valor, quote_mode=modo)
        os.environ[chave] = valor
    _estado["env_snapshot"] = _ler_env_monitorado()


def _hash_senha_admin():
    return os.environ.get(CHAVE_HASH_SENHA) or None


# ---------------------------------------------------------------
# Bloqueio das demais paginas enquanto o banco nao estiver configurado
# ---------------------------------------------------------------
def _redirecionar_para_configuracao():
    if not _estado["ativo"]:
        return None
    _sincronizar_com_env()
    if not _estado["ativo"]:
        return None  # outro processo configurou o banco: segue normal

    endpoint = request.endpoint or ""
    if endpoint == "static" or endpoint.startswith(f"{bp.name}."):
        return None
    if request.path.startswith("/api/"):
        return jsonify({"erro": "banco de dados nao configurado"}), 503
    return redirect(url_for("configuracao.inicio"))


def _sessao_admin_configuracao():
    return session.get("setup_admin") is True


# ---------------------------------------------------------------
# Rotas
# ---------------------------------------------------------------
@bp.route("/")
def inicio():
    if not _estado["ativo"]:
        return redirect(url_for("index"))
    if _hash_senha_admin() is None:
        return redirect(url_for("configuracao.criar_senha"))
    if _sessao_admin_configuracao():
        return redirect(url_for("configuracao.banco"))
    return redirect(url_for("configuracao.entrar"))


@bp.route("/criar-senha", methods=["GET", "POST"])
def criar_senha():
    """Perfil admin aberto sem senha: obriga a criacao de uma."""
    if not _estado["ativo"] or _hash_senha_admin() is not None:
        return redirect(url_for("configuracao.inicio"))

    if request.method == "POST":
        senha = request.form.get("senha", "")
        confirmacao = request.form.get("confirmacao", "")
        if len(senha) < SENHA_TAMANHO_MINIMO:
            flash(f"A senha deve ter pelo menos {SENHA_TAMANHO_MINIMO} caracteres.", "erro")
        elif senha != confirmacao:
            flash("As senhas não conferem.", "erro")
        else:
            _gravar_env(
                {CHAVE_HASH_SENHA: generate_password_hash(senha)},
                entre_aspas=(CHAVE_HASH_SENHA,),
            )
            session.clear()
            session["setup_admin"] = True
            flash("Senha do administrador criada. Agora configure o banco de dados.", "sucesso")
            return redirect(url_for("configuracao.banco"))

    return render_template("configuracao.html", etapa="criar_senha",
                           senha_minima=SENHA_TAMANHO_MINIMO)


@bp.route("/entrar", methods=["GET", "POST"])
def entrar():
    if not _estado["ativo"] or _hash_senha_admin() is None:
        return redirect(url_for("configuracao.inicio"))

    if request.method == "POST":
        ip = seguranca.ip_cliente()
        espera = _limitador_entrar.segundos_bloqueio(ip)
        if espera:
            flash(f"Muitas tentativas. Aguarde {(espera + 59) // 60} minuto(s).", "erro")
            return render_template("configuracao.html", etapa="entrar"), 429
        if check_password_hash(_hash_senha_admin(), request.form.get("senha", "")[:128]):
            _limitador_entrar.limpar(ip)
            session.clear()
            session["setup_admin"] = True
            return redirect(url_for("configuracao.banco"))
        _limitador_entrar.registrar_falha(ip)
        flash("Senha inválida.", "erro")

    return render_template("configuracao.html", etapa="entrar")


@bp.route("/sair")
def sair():
    session.pop("setup_admin", None)
    return redirect(url_for("configuracao.inicio"))


def _sem_acesso_banco(json=False):
    """None se o usuario pode configurar o banco; senao a resposta. Pode:
    - em modo de configuracao (banco indisponivel): o admin de configuracao;
    - com o sistema funcionando: o usuario logado com perfil "admin"."""
    if _estado["ativo"]:
        if _sessao_admin_configuracao():
            return None
        return (jsonify({"erro": "sessao expirada"}), 401) if json else redirect(url_for("configuracao.inicio"))
    if not session.get("usuario_id"):
        return (jsonify({"erro": "sessao expirada"}), 401) if json else redirect(url_for("login", next=request.path))
    if session.get("perfil") != "admin":
        if json:
            return jsonify({"erro": "sem permissao"}), 403
        flash("Voce nao tem permissao para acessar esta pagina.", "erro")
        return redirect(url_for("dashboard"))
    return None


def _conexoes_atuais():
    """{grupo: (url, schema)} da configuracao em uso."""
    url_principal, url_integra = ler_urls_banco()
    return {
        "principal": (url_principal, ler_principal_schema()),
        "integra": (url_integra, ler_integra_schema()),
        "usuarios": (ler_url_usuarios(), ler_usuarios_integra()[0]),
        "procedimentos": (ler_url_procedimentos(), ler_procedimentos_schema()),
        "materiais": (ler_url_materiais(), ler_materiais_schema()),
    }


def _campos_do_grupo(grupo, atuais):
    """Campos de um grupo vindos do formulario, com a senha atual
    reaproveitada se veio em branco (ver _completar_senha)."""
    dados = _campos_do_form(grupo)
    if grupo == "usuarios":
        dados["tabela"] = request.form.get("usuarios_tabela", "").strip()
    _completar_senha(dados, atuais[grupo][0])
    return dados


def _testar_grupo(grupo, dados):
    """Testa a conexao de um grupo SEM gravar nem criar nada. Devolve
    (ok, mensagem)."""
    erro = _validar_campos(dados)
    if erro:
        return False, erro
    url = _montar_url(dados)
    if grupo == "principal":
        erro, aviso = db.diagnosticar_banco_principal(url, dados["schema"])
        if erro:
            return False, erro
        return True, aviso or "Conexão OK: banco, schema e tabelas do sistema encontrados."
    if grupo == "integra":
        erro = db.verificar_schema_integra(url, dados["schema"])
        return (False, erro) if erro else (True, "Conexão OK: schema com as tabelas de pacientes encontrado.")
    if grupo == "usuarios":
        erro = db.verificar_tabela_usuarios_integra(url, dados["schema"], dados["tabela"])
        return (False, erro) if erro else (True, f'Conexão OK: tabela "{dados["schema"]}.{dados["tabela"]}" encontrada.')
    erro = db.verificar_schema(url, dados["schema"])
    return (False, erro) if erro else (True, f'Conexão OK: schema "{dados["schema"]}" encontrado.')


@bp.route("/banco/testar/<grupo>", methods=["POST"])
def testar_banco(grupo):
    """Botao "Testar conexão" de cada banco: usa os valores do formulario
    (ainda nao salvos) e nao grava nada."""
    bloqueio = _sem_acesso_banco(json=True)
    if bloqueio:
        return bloqueio
    if grupo not in NOMES_GRUPOS:
        return jsonify({"erro": "banco desconhecido"}), 404
    ok, mensagem = _testar_grupo(grupo, _campos_do_grupo(grupo, _conexoes_atuais()))
    return jsonify({"ok": ok, "mensagem": mensagem})


@bp.route("/banco", methods=["GET", "POST"])
def banco():
    """Configuracao das conexoes (ver GRUPOS_BANCO), uma por linha. O POST
    salva so o banco do botao "Salvar" clicado (campo "salvar" = grupo; sem
    ele, salva todos): valida os campos, grava no .env e tenta conectar com
    a configuracao nova. O teste de conexao e outro botao (testar_banco)."""
    bloqueio = _sem_acesso_banco()
    if bloqueio:
        return bloqueio
    modo_setup = _estado["ativo"]
    atuais = _conexoes_atuais()
    erros = {}
    if request.method == "POST":
        campos = {grupo: _campos_do_grupo(grupo, atuais) for grupo in NOMES_GRUPOS}
        escolhido = request.form.get("salvar", "")
        if escolhido and escolhido not in NOMES_GRUPOS:
            flash("Banco desconhecido.", "erro")
            return redirect(url_for("configuracao.banco"))
        a_salvar = (escolhido,) if escolhido else NOMES_GRUPOS
        for grupo in a_salvar:
            erro = _validar_campos(campos[grupo])
            if erro:
                erros[grupo] = erro
        if not erros:
            url_principal_antiga = atuais["principal"][0]
            urls = {grupo: _montar_url(campos[grupo]) for grupo in a_salvar}
            if not os.environ.get("ENCRYPTION_KEY"):
                _gravar_env({"ENCRYPTION_KEY": Fernet.generate_key().decode()})
            valores = {}
            for grupo, _titulo, _dica, chave_url, chave_schema in GRUPOS_BANCO:
                if grupo in a_salvar:
                    valores[chave_url] = cifrar(urls[grupo])
                    valores[chave_schema] = campos[grupo]["schema"]
            if "usuarios" in a_salvar:
                valores["INTEGRA_USUARIOS_TABELA"] = campos["usuarios"]["tabela"]
            _gravar_env(valores)
            titulos = dict((g[0], g[1]) for g in GRUPOS_BANCO)
            salvo = f'Banco "{titulos[escolhido]}" salvo.' if escolhido else "Configuração do banco salva."
            if _conectar_bancos():
                if modo_setup or ("principal" in a_salvar and (
                        not _mesmo_banco(urls["principal"], url_principal_antiga)
                        or campos["principal"]["schema"] != atuais["principal"][1])):
                    # Banco (ou schema) principal novo: os usuarios podem ser outros.
                    session.clear()
                    flash(f"{salvo} Entre com seu usuário do sistema.", "sucesso")
                    return redirect(url_for("login"))
                flash(salvo, "sucesso")
            else:
                flash("Configuração salva, mas não foi possível conectar com ela: "
                      f"{_estado['erro']}. "
                      + ("" if modo_setup else "O sistema continua usando a conexão anterior até a próxima reinicialização. ")
                      + "Use \"Testar conexão\" em cada banco para achar o problema.", "erro")
            return redirect(url_for("configuracao.banco"))
    else:
        campos = {}
        for grupo, (url, schema) in atuais.items():
            campos[grupo] = _campos_da_url(url)
            campos[grupo]["schema"] = schema
        campos["usuarios"]["tabela"] = ler_usuarios_integra()[1]

    # As senhas nunca voltam para a pagina.
    for dados in campos.values():
        dados["senha"] = ""
    contexto = dict(campos=campos, erros=erros, modo_setup=modo_setup, grupos_banco=GRUPOS_BANCO)
    if modo_setup:
        return render_template("configuracao.html", etapa="banco",
                               erro_inicial=_estado["erro"], **contexto)
    return render_template("configuracao_banco.html", active_page="configuracao_banco",
                           **contexto)


EXTENSOES_LOGO_PERMITIDAS = ("png", "jpg", "jpeg", "svg", "webp")
PASTA_LOGOS = os.path.join(BASE_DIR, "static", "img")
LOGOS_CONFIGURAVEIS = (
    # (campo do form, nome base do arquivo salvo, chave gravada no .env)
    ("logo_paginas", "logo_paginas", "LOGO_PAGINAS_ARQUIVO"),
    ("logo_carregamento", "logo_carregamento", "LOGO_CARREGAMENTO_ARQUIVO"),
)


def _salvar_logo(arquivo, nome_base, chave_env):
    """Salva o arquivo enviado como static/img/<nome_base>.<ext> (removendo
    uma versao anterior com outra extensao) e grava o nome final gerado em
    chave_env no .env (texto puro - nao e segredo). Devolve a mensagem de
    erro, ou None se deu certo."""
    nome_original = arquivo.filename or ""
    if "." not in nome_original:
        return "Arquivo sem extensão."
    extensao = nome_original.rsplit(".", 1)[1].lower()
    if extensao not in EXTENSOES_LOGO_PERMITIDAS:
        return f"Formato não permitido. Use: {', '.join(EXTENSOES_LOGO_PERMITIDAS)}."

    for extensao_antiga in EXTENSOES_LOGO_PERMITIDAS:
        caminho_antigo = os.path.join(PASTA_LOGOS, f"{nome_base}.{extensao_antiga}")
        if os.path.isfile(caminho_antigo):
            os.remove(caminho_antigo)

    nome_arquivo = f"{nome_base}.{extensao}"
    arquivo.save(os.path.join(PASTA_LOGOS, nome_arquivo))
    _gravar_env({chave_env: nome_arquivo})
    return None


@bp.route("/logos", methods=["POST"])
def logos():
    """Troca a logo das paginas/relatorios e/ou a da tela de carregamento.
    So pelo admin logado (nao faz sentido durante o modo de configuracao,
    antes de haver banco/usuarios)."""
    if _estado["ativo"]:
        return redirect(url_for("configuracao.inicio"))
    if not session.get("usuario_id"):
        return redirect(url_for("login", next=request.path))
    if session.get("perfil") != "admin":
        flash("Voce nao tem permissao para acessar esta pagina.", "erro")
        return redirect(url_for("dashboard"))

    algum_erro = False
    algum_enviado = False
    for campo, nome_base, chave_env in LOGOS_CONFIGURAVEIS:
        arquivo = request.files.get(campo)
        if not arquivo or not arquivo.filename:
            continue
        algum_enviado = True
        erro = _salvar_logo(arquivo, nome_base, chave_env)
        if erro:
            flash(erro, "erro")
            algum_erro = True

    if not algum_enviado:
        flash("Nenhum arquivo selecionado.", "erro")
    elif not algum_erro:
        flash("Logo(s) atualizada(s). Pode levar um restart para refletir em todos os processos.", "sucesso")
    return redirect(url_for("configuracao.banco"))


def _mesmo_banco(url_a, url_b):
    a, b = _campos_da_url(url_a), _campos_da_url(url_b)
    return all(a[c] == b[c] for c in ("host", "porta", "banco"))


def _completar_senha(dados, url_atual):
    """Se a senha veio em branco e servidor, porta e usuario sao os mesmos da
    conexao atual, reaproveita a senha atual."""
    if dados["senha"]:
        return
    atual = _campos_da_url(url_atual)
    if all(dados[c] == atual[c] for c in ("host", "porta", "usuario")):
        try:
            dados["senha"] = unquote(urlparse(url_atual).password or "")
        except ValueError:
            pass


def _validar_campos(dados):
    rotulos = {"host": "servidor", "porta": "porta", "banco": "banco", "schema": "schema",
               "usuario": "usuário"}
    faltando = [rotulo for chave, rotulo in rotulos.items() if not dados[chave]]
    if faltando:
        return "Preencha: " + ", ".join(faltando) + "."
    if not dados["porta"].isdigit():
        return "A porta deve ser um número."
    if not SCHEMA_VALIDO.match(dados["schema"]):
        return "Schema inválido: use apenas letras, números e _ (sem começar por número)."
    if "tabela" in dados:
        if not dados["tabela"]:
            return "Preencha: tabela de usuários."
        if not SCHEMA_VALIDO.match(dados["tabela"]):
            return "Tabela inválida: use apenas letras, números e _ (sem começar por número)."
    return None


def _campos_da_url(url):
    vazio = {"host": "", "porta": "5432", "banco": "", "schema": "", "usuario": "", "senha": ""}
    try:
        partes = urlparse(url)
        porta = str(partes.port or 5432)
    except ValueError:
        return vazio
    if partes.scheme not in ("postgres", "postgresql"):
        return vazio
    return {
        "host": partes.hostname or "",
        "porta": porta,
        "banco": unquote(partes.path.lstrip("/")),
        "schema": "",
        "usuario": unquote(partes.username or ""),
        "senha": "",
    }


def _campos_do_form(prefixo):
    dados = {chave: request.form.get(f"{prefixo}_{chave}", "").strip()
             for chave in CAMPOS_CONEXAO}
    dados["senha"] = request.form.get(f"{prefixo}_senha", "")  # senha sem strip
    return dados


def _montar_url(dados):
    credenciais = quote(dados["usuario"], safe="")
    if dados["senha"]:
        credenciais += ":" + quote(dados["senha"], safe="")
    host = dados["host"]
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # IPv6
    return (f"postgresql://{credenciais}@{host}:{dados['porta']}/"
            f"{quote(dados['banco'], safe='')}")
