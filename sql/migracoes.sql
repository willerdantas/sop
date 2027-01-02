-- =========================================================
-- Migracoes de estrutura do banco "sop" (idempotente)
-- =========================================================
-- Aplicado automaticamente a cada inicio (db.preparar_banco), depois do
-- schema.sql e antes do seguranca.sql. O schema.sql so roda em banco novo;
-- colunas/tabelas criadas depois devem entrar AQUI para chegar tambem aos
-- bancos que ja existem. Use sempre "IF NOT EXISTS" (pode rodar de novo).
-- =========================================================

-- ---------------------------------------------------------
-- Prontuarios devolvidos ao SOP (pela Unidade ou por Contas Medicas)
-- aguardam a confirmacao de recebimento no SOP.
-- DEFAULT FALSE: prontuarios que ja estao no SOP nao ficam pendentes.
-- ---------------------------------------------------------
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS aguardando_recebimento_sop BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS devolvido_sop_por VARCHAR(30);  -- unidade | contas_medicas
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_sop_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_sop_usuario_id INTEGER REFERENCES usuarios(id);

-- ---------------------------------------------------------
-- Data do primeiro leito da internacao (sistema hospitalar), usada no
-- tempo total de internacao / etiqueta "24h". Preenchida pela app na
-- primeira vez que o prontuario aparece numa lista; depois nao consulta
-- mais o sistema hospitalar para isso.
-- ---------------------------------------------------------
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS internacao_inicio DATE;

-- ---------------------------------------------------------
-- NAC (arquivamento): status "nac" no fluxo, confirmacao de entrega fisica.
-- ---------------------------------------------------------
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS recebido_nac_em TIMESTAMP;

INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT id, 'nac' FROM perfis WHERE nome IN ('admin', 'sop', 'contas_medicas')
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------
-- Tipos de diaria (UTI/Enfermaria/acompanhante) por clinica, usados na
-- contagem automatica de dias de internacao por competencia.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS tipos_diaria_clinica (
    id              SERIAL PRIMARY KEY,
    nome            VARCHAR(80) NOT NULL,
    acompanhante    BOOLEAN NOT NULL DEFAULT FALSE,
    ativo           BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS clinica_tipo_diaria (
    isn_clinica     BIGINT PRIMARY KEY,
    tipo_diaria_id  INTEGER NOT NULL REFERENCES tipos_diaria_clinica(id),
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS prontuario_competencia_dias_tipo (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia     VARCHAR(7) NOT NULL,
    tipo_diaria_id  INTEGER NOT NULL REFERENCES tipos_diaria_clinica(id),
    dias            INTEGER NOT NULL DEFAULT 0,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, tipo_diaria_id)
);

-- ---------------------------------------------------------
-- Ajuste manual da quantidade de exames no Resumo de Exames por competencia.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS prontuario_competencia_exame_quantidade (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia     VARCHAR(7) NOT NULL,
    isn_exame       BIGINT NOT NULL,
    quantidade      INTEGER NOT NULL DEFAULT 0,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, isn_exame)
);

-- ---------------------------------------------------------
-- Sessoes permitidas por perfil (controle de acesso por secao dentro de
-- uma pagina, ex: Contas Medicas).
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS perfil_sessoes (
    perfil_id   INTEGER NOT NULL REFERENCES perfis(id) ON DELETE CASCADE,
    sessao      VARCHAR(40) NOT NULL,
    PRIMARY KEY (perfil_id, sessao)
);

INSERT INTO perfil_sessoes (perfil_id, sessao)
SELECT DISTINCT pp.perfil_id, s.sessao
FROM perfil_paginas pp
CROSS JOIN unnest(ARRAY['aguardando','contas','faturamento','auditoria','faturados','arquivado']) AS s(sessao)
WHERE pp.pagina = 'contas_medicas'
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------
-- Palavras-chave de prescricao (catalogo local usado para sinalizar itens
-- de prescricao para faturamento). Se o banco ainda tiver a tabela antiga
-- "itens_prescricao_catalogo" (nunca renomeada manualmente), esta criacao
-- garante que o nome novo exista mesmo assim; quem ja renomeou nao e afetado.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS palavras_chave_prescricao (
    id              SERIAL PRIMARY KEY,
    palavra         VARCHAR(2000) NOT NULL UNIQUE,
    codigo          VARCHAR(30),
    ativo           BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX IF NOT EXISTS idx_palavras_chave_prescricao_ativo ON palavras_chave_prescricao (ativo, palavra);

-- ---------------------------------------------------------
-- Ajuste manual da quantidade no Resumo de Prescrição por competencia,
-- uma linha por palavra-chave encontrada.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS prontuario_competencia_prescricao_quantidade (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia     VARCHAR(7) NOT NULL,
    palavra_chave_id INTEGER NOT NULL REFERENCES palavras_chave_prescricao(id),
    quantidade      INTEGER NOT NULL DEFAULT 0,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, palavra_chave_id)
);

