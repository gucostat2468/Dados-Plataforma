import json
import zipfile
from pathlib import Path

import pandas as pd
import pytest
import yaml

from motor.auditoria import auditar_parquet_vs_gold
from motor.catalogo import (
    InfoColuna,
    InfoTabela,
    detectar_schema_drift,
    eh_coluna_lgpd,
    filtrar_tabelas_selecionadas,
)
from motor.conexao import quote_ident
from motor.contrato_semantico_sql import validar_contrato_semantico
from motor.diagrama_powerbi import gerar_diagrama_e_dax
from motor.exportador_parquet import (
    _exportar_consulta_parquet,
    _exportar_dataframe_parquet,
)
from motor.gold_sql import _coluna_excluida_da_gold
from motor.silver_sql import construir_select_silver, normalizar_nome
from motor_lake.relatorio_completo import Livro, _pessoal, escrever_relatorio_completo


def test_quote_ident_bloqueia_injection():
    assert quote_ident("vendas_2026") == '"vendas_2026"'
    with pytest.raises(ValueError):
        quote_ident("vendas; DROP TABLE clientes;--")


def test_filtrar_tabelas_wildcard_e_lista():
    todas = [
        {"nome": "vendas", "linhas_estimadas": 500, "tamanho_mb": 1.2},
        {"nome": "clientes", "linhas_estimadas": 100, "tamanho_mb": 0.2},
        {"nome": "log_sistema", "linhas_estimadas": 9000, "tamanho_mb": 10.0},
    ]
    res_all = filtrar_tabelas_selecionadas(todas, "*", ignorar=["log_*"])
    assert [t["nome"] for t in res_all] == ["vendas", "clientes"]

    res_list = filtrar_tabelas_selecionadas(todas, ["vendas"])
    assert [t["nome"] for t in res_list] == ["vendas"]


def test_lgpd_e_normalizacao():
    assert eh_coluna_lgpd("email") is True
    assert eh_coluna_lgpd("cpf_cliente") is True
    assert eh_coluna_lgpd("valor_venda") is False
    assert normalizar_nome("Valor Bruto (R$)") == "valor_bruto_r"


def test_construir_select_silver_moeda_e_data():
    info = InfoTabela(
        schema="public",
        nome="vendas",
        linhas_estimadas=100,
        tamanho_mb=0.5,
        colunas=[
            InfoColuna("id_venda", "integer", False, eh_pk=True),
            InfoColuna("valor_bruto", "text", True),
            InfoColuna("data_venda", "character varying", True),
            InfoColuna("estado", "text", True),
        ],
    )
    exprs = construir_select_silver(info, "public", {"colunas": {
        "valor_bruto": {"semantica": "valor_monetario"},
        "data_venda": {"semantica": "data_hora"},
        "estado": {"normalizacao": "maiusculas"},
    }})
    assert any("numeric(18,2)" in e for e in exprs)
    # data so converte depois de validar o calendario (make_date);
    # cast/TO_DATE direto derrubava a rodada com 2026-02-30
    assert any("make_date" in e for e in exprs)
    assert not any("TO_DATE" in e for e in exprs)
    assert any("UPPER(" in e for e in exprs)


def test_schema_drift_detecta_mudancas(tmp_path: Path):
    man = tmp_path / "_manifesto.json"
    man.write_text(json.dumps({
        "schema_origem": {
            "vendas": {"id_venda": "integer", "valor_bruto": "numeric", "desconto": "numeric"}
        }
    }), encoding="utf-8")
    atual = [
        InfoTabela(
            schema="public", nome="vendas", linhas_estimadas=10, tamanho_mb=0.1,
            colunas=[
                InfoColuna("id_venda", "integer", False),
                InfoColuna("valor_bruto", "text", True),   # tipo mudou!
                InfoColuna("frete", "numeric", True),      # coluna nova! (desconto sumiu!)
            ],
        )
    ]
    alertas = detectar_schema_drift(atual, man)
    tipos = {a["tipo"] for a in alertas}
    assert tipos == {"COLUNA_REMOVIDA", "COLUNA_NOVA", "TIPO_ALTERADO"}


