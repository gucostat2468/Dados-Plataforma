"""Catálogo das 32 bibliotecas visuais e seletor por dashboard.

Regra permanente (Gustavo, 2026-12-25): acervo de 32 bibliotecas —
núcleo 9 + 16 especialistas + 7 de stack específica — gravado NO MOTOR, não só na memória.
Para cada dashboard, o seletor escolhe a biblioteca que mais combina
com a pergunta, a forma do dado, o volume e o destino, e devolve o
motivo em linguagem simples (selo do cartão).

Sem limite por projeto (Gustavo, 2026-12-25): painel pode usar
quantas das 25 a demanda pedir — 10, as 25, 30 dashboards cada um
com a melhor biblioteca. Biblioteca
catalogada mas ainda não vendorizada no motor NÃO promete renderizar:
o seletor declara o status e o fallback (tabela de valores) até a
biblioteca entrar vendorizada, com licença ao lado, em PR próprio.

Status conferido na main bbec5d2: as 9 do núcleo estão vendorizadas
e renderizam offline no painel. As 16 especialistas e as 7 de stack
específica só mudam para vendorizada com arquivo, licença, adaptador
e prova de renderização no mesmo PR.
"""
from __future__ import annotations

# status_motor: "vendorizada" desenha hoje no painel offline;
# "catalogada" está no acervo e é escolhida pelo seletor, mas só
# renderiza depois de vendorizada (licença conferida na versão).
CATALOGO = {
    # --- núcleo 9 ---
    "echarts": {"rotulo": "Apache ECharts", "camada": "nucleo",
                "licenca": "Apache-2.0", "status_motor": "vendorizada",
                "vence_em": "dashboard web de produto, série/categoria, volume, zoom, filtro cruzado",
                "nao_usar": "visual sob medida que não existe pronto (D3) ou telemetria extrema (uPlot)"},
    "d3": {"rotulo": "D3.js", "camada": "nucleo", "licenca": "ISC",
           "status_motor": "vendorizada",
           "vence_em": "visual sob medida, star schema, chord, rede customizada pequena",
           "nao_usar": "gráfico comum de produto (ECharts é mais rápido de montar)"},
    "observable_plot": {"rotulo": "Observable Plot", "camada": "nucleo",
                        "licenca": "ISC", "status_motor": "vendorizada",
                        "vence_em": "exploração e editorial rápido, facetas",
                        "nao_usar": "painel de produto com filtro cruzado pesado"},
    "vega_lite": {"rotulo": "Vega-Lite/Deneb", "camada": "nucleo",
                  "licenca": "BSD-3", "status_motor": "vendorizada",
                  "vence_em": "declarativo e ponte para Power BI (Deneb), agregando no DAX",
                  "nao_usar": "URL externa no visual ou volume sem agregar"},
    "deck_gl": {"rotulo": "deck.gl", "camada": "nucleo", "licenca": "MIT",
                "status_motor": "vendorizada",
                "vence_em": "geo/volume/fluxo em GPU, hexágono, arcos, trips",
                "nao_usar": "mapa simples de bairro (Leaflet/MapLibre)"},
    "maplibre": {"rotulo": "MapLibre GL", "camada": "nucleo",
                 "licenca": "BSD-3", "status_motor": "vendorizada",
                 "vence_em": "mapa de rua/bairro, inclinação e 3D leve, base offline",
                 "nao_usar": "GIS oficial com projeção/WMS (OpenLayers)"},
    "leaflet": {"rotulo": "Leaflet", "camada": "nucleo", "licenca": "BSD-2",
                "status_motor": "vendorizada",
                "vence_em": "mapa simples e leve, sem WebGL, celular fraco",
                "nao_usar": "volume geo grande em GPU (deck.gl)"},
    "three_js": {"rotulo": "Three.js", "camada": "nucleo", "licenca": "MIT",
                 "status_motor": "vendorizada",
                 "vence_em": "cena 3D operacional real (galpão, porto, planta)",
                 "nao_usar": "gráfico 3D decorativo ou motor com física (Babylon.js)"},
    "gsap": {"rotulo": "GSAP", "camada": "nucleo",
             "licenca": "licença própria gratuita (conferir na vendorização)",
             "status_motor": "vendorizada",
             "vence_em": "movimento que explica mudança (não desenha gráfico)",
             "nao_usar": "animação decorativa ou sem movimento reduzido"},
    # --- especialistas 16 ---
    "uplot": {"rotulo": "uPlot", "camada": "especialista", "licenca": "MIT",
              "status_motor": "vendorizada",
              "vence_em": "telemetria e série temporal densa, leve e rápida",
              "nao_usar": "dashboard comum (ECharts vence)"},
    "plotly": {"rotulo": "Plotly.js", "camada": "especialista", "licenca": "MIT",
               "status_motor": "vendorizada",
               "vence_em": "científico/estatístico: superfície, contorno, paralelo, violin",
               "nao_usar": "painel leve de produto (pesado)"},
    "perspective": {"rotulo": "Perspective", "camada": "especialista",
                    "licenca": "Apache-2.0", "status_motor": "vendorizada",
                    "vence_em": "grade/pivô/streaming com milhões de linhas",
                    "nao_usar": "gráfico executivo simples"},
    "mosaic": {"rotulo": "Mosaic/DuckDB", "camada": "especialista",
               "licenca": "BSD-3", "status_motor": "vendorizada",
               "vence_em": "filtro cruzado sobre DuckDB, milhões de linhas",
               "nao_usar": "projeto pequeno sem banco analítico"},
    "cytoscape": {"rotulo": "Cytoscape.js", "camada": "especialista",
                  "licenca": "MIT", "status_motor": "vendorizada",
                  "vence_em": "rede com análise: caminho, centralidade, layout",
                  "nao_usar": "rede decorativa pequena (D3)"},
    "sigma": {"rotulo": "Sigma.js", "camada": "especialista", "licenca": "MIT",
              "status_motor": "vendorizada",
              "vence_em": "rede gigante em WebGL, centenas de milhares de nós",
              "nao_usar": "rede média com análise (Cytoscape)"},
    "lightweight_charts": {"rotulo": "Lightweight Charts",
                           "camada": "especialista",
                           "licenca": "Apache-2.0 + atribuição TradingView",
                           "status_motor": "vendorizada",
                           "vence_em": "candles/financeiro rápido",
                           "nao_usar": "indicador de negócio comum"},
    "cesium": {"rotulo": "CesiumJS", "camada": "especialista",
               "licenca": "Apache-2.0 (ion é serviço pago à parte)",
               "status_motor": "vendorizada",
               "vence_em": "globo, terreno, 3D Tiles, cidade 3D",
               "nao_usar": "mapa de bairro (MapLibre)"},
    "openlayers": {"rotulo": "OpenLayers", "camada": "especialista",
                   "licenca": "BSD-2", "status_motor": "vendorizada",
                   "vence_em": "GIS sério: projeções, WMS/WFS, camadas oficiais",
                   "nao_usar": "mapa de produto comum"},
    "turf": {"rotulo": "Turf.js", "camada": "especialista", "licenca": "MIT",
             "status_motor": "vendorizada",
             "vence_em": "cálculo geoespacial (distância, buffer, interseção, Voronoi)",
             "nao_usar": "não desenha sozinho; acompanha o mapa"},
    "konva": {"rotulo": "Konva", "camada": "especialista", "licenca": "MIT",
              "status_motor": "vendorizada",
              "vence_em": "editor 2D: planta, anotação, arrastar objeto",
              "nao_usar": "gráfico de dados comum"},
    "pixijs": {"rotulo": "PixiJS", "camada": "especialista", "licenca": "MIT",
               "status_motor": "vendorizada",
               "vence_em": "GPU 2D: partículas, sprites, cena viva",
               "nao_usar": "dashboard analítico"},
    "babylon": {"rotulo": "Babylon.js", "camada": "especialista",
                "licenca": "Apache-2.0", "status_motor": "vendorizada",
                "vence_em": "motor 3D completo: física, editor, inspeção",
                "nao_usar": "cena 3D simples (Three.js)"},
    "react_flow": {"rotulo": "React Flow", "camada": "especialista",
                   "licenca": "MIT", "status_motor": "vendorizada",
                   "vence_em": "editor de fluxo/nós em React",
                   "nao_usar": "gráfico analítico"},
    "gridstack": {"rotulo": "Gridstack", "camada": "especialista",
                  "licenca": "MIT", "status_motor": "vendorizada",
                  "vence_em": "dashboard arrastável pelo usuário",
                  "nao_usar": "layout fixo de relatório"},
    "evidence": {"rotulo": "Evidence", "camada": "especialista",
                 "licenca": "MIT", "status_motor": "vendorizada",
                 "vence_em": "relatório BI em SQL + Markdown versionado",
                 "nao_usar": "painel interativo de produto"},
    # --- stack específica 7 ---
    "chart_js": {"rotulo": "Chart.js", "camada": "stack", "licenca": "MIT",
                 "status_motor": "vendorizada",
                 "vence_em": "gráfico simples e leve em stack Chart.js",
                 "nao_usar": "dashboard de produto complexo (ECharts)"},
    "recharts": {"rotulo": "Recharts/shadcn Charts", "camada": "stack",
                 "licenca": "MIT", "status_motor": "vendorizada",
                 "vence_em": "produto React com shadcn/ui",
                 "nao_usar": "painel offline sem React"},
    "nivo": {"rotulo": "Nivo", "camada": "stack", "licenca": "MIT",
             "status_motor": "vendorizada",
             "vence_em": "React com calendário, chord e sunburst",
             "nao_usar": "painel offline sem React"},
    "visx": {"rotulo": "visx", "camada": "stack", "licenca": "MIT",
             "status_motor": "vendorizada",
             "vence_em": "primitivas D3 em produto React",
             "nao_usar": "painel offline sem React"},
    "carbon_charts": {"rotulo": "Carbon Charts IBM", "camada": "stack",
                      "licenca": "Apache-2.0", "status_motor": "vendorizada",
                      "vence_em": "empresa no design system IBM Carbon",
                      "nao_usar": "identidade visual fora do Carbon"},
    "antv": {"rotulo": "AntV G2/G6/L7", "camada": "stack", "licenca": "MIT",
             "status_motor": "vendorizada",
             "vence_em": "ecossistema Ant: gráfico, rede e geo",
             "nao_usar": "sobrepor ECharts/Cytoscape/mapas sem ganho provado"},
    "fabric_js": {"rotulo": "Fabric.js", "camada": "stack", "licenca": "MIT",
                  "status_motor": "vendorizada",
                  "vence_em": "editor 2D com SVG em stack Fabric",
                  "nao_usar": "gráfico analítico comum (Konva/ECharts)"},
}

