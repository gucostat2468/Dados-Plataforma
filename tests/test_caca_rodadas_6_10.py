"""Regressões das rodadas 6–10 de caça a defeitos (ML, escala, dados sujos,
datas/números, texto/encoding). Cada teste nasceu de um defeito reproduzido."""
import numpy as np
import pandas as pd
import pytest

from motor_lake import machine_learning as ml
from motor_lake.machine_learning import SemML


def _serie_mensal(n=36, base=100.0):
    idx = pd.date_range("2020-01-01", periods=n, freq="MS")
    return pd.Series(base + np.arange(n, dtype=float), index=idx)


# ---------------------------------------------------------------- rodada 6
def test_rodada6_periodo_e_janelas_sem_traceback_cru():
    with pytest.raises(SemML):
        ml.backtest_serie(_serie_mensal(60), periodo=52)  # treino vazio na 1ª janela
    with pytest.raises(SemML):
        ml.backtest_serie(_serie_mensal(), janelas=40)
    with pytest.raises(SemML):
        ml.prever_serie(_serie_mensal(), horizonte=0)
    with pytest.raises(SemML):
        ml.backtest_serie(pd.concat([_serie_mensal(), _serie_mensal().iloc[[3]]]))


def test_rodada6_buraco_semanal_recolocado_na_grade():
    idx = pd.date_range("2024-01-01", periods=40, freq="W").delete([10, 11])
    serie = pd.Series(100 + np.arange(len(idx), dtype=float), index=idx)
    r = ml.prever_serie(serie, periodo=4, horizonte=2, frequencia="W")
    assert len(r["historico"]) == 40  # buraco interpolado, lag não desalinha


def test_rodada6_classificacao_dado_sujo_sem_traceback_cru():
    rng = np.random.default_rng(0)
    n = 300
    df = pd.DataFrame({"x": rng.normal(size=n), "cat": rng.choice(list("abc"), n)})
    df["alvo"] = np.where(df.x > 0, "sim", "nao")
    sujo = df.copy(); sujo.loc[:5, "x"] = np.inf
    assert ml.classificar(sujo, "alvo", ["x", "cat"])["melhor_modelo"]
    vazia = df.copy(); vazia["x"] = np.nan
    assert ml.classificar(vazia, "alvo", ["x", "cat"])["melhor_modelo"]
    with pytest.raises(SemML):
        ml.classificar(df, "alvo", [])
    with pytest.raises(SemML):
        ml.classificar(df, "alvo", ["x"], limiar=2.0)
    with pytest.raises(SemML):
        ml.classificar(df, "alvo", ["x"], custo_fp=-1)
    # alvo numérico 2/10: positiva é o 10 (ordenação numérica, não texto)
    num = df.copy(); num["alvo"] = np.where(df.x > 0, 10, 2)
    assert ml.classificar(num, "alvo", ["x"])["classe_positiva"] == "10"


def test_rodada6_classificacao_temporal_classe_tardia_e_nat():
    rng = np.random.default_rng(1)
    n = 300
    df = pd.DataFrame({"x": rng.normal(size=n),
                       "data": pd.date_range("2024-01-01", periods=n, freq="D")})
    df["alvo"] = ["nao"] * 240 + list(rng.choice(["sim", "nao"], 60))
    with pytest.raises(SemML):  # passado sem as duas classes: nada de IndexError
        ml.classificar(df, "alvo", ["x"], coluna_data="data")
    df["alvo"] = np.where(df.x > 0, "sim", "nao")
    df.loc[200:, "data"] = pd.NaT  # sem data não vira "futuro" inventado
    assert ml.classificar(df, "alvo", ["x"], coluna_data="data")["melhor_modelo"]


def test_rodada6_segmentacao_constante_e_parametros():
    cli = pd.DataFrame({"cliente": np.repeat(range(50), 4),
                        "data": pd.date_range("2024-01-01", periods=200, freq="D"),
                        "valor": np.linspace(10, 100, 200)})
    constante = cli.copy(); constante["valor"] = 100.0
    constante["data"] = pd.Timestamp("2024-06-01")
    with pytest.raises(SemML):
        ml.segmentar(constante, "cliente", "data", "valor")
    with pytest.raises(SemML):
        ml.segmentar(cli, "cliente", "data", "valor", grupos=1)
    with pytest.raises(SemML):
        ml.segmentar(cli, "cliente", "data", "valor", referencia="2020-01-01")
    inf = cli.copy(); inf.loc[0, "valor"] = np.inf
    with pytest.raises(SemML):
        ml.segmentar(inf, "cliente", "data", "valor")


