"""Caça a defeitos nos pontos fracos da auditoria final.

Cada teste aqui nasceu de um defeito real encontrado atacando: consulta
declarada que escrevia, config que quebrava com traceback, path traversal
no nome do projeto, publicação que apagava a única cópia após kill, DAX
com semântica errada e dado sujo extremo virando número silencioso.
"""
import sqlite3

import pandas as pd
import pytest
from sqlalchemy import create_engine

from ingestao.leitor import ArquivoIlegivel, ler_planilha
from motor.fontes import (ConectorMongo, ConectorSQL, ErroFonte, ler_fonte,
                          problema_consulta, validar_config_fonte)
from motor_lake.dicionario_dax import (_fim_ano_fiscal, montar_catalogo,
                                       validar_catalogo)
from motor_lake.limpeza import CONVERSORES
from motor_lake.motor import PastaEmUso, processar, publicar
from motor_lake.qualidade import validar_regras
from motor_lake.validacao_config import validar_bancos, validar_projetos

TAB = {"arquivos": "*.csv", "chave": "id", "colunas": {"id": {"tipo": "inteiro"}}}


# ------------------------------------------------------------- fontes/SQL
@pytest.mark.parametrize("consulta", [
    "WITH d AS (DELETE FROM vendas RETURNING *) SELECT * FROM d",
    "SELECT * INTO copia FROM vendas",
    "SELECT 1; DROP TABLE vendas",
    "INSERT INTO vendas VALUES (1)",
    "WITH x AS (SELECT 1) UPDATE vendas SET valor = 0",
    "SELECT * FROM vendas; SELECT * FROM clientes",
])
def test_consulta_que_escreve_e_recusada(consulta):
    assert problema_consulta(consulta) is not None
    cfg = {"tipo": "postgresql", "conexao_env": "X",
           "tabelas": {"vendas": {"consulta": consulta}}}
    assert validar_config_fonte("loja", cfg)


@pytest.mark.parametrize("consulta", [
    "SELECT * FROM vendas WHERE status = 'delete; into'",
    "SELECT valor AS update_total FROM vendas -- drop table x",
    "WITH base AS (SELECT * FROM vendas) SELECT * FROM base;",
])
def test_consulta_de_leitura_com_palavra_no_texto_passa(consulta):
    assert problema_consulta(consulta) is None


def test_fonte_config_quebrada_nao_gera_traceback():
    casos = [
        {"tipo": "sqlite", "arquivo": "a.db", "tabelas": [{"papel": "FATO"}]},
        {"tipo": "sqlite", "arquivo": "a.db", "tabelas": {"t": "texto"}},
        {"tipo": "postgresql", "conexao_env": "postgresql://u:" + "senha" + "@h/db",
         "tabelas": {"t": {}}},
        {"tipo": "postgresql", "conexao_env": "X", "schema": 'a"; DROP TABLE t',
         "tabelas": {"t": {"senha": "abc"}}},
        {"tipo": "sqlite", "arquivo": "a.db", "limite_linhas": -5,
         "tabelas": {"t": {}}},
        {"tipo": "sqlite", "arquivo": "a.db", "limite_linhas": "abc",
         "tabelas": {"t": {}}},
    ]
    for cfg in casos:
        assert validar_config_fonte("x", cfg), cfg


def test_sqlite_leitura_somente_leitura_e_limite(tmp_path):
    db = tmp_path / "loja.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE vendas (id INTEGER, valor REAL)")
    con.executemany("INSERT INTO vendas VALUES (?, ?)", [(i, i * 1.5) for i in range(10)])
    con.commit(); con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(db), "limite_linhas": 3,
           "tabelas": {"vendas": {"papel": "FATO"}}}
    tabelas, _ = ler_fonte("loja", cfg)
    assert len(tabelas["vendas"]) == 3
    conector = ConectorSQL("sqlite", create_engine(f"sqlite:///{db}"))
    with pytest.raises(ErroFonte):
        conector.ler("vendas", {"consulta": "DELETE FROM vendas"})
    with pytest.raises(ErroFonte):
        conector.ler("vendas", {}, limite=0)
    conector.fechar()


def test_mongo_filtro_que_executa_codigo_e_recusado():
    cfg = {"tipo": "mongodb", "conexao_env": "MONGO_URL", "banco": "loja",
           "tabelas": {"pedidos": {"filtro": {"$where": "sleep(1000)"}}}}
    assert validar_config_fonte("loja", cfg)
    with pytest.raises(ErroFonte):
        ConectorMongo(cliente=None, banco="loja").ler(
            "pedidos", {"filtro": {"$where": "1"}})


