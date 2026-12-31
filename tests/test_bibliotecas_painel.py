"""Regressão: as 32 bibliotecas JavaScript no painel do motor.

Contagem declarada sem esconder (Vega-Lite é uma das nove e a ponte
com o Power BI/Deneb), escolha pela forma do dado, selo + motivo +
legenda cor/forma no cartão, só script/CSS ativo carrega (offline
vendorizado) e fallback em tabela. Biblioteca fora = motivo nomeado
no manifesto, nunca fingida.
"""
import json
from pathlib import Path

from motor_lake.painel import gerar_painel
from motor_lake.validacao_config import validar_projetos
from motor_lake.visualizacao_web import (BIBLIOTECAS, TOTAL_BIBLIOTECAS,
                                         conferir_visualizacao,
                                         decidir_visualizacao,
                                         detectar_visuais,
                                         remover_scripts_inativos,
                                         selo_cartao)

TEMPLATES = Path(__file__).resolve().parent.parent / "motor_lake" / "templates"
NOVE = {"echarts", "d3", "deck_gl", "maplibre", "three", "vega_lite",
        "gsap", "leaflet", "observable_plot"}


def _painel(tmp_path, projeto, relatorios_json):
    gold = tmp_path / "3_gold" / "loja"
    (gold / "_painel").mkdir(parents=True)
    for nome, conteudo in relatorios_json.items():
        (gold / "_painel" / f"{nome}.json").write_text(
            json.dumps(conteudo), encoding="utf-8")
    painel = gerar_painel("loja", projeto, tmp_path)
    manifesto = json.loads(
        (painel.parent / "manifesto.json").read_text(encoding="utf-8"))
    return painel, manifesto, painel.read_text(encoding="utf-8")


def _geo():
    return {"agrupar_por": ["cidade", "latitude", "longitude"],
            "medidas": [{"nome": "entregas", "formato": "inteiro"}],
            "linhas": [{"cidade": "São Paulo", "latitude": -23.55,
                        "longitude": -46.63, "entregas": 320},
                       {"cidade": "Campinas", "latitude": -22.91,
                        "longitude": -47.06, "entregas": 140}]}


def _categoria():
    return {"agrupar_por": ["canal", "regiao"],
            "medidas": [{"nome": "receita", "formato": "moeda"},
                        {"nome": "pedidos", "formato": "inteiro"}],
            "linhas": [{"canal": "Loja", "regiao": "Sul", "receita": 900.0,
                        "pedidos": 90},
                       {"canal": "App", "regiao": "Sul", "receita": 700.0,
                        "pedidos": 120},
                       {"canal": "Loja", "regiao": "Norte", "receita": 400.0,
                        "pedidos": 40},
                       {"canal": "App", "regiao": "Norte", "receita": 300.0,
                        "pedidos": 55}]}


def _projeto(grafico, relatorio="analise"):
    return {"descricao": "Loja sintética", "relatorios": {
        relatorio: {"titulo": "Pergunta de negócio?", "grafico": grafico,
                    "medidas": {"receita": {"soma": "valor"}}}}}


def test_inventario_declara_as_32_sem_esconder():
    assert NOVE <= set(BIBLIOTECAS)
    assert TOTAL_BIBLIOTECAS == 32 == len(BIBLIOTECAS)
    decisao = decidir_visualizacao({}, relatorios=[{"grafico": "barras",
                                    "medidas": [{"nome": "receita"}]}],
                                   camadas_mapa=[], fluxo=False)
    assert decisao["total_bibliotecas"] == 32
    assert "32 bibliotecas" in decisao["contagem_declarada"]
    assert "7 stack" in decisao["contagem_declarada"]
    assert set(decisao["bibliotecas"]) == set(BIBLIOTECAS)
    # fora do painel = motivo nomeado, nunca silêncio
    for nome, estado in decisao["bibliotecas"].items():
        assert estado["versao"] and estado["licenca"], nome
        if not estado["ativa"]:
            assert estado["motivo_ausencia"], nome


def test_vendorizado_offline_com_licenca_ao_lado():
    for nome, info in BIBLIOTECAS.items():
        for arquivo in info["scripts"] + info.get("estilos", []):
            assert (TEMPLATES / arquivo).exists(), (nome, arquivo)
    licencas = {p.name for p in (TEMPLATES / "vendor").glob("LICENCA-*.txt")}
    assert {"LICENCA-maplibre.txt", "LICENCA-three.txt", "LICENCA-vega.txt",
            "LICENCA-leaflet.txt", "LICENCA-observable-plot.txt",
            "LICENCA-gsap.txt", "LICENCA-base-cartografica.txt"} <= licencas
    # base cartográfica offline vendorizada ao lado das bibliotecas
    assert (TEMPLATES / "vendor" / "base-cartografica-br.js").exists()
    # GSAP não é OSI: a licença declara isso sem disfarce
    assert "não é" in BIBLIOTECAS["gsap"]["licenca"]