def test_exportacao_parquet_simples_e_particionada(tmp_path: Path):
    df = pd.DataFrame({
        "sk_id": [1, 2, 3],
        "data_venda": pd.to_datetime(["2025-12-15", "2026-01-10", "2026-02-20"]),
        "valor_bruto": [100.0, 250.5, 400.0],
    })
    arqs_s = _exportar_dataframe_parquet(df, tmp_path / "simples", "fato_vendas", particionar_por_ano=False)
    assert arqs_s == ["simples/fato_vendas.parquet"]

    arqs_p = _exportar_dataframe_parquet(df, tmp_path / "part", "fato_vendas", particionar_por_ano=True, coluna_data="data_venda")
    assert len(arqs_p) == 2
    assert len(pd.read_parquet(tmp_path / "part")) == 3


def test_exportacao_parquet_tabela_vazia_preserva_schema(tmp_path: Path):
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE vazio (id INTEGER, nome TEXT)")
    saida = tmp_path / "vazio"
    arquivos = _exportar_consulta_parquet(engine, "SELECT * FROM vazio", saida)
    df = pd.read_parquet(saida)
    assert len(arquivos) == 1
    assert list(df.columns) == ["id", "nome"]
    assert df.empty
    engine.dispose()


def test_exportacao_gold_plana_sem_subpastas_com_multiplos_lotes(tmp_path: Path):
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE fato_vendas (id INTEGER, total REAL)")
        conn.exec_driver_sql("INSERT INTO fato_vendas VALUES (1, 10.0), (2, 20.0), (3, 30.0)")
    modelo = tmp_path / "modelo"
    arquivos = _exportar_consulta_parquet(
        engine, "SELECT * FROM fato_vendas", modelo / "fato_vendas",
        batch_size=2, pasta_relativa=modelo, layout_plano=True,
    )

    assert arquivos == ["fato_vendas__part-00000.parquet", "fato_vendas__part-00001.parquet"]
    assert not any(p.is_dir() for p in modelo.iterdir())
    assert len(pd.read_parquet([modelo / arquivo for arquivo in arquivos])) == 3
    engine.dispose()


def test_auditoria_garante_gold_parquet_no_layout_plano(tmp_path: Path):
    from motor.auditoria import auditar_parquet_vs_gold

    pd.DataFrame({"id": [1, 2]}).to_parquet(tmp_path / "dim_produtos.parquet", index=False)
    pd.DataFrame({"id": [1, 2, 3]}).to_parquet(tmp_path / "fato_vendas__part-00000.parquet", index=False)
    reconciliacao = {"checagens": [], "avisos": [], "total_orfaos": 0, "divergencia_max": 0}
    resultado = auditar_parquet_vs_gold(
        tmp_path,
        {"tabelas": {"dim_produtos": {"linhas": 2}, "fato_vendas": {"linhas": 3}}},
        reconciliacao,
    )

    assert resultado["aprovado"]
    assert all(c["ok"] for c in resultado["checagens"])


def test_relatorio_sql_ordena_ranking_de_produtos_por_unidades():
    from sqlalchemy import create_engine

    from motor.relatorio_analitico_sql import construir_relatorios_negocio

    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS gold")
        conn.exec_driver_sql("CREATE TABLE gold.fato_vendas (sk_produto INTEGER, quantidade INTEGER, valor REAL)")
        conn.exec_driver_sql("INSERT INTO gold.fato_vendas VALUES (1, 2, 20), (2, 8, 80), (1, 3, 30)")
        conn.exec_driver_sql("CREATE TABLE gold.dim_produtos (sk_produto INTEGER, nome TEXT)")
        conn.exec_driver_sql("INSERT INTO gold.dim_produtos VALUES (1, 'Arroz'), (2, 'Cafe')")
    cfg = {"relatorios": {"top_produtos": {
        "titulo": "Produtos mais vendidos", "fato": "fato_vendas",
        "agrupar_por": ["dim_produtos.nome"], "ordenar_por": "unidades DESC", "limite_resultados": 1,
        "medidas": {"unidades": {"soma": "quantidade", "formato": "inteiro"}},
    }}}
    gold = {
        "schema_staging": "gold",
        "tabelas": {
            "fato_vendas": {"tipo": "FATO", "colunas": ["sk_produto", "quantidade", "valor"]},
            "dim_produtos": {"tipo": "DIM", "colunas": ["sk_produto", "nome"]},
        },
        "relacionamentos": [{"fato": "fato_vendas", "dim": "dim_produtos",
                              "coluna_fato": "sk_produto", "coluna_dim": "sk_produto"}],
    }

    dados, definicoes = construir_relatorios_negocio(engine, cfg, gold)

    assert dados["top_produtos"][0].to_dict("records") == [{"nome": "Cafe", "unidades": 8}]
    assert definicoes["top_produtos"]["resultado_truncado"] is True
    assert definicoes["top_produtos"]["grupos_retornados"] == 1
    engine.dispose()


