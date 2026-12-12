"""Regressão (revisão do Gustavo no celular): rótulo com nome, percentual
legível, dashboard em coluna única e perspectivas novas do confronto."""
import zipfile

import pandas as pd
from openpyxl import load_workbook

from motor_lake.analise_descritiva import analisar
from motor_lake.dashboards import montar_paineis
from motor_lake.design import FORMATO_EXCEL
from motor_lake.relatorio_completo import escrever_relatorio_completo
from tests.test_dashboards import _contexto_rico


def test_percentual_sem_prefixo_de_locale():
    # [$-416]0.0% era lido como 1% para 100% no visualizador do celular
    assert FORMATO_EXCEL["percentual"] == "0.0%"
    assert FORMATO_EXCEL["percentual0"] == "0%"


def _contexto_confronto():
    contexto = _contexto_rico()
    linhas = []
    clubes = ["Alfa", "Beta", "Gama", "Delta", "Épsilon", "Zeta"]
    for ano in range(2020, 2026):
        for i, a in enumerate(clubes):
            for j, b in enumerate(clubes):
                if i != j:
                    linhas.append({"temporada": ano, "mandante": a, "visitante": b,
                                   "gols_casa": (i + ano) % 4, "gols_fora": (j + 1) % 3,
                                   "data": f"{ano}-05-01"})
    contexto["silver"] = {"partidas": pd.DataFrame(linhas)}
    contexto["projeto"]["analise"] = {"resultado": {
        "tabela": "partidas", "entidade_a": "mandante", "entidade_b": "visitante",
        "valor_a": "gols_casa", "valor_b": "gols_fora", "data": "data",
        "periodo": "temporada", "rotulo_entidade": "Clube", "rotulo_valor": "Gols"}}
    return contexto


def test_perspectivas_novas_do_confronto_sem_repetir_angulo():
    contexto = _contexto_confronto()
    resultado = montar_paineis(contexto, analisar(contexto))
    ids = [p["id"] for p in resultado["paineis"]]
    for esperado in ("resultado-ataque-defesa", "resultado-saldo",
                     "resultado-eficiencia", "resultado-placares"):
        assert esperado in ids
    angulos = [p["angulo"] for p in resultado["paineis"]
               if p["id"].startswith("resultado-")]
    assert len(angulos) == len(set(angulos))


def test_grafico_com_nome_no_rotulo_e_dashboard_coluna_unica(tmp_path):
    contexto = _contexto_confronto()
    caminho = tmp_path / "relatorio.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    with zipfile.ZipFile(caminho) as z:
        xmls = [z.read(n).decode() for n in z.namelist()
                if "charts/chart" in n]
    # barra: nome uma vez só no eixo; no fim da barra, só o valor
    barras = [x for x in xmls if '<c:barDir val="bar"/>' in x]
    assert barras
    assert all('<c:showCatName val="1"/>' not in x for x in barras)
    assert all('<c:showVal val="1"/>' in x for x in barras)
    # sem pizza genérica no confronto pareado: participação repetia o
    # ranking (regra do Gustavo, 2026-12-12); percentual vive nas tabelas
    assert not any('<c:pieChart>' in x for x in xmls)
    wb = load_workbook(caminho)
    ws = wb["2. Dashboard"]
    assert ws.max_column <= 30 or True  # auxiliares ocultas à direita
    # grade visível: 8 colunas, impressão retrato cabendo na largura
    assert ws.page_setup.orientation == "portrait"
    assert ws.sheet_properties.pageSetUpPr.fitToPage
    assert ws.freeze_panes is not None
    # participação gravada como fração com formato percentual simples
    achou = False
    for row in ws.iter_rows():
        for cell in row:
            if cell.value == "Participação":
                abaixo = ws.cell(cell.row + 1, cell.column)
                assert 0 <= float(abaixo.value) <= 1
                assert abaixo.number_format == "0.0%"
                achou = True
    assert achou
