-- =========================================================================
-- Indices por numero da internacao (isn_internacao) no banco do SISTEMA
-- HOSPITALAR, para a tela Analisar (SOP e Contas Medicas).
--
-- Cada secao da tela Analisar filtra uma tabela do sistema hospitalar por
-- isn_internacao (historico de leitos, exames, AIH/CID, relatorio de alta,
-- prescricoes e evolucoes). Sem indice nessa coluna, o PostgreSQL le a
-- tabela inteira a cada abertura da tela.
--
-- O sistema SOP so LE esse banco: este script NAO roda sozinho. Deve ser
-- executado pelo DBA do sistema hospitalar, no schema configurado em
-- INTEGRA_SCHEMA (ajuste o SET search_path abaixo; o padrao e
-- integra_local). Na inicializacao, o SOP avisa no log as tabelas ainda sem
-- indice por isn_internacao.
--
-- CONCURRENTLY: cria sem bloquear gravacoes do sistema hospitalar (nao pode
-- rodar dentro de transacao: execute comando a comando, ex. psql sem -1).
-- IF NOT EXISTS: pode rodar de novo sem erro. Se a tabela ja tiver outro
-- indice comecando por isn_internacao, o daqui e dispensavel.
-- =========================================================================

SET search_path = integra_local;  -- schema do sistema hospitalar (INTEGRA_SCHEMA)

-- Historico de clinicas/enfermarias/leitos e data do obito
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_sop_internacao_leito_isn_internacao
    ON t_internacao_leito (isn_internacao);

-- Exames solicitados (secao Exames / Resumo de Exames)
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_sop_exame_solic_isn_internacao
    ON t_exame_solic (isn_internacao);

-- AIH e CIDs (t_admissao)
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_sop_admissao_isn_internacao
    ON t_admissao (isn_internacao);

-- Relatorio de alta
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_sop_internacao_alta_isn_internacao
    ON t_internacao_alta (isn_internacao);

-- Prescricoes (tabela opcional: ignore o erro se ela nao existir)
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_sop_prescricao_pep_isn_internacao
    ON t_prescricao_pep (isn_internacao);

-- Evolucoes (tabela opcional: ignore o erro se ela nao existir)
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_sop_internacao_evolucao_isn_internacao
    ON t_internacao_evolucao (isn_internacao);

-- Depois de criar, atualize as estatisticas para o planejador usar os indices:
ANALYZE t_internacao_leito;
ANALYZE t_exame_solic;
ANALYZE t_admissao;
ANALYZE t_internacao_alta;
ANALYZE t_prescricao_pep;
ANALYZE t_internacao_evolucao;
