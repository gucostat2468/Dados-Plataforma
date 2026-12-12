"""Motor de análise descritiva: rankings, tendências, fluxo, score e descobertas."""
import pandas as pd
from openpyxl import load_workbook

from motor_lake.analise_descritiva import analisar, fluxo, rankings, score_qualidade, tendencias
from motor_lake.relatorio_completo import escrever_relatorio_completo


def _contexto_ecommerce():
    projeto = {
        "nome_exibicao": "E-commerce Teste", "descricao": "Vendas de teste",
        "analise": {"destaques": ["produto", "uf"]},
        "tabelas": {"pedidos": {"colunas": {
            "valor": {"tipo": "numero"}, "quantidade": {"tipo": "inteiro"}}}},
        "modelo": {"dimensoes": {}, "fatos": {}},
        "relatorios": {
            "resumo": {"titulo": "Resumo", "medidas": {
                "faturamento": {"soma": "valor", "formato": "moeda"}}},
            "por_produto": {"titulo": "Produtos", "agrupar_por": ["produto"], "medidas": {
                "unidades": {"soma": "quantidade", "formato": "inteiro"},
                "faturamento": {"soma": "valor", "formato": "moeda"}}},
            "por_uf": {"titulo": "Estados", "agrupar_por": ["uf"], "medidas": {
                "faturamento": {"soma": "valor", "formato": "moeda"}}},
            "mensal": {"titulo": "Faturamento mensal", "agrupar_por": ["calendario.ano_mes"],
                       "medidas": {"faturamento": {"soma": "valor", "formato": "moeda"}}},
            "categoria_canal": {"titulo": "Categoria por canal",
                                "agrupar_por": ["categoria", "canal"], "medidas": {
                                    "faturamento": {"soma": "valor", "formato": "moeda"}}},
        },
    }
    mensal = pd.DataFrame({
        "ano_mes": [f"{ano}-{mes:02d}" for ano in (2025, 2026) for mes in range(1, 13)],
        "faturamento": [100.0] * 12 + [110.0] * 11 + [200.0]})
    return {
        "nome": "ecommerce_teste", "projeto": projeto,
        "resultado": {"tabelas": {"pedidos": {"linhas_bronze": 1000, "linhas_silver": 960,
                                              "duplicadas": 10, "quarentena": 30}},
                      "validacoes": [("a", 1, True), ("b", 1, True)]},
        "qualidade": [{"preenchido_pct": 98.0}, {"preenchido_pct": 100.0}],
        "silver": {"pedidos": pd.DataFrame({"valor": range(10, 210, 10),
                                            "quantidade": [1] * 20})},
        "dims": {}, "fatos": {}, "calendario": pd.DataFrame(),
        "relatorios": {
            "resumo": (pd.DataFrame({"faturamento": [1000.0]}), {"faturamento": "moeda"}),
            "por_produto": (pd.DataFrame({
                "produto": ["Notebook", "Mouse", "Monitor", "Cadeira", "Headset"],
                "unidades": [10, 100, 20, 5, 50],
                "faturamento": [500.0, 300.0, 100.0, 60.0, 40.0]}),
                {"unidades": "inteiro", "faturamento": "moeda"}),
            "por_uf": (pd.DataFrame({"uf": ["SP", "RJ", "MG"],
                                     "faturamento": [600.0, 250.0, 150.0]}),
                       {"faturamento": "moeda"}),
            "mensal": (mensal, {"faturamento": "moeda"}),
            "categoria_canal": (pd.DataFrame({
                "categoria": ["A", "A", "B", "B"], "canal": ["Site", "Loja", "Site", "Loja"],
                "faturamento": [400.0, 100.0, 300.0, 200.0]}), {"faturamento": "moeda"}),
        },
    }


def test_score_componentes_auditaveis():
    score = score_qualidade(_contexto_ecommerce())
    assert 0 <= score["nota"] <= 100
    assert score["cobertura"] == 0.96
    assert {c[0] for c in score["componentes"]} == {
        "Cobertura", "Completude", "Sem duplicidade", "Dentro das regras", "Reconciliação"}


def test_ranking_participacao_concentracao_e_oportunidade():
    ranks = rankings(_contexto_ecommerce())
    produto = next(r for r in ranks if r["dimensao"] == "produto")
    assert produto["tabela"].iloc[0, 0] == "Notebook"
    assert produto["tabela"]["Participação"].sum() == 1.0
    assert produto["top3_share"] == 0.9
    assert produto["oportunidade"]["item"] == "Cadeira"  # médio alto, volume baixo


def test_tendencia_comparativo_ano_anterior_e_media_movel():
    tends = tendencias(_contexto_ecommerce())
    tabela = tends[0]["tabela"]
    assert "Vs. mesmo período do ano anterior" in tabela.columns
    assert "Média móvel (3 períodos)" in tabela.columns
    assert tabela.iloc[-1]["Vs. mesmo período do ano anterior"] == 1.0  # 200 vs 100


def test_fluxo_rh_admitidos_demitidos_turnover():
    colaboradores = pd.DataFrame({
        "departamento": ["Vendas"] * 6 + ["Operações"] * 4,
        "admissao": pd.to_datetime(["2022-01-10", "2022-03-01", "2023-02-01", "2023-05-01",
                                    "2024-01-15", "2024-06-01", "2022-07-01", "2023-01-20",
                                    "2024-03-01", "2024-09-01"]),
        "desligamento": pd.to_datetime(["2024-02-01", None, None, "2024-08-01", None, None,
                                        "2023-06-01", None, None, None]),
    })
    contexto = {"projeto": {"analise": {"fluxo": {
        "tabela": "colaboradores", "entrada": "admissao", "saida": "desligamento",
        "rotulo_entrada": "Admitidos", "rotulo_saida": "Demitidos",
        "recortes": ["departamento"]}}},
        "silver": {"colaboradores": colaboradores}}
    resultado = fluxo(contexto)
    por_ano = resultado["por_ano"].set_index("Ano")
    assert por_ano.loc[2022, "Admitidos"] == 3
    assert por_ano.loc[2024, "Demitidos"] == 2
    assert por_ano.loc[2024, "Quadro no fim do ano"] == 7
    assert resultado["ativos"] == 7
    assert "Departamento" in resultado["recortes"]


def test_descobertas_fato_hipotese_recomendacao(tmp_path):
    contexto = _contexto_ecommerce()
    analise = analisar(contexto)
    assert analise["descobertas"]
    for d in analise["descobertas"]:
        assert d["titulo"] and d["fato"] and d["hipotese"] and d["recomendacao"]
    caminho = tmp_path / "completo.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    livro = load_workbook(caminho)
    assert livro.sheetnames[:3] == ["1. Visão Executiva", "2. Dashboard", "3. Indicadores"]
    assert len(livro["1. Visão Executiva"]._charts) == 0  # curadoria: gráfico uma vez só, no Dashboard
    textos = [str(c.value) for aba in livro.worksheets for linha in aba.iter_rows()
              for c in linha if c.value]
    assert any("Qualidade do dado" in t for t in textos)
    assert any("Notebook lidera" in t for t in textos)
    assert not any("Nan" in t or "ecommerce_teste" in t for t in textos)
