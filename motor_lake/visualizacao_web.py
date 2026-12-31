"""Visualização web opcional por projeto: as 9 bibliotecas JavaScript.

Decisão de arquitetura (2026-12-19, ampliada em 2026-12-22 a pedido do
Gustavo — "cadê em nosso painel nossas bibliotecas"): são NOVE
bibliotecas visuais no inventário, contadas sem esconder nenhuma —
ECharts, D3, deck.gl, MapLibre GL, Three.js, Vega-Lite, GSAP, Leaflet
e Observable Plot. Vega-Lite conta como uma das nove e é a ponte com o
Power BI (a mesma especificação declarativa roda no visual Deneb).
Todas são camada OPCIONAL do painel web, escolhida pela forma do dado
de cada análise — nunca forçadas em todo projeto e nunca substituindo
Excel, Power BI ou DAX. Cada cartão declara selo da biblioteca, motivo
da escolha e legenda de cor/forma acima do gráfico.

- Apache ECharts: gráfico pronto (linha, barra, heatmap, empilhado,
  Sankey, calendário, treemap) para série/categoria.
- D3.js (+ d3-sankey): visual customizado (fluxo da esteira, chord,
  coordenadas paralelas, árvore, rede).
- deck.gl: mapa em WebGL (bolha/hexágono/heatmap/colunas/trips) só com
  latitude/longitude de verdade.
- MapLibre GL (``grafico: mapa_ruas``): mapa de ruas vetorial com
  inclinação, para ler endereço/bairro com ponto geo real.
- Leaflet (``grafico: mapa_leve``): mapa raster leve, poucos pontos,
  aparelho fraco — o nicho dele, sem fingir que é o mais forte.
- Three.js (``grafico: cena3d``): cena 3D de colunas clicável quando a
  leitura pede altura/profundidade (categoria × categoria × valor).
- Vega-Lite (``grafico: especificacao``/``vega``): especificação
  declarativa reproduzível, a mesma gramática do Deneb no Power BI.
- Observable Plot (``grafico: exploracao``): exploração rápida de
  dispersão (medida × medida, cor por categoria).
- GSAP (+ Flip): camada de ANIMAÇÃO de transição entre estados
  (``grafico: animacao``/``mudanca`` e troca de medida/vista) — nunca
  gráfico sozinho.

Sem dado aplicável, a biblioteca NÃO carrega e a ausência fica
declarada com motivo no manifesto e no próprio painel — nada de mapa
vazio nem visual inventado. Cada biblioteca pode ser desligada por
projeto em ``visualizacao_web: {echarts: false, d3: false,
deck_gl: false}`` no projetos.yaml/bancos.yaml.

Fonte das bibliotecas: vendorizadas no repositório
(``motor_lake/templates/vendor/``, com licenças ao lado) e copiadas
para a pasta do painel só quando ativas — o painel desenha sem
internet e em empresa que bloqueia CDN.

Base cartográfica OFFLINE (correção de 22/12/2026, defeito apontado
pelo Gustavo: sem internet o mapa virava círculos em fundo branco/
cinza/vazio): ``vendor/base-cartografica-br.js`` traz contorno de
municípios e UFs (IBGE, dado público oficial) e rodovias (Natural
Earth, domínio público), gerado por
``motor_lake/gerar_base_cartografica.py`` com procedência em
``LICENCA-base-cartografica.txt``. Ela desenha SEMPRE, offline e
online; tile de rua do OpenStreetMap é só melhoria por cima quando
há internet, nunca requisito para parecer mapa. Nível declarado:
município/UF/rodovia — rua/bairro só com tile online ou dado do
projeto nesse nível, nunca inventado. A base só carrega/copia
quando alguma biblioteca de mapa (deck.gl, MapLibre, Leaflet) está
ativa no projeto.
"""
from __future__ import annotations

import re

