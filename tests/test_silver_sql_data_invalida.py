"""Regressao: data inexistente no calendario nao pode derrubar a Silver SQL.

Achado na primeira rodada do Gustavo contra o PostgreSQL dele
(treino_ecommerce.pedidos): '2026-02-30' casava com a regex de formato
AAAA-MM-DD e o cast direto para DATE levantava DatetimeFieldOverflow,
matando a esteira inteira. Sujeira conhecida tem que virar NULL,
ir para a quarentena com motivo e ser contada.
"""
import os
from pathlib import Path

import pytest

from motor.catalogo import InfoColuna, InfoTabela
from motor.silver_sql import (
    _sql_data_invalida,
    _sql_limpar_data,
    _sql_limpar_timestamp,
    construir_flags_data_invalida,
    construir_select_silver,
    executar_silver_tabela,
)


def _info_pedidos() -> InfoTabela:
    return InfoTabela(
        schema="treino_ecommerce",
        nome="pedidos",
        linhas_estimadas=6,
        tamanho_mb=0.1,
        colunas=[
            InfoColuna("pedido_id", "bigint", False, eh_pk=True),
            InfoColuna("data_pedido", "text", True),
            InfoColuna("criado_em", "timestamp without time zone", True),
            InfoColuna("entrega", "date", True),
        ],
    )


_REGRA = {
    "chave": "pedido_id",
    "coluna_data": "data_pedido",
    "coluna_desempate": "data_pedido",
    "obrigatorias": ["pedido_id", "data_pedido"],
    "colunas": {"data_pedido": {"semantica": "data_hora"}},
}


def test_sql_data_valida_calendario_antes_de_converter():
    sql = _sql_limpar_data('"data_pedido"')
    # conversao so via make_date depois da validacao de calendario
    assert "make_date" in sql
    assert "::date" not in sql
    assert "TO_DATE" not in sql
    # ano bissexto entra na conta de fevereiro
    assert "% 400" in sql
    invalida = _sql_data_invalida('"data_pedido"')
    assert "IS NULL" in invalida


def test_sql_timestamp_tambem_nao_usa_cast_direto_sem_validar():
    sql = _sql_limpar_timestamp('"criado_em"')
    assert "make_date" in sql
    assert "make_timestamp" in sql


def test_flags_cobrem_texto_data_e_timestamp():
    flags = construir_flags_data_invalida(_info_pedidos(), _REGRA)
    assert [alias for alias, _, _ in flags] == ["data_pedido", "criado_em", "entrega"]
    assert [flag for _, flag, _ in flags] == [
        "_data_invalida_data_pedido",
        "_data_invalida_criado_em",
        "_data_invalida_entrega",
    ]


def test_select_silver_sem_cast_direto_de_data():
    exprs = construir_select_silver(_info_pedidos(), "treino_ecommerce", _REGRA)
    juntas = "\n".join(exprs)
    assert "make_date" in juntas
    assert "SUBSTRING(BTRIM(\"data_pedido\"::text), 1, 10)::date" not in juntas
    assert "TO_DATE" not in juntas


@pytest.mark.skipif(
    not os.getenv("PG_TESTE_URL"),
    reason="sem PostgreSQL de teste (defina PG_TESTE_URL para provar no banco real)",
)
def test_silver_postgres_data_invalida_vai_para_quarentena_contada(tmp_path: Path):
    from sqlalchemy import create_engine, text

    engine = create_engine(os.environ["PG_TESTE_URL"])
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS treino_ecommerce CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS dw_silver_ecommerce CASCADE"))
            conn.execute(text("CREATE SCHEMA treino_ecommerce"))
            conn.execute(text(
                "CREATE TABLE treino_ecommerce.pedidos "
                "(pedido_id text, data_pedido text, criado_em text, entrega text)"
            ))
            conn.execute(text(
                "INSERT INTO treino_ecommerce.pedidos VALUES "
                "(1, '2026-01-15', '2026-01-15 10:30:00', '2026-01-20'),"
                "(2, '2026-02-30', '2026-01-15 10:30:00', '2026-01-20'),"
                "(3, '30/02/2026', '2026-01-15 10:30:00', '2026-01-20'),"
                "(4, '29/02/2024', '2024-02-29 23:59:59', '2024-03-01'),"
                "(5, '2026-03-10', '2026-02-30 25:00:00', '2026-03-12'),"
                "(6, NULL, NULL, NULL)"
            ))
        cfg = {
            "schema_origem": "treino_ecommerce",
            "schema_silver": "dw_silver_ecommerce",
            "_linhas_snapshot": {"pedidos": 6},
            "regras_tabelas": {"pedidos": _REGRA},
        }
        res = executar_silver_tabela(
            engine, "treino_ecommerce", _info_pedidos(), cfg, tmp_path)
        # 1 e 4 validos; 2, 3 e 5 com data impossivel; 6 sem data obrigatoria
        assert res["linhas_silver"] == 2
        assert res["linhas_data_invalida"] == 3
        assert res["linhas_quarentena"] == 4
        with engine.connect() as conn:
            motivos = conn.execute(text(
                "SELECT pedido_id, _motivo_quarentena "
                "FROM dw_silver_ecommerce.quarentena_pedidos ORDER BY pedido_id"
            )).all()
            silver = conn.execute(text(
                "SELECT pedido_id, data_pedido FROM dw_silver_ecommerce.pedidos "
                "ORDER BY pedido_id"
            )).all()
        assert [linha[0] for linha in silver] == [1, 4]
        por_id = {linha[0]: linha[1] for linha in motivos}
        assert "Data invalida em data_pedido" in por_id[2]
        assert "Data invalida em data_pedido" in por_id[3]
        assert "Data invalida em criado_em" in por_id[5]
        assert "Data invalida" not in por_id[6]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS treino_ecommerce CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS dw_silver_ecommerce CASCADE"))
        engine.dispose()


