"""Regressões dos achados da frente B (bateria PR #61) + overflow KPI.

1. KPI mobile 375px: "R$ 13.491.645,95" saía do cartão; Excel idem.
2. Inventário 80 desinformado: deck.gl/ML nao_se_aplica com mapa/ML ativos.
3. _qualidade.xlsx publicado sem aba checklist_inventario_80 (arquivos).
4. Cartão ML com template cru {bt['janelas']} e "barrado" contradizendo
   os números (modelo errou menos que a média histórica).
5. Mascaramento automático indevido de sexo/latitude/longitude.
6. Título de período do dashboard Excel sem declarar o recorte.
7. Alerta de negócio fora do painel HTML.
"""
import re
from pathlib import Path

import pandas as pd

from motor_lake.contrato_entregas import (
    checklist_df, conferir_inventario, detectar_ml_geo, registro_do_projeto)
from motor_lake.design import largura_coluna_numero, texto_numero_ptbr
from motor_lake.lgpd import eh_coluna_pessoal
from motor_lake.privacidade import colunas_sensiveis, mascarar_dataframe

PAINEL_HTML = (Path(__file__).resolve().parent.parent
               / "motor_lake" / "templates" / "painel.html")


# ---------------------------------------------------------------- 1. KPI
def test_kpi_css_responsivo_sem_overflow():
    html = PAINEL_HTML.read_text(encoding="utf-8")
    kpi = re.search(r"\.kpi \{([^}]*)\}", html).group(1)
    forte = re.search(r"\.kpi strong \{([^}]*)\}", html).group(1)
    assert "min-width: 0" in kpi
    assert "clamp(" in forte and "vw" in forte
    assert "overflow-wrap: anywhere" in forte
    assert "min-width: 0" in forte
    # celular: fonte encolhe com a tela (375px -> ~15,75px, valor cabe)
    assert re.search(r"\.kpi strong \{ font-size: clamp\(13px, 4\.2vw",
                     html)
    assert "repeat(2, minmax(0, 1fr))" in html


def test_excel_largura_pelo_numero_formatado_ptbr(tmp_path):
    assert texto_numero_ptbr(13491645.95, "moeda") == "R$ 13.491.645,95"
    largura = largura_coluna_numero([13491645.95], "moeda", minima=16)
    assert largura >= len("R$ 13.491.645,95") + 2

    from openpyxl import load_workbook

    from motor_lake.excel_saida import escrever_livro_relatorios
    relatorios = {
        "kpi": (pd.DataFrame({"faturamento": [13491645.95]}),
                {"faturamento": "moeda"}),
        "mensal": (pd.DataFrame({"ano_mes": ["2025-12"],
                                 "faturamento": [13491645.95]}),
                   {"faturamento": "moeda"}),
    }
    projeto = {"relatorios": {
        "kpi": {"titulo": "KPI"},
        "mensal": {"titulo": "Mensal", "agrupar_por": ["calendario.ano_mes"]}}}
    caminho = tmp_path / "proj_relatorios.xlsx"
    escrever_livro_relatorios(relatorios, projeto, caminho, "proj")
    livro = load_workbook(caminho)
    # tabela: coluna da medida (B) cabe o valor formatado inteiro
    assert livro["Mensal"].column_dimensions["B"].width >= 18
    # resumo KPI: coluna do valor idem (fonte maior)
    assert livro["KPI"].column_dimensions["B"].width >= 20
    livro.close()


# ------------------------------------------------------- 2. inventário 80
def _projeto_complexo():
    return {
        "ml": {"serie": {"tabela": "fato_vendas", "valor": "faturamento",
                         "data": "data"}},
        "relatorios": {
            "mapa_lojas": {"grafico": "mapa",
                           "agrupar_por": ["dim_loja.cidade",
                                           "dim_loja.latitude",
                                           "dim_loja.longitude"]}},
        "tabelas": {"clientes": {"colunas": {"sexo": {}, "latitude": {},
                                             "longitude": {}}}},
    }


def test_inventario_detecta_deckgl_e_ml_declarados():
    registro = registro_do_projeto("arquivos", _projeto_complexo())
    assert registro[43]["estado"] == "entra"          # deck.gl
    assert "latitude/longitude" in registro[43]["evidencia"]
    assert registro[52]["estado"] == "entra"          # ML baseline/backtest
    assert registro[53]["estado"] == "entra"          # real x preditivo
    assert conferir_inventario(registro) == []


def test_inventario_sem_ml_sem_geo_continua_declarando_ausencia():
    registro = registro_do_projeto("arquivos", {"relatorios": {}})
    assert registro[43]["estado"] == "nao_se_aplica"
    assert registro[52]["estado"] == "nao_se_aplica"
    assert registro[53]["estado"] == "nao_se_aplica"
    assert conferir_inventario(registro) == []


