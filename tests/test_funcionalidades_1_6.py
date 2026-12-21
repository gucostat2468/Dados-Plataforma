"""Itens 1–6: filtro completo/visão, detalhe, alerta, semântica,
histórico e API gold. Item 7 (painel vivo) fora, por decisão."""
import json

import pytest

from motor_lake.funcionalidades import (
    atender_api_gold, avaliar_alertas_negocio, calcular_metricas_semanticas,
    comparar_rodadas, conferir_camada_semantica, cron_valido,
    registrar_historico)
from motor_lake.painel import gerar_painel
from motor_lake.validacao_config import validar_projetos

PROJETO = {
    "metricas_semanticas": {
        "receita": {"rotulo": "Receita", "dono": "Financeiro",
                    "unidade": "BRL", "formato": "moeda",
                    "agregacao": "soma", "fato": "fato_vendas",
                    "coluna": "valor"},
        "ticket": {"rotulo": "Ticket médio", "dono": "Vendas",
                   "unidade": "BRL", "formato": "moeda",
                   "agregacao": "media", "fato": "fato_vendas",
                   "coluna": "valor"},
    },
    "alertas_negocio": {
        "meta_batida": {"titulo": "Meta batida", "metrica": "receita",
                        "operador": ">=", "limite": 1000,
                        "mensagem": "Parabéns, confira o cartão."},
        "queda": {"titulo": "Queda fora do padrão", "metrica": "ticket",
                  "operador": "<", "limite": 10},
    },
    "agendamento": {"cron": "0 7 * * 1-5",
                    "variacao_relevante_percentual": 5},
    "api_gold": {"habilitada": True, "token_env": "API_GOLD_TOKEN_TESTE",
                 "limite_pagina": 2},
}
FATOS = {"fato_vendas": [{"valor": 600}, {"valor": 600}, {"valor": 300}]}


def _metricas():
    return calcular_metricas_semanticas(PROJETO, {}, FATOS)


def test_semantica_calcula_do_publicado_com_dono_e_dax():
    metricas = _metricas()
    assert metricas["receita"]["valor"] == 1500
    assert metricas["ticket"]["valor"] == 500
    assert metricas["receita"]["dono"] == "Financeiro"
    assert metricas["receita"]["dax"] == "Receita = SUM(fato_vendas[valor])"


def test_semantica_sem_fonte_declara_ausencia_sem_inventar():
    metricas = calcular_metricas_semanticas(PROJETO, {}, {})
    assert metricas["receita"]["valor"] is None
    assert "não inventado" in metricas["receita"]["motivo_ausencia"]


def test_semantica_media_nao_sai_de_relatorio_agregado():
    relatorios = {"r": {"medidas": [{"nome": "ticket"}],
                        "linhas": [{"ticket": 10}, {"ticket": 20}]}}
    metricas = calcular_metricas_semanticas(PROJETO, relatorios, {})
    assert metricas["ticket"]["valor"] is None
    assert "média" in metricas["ticket"]["motivo_ausencia"] \
        or "agregado" in metricas["ticket"]["motivo_ausencia"]


def test_trava_semantica_reprova_divergencia_painel_e_dax():
    metricas = _metricas()
    manifesto = {"metricas_semanticas": [
        {**metricas["receita"], "valor": 9999}, metricas["ticket"]]}
    problemas = conferir_camada_semantica(
        PROJETO, metricas, dax_texto="outro dax", painel_manifesto=manifesto)
    assert any("diverge do publicado" in p for p in problemas)
    assert any("dicionário" in p for p in problemas)


def test_alerta_dispara_com_texto_pronto_e_nao_dispara_sem_regra():
    avisos = {a["alerta"]: a for a in
              avaliar_alertas_negocio(PROJETO, _metricas(),
                                      projeto_nome="loja")}
    assert avisos["meta_batida"]["disparado"] is True
    assert "Meta batida" in avisos["meta_batida"]["texto_whatsapp"]
    assert "R$ 1.500,00" in avisos["meta_batida"]["texto_whatsapp"]
    assert avisos["queda"]["disparado"] is False
    assert avisos["queda"]["texto_whatsapp"] == ""


def test_historico_avisa_so_variacao_relevante(tmp_path):
    caminho = tmp_path / "historico.jsonl"
    primeira = registrar_historico(caminho, {
        "metricas": {"receita": {"valor": 1000}}, "limiar_percentual": 5})
    assert primeira["comparado"] is False and primeira["avisar"] is False
    pequena = registrar_historico(caminho, {
        "metricas": {"receita": {"valor": 1020}}, "limiar_percentual": 5})
    assert pequena["avisar"] is False
    grande = registrar_historico(caminho, {
        "metricas": {"receita": {"valor": 1300}}, "limiar_percentual": 5})
    assert grande["avisar"] is True
    assert grande["relevantes"][0]["variacao_pct"] == pytest.approx(27.45, abs=0.1)
    assert cron_valido("0 7 * * 1-5") and not cron_valido("toda hora")


def test_comparar_rodadas_sem_anterior_declara_ausencia():
    comp = comparar_rodadas(None, {"receita": {"valor": 1}})
    assert comp["avisar"] is False and comp["motivo_ausencia"]


