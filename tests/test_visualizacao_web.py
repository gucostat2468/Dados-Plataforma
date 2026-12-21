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
    assert "vendor/echarts.min.js" in html
    assert "vendor/deck.gl" not in html and "vendor/d3" not in html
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
    assert "vendor/deck.gl.min.js" in html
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
    assert "vendor/d3.min.js" in html and "d3-sankey" in html

    desligado = {**base, "visualizacao_web": {"d3": False, "echarts": False}}
    _, manifesto2, html2 = _painel(tmp_path / "b", desligado,
                                   {"por_estado": _relatorio_categoria()},
                                   fluxo=fluxo)
    viz2 = manifesto2["visualizacao_web"]["bibliotecas"]
    assert viz2["d3"]["ativa"] is False
    assert "desligada" in viz2["d3"]["motivo_ausencia"]
    assert "vendor/d3" not in html2 and "vendor/echarts" not in html2
    assert conferir_visualizacao(manifesto2, html2) == []


def test_trava_reprova_html_divergente_do_manifesto():
    decisao = decidir_visualizacao({}, relatorios=[{"grafico": "barras"}],
                                   camadas_mapa=[], fluxo=False)
    manifesto = {"visualizacao_web": decisao}
    # ativa sem script
    assert conferir_visualizacao(manifesto, "<html></html>")
    # inativa carregando script
    html = ('<script src="vendor/echarts.min.js"></script>'
            '<script src="vendor/deck.gl.min.js"></script>')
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


def _serie_longa(periodos, pontos_por_periodo=1):
    linhas = []
    for i in range(periodos):
        for j in range(pontos_por_periodo):
            linhas.append({"ano_mes": f"20{10 + i // 12:02d}-{i % 12 + 1:02d}",
                           "canal": f"c{j}", "receita": 100.0 + i})
    return {"agrupar_por": ["ano_mes", "canal"], "temporal": True,
            "medidas": [{"nome": "receita", "formato": "moeda"}],
            "linhas": linhas}


