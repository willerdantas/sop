-- =========================================================
-- Sistema de Fluxo e Controle de Movimentacao de Prontuarios
-- Hospital Municipal - Schema PostgreSQL
-- =========================================================
-- Execute este script no banco Postgres ja existente.
-- Ajuste o schema (CREATE SCHEMA) se desejar isolar as tabelas.
-- =========================================================

-- Extensao para gerar UUID (opcional, aqui usamos SERIAL/IDENTITY)
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------
-- UNIDADES
-- ---------------------------------------------------------
-- NAO sao mais cadastradas/editadas aqui. A partir da integracao com o
-- sistema hospitalar (ISIVITA/SESA), as unidades sao consultadas ao vivo
-- em integrasesa.t_clinica (banco isivitaedb_hm, mesmo servidor Postgres,
-- acessado via INTEGRA_DATABASE_URL). Qualquer coluna "unidade_id" neste
-- schema guarda o isn_clinica desse sistema externo, sem FK local.
CREATE TABLE IF NOT EXISTS unidades (
    id              SERIAL PRIMARY KEY,
    nome            VARCHAR(120) NOT NULL,
    codigo          VARCHAR(20) UNIQUE,
    tipo            VARCHAR(60),
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Complementa as clinicas do sistema hospitalar (t_clinica, somente leitura)
-- com um "tipo" definido manualmente aqui, ja que o cadastro delas nao pode
-- ser alterado no ISIVITA. Uma linha por isn_clinica que tenha tipo definido.
CREATE TABLE IF NOT EXISTS clinicas_tipo (
    isn_clinica     BIGINT PRIMARY KEY,
    tipo            VARCHAR(60),
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------
-- TIPOS DE DIARIA (catalogo: UTI/Enfermaria + se tem acompanhante), usado
-- para calcular automaticamente dias_uti/dias_enfermaria/diaria de
-- acompanhante por competencia a partir da clinica de cada leito do
-- historico de internacao. Diferente de "clinicas_tipo" (classificacao
-- administrativa livre, ja existente).
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS tipos_diaria_clinica (
    id              SERIAL PRIMARY KEY,
    nome            VARCHAR(80) NOT NULL, -- nome do tipo (ja identifica UTI/Enfermaria, ex: "UTI Adulto tipo II sem acompanhante")
    acompanhante    BOOLEAN NOT NULL DEFAULT FALSE,
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    codigo          VARCHAR(20), -- codigo de faturamento da diaria
    codigo_60       VARCHAR(20)  -- substitui "codigo" para paciente com 60 anos ou mais (NULL = usa "codigo")
);

-- Codigos da diaria de acompanhante (uma linha so).
CREATE TABLE IF NOT EXISTS diaria_acompanhante_config (
    id            SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    codigo        VARCHAR(20),
    codigo_60     VARCHAR(20),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Codigos da diaria de Permanencia Maior (tela Clinicas): uma linha so (id = 1).
-- Ela entra nas diarias de internacao da AIH quando as diarias das clinicas
-- com acompanhante passam do dobro da media de permanencia do procedimento.
CREATE TABLE IF NOT EXISTS permanencia_maior_config (
    id            SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    codigo        VARCHAR(20),
    codigo_60     VARCHAR(20),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS clinica_tipo_diaria (
    isn_clinica     BIGINT PRIMARY KEY,
    tipo_diaria_id  INTEGER NOT NULL REFERENCES tipos_diaria_clinica(id),
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Dias de internacao por competencia, contabilizados por tipo de diaria
-- (substitui os campos fixos dias_enfermaria/dias_uti de
-- prontuario_competencia_faturamento); a diaria de acompanhante e somada
-- automaticamente a partir dos tipos marcados com acompanhante = TRUE.
CREATE TABLE IF NOT EXISTS prontuario_competencia_dias_tipo (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia     VARCHAR(20) NOT NULL,
    tipo_diaria_id  INTEGER NOT NULL REFERENCES tipos_diaria_clinica(id),
    dias            INTEGER NOT NULL DEFAULT 0,
    confirmado      BOOLEAN NOT NULL DEFAULT TRUE,  -- caixa de confirmacao na analise (FALSE = deduzido)
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, tipo_diaria_id)
);

-- Quantidade de cada exame no Resumo de Exames por competencia (contagem
-- calculada a partir do historico, com opcao de ajuste manual na analise
-- de Contas Medicas).
CREATE TABLE IF NOT EXISTS prontuario_competencia_exame_quantidade (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia     VARCHAR(20) NOT NULL,
    isn_exame       BIGINT NOT NULL,
    quantidade      INTEGER NOT NULL DEFAULT 0,
    -- TRUE = exame inserido manualmente no Resumo de Exames ("Inserir Exame")
    inserido        BOOLEAN NOT NULL DEFAULT FALSE,
    inserido_por    INTEGER,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, isn_exame)
);

-- Quantidade de cada palavra-chave no Resumo de Prescrição por competencia
-- (contagem calculada a partir dos itens de prescricao classificados, com
-- opcao de ajuste manual na analise de Contas Medicas).
CREATE TABLE IF NOT EXISTS prontuario_competencia_prescricao_quantidade (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia     VARCHAR(20) NOT NULL,
    palavra_chave_id INTEGER NOT NULL REFERENCES palavras_chave_prescricao(id),
    quantidade      INTEGER NOT NULL DEFAULT 0,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, palavra_chave_id)
);

-- Ajuste manual do CID (principal/secundario/terciario) de um prontuario,
-- sobrepondo o que vem do relatorio de alta (t_internacao_alta) mais
-- recente no sistema hospitalar. isn_cid10 referencia t_cid10 la, nao ha
-- FK local (banco externo).
CREATE TABLE IF NOT EXISTS prontuario_cid (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    tipo            VARCHAR(20) NOT NULL, -- principal | secundario | terciario
    isn_cid10       BIGINT NOT NULL,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, tipo)
);

-- AIHs do prontuario informadas em Analisar (Contas Medicas): varias por
-- prontuario, cada uma com numero e periodo proprios (sem alta = ate a alta
-- do prontuario). A analise e o resumo sao separados por AIH, pelo periodo.
-- Cadastros > AIH: listas dos campos Especialidade, Carater de Atendimento
-- e Motivo da Saida da AIH (Analisar, Contas Medicas).
CREATE TABLE IF NOT EXISTS aih_cadastro_itens (
    id            SERIAL PRIMARY KEY,
    tipo          VARCHAR(30) NOT NULL CHECK (tipo IN ('especialidade', 'carater_atendimento', 'motivo_saida')),
    codigo        VARCHAR(10),
    descricao     VARCHAR(150) NOT NULL,
    ativo         BOOLEAN NOT NULL DEFAULT TRUE,  -- desativado: some das listas, fica nas AIHs que ja usam
    criado_em     TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_aih_cadastro_itens_descricao ON aih_cadastro_itens (tipo, lower(descricao));
CREATE UNIQUE INDEX IF NOT EXISTS uq_aih_cadastro_itens_codigo ON aih_cadastro_itens (tipo, codigo) WHERE codigo IS NOT NULL;
-- Cadastros > AIH > Logradouro: nome (Rua, Avenida...) e codigo de cada
-- isn_tipo_logradouro de t_internacao (sistema hospitalar). Usado no
-- Logradouro do endereco do paciente em Analisar (Contas Medicas).
CREATE TABLE IF NOT EXISTS aih_tipos_logradouro (
    isn_tipo_logradouro BIGINT PRIMARY KEY,   -- t_internacao.isn_tipo_logradouro
    logradouro          VARCHAR(30),
    codigo              VARCHAR(10),
    usuario_id          INTEGER,
    atualizado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS prontuario_aihs (
    id              SERIAL PRIMARY KEY,
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    numero          VARCHAR(13) NOT NULL CHECK (numero ~ '^[0-9]+$'),
    data_internacao DATE NOT NULL,
    data_alta       DATE CHECK (data_alta IS NULL OR data_alta >= data_internacao),
    -- Procedimentos solicitado e realizado (opcionais): codigo SIGTAP e nome.
    proc_solicitado_codigo VARCHAR(10),
    proc_solicitado_nome   VARCHAR(255),
    proc_realizado_codigo  VARCHAR(10),
    proc_realizado_nome    VARCHAR(255),
    -- Itens de Cadastros > AIH (opcionais).
    especialidade_id       INTEGER REFERENCES aih_cadastro_itens(id),
    carater_atendimento_id INTEGER REFERENCES aih_cadastro_itens(id),
    motivo_saida_id        INTEGER REFERENCES aih_cadastro_itens(id),
    cid_principal_isn      INTEGER,  -- isn_cid10 (NULL = CID principal da internacao)
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    UNIQUE (prontuario_id, numero)
);
CREATE INDEX IF NOT EXISTS idx_prontuario_aihs_prontuario ON prontuario_aihs (prontuario_id, data_internacao);

-- AIH unica (modelo antigo, substituido por prontuario_aihs; mantida so
-- para a migracao em sql/migracoes.sql). Datas NULL = as do prontuario.
CREATE TABLE IF NOT EXISTS prontuario_aih (
    prontuario_id   INTEGER PRIMARY KEY REFERENCES prontuarios(id) ON DELETE CASCADE,
    numero          VARCHAR(13) CHECK (numero ~ '^[0-9]+$'),
    data_internacao DATE,
    data_alta       DATE,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Medicos responsaveis informados em Analisar (Contas Medicas). O nome e o
-- CRM sao copiados do sistema hospitalar (t_profissional) ao salvar.
CREATE TABLE IF NOT EXISTS prontuario_responsaveis (
    prontuario_id    INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    tipo             VARCHAR(20) NOT NULL CHECK (tipo IN ('solicitante','responsavel','autorizador')),
    isn_profissional BIGINT,           -- NULL = apagado de proposito (sem padrao)
    nome             VARCHAR(200),
    conselho         VARCHAR(30),
    numero_conselho  VARCHAR(30),
    atualizado_em    TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, tipo)
);

-- ---------------------------------------------------------
-- PALAVRAS-CHAVE DE PRESCRICAO (tabela "itens_prescricao_catalogo" original
-- aproveitada e reaproveitada aqui): qualquer item de prescricao
-- (t_prescricao_pep_item.dsc_prescricao) cujo texto CONTENHA uma destas
-- palavras (sem diferenciar maiusculas/minusculas) e sinalizado para
-- faturamento na analise de Contas Medicas e so esses itens saem no
-- relatorio de auditoria.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS palavras_chave_prescricao (
    id              SERIAL PRIMARY KEY,
    palavra         VARCHAR(2000) NOT NULL UNIQUE,
    codigo          VARCHAR(30),
    ativo           BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_palavras_chave_prescricao_ativo ON palavras_chave_prescricao (ativo, palavra);

-- ---------------------------------------------------------
-- PALAVRAS-CHAVE DE EVOLUCAO: palavra + conselho do profissional (ex.:
-- CREFITO, CRM). Na analise de Contas Medicas as evolucoes sao filtradas
-- primeiro pelo conselho do autor e so as desse conselho tem o texto
-- procurado pela palavra (palavra inteira, sem diferenciar maiusculas);
-- as encontradas sao destacadas.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS palavras_chave_evolucao (
    id              SERIAL PRIMARY KEY,
    palavra         VARCHAR(200) NOT NULL,
    conselho        VARCHAR(30) NOT NULL,
    codigo          VARCHAR(30),
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (palavra, conselho)
);

-- Ajuste manual da quantidade no Resumo de Evolução por competencia, uma
-- linha por palavra-chave de evolucao encontrada.
CREATE TABLE IF NOT EXISTS prontuario_competencia_evolucao_quantidade (
    prontuario_id    INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia      VARCHAR(20) NOT NULL,
    palavra_chave_id INTEGER NOT NULL REFERENCES palavras_chave_evolucao(id),
    quantidade       INTEGER NOT NULL DEFAULT 0 CHECK (quantidade >= 0),
    atualizado_em    TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, palavra_chave_id)
);

-- ---------------------------------------------------------
-- PERFIS (controle de acesso por pagina, gerenciavel via tela Perfis)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS perfis (
    id          SERIAL PRIMARY KEY,
    nome        VARCHAR(60) UNIQUE NOT NULL,  -- valor armazenado em usuarios.perfil
    protegido   BOOLEAN NOT NULL DEFAULT FALSE, -- admin: nao pode ser editado/inativado
    ativo       BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em   TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS perfil_paginas (
    perfil_id   INTEGER NOT NULL REFERENCES perfis(id) ON DELETE CASCADE,
    pagina      VARCHAR(40) NOT NULL,
    PRIMARY KEY (perfil_id, pagina)
);

INSERT INTO perfis (nome, protegido, ativo) VALUES
    ('admin', TRUE, TRUE),
    ('operador', FALSE, TRUE),
    ('sop', FALSE, TRUE),
    ('contas_medicas', FALSE, TRUE)
ON CONFLICT (nome) DO NOTHING;

INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT id, pagina FROM perfis,
    unnest(ARRAY['dashboard','unidade','sop','contas_medicas','nac','pendencias','painel','clinicas','profissionais']) AS pagina
WHERE nome IN ('admin', 'sop', 'contas_medicas')
ON CONFLICT DO NOTHING;

INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT id, 'unidade' FROM perfis WHERE nome = 'operador'
ON CONFLICT DO NOTHING;

-- Perfis de Contas Medicas (faturista, auditor_c_med) e supervisor: o codigo
-- ja trata esses nomes de perfil (PERFIS_SEM_RESTRICAO_UNIDADE,
-- PERFIS_SEM_RESTRICAO_FATURAMENTO, botoes de analise). So entram aqui (banco
-- novo) - em producao/homologacao cada hospital ajusta paginas/sessoes pela
-- tela Perfis, e isso nao deve ser sobrescrito a cada restart.
INSERT INTO perfis (nome, protegido, ativo) VALUES
    ('faturista', FALSE, TRUE),
    ('auditor_c_med', FALSE, TRUE),
    ('supervisor', FALSE, TRUE)
ON CONFLICT (nome) DO NOTHING;

INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT id, pagina FROM perfis,
    unnest(ARRAY['dashboard','contas_medicas','nac','pendencias','painel',
                 'pacientes_internados','painel_monitoramento_contas_medicas']) AS pagina
WHERE nome IN ('faturista', 'auditor_c_med', 'supervisor')
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------
-- SESSOES PERMITIDAS (controle de acesso por secao dentro de uma pagina,
-- ex: Contas Medicas tem secoes Aguardando/Contas/Faturamento/Auditoria/
-- Faturados/Arquivado; gerenciavel via tela Perfis). Um perfil sem NENHUMA
-- linha aqui para uma pagina que ele ja acessa continua vendo todas as
-- secoes dela normalmente (ver backfill abaixo) - so fica restrito quando
-- um admin salva explicitamente um subconjunto pela tela Perfis.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS perfil_sessoes (
    perfil_id   INTEGER NOT NULL REFERENCES perfis(id) ON DELETE CASCADE,
    sessao      VARCHAR(40) NOT NULL,
    PRIMARY KEY (perfil_id, sessao)
);

-- Perfis que ja tem acesso a pagina contas_medicas comecam com acesso a
-- todas as sessoes dela, para nao quebrar quem ja usava a pagina antes das
-- sessoes existirem.
INSERT INTO perfil_sessoes (perfil_id, sessao)
SELECT DISTINCT pp.perfil_id, s.sessao
FROM perfil_paginas pp
CROSS JOIN unnest(ARRAY['aguardando','contas','faturamento','auditoria','faturados','arquivado']) AS s(sessao)
WHERE pp.pagina = 'contas_medicas'
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------
-- PERMISSOES ESPECIAIS por perfil (tela Perfis), alem de paginas e sessoes.
-- Ex: "alterar_responsavel" = pode trocar o usuario responsavel por um
-- prontuario nas etapas de Contas Medicas. O perfil admin tem todas.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS perfil_permissoes (
    perfil_id   INTEGER NOT NULL REFERENCES perfis(id) ON DELETE CASCADE,
    permissao   VARCHAR(40) NOT NULL,
    PRIMARY KEY (perfil_id, permissao)
);

-- ---------------------------------------------------------
-- USUARIOS
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS usuarios (
    id              SERIAL PRIMARY KEY,
    nome            VARCHAR(150) NOT NULL,
    login           VARCHAR(60) UNIQUE NOT NULL,
    email           VARCHAR(150),
    senha_hash      VARCHAR(255) NOT NULL,
    perfil          VARCHAR(30) NOT NULL DEFAULT 'operador',  -- admin, sop, contas_medicas, operador
    unidade_id      INTEGER,                -- isn_clinica (integrasesa.t_clinica), sem FK local
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW(),
    ultimo_login    TIMESTAMP,
    tela_inicial    VARCHAR(50)             -- chave de PAGINAS_SELECIONAVEIS; NULL = escolhe automaticamente
);

ALTER TABLE usuarios DROP CONSTRAINT IF EXISTS usuarios_unidade_id_fkey;
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS tela_inicial VARCHAR(50);

-- ---------------------------------------------------------
-- USUARIO x UNIDADES (um usuario pode estar vinculado a mais de uma
-- unidade; a tela "Unidade" mostra prontuarios/pendencias de todas as
-- unidades vinculadas). unidade_id segue o mesmo esquema de sinal usado
-- em prontuarios/pendencias (positivo = isn_clinica do sistema
-- hospitalar, negativo = id da tabela local "unidades"). Substitui o uso
-- do antigo usuarios.unidade_id (mantido na tabela so por compatibilidade,
-- nao e mais lido/gravado pela aplicacao).
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS usuario_unidades (
    usuario_id      INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
    unidade_id      INTEGER NOT NULL,
    PRIMARY KEY (usuario_id, unidade_id)
);

CREATE INDEX IF NOT EXISTS idx_usuario_unidades_unidade ON usuario_unidades(unidade_id);

-- ---------------------------------------------------------
-- TIPOS DE PENDENCIA (catalogo de inconsistencias possiveis)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS tipos_pendencia (
    id              SERIAL PRIMARY KEY,
    descricao       VARCHAR(150) NOT NULL,
    setor_responsavel VARCHAR(60),          -- SOP, Contas Medicas, Unidade, Medico
    criticidade     VARCHAR(20) DEFAULT 'media', -- baixa, media, alta
    ativo           BOOLEAN NOT NULL DEFAULT TRUE
);

-- ---------------------------------------------------------
-- PRONTUARIOS FISICOS
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS prontuarios (
    id              SERIAL PRIMARY KEY,
    numero_prontuario  VARCHAR(30) NOT NULL,  -- repete entre internacoes do mesmo paciente (ver migracoes.sql)
    paciente_nome      VARCHAR(200) NOT NULL,
    paciente_matricula VARCHAR(30),
    unidade_id         INTEGER,              -- isn_clinica (integrasesa.t_clinica), sem FK local
    data_internacao    DATE,
    data_alta          DATE,
    status_atual       VARCHAR(30) NOT NULL DEFAULT 'unidade',
        -- unidade | sop | contas_medicas | pronto_faturamento | auditoria | conferencia_nota | digitacao | finalizado | nac | nao_faturado
    prioridade         VARCHAR(10) NOT NULL DEFAULT 'normal', -- normal, urgente
    localizacao_fisica VARCHAR(120),          -- prateleira/armario/setor onde esta fisicamente
    integra_isn_internacao_leito BIGINT UNIQUE, -- isn_internacao_leito de origem (altas ISIVITA), evita reimportar
    destino             VARCHAR(60), -- dsc_destino da alta no sistema hospitalar (Residencia, Obito, etc.)
    recebido_contas_medicas_em TIMESTAMP, -- confirmacao de entrega ao chegar em contas_medicas (null = aguardando)
    recebido_contas_medicas_usuario_id INTEGER REFERENCES usuarios(id), -- quem confirmou a entrega
    recebido_unidade_em TIMESTAMP, -- confirmacao de entrega ao chegar na unidade vindo do SOP (null = aguardando)
    recebido_nac_em     TIMESTAMP, -- confirmacao de entrega ao chegar no NAC, vindo do arquivamento (null = aguardando)
    dias_enfermaria     INTEGER, -- dias de internacao em enfermaria p/ faturamento (null = usar somatorio calculado)
    dias_uti            INTEGER, -- dias de internacao em UTI p/ faturamento (null = usar somatorio calculado)
    diaria_acompanhante INTEGER, -- dias de diaria de acompanhante p/ faturamento (null = usar somatorio calculado)
    auditoria_analisado_em TIMESTAMP, -- quando alguem clicou Analisar estando em auditoria
    auditoria_analisado_usuario_id INTEGER REFERENCES usuarios(id), -- quem analisou em auditoria
    conferencia_nota_analisado_em TIMESTAMP, -- quando alguem clicou Analisar estando em conferencia de nota
    conferencia_nota_analisado_usuario_id INTEGER REFERENCES usuarios(id), -- quem analisou em conferencia de nota
    criado_em          TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);

ALTER TABLE prontuarios DROP CONSTRAINT IF EXISTS prontuarios_unidade_id_fkey;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS integra_isn_internacao_leito BIGINT UNIQUE;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS integra_isn_internacao BIGINT; -- isn_internacao (ver migracoes.sql)
CREATE INDEX IF NOT EXISTS idx_prontuarios_isn_internacao ON prontuarios(integra_isn_internacao);
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS destino VARCHAR(60);
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_contas_medicas_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_contas_medicas_usuario_id INTEGER REFERENCES usuarios(id);
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_unidade_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_nac_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS dias_enfermaria INTEGER;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS dias_uti INTEGER;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS diaria_acompanhante INTEGER;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS auditoria_analisado_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS auditoria_analisado_usuario_id INTEGER REFERENCES usuarios(id);
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS conferencia_nota_analisado_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS conferencia_nota_analisado_usuario_id INTEGER REFERENCES usuarios(id);
-- Endereco do paciente editado no SOP (senao vale o de t_internacao; ver migracoes.sql).
ALTER TABLE prontuarios
    ADD COLUMN IF NOT EXISTS end_cep           VARCHAR(8),   -- so digitos
    ADD COLUMN IF NOT EXISTS end_logradouro    VARCHAR(30),  -- tipo: Rua, Avenida... (so no SOP)
    ADD COLUMN IF NOT EXISTS end_endereco      VARCHAR(200),
    ADD COLUMN IF NOT EXISTS end_numero        VARCHAR(20),
    ADD COLUMN IF NOT EXISTS end_complemento   VARCHAR(100),
    ADD COLUMN IF NOT EXISTS end_bairro        VARCHAR(100),
    ADD COLUMN IF NOT EXISTS end_municipio     VARCHAR(100),
    ADD COLUMN IF NOT EXISTS end_uf            CHAR(2),
    ADD COLUMN IF NOT EXISTS end_atualizado_em TIMESTAMP;  -- preenchido = editado no SOP

-- Prontuarios ja existentes na unidade antes desta coluna existir nao vieram
-- de um envio do SOP aguardando confirmacao: marca como ja recebidos.
UPDATE prontuarios SET recebido_unidade_em = atualizado_em
    WHERE status_atual = 'unidade' AND recebido_unidade_em IS NULL;

CREATE INDEX IF NOT EXISTS idx_prontuarios_status ON prontuarios(status_atual);
CREATE INDEX IF NOT EXISTS idx_prontuarios_unidade ON prontuarios(unidade_id);

-- ---------------------------------------------------------
-- MOVIMENTACOES (log de fluxo do prontuario entre setores)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS movimentacoes (
    id              SERIAL PRIMARY KEY,
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    origem          VARCHAR(30) NOT NULL,
    destino         VARCHAR(30) NOT NULL,
    usuario_id      INTEGER REFERENCES usuarios(id),
    observacao      TEXT,
    data_movimentacao TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mov_prontuario ON movimentacoes(prontuario_id);

-- ---------------------------------------------------------
-- PENDENCIAS / INCONSISTENCIAS
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS pendencias (
    id                  SERIAL PRIMARY KEY,
    prontuario_id       INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    tipo_pendencia_id   INTEGER REFERENCES tipos_pendencia(id),
    descricao           TEXT NOT NULL,
    profissional        VARCHAR(150),        -- profissional responsavel/envolvido na inconsistencia
    data_ocorrencia     DATE,                -- data do fato que originou a pendencia
    unidade_id          INTEGER,             -- isn_clinica (integrasesa.t_clinica); paciente pode passar por varias
    status              VARCHAR(20) NOT NULL DEFAULT 'aberta',  -- aberta, em_analise, resolvida
    usuario_abertura_id INTEGER REFERENCES usuarios(id),
    usuario_resolucao_id INTEGER REFERENCES usuarios(id),
    data_abertura        TIMESTAMP NOT NULL DEFAULT NOW(),
    data_resolucao        TIMESTAMP
);

-- Migracao para bancos ja criados antes destes campos existirem
ALTER TABLE pendencias ADD COLUMN IF NOT EXISTS profissional VARCHAR(150);
ALTER TABLE pendencias ADD COLUMN IF NOT EXISTS data_ocorrencia DATE;
ALTER TABLE pendencias ADD COLUMN IF NOT EXISTS unidade_id INTEGER;
ALTER TABLE pendencias DROP CONSTRAINT IF EXISTS pendencias_unidade_id_fkey;

-- ---------------------------------------------------------
-- PROFISSIONAIS (medicos, enfermeiros, etc. envolvidos no atendimento)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS profissionais (
    id              SERIAL PRIMARY KEY,
    nome            VARCHAR(150) NOT NULL,
    categoria       VARCHAR(60) NOT NULL,   -- Medico, Enfermeiro, Tecnico de Enfermagem, etc.
    conselho        VARCHAR(20),            -- CRM, COREN, CREFITO, CRF, CRN, CRP, CRESS...
    numero_conselho VARCHAR(30),
    uf_conselho     VARCHAR(2),
    telefone        VARCHAR(20),
    email           VARCHAR(150),
    isn_profissional BIGINT,                -- isn_profissional no sistema hospitalar (ISIVITA), quando houver
    cbo             VARCHAR(20),            -- Classificacao Brasileira de Ocupacoes
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);

ALTER TABLE profissionais ADD COLUMN IF NOT EXISTS isn_profissional BIGINT;
ALTER TABLE profissionais ADD COLUMN IF NOT EXISTS cbo VARCHAR(20);

CREATE INDEX IF NOT EXISTS idx_pendencias_prontuario ON pendencias(prontuario_id);
CREATE INDEX IF NOT EXISTS idx_pendencias_status ON pendencias(status);

-- ---------------------------------------------------------
-- PROCEDIMENTOS (catalogo SIGTAP e procedimentos incluidos em um prontuario)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS procedimentos_sigtap (
    id              SERIAL PRIMARY KEY,
    codigo          VARCHAR(20) NOT NULL UNIQUE,  -- codigo SIGTAP, ex: 0301010015
    descricao       VARCHAR(255) NOT NULL,
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS prontuario_procedimentos (
    id              SERIAL PRIMARY KEY,
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    procedimento_id INTEGER REFERENCES procedimentos_sigtap(id),  -- legado (catalogo antigo)
    codigo_sigtap   VARCHAR(10),   -- codigo na Tabela Unificada SIGTAP
    descricao_sigtap VARCHAR(255), -- nome do procedimento na SIGTAP ao incluir
    quantidade      INTEGER NOT NULL DEFAULT 1,
    usuario_id      INTEGER REFERENCES usuarios(id),
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW(),
    competencia     VARCHAR(7),  -- 'AAAA-MM' da data (competencia da SIGTAP usada ao incluir)
    tipo            VARCHAR(10) NOT NULL DEFAULT 'geral',  -- cirurgico, clinico ou geral (secao na tela Analisar)
    data            DATE  -- data do procedimento: define a AIH (periodo) em que ele entra
);

CREATE INDEX IF NOT EXISTS idx_prontuario_procedimentos_prontuario ON prontuario_procedimentos(prontuario_id);

ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS competencia VARCHAR(7);
UPDATE prontuario_procedimentos SET competencia = to_char(criado_em, 'YYYY-MM') WHERE competencia IS NULL;
-- Data do procedimento (define a AIH em que ele entra). Os lancados antes
-- recebem o 1o dia da competencia em que estavam.
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS data DATE;
UPDATE prontuario_procedimentos
   SET data = CASE WHEN competencia ~ '^[0-9]{4}-[0-9]{2}$' THEN to_date(competencia || '-01', 'YYYY-MM-DD')
                   ELSE criado_em::date END
 WHERE data IS NULL;

-- ---------------------------------------------------------
-- DIAS DE INTERNACAO POR COMPETENCIA (faturamento mes a mes de
-- internacoes longas, que atravessam mais de uma competencia)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS prontuario_competencia_faturamento (
    prontuario_id       INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia         VARCHAR(20) NOT NULL,  -- chave do bloco da analise (AIH<id>, INTERNACAO ou FORA)
    dias_enfermaria      INTEGER,
    dias_uti             INTEGER,
    diaria_acompanhante  INTEGER,  -- ajustada na analise de Contas Medicas (NULL = soma dos tipos com acompanhante)
    permanencia_maior    INTEGER,  -- ajustada na analise (NULL = calculada: acompanhante acima de 2x a media)
    acompanhante_confirmado      BOOLEAN NOT NULL DEFAULT TRUE,
    permanencia_maior_confirmado BOOLEAN NOT NULL DEFAULT TRUE,
    atualizado_em        TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia)
);

-- ---------------------------------------------------------
-- ANALISES DE PRONTUARIO (sessoes de analise no SOP e em Contas Medicas,
-- para o painel de monitoramento: quem esta analisando e quem ja analisou)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS analises_prontuario (
    id              SERIAL PRIMARY KEY,
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    usuario_id      INTEGER REFERENCES usuarios(id),
    etapa           VARCHAR(20) NOT NULL,   -- sop, contas_medicas
    data_inicio     TIMESTAMP NOT NULL DEFAULT NOW(),
    data_fim        TIMESTAMP               -- null = analise ainda em andamento
);

CREATE INDEX IF NOT EXISTS idx_analises_prontuario_prontuario ON analises_prontuario(prontuario_id);
CREATE INDEX IF NOT EXISTS idx_analises_prontuario_abertas ON analises_prontuario(prontuario_id, etapa) WHERE data_fim IS NULL;

-- ---------------------------------------------------------
-- EXAME CLASSIFICACAO (classificacao manual dos exames do ISIVITA por
-- isn_exame, importada de exame_classificacao.csv - usada para agrupar o
-- Resumo de Exames nas paginas de analise por classificacao, nao por nome)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS exame_classificacao (
    isn_exame           BIGINT PRIMARY KEY,
    classificacao       VARCHAR(60) NOT NULL,
    dat_classificacao   TIMESTAMP
);

-- ---------------------------------------------------------
-- EXAMES DO RELATORIO: exames (isn_exame de t_exame no sistema hospitalar)
-- marcados na tela Exames: so eles entram no Resumo de Exames e nos
-- relatorios de Contas Medicas - ver exames_para_resumo em app.py.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS exame_relatorio (
    isn_exame   BIGINT PRIMARY KEY,
    marcado_por INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    marcado_em  TIMESTAMP NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------
-- Trigger simples para atualizar atualizado_em em prontuarios
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION trg_set_atualizado_em()
RETURNS TRIGGER AS $$
BEGIN
    NEW.atualizado_em = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS set_atualizado_em ON prontuarios;
CREATE TRIGGER set_atualizado_em
    BEFORE UPDATE ON prontuarios
    FOR EACH ROW
    EXECUTE FUNCTION trg_set_atualizado_em();

-- ---------------------------------------------------------
-- Dados iniciais (seed) - ajuste conforme a realidade do hospital
-- ---------------------------------------------------------
INSERT INTO tipos_pendencia (descricao, setor_responsavel, criticidade) VALUES
    ('Falta assinatura medica', 'Unidade', 'alta'),
    ('Prescricao incompleta', 'Unidade', 'media'),
    ('Falta laudo de exame', 'SOP', 'media'),
    ('Divergencia de procedimento faturado', 'Contas Medicas', 'alta'),
    ('Folha de evolucao faltante', 'SOP', 'media'),
    ('Guia de autorizacao ausente', 'Contas Medicas', 'alta')
ON CONFLICT DO NOTHING;

-- Usuario admin padrao (login: admin / senha definida via app.py seed_admin)
-- A senha eh gerada por hash no primeiro start da aplicacao (ver README).

-- CNS e CBO dos profissionais, informados na tela Profissionais (o cadastro
-- em si vem do sistema hospitalar, so leitura; isn_profissional e o
-- t_profissional.isn_usuario de la, sem FK local).
CREATE TABLE IF NOT EXISTS profissionais_complemento (
    isn_profissional BIGINT PRIMARY KEY,
    cns              VARCHAR(15) CHECK (cns ~ '^[0-9]{15}$'),
    cbo              VARCHAR(6) CHECK (cbo ~ '^[0-9A-Z]{6}$'),
    atualizado_em    TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Profissional que realizou o procedimento (obrigatorio ao incluir; itens
-- antigos ficam sem). Nome e conselho sao copiados do sistema hospitalar;
-- CNS e CBO vem sempre de profissionais_complemento.
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS isn_profissional BIGINT;
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_nome VARCHAR(200);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_conselho VARCHAR(30);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_num_conselho VARCHAR(30);
-- Anestesista do Procedimento Cirurgico (opcional; o profissional dessa secao
-- e o cirurgiao). Mesma regra: nome/conselho copiados, CNS/CBO do complemento.
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS isn_anestesista BIGINT;
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_nome VARCHAR(200);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_conselho VARCHAR(30);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_num_conselho VARCHAR(30);

-- Varios CBOs por profissional (a coluna profissionais_complemento.cbo
-- ficou sem uso). O procedimento guarda o CBO escolhido.
CREATE TABLE IF NOT EXISTS profissionais_cbo (
    isn_profissional BIGINT NOT NULL,
    cbo              VARCHAR(6) NOT NULL CHECK (cbo ~ '^[0-9A-Z]{6}$'),
    criado_em        TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (isn_profissional, cbo)
);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_cbo VARCHAR(6);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_cbo VARCHAR(6);

-- Quebra por competencia (caixa nos cadastros, desmarcada por padrao): o
-- item marcado sai em uma linha por mes dentro da AIH. Ajustes de cada mes
-- nas tabelas prontuario_competencia_*, com a chave "<bloco>@AAAA-MM".
ALTER TABLE tipos_diaria_clinica ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE diaria_acompanhante_config ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE palavras_chave_prescricao ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE palavras_chave_evolucao ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE exame_relatorio ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
-- Resumo de Prescricao: palavra-chave incluida manualmente (botao "Incluir").
ALTER TABLE prontuario_competencia_prescricao_quantidade ADD COLUMN IF NOT EXISTS inserido BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE prontuario_competencia_prescricao_quantidade ADD COLUMN IF NOT EXISTS inserido_por INTEGER;

-- OPMS utilizadas no prontuario (Analisar de Contas Medicas, abaixo de
-- Procedimentos). Dados buscados pelo lote no banco de materiais e
-- conferidos/editados antes de incluir. A data de utilizacao define a AIH.
CREATE TABLE IF NOT EXISTS prontuario_opms (
    id              SERIAL PRIMARY KEY,
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    data_utilizacao DATE NOT NULL,
    lote            VARCHAR(60) NOT NULL,
    produto         VARCHAR(255) NOT NULL,
    codigo          VARCHAR(30) NOT NULL,
    validade        DATE NOT NULL,
    cnpj            VARCHAR(18) NOT NULL,
    fornecedor      VARCHAR(255) NOT NULL,
    nota_fiscal     VARCHAR(30),
    serie           VARCHAR(10),
    emissao         DATE,
    usuario_id      INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_prontuario_opms_prontuario ON prontuario_opms (prontuario_id, data_utilizacao);

-- Procedimentos Especiais: so os exames/prescricoes desmarcados (o padrao e
-- confirmado); saem das contagens da analise e dos relatorios.
CREATE TABLE IF NOT EXISTS prontuario_especiais_desmarcados (
    prontuario_id INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    tipo          VARCHAR(12) NOT NULL CHECK (tipo IN ('exame','prescricao')),
    chave         VARCHAR(80) NOT NULL,   -- exame: "isn_exame|data/hora"; prescricao: isn_prescricao_pep
    usuario_id    INTEGER,
    desmarcado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, tipo, chave)
);

-- Hemocomponentes e Cateter (Analisar de Contas Medicas, abaixo das OPMS):
-- quantidade por codigo SIGTAP em cada AIH (bloco); sem linha = 0. O
-- catalogo dos codigos fica em hemocomponentes.py.
CREATE TABLE IF NOT EXISTS prontuario_competencia_item_quantidade (
    prontuario_id INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia   VARCHAR(20) NOT NULL,
    codigo        VARCHAR(10) NOT NULL,
    quantidade    INTEGER NOT NULL DEFAULT 0 CHECK (quantidade >= 0),
    usuario_id    INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, codigo)
);

-- Estomaterapia e Hemodialise (abaixo das OPMS): cada inclusao com data e
-- quantidade; a data define a AIH, como nas OPMS.
CREATE TABLE IF NOT EXISTS prontuario_item_datado (
    id            SERIAL PRIMARY KEY,
    prontuario_id INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    grupo         VARCHAR(20) NOT NULL CHECK (grupo IN ('estomaterapia','hemodialise')),
    codigo        VARCHAR(10) NOT NULL,
    data          DATE NOT NULL,
    quantidade    INTEGER NOT NULL DEFAULT 1 CHECK (quantidade > 0),
    usuario_id    INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    criado_em     TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_prontuario_item_datado_prontuario ON prontuario_item_datado (prontuario_id, data);

-- OPMS: tipo de movimentacao da entrada do lote (tipomovimentacao.descricao
-- do banco de materiais, pela entradacabecalho); opcional e editavel.
ALTER TABLE prontuario_opms ADD COLUMN IF NOT EXISTS tipo_movimentacao VARCHAR(100);