# ---------------------------------------------------------- configuração
@pytest.mark.parametrize("projeto", [
    {"tabelas": {"t": TAB}, "modelo": ["x"]},
    {"tabelas": {"t": TAB}, "modelo": {"dimensoes": ["x"]}},
    {"tabelas": {"t": {**TAB, "derivadas": ["x"]}}},
    {"tabelas": {"t": TAB}, "relatorios": ["x"]},
    {"tabelas": {"t": TAB}, "zonas": ["x"]},
    {"tabelas": {"t": TAB}, "ml": {"serie": "x"}},
    {"tabelas": {"t": {**TAB, "chave": {"a": 1}}}},
    {"tabelas": {"t": TAB}, "analise": "x"},
    {"tabelas": {"t": TAB}, "analise": {"metas": {"Total": -100}}},
    {"tabelas": {"t": TAB}, "analise": {"metas": {"Total": float("inf")}}},
])
def test_config_quebrada_vira_problema_claro(projeto):
    assert validar_projetos({"p": projeto})


def test_nome_com_traversal_e_recusado():
    assert validar_projetos({"../../evil": {"tabelas": {"t": TAB}}})
    assert validar_projetos({"p": {"tabelas": {"../../evil": TAB}}})
    assert validar_projetos({"p": {"tabelas": {"t": {**TAB, "arquivos": "../../*.csv"}}}})
    assert validar_bancos({"../../evil": {"conexao_origem_env": "A"}})
    assert validar_bancos({"b": {"relacionamentos": {"a": 1}}})


def test_fonte_banco_com_senha_no_yaml_e_recusada():
    projeto = {"fontes": {"f": {"tipo": "banco",
                                "url": "postgresql://u:" + "senha" + "@h/db"}},
               "tabelas": {"t": {**TAB, "fonte": "f"}}}
    assert validar_projetos({"p": projeto})


def test_regras_quebradas_nao_geram_traceback():
    assert validar_regras([{"tipo": "condicional", "tabela": "t",
                            "quando": "x", "entao": "y"}])
    assert validar_regras([{"tipo": "faixa", "tabela": "t", "coluna": "v",
                            "minimo": True}])
    assert validar_regras([{"tipo": "frescor", "tabela": "t", "coluna": "d",
                            "max_dias": -1}])
    assert validar_regras([{"tipo": "volume", "tabela": "t",
                            "minimo_linhas": -5}])
    assert validar_regras([{"tipo": "formato", "tabela": "t", "coluna": "v",
                            "padrao": "(a+)+$"}])


# ------------------------------------------------------------------ DAX
def _catalogo(dax, nome="M"):
    return {"medidas": [{"nome": nome, "dax": dax, "status": "oficial"}]}


MODELO = {"fato": ["valor"], "dim_calendario": ["data"]}


def test_validador_dax_enxerga_funcao_minuscula_e_ref_sem_aspas():
    assert validar_catalogo(_catalogo("M = foobar('fato'[valor])"), MODELO)
    assert validar_catalogo(_catalogo("M = SUM(fato[inexistente])"), MODELO)


def test_validador_dax_nao_confunde_string_com_gramatica():
    assert validar_catalogo(_catalogo('M = "("'), MODELO) == []
    assert validar_catalogo(
        _catalogo("M = SUM('fato'[valor]) // FOO(1) metade / 2"), MODELO) == []
    assert validar_catalogo(
        _catalogo('M = DIVIDE(1, 2, "a "" , "" b")'), MODELO) == []
    assert validar_catalogo(
        _catalogo("M = CALCULATE(SUM('fato'[valor]), ALL())"), MODELO) == []


def test_ano_fiscal_impossivel_nao_vira_oficial():
    assert _fim_ano_fiscal({"analise": {"ano_fiscal_fim": "02-31"}}) is None
    assert _fim_ano_fiscal({"analise": {"ano_fiscal_fim": "04-31"}}) is None
    assert _fim_ano_fiscal({"analise": {"ano_fiscal_fim": "06-30"}}) == "06-30"


def _fato():
    return pd.DataFrame({"data": pd.to_datetime(["2026-01-01"]), "valor": [10.0]})


def _proj(analise):
    return {"modelo": {"fatos": {"fato_x": {"medidas": {"valor": "soma"},
                                            "data": "data"}},
                       "dimensoes": {}},
            "analise": analise}


def test_catalogo_meta_infinita_e_condicao_bool():
    cat = montar_catalogo("p", _proj({"metas": {"Total Valor (X)": float("inf")}}),
                          {}, {"fato_x": _fato()})
    assert not any("= inf" in m["dax"] for m in cat["medidas"])
    cat = montar_catalogo("p", _proj({"condicoes": {
        "c": {"fato": "fato_x", "coluna": "valor", "operador": ">",
              "valor": True}}}), {}, {"fato_x": _fato()})
    assert any("TRUE()" in m["dax"] for m in cat["medidas"])
    assert not any("> True)" in m["dax"] for m in cat["medidas"])


