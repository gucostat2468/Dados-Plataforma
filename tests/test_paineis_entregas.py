import json

import pandas as pd

from motor import painel_sql
from motor_lake.painel import gerar_painel


def _config_sql():
    definicao = {
        "titulo": "Vendas por categoria",
        "descricao": "Receita e unidades por categoria.",
        "agrupar_por": ["dim_produtos.categoria"],
        "medidas": {
            "receita": {"soma": "valor_liquido"},
            "unidades": {"soma": "quantidade"},
            "itens": {"contagem": "*"},
        },
    }
    return {
        "objetivo_analise": "Analisar vendas sinteticas de supermercado.",
        "perguntas_negocio": ["Qual categoria vende mais?"],
        "relatorios": {"vendas_categoria": definicao},
    }, definicao


def test_painel_sql_entra_no_indice_sem_remover_painel_de_arquivo(tmp_path, monkeypatch):
    monkeypatch.setattr(painel_sql, "raiz_do_lake", lambda: tmp_path)

    gold_arquivo = tmp_path / "3_gold" / "rh_demo"
    gold_arquivo.mkdir(parents=True)
    (gold_arquivo / "rh_demo_star_schema.html").write_text("<html>RH</html>", encoding="utf-8")
    gerar_painel("rh_demo", {"descricao": "Projeto RH", "relatorios": {}}, tmp_path)

    config, definicao = _config_sql()
    html_sql = tmp_path / "modelo_sql.html"
    html_sql.write_text("<html>SQL</html>", encoding="utf-8")
    df = pd.DataFrame([
        {"categoria": "Laticinios", "receita": 19.47, "unidades": 3, "itens": 1},
        {"categoria": "Mercearia", "receita": 108.87, "unidades": 5, "itens": 2},
    ])

    painel, indice = painel_sql.publicar_painel_sql(
        "supermercado_demo", config,
        {"vendas_categoria": (df, {"receita": "moeda"})},
        {"vendas_categoria": definicao}, html_sql, "estrela",
    )

    manifesto = json.loads((painel.parent / "manifesto.json").read_text(encoding="utf-8"))
    paineis = json.loads((indice.parent / "paineis.json").read_text(encoding="utf-8"))
    dados = json.loads((painel.parent / "dados" / "vendas_categoria.json").read_text(encoding="utf-8"))
    ids = {item["projeto"] for item in paineis}

    assert "rh_demo" in ids
    assert "SQL_supermercado_demo" in ids
    assert manifesto["tipo_modelagem"] == "estrela"
    assert manifesto["star_schema"] == "SQL_supermercado_demo_star_schema.html"
    assert (painel.parent / manifesto["star_schema"]).read_text(encoding="utf-8") == "<html>SQL</html>"
    assert manifesto["relatorios"][0]["medidas"]
    assert len(dados["linhas"]) == 2


def test_painel_sql_relacional_publica_guia_sem_rotular_como_estrela(tmp_path, monkeypatch):
    monkeypatch.setattr(painel_sql, "raiz_do_lake", lambda: tmp_path)
    html_guia = tmp_path / "guia.html"
    html_guia.write_text("<html>Modelo relacional</html>", encoding="utf-8")

    painel, indice = painel_sql.publicar_painel_sql(
        "erp_demo", {"descricao": "Exploracao relacional", "relatorios": {}},
        {}, {}, html_guia, "relacional",
    )

    manifesto = json.loads((painel.parent / "manifesto.json").read_text(encoding="utf-8"))
    assert manifesto["tipo_modelagem"] == "relacional"
    assert manifesto["star_schema"] == "SQL_erp_demo_guia_modelagem.html"
    assert (painel.parent / manifesto["star_schema"]).read_text(encoding="utf-8") == "<html>Modelo relacional</html>"
    assert indice.is_file()


def test_painel_de_arquivo_incorpora_guia_relacional(tmp_path):
    gold = tmp_path / "3_gold" / "projeto_relacional"
    gold.mkdir(parents=True)
    (gold / "projeto_relacional_guia_modelagem.html").write_text(
        "<html>Guia relacional</html>", encoding="utf-8"
    )

    painel = gerar_painel("projeto_relacional", {"descricao": "Guia", "relatorios": {}}, tmp_path)
    manifesto = json.loads((painel.parent / "manifesto.json").read_text(encoding="utf-8"))

    assert manifesto["star_schema"] == "projeto_relacional_guia_modelagem.html"
    assert (painel.parent / manifesto["star_schema"]).is_file()


def test_painel_embute_dados_para_abrir_com_dois_cliques(tmp_path):
    gold = tmp_path / "3_gold" / "loja"
    (gold / "_painel").mkdir(parents=True)
    (gold / "_painel" / "por_estado.json").write_text(json.dumps({
        "agrupar_por": ["uf"],
        "medidas": [{"nome": "receita", "formato": "moeda"}],
        "linhas": [{"uf": "SP", "receita": 100.0}],
    }), encoding="utf-8")
    projeto = {"descricao": "Loja", "relatorios": {
        "por_estado": {"titulo": "Receita por estado", "medidas": {"receita": {"soma": "valor"}}}}}
    painel = gerar_painel("loja", projeto, tmp_path)
    html = painel.read_text(encoding="utf-8")
    assert "__PAINEL_EMBUTIDO__" in html
    assert '"uf": "SP"' in html
    assert "Ã" not in html.split("Não consegui")[0][-200:]  # sem mojibake no texto visível
    assert "vendor/echarts.min.js" in html  # offline: biblioteca vendorizada


def test_star_schema_tem_busca_zoom_e_impressao():
    from motor_lake.star_schema_html import MODELO_HTML
    assert 'id="busca"' in MODELO_HTML
    assert 'id="zoom-mais"' in MODELO_HTML
    assert "@media print" in MODELO_HTML
    assert "Fato = o que aconteceu" in MODELO_HTML
