"""Contrato SQL 'só tabela declarada' e LGPD com regra única."""
from motor.catalogo import eh_coluna_lgpd
from motor.fontes import problema_consulta, tabelas_usadas_consulta
from motor_lake.lgpd import eh_coluna_pessoal
from motor_lake.relatorio_completo import _pessoal


def test_sql_aspas_e_virgula_nao_furam_tabela_declarada():
    permitidas = {"declarada"}
    for sql in [
            'SELECT * FROM "segredo"',
            "SELECT * FROM declarada, segredo",
            'SELECT * FROM public."segredo"',
            "SELECT * FROM declarada d, public.segredo s WHERE 1 = 1",
            "SELECT * FROM (SELECT * FROM segredo) s",
            "SELECT * FROM `segredo`",
            "SELECT * FROM [segredo]"]:
        assert problema_consulta(sql, permitidas), sql


def test_sql_legitimo_continua_passando():
    permitidas = {"declarada", "outra"}
    for sql in [
            "SELECT a, b FROM declarada WHERE x IN (1, 2)",
            "WITH x AS (SELECT * FROM declarada) SELECT * FROM x",
            "SELECT * FROM declarada JOIN outra ON declarada.id = outra.id",
            "SELECT 'from segredo' FROM declarada",
            'SELECT * FROM "declarada"']:
        assert problema_consulta(sql, permitidas) is None, sql
    assert tabelas_usadas_consulta(
        "SELECT * FROM declarada, outra") == {"declarada", "outra"}


def test_lgpd_regra_unica_entre_modulos():
    for nome in ["nome", "nome_cliente", "cnpj", "data_nascimento",
                 "email_contato", "e_mail", "endereco_completo", "cep",
                 "titulo_eleitor", "cpf_titular"]:
        assert eh_coluna_pessoal(nome), nome
        assert eh_coluna_lgpd(nome), nome
        assert _pessoal(nome), nome
    for nome in ["nome_produto", "nome_categoria", "categoria", "valor",
                 "quantidade", "temporada"]:
        assert not eh_coluna_pessoal(nome), nome
        assert not eh_coluna_lgpd(nome), nome