# nome -> (rótulo leigo, uso neste projeto, scripts CDN na ordem)
BIBLIOTECAS = {
    "echarts": {
        "rotulo": "Apache ECharts",
        "uso": "gráficos do painel (linha, barras, heatmap, empilhado, Sankey, calendário e treemap)",
        "scripts": ["vendor/echarts.min.js"],
        "versao": "6.1.0", "licenca": "Apache-2.0",
        "fallback": "sem a biblioteca, cada cartão abre na tabela de valores",
    },
    "d3": {
        "rotulo": "D3.js",
        "uso": "fluxo da esteira e visuais sob medida (chord, coordenadas paralelas, árvore e rede)",
        "scripts": ["vendor/d3.min.js", "vendor/d3-sankey.min.js"],
        "versao": "7.9.0 + d3-sankey 0.12.3", "licenca": "ISC/BSD-3-Clause",
        "fallback": "sem a biblioteca, o fluxo abre na tabela por tabela da esteira",
    },
    "deck_gl": {
        "rotulo": "deck.gl",
        "uso": "mapa em WebGL (bolha, hexágono, heatmap, colunas 3D, arcos e trips)",
        "scripts": ["vendor/deck.gl.min.js"],
        "versao": "9.2.11", "licenca": "MIT",
        "fallback": "sem a biblioteca, o mapa abre na tabela de valores por lugar",
    },
    "maplibre": {
        "rotulo": "MapLibre GL",
        "uso": "mapa de ruas vetorial com inclinação (grafico: mapa_ruas), para ler bairro/endereço com ponto real",
        "scripts": ["vendor/maplibre-gl.js"],
        "estilos": ["vendor/maplibre-gl.css"],
        "versao": "4.7.1", "licenca": "BSD-3-Clause",
        "fallback": "sem a biblioteca, o mapa de ruas abre na tabela de valores por lugar",
    },
    "three": {
        "rotulo": "Three.js",
        "uso": "cena 3D de colunas clicável (grafico: cena3d): altura = valor, profundidade = segunda categoria",
        "scripts": ["vendor/three.min.js"],
        "versao": "r160", "licenca": "MIT",
        "fallback": "sem a biblioteca, a cena 3D abre na tabela de valores",
    },
    "vega_lite": {
        "rotulo": "Vega-Lite (ponte Power BI/Deneb)",
        "uso": "especificação declarativa reproduzível (grafico: especificacao/vega), a mesma gramática do Deneb no Power BI",
        "scripts": ["vendor/vega.min.js", "vendor/vega-lite.min.js"],
        "versao": "Vega 6.4.3 + Vega-Lite 6.5.0", "licenca": "BSD-3-Clause",
        "fallback": "sem a biblioteca, a especificação abre na tabela de valores",
    },
    "gsap": {
        "rotulo": "GSAP (+ Flip)",
        "uso": "animação de transição entre estados (grafico: animacao/mudanca, troca de medida/vista) — camada de movimento, não gráfico sozinho",
        "scripts": ["vendor/gsap.min.js", "vendor/Flip.min.js"],
        "versao": "3.15.1", "licenca": "GSAP Standard License (GreenSock, não é OSI)",
        "fallback": "sem a biblioteca, a mudança de estado é instantânea e os números ficam na tabela",
    },
    "leaflet": {
        "rotulo": "Leaflet",
        "uso": "mapa raster leve para poucos pontos e aparelho fraco (grafico: mapa_leve)",
        "scripts": ["vendor/leaflet.js"],
        "estilos": ["vendor/leaflet.css"],
        "versao": "1.9.4", "licenca": "BSD-2-Clause",
        "fallback": "sem a biblioteca, o mapa leve abre na tabela de valores por lugar",
    },
    "observable_plot": {
        "rotulo": "Observable Plot",
        "uso": "exploração rápida de dispersão medida × medida com cor por categoria (grafico: exploracao); depende do D3, que entra junto só neste cartão",
        "scripts": ["vendor/d3.min.js", "vendor/plot.umd.min.js"],
        "versao": "0.6.19", "licenca": "ISC",
        "fallback": "sem a biblioteca, a exploração abre na tabela de valores",
    },
    "uplot": {"rotulo":"uPlot","uso":"telemetria/série densa leve","scripts":["vendor/uplot.min.js"],"estilos":["vendor/uplot.min.css"],"versao":"1.6.32","licenca":"MIT","fallback":"tabela de valores"},
    "plotly": {"rotulo":"Plotly.js","uso":"científico/3D estatístico interativo","scripts":["vendor/carregar-gzip-b64.js"],"versao":"4.4.0","licenca":"MIT","fallback":"tabela de valores"},
    "perspective": {"rotulo":"Perspective","uso":"pivô/streaming WASM","scripts":["vendor/perspective/perspective.js","vendor/perspective/perspective-viewer.js","vendor/perspective/perspective-viewer-datagrid.js","vendor/perspective/perspective-viewer-d3fc.js"],"estilos":["vendor/perspective/themes.css"],"versao":"5.14.0","licenca":"Apache-2.0","fallback":"tabela"},
    "mosaic": {"rotulo":"Mosaic/DuckDB","uso":"exploração milhões de linhas DuckDB-WASM","scripts":["vendor/mosaic.min.js"],"versao":"vgplot/mosaic-core + DuckDB-WASM eh","licenca":"BSD-3-Clause/MIT","fallback":"tabela"},
    "cytoscape": {"rotulo":"Cytoscape.js","uso":"rede com análise de grafo","scripts":["vendor/cytoscape.min.js"],"versao":"3.35.1","licenca":"MIT","fallback":"tabela origem/destino"},
    "sigma": {"rotulo":"Sigma.js","uso":"rede gigante WebGL","scripts":["vendor/sigma.min.js"],"versao":"4.1.4 + graphology 0.26.0","licenca":"MIT","fallback":"tabela origem/destino"},
    "lightweight_charts": {"rotulo":"Lightweight Charts","uso":"financeiro candlestick/volume","scripts":["vendor/lightweight-charts.min.js"],"versao":"5.4.0","licenca":"Apache-2.0 + atribuição TradingView","fallback":"tabela OHLC"},
    "cesium": {"rotulo":"CesiumJS","uso":"globo 3D geoespacial","scripts":["vendor/carregar-gzip-b64.js"],"estilos":["vendor/cesium/Widgets/widgets.css"],"versao":"1.148.1","licenca":"Apache-2.0","fallback":"mapa 2D/tabela"},
    "openlayers": {"rotulo":"OpenLayers","uso":"GIS profissional/projeções","scripts":["vendor/openlayers.min.js"],"estilos":["vendor/openlayers.min.css"],"versao":"10.11.0","licenca":"BSD-2-Clause","fallback":"tabela geo"},
    "turf": {"rotulo":"Turf.js","uso":"cálculo geoespacial que acompanha mapa","scripts":["vendor/turf.min.js"],"versao":"7.5.1","licenca":"MIT","fallback":"sem cálculo geo no navegador"},
    "konva": {"rotulo":"Konva","uso":"editor 2D/planta/anotação","scripts":["vendor/konva.min.js"],"versao":"10.14.0","licenca":"MIT","fallback":"tabela de objetos"},
    "pixijs": {"rotulo":"PixiJS","uso":"GPU 2D partículas/sprites","scripts":["vendor/pixijs.min.js"],"versao":"8.24.0","licenca":"MIT","fallback":"tabela de valores"},
    "babylon": {"rotulo":"Babylon.js","uso":"motor 3D completo/inspeção","scripts":["vendor/babylon.min.js"],"versao":"9.40.0","licenca":"Apache-2.0","fallback":"tabela de valores"},
    "react_flow": {"rotulo":"React Flow","uso":"editor de fluxo/nós React","scripts":["vendor/react-flow.min.js"],"estilos":["vendor/react-flow.min.css"],"versao":"13.1.0","licenca":"MIT","fallback":"tabela de nós/ligações"},
    "gridstack": {"rotulo":"Gridstack","uso":"dashboard arrastável pelo usuário","scripts":["vendor/gridstack.min.js"],"estilos":["vendor/gridstack.min.css"],"versao":"14.2.0","licenca":"MIT","fallback":"layout fixo"},
    "evidence": {"rotulo":"Evidence","uso":"componente BI Evidence BarChart","scripts":["vendor/evidence.min.js"],"versao":"core-components 5.4.2","licenca":"MIT","fallback":"tabela"},
    "chart_js": {"rotulo":"Chart.js","uso":"gráfico simples leve stack Chart.js","scripts":["vendor/chart.umd.min.js"],"versao":"4.6.4","licenca":"MIT","fallback":"tabela de valores"},
    "recharts": {"rotulo":"Recharts/shadcn Charts","uso":"produto React/shadcn","scripts":["vendor/recharts.min.js"],"versao":"3.11.3","licenca":"MIT","fallback":"tabela de valores"},
    "nivo": {"rotulo":"Nivo","uso":"React calendário/chord/sunburst/barras","scripts":["vendor/nivo.min.js"],"versao":"0.99.0","licenca":"MIT","fallback":"tabela de valores"},
    "visx": {"rotulo":"visx","uso":"primitivas D3 em React","scripts":["vendor/visx.min.js"],"versao":"4.0.0","licenca":"MIT","fallback":"tabela de valores"},
    "carbon_charts": {"rotulo":"Carbon Charts IBM","uso":"design system IBM Carbon","scripts":["vendor/carbon.min.js"],"estilos":["vendor/carbon.min.css"],"versao":"1.27.28","licenca":"Apache-2.0","fallback":"tabela de valores"},
    "antv": {"rotulo":"AntV G2/G6/L7","uso":"ecossistema Ant gráfico/rede/geo","scripts":["vendor/antv.min.js"],"versao":"G2 5.4.9 + G6 5.1.1 + L7 3.0.1","licenca":"MIT","fallback":"tabela de valores"},
    "fabric_js": {"rotulo":"Fabric.js","uso":"editor 2D SVG stack Fabric","scripts":["vendor/fabric.min.js"],"versao":"7.4.0","licenca":"MIT","fallback":"tabela de objetos"},
}

