"""Regressões dos defeitos achados na certificação de volume robusto
(2026-12-21, frentes A/B/C). Cada teste nomeia o defeito que trava."""
import pandas as pd
import pytest


def _csv_largo_esparso(sep):
    """40 colunas, ~30 vazias por linha (estatística ausente) — o CSV do
    Brasileirão que o leitor lia como 1 coluna (C-03)."""
    cols = [f"col{i}" for i in range(40)]
    linhas = [sep.join(cols)]
    for r in range(300):
        valores = [str(r), "mandante", "visitante"] + [""] * 30 + \
            [str(r % 5)] * 7
        linhas.append(sep.join(valores))
    return "\n".join(linhas) + "\n"


@pytest.mark.parametrize("sep", [",", ";"])
def test_c03_csv_largo_esparso_separador_certo(tmp_path, sep):
    from ingestao.leitor import ler_planilha
    p = tmp_path / "brasileirao.csv"
    p.write_text(_csv_largo_esparso(sep), encoding="utf-8")
    lida = ler_planilha(p)
    assert lida.metadados["separador"] == sep
    assert len(lida.colunas) == 40
    assert len(lida.df) == 300
    assert lida.df.iloc[0]["col1"] == "mandante"


def test_c04_ml_serie_mes_vazio_nao_quebra_apresentacao():
    from motor_lake import ml_apresentacao as ap
    idx = pd.date_range("2025-01-01", periods=6, freq="MS")
    historico = pd.Series([10.0, pd.NA, 12.0, pd.NA, 14.0, pd.NA],
                          index=idx, dtype=object)
    serie = {"historico": historico, "horizonte": 1,
             "previsoes": [{"data": pd.Timestamp("2025-07-01"),
                            "previsao": 15.0, "min80": 13.0, "max80": 17.0,
                            "min95": 12.0, "max95": 18.0}]}
    assert ap.float_ou_none(pd.NA) is None
    data, valor, pos = ap.ultimo_real(historico)
    assert (str(data.date()), valor, pos) == ("2025-05-01", 14.0, 4)
    tabela = ap.tabela_atual_x_previsao(serie, ultimos=6)
    vazios = tabela[tabela["Situação"] == "Aconteceu"]
    assert vazios["Aconteceu (real)"].isna().sum() == 3  # buraco, não zero
    # ponte da previsão é contra o último COM valor (14), não contra o vazio
    assert tabela.iloc[-1]["Diferença p/ período anterior"] == 1.0
    assert "mai/2025" in ap.leitura_grafico_serie(serie)


def test_c02_nome_de_catalogo_e_categoria_cnh_nao_mascaram():
    from motor_lake.lgpd import eh_coluna_pessoal
    from motor_lake.privacidade import (colunas_sensiveis, mascarar_tabelas,
                                        sensiveis_para_relatorio)
    assert not eh_coluna_pessoal("nome", "cds")
    assert not eh_coluna_pessoal("nome", "dim_curso")
    assert eh_coluna_pessoal("nome", "motoristas")
    assert eh_coluna_pessoal("nome")  # sem contexto, protege
    assert not eh_coluna_pessoal("categoria_cnh")
    assert eh_coluna_pessoal("numero_cnh")
    projeto = {"privacidade": {"mascarar_automatico": True}, "tabelas": {
        "cds": {"colunas": {"nome": {"tipo": "texto"}}},
        "motoristas": {"colunas": {"nome": {"tipo": "texto"},
                                   "categoria_cnh": {"tipo": "texto"}}}}}
    sensiveis = colunas_sensiveis(projeto)
    tabelas = {
        "dim_rota": pd.DataFrame({"nome": ["CD São Paulo", "Não informado"]}),
        "dim_motorista": pd.DataFrame(
            {"nome": ["João Silva", "Não informado"],
             "categoria_cnh": ["E", "Não informado"]}),
    }
    pub = mascarar_tabelas(tabelas, sensiveis)
    assert pub["dim_rota"]["nome"].tolist() == ["CD São Paulo", "Não informado"]
    assert pub["dim_motorista"]["nome"].tolist() == ["J*** S***", "Não informado"]
    assert pub["dim_motorista"]["categoria_cnh"].tolist() == ["E", "Não informado"]
    # relatório agrupado pelo nome do CD também não mascara o rótulo
    rel = mascarar_tabelas(
        {"_": pd.DataFrame({"nome": ["CD São Paulo"]})},
        sensiveis_para_relatorio(sensiveis, ["dim_rota.nome"]))["_"]
    assert rel["nome"].tolist() == ["CD São Paulo"]


