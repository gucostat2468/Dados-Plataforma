"""Varredura de todas as funções (2026-12-13): regressões dos defeitos
achados testando caminho feliz, borda, entrada inválida e dado sujo."""
import pandas as pd
import pytest


def test_apagar_pasta_nao_apaga_atual_nem_raiz(tmp_path, monkeypatch):
    from motor_lake.motor import apagar_pasta
    monkeypatch.chdir(tmp_path)
    (tmp_path / "importante.txt").write_text("não apaga")
    assert apagar_pasta("") is False
    assert apagar_pasta(".") is False
    assert apagar_pasta("/") is False
    assert (tmp_path / "importante.txt").exists()
    alvo = tmp_path / "descartavel"
    alvo.mkdir()
    assert apagar_pasta(alvo) is True and not alvo.exists()


def test_ml_leitura_erro_zero_contra_zero_e_fmt_infinito():
    from motor_lake.ml_apresentacao import fmt_pct, fmt_periodo, fmt_valor, leitura_erro
    assert "perto" in leitura_erro(0, 0)
    assert fmt_pct(float("inf")) == "—"
    assert fmt_valor(float("inf")) == "—"
    assert fmt_periodo(None) == "—"


def test_fmt_descritiva_infinito():
    from motor_lake.analise_descritiva import fmt_pct, fmt_valor
    assert fmt_pct(float("inf")) == "—"
    assert fmt_valor(float("-inf")) == "—"


def test_rotulo_dias_vazio_e_invalido():
    from motor_lake.semana_trabalho import rotulo_dias
    assert rotulo_dias([]) == ""
    assert rotulo_dias([8, 1]) == "segunda"


def test_nome_da_aba_invalida():
    from motor_lake.excel_saida import nome_da_aba
    assert nome_da_aba("", {}, set()) == "Relatório"
    assert nome_da_aba("x", {"aba": 123}, set()) == "X"
    assert nome_da_aba("x", {"aba": "   "}, set()) == "X"
    assert nome_da_aba("x", {"aba": "'Vendas'"}, set()) == "X"
    assert nome_da_aba("x", {"aba": "History"}, set()) == "X"


def test_periodo_invalido_nao_vira_dezembro():
    from motor_lake.dashboards import _rotulo_periodo
    from motor_lake.narrativa_decisao import _periodo_legivel
    assert _rotulo_periodo("2026-00") == "2026-00"
    assert _rotulo_periodo("2026-13") == "2026-13"
    assert _periodo_legivel("2026-00") == "2026-00"
    assert _periodo_legivel("2026-13") == "2026-13"


def test_yoy_com_buraco_compara_mes_certo():
    from motor_lake.narrativa_decisao import _yoy_ano_mes
    idx = [f"2024-{m:02d}" for m in range(1, 13)] + \
          [f"2025-{m:02d}" for m in range(1, 13)]
    valores = [100.0] * 12 + [110.0] * 12
    serie = pd.Series(valores, index=idx)
    serie.loc["2025-02"] = float("nan")  # buraco deslocava o iloc[-13]
    serie.loc["2025-12"] = 150.0
    serie.loc["2024-12"] = 90.0
    assert _yoy_ano_mes(serie) == pytest.approx(150 / 90 - 1)


def test_score_qualidade_sem_nan():
    from motor_lake.analise_descritiva import score_qualidade
    ctx = {"projeto": {"analise": {"qualidade": {"pesos": {"Cobertura": -5}}}},
           "resultado": {"tabelas": {"t": {"linhas_bronze": 10, "linhas_silver": 9}},
                         "validacoes": []},
           "qualidade": [{"preenchido_pct": float("nan")},
                         {"preenchido_pct": 80.0}]}
    s = score_qualidade(ctx)
    assert s["nota"] == s["nota"]  # não é NaN
    assert 0 <= s["nota"] <= 100


def test_ranking_total_infinito_e_categoria_duplicada():
    from motor_lake.analise_descritiva import rankings
    df = pd.DataFrame({"regiao": ["Sul", " Sul ", None, "Norte"],
                       "valor": [50.0, 25.0, 15.0, 10.0]})
    ctx = {"projeto": {"relatorios": {"r": {"agrupar_por": ["regiao"],
                                            "medidas": {"valor": {"soma": True}}}}},
           "relatorios": {"r": (df, {"valor": "decimal"})}}
    saida = rankings(ctx)
    assert saida
    tabela = saida[0]["tabela"]
    rotulos = tabela.iloc[:, 0].tolist()
    assert rotulos.count("Sul") == 1
    assert saida[0]["total"] == pytest.approx(100.0)