# Base cartográfica offline compartilhada pelas 3 bibliotecas de mapa
# (não é biblioteca: é dado geográfico aberto vendorizado). Só entra
# no painel quando deck.gl, MapLibre ou Leaflet está ativo.
BASE_CARTOGRAFICA = "vendor/base-cartografica-br.js"
BIBLIOTECAS_MAPA = ("deck_gl", "maplibre", "leaflet")
FONTE_BASE_CARTOGRAFICA = (
    "base cartográfica offline vendorizada (municípios/UFs do IBGE, "
    "dado público oficial; rodovias do Natural Earth, domínio "
    "público) desenhada sempre; tiles do OpenStreetMap só como "
    "melhoria online, nunca requisito")

# Contagem declarada, sem esconder: 9 bibliotecas visuais no inventário.
# Vega-Lite é uma das nove E a ponte com o Power BI (Deneb) — não é
# "8 + 1 escondida": o manifesto e o rodapé do painel dizem as 9.
TOTAL_BIBLIOTECAS = 32
CONTAGEM_DECLARADA = (
    "32 bibliotecas JavaScript no motor: 9 núcleo + 16 especialistas + "
    "7 stack específica. Só carrega a ativa deste projeto; ausência, "
    "status de renderização e motivo ficam declarados. Todas têm adaptador no painel; só carrega a ativa.")


# Limiares dos recursos elevados (2026-12-20): recurso só entra onde o
# dado justifica — série curta não ganha régua de zoom, mapa com poucas
# cidades não ganha hexágono, e nada disso é forçado em todo projeto.
LIMIAR_DATAZOOM_PERIODOS = 24      # linha com mais de 24 períodos
LIMIAR_LTTB_PONTOS = 2000          # série grande: amostragem LTTB
LIMIAR_PROGRESSIVO_PONTOS = 5000   # renderização progressiva
LIMIAR_HEXAGONO_PONTOS = 300       # geo + volume p/ agregação hexagonal
LIMIAR_HEATMAP_GEO_PONTOS = 1000   # muitos pontos: concentração, não bolha
LIMIAR_COLUNAS3D_LUGARES = 50      # poucos lugares agregados: coluna 3D
LIMIAR_CALENDARIO_DIAS = 60        # dado dia a dia de verdade

# gráfico -> biblioteca que desenha (decisão por tipo de dado, não domínio)
BIBLIOTECA_POR_GRAFICO = {
    "linha": "echarts", "barras": "echarts", "heatmap": "echarts",
    "empilhado": "echarts", "sankey": "echarts", "calendario": "echarts",
    "treemap": "echarts", "chord": "d3", "paralelas": "d3",
    "arvore": "d3", "mapa": "deck_gl", "trips": "deck_gl",
    "heatmap_geo": "deck_gl", "colunas3d": "deck_gl",
    "mapa_ruas": "maplibre", "mapa_leve": "leaflet",
    "cena3d": "three", "especificacao": "vega_lite",
    "vega": "vega_lite", "exploracao": "observable_plot",
    "animacao": "gsap", "mudanca": "gsap",
    "telemetria": "uplot", "cientifico": "plotly", "rede": "cytoscape",
    "rede_gigante": "sigma", "financeiro": "lightweight_charts",
    "gis": "openlayers", "calculo_geo": "turf", "editor_2d": "konva",
    "particulas_gpu": "pixijs", "cena_babylon": "babylon",
    "editor_fluxo": "react_flow", "dashboard_arrastavel": "gridstack",
    "grafico_simples": "chart_js", "react_shadcn": "recharts",
    "react_barras": "nivo", "react_d3": "visx", "ibm_carbon": "carbon_charts",
    "antv_ecossistema": "antv", "editor_svg": "fabric_js", "globo_3d": "cesium", "pivo_streaming": "perspective", "filtro_cruzado_grande": "mosaic", "relatorio_sql": "evidence",
}

