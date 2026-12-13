"""Regressões ML/performance (rodada 10/10)."""
import numpy as np
import pandas as pd
import pytest


def _serie(valores):
    return pd.Series(valores, index=pd.date_range("2022-01-01", periods=len(valores), freq="MS"), dtype=float)


def test_serie_buraco_nao_inventa_real():
    from motor_lake.machine_learning import backtest_serie
    valores = list(100 + np.arange(48, dtype=float))
    valores[40] = np.nan
    bt = backtest_serie(_serie(valores))
    for v in bt["resultados"].values():
        assert all(np.isfinite(v["reais"]))
        assert 140.0 not in v["reais"]


def test_ruido_puro_taxa_aprovacao_baixa():
    from motor_lake.machine_learning import backtest_serie
    aprovados = 0
    for seed in range(6):
        rng = np.random.default_rng(seed)
        bt = backtest_serie(_serie(rng.normal(100, 10, 48)))
        aprovados += bool(bt["aprovado"])
    assert aprovados <= 1


def test_classificacao_vazamento_barrado():
    from motor_lake.machine_learning import SemML, classificar
    rng = np.random.default_rng(0)
    n = 400
    alvo = rng.integers(0, 2, n)
    df = pd.DataFrame({"idade": rng.normal(40, 10, n),
                       "dias_ate_cancelamento": np.where(alvo == 1, rng.normal(10, 1, n), 999),
                       "cancelou": np.where(alvo == 1, "sim", "nao")})
    with pytest.raises(SemML, match="vazamento"):
        classificar(df, "cancelou", ["idade", "dias_ate_cancelamento"], features_confirmadas=False)


def test_mape_zeros_declarado():
    from motor_lake.machine_learning import metricas_regressao
    m = metricas_regressao([0, 0, 100], [50, 50, 100])
    assert m["fracao_zeros"] == pytest.approx(2 / 3)
    assert m["smape"] > 1


def test_monitorar_psi_referencia():
    from motor_lake.machine_learning import monitorar
    rng = np.random.default_rng(1)
    referencia = rng.normal(100, 10, 500)
    atual = rng.normal(150, 10, 200)
    mon = monitorar(atual, atual, referencia_distribuicao=referencia)
    assert mon["psi"] > 0.25 and mon["retreinar"]


def test_texto_rapido_e_correto():
    from motor_lake.machine_learning import analisar_texto
    textos = ["produto bom e entrega rapida"] * 2000
    r = analisar_texto(textos, {"positivo": ["bom", "rapida"], "negativo": ["ruim"],
                                "temas": {"entrega": ["entrega"]}})
    assert r["sentimento"]["positivo"] == 2000
    assert r["temas"]["entrega"] == 2000