def test_detectar_geo_pela_tabela_publicada():
    tabelas = {"dim_loja": pd.DataFrame(
        {"cidade": ["São Paulo"], "latitude": [-23.55],
         "longitude": [-46.63]})}
    ml, geo = detectar_ml_geo({}, tabelas)
    assert geo is True and ml is False
    # coordenada mascarada/vazia não prova geo
    tabelas = {"dim_loja": pd.DataFrame(
        {"latitude": ["Não informado"], "longitude": ["Não informado"]})}
    assert detectar_ml_geo({}, tabelas)[1] is False


# ------------------------------------------- 3. aba checklist no publicado
def test_trava_reprova_qualidade_publicado_sem_checklist(tmp_path):
    from motor_lake.motor import _garantia_entregas_arquivos, escrever_excel

    def rodar(abas):
        tmp = tmp_path / ("com" if "checklist_inventario_80" in abas
                          else "sem")
        (tmp / "gold").mkdir(parents=True)
        (tmp / "silver").mkdir(parents=True)
        escrever_excel(abas, tmp / "silver" / "proj_qualidade.xlsx",
                       legivel=True)
        return _garantia_entregas_arquivos(
            "proj", {}, {"tabelas": {}}, tmp, {}, {}, pd.DataFrame(), {},
            {"registro": {"linhas_recebidas": 0, "linhas_aproveitadas": 0}})

    sem = rodar({"resumo": pd.DataFrame({"a": [1]})})
    assert any("checklist_inventario_80" in p for p in sem)
    com = rodar({"resumo": pd.DataFrame({"a": [1]}),
                 "checklist_inventario_80": checklist_df(
                     registro_do_projeto("arquivos", _projeto_complexo()))})
    assert not any("checklist_inventario_80" in p for p in com)


# ------------------------------------------------------------------- 4. ML
def _secoes_serie_frente_b():
    """Números da frente B: floresta 41.852 e sazonal 56.414 erraram
    menos que a média histórica publicada (77.873), sem aprovação."""
    def resultado(tipo, mae):
        return {"tipo": tipo, "mae": mae, "rmse": mae * 1.2, "mape": 0.1,
                "smape": 0.1, "vies": 0.0, "n": 12,
                "datas": pd.date_range("2025-01-01", periods=12, freq="MS"),
                "reais": [100.0] * 12, "previstos": [100.0] * 12}
    historico = pd.Series(
        [100.0] * 36,
        index=pd.date_range("2023-01-01", periods=36, freq="MS"))
    return {"serie": {
        "historico": historico,
        "backtest": {
            "resultados": {
                "Baseline: média histórica": resultado("baseline", 77873.0),
                "Baseline: sazonal ingênuo (mesmo período, -12)":
                    resultado("baseline", 56414.0),
                "Floresta aleatória": resultado("classico", 41852.0),
                "Gradient Boosting": resultado("boosting", 90000.0),
            },
            "melhor_baseline": "Baseline: média histórica",
            "melhor_modelo": "Floresta aleatória",
            "escolhido": "Baseline: média histórica",
            "aprovado": False, "janelas": 12, "periodo": 12,
            "faixa": {"q80": 0.1, "q95": 0.2},
        }},
        "cartoes": []}


def test_ml_quem_errou_menos_que_baseline_nao_e_barrado():
    from motor_lake.registro_modelos import montar_experimentos, panorama

    registros = montar_experimentos(
        _secoes_serie_frente_b(),
        {"nome": "bateria", "projeto": {"ml": {"serie": {}}}})
    por_modelo = {r["modelo"]: r for r in registros}
    floresta = por_modelo["Floresta aleatória"]
    assert floresta["decisao"] == "nao_escolhido"
    assert "errou menos que a conta simples" in floresta["motivo"]
    sazonal = por_modelo["Baseline: sazonal ingênuo (mesmo período, -12)"]
    assert sazonal["decisao"] == "nao_escolhido"
    # quem errou mais que a referência continua barrado, com motivo fiel
    assert por_modelo["Gradient Boosting"]["decisao"] == "barrado"
    assert "não errou menos" in por_modelo["Gradient Boosting"]["motivo"]
    referencia = por_modelo["Baseline: média histórica"]
    assert referencia["decisao"] == "referencia_publicada"
    assert "critério de aprovação" in referencia["motivo"]
    # panorama não mostra ⛔ para quem errou menos
    pan = panorama(registros)
    linha = pan[pan["Modelo"] == "Floresta aleatória"].iloc[0]
    assert "barrado" not in linha["Status"]