def test_contrato_sql_explora_marcas_estados_status_e_cruzamentos():
    from sqlalchemy import create_engine

    from motor.relatorio_analitico_sql import construir_relatorios_negocio

    configuracao = yaml.safe_load(Path("config/bancos.yaml").read_text(encoding="utf-8"))
    cfg_banco = configuracao["bancos"]["treino_erp"]
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("ATTACH DATABASE ':memory:' AS gold")
        conn.exec_driver_sql("CREATE TABLE gold.fato_vendas (sk_cliente INTEGER, sk_produto INTEGER, data TEXT, valor_bruto REAL, desconto REAL, quantidade INTEGER, status TEXT)")
        conn.exec_driver_sql("INSERT INTO gold.fato_vendas VALUES (1, 1, '2026-01-10', 40, 2, 2, 'Entregue'), (2, 2, '2026-02-10', 30, 1, 3, 'Cancelado'), (1, 2, '2026-02-11', 20, 0, 1, 'Entregue')")
        conn.exec_driver_sql("CREATE TABLE gold.dim_produtos (sk_produto INTEGER, nome_produto TEXT, categoria TEXT, marca TEXT)")
        conn.exec_driver_sql("INSERT INTO gold.dim_produtos VALUES (1, 'Cafe', 'Mercearia', 'Marca A'), (2, 'Arroz', 'Graos', 'Marca B')")
        conn.exec_driver_sql("CREATE TABLE gold.dim_clientes (sk_cliente INTEGER, estado TEXT)")
        conn.exec_driver_sql("INSERT INTO gold.dim_clientes VALUES (1, 'SP'), (2, 'RJ')")
        conn.exec_driver_sql("CREATE TABLE gold.dim_calendario (data TEXT, ano_mes TEXT)")
        conn.exec_driver_sql("INSERT INTO gold.dim_calendario VALUES ('2026-01-10', '2026-01'), ('2026-02-10', '2026-02'), ('2026-02-11', '2026-02')")
    gold = {
        "schema_staging": "gold",
        "tabelas": {
            "fato_vendas": {"tipo": "FATO", "colunas": ["sk_cliente", "sk_produto", "data", "valor_bruto", "desconto", "quantidade", "status"]},
            "dim_produtos": {"tipo": "DIM", "colunas": ["sk_produto", "nome_produto", "categoria", "marca"]},
            "dim_clientes": {"tipo": "DIM", "colunas": ["sk_cliente", "estado"]},
            "dim_calendario": {"tipo": "DIM", "colunas": ["data", "ano_mes"]},
        },
        "relacionamentos": [
            {"fato": "fato_vendas", "dim": "dim_produtos", "coluna_fato": "sk_produto", "coluna_dim": "sk_produto"},
            {"fato": "fato_vendas", "dim": "dim_clientes", "coluna_fato": "sk_cliente", "coluna_dim": "sk_cliente"},
            {"fato": "fato_vendas", "dim": "dim_calendario", "coluna_fato": "data", "coluna_dim": "data"},
        ],
    }

    resultados, _ = construir_relatorios_negocio(engine, cfg_banco, gold)

    assert len(resultados) == len(cfg_banco["relatorios"])
    assert resultados["vendas_por_marca"][0]["marca"].tolist() == ["Marca B", "Marca A"]
    assert set(resultados["vendas_por_estado"][0]["estado"]) == {"SP", "RJ"}
    assert len(resultados["vendas_mes_categoria"][0]) == 2
    assert set(resultados["vendas_por_status"][0]["status"]) == {"Entregue", "Cancelado"}
    assert len(resultados["categoria_por_marca"][0]) == 2
    engine.dispose()


