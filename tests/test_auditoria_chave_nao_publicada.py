"""Regressao: chave nao publicada na Gold nao pode derrubar a auditoria.

Achado na rodada treino_educacao contra o PostgreSQL do Gustavo:
matricula_id e a chave declarada de matriculas, mas o token 'matricula'
e dado pessoal na classificacao LGPD, entao a Gold exclui a coluna de
proposito. A auditoria assumia a chave com o nome original na
fato_matriculas e quebrava com UndefinedColumn antes de publicar.

Comportamento correto: registrar aviso CHAVE_NAO_PUBLICADA_GOLD com
motivo e reconciliar por contagem, unicidade na Silver, multiset dos
atributos comuns e somas -- sem fingir reconciliacao exata por chave.
"""
import os

import pytest
from sqlalchemy import create_engine, text

from motor.auditoria import auditar_sql_silver_vs_gold

pytestmark = pytest.mark.skipif(
    not os.getenv("PG_TESTE_URL"),
    reason="sem PostgreSQL de teste (defina PG_TESTE_URL para provar no banco real)",
)

_SILVER = "dw_silver_educacao_teste"
_GOLD = "dw_gold_educacao_teste"


def _preparar(engine, linhas_gold):
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{_SILVER}" CASCADE'))
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{_GOLD}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{_SILVER}"'))
        conn.execute(text(f'CREATE SCHEMA "{_GOLD}"'))
        conn.execute(text(
            f'CREATE TABLE "{_SILVER}".matriculas '
            "(matricula_id bigint, data_matricula date, situacao text, bolsa_pct numeric)"
        ))
        conn.execute(text(
            f'INSERT INTO "{_SILVER}".matriculas VALUES '
            "(1, '2025-01-10', 'ativa', 0), (2, '2025-01-11', 'ativa', 50), "
            "(3, '2025-02-01', 'evadida', 0)"
        ))
        # Gold sem matricula_id: excluida por LGPD, so sk_id + atributos.
        conn.execute(text(
            f'CREATE TABLE "{_GOLD}".fato_matriculas '
            "(sk_id bigint, sk_alunos bigint, data_matricula date, situacao text, bolsa_pct numeric)"
        ))
        for i, (data, situacao, bolsa) in enumerate(linhas_gold, start=1):
            conn.execute(text(
                f'INSERT INTO "{_GOLD}".fato_matriculas VALUES '
                f"({i}, {i}, '{data}', '{situacao}', {bolsa})"
            ))


_GOLD_INFO = {
    "tabelas": {"fato_matriculas": {
        "tipo": "FATO", "origem": f"{_SILVER}.matriculas", "linhas": 3,
        "pk": "sk_id", "chave_negocio": ["matricula_id"],
    }},
    "relacionamentos": [],
}


def test_chave_excluida_da_gold_reconcilia_com_aviso_registrado():
    engine = create_engine(os.environ["PG_TESTE_URL"])
    _preparar(engine, [("2025-01-10", "ativa", 0), ("2025-01-11", "ativa", 50),
                       ("2025-02-01", "evadida", 0)])
    resultado = auditar_sql_silver_vs_gold(engine, _SILVER, _GOLD, _GOLD_INFO)
    assert resultado["aprovado"] is True
    assert resultado["status"] == "OK_COM_ALERTAS"
    avisos = [a for a in resultado["avisos"] if a["tipo"] == "CHAVE_NAO_PUBLICADA_GOLD"]
    assert len(avisos) == 1
    assert avisos[0]["chaves"] == ["matricula_id"]
    assert "nao publicada" in avisos[0]["motivo"]
    regras = [c["regra"] for c in resultado["checagens"]]
    assert any("atributos comuns (chave não publicada)" in r for r in regras)
    assert any("Unicidade de chave Silver" in r for r in regras)


def test_chave_excluida_da_gold_ainda_detecta_divergencia_de_atributo():
    engine = create_engine(os.environ["PG_TESTE_URL"])
    # Bolsa alterada na Gold: multiset de atributos comuns tem que pegar.
    _preparar(engine, [("2025-01-10", "ativa", 0), ("2025-01-11", "ativa", 99),
                       ("2025-02-01", "evadida", 0)])
    resultado = auditar_sql_silver_vs_gold(engine, _SILVER, _GOLD, _GOLD_INFO)
    assert resultado["aprovado"] is False
    assert resultado["status"] == "DIVERGENCIA"
