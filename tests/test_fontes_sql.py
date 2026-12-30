"""Conectores multi-fonte + adaptador para o relatório completo.

SQLite é provado vivo de ponta a ponta; PostgreSQL/MySQL/Databricks e
MongoDB são provados por dublê fiel à interface do driver (sem fingir
homologação em servidor real).
"""
import sqlite3

import pandas as pd
import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine

from motor.fontes import (ConectorMongo, ConectorSQL, ErroFonte, ler_fonte,
                          validar_config_fonte)
from motor.relatorio_fonte import construir_contexto, gerar_relatorio_fonte
from motor_lake.analise_descritiva import score_qualidade


def _banco_sqlite(caminho):
    con = sqlite3.connect(caminho)
    con.executescript(
        """
        CREATE TABLE clientes(id_cliente INTEGER PRIMARY KEY, nome_cliente TEXT, email TEXT, estado TEXT);
        CREATE TABLE vendas(id_venda INTEGER PRIMARY KEY, id_cliente INT, data_venda TEXT,
                            valor_bruto REAL, quantidade INT, produto TEXT);
        """
    )
    for i in range(1, 31):
        con.execute("INSERT INTO clientes VALUES(?,?,?,?)",
                    (i, f"Cliente {i} Silva", f"c{i}@exemplo.com", ["SP", "RJ", "MG"][i % 3]))
    vid = 1
    for ano in (2025, 2026):
        for mes in range(1, 13):
            for _ in range(20):
                con.execute("INSERT INTO vendas VALUES(?,?,?,?,?,?)",
                            (vid, (vid % 30) + 1, f"{ano}-{mes:02d}-15",
                             100.0 + mes * 10, 2, ["Notebook", "Mouse"][vid % 2]))
                vid += 1
    con.commit()
    con.close()
    return caminho


CFG_ECOM = {
    "descricao": "E-commerce sintético",
    "tabelas": {
        "vendas": {"papel": "FATO", "chave": "id_venda", "coluna_data": "data_venda",
                   "obrigatorias": ["id_venda", "valor_bruto"]},
        "clientes": {"papel": "DIM", "chave": "id_cliente"},
    },
    "privacidade": {"mascarar": ["nome_cliente", "email"]},
}


def test_sqlite_vivo_gera_relatorio_completo(tmp_path):
    db = _banco_sqlite(tmp_path / "loja.db")
    cfg = {"tipo": "sqlite", "arquivo": str(db), **CFG_ECOM}
    resultado = gerar_relatorio_fonte("loja_sqlite", cfg, tmp_path / "saida")
    wb = load_workbook(resultado["completo"])
    for aba in ("1. Visão Executiva", "2. Dashboard", "7. Análise Descritiva",
                "8. Descobertas e Soluções", "9. Tomada de Decisão",
                "10. Qualidade e Confiança", "11. Como Ler e Glossário"):
        assert aba in wb.sheetnames
    texto = " ".join(str(c.value) for ws in wb.worksheets
                     for row in ws.iter_rows() for c in row if c.value)
    assert "SQLite" in texto and "vendas" in texto  # linhagem sem credencial
    assert "Cliente 1 Silva" not in texto  # mascaramento LGPD
    assert "c1@exemplo.com" not in texto
    assert "Notebook" in texto  # nome de produto não é dado pessoal


def test_config_invalida_e_credencial_no_yaml():
    problemas = validar_config_fonte("x", {"tipo": "oracle", "tabelas": ["t"]})
    assert any("tipo" in p for p in problemas)
    problemas = validar_config_fonte(
        "x", {"tipo": "mysql", "url": "mysql://u:" + "senha" + "@h/db", "tabelas": ["t"]})
    assert any("credencial não vai no YAML" in p for p in problemas)
    assert any("conexao_env" in p for p in problemas)
    problemas = validar_config_fonte(
        "x", {"tipo": "postgresql", "conexao_env": "PG_URL",
              "tabelas": {"vendas": {"consulta": "DELETE FROM vendas"}}})
    assert any("SELECT" in p for p in problemas)
    assert validar_config_fonte(
        "x", {"tipo": "databricks", "conexao_env": "DBX_URL", "schema": "gold",
              "tabelas": ["fato_vendas"]}) == []


def test_driver_ausente_erro_claro(monkeypatch):
    import motor.fontes as fontes

    monkeypatch.setattr(fontes, "DRIVERS",
                        {**fontes.DRIVERS, "mysql": ("modulo_que_nao_existe_xyz", "PyMySQL")})
    with pytest.raises(ErroFonte, match="pip install PyMySQL"):
        fontes.criar_conector({"tipo": "mysql", "conexao_env": "MYSQL_URL"})


