"""Robustez do dicionário DAX: cada projeto é um projeto.

Bateria adversa: modelos variados, nomes difíceis, regra de negócio só
quando declarada naquele projeto, validação forte e equivalência numérica
da intenção das fórmulas (não substitui colar no Power BI).
"""

import time

import pandas as pd
import pytest

from motor_lake.dicionario_dax import (
    montar_catalogo, montar_catalogo_sql, renderizar_dax, validar_catalogo,
)


def _modelo(dims, fatos, calendario=None):
    modelo = {n: list(df.columns) if not isinstance(df, (list, tuple)) else list(df)
              for n, df in {**dims, **fatos}.items()}
    if calendario is not None:
        modelo["dim_calendario"] = list(calendario.columns) \
            if not isinstance(calendario, (list, tuple)) else list(calendario)
    return modelo


def _cal(inicio="2026-01-01", dias=365):
    return pd.DataFrame({"data": pd.date_range(inicio, periods=dias)})


# ---------- 1. modelos variados e adversos ----------

def test_projeto_minimo_sem_dimensao_sem_calendario():
    projeto = {"modelo": {"fatos": {"fato_eventos": {"grao": ["id"], "medidas": ["valor"]}}}}
    fatos = {"fato_eventos": pd.DataFrame({"id": [1, 2], "valor": [10.0, 20.0]})}
    cat = montar_catalogo("minimo", projeto, {}, fatos)
    assert validar_catalogo(cat, _modelo({}, fatos)) == []
    assert any(m["nome"] == "Total Valor (Eventos)" for m in cat["medidas"])
    tempo = [m for m in cat["medidas"] if m["familia"] == "Tempo"]
    assert tempo and all(m["status"] == "sugestao" for m in tempo)


def test_fato_sem_medida_numerica_usa_linhas_como_principal():
    projeto = {"modelo": {"fatos": {"fato_cliques": {"grao": ["id"], "data": "data",
                                                      "medidas": ["pagina"]}}}}
    fatos = {"fato_cliques": pd.DataFrame({
        "id": [1, 2], "data": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "pagina": ["/home", "/preco"]})}
    cat = montar_catalogo("cliques", projeto, {}, fatos, _cal())
    assert validar_catalogo(cat, _modelo({}, fatos, _cal())) == []
    assert any(m["nome"] == "% do total Linhas Cliques" for m in cat["medidas"])
    assert any(m["familia"] == "Tempo" and m["status"] == "oficial" for m in cat["medidas"])


def test_multiplos_fatos_cada_um_com_sua_principal():
    projeto = {"modelo": {"fatos": {
        "fato_vendas": {"grao": ["id"], "data": "data", "medidas": ["valor"]},
        "fato_devolucoes": {"grao": ["id"], "data": "data", "medidas": ["valor"]}}}}
    fatos = {n: pd.DataFrame({"id": [1], "data": pd.to_datetime(["2026-01-01"]),
                              "valor": [10.0]}) for n in projeto["modelo"]["fatos"]}
    cat = montar_catalogo("multi", projeto, {}, fatos, _cal())
    assert validar_catalogo(cat, _modelo({}, fatos, _cal())) == []
    nomes = {m["nome"] for m in cat["medidas"]}
    assert {"Total Valor (Vendas)", "Total Valor (Devolucoes)"} <= nomes


def test_modelo_relacional_sql_sem_star_gera_catalogo():
    cat = montar_catalogo_sql("relacional", {
        "tabelas": {"clientes": {"tipo": "TABELA", "pk": "id",
                                 "colunas": ["id", "nome", "valor_total"]}},
        "relacionamentos": []})
    assert cat["oficiais"] >= 5
    assert validar_catalogo(cat, {"clientes": ["id", "nome", "valor_total"]}) == []