-- ---------------------------------------------------------
-- Ajuste manual do CID (principal/secundario/terciario) de um prontuario.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS prontuario_cid (
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    tipo            VARCHAR(20) NOT NULL,
    isn_cid10       BIGINT NOT NULL,
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, tipo)
);

-- ---------------------------------------------------------
-- Usuarios importados do sistema hospitalar (tabela configurada em
-- Configuracao do Banco; padrao public.usuario): usuario_importado guarda
-- o campo "usuario" de la; NULL = usuario criado no proprio SOP.
-- senha_hash NULL = senha em branco (primeiro acesso ou senha resetada
-- pelo admin): o usuario define a senha ao entrar.
-- (integra_usuario era o nome provisorio da coluna: renomeada.)
-- ---------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'usuarios'
                 AND column_name = 'integra_usuario')
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_schema = current_schema() AND table_name = 'usuarios'
                         AND column_name = 'usuario_importado') THEN
        ALTER TABLE usuarios RENAME COLUMN integra_usuario TO usuario_importado;
    END IF;
END $$;
DROP INDEX IF EXISTS uq_usuarios_integra_usuario;
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS usuario_importado VARCHAR(60);
CREATE UNIQUE INDEX IF NOT EXISTS uq_usuarios_usuario_importado
    ON usuarios(usuario_importado) WHERE usuario_importado IS NOT NULL;
ALTER TABLE usuarios ALTER COLUMN senha_hash DROP NOT NULL;

-- O mesmo paciente (mesmo numero de prontuario) pode ter varias
-- internacoes/atendimentos: o que identifica cada registro no fluxo e a
-- internacao (integra_isn_internacao_leito, UNIQUE), nao o numero do
-- prontuario. Remove qualquer restricao/indice UNICO so em numero_prontuario
-- e deixa um indice comum para as buscas por numero.
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        WHERE t.oid = to_regclass('prontuarios') AND c.contype = 'u'
          AND c.conkey = ARRAY[(SELECT attnum FROM pg_attribute
                                WHERE attrelid = t.oid AND attname = 'numero_prontuario')]::int2[]
    LOOP
        EXECUTE format('ALTER TABLE prontuarios DROP CONSTRAINT %I', r.conname);
    END LOOP;
    FOR r IN
        SELECT i.indexrelid::regclass::text AS nome
        FROM pg_index i
        WHERE i.indrelid = to_regclass('prontuarios') AND i.indisunique AND NOT i.indisprimary
          AND i.indnatts = 1
          AND i.indkey[0] = (SELECT attnum FROM pg_attribute
                             WHERE attrelid = i.indrelid AND attname = 'numero_prontuario')
    LOOP
        EXECUTE format('DROP INDEX %s', r.nome);
    END LOOP;
END $$;
CREATE INDEX IF NOT EXISTS idx_prontuarios_numero_prontuario ON prontuarios(numero_prontuario);

-- ---------------------------------------------------------
-- Pagina "Localizacao de Prontuario": liberada de inicio para os perfis que
-- ja acessam SOP ou Contas Medicas. So roda enquanto nenhum perfil tem a
-- pagina - depois disso quem decide e a tela Perfis (retirar a pagina de um
-- perfil nao e desfeito no proximo restart).
-- ---------------------------------------------------------
INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT DISTINCT pp.perfil_id, 'localizacao_prontuario'
FROM perfil_paginas pp
WHERE pp.pagina IN ('sop', 'contas_medicas')
  AND NOT EXISTS (SELECT 1 FROM perfil_paginas WHERE pagina = 'localizacao_prontuario')
ON CONFLICT DO NOTHING;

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

