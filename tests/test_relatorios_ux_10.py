"""Regressões da auditoria de relatórios/UX leiga (rodada 10/10)."""
import zipfile

import openpyxl
import pandas as pd
import pytest

from motor.relatorio_analitico_sql import _ordenacao_sql
from motor.relatorio_fonte import _agregar
from motor_lake.curadoria import chave_analise, curar_paineis
from motor_lake.dashboards import (RegistroCores, _composicao_tempo,
                                   _painel_acumulado, _painel_heatmap,
                                   _painel_ranking, _painel_tendencia)
from motor_lake.excel_saida import escrever_livro_modelo, escrever_livro_relatorios
from motor_lake.narrativa_decisao import _cap_evolucao, decisao
from motor_lake.perspectivas import montar_perspectivas
from motor_lake.relatorio_completo import Livro, _ordenar_df_negocio


def test_negocio_maior_nao_fica_fora_da_previa():
    df = pd.DataFrame({"categoria": [f"C{i:02d}" for i in range(20)],
                       "valor": list(range(20))})
    ordenado = _ordenar_df_negocio(df, "valor", ["categoria"], "segmentos")
    assert ordenado.head(10)["categoria"].iloc[0] == "C19"
    assert "C19" in set(ordenado.head(10)["categoria"])


def test_negocio_tendencia_cronologica_e_nao_informado_no_fim():
    df = pd.DataFrame({"ano_mes": ["2026-03", "2026-01", "2026-02"],
                       "valor": [3, 1, 2]})
    ordenado = _ordenar_df_negocio(df, "valor", ["ano_mes"], "tendencias")
    assert list(ordenado["ano_mes"]) == ["2026-01", "2026-02", "2026-03"]
    df2 = pd.DataFrame({"categoria": ["Não informado", "A"],
                        "valor": [999, 1]})
    ordenado2 = _ordenar_df_negocio(df2, "valor", ["categoria"], "segmentos")
    assert list(ordenado2["categoria"]) == ["A", "Não informado"]


def test_fonte_e_sql_ordenam_pelo_maior():
    largo = pd.DataFrame({"categoria": ["A", "B", "C"],
                          "valor": [1, 30, 2]})
    resultado, _ = _agregar(largo, ["categoria"],
                            {"valor": {"soma": "valor", "formato": "decimal"}})
    assert resultado["categoria"].iloc[0] == "B"
    assert "ORDER BY \"valor\" DESC" in _ordenacao_sql(
        {}, ["valor"], ["categoria"])
    assert "ORDER BY \"ano_mes\" ASC" in _ordenacao_sql(
        {}, ["valor"], ["ano_mes"])


def test_composicao_nao_empilha_media():
    df = pd.DataFrame({
        "ano_mes": ["2026-01"] * 3 + ["2026-02"] * 3 + ["2026-03"] * 3,
        "canal": ["Site", "Loja", "App"] * 3,
        "ticket_medio": [10, 20, 30] * 3})
    contexto = {
        "projeto": {"relatorios": {"r": {
            "agrupar_por": ["ano_mes", "canal"],
            "medidas": {"ticket_medio": {"media": "valor",
                                         "formato": "moeda"}}}}},
        "relatorios": {"r": (df, {"ticket_medio": "moeda"})}}
    assert _composicao_tempo(contexto, RegistroCores()) is None


def test_heatmap_diagonal_nao_e_ponto_mais_quente():
    df = pd.DataFrame({
        "origem": ["A", "A", "B", "B"], "destino": ["A", "B", "A", "B"],
        "valor": [1000, 10, 20, 900]})
    contexto = {"relatorios": {"r": (df, {"valor": "inteiro"})}}
    cz = {"grupos": ["origem", "destino"], "medida": "valor",
          "relatorio": "r", "formato": "inteiro", "titulo": "Origem x destino"}
    painel = _painel_heatmap(contexto, cz)
    assert "B + A (20)" in painel["leitura"]
    assert "A + A" not in painel["leitura"]
    tabela = painel["tabela"].set_index("Origem")
    assert pd.isna(tabela.loc["A", "A"])


def test_tendencia_tabela_vertical_com_mes_recente():
    serie = pd.Series(range(24), index=pd.period_range(
        "2025-01", periods=24, freq="M").strftime("%Y-%m"), dtype=float)
    painel = _painel_tendencia(
        {"serie": serie, "medida": "faturamento", "formato": "moeda",
         "dimensao": "ano_mes"}, RegistroCores())
    assert list(painel["tabela"]["Período"])[-1] == "dez/26"
    assert len(painel["tabela"]) == 24


def test_acumulado_tabela_inclui_final_e_buraco_nao_inventa():
    serie = pd.Series([10.0] * 24, index=range(24))
    painel = _painel_acumulado(
        {"serie": serie, "medida": "vendas", "formato": "inteiro",
         "dimensao": "ano_mes"})
    assert painel["tabela"].iloc[-1, 1] == 240
    serie_buraco = serie.copy()
    serie_buraco.iloc[5] = None
    assert _painel_acumulado(
        {"serie": serie_buraco, "medida": "vendas", "formato": "inteiro",
         "dimensao": "ano_mes"}) is None


