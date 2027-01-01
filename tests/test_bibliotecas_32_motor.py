"""32 bibliotecas no motor: catálogo, seletor, painel e vendor."""
from pathlib import Path

import pytest

from motor_lake.catalogo_bibliotecas import CATALOGO, escolher_biblioteca
from motor_lake.visualizacao_web import (
    BIBLIOTECAS, BIBLIOTECA_POR_GRAFICO, TOTAL_BIBLIOTECAS,
    decidir_visualizacao, remover_scripts_inativos, selo_cartao)

TEMPLATES = Path(__file__).resolve().parent.parent / "motor_lake" / "templates"
HTML = (TEMPLATES / "painel.html").read_text(encoding="utf-8")
PENDENTES = set()


def test_catalogo_e_painel_tem_as_mesmas_32():
    assert len(CATALOGO) == TOTAL_BIBLIOTECAS == len(BIBLIOTECAS) == 32
    # nomes internos equivalentes (three/three_js)
    assert set(BIBLIOTECAS) - {"three"} == set(CATALOGO) - {"three_js"}


def test_32_vendorizadas_com_arquivo():
    vend = {n for n, i in CATALOGO.items()
            if i["status_motor"] == "vendorizada"}
    assert len(vend) == 32
    assert set(CATALOGO) - vend == PENDENTES
    for nome in PENDENTES:
        assert BIBLIOTECAS[nome]["scripts"] == []
        assert "não renderiza ainda" in BIBLIOTECAS[nome]["fallback"]


@pytest.mark.parametrize("nome,info", [
    (n, i) for n, i in BIBLIOTECAS.items() if i["scripts"]])
def test_vendor_existe_e_template_carrega(nome, info):
    for arquivo in info["scripts"] + info.get("estilos", []):
        assert (TEMPLATES / arquivo).exists(), (nome, arquivo)
        assert f'data-biblioteca="{nome}"' in HTML
        assert arquivo in HTML


@pytest.mark.parametrize("grafico,biblioteca", [
    ("telemetria", "uplot"), ("cientifico", "plotly"),
    ("rede", "cytoscape"), ("rede_gigante", "sigma"),
    ("financeiro", "lightweight_charts"), ("gis", "openlayers"),
    ("calculo_geo", "turf"), ("editor_2d", "konva"),
    ("particulas_gpu", "pixijs"), ("cena_babylon", "babylon"),
    ("editor_fluxo", "react_flow"),
    ("dashboard_arrastavel", "gridstack"),
    ("grafico_simples", "chart_js"), ("react_shadcn", "recharts"),
    ("react_barras", "nivo"), ("react_d3", "visx"),
    ("ibm_carbon", "carbon_charts"), ("antv_ecossistema", "antv"),
    ("editor_svg", "fabric_js"), ("globo_3d", "cesium"), ("pivo_streaming", "perspective"), ("filtro_cruzado_grande", "mosaic"), ("relatorio_sql", "evidence"),
])
def test_grafico_novo_ativa_biblioteca_certa(grafico, biblioteca):
    assert BIBLIOTECA_POR_GRAFICO[grafico] == biblioteca
    decisao = decidir_visualizacao(
        {}, relatorios=[{"grafico": grafico, "medidas": []}],
        camadas_mapa=[], fluxo=False)
    assert decisao["bibliotecas"][biblioteca]["ativa"] is True
    html = remover_scripts_inativos(HTML, decisao)
    assert f'data-biblioteca="{biblioteca}"' in html
    selo = selo_cartao(grafico, "Receita")
    assert selo["biblioteca"] == biblioteca
    assert selo["rotulo_biblioteca"] and selo["motivo_biblioteca"]
    assert selo["legenda"]


def test_seletor_auditoria_nao_aleatoria_e_stack():
    e = escolher_biblioteca(
        "grafico_simples", stack="chart.js", persona="diretoria",
        aparelho="iphone8", interacao="tooltip", estilo="identidade")
    assert e["biblioteca"] == "chart_js"
    assert e["auditoria_selecao"]["aleatorio"] is False
    assert e["auditoria_selecao"]["stack"] == "chart.js"
    assert e["pode_renderizar_agora"] is True


def test_todas_prometem_renderizar_com_adaptador():
    for forma in ("filtro_cruzado_grande", "relatorio_sql"):
        assert escolher_biblioteca(forma)["pode_renderizar_agora"] is True

def test_servidor_http_local_painel_existe():
    from pathlib import Path
    texto = Path("motor_lake/servir_painel.py").read_text(encoding="utf-8")
    assert "ThreadingHTTPServer" in texto and "127.0.0.1" in texto

def test_catalogo_ia_bigdata_completo_e_opcional():
    from motor_lake.catalogo_ia_bigdata import CATALOGO_IA_BIGDATA, escolher_ia_bigdata, estado_ia_bigdata
    assert {"langchain","langgraph","pytorch","tensorflow","huggingface","pyspark","scikit_learn","xgboost","lightgbm","catboost","jax","llamaindex","opencv","optuna","autogluon","flaml","mlflow","keras"} <= set(CATALOGO_IA_BIGDATA)
    assert escolher_ia_bigdata("agente RAG com ferramentas")=="langgraph"
    assert escolher_ia_bigdata("big data distribuído")=="pyspark"
    assert all("instalado" in v for v in estado_ia_bigdata().values())

def test_verificar_ambiente_declara_provas():
    from motor_lake.verificar_ambiente import verificar
    r=verificar(); assert "postgres_url_configurada" in r and "iphone8" in r and "deneb" in r