def test_serie_longa_ganha_datazoom_e_meta_declarada(tmp_path):
    projeto = {"descricao": "Loja", "relatorios": {
        "tendencia": {"titulo": "Como a receita evolui mês a mês?",
                      "grafico": "linha",
                      "meta": {"medida": "receita", "valor": 500,
                               "rotulo": "Meta mensal declarada"},
                      "medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, html = _painel(tmp_path, projeto,
                                 {"tendencia": _serie_longa(36)})
    rel = manifesto["relatorios"][0]
    assert rel["recursos"]["data_zoom"] is True
    assert rel["recursos"]["dataset_encode"] is True
    assert rel["recursos"]["amostragem_lttb"] is False
    assert rel["meta"]["valor"] == 500
    assert "dataset" in html and "dataZoom" in html and "markLine" in html
    assert conferir_visualizacao(manifesto, html) == []


def test_serie_curta_sem_meta_nao_forca_recurso(tmp_path):
    projeto = {"descricao": "Loja", "relatorios": {
        "tendencia": {"grafico": "linha",
                      "medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, _ = _painel(tmp_path, projeto,
                              {"tendencia": _serie_longa(6)})
    rel = manifesto["relatorios"][0]
    assert rel["recursos"]["data_zoom"] is False
    assert rel["meta"] is None  # meta nunca inventada


def test_serie_grande_ganha_lttb_e_progressivo(tmp_path):
    projeto = {"descricao": "Loja", "relatorios": {
        "tendencia": {"grafico": "linha",
                      "medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, html = _painel(
        tmp_path, projeto, {"tendencia": _serie_longa(120, 50)})  # 6000 pontos
    rel = manifesto["relatorios"][0]
    assert rel["recursos"]["amostragem_lttb"] is True
    assert rel["recursos"]["progressivo"] is True
    assert "sampling" in html and "progressive" in html


def test_hexagono_so_com_geo_e_volume(tmp_path):
    def rel_geo(n):
        return {"agrupar_por": ["cidade", "latitude", "longitude"],
                "medidas": [{"nome": "entregas", "formato": "inteiro"}],
                "linhas": [{"cidade": f"c{i}", "latitude": -23.5 + i / 1000,
                            "longitude": -46.6 + i / 1000, "entregas": 10}
                           for i in range(n)]}
    projeto = {"descricao": "Logística", "relatorios": {
        "entregas_cidade": {"medidas": {"entregas": {"soma": "qtd"}}}}}
    _, man_pouco, _ = _painel(tmp_path / "a", projeto,
                              {"entregas_cidade": rel_geo(20)})
    assert man_pouco["mapa"]["camadas"][0]["recursos"]["hexagono"] is False
    _, man_muito, html = _painel(tmp_path / "b", projeto,
                                 {"entregas_cidade": rel_geo(400)})
    assert man_muito["mapa"]["camadas"][0]["recursos"]["hexagono"] is True
    assert "HexagonLayer" in html
    assert conferir_visualizacao(man_muito, html) == []


def test_fluxo_ganha_rede_fisica_declarada(tmp_path):
    fluxo = {"tabelas": [{"tabela": "pedidos", "origem": "planilha",
                          "arquivos": 1, "linhas_bronze": 10,
                          "duplicadas": 1, "quarentena": 1,
                          "linhas_silver": 8}]}
    projeto = {"descricao": "Loja", "relatorios": {
        "por_estado": {"medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, html = _painel(tmp_path, projeto,
                                 {"por_estado": _relatorio_categoria()},
                                 fluxo=fluxo)
    assert manifesto["visualizacao_web"]["recursos"]["rede_fisica"] is True
    assert "forceSimulation" in html and "data-vista" in html


def test_trava_reprova_recurso_declarado_ausente_no_html():
    decisao = decidir_visualizacao({}, relatorios=[{"grafico": "linha"}],
                                   camadas_mapa=[], fluxo=False)
    decisao["recursos"] = {"hexagono": True}
    manifesto = {"visualizacao_web": decisao}
    html = '<script src="vendor/echarts.min.js"></script>'
    problemas = conferir_visualizacao(manifesto, html)
    assert any("hexagono" in p for p in problemas)


def test_meta_invalida_reprova_na_config():
    projeto = {"loja": {"tabelas": {"vendas": {"arquivos": "*.xlsx",
                                                "chave": "id",
                                                "colunas": {"id": {"tipo": "inteiro"}}}},
                        "relatorios": {
        "tendencia": {"grafico": "linha", "meta": {"valor": "muito"}}}}}
    problemas = validar_projetos(projeto)
    assert any(".meta" in p for p in problemas)


def test_origem_destino_vira_sankey_e_chord_declarado_ativa_d3(tmp_path):
    rel = {"agrupar_por": ["origem", "destino"],
           "medidas": [{"nome": "clientes", "formato": "inteiro"}],
           "linhas": [{"origem": "Indicação", "destino": "Conversa", "clientes": 90},
                      {"origem": "Conversa", "destino": "Cliente", "clientes": 60},
                      {"origem": "Redes sociais", "destino": "Conversa", "clientes": 40}]}
    projeto = {"descricao": "Canais sintéticos", "relatorios": {
        "fluxo": {"titulo": "De onde para onde os clientes migram?",
                  "medidas": {"clientes": {"soma": "qtd"}}}}}
    _, manifesto, html = _painel(tmp_path / "a", projeto, {"fluxo": rel})
    assert manifesto["relatorios"][0]["grafico"] == "sankey"
    assert manifesto["visualizacao_web"]["recursos"]["sankey"] is True
    assert manifesto["relatorios"][0]["visuais_avancados"]["chord"]["aplicavel"]
    assert "sankey" in html
    projeto["relatorios"]["fluxo"]["grafico"] = "chord"
    _, man2, html2 = _painel(tmp_path / "b", projeto, {"fluxo": rel})
    assert man2["visualizacao_web"]["bibliotecas"]["d3"]["ativa"]
    assert man2["visualizacao_web"]["recursos"]["chord"] is True
    assert conferir_visualizacao(man2, html2) == []


def test_dia_a_dia_vira_calendario_e_curto_nao(tmp_path):
    def rel_dias(n):
        return {"agrupar_por": ["data"],
                "medidas": [{"nome": "pedidos", "formato": "inteiro"}],
                "linhas": [{"data": f"2025-{(i // 28) + 1:02d}-{(i % 28) + 1:02d}",
                            "pedidos": 10 + i} for i in range(n)]}
    projeto = {"descricao": "Pedidos", "relatorios": {
        "por_dia": {"medidas": {"pedidos": {"soma": "qtd"}}}}}
    _, man, html = _painel(tmp_path / "a", projeto, {"por_dia": rel_dias(90)})
    assert man["relatorios"][0]["grafico"] == "calendario"
    assert "calendar" in html
    _, man2, _ = _painel(tmp_path / "b", projeto, {"por_dia": rel_dias(10)})
    assert man2["relatorios"][0]["grafico"] != "calendario"
    assert man2["relatorios"][0]["visuais_avancados"]["calendario"][
        "motivo_ausencia"]


def test_treemap_arvore_paralelas_declarados(tmp_path):
    rel = {"agrupar_por": ["categoria", "subcategoria"],
           "medidas": [{"nome": "receita", "formato": "moeda"},
                       {"nome": "margem", "formato": "percentual"},
                       {"nome": "giro", "formato": "decimal"},
                       {"nome": "nota", "formato": "decimal"}],
           "linhas": [{"categoria": "Eletrônicos", "subcategoria": "Celulares",
                       "receita": 500.0, "margem": 0.2, "giro": 3.0, "nota": 4.5},
                      {"categoria": "Casa", "subcategoria": "Cozinha",
                       "receita": 300.0, "margem": 0.3, "giro": 2.0, "nota": 4.8},
                      {"categoria": "Casa", "subcategoria": "Banho",
                       "receita": 100.0, "margem": 0.25, "giro": 1.5, "nota": 4.2},
                      {"categoria": "Esporte", "subcategoria": "Corrida",
                       "receita": 200.0, "margem": 0.35, "giro": 2.5, "nota": 4.6},
                      {"categoria": "Esporte", "subcategoria": "Futebol",
                       "receita": 150.0, "margem": 0.3, "giro": 2.2, "nota": 4.4}]}
    for grafico, bib in (("treemap", "echarts"), ("arvore", "d3"),
                         ("paralelas", "d3")):
        projeto = {"descricao": "Loja", "relatorios": {
            "cats": {"grafico": grafico,
                     "medidas": {"receita": {"soma": "valor"}}}}}
        _, man, html = _painel(tmp_path / grafico, projeto, {"cats": rel})
        assert man["visualizacao_web"]["bibliotecas"][bib]["ativa"]
        assert man["visualizacao_web"]["recursos"][grafico] is True
        assert man["relatorios"][0]["visuais_avancados"]["paralelas"]["aplicavel"]
        assert conferir_visualizacao(man, html) == []


def test_deck_recursos_por_volume_e_tempo(tmp_path):
    def rel_geo(n, com_tempo=False):
        por = ["cidade", "latitude", "longitude"] + (["horario"] if com_tempo else [])
        return {"agrupar_por": por,
                "medidas": [{"nome": "entregas", "formato": "inteiro"}],
                "linhas": [{"cidade": f"c{i % 20}", "latitude": -23.5 + i / 10000,
                            "longitude": -46.6 + i / 10000, "entregas": 5,
                            **({"horario": i * 60} if com_tempo else {})}
                           for i in range(n)]}
    projeto = {"descricao": "Logística", "relatorios": {
        "mapa": {"medidas": {"entregas": {"soma": "qtd"}}}}}
    _, man, _ = _painel(tmp_path / "a", projeto, {"mapa": rel_geo(20)})
    rec = man["mapa"]["camadas"][0]["recursos"]
    assert rec["colunas3d"] is True and rec["heatmap_geo"] is False
    _, man2, html2 = _painel(tmp_path / "b", projeto, {"mapa": rel_geo(1200)})
    rec2 = man2["mapa"]["camadas"][0]["recursos"]
    assert rec2["heatmap_geo"] is True and rec2["hexagono"] is True
    assert "HeatmapLayer" in html2 and "ColumnLayer" in html2
    projeto["relatorios"]["mapa"]["grafico"] = "trips"
    _, man3, html3 = _painel(tmp_path / "c", projeto,
                             {"mapa": rel_geo(60, com_tempo=True)})
    assert man3["mapa"]["camadas"][0]["recursos"]["trips"] is True
    assert "TripsLayer" in html3 and "ArcLayer" in html3
    assert conferir_visualizacao(man3, html3) == []


def test_sem_dado_avancado_ausencia_declarada(tmp_path):
    projeto = {"descricao": "Loja", "relatorios": {
        "por_estado": {"medidas": {"receita": {"soma": "valor"}}}}}
    _, man, _ = _painel(tmp_path, projeto,
                        {"por_estado": _relatorio_categoria()})
    visuais = man["relatorios"][0]["visuais_avancados"]
    assert not visuais["sankey"]["aplicavel"]
    assert "origem" in visuais["sankey"]["motivo_ausencia"]
    assert not visuais["heatmap_geo"]["aplicavel"]
    assert man["visualizacao_web"]["visuais_por_relatorio"]["por_estado"]


def test_migracao_com_ciclo_vira_chord_nao_sankey(tmp_path):
    # Sankey é fluxo sem volta: migração que vai e volta tem ciclo e
    # o ECharts recusa — a detecção manda para chord (D3)
    rel = {"agrupar_por": ["origem", "destino"],
           "medidas": [{"nome": "clientes", "formato": "inteiro"}],
           "linhas": [{"origem": "Loja", "destino": "App", "clientes": 90},
                      {"origem": "App", "destino": "Loja", "clientes": 20}]}
    projeto = {"descricao": "Canais", "relatorios": {
        "fluxo": {"medidas": {"clientes": {"soma": "qtd"}}}}}
    _, man, _ = _painel(tmp_path, projeto, {"fluxo": rel})
    assert man["relatorios"][0]["grafico"] == "chord"
    assert not man["relatorios"][0]["visuais_avancados"]["sankey"]["aplicavel"]


def test_painel_produto_cinco_niveis(tmp_path):
    # filtro cruzado (dimensão compartilhada), mapa de ruas, identidade,
    # exportação e offline vendorizado — declarados e presentes no HTML
    projeto = {"descricao": "Loja sintética",
               "identidade": {"cor_primaria": "#820AD1",
                              "cor_secundaria": "#00B2A9"},
               "relatorios": {
                   "por_cidade": {"titulo": "Qual cidade vende mais?",
                                  "medidas": {"receita": {"soma": "valor"}}},
                   "entregas_cidade": {"titulo": "Onde estão as entregas?",
                                       "medidas": {"entregas": {"soma": "qtd"}}}}}
    rel_cidade = {"agrupar_por": ["cidade"],
                  "medidas": [{"nome": "receita", "formato": "moeda"}],
                  "linhas": [{"cidade": "São Paulo", "receita": 100.0},
                             {"cidade": "Campinas", "receita": 60.0}]}
    rel_geo = {"agrupar_por": ["cidade", "latitude", "longitude"],
               "medidas": [{"nome": "entregas", "formato": "inteiro"}],
               "linhas": [{"cidade": "São Paulo", "latitude": -23.55,
                           "longitude": -46.63, "entregas": 320},
                          {"cidade": "Campinas", "latitude": -22.91,
                           "longitude": -47.06, "entregas": 140}]}
    painel, manifesto, html = _painel(
        tmp_path, projeto,
        {"por_cidade": rel_cidade, "entregas_cidade": rel_geo})
    recursos = manifesto["visualizacao_web"]["recursos"]
    assert recursos["filtro_cruzado"] is True
    assert recursos["mapa_ruas"] is True
    assert recursos["exportacao"] is True and recursos["offline"] is True
    assert recursos["identidade_visual"] is True
    for marcador in ("aplicarFiltroCruzado", "limparFiltroCruzado",
                     "TileLayer", "tile.openstreetmap.org", "OpenStreetMap",
                     "exportarPainel", "aplicarIdentidade", "vendor/"):
        assert marcador in html, marcador
    # offline de verdade: biblioteca ativa copiada ao lado do painel
    assert (painel.parent / "vendor" / "echarts.min.js").exists()
    assert (painel.parent / "vendor" / "deck.gl.min.js").exists()
    assert not (painel.parent / "vendor" / "d3.min.js").exists()
    # identidade declarada, logo ausente declarado (nunca inventado)
    ident = manifesto["identidade"]
    assert ident["cor_primaria"] == "#820AD1" and ident["logo"] is None
    assert "nenhum logo inventado" in ident["logo_motivo_ausencia"]
    assert conferir_visualizacao(manifesto, html) == []


def test_logo_so_com_arquivo_e_origem(tmp_path):
    (tmp_path / "logo-oficial.svg").write_text("<svg/>", encoding="utf-8")
    base = {"descricao": "Loja", "relatorios": {
        "por_estado": {"medidas": {"receita": {"soma": "valor"}}}}}
    com = {**base, "identidade": {
        "logo_arquivo": "logo-oficial.svg",
        "logo_origem": "biblioteca de SVGs originais (brand center)"}}
    painel, manifesto, _ = _painel(tmp_path / "a", com,
                                   {"por_estado": _relatorio_categoria()})
    # logo_arquivo é relativo à raiz do lake (tmp_path/a): não existe lá
    assert manifesto["identidade"]["logo"] is None
    assert "não encontrado" in manifesto["identidade"]["logo_motivo_ausencia"]
    sem_origem = {**base, "identidade": {"logo_arquivo": "logo-oficial.svg"}}
    _, man2, _ = _painel(tmp_path / "b", sem_origem,
                         {"por_estado": _relatorio_categoria()})
    assert man2["identidade"]["logo"] is None
    assert "sem origem" in man2["identidade"]["logo_motivo_ausencia"]
    problemas = validar_projetos({"loja": {"tabelas": {}, **sem_origem}})
    assert any("logo_origem" in p for p in problemas)
    problemas = validar_projetos({"loja": {"tabelas": {}, "identidade": {
        "cor_primaria": "roxo"}}})
    assert any("cor_primaria" in p for p in problemas)


def test_filtro_cruzado_nao_forca_sem_dimensao_compartilhada(tmp_path):
    projeto = {"descricao": "Loja", "relatorios": {
        "por_estado": {"medidas": {"receita": {"soma": "valor"}}}}}
    _, manifesto, _ = _painel(tmp_path, projeto,
                              {"por_estado": _relatorio_categoria()})
    assert manifesto["visualizacao_web"]["recursos"]["filtro_cruzado"] is False
    assert manifesto["visualizacao_web"]["recursos"]["mapa_ruas"] is False