def test_conector_sql_dialetos_com_duble(tmp_path):
    """PostgreSQL/MySQL/Databricks: mesmo caminho SQL, citação por dialeto."""
    db = _banco_sqlite(tmp_path / "loja.db")
    engine = create_engine(f"sqlite:///{db}")
    for tipo, aspas in (("postgresql", '"'), ("mysql", "`"), ("databricks", "`")):
        conector = ConectorSQL(tipo, engine=engine)
        assert conector._quote("vendas") == f"{aspas}vendas{aspas}"
        df = conector.ler("vendas", {"consulta": "SELECT * FROM vendas"}, limite=5)
        assert len(df) == 5
    with pytest.raises(ErroFonte):
        ConectorSQL("mysql", engine=engine).ler("vendas", {"consulta": "DROP TABLE vendas"})


class _ColecaoFalsa:
    def __init__(self, docs):
        self._docs = docs

    def find(self, filtro):
        return _CursorFalso(self._docs)


class _CursorFalso(list):
    def limit(self, n):
        return _CursorFalso(self[:n])


def test_mongo_com_duble_e_relatorio(tmp_path):
    docs = [{"_id": i, "data_venda": f"2026-{m:02d}-10", "valor_bruto": 200.0,
             "produto": "Notebook", "estado": "SP", "nome_cliente": f"Cliente {i}"}
            for i, m in enumerate(range(1, 13), start=1) for _ in range(10)]
    cliente = {"loja": {"vendas": _ColecaoFalsa(docs)}}
    cfg = {"tipo": "mongodb", "conexao_env": "MONGO_URL", "banco": "loja",
           "tabelas": {"vendas": {"papel": "FATO", "coluna_data": "data_venda"}},
           "privacidade": {"mascarar": ["nome_cliente"]}}
    resultado = gerar_relatorio_fonte("loja_mongo", cfg, tmp_path,
                                      conector=ConectorMongo(cliente, banco="loja"))
    wb = load_workbook(resultado["completo"])
    assert "2. Dashboard" in wb.sheetnames
    texto = " ".join(str(c.value) for ws in wb.worksheets
                     for row in ws.iter_rows() for c in row if c.value)
    assert "MongoDB" in texto and "Cliente 1" not in texto


def test_score_sql_componentes_auditaveis(tmp_path):
    db = _banco_sqlite(tmp_path / "loja.db")
    cfg = {"tipo": "sqlite", "arquivo": str(db), **CFG_ECOM}
    tabelas, linhagem = ler_fonte("loja", cfg)
    # órfã de propósito: venda apontando para cliente inexistente
    tabelas["vendas"].loc[0, "id_cliente"] = 9999
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    score = score_qualidade(contexto)
    nomes = [c[0] for c in score["componentes"]]
    assert nomes == ["Cobertura", "Completude", "Sem duplicidade",
                     "Dentro das regras", "Reconciliação"]
    assert 0 <= score["nota"] <= 100
    assert any("órfãs" in nome and not ok
               for nome, _, ok in contexto["resultado"]["validacoes"])


def test_rh_fluxo_via_sqlite(tmp_path):
    db = tmp_path / "rh.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE colaboradores(id_colab INTEGER PRIMARY KEY, nome TEXT,"
                " departamento TEXT, admissao TEXT, desligamento TEXT, salario REAL)")
    for i in range(1, 201):
        con.execute("INSERT INTO colaboradores VALUES(?,?,?,?,?,?)",
                    (i, f"Colaborador {i}", ["Vendas", "Tecnologia"][i % 2],
                     f"{2023 + i % 4}-{i % 12 + 1:02d}-10",
                     f"2026-{i % 12 + 1:02d}-15" if i % 4 == 0 else None, 5000.0))
    con.commit()
    con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(db),
           "tabelas": {"colaboradores": {"papel": "FATO", "chave": "id_colab",
                                         "coluna_data": "admissao"}},
           "analise": {"fluxo": {"tabela": "colaboradores", "entrada": "admissao",
                                 "saida": "desligamento", "rotulo_entrada": "Admitidos",
                                 "rotulo_saida": "Demitidos", "recortes": ["departamento"]}},
           "privacidade": {"mascarar": ["nome"]}}
    resultado = gerar_relatorio_fonte("rh_sqlite", cfg, tmp_path / "saida")
    wb = load_workbook(resultado["completo"])
    assert "9. Tomada de Decisão" in wb.sheetnames
    texto = " ".join(str(c.value) for ws in wb.worksheets
                     for row in ws.iter_rows() for c in row if c.value)
    assert "Colaborador 1" not in texto.replace("Colaborador 1", "", 0) or "C***" in texto
