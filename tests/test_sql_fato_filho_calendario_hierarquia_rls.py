"""Regressao frente SQL (2026-12-13, regra do Gustavo).

Defeitos da analise de modelos que esta frente corrige na esteira SQL:
- fato filho (itens via pedidos) nao herdava tempo/cliente do pai:
  analisar item por mes/cliente exigia julgamento manual no Power BI;
- data futura plantada (2028) esticava o calendario com ano vazio;
- demais datas do fato (entrega, vencimento) ficavam cruas, sem
  calendario role-playing (relacao inativa + USERELATIONSHIP);
- hierarquias e RLS/OLS nao existiam na esteira SQL, nem aviso de
  ausencia; declarar era ignorado em silencio;
- dimensao so-chave por LGPD e medida morando em dimensao sem aviso
  (nao filtra / soma repetido); valor_total_texto duplicando
  valor_total no fato.
"""
import os
from datetime import date, timedelta

import pandas as pd
import pytest

from motor.contrato_semantico_sql import validar_contrato_semantico
from motor.gold_sql import _limites_calendario
from motor.modelo_powerbi_sql import (
    gerar_artefato_hierarquias_seguranca,
    montar_hierarquias,
    montar_seguranca,
)
from motor_lake.star_schema_html import escrever_star_schema_html, montar_modelo

PUBLICADAS = {
    "dim_clientes": {"tipo": "DIM", "colunas": ["sk_clientes", "cliente_id", "uf", "cidade"]},
    "dim_calendario": {"tipo": "DIM", "colunas": ["sk_tempo", "data", "ano", "nome_mes"]},
    "fato_pedidos": {"tipo": "FATO", "colunas": ["sk_id", "pedido_id", "custo"]},
}


def test_teto_calendario_padrao_declarado_e_sem_teto():
    padrao = _limites_calendario({})
    assert padrao["teto"] == date.today() + timedelta(days=366)
    declarado = _limites_calendario({"calendario": {"teto_data_futura": "2027-12-31"}})
    assert declarado["teto"] == date(2027, 12, 31)
    assert _limites_calendario({"calendario": {"sem_teto": True}})["teto"] is None
    with pytest.raises(ValueError, match="desconhecido"):
        _limites_calendario({"calendario": {"teto": "2027-12-31"}})
    with pytest.raises(ValueError, match="conflita"):
        _limites_calendario({"calendario": {"sem_teto": True,
                                            "teto_data_futura": "2027-12-31"}})


def test_hierarquia_e_rls_validados_contra_publicado():
    hierarquias = montar_hierarquias(
        {"geografia": {"tabela": "dim_clientes", "niveis": ["uf", "cidade"]}},
        PUBLICADAS)
    assert hierarquias[0]["niveis"] == ["uf", "cidade"]
    with pytest.raises(ValueError, match="não é coluna publicada"):
        montar_hierarquias(
            {"geo": {"tabela": "dim_clientes", "niveis": ["uf", "bairro"]}},
            PUBLICADAS)
    with pytest.raises(ValueError, match="é fato"):
        montar_hierarquias(
            {"x": {"tabela": "fato_pedidos", "niveis": ["pedido_id", "custo"]}},
            PUBLICADAS)
    papeis = montar_seguranca(
        {"papeis": {"sul": {"descricao": "Só Sul",
                            "filtros": [{"tabela": "dim_clientes", "coluna": "uf",
                                         "valores": ["PR", "SC", "RS"]}],
                            "objetos_ocultos": ["fato_pedidos.custo"]}}},
        PUBLICADAS)
    assert papeis[0]["filtros"][0]["expressao_dax"] == \
        "'dim_clientes'[uf] IN {\"PR\", \"SC\", \"RS\"}"
    with pytest.raises(ValueError, match="não está publicado"):
        montar_seguranca(
            {"papeis": {"x": {"filtros": [{"tabela": "dim_clientes",
                                           "coluna": "regiao",
                                           "valores": ["Sul"]}]}}},
            PUBLICADAS)
    with pytest.raises(ValueError, match="desconhecido"):
        montar_seguranca({"papeis": {"x": {"filtro": []}}}, PUBLICADAS)


def test_artefato_declara_ausencia_sem_inventar():
    artefato = gerar_artefato_hierarquias_seguranca("treino_x", {})
    assert "Nenhuma hierarquia declarada" in artefato
    assert "Nenhum papel de segurança" in artefato
    assert "TODOS os dados" in artefato