assert len(CATALOGO) == 32, "acervo permanente tem 32 bibliotecas"

# forma do dado/pergunta -> ranking (melhor primeiro) com motivo leigo.
# O seletor ajusta por volume/destino; nunca escolhe por molde anterior.
_RANKING = {
    "serie_temporal": [("echarts", "série no tempo com zoom e rótulo é o forte dela"),
                       ("uplot", "se a série ficar densa demais, ela aguenta mais pontos"),
                       ("observable_plot", "leitura editorial rápida da tendência")],
    "telemetria": [("uplot", "telemetria densa pede desenho leve e rápido"),
                   ("echarts", "se virar dashboard de produto, ela assume")],
    "categoria": [("echarts", "ranking de categorias com rótulo visível, maior em cima"),
                  ("observable_plot", "comparação editorial simples")],
    "composicao": [("echarts", "parte do todo com percentual em cada fatia"),
                   ("d3", "composição sob medida quando o pronto não basta")],
    "distribuicao": [("echarts", "histograma/box com leitura guiada"),
                     ("plotly", "distribuição científica (violin/contorno)")],
    "correlacao": [("echarts", "dispersão com nome em cada ponto"),
                   ("plotly", "correlação científica multidimensional")],
    "matriz_calor": [("echarts", "matriz de calor com legenda de cor e valor na célula"),
                     ("d3", "matriz sob medida com ordenação própria")],
    "fluxo": [("echarts", "fluxo origem→destino (Sankey) pronto e legível"),
              ("d3", "fluxo com ciclo ou desenho sob medida (chord)")],
    "hierarquia": [("echarts", "hierarquia com valor (treemap) e drill"),
                   ("d3", "árvore navegável sob medida")],
    "rede": [("cytoscape", "rede que precisa de análise (caminho, centralidade)"),
             ("d3", "rede pequena sob medida"),
             ("sigma", "rede gigante em WebGL")],
    "geo_mapa": [("maplibre", "mapa de rua/bairro com base offline"),
                 ("leaflet", "mapa simples e leve para celular fraco"),
                 ("openlayers", "camada oficial/GIS sério")],
    "geo_volume": [("deck_gl", "milhares de pontos geo em GPU sem travar"),
                   ("maplibre", "base de rua por baixo do volume")],
    "geo_calculo": [("turf", "o cálculo geo (buffer, distância, Voronoi) é dela"),
                    ("maplibre", "desenha o resultado do cálculo no mapa")],
    "gis_oficial": [("openlayers", "projeção e camada oficial (WMS/WFS) é o forte dela"),
                    ("maplibre", "mapa de produto quando não é GIS oficial")],
    "globo_3d": [("cesium", "globo/terreno/cidade 3D de verdade"),
                 ("deck_gl", "volume geo sobre o globo")],
    "cena_3d": [("three_js", "cena 3D operacional com poucos objetos"),
                ("babylon", "se precisar de física/editor, o motor completo assume")],
    "financeiro_candles": [("lightweight_charts", "candle rápido é a especialidade dela"),
                           ("echarts", "indicador financeiro comum sem candle")],
    "cientifico": [("plotly", "superfície/contorno/paralelo científico"),
                   ("echarts", "leitura executiva do mesmo dado")],
    "pivo_streaming": [("perspective", "pivô e grade com milhões de linhas ao vivo"),
                       ("echarts", "resumo executivo do pivô")],
    "filtro_cruzado_grande": [("mosaic", "filtro cruzado sobre milhões de linhas no DuckDB"),
                              ("echarts", "filtro cruzado de dashboard comum")],
    "editorial": [("observable_plot", "leitura editorial com facetas, rápida de montar"),
                  ("evidence", "relatório versionado em SQL+Markdown")],
    "relatorio_sql": [("evidence", "BI em SQL+Markdown versionado no Git"),
                      ("observable_plot", "gráfico editorial dentro do relatório")],
    "powerbi": [("vega_lite", "Deneb leva o visual declarativo para dentro do Power BI"),
                ("echarts", "referência web do mesmo visual")],
    "movimento": [("gsap", "movimento que explica a mudança, com movimento reduzido"),
                  ("d3", "transição sob medida do visual")],
    "editor_2d": [("konva", "arrastar/anotar objeto em planta 2D"),
                  ("d3", "desenho vetorial sob medida sem editor")],
    "editor_fluxo": [("react_flow", "editor de nós/fluxo em React"),
                     ("d3", "fluxo só para leitura, sem editar")],
    "dashboard_arrastavel": [("gridstack", "usuário arrasta e monta o próprio dashboard"),
                             ("echarts", "gráficos dentro dos cartões arrastáveis")],
    "particulas_gpu": [("pixijs", "partículas/sprites em GPU 2D"),
                       ("three_js", "se a cena virar 3D de verdade")],
    "grafico_simples": [("chart_js", "gráfico simples e leve na stack Chart.js"),
                        ("echarts", "dashboard de produto com mais recurso")],
    "react_shadcn": [("recharts", "produto React com shadcn/ui"),
                     ("echarts", "painel offline sem React")],
    "react_calendario": [("nivo", "calendário/chord/sunburst em React"),
                         ("echarts", "calendário de produto offline")],
    "react_d3": [("visx", "primitivas D3 em React"),
                 ("d3", "visual sob medida offline sem React")],
    "ibm_carbon": [("carbon_charts", "design system IBM Carbon da empresa"),
                   ("echarts", "identidade própria fora do Carbon")],
    "antv_ecossistema": [("antv", "ecossistema Ant já adotado"),
                         ("echarts", "gráfico de produto sem ecossistema Ant")],
    "editor_svg": [("fabric_js", "editor 2D com SVG na stack Fabric"),
                   ("konva", "editor 2D offline sem Fabric")],
}

