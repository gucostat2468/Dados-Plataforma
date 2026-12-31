"""Regressao da auditoria de modelos (2026-12-13, pedido do Gustavo).

Achados provados nos 6 dominios de treino contra PostgreSQL real:
- HTML da esteira SQL anunciava linhas/sem_par da AMOSTRA do relatorio
  (fato de 27.262 aparecia com 20.000; sem_par 0 onde o publicado
  tinha 89), grao "-" e nenhuma medida, porque o adaptador SQL nao
  passava grao/medidas e o desenho contava a amostra.
- Dimensao ligada em outra dimensao (funcionarios -> departamentos/
  cargos, rotas -> centros, pacientes -> convenios) nascia
  desconectada: a coluna natural ficava solta e nao dava para filtrar
  o fato por cargo/departamento no Power BI.
- Fato ligava em dimensao por coincidencia de nome de coluna, sem
  relacionamento declarado.
- salario_bruto declarado INTERNO sumia da Gold pela heuristica de
  nome "salario", e nome de produto/curso idem: a folha publicava
  sem a medida principal.
"""
import os

import pandas as pd
import pytest

from motor.gold_sql import _coluna_excluida_da_gold
from motor_lake.star_schema_html import montar_modelo


def test_classificacao_declarada_vence_heuristica_de_nome():
    interno = {"salario_bruto": {"classificacao": "INTERNO"},
               "nome": {"classificacao": "INTERNO"}}
    assert _coluna_excluida_da_gold("salario_bruto", interno) is False
    assert _coluna_excluida_da_gold("nome", interno) is False
    pessoal = {"nome": {"classificacao": "DADO_PESSOAL"}}
    assert _coluna_excluida_da_gold("nome", pessoal) is True
    # sem declaracao, a heuristica LGPD continua protegendo
    assert _coluna_excluida_da_gold("salario_bruto", {}) is True
    assert _coluna_excluida_da_gold("cpf", {}) is True


def _contexto_sql():
    gold = {
        "tabelas": {
            "fato_folha": {
                "tipo": "FATO", "linhas": 27262, "pk": "sk_id",
                "colunas": ["sk_id", "folha_id", "sk_funcionarios", "sk_tempo", "salario_bruto"],
                "chave_negocio": ["folha_id"],
                "grao": "Uma linha por folha; folha_id identifica a linha.",
                "metadados_colunas": {
                    "salario_bruto": {"uso_analitico": "medida", "classificacao": "INTERNO"},
                },
            },
            "dim_funcionarios": {
                "tipo": "DIM", "linhas": 2936, "pk": "sk_funcionarios",
                "colunas": ["sk_funcionarios", "funcionario_id", "sk_departamentos"],
                "chave_negocio": ["funcionario_id"], "grao": "Um funcionario.",
                "metadados_colunas": {},
            },
            "dim_departamentos": {
                "tipo": "DIM", "linhas": 13, "pk": "sk_departamentos",
                "colunas": ["sk_departamentos", "departamento_id", "nome"],
                "chave_negocio": ["departamento_id"], "grao": "Um departamento.",
                "metadados_colunas": {},
            },
            "dim_calendario": {
                "tipo": "DIM", "linhas": 1629, "pk": "sk_tempo",
                "colunas": ["sk_tempo", "data", "nome_mes", "status_data"],
                "chave_negocio": None, "grao": "Um dia.", "metadados_colunas": {},
            },
        },
        "relacionamentos": [
            {"fato": "fato_folha", "coluna_fato": "sk_funcionarios",
             "dim": "dim_funcionarios", "coluna_dim": "sk_funcionarios",
             "chaves_sem_correspondencia": 552, "chaves_nulas": 0},
            {"fato": "dim_funcionarios", "coluna_fato": "sk_departamentos",
             "dim": "dim_departamentos", "coluna_dim": "sk_departamentos",
             "chaves_sem_correspondencia": 3, "chaves_nulas": 1},
        ],
        "relacionamentos_nao_publicados": [
            {"fato": "fato_folha", "coluna_fato": "folha_id",
             "dim": "fato_outro", "coluna_dim": "folha_id", "motivo": "fato_fato"},
        ],
    }
    amostra = pd.DataFrame({"sk_id": range(20000)})
    return {
        "nome": "treino_rh", "projeto": {"modelo": {}},
        "dims": {"dim_funcionarios": amostra, "dim_departamentos": amostra,
                 "dim_calendario": amostra},
        "fatos": {"fato_folha": amostra},
        "calendario": pd.DataFrame(), "silver": {},
        "_gold_info": gold, "_modelo_analitico": "estrela",
    }


def test_html_sql_usa_publicado_nao_amostra():
    modelo = montar_modelo(_contexto_sql())
    tabelas = {t["nome"]: t for t in modelo["tabelas"]}
    # linhas publicadas, nao o teto da amostra
    assert tabelas["fato_folha"]["linhas"] == 27262
    assert tabelas["dim_funcionarios"]["linhas"] == 2935  # sem a linha -1
    assert tabelas["dim_calendario"]["tipo"] == "calendario"
    assert tabelas["fato_folha"]["grao"].startswith("Uma linha por folha")
    assert tabelas["fato_folha"]["medidas"] == ["salario_bruto"]
    rels = {(r["fato"], r["dim"]): r for r in modelo["relacoes"]}
    assert rels[("fato_folha", "dim_funcionarios")]["sem_par"] == 552
    # snowflake dimensao->dimensao aparece no desenho
    assert rels[("dim_funcionarios", "dim_departamentos")]["sem_par"] == 4
    assert modelo["relacoes_nao_publicadas"][0]["motivo"] == "fato_fato"