def test_contrato_preflight_calendario_hierarquia_seguranca():
    from motor.catalogo import InfoColuna, InfoTabela

    info = InfoTabela(schema="public", nome="pedidos", linhas_estimadas=1,
                      tamanho_mb=0.1,
                      colunas=[InfoColuna("pedido_id", "bigint", True)])
    cfg = {"exigir_metadados_semanticos": False,
           "calendario": {"teto_data_futura": "31/12/2027"},
           "hierarquias": {"geo": {"tabela": "dim_clientes", "niveis": ["uf"]}},
           "seguranca": {"papeis": {"vazio": {}}},
           "regras_tabelas": {"pedidos": {"papel": "FATO", "chave": "pedido_id",
                                          "datas_papel": ["data_entrega"],
                                          "herdar_dimensoes": "sim"}}}
    lacunas = validar_contrato_semantico([info], cfg)
    texto = " | ".join(lacunas)
    assert "calendario.teto_data_futura invalida" in texto
    assert "hierarquia geo" in texto
    assert "papel vazio" in texto
    assert "datas_papel aponta para coluna inexistente" in texto
    assert "herdar_dimensoes precisa ser" in texto


def _info(nome, colunas, papel):
    from motor.catalogo import InfoColuna, InfoTabela

    info = InfoTabela(schema="silver_frente", nome=nome, linhas_estimadas=3,
                      tamanho_mb=0.1,
                      colunas=[InfoColuna(c, "bigint", True) for c in colunas])
    info.papel_sugerido = papel
    return info


@pytest.mark.skipif(not os.getenv("PG_TESTE_URL"),
                    reason="integracao PostgreSQL sem PG_TESTE_URL")