FORMAS = tuple(_RANKING)


def escolher_biblioteca(forma, *, pontos=0, destino="web",
                        biblioteca_anterior=None, persona=None,
                        aparelho=None, stack=None, interacao=None,
                        estilo=None):
    """Escolhe a melhor biblioteca das 32 para UM dashboard.

    ``forma`` é a forma da pergunta/dado (ver FORMAS), ``pontos`` o
    volume aproximado e ``destino`` web/powerbi/editorial. Devolve
    escolha, motivo leigo, alternativas, status no motor e selo do
    cartão. Forma desconhecida é erro nomeado — nunca chute.
    """
    if forma not in _RANKING:
        raise ValueError(
            f"forma de dashboard desconhecida: {forma!r} "
            f"(válidas: {', '.join(FORMAS)})")
    ranking = list(_RANKING[forma])
    motivo_volume = ""
    # Volume muda o vencedor de verdade, não por gosto.
    if forma == "serie_temporal" and pontos > 200_000:
        ranking = [ranking[1], ranking[0], ranking[2]]
        motivo_volume = f" com {pontos} pontos, a leveza vence o dashboard pronto"
    if forma == "rede" and pontos > 50_000:
        ranking = [("sigma", "rede gigante em WebGL"),
                   ("cytoscape", "análise da rede amostrada")]
        motivo_volume = f" com {pontos} nós, só WebGL desenha sem travar"
    if destino == "powerbi" and forma != "powerbi":
        ranking = [("vega_lite", "destino Power BI: Deneb desenha dentro do relatório"),
                   ranking[0]]
    # Stack declarada do cliente pode promover a biblioteca da stack,
    # mas só quando ela é candidata real da forma; nunca por chute.
    stack_map = {"chart.js": "chart_js", "react": "recharts",
                 "shadcn": "recharts", "nivo": "nivo", "visx": "visx",
                 "carbon": "carbon_charts", "ibm": "carbon_charts",
                 "antv": "antv", "fabric": "fabric_js"}
    stack_lib = stack_map.get(str(stack or "").strip().lower())
    if stack_lib and any(n == stack_lib for n, _ in ranking):
        ranking = [(n, m) for n, m in ranking if n == stack_lib] +                   [(n, m) for n, m in ranking if n != stack_lib]
    # Anti-repetição: se a anterior empataria no topo e há alternativa
    # da mesma forma, a alternativa vence e o motivo declara.
    repetiu = bool(biblioteca_anterior and ranking[0][0] == biblioteca_anterior
                   and len(ranking) > 1)
    if repetiu:
        ranking = [ranking[1], ranking[0]] + ranking[2:]
    nome, motivo = ranking[0]
    info = CATALOGO[nome]
    vendorizada = info["status_motor"] == "vendorizada"
    return {
        "biblioteca": nome,
        "rotulo": info["rotulo"],
        "camada": info["camada"],
        "licenca": info["licenca"],
        "motivo": motivo + motivo_volume + (
            "; trocada para não repetir a biblioteca do dashboard anterior"
            if repetiu else ""),
        "alternativas": [n for n, _ in ranking[1:]],
        "auditoria_selecao": {
            "forma": forma, "pontos": pontos, "destino": destino,
            "persona": persona, "aparelho": aparelho, "stack": stack,
            "interacao": interacao, "estilo": estilo,
            "candidatas": [n for n, _ in ranking],
            "criterio": ("forma/pergunta, volume, destino/stack, "
                         "persona, aparelho, interacao, estilo, "
                         "renderizacao offline e anti-repeticao"),
            "aleatorio": False,
        },
        "status_motor": info["status_motor"],
        "pode_renderizar_agora": vendorizada,
        "fallback": ("desenha offline no painel" if vendorizada else
                     "catalogada no acervo; até vendorizar com licença ao "
                     "lado, o cartão abre na tabela de valores — sem "
                     "promessa falsa de gráfico"),
        "selo": f"{info['rotulo']} — {motivo}",
        "anatomia_obrigatoria": [
            "titulo-pergunta com periodo", "como ler em frase leiga",
            "legenda de cor/forma/escala acima do grafico",
            "numero com contexto (meta/anterior, absoluto e %)",
            "rotulo visivel sem amontoar", "leitura so com evidencia",
            "decisao/proximo passo", "selo biblioteca + motivo",
            "fonte e frescor", "tabela com os mesmos numeros",
        ],
    }


