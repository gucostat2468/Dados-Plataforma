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

- Fonte: bibliotecas vendorizadas no repositório e copiadas para
  `vendor/` ao lado do painel só quando ativas (ver "Painel produto"
  abaixo). O painel desenha sem internet.
- Se a pasta `vendor/` não acompanhar o painel, o gráfico não
  desenha, mas **os números continuam**: cada cartão abre na tabela
  de valores, o mapa na tabela por lugar e o fluxo na tabela por
  tabela da esteira. O aviso na página diz isso em linguagem leiga.
- Canvas/WebGL não é lido por leitor de tela: todo visual tem
  `role="img"` com descrição, título-pergunta e tabela de apoio com
  os mesmos números publicados — o visual nunca recalcula regra de
  negócio escondida.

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
Fallback continua: sem a biblioteca, tabela com os mesmos números.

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

## Painel produto: cinco níveis (2026-12-20)

Pedido do Gustavo: melhorar tudo de uma vez. Cada nível só entra onde
o dado justifica, declarado em `visualizacao_web.recursos` e coberto
pela trava HTML × manifesto.

1. **Gráficos conversando entre si (filtro cruzado).** Clicar numa
   cidade/categoria/período num cartão (ECharts, D3 chord/árvore ou
   bolha do deck.gl) recorta os outros cartões que têm a mesma
   dimensão. Filtro fica visível numa faixa no topo, com botão
   **Limpar filtro**. Número é o publicado, só recortado — nunca
   recalculado. Só é declarado quando há 2+ cartões com dimensão
   compartilhada.
2. **Mapa de verdade, offline primeiro (correção de 22/12/2026).**
   Defeito apontado pelo Gustavo: sem internet o MapLibre desenhava
   círculos em fundo branco, o Leaflet em fundo cinza e o deck.gl
   cilindros em fundo vazio, porque os três dependiam de tile e de
   contorno externo. Agora a **base cartográfica offline
   vendorizada** (`vendor/base-cartografica-br.js`, gerada por
   `motor_lake/gerar_base_cartografica.py`) desenha **sempre**:
   contorno dos municípios e das UFs do **IBGE** (dado público
   oficial) e rodovias do **Natural Earth** (domínio público), com
   procedência em `LICENCA-base-cartografica.txt`. Tile de rua do
   OpenStreetMap (`TileLayer`+`BitmapLayer`, sem token pago,
   atribuição "© contribuidores do OpenStreetMap") é só **melhoria
   online** translúcida por cima, e só entra depois de uma sonda
   confirmar rede — offline nenhum tile é pedido e o console fica
   limpo. **Nível declarado na tela:** município/UF/rodovia; rua e
   bairro só com tile online ou se o dado do projeto trouxer esse
   nível — nunca inventado. Cada mapa tem visual próprio no máximo
   da biblioteca: MapLibre com município do lugar elevado em 3D
   (`fill-extrusion`, altura = valor) e inclinação; Leaflet com
   base em painéis próprios e rótulo com direção sem sobrepor;
   deck.gl com colunas 3D (altura **e** cor = valor), halo, sigla
   da UF e rótulo nome+valor. Nos três: cor por valor com escala e
   extremos nomeados, tamanho proporcional, ranking lateral
   clicável (filtra os outros cartões), norte, escala métrica onde
   a biblioteca oferece, tooltip nome+valor+participação+município
   e clique filtrando. A base só carrega/copia quando alguma
   biblioteca de mapa está ativa, e a trava HTML × manifesto
   reprova mapa ativo sem base (e base sem mapa).
3. **Identidade visual por projeto.** No YAML do projeto/banco:

   ```yaml
   identidade:
     cor_primaria: "#820AD1"     # cabeçalho e destaques
     cor_secundaria: "#00B2A9"
     logo_arquivo: "logos/empresa.svg"   # relativo à raiz do datalake
     logo_origem: "biblioteca de SVGs originais (brand center)"
   ```

   Logo só entra com arquivo existente **e** origem declarada
   (biblioteca de originais/brand center/press kit). Sem isso, o
   cabeçalho mostra o espaço reservado e o manifesto declara o
   motivo — nenhum logo é inventado, desenhado ou escrito.
4. **Exportar print/PDF com um clique.** Botões no cabeçalho:
   **Exportar print (PNG)** compõe os gráficos com título, data de
   atualização, fonte e filtro ativo no arquivo; **Exportar PDF**
   abre a impressão do navegador com CSS de impressão (sem
   controles, cartão sem corte).
5. **Sem internet de verdade.** Bibliotecas vendorizadas em
   `motor_lake/templates/vendor/` (ECharts 6.1.0 Apache-2.0,
   D3 7.9.0 ISC + d3-sankey BSD-3-Clause, deck.gl 9.2.11 MIT;
   licenças ao lado, ~2,9 MB no repositório) e copiadas para
   `vendor/` ao lado do painel **só quando ativas**. Empresa que
   bloqueia CDN vê os gráficos; a tabela de apoio continua.

## Regra permanente — máximo visual e de performance (2026-12-22)

Definida por Gustavo e válida para **todos os projetos**, atuais e
futuros: teto de performance e do potencial que a expertise e as
bibliotecas podem proporcionar, em painel **e** Excel — visual lindo,
profissional, moderno e fácil de compreender, nunca gráfico básico só
para dizer que ligou. Cada dashboard pode usar **qualquer uma das 9
bibliotecas** (ECharts, D3, deck.gl, MapLibre GL, Three.js,
Vega-Lite/Deneb, GSAP, Leaflet, Observable Plot), podendo usar mais de
uma por projeto: a escolha depende da necessidade e de qual combina
mais visualmente com aquela análise, com selo, motivo e legenda de
cor/forma/escala dentro do cartão, acima do gráfico. Quantidade de
dashboards segue as variáveis e perspectivas do projeto, sem teto
artificial e sem repetição. Prova de entrega inclui **print e vídeo de
tudo** (painéis e Excel), renderizados sobre o código fechado.
Recurso declarado no manifesto sem marcador no HTML reprova a
publicação (trava em `conferir_visualizacao`).

Complemento permanente (22/12/2026): vale para **todos** os
dashboards do painel, não só mapa. O Gustavo fala "8 bibliotecas";
o inventário tem **9 incluindo Vega-Lite/Deneb** — a contagem é
declarada sem esconder nenhuma. Cada cartão no máximo potencial da
biblioteca que mais combina com aquela análise, qualidade das
vitrines aprovadas, nenhum gráfico básico, genérico ou que não
desenha. Auditoria cartão por cartão na prova
(`tests/prova_visual_painel.py`, Chromium real offline): linha com área
em gradiente, extremos nomeados e média/meta; barras com gradiente
e participação no rótulo; heatmap com contraste por célula; Sankey
com valor no nó; calendário com dia na célula; treemap com
participação; chord com total; paralelas com destaque e valores;
árvore com nó proporcional; cena 3D enquadrada com sombra,
arestas, rótulos legíveis e legenda no palco; Vega-Lite com total
da pilha, cantos arredondados e ordem pelo total; Observable Plot
com rótulo em cada ponto, medianas e contorno de densidade; GSAP
com posição, participação e variação entre estados (Flip
registrado antes do `getState`). A prova reprova cartão que não
desenha (pixels não-brancos), mapa sem base/rótulo/ranking/escala,
transbordo em 375px e erro de console offline.
