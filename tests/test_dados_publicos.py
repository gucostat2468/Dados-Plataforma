"""Regressões achadas pela prova com dados públicos reais (2026-12-12).

A API PTAX do Banco Central devolve ``dataHoraCotacao`` com fração de
segundo (``2011-01-03 17:37:45.128``). O conversor de data trocava todo
ponto por hífen ao normalizar a data ISO, transformando a fração em
``-128`` e invalidando 76% das linhas em quarentena.
"""
import pandas as pd

from motor_lake.limpeza import _conv_data


def test_data_com_fracao_de_segundo_api_banco_central():
    valor, ok = _conv_data("2011-01-03 17:37:45.128")
    assert ok
    assert valor == pd.Timestamp("2011-01-03")


def test_data_iso_com_ponto_continua_ano_mes_dia():
    valor, ok = _conv_data("2024.02.01")
    assert ok
    assert valor == pd.Timestamp("2024-02-01")


def test_data_iso_invalida_continua_recusada():
    assert _conv_data("2024-13-01") == (None, False)


def test_ponto_decimal_com_muitas_casas_nao_e_milhar():
    """Índice IBGE PMC: "101.571" é decimal, não 101571."""
    from motor_lake.limpeza import ponto_e_milhar
    serie = pd.Series(["82.62240", "76.75831", "101.571", "97.386",
                       "110.59568"])
    assert ponto_e_milhar(serie) is False


def test_ponto_milhar_brasileiro_continua_milhar():
    from motor_lake.limpeza import ponto_e_milhar
    serie = pd.Series(["1.234", "2.345,67", "10.000"])
    assert ponto_e_milhar(serie) is True