# visual avançado -> (biblioteca, o que o dado precisa ter)
VISUAIS_AVANCADOS = {
    "sankey": ("echarts", "fluxo entre etapas (origem, destino e valor)"),
    "calendario": ("echarts", "dado dia a dia ao longo de meses"),
    "treemap": ("echarts", "hierarquia com valor (2+ níveis)"),
    "chord": ("d3", "migração origem→destino da mesma entidade"),
    "paralelas": ("d3", "itens comparáveis em 4+ dimensões numéricas"),
    "arvore": ("d3", "hierarquia navegável com soma dos filhos"),
    "rede_fisica": ("d3", "relações publicadas (fluxo/modelo)"),
    "trips": ("deck_gl", "trajetória com latitude, longitude e horário"),
    "heatmap_geo": ("deck_gl", "muitos pontos com latitude/longitude"),
    "colunas3d": ("deck_gl", "valor agregado por lugar com coordenada"),
    "hexagono": ("deck_gl", "geo com 300+ lugares"),
    "mapa_ruas": ("maplibre", "ponto com latitude/longitude para ler rua/bairro"),
    "mapa_leve": ("leaflet", "poucos pontos com latitude/longitude (mapa leve)"),
    "cena3d": ("three", "categoria × categoria × valor para ler em altura/profundidade"),
    "especificacao": ("vega_lite", "categoria/tempo × valor com especificação declarativa reproduzível"),
    "exploracao": ("observable_plot", "duas medidas numéricas comparáveis item a item"),
    "animacao": ("gsap", "dois estados comparáveis (período × categoria) para animar a mudança"),
}


# Selo do cartão: biblioteca + motivo da escolha (forma do dado) +
# legenda de cor/forma/tamanho, sempre dentro do cartão acima do
# gráfico. {medida} e {serie} são preenchidos com o rótulo real.
MOTIVO_POR_GRAFICO = {
    "linha": "série no tempo pede linha com zoom e meta declarada",
    "barras": "comparação de categorias pede ranking em barras",
    "heatmap": "duas categorias cruzadas pedem matriz de calor",
    "empilhado": "composição percentual por categoria pede barras empilhadas",
    "sankey": "fluxo origem→destino sem ciclo pede faixas proporcionais",
    "calendario": "dado dia a dia pede calendário de calor",
    "treemap": "hierarquia com valor pede retângulos proporcionais",
    "chord": "migração origem→destino com ida e volta pede cordas",
    "paralelas": "itens em 4+ dimensões numéricas pedem coordenadas paralelas",
    "arvore": "hierarquia navegável pede árvore com soma dos filhos",
    "mapa": "latitude/longitude com volume pede mapa WebGL",
    "trips": "trajetória com horário pede mapa animado no tempo",
    "heatmap_geo": "muitos pontos geo pedem concentração, não bolha",
    "colunas3d": "poucos lugares agregados pedem coluna 3D no mapa",
    "mapa_ruas": "ponto geo para ler rua/bairro pede mapa de ruas vetorial com inclinação",
    "mapa_leve": "poucos pontos geo em aparelho fraco pedem mapa raster leve",
    "cena3d": "categoria × categoria × valor pede cena 3D clicável (altura e profundidade)",
    "especificacao": "especificação declarativa reproduzível, a mesma que roda no Deneb do Power BI",
    "vega": "especificação declarativa reproduzível, a mesma que roda no Deneb do Power BI",
    "exploracao": "duas medidas item a item pedem dispersão de exploração rápida",
    "animacao": "dois estados comparáveis pedem animação da mudança (ranking que se move)",
    "mudanca": "dois estados comparáveis pedem animação da mudança (ranking que se move)",
    "tabela": "leitura de conferência pede tabela, sem biblioteca de gráfico",
}
LEGENDA_POR_GRAFICO = {
    "linha": "Cor = cada série ({serie}); altura da linha = {medida} no período; área em gradiente = volume da tendência; pinos = maior e menor do período; número no fim da linha = último valor; linha tracejada = meta declarada, ou a média do período quando não há meta.",
    "barras": "Comprimento da barra = {medida}; número ao lado = valor e participação no total; azul = acima da média, laranja = abaixo da média (ou cor declarada da categoria); linha tracejada = média; maior em cima.",
    "heatmap": "Cor da célula = {medida} (claro = menor, escuro = maior; extremos na escala ao lado); linha × coluna = as duas categorias.",
    "empilhado": "Cor = parte da composição ({serie}); comprimento de cada pedaço = participação em {medida}; cada barra soma 100%.",
    "sankey": "Largura da faixa = {medida} que flui da origem ao destino; cor = etapa de origem.",
    "calendario": "Cor do dia = {medida} (claro = menor, escuro = maior; extremos na escala); dia vazio = sem dado, nunca zero fingido.",
    "treemap": "Área do retângulo = {medida}; cor = grupo maior; nome e valor escritos em cada retângulo.",
    "chord": "Espessura da corda = {medida} da origem ao destino; cor = categoria de origem; arco = total da categoria.",
    "paralelas": "Cada linha = um item ligando suas dimensões; cor = item; altura em cada eixo = valor daquela dimensão.",
    "arvore": "Posição = hierarquia (pai → filhos); número ao lado do nome = soma de {medida} daquele ramo.",
    "mapa": "Área da bolha/anel = parte do lugar no total de {medida}; cor da coluna/bolha = valor (claro = menor, escuro = maior, extremos na escala do mapa); posição = latitude/longitude reais sobre a base offline de municípios/UFs/rodovias (IBGE/Natural Earth).",
    "trips": "Linha em movimento = trajetória no tempo; cor = camada; arco = origem→destino.",
    "heatmap_geo": "Cor do fundo = concentração de {medida} (claro = pouca, escuro = muita); posição = latitude/longitude reais.",
    "colunas3d": "Altura da coluna = {medida} do lugar; cor da coluna = valor (claro = menor, escuro = maior, extremos na escala do mapa); posição = latitude/longitude reais sobre a base offline de municípios/UFs/rodovias (IBGE/Natural Earth).",
    "mapa_ruas": "Círculo sobre a base offline de municípios/UFs/rodovias (IBGE/Natural Earth): tamanho e cor = {medida} do lugar (claro = menor, escuro = maior, extremos na escala do mapa); município do lugar elevado em 3D com altura = valor; posição = latitude/longitude reais; clique filtra os outros gráficos. Rua/bairro só com tile online do OpenStreetMap.",
    "mapa_leve": "Círculo sobre a base offline de municípios/UFs/rodovias (IBGE/Natural Earth): tamanho e cor = {medida} do lugar (claro = menor, escuro = maior, extremos na escala do mapa); posição = latitude/longitude reais; clique filtra os outros gráficos. Rua/bairro só com tile online do OpenStreetMap.",
    "cena3d": "Coluna 3D: altura = {medida} (valor escrito no topo), cor = primeira categoria (legenda no palco), profundidade (fileira) = segunda categoria; arraste para girar, clique numa coluna para filtrar.",
    "especificacao": "Comprimento da barra = {medida}; cor = categoria; a especificação Vega-Lite completa fica aberta abaixo do gráfico.",
    "vega": "Comprimento da barra = {medida}; cor = categoria; a especificação Vega-Lite completa fica aberta abaixo do gráfico.",
    "exploracao": "Cada ponto = um item, com nome e valor escritos; posição horizontal/vertical = as duas medidas; cor = categoria; linhas tracejadas = medianas (acima/abaixo do típico); contorno azul = onde os itens se concentram.",
    "animacao": "Comprimento da barra = {medida} no período mostrado; cor = categoria; o movimento entre períodos é a mudança de valor e de posição no ranking.",
    "mudanca": "Comprimento da barra = {medida} no período mostrado; cor = categoria; o movimento entre períodos é a mudança de valor e de posição no ranking.",
    "tabela": "Sem cor nem forma: número publicado por linha, maior em cima.",
}


