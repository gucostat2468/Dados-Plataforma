"""Machine Learning validado: baseline, backtest temporal, anti-vazamento,
faixa calibrada, classificação, segmentação, anomalias, texto e monitoramento."""
import numpy as np
import pandas as pd
import pytest

from motor_lake import machine_learning as ml


def serie_sazonal(n=72, seed=7):
    rng = np.random.default_rng(seed)
    datas = pd.date_range("2021-01-01", periods=n, freq="MS")
    saz = np.array([0.85, 0.80, 0.95, 1.0, 1.05, 1.10,
                    1.05, 1.0, 0.98, 1.10, 1.45, 1.30])
    valores = [1000 * (1 + 0.015 * i) * saz[d.month - 1] + rng.normal(0, 25)
               for i, d in enumerate(datas)]
    return pd.Series(valores, index=datas)


def test_backtest_todos_modelos_e_aprova_quem_bate_baseline():
    bt = ml.backtest_serie(serie_sazonal())
    nomes = set(bt["resultados"])
    assert any("Baseline" in n for n in nomes)
    assert "Gradient Boosting" in nomes and "Rede neural (MLP)" in nomes
    assert bt["aprovado"] is True
    assert bt["resultados"][bt["escolhido"]]["mae"] < \
        bt["resultados"][bt["melhor_baseline"]]["mae"] * 0.95
    assert bt["vitorias_janelas"] > bt["janelas"] / 2
    for v in bt["resultados"].values():
        assert {"mae", "rmse", "mape", "smape", "vies"} <= set(v)


def test_ruido_puro_nao_bate_baseline_e_nao_e_publicado():
    rng = np.random.default_rng(11)
    datas = pd.date_range("2021-01-01", periods=72, freq="MS")
    bt = ml.backtest_serie(pd.Series(rng.normal(100, 30, 72), index=datas))
    assert bt["aprovado"] is False
    assert bt["escolhido"].startswith("Baseline")


def test_anti_vazamento_features_nao_usam_futuro():
    serie = serie_sazonal(36)
    valores = serie.to_numpy()
    X1, _, idx = ml._features_serie(valores, serie.index, 12)
    alterado = valores.copy()
    alterado[30:] = 999999.0  # futuro adulterado não pode mudar o passado
    X2, _, _ = ml._features_serie(alterado, serie.index, 12)
    linhas_passado = [k for k, i in enumerate(idx) if i <= 30]
    pd.testing.assert_frame_equal(X1.iloc[linhas_passado], X2.iloc[linhas_passado])


def test_previsao_com_faixa_e_cobertura_medida():
    r = ml.prever_serie(serie_sazonal(), horizonte=6)
    assert len(r["previsoes"]) == 6
    for p in r["previsoes"]:
        assert p["min95"] <= p["min80"] <= p["previsao"] <= p["max80"] <= p["max95"]
    faixa = r["backtest"]["faixa"]
    assert 0 <= faixa["cobertura80"] <= 1 and 0 <= faixa["cobertura95"] <= 1
    assert faixa["q95"] >= faixa["q80"] > 0


def test_serie_curta_recusa_sem_inventar():
    with pytest.raises(ml.SemML):
        ml.backtest_serie(serie_sazonal(12))


def test_reprodutibilidade_mesma_semente_mesmo_resultado():
    a = ml.backtest_serie(serie_sazonal())
    b = ml.backtest_serie(serie_sazonal())
    assert a["escolhido"] == b["escolhido"]
    assert a["resultados"][a["escolhido"]]["mae"] == \
        pytest.approx(b["resultados"][b["escolhido"]]["mae"])


def _df_classificacao(n=600, seed=3):
    rng = np.random.default_rng(seed)
    recencia = rng.gamma(2, 30, n)
    compras = rng.poisson(4, n)
    ticket = rng.normal(200, 60, n)
    prob = 1 / (1 + np.exp(-(recencia / 40 - compras / 3)))
    churn = (rng.random(n) < prob).astype(int)
    return pd.DataFrame({
        "data": pd.date_range("2024-01-01", periods=n, freq="D"),
        "recencia_dias": recencia, "compras": compras, "ticket": ticket,
        "canal": rng.choice(["loja", "site"], n),
        "cancelou": np.where(churn, "sim", "nao")})


