"""Bancos de treino: 6 domínios declarados em config/bancos.yaml.

Garante que os schemas treino_* gerados para o PostgreSQL de treino estão
declarados com tabelas, papéis, relacionamentos e classificação LGPD, e que
origem e destino usam variáveis distintas (a esteira bloqueia o mesmo banco).
"""
import yaml

ESPERADO = {
    "treino_ecommerce": 7,
    "treino_rh": 6,
    "treino_nps": 5,
    "treino_hospital": 5,
    "treino_logistica": 5,
    "treino_educacao": 5,
}


def _bancos():
    return yaml.safe_load(open("config/bancos.yaml", encoding="utf-8"))["bancos"]


def test_seis_dominios_de_treino_declarados():
    bancos = _bancos()
    for nome, qtd_tabelas in ESPERADO.items():
        assert nome in bancos, nome
        banco = bancos[nome]
        assert banco["schema_origem"] == nome
        assert banco["conexao_origem_env"] == "PG_TREINO_URL"
        assert banco["conexao_destino_env"] == "PG_ANALYTICS_URL"
        assert banco["schema_silver"] != banco["schema_gold"]
        assert len(banco["tabelas"]) == qtd_tabelas
        assert set(banco["regras_tabelas"]) == set(banco["tabelas"])
        papeis = {r["papel"] for r in banco["regras_tabelas"].values()}
        assert papeis == {"FATO", "DIM"}
        assert banco["relacionamentos"]
        for regra in banco["regras_tabelas"].values():
            assert regra["descricao"] and regra["regra_negocio"]
            assert regra["chave"] in regra["colunas"]
            # Origem de treino não tem PK: desempate declarado para duplicados.
            assert regra["coluna_desempate"] in regra["colunas"]
            for meta in regra["colunas"].values():
                assert meta["descricao"]
                assert meta["semantica"] and meta["uso_analitico"]
                assert meta["classificacao"]


def test_dado_pessoal_classificado_nos_dominios_com_pessoa():
    bancos = _bancos()
    for nome in ("treino_ecommerce", "treino_rh", "treino_nps",
                 "treino_hospital", "treino_logistica", "treino_educacao"):
        pessoais = [
            coluna
            for regra in bancos[nome]["regras_tabelas"].values()
            for coluna, meta in regra["colunas"].items()
            if meta["classificacao"] == "DADO_PESSOAL"
        ]
        assert "cpf" in pessoais, nome
        assert "nome" in pessoais, nome
