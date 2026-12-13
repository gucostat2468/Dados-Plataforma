"""Regressões da auditoria de maturidade (2026-12-12): defeitos que
publicavam número errado com cara de certo."""
import sqlite3

import pandas as pd
import pytest

from motor.fontes import (ErroFonte, ler_fonte, problema_consulta,
                          tabelas_usadas_consulta, validar_config_fonte)
from motor_lake.machine_learning import prever_serie
from motor_lake.motor import tratar_tabela
from motor_lake.privacidade import colunas_sensiveis


def _bruto(linhas):
    df = pd.DataFrame(linhas)
    df["_arquivo"] = "f.csv"
    df["_linha"] = range(2, len(df) + 2)
    df["_ordem"] = 0
    df["_ausentes"] = ""
    return df


CFG = {"chave": ["id"], "colunas": {
    "id": {"tipo": "inteiro"}, "grupo": {"tipo": "texto"},
    "valor": {"tipo": "numero"}, "unidade": {"tipo": "texto"}}}


def test_conflito_de_grao_nao_descarta_nem_esconde():
    # mesma chave, conteúdo diferente = chave incompleta (caso ANS):
    # a linha fica, o total não cai em silêncio e o conflito é contado
    bruto = _bruto([
        {"id": "1", "grupo": "A", "valor": "100", "unidade": "UNIDADE"},
        {"id": "1", "grupo": "B", "valor": "50", "unidade": "UNIDADE"},
        {"id": "2", "grupo": "A", "valor": "10", "unidade": "UNIDADE"},
        {"id": "2", "grupo": "A", "valor": "10", "unidade": "UNIDADE"},
    ])
    silver, _q, duplicadas, resumo, *_ = tratar_tabela(bruto, CFG)
    assert resumo["conflitos_grao"] == 1
    assert len(duplicadas) == 1  # só a cópia exata é duplicada
    assert silver["valor"].sum() == 160  # nada sumiu do total


def test_escala_misturada_gera_alerta():
    bruto = _bruto([
        {"id": "1", "grupo": "A", "valor": "100", "unidade": "MIL"},
        {"id": "2", "grupo": "B", "valor": "50", "unidade": "UNIDADE"},
    ])
    _s, _q, _d, resumo, *_ = tratar_tabela(bruto, CFG)
    assert resumo["alertas_escala"]
    assert "MIL" in resumo["alertas_escala"][0]


def test_lgpd_ligada_por_padrao_e_opt_out_explicito():
    projeto = {"tabelas": {"clientes": {"colunas": {
        "nome": {"tipo": "texto"}, "cpf": {"tipo": "cpf"},
        "nome_produto": {"tipo": "texto"}}}}}
    sensiveis = colunas_sensiveis(projeto)  # sem declaração nenhuma
    assert "nome" in sensiveis and "cpf" in sensiveis
    assert "nome_produto" not in sensiveis
    projeto["privacidade"] = {"mascarar_automatico": False}
    assert colunas_sensiveis(projeto) == {}


def test_consulta_sql_so_le_tabela_declarada():
    assert tabelas_usadas_consulta(
        "WITH x AS (SELECT * FROM vendas) SELECT * FROM x JOIN clientes c ON 1=1"
    ) == {"vendas", "clientes"}
    assert problema_consulta("SELECT * FROM vendas", {"vendas"}) is None
    motivo = problema_consulta("SELECT * FROM salarios", {"vendas"})
    assert motivo and "não declarada" in motivo
    problemas = validar_config_fonte("f", {
        "tipo": "sqlite", "arquivo": "x.db",
        "tabelas": {"vendas": {"consulta": "SELECT * FROM salarios"}}})
    assert any("não declarada" in p for p in problemas)
    # tabela física extra pode ser declarada explicitamente
    assert problema_consulta(
        "SELECT * FROM vendas v JOIN precos p ON 1=1",
        {"vendas", "precos"}) is None


def test_limite_linhas_avisa_truncamento(tmp_path):
    db = tmp_path / "b.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE vendas(id INTEGER, valor REAL)")
    con.executemany("INSERT INTO vendas VALUES(?,?)",
                    [(i, float(i)) for i in range(10)])
    con.commit(); con.close()
    tabelas, linhagem = ler_fonte("f", {
        "tipo": "sqlite", "arquivo": str(db), "limite_linhas": 4,
        "tabelas": ["vendas"]})
    assert len(tabelas["vendas"]) == 4
    assert linhagem[0]["truncado"] is True
    assert "não é a base completa" in linhagem[0]["aviso"]
    _t, linhagem2 = ler_fonte("f", {
        "tipo": "sqlite", "arquivo": str(db), "limite_linhas": 50,
        "tabelas": ["vendas"]})
    assert linhagem2[0]["truncado"] is False


def test_faixa_ml_alarga_com_horizonte():
    idx = pd.date_range("2020-01-01", periods=60, freq="MS")
    serie = pd.Series([100 + i + (10 if i % 12 == 11 else 0)
                       for i in range(60)], index=idx, dtype=float)
    r = prever_serie(serie, horizonte=6, periodo=12)
    larguras = [p["max80"] - p["min80"] for p in r["previsoes"]]
    assert larguras[-1] > larguras[0] * 1.5  # sqrt(6) ≈ 2,45x a faixa
    assert r["backtest"]["faixa"]["janelas_cobertura"] >= 1
    assert r["backtest"]["faixa"]["mae_baseline"] > 0


def test_ci_workflow_pronto_para_ativacao_manual():
    # O app do GitHub não cria .github/workflows/ (403): até o Gustavo
    # colar o arquivo, o YAML pronto mora na documentação. O teste não
    # pode deixar a suíte vermelha fingindo um CI que ainda não existe;
    # depois da ativação, ele valida o workflow real.
    from pathlib import Path
    raiz = Path(__file__).parent.parent
    wf = raiz / ".github" / "workflows" / "testes.yml"
    texto = wf.read_text() if wf.exists() else (
        raiz / "docs" / "ci_github_actions.md").read_text()
    assert "actions/checkout" in texto
    assert "requirements-dev.txt" in texto
    assert "python -m pytest -q" in texto
