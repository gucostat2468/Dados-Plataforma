"""Regressão: D3/ECharts/deck.gl como camada opcional por tipo de dado.

Nenhuma biblioteca é forçada em todo projeto: ECharts só com gráfico,
D3 só com fluxo da esteira, deck.gl só com latitude/longitude real.
Ausência sempre declarada com motivo; HTML carrega só a ativa.
"""
import json

from motor_lake.painel import gerar_painel
from motor_lake.validacao_config import validar_projetos
from motor_lake.visualizacao_web import (conferir_visualizacao,
                                         decidir_visualizacao,
                                         relatorio_tem_geo)


def _painel(tmp_path, projeto, relatorios_json, fluxo=None):
    gold = tmp_path / "3_gold" / "loja"
    (gold / "_painel").mkdir(parents=True)
    for nome, conteudo in relatorios_json.items():
        (gold / "_painel" / f"{nome}.json").write_text(
            json.dumps(conteudo), encoding="utf-8")
    if fluxo is not None:
        (gold / "_painel" / "_fluxo.json").write_text(
            json.dumps(fluxo), encoding="utf-8")
    painel = gerar_painel("loja", projeto, tmp_path)
    manifesto = json.loads(
        (painel.parent / "manifesto.json").read_text(encoding="utf-8"))
    return painel, manifesto, painel.read_text(encoding="utf-8")


def _relatorio_categoria():
    return {"agrupar_por": ["uf"],
            "medidas": [{"nome": "receita", "formato": "moeda"}],
            "linhas": [{"uf": "SP", "receita": 100.0},
                       {"uf": "RJ", "receita": 60.0}]}


def test_echarts_ativo_sem_geo_nem_fluxo_nao_carrega_deck_nem_d3(tmp_path):
    projeto = {"descricao": "Loja", "relatorios": {
        "por_estado": {"titulo": "Qual estado vende mais?",
                       "medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, html = _painel(
        tmp_path, projeto, {"por_estado": _relatorio_categoria()})
    viz = manifesto["visualizacao_web"]["bibliotecas"]
    assert viz["echarts"]["ativa"] is True
    assert viz["deck_gl"]["ativa"] is False
    assert "latitude/longitude" in viz["deck_gl"]["motivo_ausencia"]
    assert viz["d3"]["ativa"] is False and viz["d3"]["motivo_ausencia"]
    assert "echarts@6.1.0" in html
    assert "deck.gl@" not in html and "d3@7.9.0" not in html
    assert conferir_visualizacao(manifesto, html) == []


def test_geo_real_detectado_vira_mapa_deckgl(tmp_path):
    rel = {"agrupar_por": ["cidade", "latitude", "longitude"],
           "medidas": [{"nome": "entregas", "formato": "inteiro"}],
           "linhas": [{"cidade": "São Paulo", "latitude": -23.55,
                       "longitude": -46.63, "entregas": 320},
                      {"cidade": "Campinas", "latitude": -22.91,
                       "longitude": -47.06, "entregas": 140}]}
    projeto = {"descricao": "Logística sintética", "relatorios": {
        "entregas_cidade": {"titulo": "Onde estão as entregas?",
                            "medidas": {"entregas": {"soma": "qtd"}}}}}
    _, manifesto, html = _painel(tmp_path, projeto, {"entregas_cidade": rel})
    viz = manifesto["visualizacao_web"]["bibliotecas"]
    assert viz["deck_gl"]["ativa"] is True
    assert manifesto["mapa"]["camadas"][0]["id"] == "entregas_cidade"
    assert "deck.gl@9.2.11" in html
    # número do mapa é o publicado, sem recalcular
    dados = json.loads((tmp_path / "4_painel" / "loja" / "dados"
                        / "entregas_cidade.json").read_text(encoding="utf-8")) \
        if (tmp_path / "4_painel").exists() else None
    if dados is not None:
        assert [l["entregas"] for l in dados["linhas"]] == [320, 140]


def test_coordenada_invalida_nao_inventa_mapa():
    assert relatorio_tem_geo(
        ["latitude", "longitude"],
        [{"latitude": None, "longitude": -46.6}]) is False
    assert relatorio_tem_geo(
        ["latitude", "longitude"],
        [{"latitude": -999, "longitude": -46.6}]) is False
    assert relatorio_tem_geo(["uf"], [{"uf": "SP"}]) is False


def test_fluxo_ativa_d3_e_desligar_no_yaml_remove_script(tmp_path):
    fluxo = {"tabelas": [{"tabela": "pedidos", "origem": "planilha",
                          "arquivos": 1, "linhas_bronze": 10,
                          "duplicadas": 1, "quarentena": 1,
                          "linhas_silver": 8}]}
    base = {"descricao": "Loja", "relatorios": {
        "por_estado": {"medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, html = _painel(tmp_path / "a", base,
                                 {"por_estado": _relatorio_categoria()},
                                 fluxo=fluxo)
    assert manifesto["visualizacao_web"]["bibliotecas"]["d3"]["ativa"]
    assert "d3@7.9.0" in html and "d3-sankey" in html

    desligado = {**base, "visualizacao_web": {"d3": False, "echarts": False}}
    _, manifesto2, html2 = _painel(tmp_path / "b", desligado,
                                   {"por_estado": _relatorio_categoria()},
                                   fluxo=fluxo)
    viz2 = manifesto2["visualizacao_web"]["bibliotecas"]
    assert viz2["d3"]["ativa"] is False
    assert "desligada" in viz2["d3"]["motivo_ausencia"]
    assert "d3@7.9.0" not in html2 and "echarts@6.1.0" not in html2
    assert conferir_visualizacao(manifesto2, html2) == []


def test_trava_reprova_html_divergente_do_manifesto():
    decisao = decidir_visualizacao({}, relatorios=[{"grafico": "barras"}],
                                   camadas_mapa=[], fluxo=False)
    manifesto = {"visualizacao_web": decisao}
    # ativa sem script
    assert conferir_visualizacao(manifesto, "<html></html>")
    # inativa carregando script
    html = ('<script src="https://cdn.jsdelivr.net/npm/echarts@6.1.0/'
            'dist/echarts.min.js"></script>'
            '<script src="https://cdn.jsdelivr.net/npm/deck.gl@9.2.11/'
            'dist.min.js"></script>')
    problemas = conferir_visualizacao(manifesto, html)
    assert any("deck.gl" in p and "inativa" in p for p in problemas)
    # manifesto sem decisão
    assert conferir_visualizacao({}, html)


def test_config_visualizacao_web_validada():
    projeto = {"loja": {"tabelas": {}, "visualizacao_web": {"echarts": "sim"}}}
    problemas = validar_projetos(projeto)
    assert any("visualizacao_web.echarts" in p for p in problemas)
    projeto = {"loja": {"tabelas": {},
                        "visualizacao_web": {"mapa3d": True}}}
    problemas = validar_projetos(projeto)
    assert any("mapa3d" in p for p in problemas)
