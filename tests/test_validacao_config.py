"""Fase 3: validação de entrada dos YAMLs de configuração."""
import copy

import pytest
import yaml

from motor_lake import config as cfg
from motor_lake.validacao_config import (ConfiguracaoInvalida, validar_bancos,
                                         validar_eventos, validar_projetos)

PROJETO_OK = {
    "loja": {
        "descricao": "Projeto de exemplo",
        "limite_quarentena_pct": 2,
        "tabelas": {"vendas": {"arquivos": "*.xlsx", "chave": "id",
                               "colunas": {"id": {"tipo": "inteiro"},
                                           "valor": {"tipo": "numero", "minimo": 0}}}},
        "modelo": {"dimensoes": {}, "fatos": {"fato_vendas": {
            "tabela": "vendas", "grao": ["id"], "medidas": ["valor"]}}},
        "relatorios": {"resumo": {"fato": "fato_vendas",
                                  "medidas": {"total": {"soma": "valor", "formato": "moeda"}}}},
    }
}
BANCO_OK = {
    "erp": {"conexao_origem_env": "PG_ORIGEM_URL", "conexao_destino_env": "PG_DESTINO_URL",
            "schema_origem": "public", "modelo_analitico": "auto",
            "tabelas": ["vendas"],
            "regras_tabelas": {"vendas": {"papel": "FATO", "chave": "id",
                                          "obrigatorias": ["id"],
                                          "colunas": {"id": {"semantica": "identificador"}}}}}
}


def test_configs_atuais_do_repositorio_sao_validas():
    projetos = yaml.safe_load(open("config/projetos.yaml", encoding="utf-8-sig"))
    bancos = yaml.safe_load(open("config/bancos.yaml", encoding="utf-8"))["bancos"]
    assert validar_projetos(projetos) == []
    assert validar_bancos(bancos) == []
    assert cfg.carregar()  # carregar já valida e não levanta


def test_projeto_valido_e_chave_desconhecida_reprova_nomeada():
    # Antes, chave desconhecida era aceita ("evolui por
    # configuração") e scd:/snowflake:/ponte: declarados sumiam em
    # silêncio. Agora reprova nomeando chave, caminho e conhecidas.
    assert validar_projetos(copy.deepcopy(PROJETO_OK)) == []
    projeto = copy.deepcopy(PROJETO_OK)
    projeto["loja"]["campo_futuro"] = {"qualquer": "coisa"}
    problemas = validar_projetos(projeto)
    assert any("projetos.loja.campo_futuro: chave desconhecida" in p
               and "conhecidas:" in p for p in problemas), problemas


@pytest.mark.parametrize("mutacao,trecho", [
    (lambda p: p["loja"].pop("tabelas"), "tabelas"),
    (lambda p: p["loja"]["tabelas"]["vendas"].update(chave="inexistente"), "chave"),
    (lambda p: p["loja"]["tabelas"]["vendas"]["colunas"]["valor"].update(tipo="dinheiro"), "tipo"),
    (lambda p: p["loja"]["tabelas"]["vendas"]["colunas"]["valor"].update(minimo=10, maximo=1),
     "minimo maior"),
    (lambda p: p["loja"].update(limite_quarentena_pct=150), "limite_quarentena_pct"),
    (lambda p: p["loja"]["modelo"]["fatos"]["fato_vendas"].update(tabela="fantasma"), "tabela"),
    (lambda p: p["loja"]["relatorios"]["resumo"].update(fato="fantasma"), "fato"),
    (lambda p: p["loja"]["tabelas"]["vendas"].update(fonte="nao_declarada"), "fonte"),
    (lambda p: p["loja"]["tabelas"]["vendas"].update(cabecalho_linha=0), "cabecalho_linha"),
])
def test_projeto_invalido_aponta_o_campo(mutacao, trecho):
    projeto = copy.deepcopy(PROJETO_OK)
    mutacao(projeto)
    problemas = validar_projetos(projeto)
    assert problemas and any(trecho in p for p in problemas), problemas


def test_carregar_invalido_falha_cedo_com_caminho(tmp_path):
    arquivo = tmp_path / "projetos.yaml"
    projeto = copy.deepcopy(PROJETO_OK)
    projeto["loja"]["tabelas"]["vendas"]["colunas"]["valor"]["tipo"] = "dinheiro"
    arquivo.write_text(yaml.safe_dump(projeto), encoding="utf-8")
    with pytest.raises(ConfiguracaoInvalida) as erro:
        cfg.carregar(arquivo)
    assert "projetos.loja.tabelas.vendas.colunas.valor.tipo" in str(erro.value)


def test_banco_valido():
    assert validar_bancos(copy.deepcopy(BANCO_OK)) == []


@pytest.mark.parametrize("mutacao,trecho", [
    (lambda b: b["erp"].update(conexao_origem_env="postgresql://user:" + "senha" + "@host/db"), "NOME"),
    (lambda b: b["erp"].update(conexao_destino_env="PG_ORIGEM_URL"), "mesma variável"),
    (lambda b: b["erp"].update(modelo_analitico="cubo"), "modelo_analitico"),
    (lambda b: b["erp"].update(tamanho_lote_extracao=0), "tamanho_lote_extracao"),
    (lambda b: b["erp"]["regras_tabelas"]["vendas"].update(papel="MEIO"), "papel"),
    (lambda b: b["erp"]["regras_tabelas"].update(fantasma={"papel": "DIM"}), "escopo"),
])
def test_banco_invalido_aponta_o_campo(mutacao, trecho):
    banco = copy.deepcopy(BANCO_OK)
    mutacao(banco)
    problemas = validar_bancos(banco)
    assert problemas and any(trecho in p for p in problemas), problemas


def test_eventos_validos_e_invalidos():
    ok = [{"evento": "Natal", "tipo": "sazonal", "prioridade": 2,
           "regra": {"tipo": "intervalo_anual", "inicio": "12-15", "fim": "12-25"}}]
    assert validar_eventos(ok) == []
    ruim = [{"evento": "X", "tipo": "sazonal", "prioridade": 1,
             "regra": {"tipo": "magia"}}]
    assert validar_eventos(ruim)
