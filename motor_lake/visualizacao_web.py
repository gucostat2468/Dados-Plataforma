"""Visualização web opcional por projeto: ECharts, D3 e deck.gl.

Decisão de arquitetura (2026-12-19, aprovada pelo Gustavo): as três
bibliotecas são uma camada OPCIONAL do painel web, escolhida pelo tipo
de dado de cada projeto — nunca forçadas em todo projeto e nunca
substituindo Excel, Power BI ou DAX.

- Apache ECharts: gráfico pronto (linha, barra, heatmap, empilhado)
  quando há relatório com série/categoria para desenhar.
- D3.js (+ d3-sankey): visual customizado que não existe pronto —
  aqui, o fluxo Sankey "da origem ao gold" da esteira.
- deck.gl: mapa em WebGL só quando há latitude/longitude de verdade
  (relatório ``grafico: mapa`` ou agrupamento com latitude+longitude).

Sem dado aplicável, a biblioteca NÃO carrega e a ausência fica
declarada com motivo no manifesto e no próprio painel — nada de mapa
vazio nem visual inventado. Cada biblioteca pode ser desligada por
projeto em ``visualizacao_web: {echarts: false, d3: false,
deck_gl: false}`` no projetos.yaml/bancos.yaml.

Fonte das bibliotecas: vendorizadas no repositório
(``motor_lake/templates/vendor/``, com licenças ao lado) e copiadas
para a pasta do painel só quando ativas — o painel desenha sem
internet e em empresa que bloqueia CDN. O mapa de ruas usa tiles
abertos do OpenStreetMap quando há internet; sem internet, cai para
o fundo simples declarado e os números continuam na tabela.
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
}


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
    """Lê ``visualizacao_web`` do projeto; padrão: as três habilitadas.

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
    aplicavel = {
        "echarts": "echarts" in libs_dos_relatorios,
        "d3": bool(fluxo) or "d3" in libs_dos_relatorios,
        "deck_gl": bool(camadas_mapa) or "deck_gl" in libs_dos_relatorios,
    }
    motivos_ausencia = {
        "echarts": "nenhum relatório com gráfico ECharts neste projeto "
                   "(só KPI/tabela ou visual de outra biblioteca)",
        "d3": "sem fluxo da esteira nem relatório chord/paralelas/árvore: "
              "visual sob medida não se aplica",
        "deck_gl": "sem latitude/longitude neste projeto: "
                   "mapa não se aplica e não é inventado",
    }
    bibliotecas = {}
    for nome, info in BIBLIOTECAS.items():
        hab, apl = habilitadas[nome], aplicavel[nome]
        if not hab:
            motivo = "desligada neste projeto (visualizacao_web no YAML)"
        elif not apl:
            motivo = motivos_ausencia[nome]
        else:
            motivo = ""
        bibliotecas[nome] = {
            "rotulo": info["rotulo"],
            "uso": info["uso"],
            "habilitada": hab,
            "aplicavel": apl,
            "ativa": bool(hab and apl),
            "motivo_ausencia": motivo,
            "fonte": f"vendorizada no painel (vendor/, versão {info['versao']}, licença {info['licenca']}) — desenha sem internet",
            "fallback": info["fallback"],
        }
    return {"bibliotecas": bibliotecas}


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
    for nome, info in BIBLIOTECAS.items():
        estado = viz["bibliotecas"].get(nome)
        if not isinstance(estado, dict):
            problemas.append(f"painel web: biblioteca {nome} sem estado "
                             "declarado no manifesto")
            continue
        for url in info["scripts"]:
            presente = url in (html_painel or "")
            if estado.get("ativa") and not presente:
                problemas.append(
                    f"painel web: {info['rotulo']} ativa no manifesto mas "
                    f"o script não está no HTML ({url})")
            if not estado.get("ativa") and presente:
                problemas.append(
                    f"painel web: {info['rotulo']} inativa "
                    f"({estado.get('motivo_ausencia') or 'sem motivo'}) mas "
                    "o script continua carregando no HTML")
        if not estado.get("ativa") and not estado.get("motivo_ausencia"):
            problemas.append(
                f"painel web: {info['rotulo']} fora do painel sem motivo "
                "declarado")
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
        "exportacao": "exportarPainel",
        "offline": "vendor/",
        "identidade_visual": "aplicarIdentidade",
    }
    for nome, marcador in marcadores.items():
        if (viz.get("recursos") or {}).get(nome) and marcador not in (html_painel or ""):
            problemas.append(
                f"painel web: recurso {nome} declarado no manifesto mas "
                f"ausente no HTML ({marcador}) — promessa falsa")
    return problemas


_SCRIPT_BIBLIOTECA = re.compile(
    r'<script[^>]*data-biblioteca="(?P<nome>[a-z0-9_]+)"[^>]*></script>\n?')


def remover_scripts_inativos(html_painel: str, decisao: dict) -> str:
    """Tira do HTML o <script> de biblioteca inativa neste projeto."""
    ativas = {nome for nome, estado
              in (decisao.get("bibliotecas") or {}).items()
              if estado.get("ativa")}

    def _troca(m):
        return m.group(0) if m.group("nome") in ativas else ""

    return _SCRIPT_BIBLIOTECA.sub(_troca, html_painel)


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
        "mapa_ruas": bool((bibliotecas.get("deck_gl") or {}).get("ativa")),
        "identidade_visual": True,
        "exportacao": True,
        "offline": True,
    }
