"""Regressões da auditoria com dados públicos reais (2026-12-12).

Defeitos achados rodando ANP/CVM/ANS, ML em PTAX/IPCA e relatório de
municípios IBGE: descoberta quebrava em CSV Latin-1, tradução do MAE
apagava valor menor que 1, KPI somava código identificador e a aba de
decisão ficava vazia mesmo com descobertas.
"""
import descoberta
from motor_lake.ml_apresentacao import traducao_erro_medio
from motor_lake.narrativa_decisao import decisao
from motor_lake.relatorio_completo import _eh_identificador


def test_descoberta_le_csv_latin1(tmp_path):
    arquivo = tmp_path / "cvm.csv"
    arquivo.write_bytes("empresa;valor\nAção SA;10\n".encode("cp1252"))
    perfis = descoberta._perfil_tabular(arquivo)
    assert perfis and perfis[0]["colunas"]


def test_traducao_mae_menor_que_um_nao_vira_zero():
    frase = traducao_erro_medio(0.11, 0.12, unidade="pontos por mês")
    assert "cerca de 0" not in frase
    assert "0,11" in frase


def test_codigo_identificador_nao_e_kpi():
    assert _eh_identificador("codigo_ibge")
    assert _eh_identificador("id_cliente")
    assert not _eh_identificador("populacao_estimada_2026")
    assert not _eh_identificador("gols")


def test_decisao_nasce_da_descoberta_quando_sem_mapa():
    contexto = {"projeto": {}}
    analise = {
        "score": {"nota": 100, "limiar_verde": 85, "limiar_ambar": 60,
                  "quarentena": 0, "chegaram": 10, "cobertura": 1.0},
        "rankings": [], "tendencias": [], "fluxo": None, "cruzamentos": [],
        "descobertas": [{"titulo": "Mando de casa vence mais",
                         "fato": "Mandante vence 49,6% contra 23,9%.",
                         "acao": "Preparar o time para o jogo fora de casa"}],
    }
    dados = decisao(contexto, analise)
    assert dados["decisoes"]
    assert dados["principal"] is not None
