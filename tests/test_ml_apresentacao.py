"""Apresentação humanizada do ML: atual ao lado do preditivo, leitura leiga
e parte descritiva — sem mudar nenhum número do protocolo."""
import numpy as np
import pandas as pd

from motor_lake import machine_learning as ml
from motor_lake import ml_apresentacao as ap
from tests.test_machine_learning import _df_classificacao, serie_sazonal


def test_tabela_atual_x_previsao_lado_a_lado():
    serie = ml.prever_serie(serie_sazonal(), horizonte=3)
    tabela = ap.tabela_atual_x_previsao(serie, ultimos=4)
    assert list(tabela["Situação"]) == ["Aconteceu"] * 4 + ["Previsão"] * 3
    ultimo_real = tabela.iloc[3]
    primeira_prev = tabela.iloc[4]
    assert ultimo_real["Aconteceu (real)"] == serie["historico"].iloc[-1]
    assert pd.isna(ultimo_real["Previsão"])
    assert primeira_prev["Previsão"] == serie["previsoes"][0]["previsao"]
    assert pd.isna(primeira_prev["Aconteceu (real)"])
    # a ponte: diferença da 1ª previsão é contra o último que aconteceu
    assert primeira_prev["Diferença p/ período anterior"] == \
        primeira_prev["Previsão"] - ultimo_real["Aconteceu (real)"]
    assert (tabela["Faixa provável (de)"].dropna()
            <= tabela["Faixa provável (até)"].dropna()).all()


def test_tabela_backtest_aconteceu_x_previu_sem_mudar_numeros():
    bt = ml.backtest_serie(serie_sazonal())
    tabela = ap.tabela_backtest_lado_a_lado(bt)
    escolhido = bt["resultados"][bt["escolhido"]]
    assert len(tabela) == bt["janelas"]
    assert tabela["Aconteceu (real)"].tolist() == escolhido["reais"]
    assert tabela["O modelo previu"].tolist() == escolhido["previstos"]
    assert np.allclose(tabela["Diferença do modelo"],
                       tabela["O modelo previu"] - tabela["Aconteceu (real)"])
    assert tabela["Como foi"].str.contains("perto|razoável|longe").all()


def test_narrativa_serie_explica_sem_jargao_na_primeira_tela():
    serie = ml.prever_serie(serie_sazonal(), horizonte=3)
    capitulos = ap.narrativa_ml({"serie": serie}, moeda=True,
                                rotulo_valor="faturamento")
    assert len(capitulos) == 1
    texto = " ".join(capitulos[0]["paragrafos"] + [capitulos[0]["significa"]])
    assert "último resultado que já aconteceu" in texto
    assert "errou em média R$" in texto
    assert "conta simples" in texto
    assert "faixa provável" in texto
    assert "MAE" not in texto and "backtest" not in texto.lower()


def test_narrativa_classificacao_traduz_metricas():
    df = _df_classificacao()
    clf = ml.classificar(df, "cancelou",
                         ["recencia_dias", "compras", "ticket", "canal"],
                         coluna_data="data", custo_fn=5)
    clf = {**clf, "alvo": "cancelou"}
    capitulos = ap.narrativa_ml({"classificacao": clf})
    texto = " ".join(capitulos[0]["paragrafos"])
    assert "acertou" in texto and "de cada 100 casos reais" in texto
    assert "AUC" in texto  # termo técnico explicado, não escondido


def test_leitura_grafico_marca_corte_real_previsao():
    serie = ml.prever_serie(serie_sazonal(), horizonte=3)
    leitura = ap.leitura_grafico_serie(serie, moeda=True)
    assert "já aconteceu" in leitura
    assert "previsão tracejada" in leitura
    assert "faixa provável" in leitura


def test_relatorio_aba12_atual_ao_lado_do_preditivo_e_descritiva(tmp_path):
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
    aba = wb["12. Inteligência Preditiva"]
    texto = "\n".join(str(c.value) for linha in aba.iter_rows()
                      for c in linha if c.value)
    for esperado in ("ATUAL AO LADO DO PREDITIVO", "ACONTECEU (resultado real)",
                     "PREVISÃO (ainda não aconteceu)", "ÚLTIMO QUE ACONTECEU",
                     "PRÓXIMA PREVISÃO", "FAIXA PROVÁVEL",
                     "O que este gráfico está dizendo",
                     "PARTE DESCRITIVA", "Aconteceu (real)", "O modelo previu",
                     "O chute simples previu", "Erro médio por período",
                     "PANORAMA DOS MODELOS", "CARTÃO DE IDENTIDADE"):
        assert esperado in texto, esperado
    assert len(aba._charts) >= 1
    # a parte descritiva também entra na aba 7, sem duplicar a aba 12 inteira
    descritiva = "\n".join(str(c.value)
                           for linha in wb["7. Análise Descritiva"].iter_rows()
                           for c in linha if c.value)
    assert "E O FUTURO?" in descritiva
    assert "último resultado que já aconteceu" in descritiva
    decisao = "\n".join(str(c.value)
                        for linha in wb["9. Tomada de Decisão"].iter_rows()
                        for c in linha if c.value)
    assert "COMO USAR A PREVISÃO NESTA DECISÃO" in decisao


def test_traducoes_metricas_com_referencia():
    # o exemplo concreto do Gustavo: admitidos, erro 3,24 contra 6,67
    frase = ap.traducao_erro_medio(3.24, 6.67, unidade="pessoas por mês")
    assert "pouco mais de 3 pessoas por mês" in frase
    assert "quase 7" in frase and "menos da metade" in frase
    auc = ap.traducao_auc(0.735, "desligado", "não desligado")
    assert "74 de cada 100 vezes" in auc and "chutar acertaria 50" in auc
    assert "AUC 0,735" in auc
    assert "chute" in ap.traducao_auc(0.5, "a", "b")
    assert "erro pequeno" in ap.traducao_erro_percentual(0.03)
    assert "susto isolado" in ap.traducao_rmse(120, 100)
    assert "erros raros e muito grandes" in ap.traducao_rmse(300, 100)
    assert "acerta 80%" in ap.traducao_precisao_revocacao(0.8, 0.6, "sim")
    assert "equilíbrio bom" in ap.traducao_f1(0.74)
    assert "bem calibrada" in ap.traducao_calibracao(
        [{"prometido": 0.8, "real": 0.78, "n": 50}])
    assert "faixa honesta" in ap.traducao_cobertura(0.82)
    assert "faixa otimista" in ap.traducao_cobertura(0.55)
    assert "grupos bem separados" in ap.traducao_silhueta(0.55, 0.74)
    assert "retreino" in ap.traducao_drift(0.30, True)
    assert "estável" in ap.traducao_drift(0.05)