def test_relatorio_completo_contem_somente_analise_de_negocio(tmp_path: Path):
    from openpyxl import load_workbook

    projeto = {
        "descricao": "Analisar as vendas e os produtos.",
        "objetivo_analise": "Entender o desempenho comercial.",
        "perguntas_negocio": ["Qual produto vendeu mais?"],
        "modelo": {"dimensoes": {}, "fatos": {}},
        "tabelas": {},
        "relatorios": {
            "resumo": {"titulo": "Resumo das vendas", "tipo_analise": "indicadores",
                       "principal": "valor", "medidas": {"valor": {"formato": "moeda"},
                                                               "unidades": {"formato": "inteiro"}}},
            "produtos": {"titulo": "Produtos mais vendidos", "tipo_analise": "segmentos",
                         "fato": "fato_vendas", "agrupar_por": ["produto"], "principal": "unidades",
                         "medidas": {"unidades": {"soma": "unidades", "formato": "inteiro"}}},
            "mensal": {"titulo": "Vendas por mês", "tipo_analise": "tendencias",
                       "fato": "fato_vendas", "agrupar_por": ["ano_mes"], "principal": "valor",
                       "medidas": {"valor": {"soma": "valor", "formato": "moeda"}}},
            "mensal_canal": {"titulo": "Vendas por mês e canal", "tipo_analise": "tendencias",
                             "fato": "fato_vendas", "agrupar_por": ["ano_mes", "canal"], "principal": "valor",
                             "medidas": {"valor": {"soma": "valor", "formato": "moeda"}}},
        },
    }
    contexto = {
        "nome": "teste_negocio", "projeto": projeto,
        "resultado": {"tabelas": {}, "validacoes": [], "bronze": {"arquivos": 1}},
        "dims": {}, "fatos": {}, "calendario": pd.DataFrame(),
        "relatorios": {
            "resumo": (pd.DataFrame({"valor": [250.0], "unidades": [5]}), {"valor": "moeda", "unidades": "inteiro"}),
            "produtos": (pd.DataFrame({"produto": ["Arroz", "Feijão"], "unidades": [5, 2]}), {"unidades": "inteiro"}),
            "mensal": (pd.DataFrame({"ano_mes": ["2026-01", "2026-02"], "valor": [100.0, 150.0]}), {"valor": "moeda"}),
            "mensal_canal": (pd.DataFrame({
                "ano_mes": ["2026-01", "2026-01", "2026-02", "2026-02"],
                "canal": ["Loja", "Online", "Loja", "Online"],
                "valor": [40.0, 60.0, 80.0, 70.0],
            }), {"valor": "moeda"}),
        },
    }
    caminho = tmp_path / "relatorio.xlsx"

    escrever_relatorio_completo(contexto, caminho)

    workbook = load_workbook(caminho, read_only=False)
    assert workbook.sheetnames == [
        "1. Visão Executiva", "2. Dashboard", "3. Indicadores", "4. Tendências",
        "5. Segmentos e Rankings", "6. Cruzamentos e Distribuição",
        "7. Análise Descritiva", "8. Descobertas e Soluções", "9. Tomada de Decisão",
        "10. Qualidade e Confiança", "11. Como Ler e Glossário",
        "12. Inteligência Preditiva",
    ]
    # curadoria (Gustavo): tendência aparece uma vez só, no Dashboard;
    # a aba Tendências não repete o mesmo gráfico
    assert len(workbook["2. Dashboard"]._charts) >= 2
    assert len(workbook["4. Tendências"]._charts) == 0
    assert len(workbook["5. Segmentos e Rankings"]._charts) == 0  # ranking já está no Dashboard
    assert "Estrela" not in " ".join(workbook.sheetnames)