-- Pagina "Exames" (aba de Cadastros): liberada de inicio para os perfis que ja
-- acessam Contas Medicas (donos do relatorio). So roda enquanto nenhum
-- perfil tem a pagina - depois quem decide e a tela Perfis.
INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT DISTINCT pp.perfil_id, 'exames'
FROM perfil_paginas pp
WHERE pp.pagina = 'contas_medicas'
  AND NOT EXISTS (SELECT 1 FROM perfil_paginas WHERE pagina = 'exames')
ON CONFLICT DO NOTHING;

-- Exames inseridos manualmente no Resumo de Exames (botao "Inserir Exame"
-- da analise de Contas Medicas): ficam na mesma tabela dos ajustes de
-- quantidade, marcados com inserido = TRUE.
ALTER TABLE prontuario_competencia_exame_quantidade
    ADD COLUMN IF NOT EXISTS inserido BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE prontuario_competencia_exame_quantidade
    ADD COLUMN IF NOT EXISTS inserido_por INTEGER REFERENCES usuarios(id) ON DELETE SET NULL;

-- Procedimentos do prontuario vem direto da Tabela Unificada SIGTAP (banco
-- de procedimentos): guarda codigo e nome do procedimento no proprio item.
-- O catalogo procedimentos_sigtap deixou de ser usado (itens antigos sao
-- copiados para as colunas novas; a tabela fica so como historico).
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS codigo_sigtap VARCHAR(10);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS descricao_sigtap VARCHAR(255);
ALTER TABLE prontuario_procedimentos ALTER COLUMN procedimento_id DROP NOT NULL;
UPDATE prontuario_procedimentos pp
   SET codigo_sigtap = left(ps.codigo, 10), descricao_sigtap = ps.descricao
  FROM procedimentos_sigtap ps
 WHERE ps.id = pp.procedimento_id AND pp.codigo_sigtap IS NULL;

-- Tipo do procedimento na tela Analisar de Contas Medicas: secoes
-- "Procedimento Cirurgico", "Procedimento Clinico" e "Procedimentos"
-- (geral - onde ficam os itens incluidos antes da separacao).
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS tipo VARCHAR(10) NOT NULL DEFAULT 'geral';

-- Numero da internacao (isn_internacao do sistema hospitalar) gravado no
-- prontuario e indexado: a tela Analisar (SOP e Contas Medicas) consulta
-- tudo por ele, sem resolver de novo pelo leito (integra_isn_internacao_leito)
-- a cada secao. Prontuarios antigos sao preenchidos na primeira consulta.
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS integra_isn_internacao BIGINT;
CREATE INDEX IF NOT EXISTS idx_prontuarios_isn_internacao ON prontuarios(integra_isn_internacao);
-- Se o leito de origem do prontuario for corrigido direto no banco, o
-- numero da internacao gravado deixa de valer: limpa para ser resolvido de
-- novo pelo leito na proxima consulta (ver isn_internacao_do_prontuario).
CREATE OR REPLACE FUNCTION limpar_isn_internacao_prontuario() RETURNS trigger AS $$
BEGIN
    IF NEW.integra_isn_internacao_leito IS DISTINCT FROM OLD.integra_isn_internacao_leito
       AND NEW.integra_isn_internacao IS NOT DISTINCT FROM OLD.integra_isn_internacao THEN
        NEW.integra_isn_internacao := NULL;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_limpar_isn_internacao ON prontuarios;
CREATE TRIGGER trg_limpar_isn_internacao
    BEFORE UPDATE OF integra_isn_internacao_leito ON prontuarios
    FOR EACH ROW EXECUTE FUNCTION limpar_isn_internacao_prontuario();

-- ---------------------------------------------------------
-- Migracoes de dados que devem rodar uma unica vez (este arquivo roda a
-- cada inicio): cada uma registra seu nome aqui e so age na primeira vez.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS migracoes_unicas (
    nome        VARCHAR(80) PRIMARY KEY,
    aplicada_em TIMESTAMP NOT NULL DEFAULT now()
);

-- Contas Medicas ganhou a etapa "Em Digitacao" (Faturamento -> Digitacao ->
-- Faturado). Perfis que ja viam "Em Faturamento" passam a ver tambem a nova
-- aba; depois disso o admin ajusta pela tela Perfis (nao e reaplicado).
WITH marca AS (
    INSERT INTO migracoes_unicas (nome) VALUES ('sessao_digitacao_contas_medicas')
    ON CONFLICT DO NOTHING RETURNING nome
)
INSERT INTO perfil_sessoes (perfil_id, sessao)
SELECT DISTINCT ps.perfil_id, 'digitacao'
FROM perfil_sessoes ps
WHERE ps.sessao = 'faturamento' AND EXISTS (SELECT 1 FROM marca)
ON CONFLICT DO NOTHING;