def test_cada_grafico_novo_ativa_so_a_sua_biblioteca(tmp_path):
    casos = [("mapa_ruas", "maplibre", _geo()),
             ("mapa_leve", "leaflet", _geo()),
             ("cena3d", "three", _categoria()),
             ("especificacao", "vega_lite", _categoria()),
             ("vega", "vega_lite", _categoria()),
             ("exploracao", "observable_plot", _categoria())]
    for grafico, biblioteca, rel in casos:
        painel, manifesto, html = _painel(
            tmp_path / grafico, _projeto(grafico), {"analise": rel})
        viz = manifesto["visualizacao_web"]["bibliotecas"]
        assert viz[biblioteca]["ativa"] is True, grafico
        assert f'data-biblioteca="{biblioteca}"' in html, grafico
        # só script ativo: as outras novas não carregam
        for outra in NOVE - {biblioteca, "gsap"}:
            assert f'data-biblioteca="{outra}"' not in html, (grafico, outra)
        # arquivo ativo copiado ao lado do painel (offline)
        for arquivo in (BIBLIOTECAS[biblioteca]["scripts"]
                        + BIBLIOTECAS[biblioteca].get("estilos", [])):
            assert (painel.parent / arquivo).exists(), (grafico, arquivo)
        assert conferir_visualizacao(manifesto, html) == [], grafico
        # selo + motivo + legenda no manifesto do cartão
        cartao = manifesto["relatorios"][0]
        assert cartao["biblioteca"] == biblioteca, grafico
        assert cartao["rotulo_biblioteca"] and cartao["motivo_biblioteca"]
        assert "Legenda" not in cartao["legenda"]  # texto da legenda em si
        assert cartao["legenda"], grafico
        assert "selo-biblioteca" in html and "seloBibliotecaHTML" in html


def test_animacao_gsap_e_camada_nao_grafico_sozinho(tmp_path):
    rel = {"agrupar_por": ["ano_mes", "canal"],
           "medidas": [{"nome": "receita", "formato": "moeda"}],
           "linhas": [{"ano_mes": "2026-01", "canal": "Loja", "receita": 900.0},
                      {"ano_mes": "2026-01", "canal": "App", "receita": 500.0},
                      {"ano_mes": "2026-02", "canal": "Loja", "receita": 600.0},
                      {"ano_mes": "2026-02", "canal": "App", "receita": 950.0}]}
    _, manifesto, html = _painel(tmp_path / "a", _projeto("animacao"),
                                 {"analise": rel})
    viz = manifesto["visualizacao_web"]["bibliotecas"]
    assert viz["gsap"]["ativa"] is True
    assert "vendor/gsap.min.js" in html and "vendor/Flip.min.js" in html
    assert "desenharAnimacaoGsap" in html
    assert manifesto["relatorios"][0]["biblioteca"] == "gsap"
    assert conferir_visualizacao(manifesto, html) == []
    # sem transição de estado, GSAP não entra sozinho
    decisao = decidir_visualizacao(
        {}, relatorios=[{"grafico": "barras", "medidas": [{"nome": "r"}]}],
        camadas_mapa=[], fluxo=False)
    assert decisao["bibliotecas"]["gsap"]["ativa"] is False
    assert "transição de estado" in \
        decisao["bibliotecas"]["gsap"]["motivo_ausencia"]
    # seletor de medida (2+ medidas) é transição de estado: GSAP entra
    decisao2 = decidir_visualizacao(
        {}, relatorios=[{"grafico": "barras",
                         "medidas": [{"nome": "r"}, {"nome": "p"}]}],
        camadas_mapa=[], fluxo=False)
    assert decisao2["bibliotecas"]["gsap"]["ativa"] is True


def test_plot_traz_d3_como_dependencia_sem_ativar_d3(tmp_path):
    painel, manifesto, html = _painel(
        tmp_path, _projeto("exploracao"), {"analise": _categoria()})
    viz = manifesto["visualizacao_web"]["bibliotecas"]
    assert viz["observable_plot"]["ativa"] is True
    assert viz["d3"]["ativa"] is False and viz["d3"]["motivo_ausencia"]
    # a dependência entra etiquetada como do Plot; a trava não confunde
    assert 'data-biblioteca="observable_plot" src="vendor/d3.min.js"' in html
    assert 'data-biblioteca="d3"' not in html
    assert conferir_visualizacao(manifesto, html) == []


def test_desligar_biblioteca_no_yaml_remove_script_e_css(tmp_path):
    projeto = {**_projeto("mapa_ruas"),
               "visualizacao_web": {"maplibre": False}}
    painel, manifesto, html = _painel(tmp_path, projeto, {"analise": _geo()})
    viz = manifesto["visualizacao_web"]["bibliotecas"]
    assert viz["maplibre"]["ativa"] is False
    assert "desligada" in viz["maplibre"]["motivo_ausencia"]
    assert "maplibre-gl" not in html
    assert not (painel.parent / "vendor" / "maplibre-gl.js").exists()
    assert conferir_visualizacao(manifesto, html) == []


