"""Fase 4: motor de regras de eventos genérico e declarativo."""
from datetime import date

from motor_lake import config as cfg
from transformacao.eventos import (calcular_ocorrencias, carregar,
                                   carregar_feriados_br, eh_feriado,
                                   mesclar_eventos, verificar)


def _evento(regra, **extra):
    return {"evento": "Teste", "tipo": "campanha", "prioridade": 1,
            "regra": regra, **extra}


def test_black_friday_e_sexta_apos_quarta_quinta():
    bf = [e for e in carregar() if e["evento"] == "Black Friday"][0]
    # Datas reais da Black Friday (janela de -3/+2 dias aplicada).
    esperado = {2023: date(2023, 11, 24), 2024: date(2024, 11, 29),
                2025: date(2025, 11, 28), 2026: date(2026, 11, 27),
                2027: date(2027, 11, 26), 2028: date(2028, 11, 24)}
    for ano, data_bf in esperado.items():
        (inicio, fim), = calcular_ocorrencias(bf, ano, ano)
        assert inicio <= data_bf <= fim
        assert (fim - inicio).days == 5
    # 2024 é o ano em que "4ª sexta" (22/11) difere da regra correta (29/11).
    assert calcular_ocorrencias(bf, 2024, 2024) == [(date(2024, 11, 26), date(2024, 12, 1))]


def test_ultima_ocorrencia_e_deslocamento():
    regra = {"tipo": "dia_da_semana_do_mes", "mes": 2, "dia_semana": "segunda",
             "ocorrencia": -1}
    assert calcular_ocorrencias(_evento(regra), 2024, 2024) == [
        (date(2024, 2, 26), date(2024, 2, 26))]  # ano bissexto


def test_intervalo_anual_cruza_virada_de_ano():
    regra = {"tipo": "intervalo_anual", "inicio": "12-20", "fim": "01-05"}
    assert calcular_ocorrencias(_evento(regra), 2026, 2026) == [
        (date(2026, 12, 20), date(2027, 1, 5))]


def test_janela_cruza_virada_de_mes_e_ano():
    evento = _evento({"tipo": "data_fixa_anual", "mes": 1, "dia": 1},
                     janela={"dias_antes": 3, "dias_depois": 1})
    assert calcular_ocorrencias(evento, 2027, 2027) == [
        (date(2026, 12, 29), date(2027, 1, 2))]


def test_pascoa_e_derivados():
    carnaval = _evento({"tipo": "pascoa", "deslocamento_dias": -47})
    sexta_santa = _evento({"tipo": "pascoa", "deslocamento_dias": -2})
    corpus = _evento({"tipo": "pascoa", "deslocamento_dias": 60})
    assert calcular_ocorrencias(carnaval, 2026, 2026)[0][0] == date(2026, 2, 17)
    assert calcular_ocorrencias(sexta_santa, 2026, 2026)[0][0] == date(2026, 4, 3)
    assert calcular_ocorrencias(corpus, 2026, 2026)[0][0] == date(2026, 6, 4)


def test_ultimo_dia_util_do_mes():
    regra = {"tipo": "ultimo_dia_util_mes", "mes": 8}  # 31/08/2025 foi domingo
    assert calcular_ocorrencias(_evento(regra), 2025, 2025) == [
        (date(2025, 8, 29), date(2025, 8, 29))]


def test_vigencia_e_excecoes():
    evento = _evento({"tipo": "data_fixa_anual", "mes": 11, "dia": 20},
                     vigencia={"de": 2024},
                     excecoes={2026: ["2026-11-21", "2026-11-21"], 2027: None})
    anos = [i.year for i, _ in calcular_ocorrencias(evento, 2023, 2028)]
    assert anos == [2024, 2025, 2026, 2028]  # sem 2023 (vigência) e sem 2027 (exceção)
    assert calcular_ocorrencias(evento, 2026, 2026) == [(date(2026, 11, 21),) * 2]


def test_feriados_br_declarativos():
    feriados = carregar_feriados_br()
    assert verificar(feriados) == []
    assert eh_feriado(date(2026, 9, 7), feriados)
    assert not eh_feriado(date(2026, 9, 8), feriados)
    consciencia = [f for f in feriados if "Consciência" in f["evento"]][0]
    assert calcular_ocorrencias(consciencia, 2023, 2023) == []  # só virou nacional em 2024


def test_heranca_sobrescrita_e_remocao():
    base = carregar()
    projeto = {"eventos": {"herdar": "regras/eventos.yaml", "feriados_br": True,
                           "remover": ["Black November"],
                           "eventos": [{"evento": "Natal", "tipo": "sazonal", "prioridade": 1,
                                        "regra": {"tipo": "intervalo_anual",
                                                  "inicio": "12-01", "fim": "12-25"}},
                                       {"evento": "Aniversário da loja", "tipo": "campanha",
                                        "prioridade": 4,
                                        "regra": {"tipo": "data_fixa_anual", "mes": 3, "dia": 15}}]}}
    from pathlib import Path
    eventos = cfg.carregar_eventos(projeto, Path("."))
    nomes = [e["evento"] for e in eventos]
    assert "Black November" not in nomes
    assert "Aniversário da loja" in nomes and "Carnaval" in nomes
    natal = [e for e in eventos if e["evento"] == "Natal"][0]
    assert natal["regra"]["inicio"] == "12-01"  # sobrescrito pelo projeto
    assert verificar(eventos) == []
    assert mesclar_eventos(base, [], remover=["Natal"]) == \
        [e for e in base if e["evento"] != "Natal"]


def test_verificar_aponta_regra_apos_sem_base_e_janela_negativa():
    problemas = verificar([_evento({"tipo": "apos", "dias": 1},
                                   janela={"dias_antes": -1})])
    assert any("base" in p for p in problemas)
    assert any("janela.dias_antes" in p for p in problemas)
