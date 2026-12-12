"""Regressão (revisão do Gustavo no PDF de 146 páginas): curadoria.

Nenhuma análise repetida — mesma pergunta/medida/dimensão uma vez só no
relatório inteiro; teto de painéis; ranking de taxa só com exposição
comparável; rótulo de dados em todo gráfico; impressão sem páginas em
branco das colunas auxiliares.
"""
import re
import zipfile

import pandas as pd
from openpyxl import load_workbook

from motor_lake.analise_descritiva import analisar
from motor_lake.curadoria import (MAX_PAINEIS_DASHBOARD, RegistroAnalises,
                                  chave_analise, curar_paineis,
                                  exposicao_minima_taxa)
from motor_lake.dashboards import montar_paineis
from motor_lake.relatorio_completo import escrever_relatorio_completo
from tests.test_dashboard_celular import _contexto_confronto


def test_registro_uma_analise_de_cada_coisa():
    registro = RegistroAnalises()
    chave = chave_analise("gols_casa", "mandante", "Quem lidera?")
    assert registro.reivindicar(chave, "Dashboard")
    # mesmo par com outro título/ângulo continua sendo a mesma análise
    assert not registro.reivindicar(
        chave_analise("gols_casa", "mandante", "De onde vem?"), "Segmentos")
    assert registro.cortadas


def test_curar_paineis_sem_repetir_e_com_teto():
    paineis = [{"id": f"ranking-{i}", "pergunta": f"Pergunta {i}?",
                "medida": "gols", "dimensao": "clube", "angulo": "ranking"}
               for i in range(5)]
    paineis += [{"id": f"resultado-{i}", "pergunta": f"Outra {i}?",
                 "medida": None, "dimensao": None, "angulo": f"a{i}"}
                for i in range(20)]
    mantidos, cortados = curar_paineis(paineis, limite=12)
    assert len(mantidos) == 12
    pares = [(p["medida"], p["dimensao"]) for p in mantidos if p["medida"]]
    assert len(pares) == len(set(pares)) == 1
    assert cortados


def test_exposicao_minima_taxa_e_mediana():
    assert exposicao_minima_taxa([10, 20, 30, 40]) == 25
    assert exposicao_minima_taxa([152, 380, 760, 874]) == 570


def _contexto_taxa_base_pequena():
    """Clube novo eficiente com poucos jogos não lidera a eficiência."""
    contexto = _contexto_confronto()
    linhas = []
    # Veteranos: 6 temporadas de confrontos entre si
    for ano in range(2020, 2026):
        for a in ("Alfa", "Beta", "Gama", "Delta"):
            for b in ("Alfa", "Beta", "Gama", "Delta"):
                if a != b:
                    linhas.append({"temporada": ano, "mandante": a, "visitante": b,
                                   "gols_casa": 2, "gols_fora": 1,
                                   "data": f"{ano}-05-01"})
    # Novato: 1 temporada, vence de 1x0 (eficiência máxima, base pequena)
    for b in ("Alfa", "Beta", "Gama", "Delta"):
        linhas.append({"temporada": 2025, "mandante": "Novato", "visitante": b,
                       "gols_casa": 1, "gols_fora": 0, "data": "2025-06-01"})
        linhas.append({"temporada": 2025, "mandante": b, "visitante": "Novato",
                       "gols_casa": 0, "gols_fora": 1, "data": "2025-07-01"})
    contexto["silver"] = {"partidas": pd.DataFrame(linhas)}
    contexto["projeto"]["analise"]["resultado"]["rotulo_periodo"] = "Temporadas"
    return contexto


def test_eficiencia_exige_exposicao_comparavel_e_mostra_base():
    contexto = _contexto_taxa_base_pequena()
    resultado = montar_paineis(contexto, analisar(contexto))
    painel = next(p for p in resultado["paineis"]
                  if p["id"] == "resultado-eficiencia")
    assert "Novato" not in painel["categorias"]
    assert "Novato" in painel["leitura"]  # nomeado como não comparável
    assert "base pequena" in painel["leitura"]
    assert "Confrontos" in painel["tabela"].columns
    assert "Temporadas" in painel["tabela"].columns


def test_dashboard_sem_par_repetido_e_com_teto():
    contexto = _contexto_confronto()
    resultado = montar_paineis(contexto, analisar(contexto))
    paineis = resultado["paineis"]
    assert len(paineis) <= MAX_PAINEIS_DASHBOARD
    pares = [(p["medida"], p["dimensao"]) for p in paineis
             if p.get("medida") and p.get("dimensao")]
    assert len(pares) == len(set(pares)), pares
    perguntas = [p["pergunta"] for p in paineis]
    assert len(perguntas) == len(set(perguntas))


def test_relatorio_inteiro_sem_analise_repetida_e_rotulo_em_todo_grafico(tmp_path):
    contexto = _contexto_confronto()
    caminho = tmp_path / "relatorio.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    with zipfile.ZipFile(caminho) as z:
        xmls = [z.read(n).decode() for n in z.namelist()
                if "charts/chart" in n]
    assert xmls
    for xml in xmls:
        # rótulo de dados em todo gráfico: valor ou percentual
        assert ('<c:showVal val="1"/>' in xml
                or '<c:showPercent val="1"/>' in xml
                or '<c:showCatName val="1"/>' in xml), xml[:400]
    livro = load_workbook(caminho)
    # Visão Executiva sem gráfico repetido do dashboard
    assert len(livro["1. Visão Executiva"]._charts) == 0
    # área de impressão definida e sem colunas auxiliares (nada de
    # dezenas de páginas em branco)
    for aba in livro.worksheets:
        assert aba.print_area, aba.title
        fim = aba.print_area.split(":")[-1]
        coluna = re.search(r"([A-Z]+)", fim).group(1)
        assert len(coluna) == 1, (aba.title, aba.print_area)
    # dashboard com quebra de página antes de cada painel
    dashboard = livro["2. Dashboard"]
    assert len(dashboard.row_breaks) >= 2
