"""Dashboards ricos: escolha de gráfico pelo dado, cores consistentes e tabelas de apoio."""
import pandas as pd
from openpyxl import load_workbook

from motor_lake.analise_descritiva import analisar
from motor_lake.dashboards import COR_NEUTRA, RegistroCores, montar_paineis
from motor_lake.relatorio_completo import escrever_relatorio_completo
from tests.test_analise_descritiva import _contexto_ecommerce


def _contexto_rico():
    contexto = _contexto_ecommerce()
    contexto["projeto"]["relatorios"]["mensal_canal"] = {
        "titulo": "Faturamento mensal por canal", "agrupar_por": ["ano_mes", "canal"],
        "medidas": {"faturamento": {"soma": "valor", "formato": "moeda"}}}
    contexto["projeto"]["relatorios"]["por_categoria"] = {
        "titulo": "Categorias", "agrupar_por": ["categoria"],
        "medidas": {"faturamento": {"soma": "valor", "formato": "moeda"}}}
    meses = [f"2026-{mes:02d}" for mes in range(1, 13)]
    contexto["relatorios"]["mensal_canal"] = (pd.DataFrame({
        "ano_mes": meses * 2, "canal": ["Site"] * 12 + ["Loja"] * 12,
        "faturamento": [60.0 + i for i in range(12)] + [40.0 + i for i in range(12)]}),
        {"faturamento": "moeda"})
    contexto["relatorios"]["por_categoria"] = (pd.DataFrame({
        "categoria": ["Informática", "Móveis", "Áudio"],
        "faturamento": [500.0, 300.0, 200.0]}), {"faturamento": "moeda"})
    return contexto


def test_registro_cores_estavel_e_neutro():
    registro = RegistroCores()
    assert registro.cor("SP") == registro.cor("SP")
    assert registro.cor("SP") != registro.cor("RJ")
    assert registro.cor("Não informado") == COR_NEUTRA
    assert registro.cor("Outros") == COR_NEUTRA


def test_escolha_de_graficos_pelo_formato_do_dado():
    contexto = _contexto_rico()
    resultado = montar_paineis(contexto, analisar(contexto))
    tipos = {p["tipo"] for p in resultado["paineis"]}
    # linha, barras, pizza, colunas, empilhado, dispersão, mapa de calor.
    # Rosca/área só entram com ângulo novo (outra medida): repetir a
    # mesma medida em vários painéis foi proibido na revisão do Gustavo.
    assert {"line", "bar", "pie", "column", "column_stacked",
            "scatter", "heatmap"} <= tipos
    for painel in resultado["paineis"]:
        assert painel["pergunta"].endswith("?")
        assert painel["leitura"]
        assert painel["tabela"] is not None and len(painel["tabela"])


def test_cor_da_categoria_consistente_entre_graficos():
    contexto = _contexto_rico()
    resultado = montar_paineis(contexto, analisar(contexto))
    cores_por_categoria = {}
    for painel in resultado["paineis"]:
        for serie in painel["series"]:
            if not serie.get("pontos"):
                continue
            for categoria, cor in zip(painel["categorias"], serie["pontos"]):
                if categoria in cores_por_categoria:
                    assert cores_por_categoria[categoria] == cor, categoria
                cores_por_categoria[categoria] = cor
    # Notebook aparece no ranking (barras) e na dispersão com a mesma cor
    assert "Notebook" in cores_por_categoria


def test_tabela_de_apoio_bate_com_o_grafico():
    contexto = _contexto_rico()
    resultado = montar_paineis(contexto, analisar(contexto))
    for painel in resultado["paineis"]:
        if painel["tipo"] in ("pie", "doughnut"):
            tabela = painel["tabela"]
            valores_tabela = tabela.iloc[:-1, 1].astype(float).tolist()
            assert valores_tabela == painel["series"][0]["valores"]
            assert tabela.iloc[-1, 0] == "Total"
            assert abs(tabela.iloc[:-1, 2].sum() - 1.0) < 1e-9
        if painel["tipo"] == "bar" and painel["familia"] == "ranking":
            tabela = painel["tabela"]
            assert tabela.iloc[:len(painel["categorias"]), 0].tolist() == painel["categorias"]
            assert tabela.iloc[:len(painel["categorias"]), 1].astype(float).tolist() == \
                painel["series"][0]["valores"]


def test_ausencia_de_grafico_explicada():
    contexto = _contexto_ecommerce()
    contexto["relatorios"] = {"resumo": contexto["relatorios"]["resumo"]}
    contexto["projeto"]["relatorios"] = {"resumo": contexto["projeto"]["relatorios"]["resumo"]}
    resultado = montar_paineis(contexto, analisar(contexto))
    assert resultado["ausencias"]
    assert any("tendência" in a.lower() for a in resultado["ausencias"])


def test_aba_dashboard_no_relatorio(tmp_path):
    contexto = _contexto_rico()
    caminho = tmp_path / "completo.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    livro = load_workbook(caminho)
    assert livro.sheetnames[1] == "2. Dashboard"
    dashboard = livro["2. Dashboard"]
    assert len(dashboard._charts) >= 6  # curadoria: sem painel repetido
    tipos = {type(g).__name__ for g in dashboard._charts}
    assert {"LineChart", "BarChart", "PieChart", "ScatterChart"} <= tipos
    textos = [str(c.value) for linha in dashboard.iter_rows() for c in linha if c.value]
    assert any(t.startswith("Leitura:") for t in textos)
    assert any("mesma cor" in t for t in textos)
    # formatação condicional presente (barras de dados / mapa de calor)
    assert len(dashboard.conditional_formatting._cf_rules) >= 2