def test_classificacao_temporal_metricas_e_calibracao():
    df = _df_classificacao()
    r = ml.classificar(df, "cancelou",
                       ["recencia_dias", "compras", "ticket", "canal"],
                       coluna_data="data", custo_fn=5)
    assert "temporal" in r["como_testou"]
    assert r["aprovado"] is True
    m = r["resultados"][r["melhor_modelo"]]
    assert m["auc"] > 0.65 and set(m["matriz"]) == {"vp", "fp", "fn", "vn"}
    assert 0.1 <= r["limiar_sugerido"] <= 0.9
    assert r["calibracao"], "calibração prometido x real precisa existir"


def test_classificacao_sem_sinal_nao_aprova():
    rng = np.random.default_rng(5)
    df = pd.DataFrame({"x": rng.normal(size=400), "z": rng.normal(size=400),
                       "alvo": rng.choice(["a", "b"], 400)})
    r = ml.classificar(df, "alvo", ["x", "z"])
    assert r["aprovado"] is False


def test_segmentacao_rfm_estavel():
    rng = np.random.default_rng(9)
    linhas = []
    for cliente in range(300):
        perfil = cliente % 3
        for _ in range(rng.integers(1, 4 + perfil * 6)):
            linhas.append({"cliente": cliente,
                           "data": pd.Timestamp("2026-01-01") -
                           pd.Timedelta(days=int(rng.integers(0, 300 - perfil * 80))),
                           "valor": float(rng.normal(100 + perfil * 150, 30))})
    r = ml.segmentar(pd.DataFrame(linhas), "cliente", "data", "valor", grupos=3)
    assert r["resumo"]["clientes"].sum() == 300
    assert -1 <= r["silhueta"] <= 1
    assert r["estabilidade_ari"] > 0.3
    assert r["resumo"]["participacao"].sum() == pytest.approx(1.0)


def test_anomalia_evento_conhecido_nao_e_anomalia():
    serie = serie_sazonal(48)
    serie.iloc[-1] = serie.iloc[-1] * 3  # pico no último mês
    sem_evento = ml.anomalias(serie)
    com_evento = ml.anomalias(serie, eventos=[serie.index[-1]])
    assert any(i["data"] == serie.index[-1] for i in sem_evento["itens"])
    assert not any(i["data"] == serie.index[-1] for i in com_evento["itens"])
    assert 0 <= com_evento["taxa_alerta"] <= 1


def test_texto_nps_dicionario_com_acuracia():
    textos = ["ótimo atendimento, entrega rápida", "péssimo, atraso na entrega",
              "produto bom", "horrível, nunca mais", "ok, sem opinião"]
    rotulos = ["positivo", "negativo", "positivo", "negativo", "neutro"]
    r = ml.analisar_texto(textos, {
        "positivo": ["ótimo", "bom", "rápida"], "negativo": ["péssimo", "horrível", "atraso"],
        "temas": {"entrega": ["entrega", "atraso"]}}, rotulos=rotulos)
    assert r["acuracia_rotulada"] == 1.0
    assert r["temas"]["entrega"] == 2


def test_monitoramento_detecta_degradacao_e_drift():
    rng = np.random.default_rng(2)
    realizado = rng.normal(100, 10, 100)
    bom = ml.monitorar(realizado + rng.normal(0, 3, 100), realizado, mae_referencia=5)
    ruim = ml.monitorar(realizado + 80, realizado, mae_referencia=5)
    assert bom["retreinar"] is False
    assert ruim["retreinar"] is True and ruim["degradou"] is True


def test_executar_orquestra_blocos_e_cartao():
    serie = serie_sazonal()
    fato = pd.DataFrame({"data": serie.index, "valor": serie.values})
    contexto = {"projeto": {"ml": {"serie": {"tabela": "fato", "data": "data",
                                             "valor": "valor", "horizonte": 3}}},
                "fatos": {"fato": fato}, "silver": {}}
    r = ml.executar(contexto)
    assert r["serie"]["backtest"]["aprovado"] is True
    assert r["cartoes"] and "Não serve para" in r["cartoes"][0]
    assert r["resumo_executivo"]


