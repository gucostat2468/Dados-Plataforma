"""Esteira de fontes publica modelo de verdade (não finge star schema).

Regressões da auditoria de modelos (seção fontes): segundo fato/TABELA
sumindo, fato adivinhado por tamanho, dimensão desconectada por nome
diferente, medida somando atributo de dimensão, chave composta
truncada, duplicidade de dimensão sem contagem, HTML com -1
inexistente/DISTINCTCOUNT em nome e config morta
(medidas/dimensoes/limite_linhas por tabela).
"""
import json
import sqlite3

import pandas as pd
import pytest

from motor.fontes import ErroFonte, ler_fonte, validar_config_fonte
from motor.relatorio_fonte import construir_contexto, gerar_relatorio_fonte
from motor_lake.star_schema_html import montar_modelo


def _banco(caminho):
    con = sqlite3.connect(caminho)
    con.executescript(
        """
        CREATE TABLE vendas(id INTEGER, produto_cod INTEGER,
                            vendedor_cod INTEGER, gerente_cod INTEGER,
                            data_venda TEXT, valor REAL);
        CREATE TABLE devolucoes(id INTEGER, produto_cod INTEGER,
                                data_dev TEXT, valor REAL);
        CREATE TABLE produtos(produto_id INTEGER, nome_produto TEXT,
                              preco REAL, categoria TEXT);
        CREATE TABLE funcionarios(funcionario_id INTEGER, nome TEXT);
        CREATE TABLE auditoria(id INTEGER, evento TEXT);
        INSERT INTO produtos VALUES
          (1,'Mouse',50.0,'Periféricos'),(1,'Mouse Pro',55.0,'Periféricos'),
          (2,'Teclado',100.0,'Periféricos');
        INSERT INTO funcionarios VALUES(10,'Ana'),(20,'Beto');
        INSERT INTO vendas VALUES
          (1,1,10,20,'2026-01-10',200.0),(2,1,20,10,'2026-01-11',200.0),
          (3,2,10,20,'2026-02-10',300.0),(4,99,10,20,'2026-02-11',10.0);
        INSERT INTO devolucoes VALUES(1,2,'2026-03-01',300.0);
        INSERT INTO auditoria VALUES(1,'login');
        """)
    con.commit()
    con.close()
    return caminho


def _cfg(db, **extra):
    cfg = {"tipo": "sqlite", "arquivo": str(db),
           "tabelas": {
               "vendas": {"papel": "FATO", "chave": "id",
                          "coluna_data": "data_venda"},
               "devolucoes": {"papel": "FATO", "chave": "id",
                              "coluna_data": "data_dev"},
               "produtos": {"papel": "DIM", "chave": "produto_id"},
               "funcionarios": {"papel": "DIM", "chave": "funcionario_id"},
               "auditoria": {"papel": "TABELA", "chave": "id"}},
           "relacionamentos": [
               {"tabela_origem": "vendas", "coluna_origem": "produto_cod",
                "tabela_destino": "produtos", "coluna_destino": "produto_id"},
               {"tabela_origem": "devolucoes", "coluna_origem": "produto_cod",
                "tabela_destino": "produtos", "coluna_destino": "produto_id"},
               {"tabela_origem": "vendas", "coluna_origem": "vendedor_cod",
                "tabela_destino": "funcionarios",
                "coluna_destino": "funcionario_id"},
               {"tabela_origem": "vendas", "coluna_origem": "gerente_cod",
                "tabela_destino": "funcionarios",
                "coluna_destino": "funcionario_id"}]}
    cfg.update(extra)
    return cfg