def selo_cartao(grafico, medida_rotulo="valor", serie_rotulo=None):
    """Selo da biblioteca + motivo + legenda cor/forma do cartão."""
    nome = BIBLIOTECA_POR_GRAFICO.get(grafico)
    legenda = LEGENDA_POR_GRAFICO.get(
        grafico, "Cor e forma declaradas no próprio gráfico; números na tabela.")
    legenda = legenda.replace("{medida}", str(medida_rotulo or "valor"))                      .replace("{serie}", str(serie_rotulo or "categoria"))
    return {
        "biblioteca": nome,
        "rotulo_biblioteca": (BIBLIOTECAS[nome]["rotulo"] if nome
                              else "Tabela (sem biblioteca)"),
        "motivo_biblioteca": MOTIVO_POR_GRAFICO.get(
            grafico, (BIBLIOTECAS[nome]["uso"] if nome else
                      "forma do dado deste relatório")),
        "legenda": legenda,
        "como_ler": (f"Leia o título como pergunta. Compare {medida_rotulo} "
                     "entre as categorias; maior altura/comprimento = maior "
                     "valor. O número exato está no rótulo e na tabela."),
        "leitura": ("O destaque acima do gráfico nomeia maior, menor e "
                    "concentração com os números deste recorte."),
        "decisao": ("Use a leitura para priorizar a categoria de maior "
                    "impacto e confira a tabela antes de decidir."),
        "anatomia": ["titulo-pergunta", "como-ler", "legenda-acima",
                     "numero-contexto", "grafico", "rotulos-visiveis",
                     "leitura-evidencia", "decisao", "selo-biblioteca",
                     "fonte-tabela"],
    }


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def detectar_visuais(agrupar_por, linhas, medidas):
    """Quais visuais avançados ESTE dado justifica — e por que os outros não.

    Decisão pela forma do dado (colunas e volume), nunca pelo nome do
    domínio: vale para e-commerce, RH, hospital e domínio nunca visto.
    """
    por = list(agrupar_por or [])
    linhas = [l for l in (linhas or []) if isinstance(l, dict)]
    nomes_medidas = [m.get("nome") if isinstance(m, dict) else m
                     for m in (medidas or [])]
    tem_origem_destino = "origem" in por and "destino" in por
    # Sankey é fluxo sem volta (DAG): migração que vai e volta tem
    # ciclo e o ECharts recusa — esse dado é chord, não Sankey.
    ciclo = False
    if tem_origem_destino:
        grafo = {}
        for l in linhas:
            grafo.setdefault(str(l.get("origem")), set()).add(str(l.get("destino")))
        visitando, visitado = set(), set()
        def _dfs(no):
            if no in visitando:
                return True
            if no in visitado:
                return False
            visitando.add(no)
            achou = any(_dfs(v) for v in grafo.get(no, ()))
            visitando.discard(no); visitado.add(no)
            return achou
        ciclo = any(_dfs(n) for n in list(grafo))
    geo = relatorio_tem_geo(por, linhas)
    pontos_geo = sum(1 for l in linhas
                     if _num(l.get("latitude")) and _num(l.get("longitude")))
    tem_tempo = any(c in por for c in
                    ("horario", "hora", "timestamp", "data_hora", "momento"))
    dias = {str(l.get(por[0]))[:10] for l in linhas} if por else set()
    dia_a_dia = bool(por) and len(dias) >= LIMIAR_CALENDARIO_DIAS and all(
        len(d) == 10 and d[4] == "-" for d in dias if d != "None")
    hierarquia = len([c for c in por
                      if c not in ("latitude", "longitude")]) >= 2
    categorias = [c for c in por if c not in ("latitude", "longitude")]
    distintos = {c: {str(l.get(c)) for l in linhas} for c in categorias}
    dois_estados = (len(categorias) >= 2
                    and len(distintos[categorias[0]]) >= 2
                    and len(distintos[categorias[1]]) >= 2)
    aplicavel = {
        "sankey": tem_origem_destino and not ciclo,
        "calendario": dia_a_dia,
        "treemap": hierarquia and not tem_origem_destino and not geo,
        "chord": tem_origem_destino,
        "paralelas": len(nomes_medidas) >= 4 and len(linhas) >= 5,
        "arvore": hierarquia and not tem_origem_destino and not geo,
        "rede_fisica": False,  # vem do fluxo/modelo, não do relatório
        "trips": geo and tem_tempo,
        "heatmap_geo": geo and pontos_geo >= LIMIAR_HEATMAP_GEO_PONTOS,
        "colunas3d": geo and 0 < pontos_geo <= LIMIAR_COLUNAS3D_LUGARES,
        "hexagono": geo and pontos_geo >= LIMIAR_HEXAGONO_PONTOS,
        "mapa_ruas": geo,
        "mapa_leve": geo and pontos_geo <= 1000,
        "cena3d": bool(categorias and not geo and not tem_origem_destino
                       and 2 <= len(linhas) <= 120),
        "especificacao": bool(linhas and nomes_medidas and categorias),
        "exploracao": len(nomes_medidas) >= 2 and len(linhas) >= 3,
        "animacao": dois_estados,
    }
    return {
        nome: {"biblioteca": bib, "aplicavel": bool(aplicavel[nome]),
               "requer": requer,
               "motivo_ausencia": "" if aplicavel[nome] else
               f"sem {requer} neste relatório: visual não inventado"}
        for nome, (bib, requer) in VISUAIS_AVANCADOS.items()
    }