-- Monitoramento SOP: envios para Contas Medicas por dia (filtra destino e
-- periodo em movimentacoes - ver buscar_envios_contas_medicas_por_dia).
CREATE INDEX IF NOT EXISTS idx_mov_destino_data ON movimentacoes(destino, data_movimentacao);

-- Diaria de acompanhante ajustada por competencia na analise de Contas
-- Medicas (NULL = usa a soma dos tipos de diaria com acompanhante). A
-- tabela ja existe no schema.sql; garante em bancos criados antes dela.
CREATE TABLE IF NOT EXISTS prontuario_competencia_faturamento (
    prontuario_id       INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia         VARCHAR(7) NOT NULL,
    dias_enfermaria      INTEGER,
    dias_uti             INTEGER,
    diaria_acompanhante  INTEGER,
    atualizado_em        TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia)
);

-- Permissoes especiais por perfil (tela Perfis), alem de paginas e sessoes.
-- Ex: "alterar_responsavel" = pode trocar o usuario responsavel por um
-- prontuario nas etapas de Contas Medicas. O perfil admin tem todas.
CREATE TABLE IF NOT EXISTS perfil_permissoes (
    perfil_id   INTEGER NOT NULL REFERENCES perfis(id) ON DELETE CASCADE,
    permissao   VARCHAR(40) NOT NULL,
    PRIMARY KEY (perfil_id, permissao)
);

-- Permissao "incluir_editar" (sem ela o perfil so visualiza): os perfis que
-- ja existiam continuam podendo incluir/editar. Roda uma unica vez; depois o
-- admin ajusta pela tela Perfis (desmarcar nao e desfeito no proximo inicio).
WITH marca AS (
    INSERT INTO migracoes_unicas (nome) VALUES ('permissao_incluir_editar')
    ON CONFLICT DO NOTHING RETURNING nome
)
INSERT INTO perfil_permissoes (perfil_id, permissao)
SELECT pf.id, 'incluir_editar' FROM perfis pf
WHERE EXISTS (SELECT 1 FROM marca)
ON CONFLICT DO NOTHING;

-- Codigo de faturamento da diaria e o que o substitui quando o paciente tem
-- 60 anos completos ate a alta (vazio = usa o codigo normal).
ALTER TABLE tipos_diaria_clinica ADD COLUMN IF NOT EXISTS codigo VARCHAR(20);
ALTER TABLE tipos_diaria_clinica ADD COLUMN IF NOT EXISTS codigo_60 VARCHAR(20);

-- Codigos da diaria de acompanhante: uma linha so (id = 1).
CREATE TABLE IF NOT EXISTS diaria_acompanhante_config (
    id            SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    codigo        VARCHAR(20),
    codigo_60     VARCHAR(20),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW()
);
INSERT INTO diaria_acompanhante_config (id) VALUES (1) ON CONFLICT DO NOTHING;

-- Codigos da diaria de Permanencia Maior (tela Clinicas): uma linha so (id = 1).
-- Ela entra nas diarias de internacao da AIH quando as diarias das clinicas
-- com acompanhante passam do dobro da media de permanencia do procedimento.
CREATE TABLE IF NOT EXISTS permanencia_maior_config (
    id            SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    codigo        VARCHAR(20),
    codigo_60     VARCHAR(20),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW()
);
INSERT INTO permanencia_maior_config (id) VALUES (1) ON CONFLICT DO NOTHING;

-- Dias de internacao em Analisar (Contas Medicas): caixa de confirmacao por
-- linha (desmarcada = deduzida dos relatorios) e Permanencia Maior ajustada
-- (NULL = calculada: diarias com acompanhante acima de 2x a media).
ALTER TABLE prontuario_competencia_dias_tipo ADD COLUMN IF NOT EXISTS confirmado BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE prontuario_competencia_faturamento ADD COLUMN IF NOT EXISTS permanencia_maior INTEGER;
ALTER TABLE prontuario_competencia_faturamento ADD COLUMN IF NOT EXISTS acompanhante_confirmado BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE prontuario_competencia_faturamento ADD COLUMN IF NOT EXISTS permanencia_maior_confirmado BOOLEAN NOT NULL DEFAULT TRUE;