def test_insight_nao_chama_unico_periodo_de_tendencia():
    from motor_lake.relatorio_completo import _gerar_insights_negocio

    contexto = {
        "projeto": {"relatorios": {"vendas_mes": {
            "titulo": "Vendas mensais", "tipo_analise": "tendencias",
            "agrupar_por": ["ano_mes"], "principal": "valor",
            "medidas": {"valor": {"formato": "moeda"}},
        }}},
        "relatorios": {"vendas_mes": (
            pd.DataFrame({"ano_mes": ["2026-01"], "valor": [100.0]}), {"valor": "moeda"},
        )},
        "fatos": {},
    }

    insights = _gerar_insights_negocio(contexto)

    assert len(insights) == 1
    assert "falta outro período" in insights[0]
    assert "maior resultado" not in insights[0]


def test_auditoria_parquet_preserva_alertas_da_reconciliacao(tmp_path: Path):
    pasta = tmp_path / "fato"
    pasta.mkdir()
    pd.DataFrame({"id": pd.Series(dtype="int64")}).to_parquet(pasta / "part-00000.parquet")
    reconciliacao = {
        "status": "OK_COM_ALERTAS", "aprovado": True, "avisos": [{"tipo": "CHAVE_NULA"}],
        "checagens": [], "divergencia_max": 0.0, "total_orfaos": 0,
    }
    resultado = auditar_parquet_vs_gold(
        tmp_path, {"tabelas": {"fato": {"linhas": 0}}}, reconciliacao
    )
    assert resultado["status"] == "OK_COM_ALERTAS"
    assert resultado["avisos"] == reconciliacao["avisos"]


def test_diagrama_powerbi_html(tmp_path: Path):
    gold_info = {
        "tabelas": {
            "dim_clientes": {"tipo": "DIM", "linhas": 51, "pk": "sk_clientes", "colunas": ["sk_clientes", "id_cliente", "cidade"]},
            "fato_vendas": {"tipo": "FATO", "linhas": 300, "pk": "sk_id", "colunas": ["sk_id", "sk_clientes", "valor_bruto"]},
        },
        "relacionamentos": [{"fato": "fato_vendas", "coluna_fato": "sk_clientes", "dim": "dim_clientes", "coluna_dim": "sk_clientes", "orfaos": 0}],
    }
    rec = {"aprovado": True, "divergencia_max": 0.0, "total_orfaos": 0}
    p = gerar_diagrama_e_dax("treino_erp", gold_info, rec, tmp_path)
    txt = p.read_text(encoding="utf-8")
    assert "Reconciliacao aprovada por chave" in txt and "fato_vendas" in txt and "Copiar DAX" in txt


def test_dicionario_dados_tres_formatos(tmp_path: Path):
    from motor.dicionario_dados import gerar_dicionario_dados
    infos = [
        InfoTabela(
            schema="public", nome="clientes", linhas_estimadas=50, tamanho_mb=0.1,
            pks=["id_cliente"],
            colunas=[
                InfoColuna("id_cliente", "integer", False, eh_pk=True),
                InfoColuna("email", "text", True, eh_lgpd=True),
                InfoColuna("cidade", "text", True),
            ],
            papel_sugerido="DIM",
        )
    ]
    res_sil = [{"tabela": "clientes", "linhas_origem": 50, "linhas_silver": 50, "linhas_quarentena": 0, "regra_negocio": None}]
    gold_info = {
        "tabelas": {
            "dim_clientes": {"tipo": "DIM", "linhas": 51, "pk": "sk_clientes", "colunas": ["sk_clientes", "id_cliente", "cidade"], "origem": "dw_silver.clientes"},
        },
        "relacionamentos": [],
    }
    arqs = gerar_dicionario_dados("treino_erp", infos, res_sil, gold_info, tmp_path)
    assert arqs["html"].exists() and "Dicionário de Dados" in arqs["html"].read_text(encoding="utf-8")
    assert arqs["md"].exists() and "Prote\u00e7\u00e3o LGPD" in arqs["md"].read_text(encoding="utf-8")
    if "xlsx" in arqs:
        assert arqs["xlsx"].exists()


