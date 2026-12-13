"""Regressao da analise de modelos (2026-12-13): HTML fiel e completo.

Achados da esteira de arquivos (e SQL onde o mesmo gerador serve):
- data de papel gerava medida oficial USERELATIONSHIP, mas o HTML nao
  listava a relacao inativa para criar e ainda dizia que tracejada/
  inativa = ligacao errada;
- RLS, hierarquias e particoes declarados so existiam no guia .md:
  replicar pela pagina perdia a seguranca em silencio, e tabela
  particionada apontava para um .parquet inexistente (pasta Hive);
- sem "Nao resumir" para numerico de dimensao, sem ocultar sk da
  dimensao, dimensao desconectada sem aviso, percentual de orfas
  acima de 100% (mesma linha contada por dimensao) e chave nula sem
  contar, linhas de dimensao sem o membro -1 explicito e calendario
  com amplitude > 40 anos (buracos) mandando marcar tabela de datas.
"""
import copy

import pandas as pd
import pytest

from motor_lake.motor import construir_calendario, construir_fato
from motor_lake.star_schema_html import (escrever_star_schema_html,
                                         montar_modelo,
                                         validar_html_vs_publicado)


def _contexto(calendario=None):
    if calendario is None:
        calendario, _ = construir_calendario(
            pd.Series(pd.to_datetime(["2026-01-01", "2026-02-01"])), [])
    projeto = {
        "modelo": {
            "fatos": {"fato_vendas": {
                "grao": ["pedido"], "data": "data_pedido",
                "datas_papel": ["data_entrega"],
                "dimensoes": ["dim_loja"],
                "medidas": {"valor": "soma"}}},
            "dimensoes": {"dim_loja": {"chave": ["loja"]},
                          "dim_segmento": {"chave": ["segmento"]}},
            "hierarquias": {"geo": {"tabela": "dim_loja",
                                    "niveis": ["regiao", "loja"]}},
            "particoes": {"fato_vendas": ["ano"]},
            "incremental": {"fato_vendas": {
                "coluna_data": "data",
                "arquivar": {"quantidade": 3, "unidade": "anos"},
                "atualizar": {"quantidade": 1, "unidade": "meses"}}},
        },
        "seguranca": {"papeis": {"gerente_sul": {"filtros": [
            {"tabela": "dim_loja", "coluna": "regiao",
             "valores": ["Sul"]}]}}},
    }
    dims = {
        "dim_loja": pd.DataFrame({
            "sk_loja": [-1, 1], "loja": ["Não informado", "Centro"],
            "regiao": ["Não informado", "Sul"],
            "preco_tabela": [None, 10.0]}),
        "dim_segmento": pd.DataFrame({
            "sk_segmento": [-1, 1],
            "segmento": ["Não informado", "Varejo"]}),
    }
    fatos = {"fato_vendas": pd.DataFrame({
        "pedido": [1, 2], "sk_loja": [1, -1],
        "data": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "data_entrega": pd.to_datetime(["2026-01-05", None]),
        "valor": [10.0, 20.0]})}
    return {"nome": "loja", "projeto": projeto, "dims": dims,
            "fatos": fatos, "calendario": calendario, "silver": {}}


def test_relacao_inativa_de_papel_listada_com_userelationship(tmp_path):
    ctx = _contexto()
    modelo = montar_modelo(ctx)
    inativas = [r for r in modelo["relacoes"] if r["ativa"] is False]
    assert [(r["fato"], r["col_fato"], r["dim"], r["col_dim"])
            for r in inativas] == [
                ("fato_vendas", "data_entrega", "dim_calendario", "data")]
    # data de papel nula conta como sem par, uma vez por linha
    assert inativas[0]["sem_par"] == 1 and inativas[0]["pct"] == 0.5
    html = escrever_star_schema_html(
        ctx, tmp_path / "loja_star_schema.html")
    texto = open(html, encoding="utf-8").read()
    assert "INATIVA" in texto and "USERELATIONSHIP" in texto
    assert "tracejada é o esperado" in texto
    # o texto errado sumiu: tracejada/inativa nao e ligacao errada
    assert "criar uma linha tracejada (inativa), algo foi ligado errado" \
        not in texto
    assert 'stroke-dasharray="7 5"' in texto


