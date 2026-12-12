"""Perspectiva de confronto pareado: V/E/D, forma, casa×fora, evolução."""
import pandas as pd

from motor_lake.analise_descritiva import resultados
from motor_lake.dashboards import montar_paineis


def _ctx(declarar=True):
    df = pd.DataFrame({
        "data": pd.date_range("2024-01-01", periods=8, freq="7D"),
        "temporada": [2024] * 4 + [2025] * 4,
        "mandante": ["A", "B", "A", "C", "A", "B", "C", "A"],
        "visitante": ["B", "A", "C", "A", "B", "C", "B", "C"],
        "gols_mandante": [2, 0, 1, 1, 3, 2, 0, 0],
        "gols_visitante": [0, 1, 1, 2, 1, 2, 0, 2]})
    analise = {"resultado": {
        "tabela": "partidas", "entidade_a": "mandante",
        "entidade_b": "visitante", "valor_a": "gols_mandante",
        "valor_b": "gols_visitante", "data": "data", "periodo": "temporada",
        "rotulo_entidade": "Time", "rotulo_valor": "Gols"}} if declarar else {}
    return {"projeto": {"analise": analise, "relatorios": {}},
            "silver": {"partidas": df}, "relatorios": {}}


def test_classificacao_forma_e_casa_fora():
    r = resultados(_ctx())
    cla = r["classificacao"].set_index("Time")
    # A: V V E V V D = 4V 1E 1D, 13 pontos
    assert cla.loc["A", "Vitórias"] == 4 and cla.loc["A", "Pontos"] == 13
    assert cla.loc["A", "Forma (últimos 5)"] == "VEVVD"
    assert cla.loc["A", "Aproveitamento"] == 13 / 18
    assert cla.loc["A", "Aproveitamento fora"] == 1.0  # venceu os 2 fora
    assert r["distribuicao"]["Confrontos"].sum() == 8
    assert r["placares"].iloc[0]["Placar"] in ("1 x 1", "2 x 0", "0 x 2", "2 x 2", "0 x 0")
    assert r["evolucao"] is not None and len(r["evolucao"]) == 2
    assert len(r["confronto_direto"]) >= 2


def test_sem_declaracao_nada_e_adivinhado():
    assert resultados(_ctx(declarar=False)) is None


def test_paineis_resultado_no_dashboard():
    from motor_lake.analise_descritiva import analisar
    ctx = _ctx()
    ctx.update({"resultado": {"tabelas": {}}, "qualidade": [],
                "dims": {}, "fatos": {}, "calendario": pd.DataFrame()})
    analise = analisar(ctx)
    paineis = montar_paineis(ctx, analise)["paineis"]
    ids = {p["id"] for p in paineis}
    assert {"resultado-ved", "resultado-forma", "resultado-casa-fora",
            "resultado-distribuicao"} <= ids
    for p in paineis:
        if p["id"].startswith("resultado"):
            assert p["pergunta"].endswith("?")
            assert p["categorias"] and all(p["categorias"])
