"""Frente DAX SQL em produção + relacional PK/FK.

Defeitos cobertos: dicionário DAX SQL fora da esteira (HTML prometia
arquivos que nunca existiam), time intelligence oficial para fato sem
sk_tempo, soma oficial de medida não-aditiva, validar_catalogo fora de
produção, Gold relacional sem PK/FK/UNIQUE/índice, FK composta
achatada, role-playing/auto indistinguíveis e relação cortada por
LGPD sumindo em silêncio.
"""
import json
import re

import pytest
from sqlalchemy import create_engine, text

from motor.catalogo import InfoColuna, InfoTabela, inspecionar_tabelas
from motor.gold_sql import conferir_modelo_publicado, construir_gold_staging
from motor_lake.dicionario_dax import (
    escrever_dicionario,
    montar_catalogo,
    montar_catalogo_sql,
    referencias,
    validar_catalogo,
)
from motor_lake.star_schema_html import (
    escrever_guia_modelagem_relacional,
    escrever_star_schema_html,
)
from rodar_sql import gerar_dicionario_dax_sql


def _gold_estrela():
    return {
        "modelo_analitico": "estrela", "schema_gold": "dw_gold",
        "schema_staging": "dw_gold_stg",
        "tabelas": {
            "fato_vendas": {
                "tipo": "FATO", "linhas": 10, "pk": "sk_id",
                "colunas": ["sk_id", "sk_tempo", "sk_clientes",
                            "valor_total", "nota", "estoque"],
                "chave_negocio": [], "coluna_data": "data_venda",
                "medidas": {"valor_total": "soma", "nota": "media",
                            "estoque": "semi_aditiva"}},
            "fato_itens": {
                "tipo": "FATO", "linhas": 20, "pk": "sk_id",
                "colunas": ["sk_id", "quantidade", "preco_unitario"],
                "chave_negocio": [],
                "medidas": {"quantidade": "soma", "preco_unitario": "media"}},
            "dim_clientes": {
                "tipo": "DIM", "linhas": 3, "pk": "sk_clientes",
                "colunas": ["sk_clientes", "cidade"]},
            "dim_calendario": {
                "tipo": "DIM", "linhas": 366, "pk": "sk_tempo",
                "colunas": ["sk_tempo", "data", "ano", "mes", "status_data"]},
        },
        "relacionamentos": [
            {"fato": "fato_vendas", "coluna_fato": "sk_tempo",
             "dim": "dim_calendario", "coluna_dim": "sk_tempo", "orfaos": 0},
            {"fato": "fato_vendas", "coluna_fato": "sk_clientes",
             "dim": "dim_clientes", "coluna_dim": "sk_clientes", "orfaos": 0},
        ],
        "relacionamentos_nao_publicados": [],
    }


def test_tempo_oficial_so_para_fato_com_sk_tempo():
    cat = montar_catalogo_sql("loja", _gold_estrela())
    oficiais = [m for m in cat["medidas"] if m["status"] == "oficial"]
    assert any(m["tabela"] == "fato_vendas" and m["familia"] == "Tempo"
               for m in oficiais)
    assert not any(m["tabela"] == "fato_itens" and m["familia"] == "Tempo"
                   for m in oficiais)
    assert any("fato_itens" in a for a in cat["avisos"])


def test_nao_aditiva_nunca_soma_oficial():
    cat = montar_catalogo_sql("loja", _gold_estrela())
    somas = [m["dax"] for m in cat["medidas"]
             if m["status"] == "oficial" and "SUM(" in m["dax"]
             and "CALCULATE" not in m["dax"]]
    assert somas and all("valor_total" in d or "quantidade" in d
                         for d in somas)
    # estoque semi-aditivo: oficial é último valor filtrado, nunca soma crua
    assert any("último valor" in m["nome"] and m["status"] == "oficial"
               for m in cat["medidas"])