-- Dados da AIH informados em Analisar (Contas Medicas): numero e datas
-- (data NULL = a mesma do prontuario).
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
    isn_profissional BIGINT NOT NULL,
    nome             VARCHAR(200) NOT NULL,
    conselho         VARCHAR(30),
    numero_conselho  VARCHAR(30),
    atualizado_em    TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, tipo)
);
-- Linha sem medico = apagado de proposito em Analisar (sem ela, a tela
-- mostra o medico padrao do tipo).
ALTER TABLE prontuario_responsaveis
    ALTER COLUMN isn_profissional DROP NOT NULL,
    ALTER COLUMN nome DROP NOT NULL;

-- CNS e CBO dos profissionais, informados na tela Profissionais (o cadastro
-- em si vem do sistema hospitalar, so leitura; isn_profissional e o
-- t_profissional.isn_usuario de la, sem FK local).
CREATE TABLE IF NOT EXISTS profissionais_complemento (
    isn_profissional BIGINT PRIMARY KEY,
    cns              VARCHAR(15) CHECK (cns ~ '^[0-9]{15}$'),
    cbo              VARCHAR(6) CHECK (cbo ~ '^[0-9]{6}$'),
    atualizado_em    TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Profissional que realizou o procedimento (obrigatorio ao incluir; itens
-- antigos ficam sem). Nome e conselho sao copiados do sistema hospitalar;
-- CNS e CBO vem sempre de profissionais_complemento.
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS isn_profissional BIGINT;
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_nome VARCHAR(200);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_conselho VARCHAR(30);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_num_conselho VARCHAR(30);

-- Etapa "Conferencia de Nota" de Contas Medicas (Faturamento -> Conferencia
-- de Nota -> Faturamento), nos moldes da Auditoria. Perfis que ja viam "Em
-- Auditoria" passam a ver tambem a nova aba; depois disso o admin ajusta
-- pela tela Perfis (nao e reaplicado).
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS conferencia_nota_analisado_em TIMESTAMP;
ALTER TABLE prontuarios ADD COLUMN IF NOT EXISTS conferencia_nota_analisado_usuario_id INTEGER REFERENCES usuarios(id);
WITH marca AS (
    INSERT INTO migracoes_unicas (nome) VALUES ('sessao_conferencia_nota_contas_medicas')
    ON CONFLICT DO NOTHING RETURNING nome
)
INSERT INTO perfil_sessoes (perfil_id, sessao)
SELECT DISTINCT ps.perfil_id, 'conferencia_nota'
FROM perfil_sessoes ps
WHERE ps.sessao = 'auditoria' AND EXISTS (SELECT 1 FROM marca)
ON CONFLICT DO NOTHING;

-- Palavras-chave de evolucao (aba Evolucoes de Cadastros): cada palavra vale
-- so para as evolucoes de profissionais do conselho informado (ex.: CREFITO,
-- CRM); a evolucao que a contem e destacada na analise de Contas Medicas.
-- Perfis que ja tinham a pagina Prescricoes recebem a nova pagina uma vez;
-- depois quem decide e a tela Perfis (nao e reaplicado).
CREATE TABLE IF NOT EXISTS palavras_chave_evolucao (
    id              SERIAL PRIMARY KEY,
    palavra         VARCHAR(200) NOT NULL,
    conselho        VARCHAR(30) NOT NULL,
    codigo          VARCHAR(30),
    ativo           BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (palavra, conselho)
);
ALTER TABLE palavras_chave_evolucao ADD COLUMN IF NOT EXISTS codigo VARCHAR(30);

-- Ajuste manual da quantidade no Resumo de Evolução por competencia, uma
-- linha por palavra-chave de evolucao encontrada.
CREATE TABLE IF NOT EXISTS prontuario_competencia_evolucao_quantidade (
    prontuario_id    INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    competencia      VARCHAR(7) NOT NULL,
    palavra_chave_id INTEGER NOT NULL REFERENCES palavras_chave_evolucao(id),
    quantidade       INTEGER NOT NULL DEFAULT 0 CHECK (quantidade >= 0),
    atualizado_em    TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, competencia, palavra_chave_id)
);