def recursos_echarts(grafico, *, periodos, pontos, meta_declarada=False):
    """Recursos ECharts que ESTE relatório justifica, com motivo."""
    linha = grafico == "linha"
    return {
        "dataset_encode": linha,
        "data_zoom": bool(linha and periodos > LIMIAR_DATAZOOM_PERIODOS),
        "amostragem_lttb": bool(linha and pontos > LIMIAR_LTTB_PONTOS),
        "progressivo": bool(pontos > LIMIAR_PROGRESSIVO_PONTOS),
        "meta_declarada": bool(meta_declarada),
        "periodos": int(periodos), "pontos": int(pontos),
    }


def recursos_deckgl(pontos_geo, *, grafico=None, tem_tempo=False):
    """Recurso deck.gl só onde geo/volume/tempo justificam."""
    return {
        "hexagono": bool(pontos_geo >= LIMIAR_HEXAGONO_PONTOS),
        "heatmap_geo": bool(grafico == "heatmap_geo"
                            or pontos_geo >= LIMIAR_HEATMAP_GEO_PONTOS),
        "colunas3d": bool(grafico == "colunas3d"
                          or 0 < pontos_geo <= LIMIAR_COLUNAS3D_LUGARES),
        "trips": bool(grafico == "trips" and tem_tempo),
        "arco": bool(grafico == "trips"),
        "pontos_geo": int(pontos_geo),
    }


def configuracao_visualizacao(projeto: dict | None) -> dict:
    """Lê ``visualizacao_web`` do projeto; padrão: as nove habilitadas.

    Valor não-booleano é erro de configuração nomeado (a validação de
    config também reprova); aqui, qualquer coisa que não seja ``False``
    explícito mantém habilitada para não desligar em silêncio.
    """
    cfg = (projeto or {}).get("visualizacao_web") or {}
    if not isinstance(cfg, dict):
        cfg = {}
    return {nome: cfg.get(nome) is not False for nome in BIBLIOTECAS}


def _coordenada_valida(valor) -> bool:
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def relatorio_tem_geo(agrupar_por, linhas) -> bool:
    """True se o agrupamento traz latitude+longitude com coordenada real."""
    por = list(agrupar_por or [])
    if "latitude" not in por or "longitude" not in por:
        return False
    return any(
        isinstance(l, dict)
        and _coordenada_valida(l.get("latitude"))
        and _coordenada_valida(l.get("longitude"))
        and -90 <= l["latitude"] <= 90
        and -180 <= l["longitude"] <= 180
        for l in (linhas or [])
    )