def test_agregacao_declarada_gera_funcao_certa():
    projeto = {"modelo": {"fatos": {"fato_x": {
        "medidas": {"cupons": "distintos", "frete": "unico",
                    "nota": "media", "piso": "minimo", "teto": "maximo"},
        "grao": [], "dimensoes": []}}, "dimensoes": {}}}
    cat = montar_catalogo("x", projeto, {},
                          {"fato_x": ["cupons", "frete", "nota", "piso", "teto"]},
                          None)
    oficiais = {m["nome"]: m["dax"] for m in cat["medidas"]
                if m["status"] == "oficial"}
    # distintos já agregado por linha do grão não se recompõe: sugestão
    assert any(m["status"] != "oficial" and "cupons" in m["dax"].lower()
               for m in cat["medidas"])
    assert "AVERAGE" in oficiais["Média Nota (X)"]
    assert "AVERAGE" in oficiais["Média Frete (X)"]  # unico: média, não soma
    assert "MIN(" in oficiais["Menor Piso (X)"]
    assert "MAX(" in oficiais["Maior Teto (X)"]
    assert not any("SUM(" in d for d in oficiais.values())


def test_catalogo_sql_so_referencia_publicado_e_trava():
    gold = _gold_estrela()
    cat = montar_catalogo_sql("loja", gold)
    modelo = {t: m["colunas"] for t, m in gold["tabelas"].items()}
    assert validar_catalogo(cat, modelo) == []
    for tabela, coluna in referencias(cat):
        assert coluna in modelo[tabela]
    quebrado = _gold_estrela()
    quebrado["tabelas"]["dim_calendario"]["colunas"] = ["sk_tempo", "status_data"]
    with pytest.raises(ValueError, match="reprovado"):
        montar_catalogo_sql("loja", quebrado)


def test_escrever_dicionario_com_modelo_e_trava(tmp_path):
    cat = {"projeto": "x", "oficiais": 1, "sugestoes": 0,
           "medidas": [{"familia": "Base", "nome": "Total",
                        "dax": "Total = SUM('fato'[sumiu])",
                        "responde": "r", "formato": "Número",
                        "dependencias": "", "exemplo": "", "armadilha": "",
                        "status": "oficial", "tabela": "fato",
                        "persona": "Diretoria"}]}
    with pytest.raises(ValueError, match="reprovado"):
        escrever_dicionario(cat, tmp_path, "x", modelo={"fato": ["valor"]})
    assert not list(tmp_path.iterdir())


def test_gerar_dicionario_dax_sql_escreve_onde_html_promete(tmp_path):
    arquivos = gerar_dicionario_dax_sql("loja", _gold_estrela(), tmp_path)
    assert arquivos["md"].name == "loja_dicionario_dax.md"
    assert arquivos["dax"].name == "loja_medidas.dax"
    assert "SUM('fato_vendas'[nota])" not in arquivos["dax"].read_text(
        encoding="utf-8")
    assert "marque como Tabela de Datas" in arquivos["md"].read_text(
        encoding="utf-8")


def test_html_estrela_usa_mesmo_catalogo_dos_arquivos(tmp_path):
    import pandas as pd

    gold = _gold_estrela()
    contexto = {
        "nome": "loja", "projeto": {"descricao": "", "modelo": {}},
        "dims": {"dim_clientes": pd.DataFrame({"sk_clientes": [1], "cidade": ["SP"]})},
        "fatos": {"fato_vendas": pd.DataFrame({"sk_id": [1]})},
        "calendario": pd.DataFrame(), "_gold_info": gold,
        "_modelo_analitico": "estrela", "_pasta_modelo": str(tmp_path / "modelo"),
    }
    caminho = escrever_star_schema_html(contexto, tmp_path / "loja_star_schema.html")
    html = caminho.read_text(encoding="utf-8")
    dados = json.loads(re.search(r"const D = (\{.*?\});\n", html, re.S).group(1))
    esperado = montar_catalogo_sql("loja", gold)
    assert [m["nome"] for m in dados["dax"]["medidas"]] == \
        [m["nome"] for m in esperado["medidas"]]
    assert dados["relacoes"][0]["cardinalidade"] == "muitos_para_um"
    assert dados["relacoes"][0]["ativa"] is True


# ---------------------------------------------------------------- relacional
def _engine_relacional(tmp_path):
    """SQLite não serve (Gold é PostgreSQL); usa o PG local se houver."""
    import os

    url = os.environ.get("PG_TESTE_URL")
    if not url:
        pytest.skip("PG_TESTE_URL nao definido (PostgreSQL real local)")
    return create_engine(url)