WITH marca AS (
    INSERT INTO migracoes_unicas (nome) VALUES ('pagina_evolucoes_cadastros')
    ON CONFLICT DO NOTHING RETURNING nome
)
INSERT INTO perfil_paginas (perfil_id, pagina)
SELECT DISTINCT pp.perfil_id, 'evolucoes'
FROM perfil_paginas pp
WHERE pp.pagina = 'prescricoes' AND EXISTS (SELECT 1 FROM marca)
ON CONFLICT DO NOTHING;

-- AIHs do prontuario informadas em Analisar (Contas Medicas): varias por
-- prontuario, cada uma com numero e periodo proprios (sem alta = ate a alta
-- do prontuario). A analise e o resumo sao separados por AIH, pelo periodo.
CREATE TABLE IF NOT EXISTS prontuario_aihs (
    id              SERIAL PRIMARY KEY,
    prontuario_id   INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    numero          VARCHAR(13) NOT NULL CHECK (numero ~ '^[0-9]+$'),
    data_internacao DATE NOT NULL,
    data_alta       DATE CHECK (data_alta IS NULL OR data_alta >= data_internacao),
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_em   TIMESTAMP NOT NULL DEFAULT NOW(),
    UNIQUE (prontuario_id, numero)
);
CREATE INDEX IF NOT EXISTS idx_prontuario_aihs_prontuario ON prontuario_aihs (prontuario_id, data_internacao);
-- Procedimentos solicitado e realizado da AIH (opcionais): codigo SIGTAP
-- (10 digitos) e nome copiado da SIGTAP ao salvar.
ALTER TABLE prontuario_aihs
    ADD COLUMN IF NOT EXISTS proc_solicitado_codigo VARCHAR(10),
    ADD COLUMN IF NOT EXISTS proc_solicitado_nome   VARCHAR(255),
    ADD COLUMN IF NOT EXISTS proc_realizado_codigo  VARCHAR(10),
    ADD COLUMN IF NOT EXISTS proc_realizado_nome    VARCHAR(255);
-- A AIH unica de antes (prontuario_aih, datas vazias = as do prontuario)
-- vira a primeira AIH da lista, uma vez so.
WITH marca AS (
    INSERT INTO migracoes_unicas (nome) VALUES ('aih_multipla')
    ON CONFLICT DO NOTHING RETURNING nome
)
INSERT INTO prontuario_aihs (prontuario_id, numero, data_internacao, data_alta)
SELECT pa.prontuario_id, regexp_replace(pa.numero, '[^0-9]', '', 'g'), COALESCE(pa.data_internacao, p.data_internacao),
       CASE WHEN COALESCE(pa.data_alta, p.data_alta) >= COALESCE(pa.data_internacao, p.data_internacao)
            THEN COALESCE(pa.data_alta, p.data_alta) END
FROM prontuario_aih pa
JOIN prontuarios p ON p.id = pa.prontuario_id
WHERE EXISTS (SELECT 1 FROM marca)
  AND regexp_replace(COALESCE(pa.numero, ''), '[^0-9]', '', 'g') ~ '^[0-9]{1,13}$'
  AND COALESCE(pa.data_internacao, p.data_internacao) IS NOT NULL
ON CONFLICT DO NOTHING;

-- Analise de Contas Medicas separada por AIH em vez de competencia: a coluna
-- "competencia" das tabelas de ajustes guarda a chave do bloco ("AIH<id>",
-- "INTERNACAO" ou "FORA"); os ajustes antigos por mes ficam sem uso.
ALTER TABLE prontuario_competencia_dias_tipo ALTER COLUMN competencia TYPE VARCHAR(20);
ALTER TABLE prontuario_competencia_exame_quantidade ALTER COLUMN competencia TYPE VARCHAR(20);
ALTER TABLE prontuario_competencia_prescricao_quantidade ALTER COLUMN competencia TYPE VARCHAR(20);
ALTER TABLE prontuario_competencia_evolucao_quantidade ALTER COLUMN competencia TYPE VARCHAR(20);
ALTER TABLE prontuario_competencia_faturamento ALTER COLUMN competencia TYPE VARCHAR(20);