def test_metricas_regressao_conhecidas():
    m = ml.metricas_regressao([100, 200], [110, 190])
    assert m["mae"] == 10 and m["vies"] == 0
    assert m["smape"] == pytest.approx((20 / 210 + 20 / 390) / 2)


def test_relatorio_completo_aba12_com_backtest_e_cartao(tmp_path):
    from openpyxl import load_workbook

    from motor_lake.relatorio_completo import escrever_relatorio_completo
    from tests.test_analise_descritiva import _contexto_ecommerce

    serie = serie_sazonal()
    contexto = _contexto_ecommerce()
    contexto["fatos"] = {"fato": pd.DataFrame(
        {"data": serie.index, "valor": serie.values})}
    contexto["projeto"]["ml"] = {"serie": {"tabela": "fato", "data": "data",
                                           "valor": "valor", "horizonte": 3}}
    caminho = tmp_path / "completo.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    wb = load_workbook(caminho)
    assert "12. Inteligência Preditiva" in wb.sheetnames
    texto = "\n".join(str(c.value) for linha in wb["12. Inteligência Preditiva"].iter_rows()
                      for c in linha if c.value)
    assert "TODOS OS MODELOS TESTADOS" in texto
    assert "Conta simples" in texto and "CARTÃO DE IDENTIDADE" in texto
    assert "faixa provável" in texto.lower()
    executiva = "\n".join(str(c.value) for linha in wb["1. Visão Executiva"].iter_rows()
                          for c in linha if c.value)
    assert "Previsão validada" in executiva


def test_registro_modelos_acumula_panorama_e_cartoes_md(tmp_path):
    import json

    from motor_lake import registro_modelos as reg

    serie = serie_sazonal()
    contexto = {"nome": "loja_teste",
                "projeto": {"ml": {"serie": {"tabela": "fato", "data": "data",
                                             "valor": "valor"}}},
                "fatos": {"fato": pd.DataFrame({"data": serie.index,
                                                "valor": serie.values})},
                "silver": {}}
    secoes = ml.executar(contexto)
    caminho = tmp_path / "5_controle" / reg.NOME_ARQUIVO
    registros = reg.montar_experimentos(secoes, contexto)
    assert len(registros) >= 8  # todos os modelos testados, não só o vencedor
    reg.gravar_registro(caminho, registros)
    reg.gravar_registro(caminho, registros)  # reexecução idêntica: não duplica
    historico = reg.ler_registro(caminho)
    assert len(historico) == len(registros)
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        registro = json.loads(linha)
        assert registro["seed"] == ml.SEED and registro["hash_configuracao"]
        assert "decisao" in registro and "metricas" in registro
    panorama = reg.panorama(historico, "loja_teste")
    assert (panorama["Status"].str.contains("aprovado")).any()
    assert (panorama["Status"].str.contains("barrado")).any()
    assert (panorama["Execuções registradas"] == 1).all()  # dedup
    escritos = reg.escrever_cartoes_md(caminho, registros)
    nomes = [p.name for p in escritos]
    assert "panorama_modelos.md" in nomes
    cartao = next(p for p in escritos if p.name != "panorama_modelos.md")
    texto = cartao.read_text(encoding="utf-8")
    assert "Cartão do modelo" in texto and "Não serve para" in texto


def test_monitoramento_entra_no_registro_e_muda_status(tmp_path):
    from motor_lake import registro_modelos as reg

    rng = np.random.default_rng(4)
    realizado = rng.normal(100, 10, 50)
    contexto = {"nome": "loja_teste", "projeto": {"ml": {}},
                "fatos": {"prev": pd.DataFrame(
                    {"previsto": realizado + 90, "realizado": realizado})},
                "silver": {}}
    contexto["projeto"]["ml"] = {"monitoramento": {
        "tabela": "prev", "previsto": "previsto", "realizado": "realizado",
        "mae_referencia": 5}}
    secoes = ml.executar(contexto)
    registros = reg.montar_experimentos(secoes, contexto)
    assert registros[0]["tipo_registro"] == "monitoramento"
    assert registros[0]["decisao"] == "degradado_retreinar"
