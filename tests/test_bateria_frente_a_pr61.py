"""Regressões da bateria máxima Frente A (PR #61, 2026-12-22).

Defeito: regra condicional com ``quando``/``entao`` em texto
(ex.: "status == 'CANCELADO'") derrubava ``avaliar_regras`` com
AttributeError cru, embora ``validar_regras`` já nomeie o erro de
configuração. Regra malformada não avalia; não quebra a rodada.
"""
import pandas as pd

from motor_lake.qualidade import avaliar_regras, validar_regras


def _tabelas():
    return {
        "mov": pd.DataFrame({
            "id": [1, 2, 3], "qtd": [2, 3, 1], "preco": [10.0, 10.0, 10.0],
            "total": [20.0, 999.0, 10.0],
            "status": ["OK", "OK", "CANCELADO"],
            "desconto": [0.0, 0.0, 5.0], "cliente_id": [1, 2, 99]}),
        "clientes": pd.DataFrame({"cliente_id": [1, 2, 3]}),
    }


def test_condicional_malformada_nao_quebra_avaliar_regras():
    regra = {"id": "cond", "tipo": "condicional", "tabela": "mov",
             "quando": "status == 'CANCELADO'", "entao": "desconto == 0",
             "severidade": "alerta"}
    # o validador nomeia o erro de configuração...
    problemas = validar_regras(
        [regra], {"mov": list(_tabelas()["mov"].columns)})
    assert any("quando" in p for p in problemas)
    # ...e a avaliação não quebra com AttributeError cru
    assert avaliar_regras(_tabelas(), [regra]) == []


def test_regras_complexas_formula_referencial_condicional():
    regras = [
        {"id": "formula", "tipo": "formula", "tabela": "mov",
         "coluna": "total", "expressao": "qtd * preco",
         "severidade": "bloqueia"},
        {"id": "ref", "tipo": "referencial", "tabela": "mov",
         "coluna": "cliente_id", "tabela_referencia": "clientes",
         "coluna_referencia": "cliente_id", "severidade": "bloqueia"},
        {"id": "cond", "tipo": "condicional", "tabela": "mov",
         "quando": {"coluna": "status", "valor": "CANCELADO"},
         "entao": {"coluna": "desconto", "maximo": 0},
         "severidade": "alerta"},
    ]
    violacoes = avaliar_regras(_tabelas(), regras)
    por_regra = {v["regra_id"]: v for v in violacoes}
    assert set(por_regra) == {"formula", "ref", "cond"}
    assert por_regra["formula"]["valor"] == "999.0"
    assert por_regra["ref"]["valor"] == "99"
    assert por_regra["cond"]["valor"] == "5.0"