def test_modelo_publicado_todos_fatos_tabela_e_manifesto(tmp_path):
    resultado = gerar_relatorio_fonte("loja", _cfg(_banco(tmp_path / "loja.db")),
                                     tmp_path / "saida")
    modelo = resultado["modelo"]
    for arquivo in ("fato_vendas.parquet", "fato_devolucoes.parquet",
                    "dim_produtos.parquet", "dim_calendario.parquet",
                    "auditoria.parquet", "_manifesto.json"):
        assert (modelo / arquivo).exists(), arquivo
    manifesto = json.loads(resultado["manifesto"].read_text(encoding="utf-8"))
    tipos = {t["nome"]: t["tipo"] for t in manifesto["tabelas_modelo"]}
    assert tipos["fato_vendas"] == tipos["fato_devolucoes"] == "FATO"
    assert tipos["auditoria"] == "TABELA_SEM_MODELO"
    assert any(t["tabela"] == "auditoria" and "papel" in t["motivo"]
               for t in manifesto["tabelas_sem_modelo"])
    # papel vendedor/gerente: duas cópias publicadas da mesma dimensão
    assert (modelo / "dim_funcionarios_vendedor.parquet").exists()
    assert (modelo / "dim_funcionarios_gerente.parquet").exists()
    vendas = pd.read_parquet(modelo / "fato_vendas.parquet")
    assert {"sk_produtos", "sk_funcionarios_vendedor",
            "sk_funcionarios_gerente", "data", "valor"} <= set(vendas.columns)
    assert "produto_cod" not in vendas.columns  # FK virou SK
    # órfã produto 99 cai no membro -1 real
    assert (vendas["sk_produtos"] == -1).sum() == 1
    produtos = pd.read_parquet(modelo / "dim_produtos.parquet")
    assert produtos.iloc[0]["sk_produtos"] == -1
    assert len(produtos) == 3  # -1 + Mouse + Teclado (duplicada resolvida)
    # conflito de duplicidade contado, não silencioso
    conflito = next(c for c in manifesto["conflitos_dimensao"]
                    if c["dimensao"] == "dim_produtos")
    assert conflito["linhas_chave_repetida"] == 1
    assert conflito["linhas_em_conflito"] == 2
    assert set(conflito["atributos_divergentes"]) == {"nome_produto", "preco"}
    # HTML aponta para a pasta modelo que existe e DAX tem medida de valor
    html = (tmp_path / "saida" / "loja_star_schema.html").read_text(
        encoding="utf-8")
    assert str(modelo.resolve()) in html
    assert "SUM('fato_vendas'[valor])" in html
    assert "DISTINCTCOUNT('dim_produtos'[nome_produto])" not in html
    assert "DISTINCTCOUNT('dim_produtos'[sk_produtos])" in html


def test_html_fiel_ao_publicado_linhas_e_orfas(tmp_path):
    db = _banco(tmp_path / "loja.db")
    cfg = _cfg(db)
    tabelas, linhagem = ler_fonte("loja", cfg)
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    dados = montar_modelo(contexto)
    por_nome = {t["nome"]: t for t in dados["tabelas"]}
    # dimensão: linhas sem o -1 (que existe de verdade no publicado)
    assert por_nome["dim_produtos"]["linhas"] == \
        len(contexto["dims"]["dim_produtos"]) - 1 == 2
    assert por_nome["fato_vendas"]["linhas"] == 4
    assert por_nome["fato_devolucoes"]["linhas"] == 1
    rel = next(r for r in dados["relacoes"]
               if r["fato"] == "fato_vendas" and r["dim"] == "dim_produtos")
    assert rel["col_fato"] == rel["col_dim"] == "sk_produtos"
    assert rel["sem_par"] == 1
    # segundo fato também entra no relatório
    assert "resumo_devolucoes" in contexto["relatorios"]


def test_sem_fato_erro_nomeado_sem_adivinhar(tmp_path):
    db = _banco(tmp_path / "loja.db")
    cfg = {"tipo": "sqlite", "arquivo": str(db),
           "tabelas": {"vendas": {"papel": "TABELA"},
                       "produtos": {"papel": "DIM", "chave": "produto_id"}}}
    tabelas, linhagem = ler_fonte("loja", cfg)
    with pytest.raises(ErroFonte, match="sem tabela FATO declarada"):
        construir_contexto("loja", cfg, tabelas, linhagem)


def test_dimensao_nome_diferente_sem_relacionamento_registra_motivo(tmp_path):
    db = _banco(tmp_path / "loja.db")
    cfg = _cfg(db)
    del cfg["relacionamentos"]
    tabelas, linhagem = ler_fonte("loja", cfg)
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    motivos = contexto["_modelo_fonte"]["relacionamentos_nao_publicados"]
    assert any(m["origem"] == "vendas" and m["destino"] == "produtos"
               and "desconectada" in m["motivo"]
               and "relacionamentos" in m["motivo"] for m in motivos)
    # dimensão continua publicada, fato sem SK dela (nada fingido)
    assert "dim_produtos" in contexto["dims"]
    assert "sk_produtos" not in contexto["fatos"]["fato_vendas"].columns
    assert any(not ok and "desconectada" in nome
               for nome, _v, ok in contexto["resultado"]["validacoes"])


