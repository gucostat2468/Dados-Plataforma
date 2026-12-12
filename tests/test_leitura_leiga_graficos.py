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
    # curadoria: título uma vez só, na faixa do painel (não duplicado no
    # gráfico); a pergunta é conferida no texto da planilha, abaixo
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
    assert any("Quem" in t and "?" in t for t in textos)
    assert any("Soma até aqui" in t for t in textos)
    assert not any(t.strip() == "Acumulado" for t in textos)
    assert any("soma correndo de cima para baixo" in t for t in textos)


def test_todo_rotulo_de_categoria_aparece_sem_pular(tmp_path):
    """Print do Brasileirão: Santos/Atlético-MG/etc. sumiram do eixo.
    Todo eixo de categorias sai com tickLblSkip/tickMarkSkip = 1
    (um rótulo por categoria) e barra ganha altura por categoria."""
    import re

    from motor_lake.relatorio_completo import _altura_barras, _eixo_categorias

    for n in (1, 6, 10, 20, 40):
        eixo = _eixo_categorias(n)
        assert eixo["interval_unit"] == 1
        assert eixo["interval_tick"] == 1
        assert eixo["label_position"] == "next_to"
    assert _altura_barras(10, 300) >= 76 + 26 * 10
    assert _altura_barras(20, 300) > _altura_barras(10, 300)

    caminho = tmp_path / "relatorio.xlsx"
    escrever_relatorio_completo(_contexto_ecommerce(), caminho)
    with zipfile.ZipFile(caminho) as z:
        xmls = [z.read(n).decode("utf-8", "ignore")
                for n in z.namelist() if n.startswith("xl/charts/")]
    eixos = re.findall(r"<c:catAx>.*?</c:catAx>", "\n".join(xmls), re.S)
    assert eixos, "relatório sem eixo de categorias para conferir"
    for eixo_xml in eixos:
        assert '<c:tickLblSkip val="1"/>' in eixo_xml
        assert '<c:tickMarkSkip val="1"/>' in eixo_xml
        assert '<c:delete val="1"/>' not in eixo_xml


def test_dashboard_nao_repete_mesma_medida_sem_angulo_novo():
    """Revisão do Gustavo: 3-4 gráficos só de gols do mandante.
    No máximo um ranking, uma participação e uma tendência por medida,
    e os demais painéis buscam outra medida/dimensão declarada."""
    from collections import Counter

    contexto = _contexto_ecommerce()
    resultado = montar_paineis(contexto, analisar(contexto))
    contagem = Counter((p["angulo"], p["medida"]) for p in resultado["paineis"]
                       if p["angulo"] in ("ranking", "participacao", "tendencia")
                       and p["medida"])
    assert contagem and max(contagem.values()) == 1
    medidas = {p["medida"] for p in resultado["paineis"] if p["medida"]}
    assert len(medidas) >= 2  # faturamento e unidades, não só a principal


def test_projeto_com_uma_medida_explica_concentracao():
    contexto = _contexto_ecommerce()
    contexto["projeto"]["relatorios"] = {
        "por_uf": contexto["projeto"]["relatorios"]["por_uf"]}
    contexto["relatorios"] = {"por_uf": contexto["relatorios"]["por_uf"]}
    resultado = montar_paineis(contexto, analisar(contexto))
    textos = " ".join([p["leitura"] for p in resultado["paineis"]]
                      + resultado["ausencias"])
    assert "única medida declarada" in textos
    assert "declare outras medidas" in textos


def test_cobertura_de_perspectivas_e_roteiro_power_bi():
    """Toda medida/dimensão declarada relevante em algum ângulo, com o
    fora nomeado; e o roteiro Power BI espelha as perspectivas."""
    from motor_lake.cobertura_perspectivas import cobertura, roteiro_power_bi

    contexto = _contexto_ecommerce()
    cob = cobertura(contexto, analisar(contexto))
    assert cob["total"] >= 4 and cob["analisadas"] >= 3
    assert "Cobertura de perspectivas" in cob["resumo"]
    for linha in cob["linhas"]:
        assert linha["Onde aparece / por quê"]
    catalogo = {"projeto": "loja", "oficiais": 2, "sugestoes": 0, "medidas": [
        {"nome": "Total Faturamento", "familia": "Base", "status": "oficial",
         "persona": "Diretoria", "responde": "x", "formato": "Moeda",
         "dependencias": "y", "dax": "Total Faturamento = 1",
         "exemplo": "e", "armadilha": "a"},
        {"nome": "Faturamento mês anterior", "familia": "Tempo",
         "status": "oficial", "persona": "Gerência", "responde": "x",
         "formato": "Moeda", "dependencias": "y",
         "dax": "Faturamento mês anterior = 1", "exemplo": "e",
         "armadilha": "a"}]}
    roteiro = roteiro_power_bi(catalogo, contexto["projeto"], {})
    for trecho in ("O que levantar no Power BI", "Página 1. Visão executiva",
                   "Segmentações da página", "Ordem de leitura",
                   "[Total Faturamento]", "anti-repetição"):
        assert trecho in roteiro
    from motor_lake.dicionario_dax import renderizar_md
    assert "O que levantar no Power BI" in renderizar_md(catalogo)
