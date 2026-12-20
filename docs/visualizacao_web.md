# Visualização web — ECharts, D3 e deck.gl por projeto

Decisão aprovada em 2026-12-19: as três bibliotecas são uma **camada
opcional do painel web**, escolhida pelo tipo de dado de cada projeto.
Nunca são forçadas em todo projeto e nunca substituem Excel, Power BI
ou DAX (nenhuma roda dentro de medida DAX, SVG via DAX ou HTML Content
seguro do Power BI; no Power BI o caminho é nativo → SVG via DAX →
HTML Content → Deneb/Vega-Lite → visual personalizado).

| Biblioteca | Entra quando | Não entra quando |
|---|---|---|
| Apache ECharts | há relatório com gráfico (linha, barras, heatmap, empilhado) | só KPI/tabela |
| D3.js (+ d3-sankey) | há dados do fluxo da esteira (Sankey origem→gold) | sem fluxo publicado |
| deck.gl | há latitude/longitude reais (`grafico: mapa` ou agrupamento com `latitude`+`longitude`) | sem geo — mapa não é inventado |

## Ligar/desligar por projeto

No `config/projetos.yaml` (ou no banco, em `config/bancos.yaml`), no
nível do projeto:

```yaml
visualizacao_web:
  echarts: true    # padrão
  d3: false        # desliga o fluxo Sankey neste projeto
  deck_gl: true    # padrão; só carrega se houver geo
```

Valor que não é `true`/`false` ou chave desconhecida reprova na
validação de configuração, nomeando o campo.

## Como a decisão aparece na entrega

- O `manifesto.json` do painel traz `visualizacao_web.bibliotecas`
  com, para cada biblioteca: habilitada, aplicável, ativa, uso, fonte
  e **motivo da ausência** quando fora.
- O próprio painel lista, no rodapé da página, o que está ativo e o
  que ficou fora e por quê.
- O HTML só carrega o `<script>` da biblioteca ativa neste projeto.
  Projeto sem geo não baixa deck.gl; projeto sem fluxo não baixa D3.
- Trava de garantia: HTML divergente do manifesto (ativa sem script,
  inativa carregando, ausência sem motivo) reprova a publicação do
  painel.

## Fonte, offline e acessibilidade

- Fonte: CDN pública (jsDelivr) com versão fixada no código
  (`motor_lake/visualizacao_web.py`). Não vendorizamos por padrão:
  são centenas de KB por biblioteca.
- Sem internet ou com CDN bloqueada pela empresa, o gráfico não
  desenha, mas **os números continuam**: cada cartão abre na tabela
  de valores, o mapa na tabela por lugar e o fluxo na tabela por
  tabela da esteira. O aviso na página diz isso em linguagem leiga.
- Canvas/WebGL não é lido por leitor de tela: todo visual tem
  `role="img"` com descrição, título-pergunta e tabela de apoio com
  os mesmos números publicados — o visual nunca recalcula regra de
  negócio escondida.
- Offline total (vendorizar as bibliotecas) é decisão por demanda,
  com tamanho/licença justificados, não padrão.

## Recursos elevados por tamanho do dado (2026-12-20)

Recurso só entra onde o dado justifica, declarado no manifesto
(`recursos` por relatório/camada e agregado em
`visualizacao_web.recursos`); a trava reprova recurso declarado
ausente no HTML.

| Recurso | Entra quando | Não entra quando |
|---|---|---|
| ECharts `dataset`+`encode` | gráfico de linha | outros gráficos |
| ECharts `dataZoom` (régua + interno) | linha com mais de 24 períodos | série curta |
| ECharts amostragem LTTB | linha com mais de 2.000 pontos | série menor (ponto a ponto) |
| ECharts desenho progressivo | mais de 5.000 pontos | série menor |
| ECharts `markLine` de meta | meta declarada (`meta: {medida, valor, rotulo}` no relatório, ou `metas` do projeto casando a medida) | sem declaração — meta nunca é inventada |
| D3 vista Rede (`forceSimulation`) | há fluxo da esteira (mesmos nós/ligações do Sankey) | sem fluxo |
| deck.gl `HexagonLayer` | geo com 300+ lugares (concentração) | poucas cidades (só bolha) |

O fluxo D3 também ganhou zoom/pan e detalhe clicável/teclado por
etapa; o mapa mantém bolha clicável e nome por cima do hexágono.
Fallback continua: sem internet/CDN, tabela com os mesmos números.

## Máximo em todos os projetos (2026-12-20)

Regra do Gustavo: máximo de performance e de recursos das três
bibliotecas em todos os projetos, sempre que o dado justificar. O
motor decide pela **forma do dado** (colunas e volume), não pelo nome
do domínio — vale para e-commerce, RH, NPS, hospital, logística,
educação e domínio nunca visto. O manifesto traz
`visualizacao_web.visuais_por_relatorio`: para cada relatório, quais
visuais avançados o dado justifica e o motivo da ausência dos outros.

| Visual | Biblioteca | Entra quando | Não entra quando |
|---|---|---|---|
| Sankey | ECharts | agrupamento `origem`+`destino` com valor (detectado) ou `grafico: sankey` | sem fluxo entre etapas |
| Calendário | ECharts | dia a dia com 60+ dias (detectado) ou `grafico: calendario` | só agregado mensal; dia sem cobertura não vira zero |
| Treemap | ECharts | `grafico: treemap` com hierarquia de 2+ níveis | hierarquia rasa (barra lê melhor) |
| Chord | D3 | `grafico: chord` com origem→destino da mesma entidade | sem entidade rastreável |
| Coordenadas paralelas | D3 | `grafico: paralelas` com 4+ medidas comparáveis | poucas dimensões/itens (tabela) |
| Árvore | D3 | `grafico: arvore` com hierarquia navegável | hierarquia que é só lista |
| Rede com física | D3 | fluxo da esteira publicado | sem fluxo |
| Trips + arcos | deck.gl | `grafico: trips` com latitude, longitude e horário | sem carimbo de tempo |
| Heatmap geo | deck.gl | 1.000+ pontos com coordenada (ou `grafico: heatmap_geo`) | poucos pontos (bolha) |
| Colunas 3D | deck.gl | até 50 lugares agregados com coordenada | muitos lugares (hexágono/heatmap) |
| Hexágono | deck.gl | 300+ lugares | poucas cidades |

Performance: só a biblioteca ativa carrega; ECharts com
dataset/encode, dataZoom, LTTB e desenho progressivo por tamanho;
deck.gl com agregação GPU (hexágono/heatmap) e nome nunca escondido;
D3 com zoom e tabela de apoio. Recurso declarado no manifesto e
ausente no HTML reprova a publicação (trava HTML × manifesto).