-- Data do procedimento (define a AIH em que ele entra). Os lancados antes
-- recebem o 1o dia da competencia em que estavam.
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS data DATE;
UPDATE prontuario_procedimentos
   SET data = CASE WHEN competencia ~ '^[0-9]{4}-[0-9]{2}$' THEN to_date(competencia || '-01', 'YYYY-MM-DD')
                   ELSE criado_em::date END
 WHERE data IS NULL;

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
    nota_fiscal     VARCHAR(30) NOT NULL,
    serie           VARCHAR(10) NOT NULL,
    emissao         DATE NOT NULL,
    usuario_id      INTEGER REFERENCES usuarios(id) ON DELETE SET NULL,
    criado_em       TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_prontuario_opms_prontuario ON prontuario_opms (prontuario_id, data_utilizacao);

-- OPMS: no da nota, serie e emissao passam a ser opcionais.
ALTER TABLE prontuario_opms ALTER COLUMN nota_fiscal DROP NOT NULL;
ALTER TABLE prontuario_opms ALTER COLUMN serie DROP NOT NULL;
ALTER TABLE prontuario_opms ALTER COLUMN emissao DROP NOT NULL;

-- Procedimentos Especiais (Contas Medicas): exames e prescricoes vem
-- confirmados por padrao; aqui ficam so os desmarcados, que saem das
-- contagens da analise e dos relatorios. chave: exame = "isn_exame|data/hora
-- da solicitacao"; prescricao = isn_prescricao_pep (sistema hospitalar).
CREATE TABLE IF NOT EXISTS prontuario_especiais_desmarcados (
    prontuario_id INTEGER NOT NULL REFERENCES prontuarios(id) ON DELETE CASCADE,
    tipo          VARCHAR(12) NOT NULL CHECK (tipo IN ('exame','prescricao')),
    chave         VARCHAR(80) NOT NULL,
    usuario_id    INTEGER,
    desmarcado_em TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (prontuario_id, tipo, chave)
);