def _info(nome, colunas, pks=None, fks=None, uniques=None):
    return InfoTabela(
        schema="origem", nome=nome, linhas_estimadas=0, tamanho_mb=0,
        pks=pks or [], fks=fks or [], uniques=uniques or [],
        colunas=[InfoColuna(c, "integer", True) for c in colunas])


def _preparar_silver(engine, schema_silver, tabelas):
    with engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_silver}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_silver}"'))
        for nome, (ddl, inserts) in tabelas.items():
            conn.execute(text(f'CREATE TABLE "{schema_silver}"."{nome}" ({ddl})'))
            for valores in inserts:
                conn.execute(text(
                    f'INSERT INTO "{schema_silver}"."{nome}" VALUES ({valores})'))


def test_relacional_pk_fk_composta_role_playing_auto_e_lgpd(tmp_path):
    engine = _engine_relacional(tmp_path)
    silver, gold_stg = "silver_rel_teste", "gold_rel_teste_stg"
    _preparar_silver(engine, silver, {
        "lojas": ("loja_id int, codigo text, nome text",
                  ["1, 'A', 'Loja A'", "2, 'B', 'Loja B'"]),
        "funcionarios": (
            "func_id int, gerente_id int, email text, salario numeric",
            ["1, NULL, 'a@x', 100", "2, 1, 'b@x', 200", "3, 1, 'c@x', 300"]),
        "vendas": (
            "venda_id int, loja_id int, loja_codigo text, vendedor_id int, "
            "gerente_id int, valor numeric, nota numeric",
            ["1, 1, 'A', 2, 1, 50, 5", "2, 2, 'B', 3, 1, 70, 4",
             "3, 99, 'Z', 2, 1, 10, 3"]),  # órfã composta de propósito
        "contatos": ("contato_id int, func_email text",
                     ["1, 'a@x'"]),
    })
    infos = [
        _info("lojas", ["loja_id", "codigo", "nome"], pks=["loja_id"],
              uniques=[["loja_id", "codigo"]]),
        _info("funcionarios", ["func_id", "gerente_id", "email", "salario"],
              pks=["func_id"], uniques=[["email"]],
              fks=[{"tabela_origem": "funcionarios", "coluna_origem": "gerente_id",
                    "tabela_destino": "funcionarios", "coluna_destino": "func_id",
                    "constraint": "fk_func_gerente", "posicao": 0}]),
        _info("vendas", ["venda_id", "loja_id", "loja_codigo", "vendedor_id",
                         "gerente_id", "valor", "nota"],
              pks=["venda_id"],
              fks=[
                  {"tabela_origem": "vendas", "coluna_origem": "loja_id",
                   "tabela_destino": "lojas", "coluna_destino": "loja_id",
                   "constraint": "fk_vendas_loja", "posicao": 0},
                  {"tabela_origem": "vendas", "coluna_origem": "loja_codigo",
                   "tabela_destino": "lojas", "coluna_destino": "codigo",
                   "constraint": "fk_vendas_loja", "posicao": 1},
                  {"tabela_origem": "vendas", "coluna_origem": "vendedor_id",
                   "tabela_destino": "funcionarios", "coluna_destino": "func_id",
                   "constraint": "fk_vendas_vendedor", "posicao": 0},
                  {"tabela_origem": "vendas", "coluna_origem": "gerente_id",
                   "tabela_destino": "funcionarios", "coluna_destino": "func_id",
                   "constraint": "fk_vendas_gerente", "posicao": 0},
              ]),
        _info("contatos", ["contato_id", "func_email"], pks=["contato_id"],
              fks=[{"tabela_origem": "contatos", "coluna_origem": "func_email",
                    "tabela_destino": "funcionarios", "coluna_destino": "email",
                    "constraint": "fk_contatos_email", "posicao": 0}]),
    ]
    regras = {
        "vendas": {"chave": "venda_id", "colunas": {
            "valor": {"uso_analitico": "medida", "semantica": "valor_monetario",
                      "classificacao": "INTERNO"},
            "nota": {"uso_analitico": "medida", "semantica": "valor_numerico",
                     "classificacao": "INTERNO"}}},
        "funcionarios": {"chave": "func_id", "colunas": {
            "email": {"uso_analitico": "sensivel", "semantica": "pessoa",
                      "classificacao": "DADO_PESSOAL"}}},
    }
    cfg = {"modelo_analitico": "relacional", "schema_silver": silver,
           "schema_gold": "gold_rel_teste", "schema_gold_staging": gold_stg,
           "regras_tabelas": regras, "relacionamentos": []}
    gold = construir_gold_staging(engine, infos, cfg)
    try:
        assert conferir_modelo_publicado(engine, gold) == []
        rels = {(r["fato"], r["papel"]): r for r in gold["relacionamentos"]}
        composta = rels[("vendas", "loja_id_loja_codigo")]
        assert composta["colunas_fato"] == ["loja_id", "loja_codigo"]
        assert composta["cardinalidade"] == "muitos_para_um"
        assert composta["orfaos"] == 1
        assert composta["constraint_publicada"] is False  # órfã barra FK real
        vendedor = rels[("vendas", "vendedor_id")]
        gerente = rels[("vendas", "gerente_id")]
        assert vendedor["constraint_publicada"] is True
        assert vendedor["ativa"] is True and gerente["ativa"] is False
        assert "USERELATIONSHIP" in gerente["motivo_inativa"]
        auto = rels[("funcionarios", "gerente_id")]
        assert auto["auto_relacionamento"] is True and auto["ativa"] is False
        assert auto["constraint_publicada"] is True
        # relação cortada por LGPD registrada, não some
        assert any("LGPD" in r["motivo"]
                   for r in gold["relacionamentos_nao_publicados"])
        assert gold["tabelas"]["lojas"]["pk"] == ["loja_id"]
        assert ["loja_id", "codigo"] in gold["tabelas"]["lojas"]["uniques"]
        assert gold["tabelas"]["vendas"]["medidas"] == {
            "valor": "soma", "nota": "media"}
        # guia: schema Gold, tipos, cardinalidade, DAX declarado
        contexto = {"nome": "rel", "_gold_info": gold,
                    "_modelo_analitico": "relacional",
                    "_pasta_modelo": "02_gold/modelo"}
        guia = escrever_guia_modelagem_relacional(
            contexto, tmp_path / "rel_guia_modelagem.html")
        html = guia.read_text(encoding="utf-8")
        assert "gold_rel_teste" in html and "Muitos para um" in html
        assert "rel_medidas.dax" in html and "LGPD" in html
        assert "numeric" in html
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{gold_stg}" CASCADE'))
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{silver}" CASCADE'))
        engine.dispose()


