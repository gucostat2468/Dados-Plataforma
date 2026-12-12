"""Linha com rótulo legível, período parcial fora da série e dispersão explicada."""
import pandas as pd

from motor_lake.dashboards import _como_ler_dispersao, _separar_periodos_parciais
from motor_lake.relatorio_completo import (
    _indices_rotulo_linha, _rotulos_dispersao_sem_amontoar, _rotulos_sem_amontoar)


def test_linha_curta_rotula_todos_os_pontos():
    rot = _rotulos_sem_amontoar("line", [5.2, 5.1, 5.3, 5.3, 5.2, 5.1, 5.1, 5.5, 5.3, 5.0],
                                "0.0", 0, 1)
    assert rot["value"] and "custom" not in rot  # todos, sem amontoar


def test_linha_longa_rotula_pontos_chave_e_viradas():
    vals = [2.9, 2.8, 3.1, 2.7, 2.8, 2.7, 2.9, 2.6, 2.7, 2.5, 2.5,
            2.3, 2.4, 2.4, 2.4, 2.4, 2.4, 2.2, 2.4, 2.4, 2.5]
    idx = _indices_rotulo_linha(vals)
    assert {0, len(vals) - 1, vals.index(min(vals)), vals.index(max(vals))} <= idx
    assert len(idx) <= 9
    rot = _rotulos_sem_amontoar("line", vals, "0.0", 0, 2)
    marcados = [i for i, c in enumerate(rot["custom"]) if "delete" not in c]
    assert set(marcados) == idx


def test_periodo_parcial_sai_da_linha():
    pp = pd.DataFrame({"temporada": [2014, 2015, 2016, 2017, 2025],
                       "media": [5.7, 5.2, 5.1, 5.3, 5.0],
                       "jogos_com_dado": [32, 760, 758, 758, 760]})
    comp, parcial = _separar_periodos_parciais(pp)
    assert comp["temporada"].tolist() == [2015, 2016, 2017, 2025]
    assert parcial["temporada"].tolist() == [2014]


def test_dispersao_nome_em_toda_bolinha():
    nomes = [f"Clube {i}" for i in range(12)]
    rot = _rotulos_dispersao_sem_amontoar(list(range(12)), list(range(12)), nomes=nomes)
    assert [c["value"] for c in rot["custom"]] == nomes


def test_dispersao_explica_os_quatro_lados():
    texto = _como_ler_dispersao("clube", "sofre pouco", "sofre muito",
                                "marca pouco", "marca muito",
                                "O melhor canto é o superior esquerdo.")
    for trecho in ("À esquerda = sofre pouco", "à direita = sofre muito",
                   "embaixo = marca pouco", "em cima = marca muito",
                   "superior esquerdo"):
        assert trecho in texto