def test_chave_composta_nao_trunca(tmp_path):
    con = sqlite3.connect(tmp_path / "composta.db")
    con.executescript(
        """
        CREATE TABLE vendas(id INTEGER, loja_cod INTEGER, produto_cod INTEGER,
                            data_venda TEXT, valor REAL);
        CREATE TABLE precos(loja_id INTEGER, produto_id INTEGER, preco REAL);
        INSERT INTO precos VALUES(1,1,50.0),(2,1,60.0);
        INSERT INTO vendas VALUES(1,1,1,'2026-01-10',200.0),
                                 (2,2,1,'2026-01-11',200.0),
                                 (3,3,1,'2026-01-12',200.0);
        """)
    con.commit(); con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(tmp_path / "composta.db"),
           "tabelas": {
               "vendas": {"papel": "FATO", "chave": "id",
                          "coluna_data": "data_venda"},
               "precos": {"papel": "DIM", "chave": ["loja_id", "produto_id"]}},
           "relacionamentos": [
               {"tabela_origem": "vendas",
                "coluna_origem": ["loja_cod", "produto_cod"],
                "tabela_destino": "precos",
                "coluna_destino": ["loja_id", "produto_id"]}]}
    tabelas, linhagem = ler_fonte("loja", cfg)
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    fato = contexto["fatos"]["fato_vendas"]
    dim = contexto["dims"]["dim_precos"]
    # (1,1) e (2,1) são membros diferentes; (3,1) é órfã -> -1
    assert len(dim) == 3
    assert fato["sk_precos"].tolist()[:2] != [fato["sk_precos"].iloc[0]] * 2
    assert fato["sk_precos"].iloc[2] == -1
    assert contexto["projeto"]["modelo"]["dimensoes"]["dim_precos"]["chave"] == \
        ["loja_id", "produto_id"]


def test_medida_atributo_dimensao_proibida_e_inferida_so_do_fato(tmp_path):
    db = _banco(tmp_path / "loja.db")
    cfg = _cfg(db)
    cfg["tabelas"]["vendas"]["medidas"] = {
        "receita": {"soma": "valor", "formato": "moeda"},
        "preco_somado": {"soma": "preco", "formato": "moeda"}}
    tabelas, linhagem = ler_fonte("loja", cfg)
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    proibidas = contexto["_modelo_fonte"]["medidas_proibidas_como_oficiais"]
    assert any(p["medida"] == "preco_somado"
               and "atributo de dimensão" in p["motivo"] for p in proibidas)
    resumo = contexto["relatorios"]["resumo_geral"][0]
    assert "preco_somado" not in resumo.columns
    assert resumo["receita"].iloc[0] == 710.0
    # sem declaração, a inferida também não soma preço da dimensão nem FK
    cfg2 = _cfg(db)
    tabelas, linhagem = ler_fonte("loja", cfg2)
    contexto2 = construir_contexto("loja", cfg2, tabelas, linhagem)
    resumo2 = contexto2["relatorios"]["resumo_geral"][0]
    assert "preco" not in resumo2.columns
    assert "produto_cod" not in resumo2.columns
    assert resumo2["valor"].iloc[0] == 710.0