def test_rls_hierarquia_particao_declarados_no_html(tmp_path):
    ctx = _contexto()
    modelo = montar_modelo(ctx)
    assert [p["nome"] for p in modelo["seguranca"]["papeis"]] == [
        "gerente_sul"]
    assert "Sul" in modelo["seguranca"]["papeis"][0]["filtros_dax"][
        "dim_loja"]
    assert [h["nome"] for h in modelo["hierarquias"]["hierarquias"]] \
        == ["geo"]
    assert modelo["particoes"] == {"fato_vendas": ["ano"]}
    assert modelo["incremental"]["tabelas"][0]["fato"] == "fato_vendas"
    texto = open(escrever_star_schema_html(
        ctx, tmp_path / "loja_star_schema.html"),
        encoding="utf-8").read()
    for termo in ("gerente_sul", "Gerenciar funções", "geo",
                  "Nova hierarquia", "RangeStart", "pasta Hive"):
        assert termo in texto
    # particionada importa da pasta Hive real, nunca do .parquet
    fato = next(t for t in modelo["tabelas"]
                if t["nome"] == "fato_vendas")
    assert fato["importacao"] == {"tipo": "pasta_hive",
                                  "pasta": "fato_vendas",
                                  "colunas_particao": ["ano"]}


def test_ausencia_de_rls_hierarquia_particao_declarada_na_pagina(tmp_path):
    ctx = _contexto()
    ctx["projeto"] = {"modelo": ctx["projeto"]["modelo"]}
    for chave in ("hierarquias", "particoes", "incremental"):
        ctx["projeto"]["modelo"].pop(chave)
    modelo = montar_modelo(ctx)
    assert modelo["seguranca"]["declarada"] is False
    assert modelo["hierarquias"]["declaradas"] is False
    texto = open(escrever_star_schema_html(
        ctx, tmp_path / "loja_star_schema.html"),
        encoding="utf-8").read()
    assert "Nenhum papel de segurança declarado" in texto
    assert "Nenhuma hierarquia/drillthrough declarado" in texto
    assert "Nenhuma partição declarada" in texto


def test_nao_resumir_ocultar_sk_desconectada_e_membro_menos_um():
    modelo = montar_modelo(_contexto())
    tabelas = {t["nome"]: t for t in modelo["tabelas"]}
    loja = {c["nome"]: c for c in tabelas["dim_loja"]["colunas"]}
    assert loja["preco_tabela"]["nao_resumir"] is True
    assert loja["sk_loja"]["ocultar"] is True
    assert loja["sk_loja"]["nao_resumir"] is False
    # membro -1 explicito: 1 membro real + linha -1 = 2 publicadas
    assert tabelas["dim_loja"]["linhas"] == 1
    assert tabelas["dim_loja"]["linhas_publicadas"] == 2
    assert tabelas["dim_loja"]["membro_desconhecido"] is True
    assert tabelas["dim_segmento"]["desconectada"] is True
    assert any("dim_segmento" in a and "DESCONECTADA" in a
               for a in modelo["avisos"])


def test_orfas_percentual_ate_100_e_chave_nula_contada():
    silver = {"vendas": pd.DataFrame({
        "pedido": [1, 2], "loja": ["X", None],
        "produto": ["Y", None], "valor": [1.0, 2.0]})}
    dims_cfg = {"dim_loja": {"chave": ["loja"]},
                "dim_produto": {"chave": ["produto"]}}
    dims = {
        "dim_loja": pd.DataFrame(
            {"sk_loja": [-1, 1], "loja": ["Não informado", "Centro"]}),
        "dim_produto": pd.DataFrame(
            {"sk_produto": [-1, 1],
             "produto": ["Não informado", "Mouse"]}),
    }
    fato, info = construir_fato(
        "fato_vendas",
        {"tabela": "vendas", "grao": ["pedido"],
         "dimensoes": ["dim_loja", "dim_produto"],
         "medidas": {"valor": "soma"}},
        silver, dims_cfg, dims)
    # 2 linhas afetadas (1 orfa nas duas dimensoes + 1 com chave
    # nula): percentual por linha distinta, nunca acima de 100%
    assert info["chaves_orfas"] == 2
    assert info["linhas_orfas"] == 1
    assert info["linhas_chave_nula"] == 1
    assert info["ocorrencias_orfas"] == 2
    assert 100 * info["chaves_orfas"] / len(fato) == 100.0


def test_calendario_mais_de_40_anos_com_buracos_nao_manda_marcar():
    calendario, _ = construir_calendario(
        pd.Series(pd.to_datetime(["1980-05-01", "2026-05-01"])), [])
    assert len(calendario) < (calendario["data"].max()
                              - calendario["data"].min()).days + 1
    modelo = montar_modelo(_contexto(calendario))
    info = modelo["calendario_info"]
    assert info["buracos"] is True and info["marcar"] is False
    assert any("NÃO deve ser marcado" in a for a in modelo["avisos"])
    # calendario continuo normal continua marcavel
    continuo, _ = construir_calendario(
        pd.Series(pd.to_datetime(["2026-01-01", "2026-02-01"])), [])
    assert montar_modelo(_contexto(continuo))[
        "calendario_info"]["marcar"] is True


