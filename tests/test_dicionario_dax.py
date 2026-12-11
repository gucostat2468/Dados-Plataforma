"""Dicionário DAX: catálogo completo do modelo, sem inventar coluna nem regra."""

import pandas as pd

from motor_lake.dicionario_dax import (
    montar_catalogo, montar_catalogo_sql, renderizar_dax, renderizar_md,
    validar_catalogo, escrever_dicionario,
)


def _ecommerce():
    projeto = {
        "modelo": {
            "dimensoes": {
                "dim_produto": {"chave": "sku", "atributos": ["produto", "categoria"]},
                "dim_local": {"chave": ["uf", "cidade"], "atributos": []},
            },
            "fatos": {
                "fato_vendas": {
                    "grao": ["pedido_id", "item"], "data": "data_pedido",
                    "dimensoes": ["dim_produto", "dim_local"],
                    "medidas": ["quantidade", "valor_total", "avaliacao"],
                },
            },
        },
        "ml": {"serie": {"tabela": "fato_vendas", "valor": "valor_total"}},
    }
    dims = {
        "dim_produto": pd.DataFrame({"sk_produto": [-1, 1, 2], "produto": ["Não informado", "Notebook", "Mouse"],
                                     "categoria": ["-", "Info", "Info"]}),
        "dim_local": pd.DataFrame({"sk_local": [-1, 1], "uf": ["-", "SP"], "cidade": ["-", "São Paulo"]}),
    }
    fatos = {"fato_vendas": pd.DataFrame({
        "pedido_id": [1, 1, 2], "item": [1, 2, 1],
        "data": pd.to_datetime(["2026-01-05", "2026-01-05", "2026-02-01"]),
        "sk_produto": [1, 2, -1], "sk_local": [1, 1, 1],
        "quantidade": [1, 2, 1], "valor_total": [100.0, 50.0, 200.0], "avaliacao": [5, 4, 3],
    })}
    calendario = pd.DataFrame({"data": pd.date_range("2026-01-01", periods=90)})
    return projeto, dims, fatos, calendario


def _modelo(dims, fatos, calendario):
    modelo = {n: list(df.columns) for n, df in {**dims, **fatos}.items()}
    modelo["dim_calendario"] = list(calendario.columns)
    return modelo


def test_catalogo_ecommerce_familias_e_referencias_validas():
    projeto, dims, fatos, calendario = _ecommerce()
    cat = montar_catalogo("loja", projeto, dims, fatos, calendario)
    assert validar_catalogo(cat, _modelo(dims, fatos, calendario)) == []
    familias = set(cat["contagem_por_familia"])
    assert {"Base", "Participação e concentração", "Tempo", "Dimensões", "Qualidade"} <= familias
    nomes = [m["nome"] for m in cat["medidas"]]
    assert len(nomes) == len(set(nomes))
    assert any("Ranking" in n and "Produto" in n for n in nomes)
    assert any("média móvel 12" in n for n in nomes)
    assert any("SAMEPERIODLASTYEAR" in m["dax"] for m in cat["medidas"])
    # toda medida oficial explica em linguagem simples e traz armadilha
    assert all(m["responde"] and m["armadilha"] and m["exemplo"] for m in cat["medidas"])


def test_sem_meta_declarada_sugestao_nao_vira_oficial_nem_entra_no_dax():
    projeto, dims, fatos, calendario = _ecommerce()
    cat = montar_catalogo("loja", projeto, dims, fatos, calendario)
    sugestoes = [m for m in cat["medidas"] if m["status"] != "oficial"]
    assert sugestoes  # meta e ML sem tabela de previsão
    assert all(m["nome"] not in renderizar_dax(cat) or "SUGESTÃO" not in m["dax"]
               for m in sugestoes)
    assert "SUGESTÃO A CONFIRMAR" in renderizar_md(cat)


def test_meta_declarada_vira_oficial_com_atingimento():
    projeto, dims, fatos, calendario = _ecommerce()
    projeto["analise"] = {"metas": {"Total Valor total (Vendas)": 100000}}
    cat = montar_catalogo("loja", projeto, dims, fatos, calendario)
    meta = [m for m in cat["medidas"] if m["nome"].startswith("Meta Total")]
    assert meta and meta[0]["status"] == "oficial" and "100000" in meta[0]["dax"]
    assert any(m["nome"].startswith("Atingimento") for m in cat["medidas"])