def test_config_medidas_dimensoes_e_limite_por_tabela_funcionam(tmp_path):
    db = _banco(tmp_path / "loja.db")
    cfg = _cfg(db)
    cfg["tabelas"]["vendas"]["dimensoes"] = ["produtos"]
    cfg["tabelas"]["vendas"]["medidas"] = {"receita": {"soma": "valor"}}
    cfg["tabelas"]["vendas"]["limite_linhas"] = 2
    assert validar_config_fonte("loja", cfg) == []
    tabelas, linhagem = ler_fonte("loja", cfg)
    assert len(tabelas["vendas"]) == 2
    assert linhagem[0]["truncado"] is True
    assert linhagem[0]["limite_linhas"] == 2
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    # dimensoes declaradas: funcionarios fora do fato vendas, com motivo
    fato_cfg = contexto["projeto"]["modelo"]["fatos"]["fato_vendas"]
    assert fato_cfg["dimensoes"] == ["dim_produtos"]
    assert any(m["destino"] == "funcionarios"
               and "não declarada em dimensoes" in m["motivo"]
               for m in contexto["_modelo_fonte"]
               ["relacionamentos_nao_publicados"])
    # config morta reprova claro
    cfg_morta = _cfg(db, dimensoes=["produtos"])
    assert any("analise.dimensoes" in p
               for p in validar_config_fonte("loja", cfg_morta))
    cfg_ruim = _cfg(db)
    cfg_ruim["tabelas"]["vendas"]["dimensoes"] = ["estado"]
    assert any("não é uma tabela declarada" in p
               for p in validar_config_fonte("loja", cfg_ruim))
    cfg_limite = _cfg(db)
    cfg_limite["tabelas"]["vendas"]["limite_linhas"] = 0
    assert any("limite_linhas" in p
               for p in validar_config_fonte("loja", cfg_limite))
    cfg_rel = _cfg(db, relacionamentos=[
        {"tabela_origem": "vendas", "coluna_origem": ["a", "b"],
         "tabela_destino": "produtos", "coluna_destino": "produto_id"}])
    assert any("mesmo tamanho" in p
               for p in validar_config_fonte("loja", cfg_rel))


def test_snowflake_e_fato_fato_registrados(tmp_path):
    con = sqlite3.connect(tmp_path / "snow.db")
    con.executescript(
        """
        CREATE TABLE pedidos(id INTEGER, cliente_cod INTEGER,
                             data_pedido TEXT, valor REAL);
        CREATE TABLE itens(id INTEGER, pedido_cod INTEGER, valor REAL);
        CREATE TABLE clientes(cliente_id INTEGER, cidade_cod INTEGER,
                              nome_cliente TEXT);
        CREATE TABLE cidades(cidade_id INTEGER, cidade TEXT);
        INSERT INTO cidades VALUES(1,'São Paulo'),(2,'Recife');
        INSERT INTO clientes VALUES(10,1,'Ana'),(20,99,'Beto');
        INSERT INTO pedidos VALUES(1,10,'2026-01-10',100.0),
                                   (2,20,'2026-01-11',200.0);
        INSERT INTO itens VALUES(1,1,60.0),(2,1,40.0);
        """)
    con.commit(); con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(tmp_path / "snow.db"),
           "tabelas": {
               "pedidos": {"papel": "FATO", "chave": "id",
                           "coluna_data": "data_pedido"},
               "itens": {"papel": "FATO", "chave": "id"},
               "clientes": {"papel": "DIM", "chave": "cliente_id"},
               "cidades": {"papel": "DIM", "chave": "cidade_id"}},
           "relacionamentos": [
               {"tabela_origem": "pedidos", "coluna_origem": "cliente_cod",
                "tabela_destino": "clientes", "coluna_destino": "cliente_id"},
               {"tabela_origem": "clientes", "coluna_origem": "cidade_cod",
                "tabela_destino": "cidades", "coluna_destino": "cidade_id"},
               {"tabela_origem": "itens", "coluna_origem": "pedido_cod",
                "tabela_destino": "pedidos", "coluna_destino": "id"}]}
    tabelas, linhagem = ler_fonte("loja", cfg)
    contexto = construir_contexto("loja", cfg, tabelas, linhagem)
    dim_clientes = contexto["dims"]["dim_clientes"]
    assert "sk_cidades" in dim_clientes.columns
    # cliente 20 aponta cidade 99 inexistente -> -1, contado
    publicado = next(r for r in contexto["_modelo_fonte"]
                     ["relacionamentos_publicados"]
                     if r["tipo"] == "dimensao_dimensao_snowflake")
    assert publicado["orfas"] == 1
    assert any(m["origem"] == "itens" and m["destino"] == "pedidos"
               and "fato→fato" in m["motivo"]
               for m in contexto["_modelo_fonte"]
               ["relacionamentos_nao_publicados"])
    # itens continua fato publicado com a chave degenerada
    assert "pedido_cod" in contexto["fatos"]["fato_itens"].columns