def test_roteiro_sem_segmentacao_pessoal():
    from motor_lake.cobertura_perspectivas import roteiro_power_bi
    dims = {"dim_cliente": pd.DataFrame(
        columns=["sk_cliente", "nome", "cpf", "email", "regiao"])}
    texto = str(roteiro_power_bi({"medidas": []}, {}, dims))
    assert "cpf" not in texto and "email" not in texto
    assert "regiao" in texto


def test_dax_literal_invalido():
    from motor_lake.dicionario_dax import _literal_numero_dax
    assert _literal_numero_dax(float("nan")) == "0"
    assert _literal_numero_dax(float("inf")) == "0"
    assert _literal_numero_dax(None) == "0"
    assert _literal_numero_dax(1.5) == "1.5"


def test_incremental_janela_invalida():
    from motor_lake.incremental_refresh import dias_da_janela
    assert dias_da_janela({"quantidade": float("nan"), "unidade": "anos"}) is None
    assert dias_da_janela({"quantidade": -5, "unidade": "anos"}) is None
    assert dias_da_janela({"quantidade": 2, "unidade": "anos"}) == 730


def test_bookmark_valor_nao_hashavel():
    from motor_lake.bookmarks import _avisos_bookmark
    df = pd.DataFrame({"canal": [["a"], ["b"]]})
    avisos = _avisos_bookmark(
        [{"tabela": "t", "coluna": "canal", "valores": [["a"], "x"]}],
        {"t": df})
    assert avisos and "x" in avisos[0]


def test_hierarquia_nivel_repetido():
    from motor_lake.hierarquias import _avisos_hierarquia
    df = pd.DataFrame({"regiao": ["Sul", "Sul"], "cidade": ["A", "B"]})
    niveis = [{"coluna": "regiao"}, {"coluna": "regiao"}, {"coluna": "cidade"}]
    assert isinstance(_avisos_hierarquia("dim_x", niveis, df), list)


def test_perspectiva_string_nao_amplia():
    from motor_lake.perspectivas import _objetos_normalizados
    objetos = _objetos_normalizados({"objetos": {"dim_x": "regiao"}})
    assert objetos == [{"tabela": "dim_x", "colunas": ["regiao"]}]


def test_bordas_funcoes_publicas():
    from motor_lake.curadoria import exposicao_minima_taxa
    from motor_lake.design import rotulo_valor, semaforo
    from motor_lake.qualidade import eh_pendente
    from motor_lake.turnos import intervalos
    assert eh_pendente(None) is True
    assert intervalos("manha") == []
    assert semaforo(None)[1] == "sem avaliação de qualidade"
    assert semaforo(float("nan"))[1] == "sem avaliação de qualidade"
    assert rotulo_valor(float("inf")) == "Não informado"
    assert exposicao_minima_taxa([float("nan"), "abc", 10, 20]) == 15.0


def test_resultados_forma_janela_invalida():
    from motor_lake.analise_descritiva import resultados
    df = pd.DataFrame({
        "mandante": ["A", "B"] * 4, "visitante": ["B", "A"] * 4,
        "gols_mandante": [2, 1] * 4, "gols_visitante": [0, 1] * 4,
        "data": pd.date_range("2025-01-01", periods=8).strftime("%Y-%m-%d"),
        "temporada": [2025] * 8})
    for janela in (-2, 0, "abc"):
        ctx = {"projeto": {"analise": {"resultado": {
            "tabela": "p", "entidade_a": "mandante", "entidade_b": "visitante",
            "valor_a": "gols_mandante", "valor_b": "gols_visitante",
            "data": "data", "periodo": "temporada", "forma_janela": janela}}},
            "silver": {"p": df}}
        colunas = resultados(ctx)["classificacao"].columns
        assert "Forma (últimos 5)" in colunas


def test_silver_regex_data_e_moeda():
    from motor.silver_sql import _sql_limpar_data, _sql_limpar_moeda
    assert "[0-9]{4}" in _sql_limpar_data('"d"')
    assert "[0-9]{1,3}" in _sql_limpar_moeda('"v"')


def test_criar_conector_traversal_erro_claro():
    from motor.fontes import ErroFonte, criar_conector
    with pytest.raises(ErroFonte):
        criar_conector({"tipo": "sqlite", "arquivo": "../x.db"})