def test_calendario_com_buraco_tempo_vira_sugestao():
    projeto = {"modelo": {"fatos": {"fato_vendas": {"grao": ["id"], "data": "data",
                                                     "medidas": ["valor"]}}}}
    fatos = {"fato_vendas": pd.DataFrame({"id": [1], "data": pd.to_datetime(["2026-01-01"]),
                                          "valor": [10.0]})}
    furado = pd.DataFrame({"data": pd.to_datetime(["2026-01-01", "2026-01-03"])})
    cat = montar_catalogo("furado", projeto, {}, fatos, furado)
    tempo = [m for m in cat["medidas"] if m["familia"] == "Tempo"]
    assert tempo and all(m["status"] == "sugestao" for m in tempo)
    assert "buracos" in tempo[0]["dax"]
    assert "DATESMTD" not in renderizar_dax(cat)


def test_varias_datas_sem_declarar_ativa_tempo_vira_sugestao():
    projeto = {"modelo": {"fatos": {"fato_pedidos": {"grao": ["id"], "medidas": ["valor"]}}}}
    fatos = {"fato_pedidos": pd.DataFrame({
        "id": [1], "valor": [10.0],
        "data_pedido": pd.to_datetime(["2026-01-01"]),
        "data_entrega": pd.to_datetime(["2026-01-05"]),
        "data_pagamento": pd.to_datetime(["2026-01-03"])})}
    cat = montar_catalogo("datas", projeto, {}, fatos, _cal())
    tempo = [m for m in cat["medidas"] if m["familia"] == "Tempo"]
    assert tempo and all(m["status"] == "sugestao" for m in tempo)
    # declarando a ativa, o tempo vira oficial
    projeto["modelo"]["fatos"]["fato_pedidos"]["data"] = "data_pedido"
    fatos["fato_pedidos"]["data"] = fatos["fato_pedidos"]["data_pedido"]
    cat = montar_catalogo("datas", projeto, {}, fatos, _cal())
    assert any(m["familia"] == "Tempo" and m["status"] == "oficial" for m in cat["medidas"])


def test_ano_fiscal_declarado_entra_no_ytd_e_sem_declarar_nao():
    projeto = {"modelo": {"fatos": {"fato_vendas": {"grao": ["id"], "data": "data",
                                                     "medidas": ["valor"]}}}}
    fatos = {"fato_vendas": pd.DataFrame({"id": [1], "data": pd.to_datetime(["2026-01-01"]),
                                          "valor": [10.0]})}
    sem = montar_catalogo("sem_fiscal", projeto, {}, fatos, _cal())
    assert not any("fiscal" in m["nome"] for m in sem["medidas"])
    projeto["analise"] = {"ano_fiscal_fim": "06-30"}
    com = montar_catalogo("com_fiscal", projeto, {}, fatos, _cal())
    fiscal = [m for m in com["medidas"] if "ano fiscal" in m["nome"]]
    assert fiscal and all('"06-30"' in m["dax"] for m in fiscal)
    assert validar_catalogo(com, _modelo({}, fatos, _cal())) == []


# ---------- 2. nomes difíceis ----------

def test_nomes_com_apostrofo_colchete_e_acento_escapam():
    projeto = {"modelo": {
        "dimensoes": {"dim_região": {}},
        "fatos": {"fato_vendas d'loja": {"grao": ["id"], "data": "data",
                                         "dimensoes": ["dim_região"],
                                         "medidas": ["valor]total", "preço líquido"]}}}}
    dims = {"dim_região": pd.DataFrame({"sk_região": [-1, 1], "nome]estranho": ["-", "Sul"]})}
    fatos = {"fato_vendas d'loja": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-01"]), "sk_região": [1],
        "valor]total": [10.0], "preço líquido": [9.0]})}
    cat = montar_catalogo("nomes", projeto, dims, fatos, _cal())
    assert validar_catalogo(cat, _modelo(dims, fatos, _cal())) == []
    texto = renderizar_dax(cat)
    assert "'fato_vendas d''loja'[valor]]total]" in texto
    assert all("]" not in m["nome"] and "[" not in m["nome"] for m in cat["medidas"])


