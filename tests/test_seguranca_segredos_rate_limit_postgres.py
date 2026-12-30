"""Segurança (2026-12-24): segredo só no .env, rate limit, PostgreSQL.

Regra: nenhum segredo em código/arquivo, nem de mentira em exemplo.
Defesa em profundidade, sem promessa absoluta de invasão impossível.
"""
from pathlib import Path

import pytest

from motor.conexao import validar_url_postgres
from motor.plataforma import LimitadorTaxa, PlataformaErro, varrer_arquivos, varrer_segredos

RAIZ = Path(__file__).resolve().parent.parent


def test_repositorio_sem_segredo_literal():
    # Trava de regressão: exemplo/teste/doc com senha em URL quebra aqui.
    assert varrer_arquivos(RAIZ) == []


def test_palavra_senha_nao_isenta_e_placeholder_isenta():
    assert varrer_segredos("postgresql://leitor:" + "senha" + "@host/db")
    assert not varrer_segredos("postgresql://leitor:<SENHA_NO_ENV>@host/db")
    assert not varrer_segredos("postgresql://leitor:${PG_SENHA}@host/db")


def test_rate_limit_janela_e_retry_after():
    lim = LimitadorTaxa(limite=3, janela_segundos=60.0)
    for _ in range(3):
        assert lim.permitir("ip|token", agora=1000.0) == (True, 0)
    permitido, retry = lim.permitir("ip|token", agora=1000.0)
    assert not permitido and 1 <= retry <= 61
    assert lim.permitir("outro|token", agora=1000.0)[0]  # chave isolada
    assert lim.permitir("ip|token", agora=1061.0)[0]     # janela virou
    with pytest.raises(PlataformaErro):
        LimitadorTaxa(limite=0)


def test_postgres_remoto_sem_tls_reprova_local_e_tls_passam():
    with pytest.raises(ValueError, match="sem TLS"):
        validar_url_postgres("postgresql://leitor@servidor.externo:5432/erp")
    args = validar_url_postgres(
        "postgresql://leitor@servidor.externo:5432/erp?sslmode=verify-full")
    assert "default_transaction_read_only=on" in args["options"]
    local = validar_url_postgres("postgresql://leitor@localhost:5432/treino")
    assert local["connect_timeout"] == 15
    destino = validar_url_postgres(
        "postgresql://etl@localhost:5432/analytics", papel="destino")
    assert "read_only" not in destino["options"]  # destino grava gold
