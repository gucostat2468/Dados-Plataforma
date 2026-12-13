"""Frente SCD/role-playing/declaração desconhecida (esteira de arquivos).

Defeitos originais (análise dim/fato/star schema): declarar
``scd:``/``snowflake:``/``ponte:`` não gerava erro nem efeito;
atributo que muda resolvia pela moda reatribuindo o histórico em
silêncio; dimensão em dois papéis quebrava com erro cru; duas
dimensões sobre a mesma coluna resolviam do mesmo valor caladas.
"""
import copy
from pathlib import Path

import pandas as pd
import pytest


def _projeto():
    return {"p": {
        "tabelas": {
            "vendas": {"arquivos": "vendas.csv", "chave": "pedido",
                       "colunas": {
                           "pedido": {"tipo": "inteiro"},
                           "cliente": {"tipo": "texto"},
                           "cidade_cliente": {"tipo": "texto"},
                           "cidade_origem": {"tipo": "texto"},
                           "cidade_destino": {"tipo": "texto"},
                           "data": {"tipo": "data"},
                           "valor": {"tipo": "numero"}}},
            "pedido_categorias": {
                "arquivos": "pc.csv", "chave": ["pedido", "categoria"],
                "colunas": {"pedido": {"tipo": "inteiro"},
                            "categoria": {"tipo": "texto"},
                            "peso": {"tipo": "numero"}}}},
        "modelo": {
            "dimensoes": {
                "dim_cliente": {"tabela": "vendas", "chave": "cliente",
                                "atributos": ["cidade_cliente"],
                                "scd": {"tipo": 2,
                                        "vigencia_de": "data"}},
                "dim_cidade": {"tabela": "vendas",
                               "chave": "cidade_origem"},
                "dim_categoria": {"tabela": "pedido_categorias",
                                  "chave": "categoria"}},
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["pedido"], "data": "data",
                "dimensoes": ["dim_cliente"],
                "papeis_dimensao": [
                    {"dimensao": "dim_cidade", "papel": "origem",
                     "coluna": "cidade_origem"},
                    {"dimensao": "dim_cidade", "papel": "destino",
                     "coluna": "cidade_destino"}],
                "medidas": ["valor"]}},
            "pontes": {"ponte_pedido_categoria": {
                "tabela": "pedido_categorias", "fato": "fato_vendas",
                "dimensao": "dim_categoria", "peso": "peso"}}}}}


def test_projeto_completo_scd_papel_ponte_e_valido():
    from motor_lake.validacao_config import validar_projetos
    assert validar_projetos(_projeto()) == []


def test_configs_do_repositorio_continuam_validos():
    from motor_lake.yaml_seguro import carregar_yaml
    from motor_lake.validacao_config import (validar_bancos,
                                             validar_projetos)
    raiz = Path(__file__).resolve().parents[1]
    projetos = carregar_yaml(raiz / "config" / "projetos.yaml",
                             padrao={})
    assert validar_projetos(projetos) == []
    bancos = carregar_yaml(raiz / "config" / "bancos.yaml", padrao={})
    assert validar_bancos(bancos["bancos"]) == []


@pytest.mark.parametrize("nivel,chave", [
    ("projeto", "scd"), ("projeto", "snowflake"),
    ("projeto", "ponte"), ("projeto", "qualquer_coisa"),
    ("modelo", "scd"), ("modelo", "snowflake"),
    ("modelo", "ponte"), ("modelo", "inventada"),
    ("dimensao", "snowflake"), ("dimensao", "ponte"),
    ("fato", "scd"), ("fato", "snowflake"), ("fato", "ponte"),
])
def test_chave_desconhecida_reprova_nomeando_chave_caminho_e_conhecidas(
        nivel, chave):
    from motor_lake.validacao_config import validar_projetos
    projeto = _projeto()
    alvo = {"projeto": projeto["p"],
            "modelo": projeto["p"]["modelo"],
            "dimensao": projeto["p"]["modelo"]["dimensoes"]
            ["dim_cliente"],
            "fato": projeto["p"]["modelo"]["fatos"]["fato_vendas"]
            }[nivel]
    alvo[chave] = {"tipo": 2}
    problemas = validar_projetos(projeto)
    assert any(f".{chave}: chave desconhecida" in p
               and "conhecidas:" in p for p in problemas), problemas