def test_catalogo_limite_texto_nao_quebra_e_fluxo_sem_calendario():
    cat = montar_catalogo("p", _proj({"dax": {"limite_rankings_por_fato": "abc"}}),
                          {}, {"fato_x": _fato()})
    assert cat["oficiais"] > 0
    cat = montar_catalogo("p", _proj({"fluxo": {"entrada": "data",
                                                "saida": "valor"}}),
                          {}, {"fato_x": _fato()})
    fluxo = {m["nome"]: m["dax"] for m in cat["medidas"]
             if m["familia"].startswith("Fluxo")}
    assert "NOT ISBLANK" in fluxo["Entradas"]
    assert "NOT ISBLANK" in fluxo["Saídas"]
    assert fluxo["Entradas"] != fluxo["Saídas"]


# ------------------------------------------------------- publicação/lock
def test_publicar_apos_kill_preserva_unica_copia(tmp_path):
    destino = tmp_path / "gold" / "proj"
    destino.mkdir(parents=True)
    (destino / "velho.txt").write_text("velho")
    destino.rename(tmp_path / "gold" / "proj.antigo")  # kill no meio da troca
    with pytest.raises(PastaEmUso):
        publicar(tmp_path / "nao_existe", destino)
    assert (destino / "velho.txt").read_text() == "velho"


def test_processar_recusa_nome_com_traversal(tmp_path):
    with pytest.raises(ValueError):
        processar("../../evil", raiz_lake=str(tmp_path / "lake"))


def test_processar_trava_segunda_rodada(tmp_path):
    raiz = tmp_path / "lake"
    controle = raiz / "5_controle"
    controle.mkdir(parents=True)
    (controle / ".trava_loja.lock").write_text("pid=999999")
    with pytest.raises(PastaEmUso):
        processar("loja", raiz_lake=str(raiz))


# ------------------------------------------------------------ dado sujo
def test_numero_infinito_e_parenteses_contabil():
    assert CONVERSORES["numero"]("inf") == (None, False)
    assert CONVERSORES["numero"]("1e999") == (None, False)
    assert CONVERSORES["numero"]("(1.234,56)") == (-1234.56, True)
    assert CONVERSORES["numero"]("R$ 1.234,56") == (1234.56, True)


def test_cpf_com_digito_verificador():
    assert CONVERSORES["cpf"]("123.456.789-09")[1] is True
    assert CONVERSORES["cpf"]("123.456.789-00") == (None, False)
    assert CONVERSORES["cpf"]("111.111.111-11") == (None, False)


def test_data_com_fuso_vira_data_local():
    valor, ok = CONVERSORES["data"]("2026-01-01T00:00:00-03:00")
    assert ok and valor.tzinfo is None


def test_leitor_erros_claros_e_excel_formula(tmp_path):
    with pytest.raises(ArquivoIlegivel, match="não encontrado"):
        ler_planilha(tmp_path / "nada.csv")
    vazio = tmp_path / "vazio.csv"; vazio.write_bytes(b"")
    with pytest.raises(ArquivoIlegivel, match="vazio"):
        ler_planilha(vazio)
    jsonl = tmp_path / "x.jsonl"
    jsonl.write_text('{"a": 1}\n{oops}\n', encoding="utf-8")
    with pytest.raises(ArquivoIlegivel, match="linha 2"):
        ler_planilha(jsonl)
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["id", "valor"]); ws.append([1, "=1+1"]); ws.append([2, "#DIV/0!"])
    wb.save(tmp_path / "f.xlsx")
    lida = ler_planilha(tmp_path / "f.xlsx")
    assert lida.metadados.get("celulas_com_formula") == 1
    assert lida.metadados.get("celulas_com_erro") == 1


def test_leitor_csv_aspas_e_colunas_duplicadas(tmp_path):
    p = tmp_path / "q.csv"
    p.write_text('a;a\n"x;y\nz";2\n', encoding="utf-8")
    lida = ler_planilha(p)
    assert lida.linhas[0]["dados"]["a"] == "x;y\nz"
    assert lida.metadados.get("separador") == ";"


def test_auditoria_ignora_calendario_gerado_sem_silver():
    from motor.auditoria import auditar_sql_silver_vs_gold
    engine = create_engine("sqlite://")
    gold_info = {"tabelas": {"dim_calendario": {
        "tipo": "DIM", "origem": "gerada_automaticamente", "linhas": 10}},
        "relacionamentos": []}
    resultado = auditar_sql_silver_vs_gold(engine, "dw_silver", "dw_gold", gold_info)
    assert resultado["aprovado"] is True