def test_html_sql_hierarquia_rls_da_gold_sem_declaracao_no_projeto():
    # Regressao CI PostgreSQL real (PR #69): no caminho SQL o
    # projeto convertido vem com modelo {} e hierarquia/papel
    # legitimos publicados na Gold reprovavam na trava como
    # "declarados [], na pagina ['sul'/'geografia']". Sem banco:
    # o defeito nao pode voltar escondido atras de teste que
    # pula sem PG_TESTE_URL.
    contexto = _contexto_sql()
    contexto["_gold_info"]["hierarquias"] = [{
        "nome": "geografia", "tabela": "dim_departamentos",
        "niveis": ["nome"], "rotulos": ["Departamento"]}]
    contexto["_gold_info"]["seguranca"] = [{
        "nome": "sul", "descricao": "So Sul",
        "filtros": [{"tabela": "dim_departamentos",
                     "expressao_dax": "[nome] = \"Sul\""}],
        "objetos_ocultos": []}]
    modelo = montar_modelo(contexto)
    assert [h["nome"] for h in
            modelo["hierarquias"]["hierarquias"]] == ["geografia"]
    assert [p["nome"] for p in
            modelo["seguranca"]["papeis"]] == ["sul"]


@pytest.mark.skipif(not os.getenv("PG_TESTE_URL"),
                    reason="integracao PostgreSQL sem PG_TESTE_URL")
def test_gold_snowflake_e_role_playing_no_postgres():
    from sqlalchemy import create_engine, text

    from motor.catalogo import InfoColuna, InfoTabela
    from motor.gold_sql import construir_gold_staging

    engine = create_engine(os.environ["PG_TESTE_URL"])
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS silver_modelo CASCADE"))
        conn.execute(text("CREATE SCHEMA silver_modelo"))
        conn.execute(text(
            "CREATE TABLE silver_modelo.departamentos AS "
            "SELECT * FROM (VALUES (1,'Vendas'),(2,'Dados')) v(departamento_id, nome)"))
        conn.execute(text(
            "CREATE TABLE silver_modelo.funcionarios AS SELECT * FROM "
            "(VALUES (10,1),(11,2),(12,99)) v(funcionario_id, departamento_id)"))
        conn.execute(text(
            "CREATE TABLE silver_modelo.vendas AS SELECT * FROM "
            "(VALUES (100,10,11,50.0),(101,11,10,70.0)) "
            "v(venda_id, vendedor_id, gerente_id, valor)"))

    def info(nome, colunas):
        return InfoTabela(schema="silver_modelo", nome=nome, linhas_estimadas=3,
                          tamanho_mb=0.1,
                          colunas=[InfoColuna(c, "bigint", True) for c in colunas])

    infos = [info("departamentos", ["departamento_id", "nome"]),
             info("funcionarios", ["funcionario_id", "departamento_id"]),
             info("vendas", ["venda_id", "vendedor_id", "gerente_id", "valor"])]
    for i, papel in zip(infos, ["DIM", "DIM", "FATO"]):
        i.papel_sugerido = papel
    cfg = {
        "schema_silver": "silver_modelo", "schema_gold": "gold_modelo",
        "schema_gold_staging": "gold_modelo_stg", "modelo_analitico": "estrela",
        "tratamento_chaves_sem_correspondencia": "membro_desconhecido",
        "relacionamentos": [
            {"tabela_origem": "funcionarios", "coluna_origem": "departamento_id",
             "tabela_destino": "departamentos", "coluna_destino": "departamento_id"},
            {"tabela_origem": "vendas", "coluna_origem": "vendedor_id",
             "tabela_destino": "funcionarios", "coluna_destino": "funcionario_id"},
            {"tabela_origem": "vendas", "coluna_origem": "gerente_id",
             "tabela_destino": "funcionarios", "coluna_destino": "funcionario_id"},
        ],
        "regras_tabelas": {
            "departamentos": {"papel": "DIM", "chave": "departamento_id",
                              "colunas": {"nome": {"classificacao": "INTERNO"}}},
            "funcionarios": {"papel": "DIM", "chave": "funcionario_id"},
            "vendas": {"papel": "FATO", "chave": "venda_id"},
        },
    }
    gold = construir_gold_staging(engine, infos, cfg)
    with engine.connect() as conn:
        cols_func = [r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='gold_modelo_stg' AND table_name='dim_funcionarios' "
            "ORDER BY ordinal_position"))]
        cols_fato = [r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='gold_modelo_stg' AND table_name='fato_vendas' "
            "ORDER BY ordinal_position"))]
        orfao = conn.execute(text(
            "SELECT sk_departamentos FROM gold_modelo_stg.dim_funcionarios "
            "WHERE funcionario_id = 12")).scalar()
    # snowflake: departamento vira sk com FK, orfao cai no -1
    assert "sk_departamentos" in cols_func and "departamento_id" not in cols_func
    assert orfao == -1
    # role-playing: duas FKs para a mesma dimensao sem colidir
    assert "sk_funcionarios_vendedor_id" in cols_fato
    assert "sk_funcionarios_gerente_id" in cols_fato
    rels = {(r["fato"], r["coluna_fato"]) for r in gold["relacionamentos"]}
    assert ("dim_funcionarios", "sk_departamentos") in rels