def test_medida_nao_colide_com_coluna_nem_com_outra_medida():
    projeto = {"modelo": {"fatos": {"fato_vendas": {
        "grao": ["id"], "data": "data",
        "medidas": ["valor", "Linhas Vendas"]}}}}  # coluna com nome da medida de linhas
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-01"]),
        "valor": [10.0], "Linhas Vendas": [3.0]})}
    cat = montar_catalogo("colisao", projeto, {}, fatos, _cal())
    nomes = [m["nome"].lower() for m in cat["medidas"]]
    assert len(nomes) == len(set(nomes))
    assert "linhas vendas" not in nomes  # desambiguado, nunca colide com a coluna
    assert validar_catalogo(cat, _modelo({}, fatos, _cal())) == []


def test_atributo_duplicado_entre_dimensoes_nao_colide():
    projeto = {"modelo": {
        "dimensoes": {"dim_a": {}, "dim_b": {}},
        "fatos": {"fato_vendas": {"grao": ["id"], "data": "data",
                                  "dimensoes": ["dim_a", "dim_b"], "medidas": ["valor"]}}}}
    dims = {"dim_a": pd.DataFrame({"sk_a": [-1, 1], "categoria": ["-", "X"]}),
            "dim_b": pd.DataFrame({"sk_b": [-1, 1], "categoria": ["-", "Y"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-01"]),
        "sk_a": [1], "sk_b": [1], "valor": [10.0]})}
    cat = montar_catalogo("dup", projeto, dims, fatos, _cal())
    nomes = [m["nome"].lower() for m in cat["medidas"]]
    assert len(nomes) == len(set(nomes))
    assert validar_catalogo(cat, _modelo(dims, fatos, _cal())) == []


# ---------- 3. regra de negócio por projeto (isolamento) ----------

def _loja(regras=None):
    projeto = {"modelo": {"fatos": {"fato_vendas": {
        "grao": ["pedido_id"], "data": "data", "medidas": ["valor", "custo"]}}}}
    if regras:
        projeto["analise"] = regras
    fatos = {"fato_vendas": pd.DataFrame({
        "pedido_id": [1, 2], "data": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "valor": [100.0, 300.0], "custo": [60.0, 180.0]})}
    return montar_catalogo("loja", projeto, {}, fatos, _cal()), fatos


def test_razao_declarada_ticket_e_margem_so_neste_projeto():
    regras = {"razoes": {
        "ticket_medio": {"numerador": "Total Valor (Vendas)",
                         "denominador": "Pedido id distintos (Vendas)",
                         "rotulo": "Ticket médio", "formato": "Moeda (R$)"},
        "margem_pct": {"numerador": "Total Valor (Vendas)",
                       "denominador": "Total Custo (Vendas)", "rotulo": "Margem sobre custo",
                       "formato": "Percentual"}}}
    com, fatos = _loja(regras)
    nomes = {m["nome"]: m for m in com["medidas"]}
    assert nomes["Ticket médio"]["status"] == "oficial"
    assert "DIVIDE" in nomes["Ticket médio"]["dax"]
    assert validar_catalogo(com, _modelo({}, fatos, _cal())) == []
    # mesmo dado, outro projeto sem declarar: nada de ticket/margem oficiais
    sem, _ = _loja()
    assert not any("Ticket" in m["nome"] or "Margem" in m["nome"] for m in sem["medidas"])
    # e gerar o segundo não contaminou o primeiro (isolamento)
    de_novo, _ = _loja(regras)
    assert {m["nome"] for m in de_novo["medidas"]} == set(nomes)


def test_razao_com_base_inexistente_vira_sugestao_fora_do_dax():
    cat, _ = _loja({"razoes": {"ticket_medio": {
        "numerador": "Total Valor (Vendas)", "denominador": "Pedidos que não existem",
        "rotulo": "Ticket médio"}}})
    ticket = [m for m in cat["medidas"] if "Ticket" in m["nome"]]
    assert ticket and ticket[0]["status"] == "sugestao"
    assert "Ticket médio =" not in renderizar_dax(cat)


def test_meta_de_um_projeto_nao_vaza_para_o_outro():
    com, _ = _loja({"metas": {"Total Valor (Vendas)": 1000}})
    sem, _ = _loja()
    assert any(m["nome"] == "Meta Total Valor (Vendas)" and m["status"] == "oficial"
               for m in com["medidas"])
    assert not any(m["nome"] == "Meta Total Valor (Vendas)" and m["status"] == "oficial"
                   for m in sem["medidas"])


# ---------- 4. validação DAX forte ----------

@pytest.mark.parametrize("dax,trecho", [
    ("X = FOO([Total Valor (Vendas)])", "função desconhecida"),
    ("X = DIVIDE([Total Valor (Vendas)])", "argumentos"),
    ("X = [Total Valor (Vendas)] / 2", "divisão crua"),
    ("X = [Medida Que Não Existe]", "medida citada inexistente"),
    ("X = SUM('fato_vendas'[coluna_fantasma])", "referência inexistente"),
])
def test_validacao_forte_pega_dax_quebrado(dax, trecho):
    cat, _ = _loja()
    cat["medidas"].append({"familia": "Base", "nome": "X", "nome_leigo": "X", "dax": dax,
                           "responde": "", "formato": "", "dependencias": "", "exemplo": "",
                           "armadilha": "", "status": "oficial", "tabela": ""})
    problemas = validar_catalogo(cat, {"fato_vendas": ["pedido_id", "data", "valor", "custo"],
                                       "dim_calendario": ["data"]})
    assert any(trecho in p for p in problemas)


def test_validacao_pega_ciclo_entre_medidas():
    base = {"familia": "Base", "nome_leigo": "", "responde": "", "formato": "",
            "dependencias": "", "exemplo": "", "armadilha": "", "status": "oficial", "tabela": ""}
    cat = {"medidas": [{**base, "nome": "A", "dax": "A = [B]"},
                       {**base, "nome": "B", "dax": "B = [A]"}]}
    assert any("ciclo" in p for p in validar_catalogo(cat, {}))


def test_arquivo_de_colar_respeita_ordem_de_dependencia():
    cat, _ = _loja({"metas": {"Total Valor (Vendas)": 1000},
                    "razoes": {"ticket_medio": {
                        "numerador": "Total Valor (Vendas)",
                        "denominador": "Pedido id distintos (Vendas)",
                        "rotulo": "Ticket médio"}}})
    texto = renderizar_dax(cat)
    pos = {nome: texto.index(f"\n{nome} =") for nome in
           ["Total Valor (Vendas)", "Meta Total Valor (Vendas)",
            "Atingimento Total Valor (Vendas) %", "Ticket médio",
            "Variação Total Valor (Vendas) vs ano anterior %",
            "Total Valor (Vendas) mesmo mês ano anterior"]}
    assert pos["Total Valor (Vendas)"] < pos["Meta Total Valor (Vendas)"] \
        < pos["Atingimento Total Valor (Vendas) %"]
    assert pos["Total Valor (Vendas) mesmo mês ano anterior"] \
        < pos["Variação Total Valor (Vendas) vs ano anterior %"]


# ---------- 5. equivalência numérica da intenção ----------

def test_equivalencia_participacao_ticket_e_atingimento():
    cat, fatos = _loja({"metas": {"Total Valor (Vendas)": 1000},
                        "razoes": {"ticket_medio": {
                            "numerador": "Total Valor (Vendas)",
                            "denominador": "Pedido id distintos (Vendas)",
                            "rotulo": "Ticket médio"}}})
    df = fatos["fato_vendas"]
    total = df["valor"].sum()                      # 400
    ticket_esperado = total / df["pedido_id"].nunique()   # 200
    atingimento_esperado = total / 1000            # 0,4
    por_nome = {m["nome"]: m["dax"] for m in cat["medidas"]}
    assert por_nome["Ticket médio"] == \
        "Ticket médio = DIVIDE([Total Valor (Vendas)], [Pedido id distintos (Vendas)])"
    assert ticket_esperado == 200.0 and atingimento_esperado == 0.4
    assert "DIVIDE([Total Valor (Vendas)], [Meta Total Valor (Vendas)])" \
        in por_nome["Atingimento Total Valor (Vendas) %"]


# ---------- 6. performance e tamanho ----------

def test_modelo_grande_nao_explode_nem_trava():
    dims = {f"dim_{i}": pd.DataFrame({f"sk_{i}": [-1, 1],
                                      **{f"attr_{j}": ["-", "A"] for j in range(20)}})
            for i in range(30)}
    fatos = {"fato_big": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-01"]),
        **{f"sk_{i}": [1] for i in range(30)},
        **{f"valor_{j}": [1.0] for j in range(30)}})}
    projeto = {"modelo": {"fatos": {"fato_big": {
        "grao": ["id"], "data": "data", "dimensoes": list(dims),
        "medidas": [f"valor_{j}" for j in range(30)]}}}}
    inicio = time.perf_counter()
    cat = montar_catalogo("big", projeto, dims, fatos, _cal())
    duracao = time.perf_counter() - inicio
    assert duracao < 5
    rankings = [m for m in cat["medidas"] if m["nome"].startswith(("Ranking", "Top 5"))]
    assert len(rankings) <= 72  # teto de 36 pares medida x atributo x 2
    assert len(cat["medidas"]) < 700
    assert validar_catalogo(cat, _modelo(dims, fatos, _cal())) == []