def test_rodada6_anomalia_texto_monitoramento():
    idx = pd.date_range("2020-01-01", periods=36, freq="MS")
    with pytest.raises(SemML):
        ml.anomalias(pd.Series([10.0] * 35 + [np.inf], index=idx))
    spike = ml.anomalias(pd.Series([10.0] * 35 + [1000.0], index=idx))
    assert spike["itens"] and spike["itens"][0]["z"] < 100_000  # z saneado
    # termo vazio não casa com tudo; "bom" não casa em "bombom"; negação inverte
    r = ml.analisar_texto(["comi um bombom", "não gostei nada", "produto bom"],
                          {"positivo": ["bom", "gostei", ""], "temas": {"t": [""]}})
    assert r["sentimento"] == {"neutro": 1, "negativo": 1, "positivo": 1}
    assert r["temas"] == {}
    # MAE de referência zero é referência válida (modelo perfeito no backtest)
    assert ml.monitorar([100] * 10, [200] * 10, mae_referencia=0)["degradou"] is True
    assert ml.metricas_regressao([1, 2], [np.inf, 2])["smape"] <= 2.0


# ---------------------------------------------------------------- rodada 7
def test_rodada7_leitor_sem_dict_por_linha_e_linhas_preguicosas(tmp_path):
    from ingestao.leitor import ler_planilha
    arquivo = tmp_path / "v.csv"
    arquivo.write_text("id;nome\n1;Ana\n2;Beto\n", encoding="utf-8")
    lida = ler_planilha(arquivo)
    assert lida._linhas is None  # nada de dict por linha até alguém pedir
    assert [l["dados"]["nome"] for l in lida.linhas] == ["Ana", "Beto"]
    assert lida.linhas[0]["linha_origem"] == 2


def test_rodada7_tratar_sem_chave_e_via_rapida_equivalente():
    from motor_lake.motor import tratar_tabela
    bruto = pd.DataFrame({
        "nome": [" Ana  Maria ", "ana maria", None, "BETO", "beto"],
        "valor": ["1.500,00", "2,5", "lixo", None, "10"],
        "_arquivo": "x.csv", "_linha": range(2, 7), "_ordem": 0,
        "_ausentes": ""})
    cfg = {"colunas": {"nome": {"tipo": "texto", "padronizar": True},
                       "valor": {"tipo": "numero"}}}  # sem chave declarada
    silver, quarentena, duplicadas, resumo, *_ = tratar_tabela(bruto, cfg)
    assert resumo == {"linhas_bronze": 5, "duplicadas": 0,
                      "quarentena": 1, "linhas_silver": 4,
                      "conflitos_grao": 0, "alertas_escala": []}
    assert silver["valor"].tolist()[:2] == [1500.0, 2.5]


def test_rodada7_hash_em_blocos_mesmo_resultado_e_regras_vetorizadas():
    import hashlib
    from motor_lake.qualidade import avaliar_regras, hash_tabela, perfilar_tabelas
    df = pd.DataFrame({"valor": [10.0, 999.0, None, -5.0],
                       "uf": ["SP", "XX", "RJ", ""],
                       "_arquivo": "v.csv", "_linha": [2, 3, 4, 5]})
    esperado = hashlib.sha256(df.to_csv(index=False).encode()).hexdigest()[:16]
    assert hash_tabela(df) == esperado
    violacoes = avaliar_regras({"v": df}, [
        {"id": "f", "tabela": "v", "tipo": "faixa", "coluna": "valor",
         "minimo": 0, "maximo": 500},
        {"id": "d", "tabela": "v", "tipo": "dominio", "coluna": "uf",
         "valores": ["SP", "RJ"]},
        {"id": "o", "tabela": "v", "tipo": "obrigatoriedade", "coluna": "uf"},
    ], chaves={"v": ["uf"]})
    por_regra = {}
    for v in violacoes:
        por_regra.setdefault(v["regra_id"], []).append(v["linha"])
    assert por_regra == {"f": [3, 5], "d": [3], "o": [5]}
    assert violacoes[0]["chave"] == "uf=XX"
    perfil, _ = perfilar_tabelas({"v": df.drop(columns=["_arquivo", "_linha"])})
    assert {p["coluna"]: p["nulos"] for p in perfil} == {"valor": 1, "uf": 1}


# ---------------------------------------------------------------- rodada 8
def test_rodada8_csv_campo_extra_e_linha_fisica(tmp_path):
    from ingestao.leitor import ArquivoIlegivel, ler_planilha
    irregular = tmp_path / "i.csv"
    irregular.write_text("id;valor\n1;10;extra\n2;20\n", encoding="utf-8")
    with pytest.raises(ArquivoIlegivel, match="linha 2 tem 3 campos"):
        ler_planilha(irregular)  # antes o pandas deslocava as colunas calado
    quebras = tmp_path / "q.csv"
    quebras.write_text('id;obs\n1;"a\nb"\n\n2;c\n', encoding="utf-8")
    linhas = ler_planilha(quebras).linhas
    assert [(l["linha_origem"], l["dados"]["id"]) for l in linhas] == [(2, "1"), (5, "2")]
    nd = tmp_path / "n.jsonl"
    nd.write_text('{"id": 1}\n\n{"id": 2}\n', encoding="utf-8")
    assert [l["linha_origem"] for l in ler_planilha(nd).linhas] == [1, 3]