def decidir_visualizacao(projeto: dict | None, *, relatorios, camadas_mapa,
                         fluxo: bool) -> dict:
    """Decide, por biblioteca, se ela entra neste projeto — e declara por quê.

    ``relatorios`` é a lista do manifesto (com ``grafico``), ``camadas_mapa``
    as camadas deck.gl já montadas e ``fluxo`` se há dados do fluxo D3.
    """
    habilitadas = configuracao_visualizacao(projeto)
    graficos = {(r.get("grafico") or "barras") for r in (relatorios or [])}
    libs_dos_relatorios = {BIBLIOTECA_POR_GRAFICO[g] for g in graficos
                           if g in BIBLIOTECA_POR_GRAFICO}
    # GSAP é camada de animação: entra quando há transição de estado
    # de verdade (fluxo com troca de vista, seletor de medida com 2+
    # medidas, ou gráfico animacao/mudanca) — nunca sozinho.
    transicao_estado = bool(fluxo) or any(
        len(r.get("medidas") or []) >= 2 for r in (relatorios or [])) or any(
        len(c.get("medidas") or []) >= 2 for c in (camadas_mapa or []))
    aplicavel = {nome: nome in libs_dos_relatorios for nome in BIBLIOTECAS}
    aplicavel["d3"] = bool(fluxo) or aplicavel["d3"]
    aplicavel["deck_gl"] = bool(camadas_mapa) or aplicavel["deck_gl"]
    aplicavel["gsap"] = aplicavel["gsap"] or transicao_estado
    motivos_ausencia = {
        "echarts": "nenhum relatório com gráfico ECharts neste projeto "
                   "(só KPI/tabela ou visual de outra biblioteca)",
        "d3": "sem fluxo da esteira nem relatório chord/paralelas/árvore: "
              "visual sob medida não se aplica",
        "deck_gl": "sem latitude/longitude neste projeto: "
                   "mapa não se aplica e não é inventado",
        "maplibre": "nenhum relatório mapa_ruas com latitude/longitude "
                    "neste projeto: mapa de ruas não se aplica",
        "three": "nenhum relatório cena3d neste projeto: cena 3D não se "
                 "aplica a esta forma de dado",
        "vega_lite": "nenhum relatório especificacao/vega neste projeto: "
                     "a ponte declarativa com o Deneb não foi pedida",
        "gsap": "sem transição de estado neste painel (sem fluxo, sem "
                "seletor de medida e sem gráfico animacao/mudanca): "
                "animação não entra sozinha",
        "leaflet": "nenhum relatório mapa_leve com latitude/longitude "
                   "neste projeto: mapa leve não se aplica",
        "observable_plot": "nenhum relatório exploracao (medida × medida) "
                           "neste projeto: exploração não se aplica",
    }
    bibliotecas = {}
    for nome, info in BIBLIOTECAS.items():
        hab, apl = habilitadas[nome], aplicavel[nome]
        if not hab:
            motivo = "desligada neste projeto (visualizacao_web no YAML)"
        elif not apl:
            motivo = motivos_ausencia.get(nome, f"nenhum relatório aplicável a {info['rotulo']} neste projeto")
        else:
            motivo = ""
        bibliotecas[nome] = {
            "rotulo": info["rotulo"],
            "uso": info["uso"],
            "versao": info["versao"],
            "licenca": info["licenca"],
            "habilitada": hab,
            "aplicavel": apl,
            "ativa": bool(hab and apl),
            "motivo_ausencia": motivo,
            "fonte": (f"vendorizada no painel (vendor/, versão "
                      f"{info['versao']}, licença {info['licenca']}) — "
                      "desenha sem internet"
                      + (f"; {FONTE_BASE_CARTOGRAFICA}"
                         if nome in BIBLIOTECAS_MAPA else "")),
            "fallback": info["fallback"],
        }
    return {"total_bibliotecas": TOTAL_BIBLIOTECAS,
            "contagem_declarada": CONTAGEM_DECLARADA,
            "bibliotecas": bibliotecas}


def conferir_visualizacao(manifesto: dict, html_painel: str) -> list:
    """Trava: o HTML entregue carrega exatamente as bibliotecas ativas.

    Biblioteca ativa sem script no HTML = gráfico que nunca desenha;
    biblioteca inativa com script = peso/CDN à toa e promessa falsa.
    Ausência sem motivo declarado também reprova.
    """
    problemas = []
    viz = (manifesto or {}).get("visualizacao_web")
    if not isinstance(viz, dict) or not isinstance(viz.get("bibliotecas"), dict):
        return ["painel web: manifesto sem a decisão de visualização web "
                "(visualizacao_web) — ausência não declarada"]
    if viz.get("total_bibliotecas") not in (None, TOTAL_BIBLIOTECAS):
        problemas.append(
            f"painel web: contagem de bibliotecas declarada "
            f"({viz.get('total_bibliotecas')}) diverge do inventário "
            f"({TOTAL_BIBLIOTECAS})")
    # presença por tag data-biblioteca: o d3.min.js é compartilhado
    # (D3 e dependência do Observable Plot) — quem manda é a tag, não
    # a URL solta. URL sem tag conta como carregando (HTML antigo).
    etiquetadas = {}
    for m in _TAG_BIBLIOTECA.finditer(html_painel or ""):
        url = m.group("src") or m.group("href")
        if url:
            etiquetadas.setdefault(m.group("nome"), set()).add(url)
    urls_etiquetadas = set().union(*etiquetadas.values()) if etiquetadas else set()
    for nome, info in BIBLIOTECAS.items():
        estado = viz["bibliotecas"].get(nome)
        if not isinstance(estado, dict):
            problemas.append(f"painel web: biblioteca {nome} sem estado "
                             "declarado no manifesto")
            continue
        for url in info["scripts"] + info.get("estilos", []):
            presente = url in etiquetadas.get(nome, set()) or (
                url in (html_painel or "") and url not in urls_etiquetadas)
            if estado.get("ativa") and not presente:
                problemas.append(
                    f"painel web: {info['rotulo']} ativa no manifesto mas "
                    f"o arquivo não está no HTML ({url})")
            if not estado.get("ativa") and presente:
                problemas.append(
                    f"painel web: {info['rotulo']} inativa "
                    f"({estado.get('motivo_ausencia') or 'sem motivo'}) mas "
                    "o arquivo continua carregando no HTML")
        if not estado.get("ativa") and not estado.get("motivo_ausencia"):
            problemas.append(
                f"painel web: {info['rotulo']} fora do painel sem motivo "
                "declarado")
    # base cartográfica offline: presente se e somente se alguma
    # biblioteca de mapa está ativa — mapa ativo sem base volta ao
    # defeito do fundo vazio; base sem mapa é peso à toa
    mapa_ativo = any((viz["bibliotecas"].get(n) or {}).get("ativa")
                     for n in BIBLIOTECAS_MAPA)
    # presença é a TAG que carrega o arquivo (o nome também aparece
    # em comentário do código, que não carrega nada)
    base_presente = bool(re.search(
        r'<script[^>]*data-biblioteca="base_cartografica"[^>]*src="'
        + re.escape(BASE_CARTOGRAFICA) + r'"', html_painel or ""))
    if mapa_ativo and not base_presente:
        problemas.append(
            "painel web: biblioteca de mapa ativa mas a base "
            f"cartográfica offline não está no HTML ({BASE_CARTOGRAFICA})"
            " — sem internet o mapa desenharia em fundo vazio")
    if base_presente and not mapa_ativo:
        problemas.append(
            "painel web: base cartográfica offline carregando sem "
            "nenhuma biblioteca de mapa ativa (peso à toa)")
    marcadores = {
        "data_zoom": "dataZoom", "amostragem_lttb": "sampling",
        "progressivo": "progressive", "meta_declarada": "markLine",
        "dataset_encode": "dataset", "hexagono": "HexagonLayer",
        "rede_fisica": "forceSimulation", "sankey": "sankey",
        "calendario": "calendar", "treemap": "treemap",
        "chord": "chord", "paralelas": "paralelas", "arvore": "arvore",
        "trips": "TripsLayer", "heatmap_geo": "HeatmapLayer",
        "colunas3d": "ColumnLayer", "arco": "ArcLayer",
        "filtro_cruzado": "aplicarFiltroCruzado",
        "filtro_cruzado_completo": "FILTROS_ATIVOS",
        "visao_salva": "salvarVisao",
        "detalhe_ao_clicar": "mostrarDetalheAoClicar",
        "mapa_ruas": "TileLayer",
        "base_cartografica": "baseCartografica",
        "exportacao": "exportarPainel",
        "offline": "vendor/",
        "identidade_visual": "aplicarIdentidade",
        "mapa_leve": "desenharMapaLeve",
        "cena3d": "desenharCena3d",
        "especificacao": "desenharEspecificacaoVega",
        "vega": "desenharEspecificacaoVega",
        "exploracao": "desenharExploracaoPlot",
        "animacao": "desenharAnimacaoGsap",
        "mudanca": "desenharAnimacaoGsap",
        "selo_biblioteca": "selo-biblioteca",
        "maximo_visual": "MÁXIMO VISUAL",
        "expandir_cartao": "botao-expandir",
        "baixar_png_cartao": "baixarPngCartao",
        "toolbox_echarts": "saveAsImage",
    }
    for nome, marcador in marcadores.items():
        if (viz.get("recursos") or {}).get(nome) and marcador not in (html_painel or ""):
            problemas.append(
                f"painel web: recurso {nome} declarado no manifesto mas "
                f"ausente no HTML ({marcador}) — promessa falsa")
    return problemas


