"""Regressões da auditoria núcleo/qualidade (rodada 10/10)."""
import json
from datetime import date

import pandas as pd
import pytest


def test_particao_colisao_e_teto_preservam_anterior(tmp_path):
    from motor_lake.particoes import ErroParticao, gravar_particionado, ler_particionado
    df = pd.DataFrame({"regiao": ["Sul", "Norte"], "valor": [1, 2]})
    gravar_particionado(df, tmp_path, "t", ["regiao"])
    with pytest.raises(ErroParticao, match="mesma pasta"):
        gravar_particionado(pd.DataFrame({"regiao": [1, "1"], "valor": [1, 2]}),
                            tmp_path, "t", ["regiao"])
    assert len(ler_particionado(tmp_path / "t")) == 2  # anterior intacto
    with pytest.raises(ErroParticao, match="teto"):
        gravar_particionado(pd.DataFrame({"regiao": list(range(1001)),
                                          "valor": [1] * 1001}),
                            tmp_path, "t", ["regiao"])
    assert len(ler_particionado(tmp_path / "t")) == 2


def test_particao_filtro_barra_e_vazia(tmp_path):
    from motor_lake.particoes import gravar_particionado, ler_particionado
    df = pd.DataFrame({"regiao": ["/", "%2F"], "valor": [1, 2]})
    gravar_particionado(df, tmp_path, "t", ["regiao"])
    lido = ler_particionado(tmp_path / "t", filtros={"regiao": "/"})
    assert lido["valor"].tolist() == [1]
    gravar_particionado(df.iloc[0:0], tmp_path, "vazia", ["regiao"])
    assert "regiao" in ler_particionado(tmp_path / "vazia").columns


def test_listar_arquivos_particao_nao_e_copia(tmp_path):
    from motor_lake.motor import listar_arquivos
    for ano in ("2024", "2025"):
        pasta = tmp_path / f"ano={ano}"
        pasta.mkdir()
        (pasta / "dados.csv").write_text("a\n1\n", encoding="utf-8")
    validos, copias = listar_arquivos(tmp_path, "**/*.csv")
    assert len(validos) == 2 and copias == []


def test_fato_distintos_percentual_e_soma_vazia():
    from motor_lake.motor import construir_fato
    silver = {"v": pd.DataFrame({"pedido": [1, 1, 2], "cliente": ["a", "b", None],
                                 "valor": [None, None, 5.0]})}
    fato, _ = construir_fato("f", {"tabela": "v", "grao": ["pedido"],
                                   "medidas": {"cliente": "distintos",
                                               "valor": "soma"}},
                             silver, {}, {})
    linha1 = fato[fato["pedido"] == 1].iloc[0]
    assert linha1["cliente"] == 2
    assert pd.isna(linha1["valor"])  # soma de vazio não vira zero
    with pytest.raises(ValueError, match="percentual"):
        construir_fato("f", {"tabela": "v", "grao": ["pedido"],
                             "medidas": {"valor": "percentual"}}, silver, {}, {})


def test_regra_coluna_fantasma_e_derivada():
    from motor_lake.qualidade import validar_regras
    tabelas = {"v": ["qtd", "preco", "total", "faixa"]}
    regras = [
        {"tipo": "formula", "tabela": "v", "coluna": "total",
         "expressao": "qtd * precoo"},
        {"tipo": "comparacao", "tabela": "v", "coluna": "total",
         "coluna_comparacao": "fantasma"},
        {"tipo": "dominio", "tabela": "v", "coluna": "faixa",
         "valores": ["A"]},
    ]
    problemas = validar_regras(regras, tabelas)
    assert any("precoo" in p for p in problemas)
    assert any("fantasma" in p for p in problemas)
    assert not any("faixa" in p for p in problemas)