def test_trava_html_vs_publicado_pega_divergencia():
    ctx = _contexto()
    modelo = montar_modelo(ctx)
    assert validar_html_vs_publicado(modelo, ctx) == []

    adulterado = copy.deepcopy(modelo)
    adulterado["tabelas"][0]["linhas_publicadas"] += 1
    assert any("linhas publicadas" in p for p in
               validar_html_vs_publicado(adulterado, ctx))

    adulterado = copy.deepcopy(modelo)
    adulterado["relacoes"] = [r for r in adulterado["relacoes"]
                              if r["ativa"]]
    assert any("relações do HTML" in p for p in
               validar_html_vs_publicado(adulterado, ctx))

    adulterado = copy.deepcopy(modelo)
    adulterado["seguranca"]["papeis"] = []
    assert any("RLS/OLS" in p for p in
               validar_html_vs_publicado(adulterado, ctx))

    adulterado = copy.deepcopy(modelo)
    for tabela in adulterado["tabelas"]:
        if tabela["nome"] == "fato_vendas":
            tabela["importacao"] = {"tipo": "arquivo",
                                    "arquivo": "fato_vendas.parquet"}
    assert any("pasta Hive" in p for p in
               validar_html_vs_publicado(adulterado, ctx))


def test_gold_sql_partes_e_calendario_menos_um():
    gold = {
        "tabelas": {
            "fato_vendas": {
                "tipo": "FATO", "linhas": 150000, "pk": "sk_id",
                "colunas": ["sk_id", "sk_loja", "valor"],
                "chave_negocio": [], "grao": "Uma venda.",
                "metadados_colunas": {
                    "valor": {"uso_analitico": "medida"}}},
            "dim_loja": {
                "tipo": "DIM", "linhas": 3, "pk": "sk_loja",
                "colunas": ["sk_loja", "loja", "preco_tabela"],
                "chave_negocio": ["loja"], "grao": "Uma loja.",
                "metadados_colunas": {}},
            "dim_calendario": {
                "tipo": "DIM", "linhas": 366, "pk": "sk_tempo",
                "colunas": ["sk_tempo", "data", "status_data"],
                "chave_negocio": None, "grao": "Um dia.",
                "metadados_colunas": {}},
        },
        "relacionamentos": [
            {"fato": "fato_vendas", "coluna_fato": "sk_loja",
             "dim": "dim_loja", "coluna_dim": "sk_loja",
             "chaves_sem_correspondencia": 10, "chaves_nulas": 5}],
        "relacionamentos_nao_publicados": [],
        "arquivos_modelo": {
            "fato_vendas": ["fato_vendas__ano=2025__part-00000.parquet",
                            "fato_vendas__ano=2026__part-00000.parquet"],
            "dim_loja": ["dim_loja.parquet"],
            "dim_calendario": ["dim_calendario.parquet"]},
    }
    amostra = pd.DataFrame({"sk_loja": [1], "loja": ["Centro"],
                            "preco_tabela": [10.0]})
    ctx = {"nome": "loja_sql", "projeto": {"modelo": {}},
           "dims": {"dim_loja": amostra},
           "fatos": {"fato_vendas": amostra},
           "calendario": pd.DataFrame(), "silver": {},
           "_gold_info": gold, "_modelo_analitico": "estrela"}
    modelo = montar_modelo(ctx)
    tabelas = {t["nome"]: t for t in modelo["tabelas"]}
    # fato em partes nao aponta para fato_vendas.parquet inexistente
    assert tabelas["fato_vendas"]["importacao"]["tipo"] == "partes"
    assert len(tabelas["fato_vendas"]["importacao"]["arquivos"]) == 2
    # -1 explicito e calendario SQL nao marcavel
    assert tabelas["dim_loja"]["linhas"] == 2
    assert tabelas["dim_loja"]["linhas_publicadas"] == 3
    assert tabelas["dim_calendario"]["linhas"] == 365
    assert modelo["calendario_info"]["marcar"] is False
    loja = {c["nome"]: c for c in tabelas["dim_loja"]["colunas"]}
    assert loja["preco_tabela"]["nao_resumir"] is True
    assert loja["sk_loja"]["ocultar"] is True
    # orfa + nula contam juntas, percentual <= 100%
    assert modelo["relacoes"][0]["sem_par"] == 15
    assert modelo["relacoes"][0]["pct"] <= 1
    with pytest.raises(ValueError, match="divergiu do modelo publicado"):
        adulterado_ctx = copy.deepcopy(ctx)
        adulterado_ctx["_gold_info"]["tabelas"]["fato_vendas"][
            "linhas"] = 1
        # sem_par (15) maior que a origem (1) reprova na trava
        montar_modelo(adulterado_ctx)
