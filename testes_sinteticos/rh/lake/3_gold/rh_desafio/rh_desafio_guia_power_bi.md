# Guia Power BI — rh_desafio

Pasta do modelo Parquet: `C:\Users\leona\AppData\Local\Temp\rh_desafio__zftf4j1\lake\3_gold\rh_desafio\modelo`

## Tabelas do Modelo
- **Fato `fato_funcionarios`**: 1.717 linhas
- **Dimensão `dim_departamento`**: 5 linhas (+ linha `-1` Não informado)
- **Calendário `dim_calendario`**: 2.557 dias (marcar como Tabela de Datas)

## Relacionamentos (1 : N, direção única)
- `dim_departamento[sk_departamento]` (1) → (*) `fato_funcionarios[sk_departamento]`
- `dim_calendario[data]` (1) → (*) `fato_funcionarios[data]`
