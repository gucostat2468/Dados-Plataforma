-- Query pronta para rodar no VS Code (SQLTools) ou pgAdmin 4
-- Conferência rápida entre Silver e Gold no PostgreSQL:
SELECT
    'dw_silver.vendas' AS camada,
    COUNT(*) AS linhas,
    ROUND(SUM(valor_bruto)::numeric, 2) AS soma_valor
FROM dw_silver.vendas
UNION ALL
SELECT
    'dw_gold.fato_vendas' AS camada,
    COUNT(*) AS linhas,
    ROUND(SUM(valor_bruto)::numeric, 2) AS soma_valor
FROM dw_gold.fato_vendas;