def test_api_gold_token_paginacao_erro_e_sem_dado_pessoal(monkeypatch):
    monkeypatch.setenv("API_GOLD_TOKEN_TESTE", "segredo-de-teste")
    relatorios = {"vendas": {"medidas": [{"nome": "receita"}],
                             "agrupar_por": ["cidade"],
                             "linhas": [{"cidade": "SP", "receita": 1,
                                         "cpf": "123"},
                                        {"cidade": "RJ", "receita": 2},
                                        {"cidade": "BH", "receita": 3}]}}
    status, corpo = atender_api_gold(PROJETO, caminho="/metricas",
                                     metricas=_metricas())
    assert status == 401 and corpo["erro"]["codigo"] == "nao_autorizado"
    status, corpo = atender_api_gold(
        PROJETO, caminho="/metricas", cabecalho_autorizacao="Bearer segredo-de-teste",
        metricas=_metricas(), parametros={"pagina": 1, "tamanho": 1})
    assert status == 200 and corpo["paginacao"]["total"] == 2
    assert corpo["paginacao"]["tem_proxima"] is True
    status, corpo = atender_api_gold(
        PROJETO, caminho="/relatorios/vendas/linhas",
        cabecalho_autorizacao="Bearer segredo-de-teste",
        relatorios=relatorios)
    assert status == 200 and "cpf" not in corpo["dados"][0]
    status, corpo = atender_api_gold(
        PROJETO, caminho="/nada",
        cabecalho_autorizacao="Bearer segredo-de-teste")
    assert status == 404 and corpo["erro"]["codigo"] == "rota_nao_encontrada"
    monkeypatch.delenv("API_GOLD_TOKEN_TESTE")
    status, corpo = atender_api_gold(
        PROJETO, caminho="/metricas",
        cabecalho_autorizacao="Bearer qualquer")
    assert status == 503  # sem token no .env, API fecha


def test_api_desabilitada_declara_ausencia():
    status, corpo = atender_api_gold({}, caminho="/metricas")
    assert status == 404
    assert corpo["erro"]["codigo"] == "api_nao_habilitada"


def test_validacao_funcionalidades_reprova_regra_incompleta():
    problemas = validar_projetos({"loja": {
        "metricas_semanticas": {"receita": {"formato": "moeda"}},
        "alertas_negocio": {"a": {"metrica": "inexistente"}},
        "agendamento": {"cron": "toda hora"},
        "api_gold": {"habilitada": True},
        "funcionalidades": {"detalhe_ao_clicar": {"limite": 99999}},
    }})
    texto = "\n".join(problemas)
    assert "dono" in texto and "limite" in texto and "cron" in texto
    assert "token_env" in texto and "metricas_semanticas" in texto


def test_painel_filtro_completo_visao_salva_e_detalhe(tmp_path):
    pasta = tmp_path / "3_gold" / "loja" / "_painel"
    pasta.mkdir(parents=True)
    (pasta / "vendas.json").write_text(json.dumps({
        "agrupar_por": ["cidade", "canal"], "temporal": [],
        "medidas": [{"nome": "receita", "formato": "moeda"}],
        "filtro": None,
        "linhas": [{"cidade": "SP", "canal": "app", "receita": 10},
                   {"cidade": "RJ", "canal": "loja", "receita": 5}],
        "detalhe": {"total_linhas": 3, "limite": 2,
                    "colunas": ["cidade", "canal", "valor"],
                    "linhas": [{"cidade": "SP", "canal": "app", "valor": 7},
                               {"cidade": "SP", "canal": "app", "valor": 3}],
                    "mascarado": True}}), encoding="utf-8")
    (pasta / "_metricas_semanticas.json").write_text(
        json.dumps(_metricas()), encoding="utf-8")
    (pasta / "_alertas_negocio.json").write_text(json.dumps(
        avaliar_alertas_negocio(PROJETO, _metricas(), projeto_nome="loja")),
        encoding="utf-8")
    projeto = {"relatorios": {"vendas": {
        "titulo": "Receita por cidade e canal?",
        "agrupar_por": ["dim_cidade.cidade", "dim_canal.canal"],
        "grafico": "barras",
        "medidas": {"receita": {"soma": "valor", "formato": "moeda"}}}},
        **{k: PROJETO[k] for k in ("metricas_semanticas", "alertas_negocio")}}
    gerar_painel("loja", projeto, tmp_path)
    destino = tmp_path / "4_painel" / "loja"
    manifesto = json.loads((destino / "manifesto.json").read_text("utf-8"))
    recursos = manifesto["visualizacao_web"]["recursos"]
    assert recursos["filtro_cruzado_completo"] is True
    assert recursos["visao_salva"] is True
    assert recursos["detalhe_ao_clicar"] is True
    assert manifesto["metricas_semanticas"][0]["nome"] == "receita"
    assert any(a["disparado"] for a in manifesto["alertas_negocio"])
    html = (destino / "index.html").read_text("utf-8")
    for marcador in ("FILTROS_ATIVOS", "salvarVisao", "restaurarVisao",
                     "mostrarDetalheAoClicar", "data-remover-filtro",
                     "amostra limitada"):
        assert marcador in html