def test_fato_filho_herda_papel_teto_e_registros_no_postgres(tmp_path):
    from sqlalchemy import create_engine, text

    from motor.gold_sql import construir_gold_staging

    engine = create_engine(os.environ["PG_TESTE_URL"])
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS silver_frente CASCADE"))
        conn.execute(text("CREATE SCHEMA silver_frente"))
        conn.execute(text(
            "CREATE TABLE silver_frente.clientes AS SELECT * FROM (VALUES "
            "(1,'PR','Curitiba'),(2,'SP','Sao Paulo')) v(cliente_id, uf, cidade)"))
        conn.execute(text(
            "CREATE TABLE silver_frente.produtos AS SELECT * FROM (VALUES "
            "(10, 50.0),(11, 80.0)) v(produto_id, preco)"))
        conn.execute(text(
            "CREATE TABLE silver_frente.entregadores AS SELECT * FROM (VALUES "
            "(7,'Ana'),(8,'Beto')) v(entregador_id, nome)"))
        conn.execute(text(
            "CREATE TABLE silver_frente.segmentos AS SELECT * FROM (VALUES "
            "(1,'Varejo')) v(segmento_id, nome)"))
        conn.execute(text(
            "CREATE TABLE silver_frente.pedidos AS SELECT * FROM (VALUES "
            "(100,1,DATE '2026-03-10',200.0,200.0),"
            "(101,2,DATE '2026-04-15',300.0,300.0),"
            "(102,99,DATE '2028-06-15',999.0,999.0)) "
            "v(pedido_id, cliente_id, data_pedido, valor_total, valor_total_texto)"))
        conn.execute(text(
            "CREATE TABLE silver_frente.itens AS SELECT * FROM (VALUES "
            "(1000,100,10,100.0),(1001,101,11,80.0),(1002,102,10,50.0),"
            "(1003,777,10,10.0)) v(item_id, pedido_id, produto_id, valor_item)"))
        conn.execute(text(
            "CREATE TABLE silver_frente.entregas AS SELECT * FROM (VALUES "
            "(500,100,7,DATE '2026-03-11',DATE '2026-03-14'),"
            "(501,101,8,DATE '2026-04-16',NULL)) "
            "v(entrega_id, pedido_id, entregador_id, data_envio, data_entrega)"))
    infos = [
        _info("clientes", ["cliente_id", "uf", "cidade"], "DIM"),
        _info("produtos", ["produto_id", "preco"], "DIM"),
        _info("entregadores", ["entregador_id", "nome"], "DIM"),
        _info("segmentos", ["segmento_id", "nome"], "DIM"),
        _info("pedidos", ["pedido_id", "cliente_id", "data_pedido",
                          "valor_total", "valor_total_texto"], "FATO"),
        _info("itens", ["item_id", "pedido_id", "produto_id", "valor_item"], "FATO"),
        _info("entregas", ["entrega_id", "pedido_id", "entregador_id",
                           "data_envio", "data_entrega"], "FATO"),
    ]
    cfg = {
        "schema_silver": "silver_frente", "schema_gold": "gold_frente",
        "schema_gold_staging": "gold_frente_stg", "modelo_analitico": "estrela",
        "tratamento_chaves_sem_correspondencia": "membro_desconhecido",
        "calendario": {"teto_data_futura": "2027-12-31"},
        "hierarquias": {"geografia": {"tabela": "dim_clientes",
                                      "niveis": ["uf", "cidade"]}},
        "seguranca": {"papeis": {"sul": {
            "filtros": [{"tabela": "dim_clientes", "coluna": "uf",
                         "valores": ["PR", "SC", "RS"]}]}}},
        "relacionamentos": [
            {"tabela_origem": "pedidos", "coluna_origem": "cliente_id",
             "tabela_destino": "clientes", "coluna_destino": "cliente_id"},
            {"tabela_origem": "itens", "coluna_origem": "produto_id",
             "tabela_destino": "produtos", "coluna_destino": "produto_id"},
            {"tabela_origem": "itens", "coluna_origem": "pedido_id",
             "tabela_destino": "pedidos", "coluna_destino": "pedido_id"},
            {"tabela_origem": "entregas", "coluna_origem": "entregador_id",
             "tabela_destino": "entregadores", "coluna_destino": "entregador_id"},
            {"tabela_origem": "entregas", "coluna_origem": "pedido_id",
             "tabela_destino": "pedidos", "coluna_destino": "pedido_id"},
        ],
        "regras_tabelas": {
            "clientes": {"papel": "DIM", "chave": "cliente_id",
                         "colunas": {"uf": {"classificacao": "INTERNO"},
                                     "cidade": {"classificacao": "INTERNO"}}},
            "produtos": {"papel": "DIM", "chave": "produto_id",
                         "colunas": {"preco": {"classificacao": "INTERNO",
                                               "uso_analitico": "medida"}}},
            "entregadores": {"papel": "DIM", "chave": "entregador_id",
                             "colunas": {"nome": {"classificacao": "DADO_PESSOAL"}}},
            "segmentos": {"papel": "DIM", "chave": "segmento_id",
                          "colunas": {"nome": {"classificacao": "INTERNO"}}},
            "pedidos": {"papel": "FATO", "chave": "pedido_id",
                        "coluna_data": "data_pedido"},
            "itens": {"papel": "FATO", "chave": "item_id"},
            "entregas": {"papel": "FATO", "chave": "entrega_id",
                         "coluna_data": "data_envio",
                         "colunas": {"data_entrega": {
                             "classificacao": "INTERNO",
                             "semantica": "data_hora",
                             "uso_analitico": "temporal"}}},
        },
    }
    gold = construir_gold_staging(engine, infos, cfg)
    with engine.connect() as conn:
        def colunas(tabela):
            return [r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='gold_frente_stg' AND table_name=:t "
                "ORDER BY ordinal_position"), {"t": tabela})]

        def fks(tabela):
            return {(r[0], r[1]) for r in conn.execute(text(
                "SELECT kcu.column_name, ccu.table_name "
                "FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu "
                "  ON tc.constraint_name = kcu.constraint_name "
                " AND tc.table_schema = kcu.table_schema "
                "JOIN information_schema.constraint_column_usage ccu "
                "  ON ccu.constraint_name = tc.constraint_name "
                "WHERE tc.constraint_type='FOREIGN KEY' "
                "  AND tc.table_schema='gold_frente_stg' "
                "  AND tc.table_name=:t"), {"t": tabela})}

        cols_itens = colunas("fato_itens")
        cols_entregas = colunas("fato_entregas")
        cols_pedidos = colunas("fato_pedidos")
        item_2028 = conn.execute(text(
            "SELECT sk_tempo, sk_clientes FROM gold_frente_stg.fato_itens "
            "WHERE item_id = 1002")).one()
        item_sem_pai = conn.execute(text(
            "SELECT sk_tempo, sk_clientes FROM gold_frente_stg.fato_itens "
            "WHERE item_id = 1003")).one()
        item_ok = conn.execute(text(
            "SELECT sk_tempo FROM gold_frente_stg.fato_itens "
            "WHERE item_id = 1000")).scalar()
        cal_max = conn.execute(text(
            "SELECT MAX(data) FROM gold_frente_stg.dim_calendario")).scalar()
        entrega = conn.execute(text(
            "SELECT sk_tempo, sk_tempo_entrega, sk_tempo_pedidos, sk_clientes "
            "FROM gold_frente_stg.fato_entregas WHERE entrega_id = 500")).one()
        fks_por_tabela = {t: fks(t) for t in
                          ("fato_pedidos", "fato_itens", "fato_entregas")}

    # fato filho herda tempo + cliente do pai, com FK real e degenerada
    assert "sk_clientes" in cols_itens and "sk_tempo" in cols_itens
    assert "pedido_id" in cols_itens
    assert ("sk_clientes", "dim_clientes") in fks_por_tabela["fato_itens"]
    assert ("sk_tempo", "dim_calendario") in fks_por_tabela["fato_itens"]
    assert item_ok == 20260310
    # pedido de 2028 acima do teto: item cai no -1, calendario nao estica
    assert item_2028[0] == -1
    assert cal_max <= date(2027, 12, 31)
    assert gold["calendario"]["datas_fora_do_intervalo"][0]["acima_do_teto"] == 1
    # item sem pai: -1 nas herdadas, contado no registro de heranca
    assert tuple(item_sem_pai) == (-1, -1)
    heranca_itens = next(h for h in gold["herancas"]
                         if h["fato_filho"] == "fato_itens")
    assert heranca_itens["linhas_sem_pai"] == 1
    assert {h["dim"] for h in heranca_itens["dimensoes_herdadas"]} == \
        {"dim_clientes", "dim_calendario"}
    assert gold["tabelas"]["fato_itens"]["chaves_degeneradas"] == ["pedido_id"]
    # entregas: tempo proprio ativo, entrega papel inativo, tempo do pai
    # inativo nomeado, cliente herdado
    assert "sk_tempo_entrega" in cols_entregas
    assert "sk_tempo_pedidos" in cols_entregas
    assert tuple(entrega) == (20260311, 20260314, 20260310,
                              entrega[3]) and entrega[3] != -1
    rels = {(r["fato"], r["coluna_fato"]): r for r in gold["relacionamentos"]}
    assert rels[("fato_entregas", "sk_tempo_entrega")]["ativa"] is False
    assert "USERELATIONSHIP" in rels[("fato_entregas", "sk_tempo_entrega")]["instrucao"]
    assert rels[("fato_entregas", "sk_tempo_pedidos")]["ativa"] is False
    assert rels[("fato_itens", "sk_clientes")]["tipo_relacao"] == "herdada_fato_pai"
    # FKs reais == relacoes do modelo (HTML), incluindo inativas
    for tabela in ("fato_pedidos", "fato_itens", "fato_entregas"):
        fk_reais = fks_por_tabela[tabela]
        rel_modelo = {(r["coluna_fato"], r["dim"])
                      for r in gold["relacionamentos"] if r["fato"] == tabela}
        assert fk_reais == rel_modelo, tabela
    # valor_total_texto duplicado fora da Gold, com registro
    assert "valor_total_texto" not in cols_pedidos
    assert any(c["coluna"] == "valor_total_texto" and not c["publicada"]
               for c in gold["colunas_nao_publicadas"])
    # dimensao so-chave e medida em dimensao avisadas
    assert gold["tabelas"]["dim_entregadores"]["dimensao_so_chave"] is True
    assert gold["tabelas"]["dim_produtos"]["medidas_dimensao"] == ["preco"]
    # hierarquia/RLS declarados validados e no modelo
    assert gold["hierarquias"][0]["nome"] == "geografia"
    assert gold["seguranca"][0]["nome"] == "sul"
    assert not any("Nenhuma hierarquia" in a for a in gold["avisos_modelo"])
    # dimensao desconectada registrada, nunca em silencio
    assert any("dim_segmentos está publicada mas desconectada" in a
               for a in gold["avisos_modelo"])

    # HTML igual ao publicado: inativa, heranca, registros, RLS
    contexto = {
        "nome": "treino_frente", "projeto": {"modelo": {}, "descricao": ""},
        "dims": {}, "fatos": {}, "calendario": pd.DataFrame(), "silver": {},
        "_gold_info": gold, "_modelo_analitico": "estrela",
    }
    modelo = montar_modelo(contexto)
    assert modelo["modelo_sql"] is True
    assert any(r["ativa"] is False for r in modelo["relacoes"])
    destino = tmp_path / "treino_frente_star_schema.html"
    escrever_star_schema_html(contexto, destino)
    html = destino.read_text(encoding="utf-8")
    for trecho in ("USERELATIONSHIP", "geografia", "'dim_clientes'[uf]",
                   "valor_total_texto", "chave degenerada",
                   "dimensão só-chave", "Não resumir",
                   "Teto de data futura", "fato_itens",
                   "Hierarquias e segurança", "Registros: o que não foi ligado"):
        assert trecho in html, trecho


