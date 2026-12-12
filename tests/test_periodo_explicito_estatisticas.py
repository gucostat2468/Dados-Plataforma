"""Regressão (cobrança do Gustavo): pergunta vaga sem período, ranking
repetido e estatística declarada (posse/escanteio/cartão) fora da análise."""
import numpy as np
import pandas as pd

from motor_lake.analise_descritiva import analisar, resultados
from motor_lake.dashboards import montar_paineis
from tests.test_dashboard_celular import _contexto_confronto


def _ctx_estatisticas():
    contexto = _contexto_confronto()
    df = contexto["silver"]["partidas"].copy()
    rng = np.random.default_rng(7)
    df["rodada"] = list(range(1, 31)) * (len(df) // 30)
    df["posse_mandante"] = rng.integers(35, 66, len(df)).astype(float)
    df["posse_visitante"] = 100 - df["posse_mandante"]
    df["escanteios_mandante"] = rng.integers(0, 12, len(df)).astype(float)
    df["escanteios_visitante"] = rng.integers(0, 12, len(df)).astype(float)
    df["amarelos_mandante"] = rng.integers(0, 6, len(df)).astype(float)
    df["amarelos_visitante"] = rng.integers(0, 6, len(df)).astype(float)
    df["vermelhos_mandante"] = rng.integers(0, 2, len(df)).astype(float)
    df["vermelhos_visitante"] = rng.integers(0, 2, len(df)).astype(float)
    df["chutes_mandante"] = rng.integers(3, 20, len(df)).astype(float)
    df["chutes_visitante"] = rng.integers(3, 20, len(df)).astype(float)
    # lacuna da fonte: uma temporada inteira sem estatística (NaN, não zero)
    df.loc[df["temporada"] == 2020,
           [c for c in df.columns if c.split("_")[0] in
            ("posse", "escanteios", "amarelos", "vermelhos", "chutes")]] = np.nan
    contexto["silver"]["partidas"] = df
    cfg = contexto["projeto"]["analise"]["resultado"]
    cfg["rodada"] = "rodada"
    cfg["estatisticas"] = [
        {"id": "posse", "rotulo": "Posse de bola",
         "coluna_a": "posse_mandante", "coluna_b": "posse_visitante",
         "visao": "dispersao_aproveitamento"},
        {"id": "escanteios", "rotulo": "Escanteios",
         "coluna_a": "escanteios_mandante", "coluna_b": "escanteios_visitante",
         "visao": "evolucao"},
        {"id": "amarelos", "rotulo": "Cartões amarelos",
         "coluna_a": "amarelos_mandante", "coluna_b": "amarelos_visitante",
         "visao": "empilhado", "par": "vermelhos"},
        {"id": "vermelhos", "rotulo": "Cartões vermelhos",
         "coluna_a": "vermelhos_mandante", "coluna_b": "vermelhos_visitante"},
        {"id": "chutes", "rotulo": "Chutes",
         "coluna_a": "chutes_mandante", "coluna_b": "chutes_visitante",
         "visao": "dispersao_conversao"},
    ]
    cfg["lacunas"] = [{"variavel": "Público", "onde_buscar": "súmulas da CBF"}]
    return contexto


def test_periodo_e_referencia_explicitos():
    r = resultados(_ctx_estatisticas())
    assert r["periodo_curto"] == "2020 a 2025"
    assert r["referencia"]  # data do último jogo da base
    assert "Último confronto na base" in r["classificacao"].columns


def test_estatisticas_declaradas_com_cobertura_sem_inventar_zero():
    r = resultados(_ctx_estatisticas())
    posse = r["estatisticas"]["posse"]
    assert 2020 not in posse["periodos_com_dado"]  # lacuna, não zero
    assert posse["confrontos_com_dado"] > 0
    assert set(r["recortes_tempo"]) == {"turno", "fase", "decada"}


def test_paineis_sem_pergunta_vaga_e_sem_ranking_generico():
    contexto = _ctx_estatisticas()
    resultado = montar_paineis(contexto, analisar(contexto))
    paineis = resultado["paineis"]
    ids = [p["id"] for p in paineis]
    # estatística declarada entra, cada uma uma vez
    for esperado in ("resultado-est-posse", "resultado-est-escanteios",
                     "resultado-est-amarelos", "resultado-est-chutes",
                     "resultado-recorte-turno", "resultado-recorte-fase"):
        assert esperado in ids, ids
    # ranking genérico repetido não entra no confronto pareado
    assert not any(i.startswith(("ranking-", "participacao-", "colunas-"))
                   for i in ids), ids
    forma = next(p for p in paineis if p["id"] == "resultado-forma")
    assert "mais recentes" in forma["pergunta"]
    assert "último jogo da base" in forma["pergunta"]
    assert "Último confronto na base" in forma["tabela"].columns
    # toda pergunta de resultado carrega período ou referência
    for p in paineis:
        if p["id"].startswith("resultado-"):
            assert any(t in p["pergunta"] for t in
                       ("2020", "2025", "último jogo da base",
                        "temporada a temporada", "por confronto")), p["pergunta"]