def test_scd_invalido_reprova_nomeado():
    from motor_lake.validacao_config import validar_projetos
    for scd in ({"tipo": 3}, {"tipo": 2},
                {"tipo": 2, "vigencia_de": "cidade_cliente"},
                {"tipo": 1, "vigencia_ate": "data"},
                {"tipo": 2, "vigencia_de": "data", "extra": 1}):
        projeto = _projeto()
        projeto["p"]["modelo"]["dimensoes"]["dim_cliente"]["scd"] = scd
        assert validar_projetos(projeto), scd


def _silver_vendas():
    return {"vendas": pd.DataFrame({
        "pedido": [1, 2, 3],
        "cliente": ["Ana", "Ana", "Ana"],
        "cidade_cliente": ["SP", "SP", "RJ"],
        "cidade_origem": ["SP", "SP", "RJ"],
        "cidade_destino": ["RJ", "SP", "SP"],
        "data": pd.to_datetime(
            ["2026-01-10", "2026-02-10", "2026-03-10"]),
        "valor": [10.0, 20.0, 30.0]})}


def test_scd_tipo2_versoes_com_vigencia_e_fato_liga_na_data():
    from motor_lake.motor import construir_dimensao, construir_fato
    silver = _silver_vendas()
    dims_cfg = _projeto()["p"]["modelo"]["dimensoes"]
    dim, info = construir_dimensao("dim_cliente",
                                   dims_cfg["dim_cliente"], silver)
    assert info == {"conflitos": 1, "tipo_scd": 2, "versoes": 2}
    versoes = dim[dim["sk_cliente"] != -1].sort_values("vigencia_de")
    assert list(versoes["cidade_cliente"]) == ["SP", "RJ"]
    assert str(versoes.iloc[0]["vigencia_ate"].date()) == "2026-03-09"
    assert list(versoes["vigente"]) == [False, True]
    dim_cidade, _ = construir_dimensao("dim_cidade",
                                       dims_cfg["dim_cidade"], silver)
    fato_cfg = _projeto()["p"]["modelo"]["fatos"]["fato_vendas"]
    fato, info_fato = construir_fato(
        "fato_vendas", fato_cfg, silver, dims_cfg,
        {"dim_cliente": dim, "dim_cidade": dim_cidade})
    # histórico preservado: jan/fev na versão SP, mar na versão RJ
    sk_sp = int(versoes.iloc[0]["sk_cliente"])
    sk_rj = int(versoes.iloc[1]["sk_cliente"])
    assert list(fato.sort_values("pedido")["sk_cliente"]) == [
        sk_sp, sk_sp, sk_rj]
    assert info_fato["chaves_orfas"] == 0
    # role-playing: sk distinta por papel, resolvendo cada coluna
    assert "sk_cidade_origem" in fato and "sk_cidade_destino" in fato
    cidade = dim_cidade.set_index("cidade_origem")["sk_cidade"]
    linha1 = fato[fato["pedido"] == 1].iloc[0]
    assert linha1["sk_cidade_origem"] == cidade["SP"]
    assert linha1["sk_cidade_destino"] == cidade["RJ"]
    assert linha1["sk_cidade_origem"] != linha1["sk_cidade_destino"]


def test_scd_tipo1_sobrescreve_pelo_mais_recente():
    from motor_lake.motor import construir_dimensao
    cfg = {"tabela": "vendas", "chave": "cliente",
           "atributos": ["cidade_cliente"],
           "scd": {"tipo": 1, "vigencia_de": "data"}}
    dim, info = construir_dimensao("dim_cliente", cfg,
                                   _silver_vendas())
    ana = dim[dim["cliente"] == "Ana"].iloc[0]
    assert ana["cidade_cliente"] == "RJ"  # não a moda (SP, 2x)
    assert info["tipo_scd"] == 1 and info["conflitos"] == 1


def test_sem_scd_conflito_e_contado_para_reprovar_publicacao():
    from motor_lake.motor import construir_dimensao
    cfg = {"tabela": "vendas", "chave": "cliente",
           "atributos": ["cidade_cliente"]}
    _dim, info = construir_dimensao("dim_cliente", cfg,
                                    _silver_vendas())
    assert info["tipo_scd"] is None and info["conflitos"] == 1