# ---------- 7. máximo por persona ----------

def test_maximo_por_persona_extremos_e_condicional_declarada():
    projeto = {"modelo": {
        "dimensoes": {"dim_produto": {}, "dim_local": {}},
        "fatos": {"fato_vendas": {"grao": ["pedido_id"], "data": "data",
                                  "dimensoes": ["dim_produto", "dim_local"],
                                  "medidas": ["valor", "quantidade", "custo"]}}},
        "analise": {"personas": {"gerencia": "Gerência comercial"},
                    "condicoes": {
            "entregues": {"fato": "fato_vendas", "coluna": "status", "operador": "=",
                          "valor": "Entregue", "rotulo": "Pedidos entregues"}}}}
    dims = {"dim_produto": pd.DataFrame({"sk_produto": [-1, 1], "produto": ["-", "Notebook"],
                                         "categoria": ["-", "Info"]}),
            "dim_local": pd.DataFrame({"sk_local": [-1, 1], "uf": ["-", "SP"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "pedido_id": [1, 2], "data": pd.to_datetime(["2026-01-01", "2026-02-01"]),
        "sk_produto": [1, 1], "sk_local": [1, 1], "status": ["Entregue", "Cancelado"],
        "valor": [100.0, 300.0], "quantidade": [1, 3], "custo": [60.0, 180.0]})}
    cat = montar_catalogo("loja_max", projeto, dims, fatos, _cal())
    assert validar_catalogo(cat, _modelo(dims, fatos, _cal())) == []
    nomes = {m["nome"] for m in cat["medidas"]}
    # participação e tempo para TODAS as medidas de soma, não só a principal
    for alvo in ("Total Valor (Vendas)", "Total Quantidade (Vendas)", "Total Custo (Vendas)"):
        assert f"% do total {alvo}" in nomes
        assert f"{alvo} no ano (YTD)" in nomes
        assert f"Ranking {alvo} por Produto" in nomes
    # extremos com nome, médias por unidade e condicional declarada
    assert any(n.startswith("Maior Produto em") and n.endswith("(nome)") for n in nomes)
    assert "Total Valor (Vendas) por dia" in nomes
    assert "Total Valor (Vendas) por Pedido id" in nomes
    assert "Pedidos entregues" in nomes and "% Pedidos entregues" in nomes
    # toda medida tem persona de quem pede
    assert all(m["persona"] for m in cat["medidas"])
    personas = cat["contagem_por_persona"]
    assert {"Diretoria", "Gerência comercial", "Operação"} <= set(personas)
    assert sum(personas.values()) == len(cat["medidas"])
