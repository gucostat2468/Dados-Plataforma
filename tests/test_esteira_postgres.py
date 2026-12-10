import json
from pathlib import Path

import pandas as pd
import pytest

from motor.catalogo import (
    InfoColuna,
    InfoTabela,
    detectar_schema_drift,
    eh_coluna_lgpd,
    filtrar_tabelas_selecionadas,
)
from motor.conexao import quote_ident
from motor.diagrama_powerbi import gerar_diagrama_e_dax
from motor.exportador_parquet import _exportar_dataframe_parquet
from motor.silver_sql import construir_select_silver, normalizar_nome


def test_quote_ident_bloqueia_injection():
    assert quote_ident("vendas_2026") == '"vendas_2026"'
    with pytest.raises(ValueError):
        quote_ident("vendas; DROP TABLE clientes;--")


def test_filtrar_tabelas_wildcard_e_lista():
    todas = [
        {"nome": "vendas", "linhas_estimadas": 500, "tamanho_mb": 1.2},
        {"nome": "clientes", "linhas_estimadas": 100, "tamanho_mb": 0.2},
        {"nome": "log_sistema", "linhas_estimadas": 9000, "tamanho_mb": 10.0},
    ]
    res_all = filtrar_tabelas_selecionadas(todas, "*", ignorar=["log_*"])
    assert [t["nome"] for t in res_all] == ["vendas", "clientes"]

    res_list = filtrar_tabelas_selecionadas(todas, ["vendas"])
    assert [t["nome"] for t in res_list] == ["vendas"]


def test_lgpd_e_normalizacao():
    assert eh_coluna_lgpd("email") is True
    assert eh_coluna_lgpd("cpf_cliente") is True
    assert eh_coluna_lgpd("valor_venda") is False
    assert normalizar_nome("Valor Bruto (R$)") == "valor_bruto_r"


def test_construir_select_silver_moeda_e_data():
    info = InfoTabela(
        schema="public",
        nome="vendas",
        linhas_estimadas=100,
        tamanho_mb=0.5,
        colunas=[
            InfoColuna("id_venda", "integer", False, eh_pk=True),
            InfoColuna("valor_bruto", "text", True),
            InfoColuna("data_venda", "character varying", True),
            InfoColuna("estado", "text", True),
        ],
    )
    exprs = construir_select_silver(info, "public")
    assert any("numeric(18,2)" in e for e in exprs)
    assert any("TO_DATE" in e for e in exprs)
    assert any("UPPER(" in e for e in exprs)


def test_schema_drift_detecta_mudancas(tmp_path: Path):
    man = tmp_path / "_manifesto.json"
    man.write_text(json.dumps({
        "schema_origem": {
            "vendas": {"id_venda": "integer", "valor_bruto": "numeric", "desconto": "numeric"}
        }
    }), encoding="utf-8")
    atual = [
        InfoTabela(
            schema="public", nome="vendas", linhas_estimadas=10, tamanho_mb=0.1,
            colunas=[
                InfoColuna("id_venda", "integer", False),
                InfoColuna("valor_bruto", "text", True),   # tipo mudou!
                InfoColuna("frete", "numeric", True),      # coluna nova! (desconto sumiu!)
            ],
        )
    ]
    alertas = detectar_schema_drift(atual, man)
    tipos = {a["tipo"] for a in alertas}
    assert tipos == {"COLUNA_REMOVIDA", "COLUNA_NOVA", "TIPO_ALTERADO"}


def test_exportacao_parquet_simples_e_particionada(tmp_path: Path):
    df = pd.DataFrame({
        "sk_id": [1, 2, 3],
        "data_venda": pd.to_datetime(["2025-12-15", "2026-01-10", "2026-02-20"]),
        "valor_bruto": [100.0, 250.5, 400.0],
    })
    arqs_s = _exportar_dataframe_parquet(df, tmp_path / "simples", "fato_vendas", particionar_por_ano=False)
    assert arqs_s == ["simples/fato_vendas.parquet"]

    arqs_p = _exportar_dataframe_parquet(df, tmp_path / "part", "fato_vendas", particionar_por_ano=True, coluna_data="data_venda")
    assert len(arqs_p) == 2
    assert len(pd.read_parquet(tmp_path / "part")) == 3


def test_diagrama_powerbi_html(tmp_path: Path):
    gold_info = {
        "tabelas": {
            "dim_clientes": {"tipo": "DIM", "linhas": 51, "pk": "sk_clientes", "colunas": ["sk_clientes", "id_cliente", "cidade"]},
            "fato_vendas": {"tipo": "FATO", "linhas": 300, "pk": "sk_id", "colunas": ["sk_id", "sk_clientes", "valor_bruto"]},
        },
        "relacionamentos": [{"fato": "fato_vendas", "coluna_fato": "sk_clientes", "dim": "dim_clientes", "coluna_dim": "sk_clientes", "orfaos": 0}],
    }
    rec = {"aprovado": True, "divergencia_max": 0.0, "total_orfaos": 0}
    p = gerar_diagrama_e_dax("treino_erp", gold_info, rec, tmp_path)
    txt = p.read_text(encoding="utf-8")
    assert "100% Reconciliado" in txt and "fato_vendas" in txt and "Copiar DAX" in txt


def test_dicionario_dados_tres_formatos(tmp_path: Path):
    from motor.dicionario_dados import gerar_dicionario_dados
    infos = [
        InfoTabela(
            schema="public", nome="clientes", linhas_estimadas=50, tamanho_mb=0.1,
            pks=["id_cliente"],
            colunas=[
                InfoColuna("id_cliente", "integer", False, eh_pk=True),
                InfoColuna("email", "text", True, eh_lgpd=True),
                InfoColuna("cidade", "text", True),
            ],
            papel_sugerido="DIM",
        )
    ]
    res_sil = [{"tabela": "clientes", "linhas_origem": 50, "linhas_silver": 50, "linhas_quarentena": 0, "regra_negocio": None}]
    gold_info = {
        "tabelas": {
            "dim_clientes": {"tipo": "DIM", "linhas": 51, "pk": "sk_clientes", "colunas": ["sk_clientes", "id_cliente", "cidade"], "origem": "dw_silver.clientes"},
        },
        "relacionamentos": [],
    }
    arqs = gerar_dicionario_dados("treino_erp", infos, res_sil, gold_info, tmp_path)
    assert arqs["html"].exists() and "Dicionário de Dados" in arqs["html"].read_text(encoding="utf-8")
    assert arqs["md"].exists() and "Proteção LGPD" in arqs["md"].read_text(encoding="utf-8")
    if "xlsx" in arqs:
        assert arqs["xlsx"].exists()