_TAG_BIBLIOTECA = re.compile(
    r'<(?:script|link)[^>]*data-biblioteca="(?P<nome>[a-z0-9_]+)"[^>]*?'
    r'(?:src="(?P<src>[^"]+)"|href="(?P<href>[^"]+)")[^>]*>'
    r'(?:</script>)?\n?')


def remover_scripts_inativos(html_painel: str, decisao: dict) -> str:
    """Tira do HTML <script>/<link> de biblioteca inativa neste projeto.

    Só carrega script (e CSS) ativo: biblioteca fora do manifesto não
    pesa no painel nem finge presença.
    """
    ativas = {nome for nome, estado
              in (decisao.get("bibliotecas") or {}).items()
              if estado.get("ativa")}
    # a base cartográfica não é biblioteca: entra se qualquer mapa
    # (deck.gl/MapLibre/Leaflet) estiver ativo, sai se nenhum estiver
    if ativas & set(BIBLIOTECAS_MAPA):
        ativas.add("base_cartografica")

    def _troca(m):
        return m.group(0) if m.group("nome") in ativas else ""

    return _TAG_BIBLIOTECA.sub(_troca, html_painel)


_COR_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def identidade_visual(projeto: dict | None) -> dict:
    """Identidade do painel declarada no YAML — nunca inventada.

    ``identidade: {cor_primaria, cor_secundaria, logo_arquivo,
    logo_origem}``. Cor inválida cai para o padrão declarado; logo só
    entra se o arquivo existir (conferido em painel.py) e a origem
    for declarada (biblioteca de originais/brand center) — sem isso,
    espaço reservado e ausência declarada, nunca logo desenhado.
    """
    cfg = (projeto or {}).get("identidade") or {}
    if not isinstance(cfg, dict):
        cfg = {}
    def cor(chave, padrao):
        v = cfg.get(chave)
        return v if isinstance(v, str) and _COR_HEX.match(v) else padrao
    return {
        "cor_primaria": cor("cor_primaria", "#1F4E78"),
        "cor_secundaria": cor("cor_secundaria", "#B85518"),
        "logo_arquivo": cfg.get("logo_arquivo") or None,
        "logo_origem": cfg.get("logo_origem") or None,
        "logo": None,
        "logo_motivo_ausencia": (
            "sem logo declarado no YAML (identidade.logo_arquivo + "
            "logo_origem da biblioteca de originais): espaço reservado, "
            "nenhum logo inventado"),
    }


def recursos_produto(relatorios, camadas_mapa, bibliotecas) -> dict:
    """Os cinco níveis de produto, só onde o dado justifica."""
    dims = []
    for r in relatorios or []:
        dims += list(r.get("agrupar_por") or [])
    for c in camadas_mapa or []:
        dims += list(c.get("rotulos") or [])
    compartilhada = len(dims) != len(set(dims))
    total_cartoes = len(relatorios or []) + (1 if camadas_mapa else 0)
    return {
        "filtro_cruzado": bool(total_cartoes >= 2 and compartilhada),
        "mapa_ruas": bool((bibliotecas.get("deck_gl") or {}).get("ativa")
                          or (bibliotecas.get("maplibre") or {}).get("ativa")),
        "base_cartografica": bool(
            any((bibliotecas.get(n) or {}).get("ativa")
                for n in BIBLIOTECAS_MAPA)),
        "selo_biblioteca": True,
        "identidade_visual": True,
        "exportacao": True,
        "offline": True,
        # Regra permanente 2026-12-22: todo projeto no máximo visual e
        # de performance das bibliotecas, onde o dado justificar.
        "maximo_visual": True,
        "expandir_cartao": bool(total_cartoes),
        "baixar_png_cartao": bool(total_cartoes),
        "toolbox_echarts": bool((bibliotecas.get("echarts") or {}).get("ativa")),
    }
