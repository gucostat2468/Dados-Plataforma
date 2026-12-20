"""Ponte M:N e papéis de dimensão no HTML/DAX/guia (frente HTML).

O #51 publicou ponte (modelo.pontes) e papel de dimensão
(papeis_dimensao, sk_<dim>_<papel>) na esteira de arquivos, mas o
star schema HTML e o dicionário DAX não mostravam nenhum dos dois:
quem replicava o modelo pela página criava o Power BI sem a ponte
(somar o fato direto duplicaria) e sem a relação do papel (ou com
duas relações ativas, que o Power BI recusa como ambígua).
Snowflake em arquivos continua reprovado nomeado, não implementado.
"""
import copy

import pandas as pd
import pytest

from motor_lake.dicionario_dax import montar_catalogo
from motor_lake.garantia_entregas import conferir_ponte_papeis
from motor_lake.star_schema_html import (escrever_star_schema_html,
                                         montar_modelo,
                                         validar_html_vs_publicado)


def _projeto(peso="peso"):
    ponte = {"tabela": "ped_cat", "fato": "fato_pedido",
             "dimensao": "dim_categoria",
             "coluna_dimensao": "categoria"}
    if peso:
        ponte["peso"] = peso
    return {"modelo": {
        "dimensoes": {"dim_cidade": {"chave": "cidade"},
                      "dim_categoria": {"chave": "categoria"}},
        "fatos": {"fato_pedido": {
            "tabela": "pedidos", "grao": "pedido_id",
            "dimensoes": ["dim_cidade"], "medidas": {"valor": "soma"},
            "data": "data_pedido",
            "papeis_dimensao": [{"dimensao": "dim_cidade",
                                 "papel": "destino",
                                 "coluna": "cidade_destino"}]}},
        "pontes": {"ponte_pedido_categoria": ponte}}}


def _contexto(peso="peso"):
    dims = {
        "dim_cidade": pd.DataFrame({
            "sk_cidade": [-1, 1, 2],
            "cidade": ["Não informado", "SP", "RJ"]}),
        "dim_categoria": pd.DataFrame({
            "sk_categoria": [-1, 1, 2],
            "categoria": ["Não informado", "Livro", "Jogo"]})}
    fatos = {"fato_pedido": pd.DataFrame({
        "pedido_id": [1, 2, 3, 4], "sk_cidade": [1, 2, -1, 1],
        "sk_cidade_destino": [2, -1, 1, 2],
        "data": pd.to_datetime(["2025-01-01", "2025-01-02",
                                "2025-01-03", "2025-01-04"]),
        "valor": [10.0, 20.0, 30.0, 40.0]})}
    ponte = {"pedido_id": [1, 1, 2, 3],
             "sk_categoria": [1, 2, 1, -1]}
    if peso:
        ponte["peso"] = [0.5, 0.5, 1.0, 1.0]
    pontes = {"ponte_pedido_categoria": pd.DataFrame(ponte)}
    calendario = pd.DataFrame(
        {"data": pd.date_range("2025-01-01", "2025-01-04")})
    return {"nome": "loja", "projeto": _projeto(peso), "dims": dims,
            "fatos": fatos, "pontes": pontes,
            "calendario": calendario, "silver": {}}


def test_html_ponte_fato_ponte_dimensao_com_peso_e_orfa():
    ctx = _contexto()
    modelo = montar_modelo(ctx)
    tabelas = {t["nome"]: t for t in modelo["tabelas"]}
    ponte = tabelas["ponte_pedido_categoria"]
    assert ponte["tipo"] == "ponte"
    assert ponte["linhas_publicadas"] == 4
    assert ponte["ponte"] == {"fato": "fato_pedido",
                              "dimensao": "dim_categoria",
                              "peso": "peso", "orfas": 1}
    rels = {(r["fato"], r["dim"], r["tipo_relacao"]): r
            for r in modelo["relacoes"]}
    fato_ponte = rels[("fato_pedido", "ponte_pedido_categoria",
                       "fato_ponte")]
    # pedido 4 não tem linha na ponte: sem par contado
    assert fato_ponte["sem_par"] == 1
    assert fato_ponte["ativa"] is True
    assert "bidirecional" in fato_ponte["instrucao"]
    ponte_dim = rels[("ponte_pedido_categoria", "dim_categoria",
                      "ponte_dimensao")]
    assert ponte_dim["sem_par"] == 1  # órfã no -1
    assert "peso" in ponte_dim["instrucao"]
    assert validar_html_vs_publicado(modelo, ctx) == []


def test_html_papel_dimensao_relacao_nomeada_inativa():
    ctx = _contexto()
    modelo = montar_modelo(ctx)
    papel = [r for r in modelo["relacoes"]
             if r["tipo_relacao"] == "papel_dimensao"]
    assert len(papel) == 1
    r = papel[0]
    assert (r["fato"], r["col_fato"], r["dim"], r["col_dim"],
            r["papel"]) == ("fato_pedido", "sk_cidade_destino",
                            "dim_cidade", "sk_cidade", "destino")
    # já existe ligação ativa com dim_cidade: papel entra inativo
    assert r["ativa"] is False
    assert r["sem_par"] == 1
    assert "USERELATIONSHIP" in r["instrucao"]
    assert validar_html_vs_publicado(modelo, ctx) == []


def test_html_papel_unico_eh_relacao_ativa():
    ctx = _contexto()
    ctx["projeto"]["modelo"]["fatos"]["fato_pedido"]["dimensoes"] = []
    modelo = montar_modelo(ctx)
    papel = [r for r in modelo["relacoes"]
             if r["tipo_relacao"] == "papel_dimensao"][0]
    assert papel["ativa"] is True
    assert validar_html_vs_publicado(modelo, ctx) == []