def test_rodada8_excel_aba_e_conversores_sujos(tmp_path):
    from openpyxl import Workbook
    from ingestao.leitor import ArquivoIlegivel, ler_planilha
    from motor_lake.limpeza import CONVERSORES
    wb = Workbook(); ws = wb.active; ws.title = "Dados"
    ws.append(["id"]); ws.append([1])
    oculta = wb.create_sheet("Oculta"); oculta.sheet_state = "hidden"
    oculta.append(["x"]); oculta.append([9])
    arquivo = tmp_path / "p.xlsx"; wb.save(arquivo)
    assert ler_planilha(arquivo, aba="Oculta").metadados["aba_oculta"] == "Oculta"
    with pytest.raises(ArquivoIlegivel, match="aba 'Nada' não existe"):
        ler_planilha(arquivo, aba="Nada")
    assert CONVERSORES["booleano"](1.0) == (True, True)
    assert CONVERSORES["booleano"](0.0) == (False, True)
    assert CONVERSORES["email"]("a@c..com") == (None, False)
    assert CONVERSORES["texto"]({"b": 1, "a": 2})[0] == '{"a": 2, "b": 1}'
    assert CONVERSORES["numero"]("(R$ 1.234,56)") == (-1234.56, True)


# ---------------------------------------------------------------- rodada 9
def test_rodada9_datas_sem_troca_silenciosa_e_sem_hora_residual():
    from motor_lake.limpeza import CONVERSORES
    d = CONVERSORES["data"]
    assert str(d("2024.02.01")[0].date()) == "2024-02-01"  # não 2 de janeiro
    assert str(d("15/06/2024 23:30")[0]) == "2024-06-15 00:00:00"
    assert str(d("1704067200000000")[0].date()) == "2024-01-01"  # microssegundos
    assert str(d("20240115")[0].date()) == "2024-01-15"
    assert d("20241301") == (None, False)
    assert str(d("15 de janeiro de 2024")[0].date()) == "2024-01-15"
    assert d("29 de fevereiro de 2023") == (None, False)
    assert d("29/02/2024")[1] and not d("29/02/2023")[1]


def test_rodada9_inteiro_overflow_e_calendario_com_fuso():
    from motor_lake.limpeza import CONVERSORES
    from motor_lake.motor import construir_calendario
    assert CONVERSORES["inteiro"]("9223372036854775807") == (9223372036854775807, True)
    assert CONVERSORES["inteiro"]("9223372036854775808") == (None, False)
    datas = pd.Series(pd.to_datetime(
        ["2024-12-31 23:30", "2025-01-01 01:00"]).tz_localize("America/Sao_Paulo"))
    cal, _ = construir_calendario(datas, None)
    assert len(cal) == 731 and str(cal["data"].max().date()) == "2025-12-31"


# ---------------------------------------------------------------- rodada 10
def test_rodada10_encoding_e_texto(tmp_path):
    import unicodedata
    from ingestao.leitor import ler_planilha
    from motor_lake.limpeza import CONVERSORES, chave_texto, de_para_por_frequencia
    sem_bom = tmp_path / "u.csv"
    sem_bom.write_bytes("id;nome\n1;José\n".encode("utf-16-le"))
    assert ler_planilha(sem_bom).linhas[0]["dados"] == {"id": "1", "nome": "José"}
    # mojibake frequente não vira grafia oficial; NFC/NFD unificam
    mapa = de_para_por_frequencia(pd.Series(
        ["SÃ£o Paulo", "SÃ£o Paulo", "São Paulo",
         unicodedata.normalize("NFD", "São Paulo")]))
    assert set(mapa.values()) == {"São Paulo"}
    assert chave_texto("Аna") == chave_texto("Ana")  # А cirílico
    assert CONVERSORES["texto"]("Ana\u200bMaria")[0] == "AnaMaria"
    assert CONVERSORES["texto"]("\ufeffAna")[0] == "Ana"


def test_rodada10_excel_celula_gigante_corte_visivel(tmp_path):
    from openpyxl import load_workbook
    from motor_lake.motor import escrever_excel
    destino = tmp_path / "g.xlsx"
    escrever_excel({"dados": pd.DataFrame({"nome": ["x" * 50_000]})}, destino)
    valor = load_workbook(destino).active["A2"].value
    assert valor.endswith("…[cortado no Excel]") and len(valor) <= 32_767
