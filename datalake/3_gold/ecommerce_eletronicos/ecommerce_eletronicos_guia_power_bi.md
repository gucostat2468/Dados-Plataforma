# Guia Power BI — ecommerce_eletronicos

Pasta do modelo Parquet: `datalake\3_gold\ecommerce_eletronicos\modelo`

## Tabelas do Modelo
- **Fato `fato_vendas`**: 60.088 linhas
- **Dimensão `dim_produto`**: 48 linhas (+ linha `-1` Não informado)
- **Dimensão `dim_local`**: 10 linhas (+ linha `-1` Não informado)
- **Dimensão `dim_cliente`**: 18.000 linhas (+ linha `-1` Não informado)
- **Calendário `dim_calendario`**: 730 dias (marcar como Tabela de Datas)

## Relacionamentos (1 : N, direção única)
- `dim_produto[sk_produto]` (1) → (*) `fato_vendas[sk_produto]`
- `dim_local[sk_local]` (1) → (*) `fato_vendas[sk_local]`
- `dim_cliente[sk_cliente]` (1) → (*) `fato_vendas[sk_cliente]`
- `dim_calendario[data]` (1) → (*) `fato_vendas[data]`
