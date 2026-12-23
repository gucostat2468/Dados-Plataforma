# Padrao visual e de leitura dos relatorios Excel

Este padrao aplica-se aos relatorios completos de projetos de arquivos e SQL. O workbook executivo comunica resultados de negocio; qualidade, erros, governanca e modelagem continuam em entregaveis proprios.

## Estrutura de leitura

1. **Visao Executiva:** objetivo, escopo, periodo e poucas medidas principais, seguidos por uma narrativa curta com evidencias.
2. **Indicadores:** cada medida mostra nome, valor, unidade, periodo e explicacao curta.
3. **Tendencias:** periodos comparaveis, com periodos parciais identificados e variacoes calculadas apenas quando existe base anterior valida.
4. **Segmentos:** comparacoes e rankings com a medida de ordenacao declarada; extremos e participacao ajudam a explicar concentracao.
5. **Insights e Oportunidades:** evidencia, leitura possivel e perguntas para validacao com a area responsavel. Correlacao e diferenca observada nao provam causa.
6. **Inteligencia Preditiva:** exibida somente quando o projeto declarou alvo e a avaliacao fornece evidencias suficientes.
7. **Detalhamento:** quando a previa da aba executiva e curta demais, abas adicionais preservam todos os grupos agregados produzidos pelo projeto.

## Hierarquia e acessibilidade

- Uma mensagem principal por secao; titulos descritivos e uma linha de contexto explicam escopo, periodo, unidade e como ler a tabela ou grafico.
- Remova linhas de grade quando nao ajudarem a leitura, use espacamento consistente, contraste forte e uma paleta curta. Cor nunca deve ser o unico indicador de estado ou categoria.
- Cabeçalhos devem ser claros e unicos; tabelas estruturadas devem manter os dados contiguos, com filtros, congelamento de cabecalho e larguras suficientes para os rotulos.
- Inclua uma explicacao textual para o achado principal do grafico. Valide com o Verificador de Acessibilidade do Excel e revise zoom e impressao para nao reduzir texto a ponto de ficar ilegivel.

## Numeros e unidades

- Ano, quantidade de registros e contagens sao inteiros. Medidas financeiras mostram moeda e casas decimais coerentes. Taxas mostram percentual e deixam claro o denominador quando aplicavel.
- Identificadores, codigos postais, telefones e chaves sao texto ou recebem uma mascara semantica. Nao os trate como valores para soma ou media.
- Valores ausentes permanecem em branco ou sao rotulados; nunca converta ausencia em zero sem uma regra de negocio.
- Para estatisticas e comparacoes, mostre a base usada e os limites conhecidos. Evite arredondamento que esconda variacao relevante ou mascara valor invalido.

## Graficos e comparacoes

- Pergunta temporal: linha. Ranking entre categorias: barras ordenadas. Distribuicao: histograma ou boxplot. Relacao entre duas medidas: dispersao. Parte do total: barra empilhada quando as categorias sao poucas e comparaveis.
- Evite 3D, excesso de cores, eixos duplos e escalas que distorcem a comparacao. Barras devem partir de zero. Rotulos e unidades precisam ser legiveis sem depender de uma legenda distante.
- Mostre poucas series simultaneas. Se o cruzamento ficar denso, mantenha a tabela completa no detalhamento e destaque no grafico o recorte que melhor responde a pergunta declarada.
- Uma comparacao so e apresentada quando o periodo e a unidade de analise sao equivalentes. Nao some medias ou taxas entre grupos sem seus denominadores.

## Interacao e impressao

- Use filtros de tabela para listas consultaveis e controles interativos quando eles ajudarem a responder perguntas; deixe selecoes ativas e filtros visiveis.
- Cada aba deve funcionar na tela e em PDF. Configure orientacao, margens, repeticao de cabecalhos e largura de impressao. Nao force o relatorio inteiro em uma pagina se isso tornar os textos ilegiveis.

## Referencias consultadas

