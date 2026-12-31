"""Acervo de 32 bibliotecas no motor + seletor por dashboard (2026-12-25)."""
import pytest

from motor_lake.catalogo_bibliotecas import (
    CATALOGO, FORMAS, escolher_biblioteca, escolher_para_projeto)


def test_acervo_tem_32_nucleo_9_especialistas_16_stack_7():
    assert len(CATALOGO) == 32
    assert sum(i["camada"] == "nucleo" for i in CATALOGO.values()) == 9
    assert sum(i["camada"] == "especialista" for i in CATALOGO.values()) == 16
    assert sum(i["camada"] == "stack" for i in CATALOGO.values()) == 7
    for nome, info in CATALOGO.items():
        assert info["licenca"] and info["vence_em"] and info["nao_usar"], nome
        assert info["status_motor"] in ("vendorizada", "catalogada"), nome


def test_status_honesto_vendorizadas_e_pendentes_nomeadas():
    vend = {n for n, i in CATALOGO.items() if i["status_motor"] == "vendorizada"}
    assert len(vend) == 32
    assert {n for n, i in CATALOGO.items()
            if i["status_motor"] != "vendorizada"} == set()


@pytest.mark.parametrize("forma,esperada", [
    ("serie_temporal", "echarts"), ("telemetria", "uplot"),
    ("categoria", "echarts"), ("fluxo", "echarts"), ("rede", "cytoscape"),
    ("geo_mapa", "maplibre"), ("geo_volume", "deck_gl"),
    ("geo_calculo", "turf"), ("gis_oficial", "openlayers"),
    ("globo_3d", "cesium"), ("cena_3d", "three_js"),
    ("financeiro_candles", "lightweight_charts"),
    ("cientifico", "plotly"), ("pivo_streaming", "perspective"),
    ("filtro_cruzado_grande", "mosaic"), ("editorial", "observable_plot"),
    ("relatorio_sql", "evidence"), ("powerbi", "vega_lite"),
    ("movimento", "gsap"), ("editor_2d", "konva"),
    ("editor_fluxo", "react_flow"),
    ("dashboard_arrastavel", "gridstack"), ("particulas_gpu", "pixijs"),
])
def test_seletor_escolhe_pela_forma(forma, esperada):
    e = escolher_biblioteca(forma)
    assert e["biblioteca"] == esperada
    assert e["motivo"] and e["selo"].startswith(e["rotulo"])
    assert len(e["anatomia_obrigatoria"]) == 10


def test_todas_as_32_sao_alcancaveis_pelo_seletor():
    alcancadas = set()
    for forma in FORMAS:
        e = escolher_biblioteca(forma)
        alcancadas.add(e["biblioteca"])
        alcancadas.update(e["alternativas"])
    alcancadas.add(escolher_biblioteca("serie_temporal", pontos=500_000)["biblioteca"])
    alcancadas.add(escolher_biblioteca("rede", pontos=200_000)["biblioteca"])
    alcancadas.add(escolher_biblioteca("categoria", destino="powerbi")["biblioteca"])
    # leaflet/babylon entram como alternativa declarada
    assert alcancadas == set(CATALOGO)


def test_volume_muda_o_vencedor():
    assert escolher_biblioteca("serie_temporal", pontos=10)["biblioteca"] == "echarts"
    assert escolher_biblioteca("serie_temporal", pontos=500_000)["biblioteca"] == "uplot"
    assert escolher_biblioteca("rede", pontos=200_000)["biblioteca"] == "sigma"


def test_destino_powerbi_vai_para_deneb():
    e = escolher_biblioteca("categoria", destino="powerbi")
    assert e["biblioteca"] == "vega_lite" and "Power BI" in e["motivo"]


def test_catalogada_nao_promete_renderizar():
    e = escolher_biblioteca("filtro_cruzado_grande")
    assert e["pode_renderizar_agora"] is True
    assert escolher_biblioteca("categoria")["pode_renderizar_agora"] is True


def test_anti_repeticao_troca_e_declara():
    e = escolher_biblioteca("categoria", biblioteca_anterior="echarts")
    assert e["biblioteca"] == "observable_plot"
    assert "não repetir" in e["motivo"]


def test_forma_desconhecida_erro_nomeado():
    with pytest.raises(ValueError, match="forma de dashboard desconhecida"):
        escolher_biblioteca("pizza_3d_decorativa")


def test_projeto_sem_limite_de_bibliotecas():
    # Gustavo (2026-12-25): nao prender em 10 nem em 3 — painel com
    # 30 dashboards pode usar as 32, cada um com a melhor escolha.
    formas = list(FORMAS) + ["serie_temporal", "categoria", "rede",
                             "geo_mapa", "telemetria"]
    dashboards = [{"nome": f"Dashboard {i+1}", "forma": f}
                  for i, f in enumerate(formas[:30])]
    r = escolher_para_projeto(dashboards)
    assert len(r["escolhas"]) == 30
    assert r["alerta"] == ""
    assert len(r["bibliotecas_do_projeto"]) >= 20
    quatro = escolher_para_projeto([
        {"nome": "Receita no tempo", "forma": "serie_temporal"},
        {"nome": "Mapa de entregas", "forma": "geo_volume"},
        {"nome": "Rede de fornecedores", "forma": "rede"},
        {"nome": "Candles do fundo", "forma": "financeiro_candles"},
    ])
    assert quatro["alerta"] == ""
    assert quatro["nao_vendorizadas"] == []


# --- quantidade flexível (Gustavo, 2026-12-25) ---
from motor_lake.catalogo_bibliotecas import planejar_dashboards  # noqa: E402
import pytest  # noqa: E402


def test_quantidade_nasce_das_analises_sem_numero_alvo():
    vars_ = ["receita", "canal", "regiao", "data"]
    poucas = planejar_dashboards(vars_, [
        {"pergunta": "Receita por canal?", "forma": "categoria",
         "variaveis": ["receita", "canal"]}])
    assert poucas["quantidade_dashboards"] == 1
    assert poucas["variaveis_sem_analise"] == ["regiao", "data"]
    muitas = planejar_dashboards(vars_, [
        {"pergunta": f"Pergunta {i}?", "forma": "categoria",
         "variaveis": ["receita", v]}
        for i, v in enumerate(["canal", "regiao", "data"] * 20)])
    assert muitas["quantidade_dashboards"] == 60  # sem teto


def test_analise_repetida_reprova_nomeando():
    with pytest.raises(ValueError, match="repetida"):
        planejar_dashboards(["receita", "canal"], [
            {"pergunta": "Receita por canal?", "forma": "categoria",
             "variaveis": ["receita", "canal"]},
            {"pergunta": "receita por canal?", "forma": "categoria",
             "variaveis": ["canal", "receita"]}])


def test_dashboard_sem_variavel_real_reprova():
    with pytest.raises(ValueError, match="sem variável"):
        planejar_dashboards(["receita"], [
            {"pergunta": "Enfeite?", "forma": "categoria", "variaveis": []}])
    with pytest.raises(ValueError, match="fora do inventário"):
        planejar_dashboards(["receita"], [
            {"pergunta": "Inventada?", "forma": "categoria",
             "variaveis": ["coluna_que_nao_existe"]}])
