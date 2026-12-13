"""Regressões SQL/LGPD (rodada 10/10)."""
import pandas as pd
import pytest


@pytest.mark.parametrize("sql", [
    'SELECT * FROM "segredo"',
    "SELECT * FROM vendas, segredo",
    "SELECT * FROM outro_schema.vendas",
    'SELECT * FROM "vendas-2024"',
    "SELECT * FROM vendas, pragma_table_info('segredo')",
    "SELECT * FROM vendas WHERE id IN (WITH segredo AS (SELECT 1) "
    "SELECT * FROM segredo) UNION ALL SELECT * FROM segredo",
    "SELECT nextval('s') FROM vendas",
    "SELECT * FROM vendas FOR SHARE",
])
def test_bypass_tabela_declarada_recusado(sql):
    from motor.fontes import problema_consulta
    assert problema_consulta(sql, {"vendas"})


def test_consulta_legitima_passa():
    from motor.fontes import problema_consulta
    assert problema_consulta(
        "WITH x AS (SELECT * FROM vendas) SELECT * FROM x", {"vendas"}) is None
    assert problema_consulta("SELECT * FROM public.vendas",
                             {"public.vendas"}) is None


def test_lgpd_classificador_unico():
    from motor_lake.lgpd import eh_coluna_pessoal
    for nome in ["nome", "nome_completo", "cliente_nome", "cnpj_cliente",
                 "e_mail_cliente", "data_nascimento", "cep", "logradouro",
                 "password_hash", "token_acesso", "chave_pix",
                 "diagnostico", "salario", "nome_mae"]:
        assert eh_coluna_pessoal(nome), nome
    for nome in ["nome_produto", "nome_cidade", "valor", "quantidade"]:
        assert not eh_coluna_pessoal(nome), nome


def test_mascaramento_sem_config_mascara():
    from motor_lake.privacidade import colunas_sensiveis, mascarar_dataframe
    df = pd.DataFrame({"cliente_nome": ["Maria Silva"],
                       "cpf_2": ["11144477735"],
                       "observacao": ["cpf 111 444 777 35 cep 01310-100"]})
    sens = colunas_sensiveis({"privacidade": {}, "tabelas": {}})
    saida = mascarar_dataframe(df, sens)
    assert "Maria" not in str(saida.iloc[0]["cliente_nome"])
    assert "11144477735" not in str(saida.iloc[0]["cpf_2"])
    assert "111 444" not in str(saida.iloc[0]["observacao"])
    assert "01310" not in str(saida.iloc[0]["observacao"])


def test_config_fonte_estrita():
    from motor.fontes import validar_config_fonte
    base = {"tipo": "sqlite", "arquivo": "dados/x.db",
            "tabelas": {"vendas": {}}}
    assert validar_config_fonte("loja", base) == []
    assert validar_config_fonte("loja", {**base, "consuta": "x"})
    assert validar_config_fonte("loja", {**base, "arquivo": "../../etc/passwd"})
    assert validar_config_fonte("../../tmp/evil", base)
    assert validar_config_fonte(
        "loja", {**base, "tabelas": {"vendas": {"consuta": "SELECT 1"}}})


def test_sql_custom_contido(tmp_path):
    from motor.silver_sql import _buscar_sql_custom
    (tmp_path / "01_silver").mkdir()
    fora = tmp_path.parent / "evil.sql"
    fora.write_text("SELECT 1", encoding="utf-8")
    assert _buscar_sql_custom(tmp_path, "01_silver", "../..", "evil") is None


def test_filtro_relatorio_sql():
    from motor.relatorio_analitico_sql import _filtro_sql
    onde, params = _filtro_sql("regiao = 'Sul'", {"regiao"}, "r")
    assert "WHERE" in onde and params == {"filtro_0": "Sul"}
    with pytest.raises(ValueError):
        _filtro_sql("regiao = 'Sul' OR 1=1", {"regiao"}, "r")


def test_env_sistema_nao_vaza():
    from motor_lake.fontes_sistema import ErroFonteSistema, _cabecalhos
    with pytest.raises(ErroFonteSistema):
        _cabecalhos("loja", {"cabecalhos": {"X-Api-Key": "{AWS_SECRET_ACCESS_KEY}"}},
                    ".")