-- Cadastros > AIH: listas usadas nos campos da AIH em Analisar (Contas
-- Medicas). tipo: especialidade, carater_atendimento ou motivo_saida;
-- codigo opcional (ex.: codigo do SIH/SUS); desativado = some das listas,
-- mas continua nas AIHs que ja o usam.
CREATE TABLE IF NOT EXISTS aih_cadastro_itens (
    id            SERIAL PRIMARY KEY,
    tipo          VARCHAR(30) NOT NULL CHECK (tipo IN ('especialidade', 'carater_atendimento', 'motivo_saida')),
    codigo        VARCHAR(10),
    descricao     VARCHAR(150) NOT NULL,
    ativo         BOOLEAN NOT NULL DEFAULT TRUE,
    criado_em     TIMESTAMP NOT NULL DEFAULT NOW(),
    atualizado_em TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_aih_cadastro_itens_descricao ON aih_cadastro_itens (tipo, lower(descricao));
CREATE UNIQUE INDEX IF NOT EXISTS uq_aih_cadastro_itens_codigo ON aih_cadastro_itens (tipo, codigo) WHERE codigo IS NOT NULL;
ALTER TABLE prontuario_aihs
    ADD COLUMN IF NOT EXISTS especialidade_id       INTEGER REFERENCES aih_cadastro_itens(id),
    ADD COLUMN IF NOT EXISTS carater_atendimento_id INTEGER REFERENCES aih_cadastro_itens(id),
    ADD COLUMN IF NOT EXISTS motivo_saida_id        INTEGER REFERENCES aih_cadastro_itens(id);

-- CID principal da AIH (Analisar, Contas Medicas): isn_cid10 do CID10 do
-- sistema hospitalar escolhido na AIH (NULL = CID principal da internacao).
ALTER TABLE prontuario_aihs ADD COLUMN IF NOT EXISTS cid_principal_isn INTEGER;

-- Anestesista do Procedimento Cirurgico (opcional; o profissional dessa
-- secao aparece como "Cirurgiao"). Nome e conselho copiados do sistema
-- hospitalar; CNS e CBO vem de profissionais_complemento.
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS isn_anestesista BIGINT;
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_nome VARCHAR(200);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_conselho VARCHAR(30);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_num_conselho VARCHAR(30);

-- Endereco do paciente (Analisar, Contas Medicas > Dados do Prontuario):
-- vem de t_internacao (sistema hospitalar); quando editado no SOP (campos
-- ou busca pelo CEP) passa a valer o daqui. end_atualizado_em preenchido =
-- endereco editado no SOP. cep so com digitos; logradouro = tipo (Rua,
-- Avenida...), so no SOP (t_internacao nao tem).
ALTER TABLE prontuarios
    ADD COLUMN IF NOT EXISTS end_cep           VARCHAR(8),
    ADD COLUMN IF NOT EXISTS end_logradouro    VARCHAR(30),
    ADD COLUMN IF NOT EXISTS end_endereco      VARCHAR(200),
    ADD COLUMN IF NOT EXISTS end_numero        VARCHAR(20),
    ADD COLUMN IF NOT EXISTS end_complemento   VARCHAR(100),
    ADD COLUMN IF NOT EXISTS end_bairro        VARCHAR(100),
    ADD COLUMN IF NOT EXISTS end_municipio     VARCHAR(100),
    ADD COLUMN IF NOT EXISTS end_uf            CHAR(2),
    ADD COLUMN IF NOT EXISTS end_atualizado_em TIMESTAMP;
-- Bancos que receberam a primeira versao do endereco (colunas menores e
-- sem end_atualizado_em): alarga as colunas e marca os enderecos ja
-- salvos como editados no SOP. end_municipio_ibge fica sem uso.
ALTER TABLE prontuarios
    ALTER COLUMN end_endereco    TYPE VARCHAR(200),
    ALTER COLUMN end_numero      TYPE VARCHAR(20),
    ALTER COLUMN end_complemento TYPE VARCHAR(100),
    ALTER COLUMN end_bairro      TYPE VARCHAR(100),
    ALTER COLUMN end_municipio   TYPE VARCHAR(100);
UPDATE prontuarios
   SET end_atualizado_em = COALESCE(atualizado_em, NOW())
 WHERE end_atualizado_em IS NULL
   AND num_nonnulls(end_cep, end_logradouro, end_endereco, end_numero, end_complemento,
                    end_bairro, end_municipio, end_uf) > 0;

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

-- CBO aceita letras e numeros (ex.: 2231F9), sempre 6 caracteres maiusculos.
ALTER TABLE profissionais_complemento DROP CONSTRAINT IF EXISTS profissionais_complemento_cbo_check;
ALTER TABLE profissionais_complemento ADD CONSTRAINT profissionais_complemento_cbo_check
    CHECK (cbo ~ '^[0-9A-Z]{6}$');

-- Varios CBOs por profissional (o CNS continua um so, em
-- profissionais_complemento). O CBO antigo da coluna unica e copiado para
-- ca e a coluna fica vazia (sem uso).
CREATE TABLE IF NOT EXISTS profissionais_cbo (
    isn_profissional BIGINT NOT NULL,
    cbo              VARCHAR(6) NOT NULL CHECK (cbo ~ '^[0-9A-Z]{6}$'),
    criado_em        TIMESTAMP NOT NULL DEFAULT NOW(),
    PRIMARY KEY (isn_profissional, cbo)
);
INSERT INTO profissionais_cbo (isn_profissional, cbo)
    SELECT isn_profissional, cbo FROM profissionais_complemento WHERE cbo IS NOT NULL
    ON CONFLICT DO NOTHING;
UPDATE profissionais_complemento SET cbo = NULL WHERE cbo IS NOT NULL;

-- CBO escolhido para o profissional/anestesista do procedimento (itens
-- antigos ficam sem: mostram o CBO do cadastro quando ele tem um so).
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS profissional_cbo VARCHAR(6);
ALTER TABLE prontuario_procedimentos ADD COLUMN IF NOT EXISTS anestesista_cbo VARCHAR(6);

-- Quebra por competencia (caixa nos cadastros, desmarcada por padrao): o
-- item marcado sai em uma linha por mes dentro da AIH, na analise e nos
-- relatorios. Os ajustes de cada mes ficam nas mesmas tabelas
-- prontuario_competencia_*, com a chave "<bloco>@AAAA-MM" (ex.: AIH12@2026-10).
ALTER TABLE tipos_diaria_clinica ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE diaria_acompanhante_config ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE palavras_chave_prescricao ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE palavras_chave_evolucao ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE exame_relatorio ADD COLUMN IF NOT EXISTS quebra_competencia BOOLEAN NOT NULL DEFAULT FALSE;

-- Resumo de Prescricao: palavra-chave incluida manualmente (botao "Incluir").
ALTER TABLE prontuario_competencia_prescricao_quantidade ADD COLUMN IF NOT EXISTS inserido BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE prontuario_competencia_prescricao_quantidade ADD COLUMN IF NOT EXISTS inserido_por INTEGER;