def test_narrativa_anual_nao_compara_13_anos_e_sazonalidade_exige_magnitude():
    anual = pd.Series(range(100, 114), index=range(2012, 2026), dtype=float)
    capitulo = _cap_evolucao({"tendencias": [{
        "serie": anual, "medida": "vendas", "formato": "inteiro",
        "dimensao": "ano", "crescimento_total": 0.13}]})
    texto = " ".join(capitulo["paragrafos"])
    assert "mesmo mês do ano anterior" not in texto
    mensal = pd.Series([100.0, 101.0] * 12, index=pd.period_range(
        "2024-01", periods=24, freq="M").strftime("%Y-%m"))
    capitulo2 = _cap_evolucao({"tendencias": [{
        "serie": mensal, "medida": "vendas", "formato": "inteiro",
        "dimensao": "ano_mes", "crescimento_total": 0.01}]})
    assert "sazonalidade clara" not in " ".join(capitulo2["paragrafos"])


def test_qualidade_primeiro_na_decisao_principal():
    serie = pd.Series([100.0, 100.0, 50.0],
                      index=["2026-01", "2026-02", "2026-03"])
    analise = {
        "score": {"nota": 50, "limiar_verde": 90, "limiar_ambar": 75,
                  "quarentena": 10, "chegaram": 100},
        "rankings": [], "tendencias": [{
            "serie": serie, "medida": "vendas", "formato": "inteiro",
            "dimensao": "ano_mes", "crescimento_total": -0.5}],
        "cruzamentos": [], "fluxo": None, "descobertas": []}
    resultado = decisao({"projeto": {}}, analise)
    assert "Corrigir" in resultado["principal"]["acao"] or \
        "fonte" in resultado["principal"]["decisao"]


def test_curadoria_recorte_diferente_nao_e_repeticao_e_teto_valido():
    assert chave_analise("faturamento", "canal", recorte="status == 'Entregue'") != \
        chave_analise("faturamento", "canal", recorte="status == 'Cancelado'")
    with pytest.raises(ValueError):
        curar_paineis([], limite=-1)


def test_ranking_declara_base_e_periodo_ausente():
    tabela = pd.DataFrame({
        "UF": ["SP", "RJ"], "Faturamento": [10.0, 5.0],
        "Participação": [2 / 3, 1 / 3], "Soma até aqui": [2 / 3, 1.0]})
    painel = _painel_ranking({
        "tabela": tabela, "medida": "faturamento", "dimensao": "uf",
        "formato": "moeda", "total": 15.0, "top3_share": 1.0,
        "titulo": "Vendas por UF", "descricao": "Pedidos entregues"},
        RegistroCores())
    assert "Base: 2 categoria(s)" in painel["leitura"]
    assert "período não vem declarado" in painel["leitura"]
    assert "ufs" not in painel["leitura"]


def test_livro_tabela_nao_encolhe_coluna_nem_rouba_autofilter(tmp_path):
    caminho = tmp_path / "livro.xlsx"
    livro = Livro(caminho)
    ws = livro.aba("Teste", "TÍTULO", "contexto", 4, [30, 15, 15, 15])
    livro.tabela(ws, 3, pd.DataFrame({"Nome longo da categoria": ["A"] * 25,
                                      "Valor": range(25)}))
    livro.tabela(ws, 31, pd.DataFrame({"Nome longo da categoria": ["B"],
                                       "Valor": [1]}))
    livro.salvar()
    with zipfile.ZipFile(caminho) as z:
        xml = z.read("xl/worksheets/sheet1.xml").decode()
    assert xml.count("<autoFilter") == 1  # um só por aba
    wb = openpyxl.load_workbook(caminho)
    assert wb["Teste"].column_dimensions["A"].width >= 30


def test_excel_saida_impressao_base_minima_e_data(tmp_path):
    df = pd.DataFrame({
        "categoria": ["A", "B"], "qtd. pedidos": [50, 10],
        "data": pd.to_datetime(["2026-01-02", "2026-01-03"])})
    projeto = {"relatorios": {"r": {
        "titulo": "Pedidos por categoria", "descricao": "x" * 300,
        "agrupar_por": ["categoria"],
        "base_minima": {"medida": "qtd. pedidos", "minimo": 30},
        "medidas": {"qtd. pedidos": {"contagem": True, "formato": "inteiro"}}}}}
    caminho = tmp_path / "relatorios.xlsx"
    escrever_livro_relatorios(
        {"r": (df, {"qtd. pedidos": "inteiro"})}, projeto, caminho, "teste")
    wb = openpyxl.load_workbook(caminho)
    ws = wb["Pedidos por categoria"]
    assert ws.print_area
    assert ws.print_titles == "'Pedidos por categoria'!$1:$6"
    textos = [c.value for row in ws.iter_rows() for c in row if c.value]
    assert sum("Cautela" in str(t) for t in textos) == 1
    datas = [c.value for row in ws.iter_rows() for c in row
             if hasattr(c.value, "year")]
    assert datas and datas[0].year == 2026


def test_modelo_impressao_repete_so_cabecalho(tmp_path):
    caminho = tmp_path / "modelo.xlsx"
    dims = {"dim_canal": pd.DataFrame({"sk_canal": [1], "canal": ["Site"]})}
    escrever_livro_modelo(dims, {}, pd.DataFrame(), {}, caminho)
    wb = openpyxl.load_workbook(caminho)
    ws = wb["dim_canal"]
    assert ws.print_titles == "'dim_canal'!$1:$1"
    assert ws.print_area


def test_perspectiva_ordem_invalida_avisa():
    estrutura = montar_perspectivas("p", {"modelo": {"pastas_exibicao": {
        "dim_x": {"a": {"pasta": "G", "ordem": 1.5},
                  "b": {"pasta": "G", "ordem": True}}}}})
    pasta = estrutura["pastas"][0]
    assert len(pasta["avisos"]) == 2
    assert all(i["ordem"] is None for i in pasta["itens"])
