"""Leitura leiga (revisão do Gustavo nos prints do Brasileirão):
título de gráfico é pergunta/frase completa, 'Soma até aqui' explicado e
pizza sem fatia muda (fatia pequena vira barra com valor)."""
import zipfile

import pandas as pd

from motor_lake.analise_descritiva import analisar, rankings
from motor_lake.dashboards import RegistroCores, _painel_participacao, montar_paineis
from motor_lake.relatorio_completo import GLOSSARIO_LEIGO, escrever_relatorio_completo
from tests.test_analise_descritiva import _contexto_ecommerce


def _ranking(valores):
    tabela = pd.DataFrame({
        "Mandante": [f"Time {i}" for i in range(len(valores))],
        "Gols casa": valores,
        "Participação": [v / sum(valores) for v in valores],
        "Soma até aqui": pd.Series(valores).cumsum() / sum(valores),
    })
    return {"dimensao": "mandante", "medida": "gols_casa", "formato": "inteiro",
            "tabela": tabela, "total": float(sum(valores)), "top3_share": 0.16,
            "tem_negativo": False}


def test_coluna_acumulado_virou_soma_ate_aqui_explicada():
    contexto = _contexto_ecommerce()
    for r in rankings(contexto):
        assert "Acumulado" not in r["tabela"].columns
        assert "Soma até aqui" in r["tabela"].columns
    resultado = montar_paineis(contexto, analisar(contexto))
    painel = next(p for p in resultado["paineis"] if p["familia"] == "ranking")
    assert "Soma até aqui" in painel["tabela"].columns
    assert "soma correndo de cima para baixo" in painel["leitura"]
    assert any(t == "Soma até aqui" for t, _ in GLOSSARIO_LEIGO)


def test_pizza_com_fatia_pequena_vira_barra_com_valor():
    r = _ranking([754, 752, 743, 734, 710, 10377])
    painel = _painel_participacao(r, RegistroCores(), "pie", "participacao-x")
    assert painel["tipo"] == "bar"
    assert "virou barras" in painel["leitura"]
    r2 = _ranking([500, 300, 200])
    painel2 = _painel_participacao(r2, RegistroCores(), "pie", "participacao-y")
    assert painel2["tipo"] == "pie"


def test_titulos_de_grafico_sao_pergunta_e_pizza_tem_rotulo_completo(tmp_path):
    contexto = _contexto_ecommerce()
    caminho = tmp_path / "relatorio.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    with zipfile.ZipFile(caminho) as z:
        xmls = [z.read(n).decode("utf-8", "ignore")
                for n in z.namelist() if n.startswith("xl/charts/")]
    assert xmls
    tudo = "\n".join(xmls)
    assert "— maiores" not in tudo
    assert "— participação" not in tudo
    assert "— evolução" not in tudo
    assert "Quem lidera em" in tudo or "De onde vem" in tudo
    if "pieChart" in tudo or "doughnutChart" in tudo:
        assert 'showPercent val="1"' in tudo
        assert 'showCatName val="1"' in tudo
        assert 'showLeaderLines val="1"' in tudo
        assert 'dLblPos val="outEnd"' in tudo
    from openpyxl import load_workbook
    wb = load_workbook(caminho, read_only=True)
    textos = []
    for ws in wb.worksheets:
        for linha in ws.iter_rows(values_only=True):
            textos += [str(v) for v in linha if v]
    assert any("Soma até aqui" in t for t in textos)
    assert not any(t.strip() == "Acumulado" for t in textos)
    assert any("soma correndo de cima para baixo" in t for t in textos)