def escolher_para_projeto(dashboards):
    """Escolhe por dashboard e resume o projeto (acervo ≠ instalação).

    ``dashboards``: lista de dicts com ``nome``, ``forma`` e opcionais
    ``pontos``/``destino``. SEM limite de bibliotecas por projeto:
    30 dashboards podem usar as 32, cada um com a melhor escolha.
    """
    # Anti-repetição é entre ENTREGAS, não entre cartões do mesmo
    # projeto: dentro do projeto, cada dashboard usa a melhor
    # biblioteca para ele, sem teto de quantidade. Só troca se o
    # chamador declarar biblioteca_anterior
    # (a da entrega anterior) naquele dashboard.
    escolhas = []
    for d in dashboards or []:
        e = escolher_biblioteca(
            d["forma"], pontos=d.get("pontos", 0),
            destino=d.get("destino", "web"),
            biblioteca_anterior=d.get("biblioteca_anterior"),
            persona=d.get("persona"), aparelho=d.get("aparelho"),
            stack=d.get("stack"), interacao=d.get("interacao"),
            estilo=d.get("estilo"))
        escolhas.append({"dashboard": d.get("nome") or d["forma"], **e})
    distintas = sorted({e["biblioteca"] for e in escolhas})
    return {
        "escolhas": escolhas,
        "bibliotecas_do_projeto": distintas,
        # Sem alerta de quantidade: regra de Gustavo (2026-12-25) —
        # usar quantas das 32 a demanda pedir, sem se limitar.
        "alerta": "",
        "nao_vendorizadas": sorted({e["biblioteca"] for e in escolhas
                                    if not e["pode_renderizar_agora"]}),
    }


