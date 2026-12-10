-- Use este arquivo no VS Code (com a extensão SQLTools) para explorar seu banco PostgreSQL.
-- Selecione um bloco e pressione Ctrl+E, Ctrl+E para executar.

-- 1. Listar todas as tabelas e tamanho aproximado
SELECT
    table_schema,
    table_name,
    pg_size_pretty(pg_total_relation_size(quote_ident(table_schema) || '.' || quote_ident(table_name))) AS tamanho
FROM information_schema.tables
WHERE table_schema NOT IN ('pg_catalog', 'information_schema')
ORDER BY table_schema, table_name;

-- 2. Ver o Dicionário de Dados gravado na camada Gold (COMMENT ON TABLE / COLUMN)
SELECT
    c.table_name,
    c.column_name,
    c.data_type,
    pg_catalog.col_description(format('%I.%I', c.table_schema, c.table_name)::regclass::oid, c.ordinal_position) AS descricao_dicionario
FROM information_schema.columns c
WHERE c.table_schema = 'dw_gold'
ORDER BY c.table_name, c.ordinal_position;