def test_contrato_semantico_de_exemplo_completo():
    configuracao = yaml.safe_load(Path("config/bancos.yaml").read_text(encoding="utf-8"))
    cfg = configuracao["bancos"]["treino_erp"]
    infos = []
    for nome, regra in cfg["regras_tabelas"].items():
        infos.append(InfoTabela(
            schema="public", nome=nome, linhas_estimadas=0, tamanho_mb=0,
            pks=[regra["chave"]],
            colunas=[InfoColuna(coluna, "integer", True) for coluna in regra["colunas"]],
        ))
    assert validar_contrato_semantico(infos, cfg) == []


def test_contrato_bloqueia_modelo_invalido():
    info = InfoTabela(
        schema="public", nome="vendas", linhas_estimadas=0, tamanho_mb=0,
        colunas=[InfoColuna("id", "integer", False)],
    )
    cfg = {
        "exigir_metadados_semanticos": False,
        "modelo_analitico": "estrela_inventada",
        "regras_tabelas": {"vendas": {"chave": "coluna_inexistente"}},
    }
    assert any("modelo_analitico invalido" in item for item in validar_contrato_semantico([info], cfg))


def test_contrato_bloqueia_coluna_chave_invalida_mesmo_sem_semantica():
    info = InfoTabela(
        schema="public", nome="vendas", linhas_estimadas=0, tamanho_mb=0,
        colunas=[InfoColuna("id", "integer", False)],
    )
    cfg = {
        "exigir_metadados_semanticos": False,
        "modelo_analitico": "relacional",
        "regras_tabelas": {"vendas": {"chave": "coluna_inexistente"}},
    }
    assert any("chave aponta para coluna inexistente" in item for item in validar_contrato_semantico([info], cfg))


def test_colunas_restritas_nao_entram_na_gold_e_sao_mascaradas():
    metadados = {
        "segredo": {"classificacao": "DADO_SENSIVEL"},
        "interno": {"classificacao": "INTERNO"},
    }
    assert _coluna_excluida_da_gold("segredo", metadados)
    assert not _coluna_excluida_da_gold("interno", metadados)
    assert _pessoal("segredo", classificacao="DADO_SENSIVEL")


def test_excel_nao_interpreta_texto_da_origem_como_formula(tmp_path: Path):
    caminho = tmp_path / "entrada_nao_confiavel.xlsx"
    livro = Livro(caminho)
    aba = livro.wb.add_worksheet("Dados")
    aba.write(0, 0, "=HYPERLINK(\"https://example.invalid\",\"abrir\")")
    aba.write(1, 0, "https://example.invalid")
    livro.wb.close()
    with zipfile.ZipFile(caminho) as arquivo:
        xml = arquivo.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "<f>" not in xml


def test_dicionario_suporta_chave_primaria_composta_relacional(tmp_path: Path):
    from motor.dicionario_dados import gerar_dicionario_dados

    info = InfoTabela(
        schema="public", nome="itens", linhas_estimadas=0, tamanho_mb=0,
        pks=["pedido_id", "item_id"],
        colunas=[InfoColuna("pedido_id", "integer", False), InfoColuna("item_id", "integer", False)],
    )
    gold = {"modelo_analitico": "relacional", "tabelas": {
        "itens": {"tipo": "TABELA", "linhas": 0, "pk": ["pedido_id", "item_id"],
                  "colunas": ["pedido_id", "item_id"], "origem": "dw_silver.itens"},
    }, "relacionamentos": []}
    saidas = gerar_dicionario_dados("banco", [info], [], gold, tmp_path, incluir_excel=False)
    assert saidas["html"].exists()
    assert "pedido_id, item_id" in saidas["html"].read_text(encoding="utf-8")