def test_ml_cartao_sem_template_cru():
    import numpy as np

    from motor_lake.machine_learning import executar

    rng = np.random.default_rng(42)
    meses = pd.date_range("2023-01-01", periods=36, freq="MS")
    valores = 1000 + np.arange(36) * 20 + 100 * np.sin(
        np.arange(36) * 2 * np.pi / 12) + rng.normal(0, 30, 36)
    contexto = {
        "projeto": {"ml": {"serie": {"tabela": "vendas", "valor": "valor",
                                     "data": "data", "horizonte": 3}}},
        "fatos": {"vendas": pd.DataFrame({"data": meses,
                                          "valor": valores})},
        "silver": {},
    }
    secoes = executar(contexto)
    assert secoes["cartoes"], secoes
    erro = secoes["cartoes"][0]["Erro no backtest"]
    assert "{bt" not in erro and "janelas de backtest" in erro
    assert re.search(r"em \d+ janelas", erro)


# ----------------------------------------------------------------- 5. LGPD
def test_sexo_latitude_longitude_nao_mascaram_automaticamente():
    for coluna in ("sexo", "latitude", "longitude",
                   "dim_cliente.sexo".rsplit(".", 1)[-1]):
        assert eh_coluna_pessoal(coluna, "dim_cliente") is False
    # PII de verdade continua mascarando (sem afrouxar)
    for coluna in ("cpf", "email", "nome_cliente", "telefone",
                   "data_nascimento"):
        assert eh_coluna_pessoal(coluna, "dim_cliente") is True

    projeto = {"tabelas": {"clientes": {"colunas": {
        "sexo": {}, "latitude": {}, "longitude": {}, "cpf": {},
        "email": {}, "nome": {}}}}}
    sensiveis = colunas_sensiveis(projeto)
    assert not ({"sexo", "latitude", "longitude"} & set(sensiveis))
    assert {"cpf", "email", "nome"} <= set(sensiveis)

    df = pd.DataFrame({"sexo": ["F"], "latitude": [-23.55],
                       "longitude": [-46.63],
                       "cpf": ["123.456.789-09"],
                       "email": ["ana@exemplo.com"]})
    mascarado = mascarar_dataframe(df, sensiveis, tabela="clientes")
    assert mascarado.loc[0, "sexo"] == "F"
    assert mascarado.loc[0, "latitude"] == -23.55
    assert mascarado.loc[0, "longitude"] == -46.63
    assert "123" not in str(mascarado.loc[0, "cpf"])
    assert mascarado.loc[0, "email"] != "ana@exemplo.com"


def test_mascarar_declarado_continua_valendo_para_coordenada():
    projeto = {"privacidade": {"mascarar": ["latitude"]},
               "tabelas": {"lojas": {"colunas": {"latitude": {}}}}}
    assert "latitude" in colunas_sensiveis(projeto)


# ------------------------------------------------- 6. recorte no dashboard
def test_dashboard_titulo_declara_recorte_de_periodos():
    from motor_lake.dashboards import _painel_acumulado, _painel_tendencia

    meses = [f"{ano}-{mes:02d}" for ano in (2023, 2024, 2025)
             for mes in range(1, 13)]
    t = {"serie": pd.Series([100.0 + i for i in range(36)], index=meses),
         "medida": "faturamento", "formato": "moeda", "dimensao": None}
    painel = _painel_tendencia(t, None)
    assert "jan/24 a dez/25" in painel["pergunta"]
    assert "recorte dos últimos 24 de 36 períodos" in painel["pergunta"]
    assert "histórico completo de jan/23 a dez/25" in painel["pergunta"]
    assert "recorte dos últimos 24 de 36" in painel["leitura"]
    acumulado = _painel_acumulado(t)
    assert "recorte dos últimos 24 de 36 períodos" in acumulado["pergunta"]


def test_dashboard_sem_corte_declara_periodo_completo():
    from motor_lake.dashboards import _painel_tendencia

    meses = [f"2025-{mes:02d}" for mes in range(1, 13)]
    t = {"serie": pd.Series([100.0] * 12, index=meses),
         "medida": "faturamento", "formato": "moeda", "dimensao": None}
    painel = _painel_tendencia(t, None)
    assert "período completo de jan/25 a dez/25 (12 períodos)" \
        in painel["pergunta"]


# ------------------------------------------------------ 7. alerta no painel
def test_alerta_de_negocio_no_painel_html():
    html = PAINEL_HTML.read_text(encoding="utf-8")
    assert 'id="alertas-negocio"' in html
    assert "manifesto.alertas_negocio" in html
    assert "Alertas de negócio" in html
    # selo + legenda de cor/forma para cada estado
    for trecho in ("disparado", "não disparado", "não avaliado",
                   "legenda-alertas", "selo-alerta",
                   "Selo vermelho", "selo verde", "selo âmbar"):
        assert trecho in html, trecho
    # seção nasce oculta e só aparece com alerta declarado
    assert 'aria-label="Alertas de negócio" hidden' in html
    assert "secaoAlertas.hidden = false" in html