def test_delta_buraco_e_protocolo_malformado(tmp_path):
    from motor_lake.motor import _delta_ativos
    raiz = tmp_path / "ds"
    log = raiz / "_delta_log"
    log.mkdir(parents=True)
    (raiz / "a.parquet").write_bytes(b"x")
    (log / "00000000000000000000.json").write_text(
        json.dumps({"protocol": {"minReaderVersion": "abc"}}) + "\n" +
        json.dumps({"add": {"path": "a.parquet"}}), encoding="utf-8")
    (log / "00000000000000000002.json").write_text(
        json.dumps({"add": {"path": "a.parquet"}}), encoding="utf-8")
    ativos, _p, problemas = _delta_ativos(tmp_path, [raiz / "a.parquet"])
    assert ativos == [] and problemas


def test_compaction_adulterado_recusado(tmp_path):
    from motor_lake.compaction import compactar, usar_compactado, caminhos_compactado
    (tmp_path / "a.csv").write_text("valor\n1\n", encoding="utf-8")
    (tmp_path / "b.csv").write_text("valor\n2\n", encoding="utf-8")
    arquivos = [tmp_path / "a.csv", tmp_path / "b.csv"]
    compactar(tmp_path, "t", arquivos, {"colunas": {"valor": {"origem": "valor", "tipo": "numero"}}})
    df, _m, _c = usar_compactado(tmp_path, "t", arquivos)
    assert df is not None and len(df) == 2
    parquet, _ = caminhos_compactado(tmp_path, "t")
    adulterado = pd.read_parquet(parquet)
    adulterado.loc[0, "valor"] = "99999"
    adulterado.to_parquet(parquet, index=False)
    df2, _m2, _c2 = usar_compactado(tmp_path, "t", arquivos)
    assert df2 is None


def test_camada_schemas_e_validacao_nula():
    from transformacao.camada import aplicar_schemas
    schemas = {"bronze": "silver", "silver": "gold", "gold": "gold",
               "controle": "controle"}
    assert aplicar_schemas("SELECT * FROM bronze.v WHERE x='bronze.'", schemas) == \
        "SELECT * FROM silver.v WHERE x='bronze.'"


def test_enriquecimento_chave_vazia_nao_casa():
    from motor_lake.motor import enriquecer_dimensao
    dim = pd.DataFrame({"sk": [-1, 1], "cidade": ["Não informado", None],
                        "uf": ["Não informado", None]})
    silver = {"ref": pd.DataFrame({"cidade": [None], "uf": [None],
                                   "lat": [-99.0]})}
    enriquecida, _sem, preenchidas = enriquecer_dimensao(
        dim, {"tabela": "ref", "ligar": {"cidade": "cidade", "uf": "uf"},
              "trazer": ["lat"]}, silver)
    assert enriquecida["lat"].isna().all() and preenchidas == 0


def test_qualidade_frescor_futuro_e_referencial_numerico():
    from motor_lake.qualidade import avaliar_regras
    tabelas = {"v": pd.DataFrame({"data": [date(2099, 1, 1)], "id": [1.0]}),
               "ref": pd.DataFrame({"id": [1]})}
    regras = [
        {"tipo": "frescor", "tabela": "v", "coluna": "data", "max_dias": 7},
        {"tipo": "referencial", "tabela": "v", "coluna": "id",
         "tabela_referencia": "ref", "coluna_referencia": "id"},
    ]
    violacoes = avaliar_regras(tabelas, regras, referencia=date(2026, 1, 1))
    tipos = [v["tipo_regra"] for v in violacoes]
    assert "frescor" in tipos and "referencial" not in tipos


def test_feriado_janela_nao_vira_dia_nao_util():
    from transformacao.eventos import eh_feriado
    feriado = {"evento": "Natal", "tipo": "feriado", "prioridade": 1,
               "regra": {"tipo": "data_fixa_anual", "mes": 12, "dia": 25},
               "janela": {"dias_antes": 7}}
    assert eh_feriado(date(2026, 12, 25), [feriado])
    assert not eh_feriado(date(2026, 12, 20), [feriado])


def test_limpeza_negativo_a_direita():
    from motor_lake.limpeza import _conv_numero
    assert _conv_numero("1.234,56-") == (-1234.56, True)