def test_fluxo_rh_gera_turnover_e_quadro():
    projeto = {
        "modelo": {"dimensoes": {"dim_departamento": {"chave": "departamento"}},
                   "fatos": {"fato_funcionarios": {"grao": ["matricula"], "data": "admissao",
                                                   "dimensoes": ["dim_departamento"],
                                                   "medidas": ["salario"]}}},
        "analise": {"fluxo": {"tabela": "colaboradores", "entrada": "admissao",
                              "saida": "desligamento", "rotulo_entrada": "Admitidos",
                              "rotulo_saida": "Demitidos"}},
    }
    dims = {"dim_departamento": pd.DataFrame({"sk_departamento": [-1, 1], "departamento": ["-", "Vendas"]})}
    fatos = {"fato_funcionarios": pd.DataFrame({
        "matricula": [1, 2], "data": pd.to_datetime(["2024-01-10", "2024-02-01"]),
        "admissao": pd.to_datetime(["2024-01-10", "2024-02-01"]),
        "desligamento": pd.to_datetime([None, "2025-03-01"]),
        "sk_departamento": [1, 1], "salario": [5000.0, 6000.0],
    })}
    calendario = pd.DataFrame({"data": pd.date_range("2024-01-01", periods=730)})
    cat = montar_catalogo("rh", projeto, dims, fatos, calendario)
    nomes = [m["nome"] for m in cat["medidas"]]
    assert {"Admitidos", "Demitidos", "Saldo do fluxo", "Quadro no fim do período",
            "Rotatividade (turnover) %", "Tempo médio de casa (anos)"} <= set(nomes)
    assert validar_catalogo(cat, _modelo(dims, fatos, calendario)) == []


def test_catalogo_sql_e_arquivos(tmp_path):
    gold_info = {
        "tabelas": {
            "dim_clientes": {"tipo": "DIM", "linhas": 51, "pk": "sk_clientes",
                             "colunas": ["sk_clientes", "cidade", "uf"]},
            "dim_calendario": {"tipo": "DIM", "linhas": 365, "pk": "data", "colunas": ["data", "ano", "mes"]},
            "fato_vendas": {"tipo": "FATO", "linhas": 300, "pk": "sk_id", "coluna_data": "data",
                            "chave_negocio": ["pedido_id"],
                            "colunas": ["sk_id", "sk_clientes", "data", "pedido_id", "quantidade", "valor_bruto"]},
        },
        "relacionamentos": [
            {"fato": "fato_vendas", "coluna_fato": "sk_clientes", "dim": "dim_clientes",
             "coluna_dim": "sk_clientes", "orfaos": 0},
            {"fato": "fato_vendas", "coluna_fato": "data", "dim": "dim_calendario",
             "coluna_dim": "data", "orfaos": 0},
        ],
    }
    cat = montar_catalogo_sql("loja_sql", gold_info)
    modelo = {n: m["colunas"] for n, m in gold_info["tabelas"].items()}
    assert validar_catalogo(cat, modelo) == []
    assert cat["oficiais"] > 20
    arquivos = escrever_dicionario(cat, tmp_path, "loja_sql")
    assert arquivos["md"].exists() and "Dicionário DAX" in arquivos["md"].read_text(encoding="utf-8")
    assert arquivos["dax"].exists() and "SUM('fato_vendas'[valor_bruto])" in arquivos["dax"].read_text(encoding="utf-8")


def test_html_star_schema_tem_aba_dicionario_dax_com_busca():
    from motor_lake.star_schema_html import escrever_star_schema_html
    projeto, dims, fatos, calendario = _ecommerce()
    contexto = {"nome": "loja", "projeto": projeto, "dims": dims, "fatos": fatos,
                "calendario": calendario, "silver": {}}
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        caminho = escrever_star_schema_html(contexto, Path(tmp) / "loja_star_schema.html")
        html = caminho.read_text(encoding="utf-8")
    assert "Dicionário DAX" in html and "dax-busca" in html and "dax-familia" in html
    assert "Copiar DAX" in html and "Ranking" in html