def test_catalogo_agrupa_fk_composta(tmp_path):
    engine = _engine_relacional(tmp_path)
    with engine.begin() as conn:
        conn.execute(text('DROP SCHEMA IF EXISTS "origem_fk_teste" CASCADE'))
        conn.execute(text('CREATE SCHEMA "origem_fk_teste"'))
        conn.execute(text(
            'CREATE TABLE "origem_fk_teste".pai (a int, b text, '
            'PRIMARY KEY (a, b), UNIQUE (b))'))
        conn.execute(text(
            'CREATE TABLE "origem_fk_teste".filho (id int PRIMARY KEY, '
            'pa int, pb text, CONSTRAINT fk_filho_pai '
            'FOREIGN KEY (pa, pb) REFERENCES "origem_fk_teste".pai (a, b))'))
    try:
        infos = inspecionar_tabelas(
            engine, "origem_fk_teste",
            [{"nome": "pai"}, {"nome": "filho"}])
        filho = next(i for i in infos if i.nome == "filho")
        pai = next(i for i in infos if i.nome == "pai")
        assert pai.pks == ["a", "b"] and pai.uniques == [["b"]]
        assert [(f["constraint"], f["coluna_origem"], f["coluna_destino"],
                 f["posicao"]) for f in filho.fks] == [
            ("fk_filho_pai", "pa", "a", 0), ("fk_filho_pai", "pb", "b", 1)]
    finally:
        with engine.begin() as conn:
            conn.execute(text('DROP SCHEMA IF EXISTS "origem_fk_teste" CASCADE'))
        engine.dispose()
