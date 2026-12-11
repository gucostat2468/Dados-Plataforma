# Testes sinteticos de esteira

Todos os dados sao ficticios. Os resultados estao dentro deste diretorio.

## RH
`rh/lake/` guarda a execucao completa: Bronze, Silver, Gold, painel e controle. As planilhas padrao ficam em `2_silver/rh_desafio/` e `3_gold/rh_desafio/`; o Excel de modelo inclui as tabelas dimensionais e de fatos. O desenho interativo e o guia completo de Power BI estao em `3_gold/rh_desafio/rh_desafio_star_schema.html` e tambem no painel.

## SQL de supermercado
`sql_supermercado/00_bronze/` e `01_silver/` guardam os dados sinteticos de entrada e tratados. O Gold fica diretamente em `02_gold/modelo/`, com um arquivo Parquet por tabela: `dim_produtos.parquet` e `fato_vendas.parquet`. As duas planilhas entregaveis e o desenho/guia interativo ficam em `02_gold/relatorios/run_sintetico_001/`.

Este exemplo salvo e pequeno: tem uma tabela de vendas com 3 registros na Bronze/Silver, e duas tabelas no Gold (3 linhas em `fato_vendas` e 2 em `dim_produtos`). O teste de agregacao SQL com 50 mil linhas foi executado em banco SQLite temporario e nao faz parte desses arquivos salvos. O modelo tem apenas produto como dimensao porque so essa entidade foi definida no contrato deste exemplo; outras dimensoes precisam de dados de origem e regras declaradas, nao devem ser inferidas pelo processo.

O contrato semantico e agregacoes foram exercitados em SQLite local isolado. Nao houve conexao PostgreSQL real nem benchmark de desempenho.
O Excel executivo SQL tem seis abas exclusivamente de negocio: visao executiva, indicadores, tendencias, segmentos, insights/oportunidades e inteligencia preditiva. O exemplo de 3 itens ficticios valida a esteira, nao representa recomendacao comercial.

O relatório completo executivo é dedicado ao negócio: visão executiva, indicadores, tendências, segmentos, insights e oportunidades e inteligência preditiva quando houver evidência adequada. Qualidade, erros, governança e modelagem não entram nesse caderno; cada tema tem seu entregável próprio.