def test_ano_em_tendencia_e_exibido_sem_decimal(tmp_path: Path):
    from openpyxl import load_workbook

    projeto = {
        "descricao": "Admissões por ano.", "objetivo_analise": "Acompanhar contratações.",
        "perguntas_negocio": [], "modelo": {"dimensoes": {}, "fatos": {}}, "tabelas": {},
        "relatorios": {"contratacoes_ano": {
            "titulo": "Contratações por ano", "tipo_analise": "tendencias",
            "agrupar_por": ["ano_admissao"], "principal": "contratacoes",
            "medidas": {"contratacoes": {"soma": "contratacoes", "formato": "inteiro"}},
        }},
    }
    contexto = {
        "nome": "rh_teste", "projeto": projeto,
        "resultado": {"tabelas": {}, "validacoes": [], "bronze": {"arquivos": 1}},
        "dims": {}, "fatos": {}, "calendario": pd.DataFrame(),
        "relatorios": {"contratacoes_ano": (
            pd.DataFrame({"ano_admissao": [2019.0, 2020.0, float("nan")], "contratacoes": [243, 222, 1]}),
            {"contratacoes": "inteiro"},
        )},
    }
    caminho = tmp_path / "relatorio_ano.xlsx"
    escrever_relatorio_completo(contexto, caminho)

    # curadoria: a análise aparece uma vez só (Dashboard); o ano sem
    # milhar é conferido onde ela está (tabela de apoio transposta)
    aba = load_workbook(caminho, data_only=True)["2. Dashboard"]
    celulas = [c for linha in aba.iter_rows() for c in linha if c.value is not None]
    anos = [c for c in celulas if str(c.value) in ("2019", "2020")]
    assert {str(c.value) for c in anos} == {"2019", "2020"}  # nunca 2.019
    assert not any(str(c.value) in ("2.019", "2019.0", "2020.0") for c in celulas)


def test_resultado_completo_de_segmentos_tem_aba_de_detalhamento(tmp_path: Path):
    from openpyxl import load_workbook

    produtos = pd.DataFrame({"produto": [f"Produto {i:02d}" for i in range(20)], "unidades": range(20)})
    projeto = {
        "descricao": "Vendas por produto", "objetivo_analise": "Comparar produtos",
        "perguntas_negocio": [], "modelo": {"dimensoes": {}, "fatos": {}}, "tabelas": {},
        "relatorios": {"produtos": {
            "titulo": "Vendas por produto", "tipo_analise": "segmentos", "agrupar_por": ["produto"],
            "medidas": {"unidades": {"soma": "unidades", "formato": "inteiro"}},
        }},
    }
    contexto = {
        "nome": "loja_teste", "projeto": projeto,
        "resultado": {"tabelas": {}, "validacoes": [], "bronze": {"arquivos": 1}},
        "dims": {}, "fatos": {}, "calendario": pd.DataFrame(),
        "relatorios": {"produtos": (produtos, {"unidades": "inteiro"})},
    }
    caminho = tmp_path / "relatorio_detalhado.xlsx"
    escrever_relatorio_completo(contexto, caminho)

    workbook = load_workbook(caminho, read_only=True, data_only=True)
    detalhe = workbook["Dados - Vendas por produto"]
    valores = list(detalhe.iter_rows(min_row=5, max_col=2, values_only=True))
    assert len(valores) == 20
    assert valores[0] == ("Produto 00", 0)
    assert valores[-1] == ("Produto 19", 19)


def test_insights_exploram_medidas_e_extremos_de_segmentos():
    from motor_lake.relatorio_completo import _gerar_insights_negocio

    contexto = {
        "projeto": {"relatorios": {"vendas_categoria": {
            "titulo": "Vendas por categoria", "tipo_analise": "segmentos",
            "agrupar_por": ["categoria"], "principal": "faturamento",
            "medidas": {
                "faturamento": {"soma": "valor", "formato": "moeda"},
                "unidades": {"soma": "quantidade", "formato": "inteiro"},
            },
        }}},
        "relatorios": {"vendas_categoria": (
            pd.DataFrame({"categoria": ["A", "B", "C"], "faturamento": [900.0, 300.0, 100.0],
                          "unidades": [9, 5, 1]}),
            {"faturamento": "moeda", "unidades": "inteiro"},
        )},
    }

    insights = _gerar_insights_negocio(contexto)
    texto = " ".join(insights)

    assert "Faturamento" in texto
    assert "Unidades" in texto
    assert "maior valor" in texto
    assert "menor valor" in texto
    assert "maior grupo representa" in texto