def test_sql_competencia_ano_mes_e_formato_legitimo():
    """Competencia 'YYYY-MM' (folha/mensalidade) nao e data invalida.

    Na rodada do treino_rh, folha_pagamento foi inteira para a
    quarentena (27.262 -> 0) porque a limpeza so aceitava data com
    dia. Competencia vira o primeiro dia do mes, como na esteira de
    arquivos; mes fora de 1-12 continua invalido e contado.
    """
    sql = _sql_limpar_data('"competencia"')
    assert "'^[0-9]{4}-[0-9]{2}$'" in sql
    assert "make_date(SUBSTRING" in sql and ", 1)" in sql
    sql_ts = _sql_limpar_timestamp('"competencia"')
    assert "'^[0-9]{4}-[0-9]{2}$'" in sql_ts


@pytest.mark.skipif(
    not os.getenv("PG_TESTE_URL"),
    reason="sem PostgreSQL de teste (defina PG_TESTE_URL para provar no banco real)",
)
def test_silver_postgres_competencia_publica_e_mes_impossivel_quarentena(tmp_path: Path):
    from sqlalchemy import create_engine, text

    info = InfoTabela(
        schema="treino_rh",
        nome="folha_pagamento",
        linhas_estimadas=5,
        tamanho_mb=0.1,
        colunas=[
            InfoColuna("folha_id", "bigint", False, eh_pk=True),
            InfoColuna("competencia", "text", True),
            InfoColuna("salario_liquido", "numeric", True),
        ],
    )
    regra = {
        "chave": "folha_id",
        "coluna_desempate": "folha_id",
        "obrigatorias": ["folha_id"],
        "positivas": ["salario_liquido"],
        "colunas": {"competencia": {"semantica": "data_hora"}},
    }
    engine = create_engine(os.environ["PG_TESTE_URL"])
    try:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS treino_rh CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS dw_silver_rh CASCADE"))
            conn.execute(text("CREATE SCHEMA treino_rh"))
            conn.execute(text(
                "CREATE TABLE treino_rh.folha_pagamento "
                "(folha_id bigint, competencia text, salario_liquido numeric)"
            ))
            conn.execute(text(
                "INSERT INTO treino_rh.folha_pagamento VALUES "
                "(1, '2025-01', 1000), (2, '2025-12', 1100), "
                "(3, '2026-02-30', 1200), (4, '2025-13', 1300), "
                "(5, NULL, 1400)"
            ))
        cfg = {
            "schema_origem": "treino_rh",
            "schema_silver": "dw_silver_rh",
            "_linhas_snapshot": {"folha_pagamento": 5},
            "regras_tabelas": {"folha_pagamento": regra},
        }
        res = executar_silver_tabela(engine, "treino_rh", info, cfg, tmp_path)
        # competencias validas publicam no dia 1; 30/02 e mes 13 quarentenam
        assert res["linhas_silver"] == 3
        assert res["linhas_data_invalida"] == 2
        assert res["linhas_quarentena"] == 2
        with engine.connect() as conn:
            silver = conn.execute(text(
                "SELECT folha_id, competencia FROM dw_silver_rh.folha_pagamento "
                "ORDER BY folha_id"
            )).all()
        assert [(l[0], str(l[1]) if l[1] else None) for l in silver] == [
            (1, "2025-01-01"), (2, "2025-12-01"), (5, None),
        ]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS treino_rh CASCADE"))
            conn.execute(text("DROP SCHEMA IF EXISTS dw_silver_rh CASCADE"))
        engine.dispose()
