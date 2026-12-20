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

Fonte das bibliotecas: CDN pública (jsDelivr), versão fixada abaixo.
Não vendorizamos: são centenas de KB por biblioteca e o painel já
declara o fallback honesto — sem internet, os números continuam nas
tabelas de apoio de cada cartão. Limite declarado: empresa que
bloqueia CDN externa vê as tabelas, não os gráficos; o caminho para
offline total é vendorizar sob demanda, não por padrão.
"""
from __future__ import annotations

import re

# nome -> (rótulo leigo, uso neste projeto, scripts CDN na ordem)
BIBLIOTECAS = {
    "echarts": {
        "rotulo": "Apache ECharts",
        "uso": "gráficos do painel (linha, barras, heatmap, empilhado)",
        "scripts": ["https://cdn.jsdelivr.net/npm/echarts@6.1.0/dist/echarts.min.js"],
        "fallback": "sem a biblioteca, cada cartão abre na tabela de valores",
    },
    "d3": {
        "rotulo": "D3.js",
        "uso": "fluxo Sankey da origem ao gold (visual customizado)",
        "scripts": [
            "https://cdn.jsdelivr.net/npm/d3@7.9.0/dist/d3.min.js",
            "https://cdn.jsdelivr.net/npm/d3-sankey@0.12.3/dist/d3-sankey.min.js",
        ],
        "fallback": "sem a biblioteca, o fluxo abre na tabela por tabela da esteira",
    },
    "deck_gl": {
        "rotulo": "deck.gl",
        "uso": "mapa em WebGL com bolhas por lugar (latitude/longitude)",
        "scripts": ["https://cdn.jsdelivr.net/npm/deck.gl@9.2.11/dist.min.js"],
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


def recursos_deckgl(pontos_geo):
    """Hexágono só com geo + volume; bolha continua sendo o padrão."""
    return {"hexagono": bool(pontos_geo >= LIMIAR_HEXAGONO_PONTOS),
            "pontos_geo": int(pontos_geo)}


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
    tem_grafico = any((r.get("grafico") or "barras") != "tabela"
                      for r in (relatorios or []))
    aplicavel = {
        "echarts": tem_grafico,
        "d3": bool(fluxo),
        "deck_gl": bool(camadas_mapa),
    }
    motivos_ausencia = {
        "echarts": "nenhum relatório com gráfico neste projeto "
                   "(só KPI/tabela): nada para desenhar",
        "d3": "sem dados do fluxo da esteira neste projeto: "
              "o Sankey origem→gold não se aplica",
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
            "fonte": "CDN pública (jsDelivr), versão fixada",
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
        "rede_fisica": "forceSimulation",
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