def test_scd_tipo2_versao_ambigua_erro_nomeado_nao_moda():
    from motor_lake.motor import construir_dimensao
    silver = _silver_vendas()
    silver["vendas"].loc[2, "data"] = pd.Timestamp("2026-01-10")
    cfg = {"tabela": "vendas", "chave": "cliente",
           "atributos": ["cidade_cliente"],
           "scd": {"tipo": 2, "vigencia_de": "data"}}
    with pytest.raises(ValueError, match="não.*escolhe versão por moda"):
        construir_dimensao("dim_cliente", cfg, silver)


def test_mesma_coluna_duas_ligacoes_reprova_nomeada():
    from motor_lake.validacao_config import validar_projetos
    projeto = _projeto()
    fato = projeto["p"]["modelo"]["fatos"]["fato_vendas"]
    fato["papeis_dimensao"][1]["coluna"] = "cidade_origem"
    problemas = validar_projetos(projeto)
    assert any("cidade_origem" in p and "duas ligações" in p
               for p in problemas), problemas
    # dimensão repetida em dimensoes também nomeia o caminho certo
    projeto = _projeto()
    fato = projeto["p"]["modelo"]["fatos"]["fato_vendas"]
    fato["dimensoes"] = ["dim_cidade", "dim_cidade"]
    fato.pop("papeis_dimensao")
    problemas = validar_projetos(projeto)
    assert any("papeis_dimensao" in p for p in problemas), problemas


def test_fato_fato_direto_reprova_nomeado_com_ponte():
    from motor_lake.validacao_config import validar_projetos
    projeto = _projeto()
    modelo = projeto["p"]["modelo"]
    modelo["fatos"]["fato_outro"] = copy.deepcopy(
        modelo["fatos"]["fato_vendas"])
    modelo["fatos"]["fato_vendas"]["dimensoes"].append("fato_outro")
    problemas = validar_projetos(projeto)
    assert any("fato_outro" in p and "pontes" in p
               for p in problemas), problemas


def test_relatorio_agrupa_por_papel_origem_destino():
    from motor_lake.motor import (construir_dimensao, construir_fato,
                                  construir_relatorio)
    from motor_lake.validacao_config import validar_projetos
    projeto = _projeto()
    projeto["p"]["relatorios"] = {"r": {
        "fato": "fato_vendas",
        "agrupar_por": ["dim_cidade_origem.cidade_origem",
                        "dim_cidade_destino.cidade_origem"],
        "medidas": {"total": {"soma": "valor"}}}}
    assert validar_projetos(projeto) == []
    silver = _silver_vendas()
    dims_cfg = projeto["p"]["modelo"]["dimensoes"]
    dims = {}
    for nd in ("dim_cliente", "dim_cidade"):
        dims[nd], _ = construir_dimensao(nd, dims_cfg[nd], silver)
    fatos_cfg = projeto["p"]["modelo"]["fatos"]
    fato, _ = construir_fato("fato_vendas", fatos_cfg["fato_vendas"],
                             silver, dims_cfg, dims)
    relatorio, _fmt = construir_relatorio(
        projeto["p"]["relatorios"]["r"], {"fato_vendas": fato},
        dims, dims_cfg, fatos_cfg, pd.DataFrame())
    assert relatorio["total"].sum() == 60.0
    assert len(relatorio) == 3


def test_ponte_mn_publica_grao_sk_e_orfa_contada():
    from motor_lake.motor import construir_dimensao, construir_ponte
    modelo = _projeto()["p"]["modelo"]
    silver = {"pedido_categorias": pd.DataFrame({
        "pedido": [1, 1, 2, 2],
        "categoria": ["livros", "games", "livros", "sumida"],
        "peso": [0.5, 0.5, 1.0, 1.0]})}
    dim, _ = construir_dimensao(
        "dim_categoria", modelo["dimensoes"]["dim_categoria"],
        {"pedido_categorias": silver["pedido_categorias"].iloc[:3]})
    ponte, info = construir_ponte(
        "ponte_pedido_categoria",
        modelo["pontes"]["ponte_pedido_categoria"],
        modelo["fatos"], modelo["dimensoes"],
        {"dim_categoria": dim}, silver)
    assert list(ponte.columns) == ["pedido", "sk_categoria", "peso"]
    assert len(ponte) == 4 and info["orfas"] == 1
    assert (ponte["sk_categoria"] == -1).sum() == 1