def test_deteccao_pela_forma_do_dado():
    geo = detectar_visuais(["cidade", "latitude", "longitude"],
                           _geo()["linhas"], _geo()["medidas"])
    assert geo["mapa_ruas"]["aplicavel"] and geo["mapa_leve"]["aplicavel"]
    assert geo["mapa_ruas"]["biblioteca"] == "maplibre"
    cat = detectar_visuais(["canal", "regiao"], _categoria()["linhas"],
                           _categoria()["medidas"])
    assert cat["cena3d"]["aplicavel"] and cat["especificacao"]["aplicavel"]
    assert cat["exploracao"]["aplicavel"]  # duas medidas comparáveis
    assert not cat["mapa_ruas"]["aplicavel"]
    assert "latitude/longitude" in cat["mapa_ruas"]["motivo_ausencia"]
    anim = detectar_visuais(
        ["ano_mes", "canal"],
        [{"ano_mes": "2026-01", "canal": "Loja"},
         {"ano_mes": "2026-02", "canal": "App"}],
        [{"nome": "receita"}])
    assert anim["animacao"]["aplicavel"]
    assert anim["animacao"]["biblioteca"] == "gsap"


def test_selo_motivo_legenda_por_grafico():
    for grafico in ("linha", "barras", "mapa", "mapa_ruas", "mapa_leve",
                    "cena3d", "especificacao", "exploracao", "animacao"):
        selo = selo_cartao(grafico, "Receita", "Canal")
        assert selo["biblioteca"] and selo["rotulo_biblioteca"], grafico
        assert selo["motivo_biblioteca"], grafico
        assert selo["legenda"] and "{medida}" not in selo["legenda"], grafico
    assert "altura = Receita" in selo_cartao("cena3d", "Receita")["legenda"]
    assert "Deneb" in selo_cartao("especificacao", "Receita")["motivo_biblioteca"]


def test_trava_e_remocao_cobrem_script_e_css():
    decisao = decidir_visualizacao(
        {}, relatorios=[{"grafico": "mapa_ruas", "medidas": [{"nome": "e"}]}],
        camadas_mapa=[], fluxo=False)
    manifesto = {"visualizacao_web": decisao}
    html = ('<link data-biblioteca="maplibre" rel="stylesheet" '
            'href="vendor/maplibre-gl.css">\n'
            '<script data-biblioteca="maplibre" '
            'src="vendor/maplibre-gl.js"></script>\n'
            '<script data-biblioteca="base_cartografica" '
            'src="vendor/base-cartografica-br.js"></script>\n'
            '<script data-biblioteca="leaflet" '
            'src="vendor/leaflet.js"></script>\n')
    problemas = conferir_visualizacao(manifesto, html)
    assert any("Leaflet" in p and "inativa" in p for p in problemas)
    limpo = remover_scripts_inativos(html, decisao)
    assert "leaflet" not in limpo and "maplibre-gl.css" in limpo
    # base cartográfica acompanha o mapa ativo
    assert "base-cartografica-br.js" in limpo
    assert conferir_visualizacao(manifesto, limpo) == []
    # contagem divergente reprova
    decisao["total_bibliotecas"] = 8
    assert any("contagem" in p
               for p in conferir_visualizacao(manifesto, limpo))


def test_config_aceita_nove_bibliotecas_e_graficos_novos():
    projeto = {"loja": {"tabelas": {}, "visualizacao_web": {
        "maplibre": True, "three": False, "vega_lite": True, "gsap": True,
        "leaflet": False, "observable_plot": True}}}
    problemas = validar_projetos(projeto)
    assert not any("visualizacao_web" in p for p in problemas)
    projeto = {"loja": {"tabelas": {},
                        "visualizacao_web": {"maplibre": "sim"}}}
    assert any("visualizacao_web.maplibre" in p
               for p in validar_projetos(projeto))
    for grafico in ("mapa_ruas", "mapa_leve", "cena3d", "especificacao",
                    "vega", "exploracao", "animacao", "mudanca"):
        projeto = {"loja": {"tabelas": {}, "relatorios": {
            "a": {"grafico": grafico}}}}
        assert not any(".grafico" in p for p in validar_projetos(projeto)), grafico


def test_fallback_tabela_declarado_no_html():
    html = (TEMPLATES / "painel.html").read_text(encoding="utf-8")
    # biblioteca ausente/desligada abre a tabela, com mensagem no cartão
    assert "não está ativo neste painel" in html
    assert "os números estão na tabela abaixo" in html
    for funcao in ("desenharMapaRuas", "desenharMapaLeve", "desenharCena3d",
                   "desenharEspecificacaoVega", "desenharExploracaoPlot",
                   "desenharAnimacaoGsap", "animarTransicaoGsap",
                   "seloBibliotecaHTML"):
        assert funcao in html, funcao