def test_trava_html_reprova_ponte_ou_papel_fora_da_pagina():
    ctx = _contexto()
    modelo = montar_modelo(ctx)
    sem_ponte = copy.deepcopy(modelo)
    sem_ponte["tabelas"] = [t for t in sem_ponte["tabelas"]
                            if t["tipo"] != "ponte"]
    sem_ponte["relacoes"] = [
        r for r in sem_ponte["relacoes"]
        if "ponte" not in r["tipo_relacao"]]
    problemas = validar_html_vs_publicado(sem_ponte, ctx)
    assert any("pontes M:N declaradas" in p for p in problemas)
    sem_papel = copy.deepcopy(modelo)
    sem_papel["relacoes"] = [
        r for r in sem_papel["relacoes"]
        if r["tipo_relacao"] != "papel_dimensao"]
    problemas = validar_html_vs_publicado(sem_papel, ctx)
    assert any("papéis de dimensão declarados" in p
               for p in problemas)


def test_ponte_declarada_sem_publicar_reprova_geracao():
    ctx = _contexto()
    ctx["pontes"] = {}
    with pytest.raises(ValueError, match="pontes M:N declaradas"):
        montar_modelo(ctx)


def test_html_pagina_mostra_ponte_papel_e_medidas(tmp_path):
    ctx = _contexto()
    texto = escrever_star_schema_html(
        ctx, tmp_path / "loja_star_schema.html").read_text(
            encoding="utf-8")
    for termo in ("ponte_pedido_categoria", "Ponte M:N",
                  "sk_cidade_destino", "USERELATIONSHIP",
                  "ponderado por categoria"):
        assert termo in texto


def test_dax_papel_userelationship_e_ponte_ponderada():
    ctx = _contexto()
    catalogo = montar_catalogo(
        "loja", ctx["projeto"], ctx["dims"], ctx["fatos"],
        ctx["calendario"], pontes=ctx["pontes"])
    oficiais = {m["nome"]: m for m in catalogo["medidas"]
                if m["status"] == "oficial"}
    papel = [m for m in oficiais.values()
             if "USERELATIONSHIP" in m["dax"]
             and "sk_cidade_destino" in m["dax"]]
    assert len(papel) == 1
    ponderada = [m for m in oficiais.values()
                 if "ponderado" in m["nome"]]
    assert len(ponderada) == 1
    assert "'ponte_pedido_categoria'[peso]" in ponderada[0]["dax"]
    assert "TREATAS" in ponderada[0]["dax"]
    assert any("% órfã" in nome for nome in oficiais)
    assert any("Peso total" in nome for nome in oficiais)
    modelo = {n: [str(c) for c in df.columns]
              for n, df in {**ctx["dims"], **ctx["fatos"],
                            **ctx["pontes"]}.items()}
    assert conferir_ponte_papeis(catalogo, ctx["projeto"],
                                 modelo) == []


def test_dax_ponte_sem_peso_usa_treatas():
    ctx = _contexto(peso=None)
    catalogo = montar_catalogo(
        "loja", ctx["projeto"], ctx["dims"], ctx["fatos"],
        ctx["calendario"], pontes=ctx["pontes"])
    via = [m for m in catalogo["medidas"]
           if m["status"] == "oficial" and "TREATAS" in m["dax"]]
    assert len(via) == 1
    assert "TREATAS(VALUES('ponte_pedido_categoria'[pedido_id])" \
        in via[0]["dax"]


def test_garantia_reprova_catalogo_sem_ponte_papel():
    ctx = _contexto()
    catalogo = montar_catalogo(
        "loja", ctx["projeto"], ctx["dims"], ctx["fatos"],
        ctx["calendario"], pontes=ctx["pontes"])
    mutilado = copy.deepcopy(catalogo)
    mutilado["medidas"] = [
        m for m in mutilado["medidas"]
        if "ponte_pedido_categoria" not in m["dax"]
        and "sk_cidade_destino" not in m["dax"]]
    modelo = {n: [str(c) for c in df.columns]
              for n, df in {**ctx["dims"], **ctx["fatos"],
                            **ctx["pontes"]}.items()}
    problemas = conferir_ponte_papeis(mutilado, ctx["projeto"],
                                      modelo)
    assert any("ponte M:N" in p for p in problemas)
    assert any("USERELATIONSHIP" in p for p in problemas)


def test_guia_mostra_ponte_e_papel(tmp_path):
    from motor_lake.guia_modelo import gerar_guia
    ctx = _contexto()
    caminho = gerar_guia("loja", ctx["projeto"], ctx["dims"],
                         ctx["fatos"], ctx["calendario"], {},
                         tmp_path, tmp_path / "loja_guia_power_bi.md",
                         pontes=ctx["pontes"])
    texto = caminho.read_text(encoding="utf-8")
    assert "Ponte M:N `ponte_pedido_categoria`" in texto
    assert "sk_cidade_destino" in texto
    assert "INATIVA" in texto
    assert "órfã" in texto


def test_snowflake_arquivos_continua_reprovado_nomeado():
    from motor_lake.validacao_config import validar_projetos
    projeto = {"p": {
        "tabelas": {"vendas": {"arquivos": "v.csv",
                               "chave": "pedido",
                               "colunas": {
                                   "pedido": {"tipo": "inteiro"}}}},
        "modelo": {"dimensoes": {}, "fatos": {},
                   "snowflake": {"dim_a": "dim_b"}}}}
    problemas = validar_projetos(projeto)
    assert any("snowflake" in p and "não é" in p
               and "arquivos" in p for p in problemas), problemas
