# Teste SQL sintetico de supermercado

Todos os registros sao ficticios.

- `00_bronze/vendas.parquet`: snapshot sintetico de entrada, 3 registros.
- `01_silver/vendas.parquet`: tabela limpa sintetica, 3 registros.
- `02_gold/modelo/`: `fato_vendas.parquet` (3 registros) e `dim_produtos.parquet` (2 registros), diretamente na pasta, sem subpastas.
- `02_gold/relatorios/run_sintetico_001/`: Excel executivo/analitico, Excel de governanca/rastreabilidade, diagrama HTML interativo e explicacoes.

Este artefato salvo nao e o teste de 50 mil linhas: esse teste foi executado em SQLite temporario e descartado. O exemplo contem apenas a dimensao produto porque esse e o unico cadastro de dimensao definido na origem e no contrato semantico. O processo nao inventa tabelas nem significado de negocio.

O contrato semantico e agregacoes foram exercitados em SQLite local isolado. Nao e uma conexao real PostgreSQL nem benchmark. O HTML abre em navegador; na aba Power BI inclui os passos e o desenho arrastavel do modelo.
O relatorio completo tem seis abas exclusivamente de negocio: visao executiva, indicadores, tendencias, segmentos, insights/oportunidades e inteligencia preditiva. A planilha de governanca/rastreabilidade e o HTML do modelo ficam separados. Os resultados dos 3 itens ficticios servem para validar o formato, nao para decisoes comerciais.

O relatório executivo é exclusivamente de negócio. A governança/rastreabilidade, os erros e o modelo/HTML permanecem em seus entregáveis separados. A previsão só é calculada quando o projeto declara um alvo de negócio e os dados permitem validá-lo; caso contrário, a aba explica o que falta.