@pytest.mark.skipif(not os.getenv("PG_TESTE_URL"),
                    reason="integracao PostgreSQL sem PG_TESTE_URL")
def test_heranca_impossivel_e_desligada_registradas():
    from sqlalchemy import create_engine, text

    from motor.gold_sql import construir_gold_staging

    engine = create_engine(os.environ["PG_TESTE_URL"])
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS silver_frente2 CASCADE"))
        conn.execute(text("CREATE SCHEMA silver_frente2"))
        conn.execute(text(
            "CREATE TABLE silver_frente2.clientes AS SELECT * FROM (VALUES "
            "(1,'PR')) v(cliente_id, uf)"))
        # pai com chave duplicada: herdar multiplicaria o filho
        conn.execute(text(
            "CREATE TABLE silver_frente2.pedidos AS SELECT * FROM (VALUES "
            "(100,1),(100,1)) v(pedido_id, cliente_id)"))
        conn.execute(text(
            "CREATE TABLE silver_frente2.itens AS SELECT * FROM (VALUES "
            "(1000,100,10.0)) v(item_id, pedido_id, valor_item)"))
        conn.execute(text(
            "CREATE TABLE silver_frente2.devolucoes AS SELECT * FROM (VALUES "
            "(900,100,5.0)) v(devolucao_id, pedido_id, valor)"))
    infos = [
        _info("clientes", ["cliente_id", "uf"], "DIM"),
        _info("pedidos", ["pedido_id", "cliente_id"], "FATO"),
        _info("itens", ["item_id", "pedido_id", "valor_item"], "FATO"),
        _info("devolucoes", ["devolucao_id", "pedido_id", "valor"], "FATO"),
    ]
    for info in infos:
        info.schema = "silver_frente2"
    cfg = {
        "schema_silver": "silver_frente2", "schema_gold": "gold_frente2",
        "schema_gold_staging": "gold_frente2_stg", "modelo_analitico": "estrela",
        "tratamento_chaves_sem_correspondencia": "membro_desconhecido",
        "relacionamentos": [
            {"tabela_origem": "pedidos", "coluna_origem": "cliente_id",
             "tabela_destino": "clientes", "coluna_destino": "cliente_id"},
            {"tabela_origem": "itens", "coluna_origem": "pedido_id",
             "tabela_destino": "pedidos", "coluna_destino": "pedido_id"},
            {"tabela_origem": "devolucoes", "coluna_origem": "pedido_id",
             "tabela_destino": "pedidos", "coluna_destino": "pedido_id"},
        ],
        "regras_tabelas": {
            "clientes": {"papel": "DIM", "chave": "cliente_id",
                         "colunas": {"uf": {"classificacao": "INTERNO"}}},
            "pedidos": {"papel": "FATO", "chave": "pedido_id"},
            "itens": {"papel": "FATO", "chave": "item_id"},
            "devolucoes": {"papel": "FATO", "chave": "devolucao_id",
                           "herdar_dimensoes": False},
        },
    }
    gold = construir_gold_staging(engine, infos, cfg)
    por_filho = {h["fato_filho"]: h for h in gold["herancas"]}
    assert "duplicada" in por_filho["fato_itens"]["motivo"]
    assert por_filho["fato_itens"]["instrucao_manual"]
    assert "desligada" in por_filho["fato_devolucoes"]["motivo"]
    assert "sk_clientes" not in gold["tabelas"]["fato_itens"]["colunas"]
    # ausencia de hierarquia/RLS declarada, nao silenciosa
    assert any("Nenhuma hierarquia" in a for a in gold["avisos_modelo"])
    assert any("Nenhum papel de segurança" in a for a in gold["avisos_modelo"])
    artefato = gerar_artefato_hierarquias_seguranca("treino_frente2", gold)
    assert "Nenhuma hierarquia declarada" in artefato
