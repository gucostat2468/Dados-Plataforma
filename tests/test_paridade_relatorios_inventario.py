"""Paridade 7+1 e inventário permanente de 80 itens (regra 2026-12-22).

Todas as esteiras entregam o mesmo conjunto rastreável; funcionalidade
do inventário sem registro reprova nomeando o item.
"""
import pandas as pd
import pytest

from motor_lake.contrato_entregas import (
    BIBLIOTECAS_MOTOR, INVENTARIO_80, LIMITES_NOMEADOS,
    conferir_conjunto, conferir_inventario, conjunto_esperado,
    gerar_excel_paridade, gerar_paridade_sql, registro_para_esteira)


def test_inventario_tem_80_itens_10_grupos():
    assert len(INVENTARIO_80) == 80
    assert len({g for _, g, _ in INVENTARIO_80}) == 10
    assert [i for i, _, _ in INVENTARIO_80] == list(range(1, 81))


@pytest.mark.parametrize("esteira", ["arquivos", "fontes", "sql"])
def test_registro_padrao_passa_na_trava(esteira):
    assert conferir_inventario(registro_para_esteira(esteira)) == []


def test_item_sem_registro_reprova_nomeado():
    registro = registro_para_esteira("fontes")
    del registro[28]
    problemas = conferir_inventario(registro)
    assert any("item 28" in p and "DAX" in p for p in problemas)


def test_entra_sem_evidencia_e_ausencia_sem_motivo_reprovam():
    registro = registro_para_esteira("sql")
    registro[15] = {"estado": "entra"}
    registro[52] = {"estado": "nao_se_aplica"}
    problemas = conferir_inventario(registro)
    assert any("item 15" in p for p in problemas)
    assert any("item 52" in p for p in problemas)


def test_bibliotecas_fora_do_motor_nao_fingem_entrar():
    registro = registro_para_esteira("arquivos")
    for item in (32, 44, 45, 46, 47, 48):
        assert registro[item]["estado"] == "bloqueado"
    assert BIBLIOTECAS_MOTOR["ECharts"] == "vendorizada"
    assert "reprovado_nomeado" in LIMITES_NOMEADOS["snowflake_arquivos"]


def test_conjunto_7_base_1_condicional_e_controle():
    assert len(conjunto_esperado("p")) == 7
    assert len(conjunto_esperado("p", relatorios_declarados=True)) == 8
    assert conjunto_esperado("p", publicado=False) == [
        "p_qualidade.xlsx", "p_relatorio_erros.xlsx",
        "p_governanca_rastreabilidade.xlsx"]


def test_arquivo_faltando_sem_declaracao_reprova(tmp_path):
    problemas = conferir_conjunto(tmp_path, "proj")
    assert len(problemas) == 8  # 7 base + condicional sem declaração
    assert all("paridade" in p for p in problemas)


def _contexto():
    vendas = pd.DataFrame({"id": range(1, 101),
                           "valor": [float(i) for i in range(100)]})
    return {
        "silver": {"vendas": vendas},
        "quarentenas": {"vendas": vendas.head(3)},
        "qualidade": [{"tabela": "vendas", "coluna": "valor"}],
        "resultado": {"tabelas": {"vendas": {"linhas_bronze": 103,
                                             "linhas_silver": 100}}},
        "dims": {}, "fatos": {"fato_vendas": vendas},
        "calendario": pd.DataFrame(), "projeto": {"nome": "proj"},
        "relatorios": {},
    }


def test_paridade_fontes_gera_dados_qualidade_modelo(tmp_path):
    registro = registro_para_esteira("fontes")
    saida = gerar_excel_paridade(_contexto(), tmp_path, "proj",
                                 limite_amostra=10, registro=registro)
    for chave in ("dados", "qualidade", "modelo"):
        assert saida[chave].is_file(), chave
    assert saida["relatorios"] is None
    abas = pd.read_excel(saida["dados"], sheet_name=None)
    assert len(abas["vendas"]) == 10  # amostra rotulada, não o todo
    assert abas["leia_me_amostra"].iloc[0]["linhas_totais"] == 100
    checklist = pd.read_excel(saida["qualidade"],
                              sheet_name="checklist_inventario_80")
    assert len(checklist) == 80


def test_paridade_sql_gera_conjunto_completo(tmp_path):
    from motor_lake.motor import escrever_excel
    completo = tmp_path / "banco_relatorio_executivo_analitico.xlsx"
    escrever_excel({"resumo": pd.DataFrame({"a": [1]})}, completo)
    governanca = tmp_path / "banco_governanca_rastreabilidade.xlsx"
    escrever_excel({"erros_detalhe": pd.DataFrame({"e": [1]}),
                    "devolucao_origem": pd.DataFrame({"d": [2]})},
                   governanca)
    silver = tmp_path / "silver"; silver.mkdir()
    pd.DataFrame({"id": [1, 2]}).to_parquet(silver / "vendas.parquet")
    modelo_dir = tmp_path / "modelo"; modelo_dir.mkdir()
    pd.DataFrame({"sk": [1]}).to_parquet(modelo_dir / "fato.parquet")
    saida = gerar_paridade_sql(
        tmp_path, "banco", relatorios={"completo": completo},
        governanca={"xlsx": governanca}, pasta_silver=silver,
        pasta_modelo=modelo_dir,
        resumos_silver=[{"tabela": "vendas", "linhas_silver": 2}],
        registro=registro_para_esteira("sql"))
    for caminho in saida.values():
        if caminho is not None:
            assert caminho.is_file(), caminho
    # conjunto 7 presente (condicional declarado ausente)
    problemas = conferir_conjunto(
        tmp_path, "banco",
        ausencias_declaradas={"banco_relatorios.xlsx":
                              "sem relatório declarado"})
    assert problemas == []


def test_livro_relatorios_valor_mascarado_nao_derruba(tmp_path):
    # regressão: salário mascarado '1***' derrubava _escrever_resumo
    from motor_lake.excel_saida import escrever_livro_relatorios
    relatorios = {"kpi": (pd.DataFrame(
        {"salario": ["1***"], "registros": [200]}),
        {"salario": "moeda", "registros": "inteiro"})}
    caminho = tmp_path / "proj_relatorios.xlsx"
    escrever_livro_relatorios(relatorios, {"relatorios": {"kpi": {}}},
                              caminho, "proj")
    assert caminho.is_file()
