-- Exemplo de regra de negócio customizada (renomeie para vendas.sql para ativar)
-- Variáveis disponíveis: {schema_silver}, {tabela}
SELECT
    *,
    ROUND((valor_bruto - COALESCE(desconto, 0))::numeric, 2) AS valor_liquido
FROM {schema_silver}.{tabela}
WHERE LOWER(COALESCE(status, 'concluido')) <> 'cancelado';