def test_c02_declaracao_nao_mascarar_vence_heuristica():
    from motor_lake.privacidade import colunas_sensiveis, mascarar_tabelas
    projeto = {"privacidade": {"mascarar_automatico": True,
                               "nao_mascarar": ["nome"]},
               "tabelas": {"clientes": {"colunas": {"nome": {"tipo": "texto"}}}}}
    pub = mascarar_tabelas(
        {"clientes": pd.DataFrame({"nome": ["Loja Central"]})},
        colunas_sensiveis(projeto))
    assert pub["clientes"]["nome"].tolist() == ["Loja Central"]


def test_a2_salario_mascarado_ausencia_nomeada_semantica_ml_dax():
    from motor_lake.dicionario_dax import (montar_catalogo, renderizar_dax,
                                           renderizar_md)
    from motor_lake.funcionalidades import calcular_metricas_semanticas
    from motor_lake.machine_learning import SemML, executar
    projeto = {"metricas_semanticas": {"folha_liquida": {
        "rotulo": "Folha líquida", "dono": "RH", "unidade": "R$",
        "agregacao": "soma", "fato": "fato_folha",
        "coluna": "salario_liquido"}}}
    fatos = {"fato_folha": [{"salario_liquido": "1***5***"},
                            {"salario_liquido": "2***"}]}
    # sem relatório agregado: ausência nomeada (não reprova sem motivo)
    m = calcular_metricas_semanticas(projeto, {}, fatos)["folha_liquida"]
    assert m["valor"] is None and "mascarada por privacidade" in m["motivo_ausencia"]
    # com relatório agregado publicado: o número fecha por ele
    relatorios = {"folha_mensal": {
        "medidas": [{"nome": "folha_liquida"}],
        "linhas": [{"folha_liquida": 100.0}, {"folha_liquida": 50.0}]}}
    m = calcular_metricas_semanticas(projeto, relatorios, fatos)["folha_liquida"]
    assert m["valor"] == 150.0 and "relatório publicado" in m["fonte"]
    # ML: recusa nomeada, não ValueError cru
    ctx = {"projeto": {"ml": {"serie": {"tabela": "fato_folha",
                                        "valor": "salario_liquido",
                                        "data": "data"}}},
           "fatos": {"fato_folha": pd.DataFrame({
               "data": pd.date_range("2025-01-01", periods=24, freq="MS"),
               "salario_liquido": ["1***"] * 24})}, "silver": {}}
    with pytest.raises(SemML, match="mascarada por privacidade"):
        executar(ctx)
    # DAX: ausência declarada no .md e comentário no .dax, sem medida falsa
    proj_dax = {"modelo": {"fatos": {"fato_folha": {
        "medidas": {"salario_liquido": "soma"}}}}}
    cat = montar_catalogo("rh", proj_dax, {}, {
        "fato_folha": pd.DataFrame({"salario_liquido": ["1***", "2***"]})})
    assert "Salario liquido (ausente)" in renderizar_md(cat)
    assert "mascarada por privacidade" in renderizar_dax(cat)
    assert "SUM(" not in renderizar_dax(cat).split("ausente")[1].split("\n")[0]


def test_a4_agrupar_por_calendario_data_funciona():
    from motor_lake.motor import construir_relatorio
    fatos = {"fato_pedidos": pd.DataFrame({
        "data": pd.to_datetime(["2025-01-02", "2025-01-01", "2025-01-02"]),
        "valor": [10.0, 5.0, 7.0]})}
    calendario = pd.DataFrame({
        "data": pd.to_datetime(["2025-01-01", "2025-01-02"]),
        "ano_mes": ["2025-01", "2025-01"]})
    r = {"fato": "fato_pedidos", "agrupar_por": ["calendario.data"],
         "medidas": {"receita": {"soma": "valor", "formato": "moeda"}}}
    df, _ = construir_relatorio(r, fatos, {}, {}, {"fato_pedidos": {}}, calendario)
    assert df["receita"].tolist() == [5.0, 17.0]  # cronológico, sem KeyError
    # agrupamento inexistente: erro nomeado, não KeyError cru
    r_ruim = {**r, "agrupar_por": ["dim_x.inexistente"]}
    with pytest.raises(ValueError, match="agrupar_por"):
        construir_relatorio(r_ruim, fatos, {}, {}, {"fato_pedidos": {}}, calendario)