def _normalizar(texto):
    import unicodedata
    t = unicodedata.normalize("NFKD", str(texto or ""))
    return " ".join("".join(c for c in t if not unicodedata.combining(c))
                    .lower().split())


def planejar_dashboards(variaveis, analises):
    """Quantidade FLEXÍVEL de dashboards, nascida do projeto.

    Regra de Gustavo (2026-12-25): não existe número-alvo — nem 5,
    nem 10, nem 30, nem 50. A quantidade é o resultado de inventariar
    as variáveis do projeto e as análises que elas sustentam: projeto
    enxuto gera poucos dashboards, projeto rico gera muitos, e nenhum
    dashboard nasce só para encher painel.

    ``variaveis``: inventário do projeto (nomes das colunas/medidas).
    ``analises``: lista de dicts com ``pergunta``, ``forma`` e
    ``variaveis`` (as que a análise usa), opcionais ``pontos``,
    ``destino``, ``nome`` e ``biblioteca_anterior``.

    Travas (defeito nomeado, nunca silencioso):
    - análise sem pergunta, sem forma válida ou sem variável: erro;
    - análise citando variável fora do inventário: erro nomeando;
    - análise repetida (mesma pergunta + mesmas variáveis + mesma
      forma, ignorando acento/caixa): erro nomeando — repetir para
      atingir quantidade é proibido;
    - variável do inventário sem nenhuma análise: NÃO vira dashboard
      inventado; volta em ``variaveis_sem_analise`` para decisão
      declarada (entra numa análise nova ou fica fora com motivo).
    """
    inventario = [str(v) for v in (variaveis or [])]
    if not inventario:
        raise ValueError("inventário de variáveis vazio: sem variável "
                         "inventariada não nasce dashboard")
    conhecidas = set(inventario)
    vistas = {}
    dashboards = []
    usadas = set()
    for i, a in enumerate(analises or []):
        pergunta = str(a.get("pergunta") or "").strip()
        forma = a.get("forma")
        vars_analise = [str(v) for v in (a.get("variaveis") or [])]
        rotulo = a.get("nome") or pergunta or f"análise {i + 1}"
        if not pergunta:
            raise ValueError(f"análise sem pergunta: {rotulo!r}")
        if forma not in _RANKING:
            raise ValueError(f"forma desconhecida em {rotulo!r}: {forma!r}")
        if not vars_analise:
            raise ValueError(
                f"análise sem variável do projeto: {rotulo!r} — "
                "dashboard nasce de variável real, não de enfeite")
        fora = [v for v in vars_analise if v not in conhecidas]
        if fora:
            raise ValueError(
                f"variável fora do inventário em {rotulo!r}: "
                f"{', '.join(fora)}")
        chave = (_normalizar(pergunta), tuple(sorted(vars_analise)), forma)
        if chave in vistas:
            raise ValueError(
                f"análise repetida proibida: {rotulo!r} repete "
                f"{vistas[chave]!r} (mesma pergunta, variáveis e forma) "
                "— quantidade nasce da necessidade, nunca de repetição")
        vistas[chave] = rotulo
        usadas.update(vars_analise)
        dashboards.append({
            "nome": a.get("nome") or pergunta,
            "pergunta": pergunta,
            "forma": forma,
            "variaveis": vars_analise,
            "pontos": a.get("pontos", 0),
            "destino": a.get("destino", "web"),
            "biblioteca_anterior": a.get("biblioteca_anterior"),
            "persona": a.get("persona"), "aparelho": a.get("aparelho"),
            "stack": a.get("stack"), "interacao": a.get("interacao"),
            "estilo": a.get("estilo"),
        })
    plano = escolher_para_projeto(dashboards)
    return {
        # A quantidade é RESULTADO, nunca meta: len das análises
        # válidas e distintas que as variáveis sustentam.
        "quantidade_dashboards": len(dashboards),
        "dashboards": dashboards,
        "escolhas": plano["escolhas"],
        "bibliotecas_do_projeto": plano["bibliotecas_do_projeto"],
        "nao_vendorizadas": plano["nao_vendorizadas"],
        "variaveis_sem_analise": [v for v in inventario if v not in usadas],
        "regra": ("quantidade flexível: nasce das variáveis e análises "
                  "do projeto, sem número-alvo e sem repetir análise "
                  "para encher painel"),
    }
