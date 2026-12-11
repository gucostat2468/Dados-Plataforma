"""Onda 0 dos relatórios: defeitos visíveis, LGPD no Gold e design system."""
import pandas as pd
import yaml
from openpyxl import load_workbook

from motor_lake.design import FORMATO_EXCEL, filtro_legivel, rotulo_valor
from motor_lake.motor import construir_calendario, processar
from motor_lake.privacidade import mascarar_dataframe
from motor_lake.relatorio_completo import _coluna_ano, _gerar_insights_negocio


def test_ano_mes_nao_e_coluna_de_ano():
    # era a causa da coluna "Ano-mês" em branco nas Tendências
    assert not _coluna_ano("ano_mes")
    assert _coluna_ano("ano_admissao")
    assert _coluna_ano("ano")


def test_rotulo_e_filtro_em_linguagem_leiga():
    assert rotulo_valor(float("nan")) == "Não informado"
    assert rotulo_valor(None) == "Não informado"
    assert rotulo_valor(True) == "Sim"
    assert filtro_legivel("status == 'Entregue'") == "Status igual a Entregue"
    assert "Nan" not in rotulo_valor("nan")


def test_insight_sem_nan_nem_snake_case():
    contexto = {
        "projeto": {"relatorios": {"por_canal": {
            "titulo": "Vendas por canal", "agrupar_por": ["canal"],
            "medidas": {"faturamento": {"soma": "valor", "formato": "moeda"}}}}},
        "relatorios": {"por_canal": (
            pd.DataFrame({"canal": ["Site", None], "faturamento": [100.0, 10.0]}),
            {"faturamento": "moeda"})},
        "fatos": {},
    }
    textos = " ".join(_gerar_insights_negocio(contexto))
    assert "Nan" not in textos and "canal:" not in textos
    assert "Não informado" in textos


def test_calendario_nao_explode_com_data_absurda():
    datas = pd.Series(pd.to_datetime(["1800-01-05", "2026-03-10", "2026-12-01"]))
    calendario, _ = construir_calendario(datas, [])
    assert len(calendario) <= 731  # só 1800 e 2026, não 227 anos de dias
    assert set(calendario["ano"]) == {1800, 2026}


def test_mascaramento_cobre_copia_original():
    df = pd.DataFrame([{"cliente": "Maria Silva", "original_cliente": "Maria Silva"}])
    mascarado = mascarar_dataframe(df, {"cliente": None})
    assert mascarado.iloc[0]["cliente"] == "M*** S***"
    assert mascarado.iloc[0]["original_cliente"] == "M*** S***"


def test_formatos_br_explicitos():
    assert FORMATO_EXCEL["moeda"].startswith("[$-416]")
    assert FORMATO_EXCEL["inteiro"] == "[$-416]#,##0"
    assert FORMATO_EXCEL["percentual"] == "[$-416]0.0%"


def test_mascaramento_ponta_a_ponta_no_gold(tmp_path):
    """Regressão do vazamento: fato/modelo/erros não podem sair com nome íntegro."""
    bronze = tmp_path / "datalake" / "1_bronze" / "loja_teste"
    bronze.mkdir(parents=True)
    linhas = ["pedido;data;cliente;valor"]
    for i in range(1, 13):
        linhas.append(f"{i};2026-{i:02d}-10;Maria Silva;{100 * i}")
    linhas.append("1;2026-01-10;Maria Silva;100")  # duplicada
    (bronze / "vendas.csv").write_text("\n".join(linhas), encoding="utf-8")
    config = {"loja_teste": {
        "descricao": "Loja Teste",
        "privacidade": {"mascarar": ["cliente"]},
        "tabelas": {"vendas": {"arquivos": "vendas.csv", "chave": ["pedido"], "colunas": {
            "pedido": {"origem": "pedido", "tipo": "inteiro"},
            "data": {"origem": "data", "tipo": "data", "obrigatoria": True},
            "cliente": {"origem": "cliente", "tipo": "texto"},
            "valor": {"origem": "valor", "tipo": "numero", "obrigatoria": True}}}},
        "modelo": {"dimensoes": {}, "fatos": {"fato_vendas": {
            "tabela": "vendas", "grao": ["pedido"], "data": "data",
            "medidas": ["valor"], "degeneradas": ["cliente"]}}},
        "relatorios": {"resumo": {"fato": "fato_vendas", "medidas": {
            "faturamento": {"soma": "valor", "formato": "moeda"}}}},
    }}
    arquivo_config = tmp_path / "projetos.yaml"
    arquivo_config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    resultado = processar("loja_teste", raiz_lake=str(tmp_path / "datalake"),
                          arquivo_config=str(arquivo_config), raiz_projeto=tmp_path)
    assert resultado["publicado"], resultado["validacoes"]
    gold = tmp_path / "datalake" / "3_gold" / "loja_teste"
    fato = pd.read_parquet(gold / "modelo" / "fato_vendas.parquet")
    assert set(fato["cliente"]) == {"M*** S***"}
    for arquivo in ("loja_teste_modelo.xlsx", "loja_teste_relatorio_erros.xlsx",
                    "loja_teste_relatorio_completo.xlsx"):
        livro = load_workbook(gold / arquivo, data_only=True)
        textos = [str(celula.value) for aba in livro.worksheets
                  for linha in aba.iter_rows() for celula in linha if celula.value]
        assert not any("Maria Silva" in texto for texto in textos), arquivo