def test_a4_rodada_que_falha_registra_execucoes(tmp_path, monkeypatch):
    from motor_lake import motor
    def boom(*a, **k):
        raise RuntimeError("garantia reprovou: divergência nomeada")
    monkeypatch.setattr(motor, "_processar_sem_trava", boom)
    with pytest.raises(RuntimeError, match="garantia reprovou"):
        motor.processar("proj_x", raiz_lake=tmp_path)
    diario = tmp_path / "5_controle" / "execucoes.csv"
    assert diario.exists()
    texto = diario.read_text(encoding="utf-8-sig")
    assert "proj_x" in texto and "False" in texto
    assert "garantia reprovou" in texto


def test_c05_ordem_categoria_respeitada_no_relatorio():
    from motor_lake.motor import ordenar_relatorio
    df = pd.DataFrame({"temporada": [2005, 2003, 2009, 2004],
                       "gols": [900.0, 800.0, 950.0, 700.0]})
    r = {"agrupar_por": ["temporada"], "ordem": "categoria"}
    out = ordenar_relatorio(df, r, {"gols": "decimal"})
    assert out["temporada"].tolist() == [2003, 2004, 2005, 2009]
    # sem ordem declarada, continua maior -> menor pela medida
    out2 = ordenar_relatorio(df, {"agrupar_por": ["temporada"]},
                             {"gols": "decimal"})
    assert out2["gols"].tolist() == [950.0, 900.0, 800.0, 700.0]
    # categoria texto A-Z e vazio no fim
    df2 = pd.DataFrame({"prazo": ["10", "2", None, "1"],
                        "qtd": [1.0, 9.0, 99.0, 5.0]})
    out3 = ordenar_relatorio(df2, {"agrupar_por": ["prazo"],
                                   "ordem": "categoria"}, {"qtd": "decimal"})
    assert out3["prazo"].tolist()[:3] == ["1", "2", "10"]
    assert pd.isna(out3["prazo"].tolist()[3])


def test_ml_texto_vazio_fora_da_base():
    from motor_lake.machine_learning import analisar_texto
    r = analisar_texto(["bom", "", None, "   ", "ruim", "ok"],
                       {"positivo": ["bom"], "negativo": ["ruim"]})
    assert r["n"] == 3 and r["n_vazios_excluidos"] == 3
    assert r["sentimento"] == {"positivo": 1, "negativo": 1, "neutro": 1}


def test_a3_data_futura_vira_hipotese_de_frescor():
    from motor_lake.qualidade import perfilar_tabelas
    hoje = pd.Timestamp.now().normalize()
    df = pd.DataFrame({"data_pedido": pd.to_datetime(
        [hoje - pd.Timedelta(days=10)] * 20
        + [hoje + pd.Timedelta(days=900)] * 3)})
    _, sugestoes = perfilar_tabelas({"pedidos": df})
    futuras = [s for s in sugestoes if "data futura" in s["tipo_sugerido"]]
    assert len(futuras) == 1
    assert "3 linha(s)" in futuras[0]["evidencia"]
    assert "HIPÓTESE" in futuras[0]["status"]  # declarada, não aplicada


def test_descoberta_escopada_ao_projeto(tmp_path):
    from descoberta import descobrir
    bronze = tmp_path / "1_bronze"
    for projeto in ("proj_a", "proj_b"):
        (bronze / projeto).mkdir(parents=True)
        (bronze / projeto / "dados.csv").write_text(
            "id;valor\n1;10\n2;20\n", encoding="utf-8")
    controle = tmp_path / "5_controle"
    inv = descobrir(bronze, controle, ["proj_a", "proj_b"], escopo="proj_a")
    assert inv["escopo"] == "proj_a"
    assert [r["localizacao"] for r in inv["relatorios"]] == ["proj_a/dados.csv"]
    inv_todos = descobrir(bronze, controle, ["proj_a", "proj_b"])
    assert len(inv_todos["relatorios"]) == 2