def test_consulta_cte_autorreferente_e_funcao_aspas():
    from motor.fontes import problema_consulta
    assert problema_consulta(
        "WITH segredo AS (SELECT * FROM segredo) SELECT * FROM segredo",
        {"vendas"})
    assert problema_consulta('SELECT "pg_sleep"(5) FROM vendas', {"vendas"})
    assert problema_consulta(
        "WITH v AS (SELECT * FROM vendas) SELECT * FROM v", {"vendas"}) is None


def test_descoberta_pasta_inexistente(tmp_path):
    from descoberta import descobrir
    with pytest.raises(FileNotFoundError):
        descobrir(tmp_path / "nao_existe", tmp_path / "controle")


def test_particionado_nome_vazio_nao_apaga(tmp_path):
    from motor_lake.particoes import ErroParticao, gravar_particionado
    (tmp_path / "importante.txt").write_text("x")
    with pytest.raises(ErroParticao):
        gravar_particionado(pd.DataFrame({"ano": [2025]}), tmp_path, "", ["ano"])
    assert (tmp_path / "importante.txt").exists()


def test_vacuum_sem_manifesto_nao_apaga():
    from motor_lake.vacuum import aplicar_regra

    class Cliente:
        def listar(self, prefixo):
            return ["versoes/v1/a.parquet"]
        def apagar(self, chave):  # pragma: no cover - não pode chamar
            raise AssertionError("apagou sem manifesto")
    regra = {"manter_versoes": 1, "idade_minima_dias": 0, "simulacao": False}
    r = aplicar_regra({"prefixo": ""}, Cliente(), None, regra)
    assert r["versoes_apagadas"] == []


def test_lgpd_camelcase_e_documento():
    from motor_lake.lgpd import eh_coluna_pessoal
    assert eh_coluna_pessoal("cpfCliente")
    assert eh_coluna_pessoal("emailCliente")
    assert eh_coluna_pessoal("documento")
    assert eh_coluna_pessoal("usuario_id")
    assert not eh_coluna_pessoal("nome_produto")


def test_colunas_sensiveis_string():
    from motor_lake.privacidade import colunas_sensiveis
    s = colunas_sensiveis({"privacidade": {"mascarar": "cpf"}})
    assert "cpf" in s and "c" not in s


def test_metricas_guardas():
    from motor_lake.machine_learning import (SemML, metricas_classificacao,
                                             metricas_regressao)
    assert metricas_regressao([], [])["mae"] is None
    with pytest.raises(SemML):
        metricas_regressao([1, 2], [1])
    with pytest.raises(SemML):
        metricas_classificacao([0, 1], [0.2, float("nan")])


def test_anomalias_validacao():
    from motor_lake.machine_learning import SemML, anomalias
    serie = pd.Series(range(30), index=pd.date_range("2024-01-01", periods=30, freq="MS"))
    with pytest.raises(SemML):
        anomalias(serie, periodo=0)
    with pytest.raises(SemML):
        anomalias(serie.head(5), periodo=12)


def test_score_sem_dado_nao_e_cem():
    from motor_lake.analise_descritiva import score_qualidade
    s = score_qualidade({"projeto": {}, "resultado": {"tabelas": {}}})
    assert s["nota"] == 0.0 and s["cobertura"] == 0.0


def test_traducao_auc_none_e_invertido():
    from motor_lake.ml_apresentacao import traducao_auc
    assert "não deu" in traducao_auc(None)
    assert "invertido" in traducao_auc(0.2)


def test_segredos_camelcase_e_pem():
    from motor_lake.validacao_config import problemas_segredos
    assert problemas_segredos({"refreshToken": "abc"}, "x")
    assert problemas_segredos({"senhaBanco": "abc"}, "x")
    assert problemas_segredos(
        {"url": "https://x/?access_token=abc"}, "x")
    assert problemas_segredos(
        {"chave": "-----BEGIN " + "PRIVATE KEY-----\nabc"}, "x")


def test_relatorio_fonte_data_br_e_status():
    from motor.relatorio_fonte import _converter_datas
    df = pd.DataFrame({"data": ["01/02/2024", "03/02/2024"],
                       "data_status": ["ativo", "inativo"]})
    saida = _converter_datas(df, {})
    assert saida["data"].iloc[0].month == 2
    assert saida["data_status"].iloc[0] == "ativo"