- Microsoft, [Accessibility best practices with Excel spreadsheets](https://support.microsoft.com/en-us/accessibility/excel/accessibility-best-practices-with-excel-spreadsheets).
- Microsoft, [Review guidelines for customizing a number format](https://support.microsoft.com/en-us/excel/review-guidelines-for-customizing-a-number-format) e [Keeping leading zeros and large numbers](https://support.microsoft.com/en-us/excel/keeping-leading-zeros-and-large-numbers).
- UK Government Analysis Function, [Data visualisation: charts](https://analysisfunction.civilservice.gov.uk/policy-store/data-visualisation-charts/).
- GOV.UK Design System, [Dashboards](https://brand.design-system.service.gov.uk/data/dashboards/).
- U.S. Web Design System, [Data visualizations](https://designsystem.digital.gov/components/data-visualizations/).
- Microsoft, [Filter data in a range or table](https://support.microsoft.com/en-us/excel/get-started/filter-data-in-a-range-or-table-in-excel), [Repeat specific rows or columns on every printed page](https://support.microsoft.com/en-us/excel/repeat-specific-rows-or-columns-on-every-printed-page) e [Page setup](https://support.microsoft.com/en-us/excel/page-setup).

## Aplicacao e limite

O motor aplica uma estrutura visual comum, inferencia de formatos numericos semanticamente segura, narrativas rastreaveis e detalhamento dos agrupamentos declarados. Cada projeto ainda precisa declarar perguntas, metricas, dimensoes, filtros e limites relevantes. O sistema nao inventa cruzamentos ou interpretacoes para colunas sem contexto de negocio.

## Dashboard (aba 2 do relatório completo)

- Grade de painéis: cada painel responde uma pergunta em linguagem leiga, com
  gráfico nativo editável, leitura de uma frase e tabela de apoio com os
  números (horizontal quando o tempo corre nas colunas, vertical no ranking).
- O gráfico é escolhido pelo formato do dado declarado: tendência = linha com
  média móvel; ranking = barras horizontais; participação = pizza/rosca com
  poucas fatias (o resto vira "Outros"); comparativo/fluxo = colunas verticais;
  composição = colunas empilhadas; acumulado = área; duas medidas por
  categoria = dispersão. Tipo que não cabe não entra — e a aba explica por quê.
- Cores com significado: paleta categórica acessível, a mesma categoria sempre
  com a mesma cor em todo o relatório, e cor por família de análise na faixa
  do painel (azul tendência, roxo ranking, teal participação, laranja
  composição, verde/vermelho fluxo, rosa dispersão, âmbar qualidade).
  "Não informado"/"Outros" é cinza. Cor nunca é a única informação: há sempre
  rótulo, legenda ou valor.
- Tabelas de apoio com zebra suave, total, participação e barras de dados;
  cruzamento dimensão × dimensão também vira mapa de calor com fonte branca
  nas células quentes.

## Análise Descritiva (aba 7) e Tomada de Decisão (aba 9)

- A aba 7 é texto corrido de analista, não tabela: retrato geral, capítulos
  por tema (evolução com sazonalidade e comparação ano a ano, composição e
  concentração, oportunidade, cruzamentos, distribuição, fluxo de pessoas,
  qualidade), cada um com números citados, "o que isso significa" e ressalva
  quando a leitura é fraca. Tema sem dado é omitido e registrado; capítulo
  pode ser desligado por projeto com `analise.descritiva.omitir: [eventos]`.
  Fecha com a síntese "a história que os dados contam" em até 5 linhas.
- A aba 9 traduz as descobertas em caminho: recomendação principal em
  destaque (melhor relação impacto × esforço; qualidade abaixo do limiar
  âmbar vira portão e vem primeiro), opções por decisão com impacto estimado
  **com premissa explícita** (nunca promessa), esforço, risco, prazo, métrica,
  meta e data de revisão; matriz impacto × esforço em células com os códigos
  das opções; plano 30/60/90; o que não fazer; riscos de não agir; gatilhos
  para mudar de rota. Queda mensal com comparação ano a ano positiva é
  sazonalidade e não dispara decisão de reação.
- Ajustes por projeto: `analise.decisao.recomendacao` (texto do dono
  substitui a automática), `analise.decisao.nao_fazer` (lista) e
  `analise.decisao.revisao_dias` (prazo padrão de revisão das metas).
- A Visão Executiva mostra a recomendação principal e links internos para
  as abas 7 e 9. Ordem das abas: dados (1–6) → narrativa (7) → descobertas
  (8) → decisão (9) → qualidade (10) → glossário (11) → preditiva (12).

## Regra permanente — máximo visual e de performance (2026-12-22)

A mesma regra do painel vale para o Excel e toda a interface: teto de
performance e qualidade de UI/UX que a expertise e as ferramentas
podem proporcionar — dashboard com KPI numérico completo, navegação
por hiperlinks, gráficos nativos com rótulo/legenda sempre visíveis,
formatação condicional com legenda de extremos, impressão A4
(`fitToWidth=1`, `fitToHeight=0`), painéis congelados e leitura no
iPhone 8 sem app do Excel. Segmentação (slicer) só pela rota do
arquivo-modelo provada em render; sem isso, ausência declarada nomeada
(`AUSENCIAS_EXCEL_DECLARADAS`) com substituto hiperlink + filtro +
tabela estruturada — nunca botão fingido. Prova de entrega inclui
print e vídeo de tudo, sobre o código fechado; título de série com
texto técnico vazado, gráfico sem rótulo e fonte oculta sem
`show_hidden_data()` reprovam na garantia de entregas.
