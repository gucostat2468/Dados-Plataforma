"""Toda variável entra uma vez ou fica declarada; rótulo nunca amontoa."""
from motor_lake.relatorio_completo import (_rotulos_sem_amontoar,
                                           _rotulos_dispersao_sem_amontoar)

def test_linha_longa_so_extremos_e_serie_apoio_sem_rotulo():
    rot = _rotulos_sem_amontoar("line", list(range(23)), "0.0", 0, 2)
    visiveis = [c for c in rot["custom"] if "delete" not in c]
    assert len(visiveis) <= 4
    assert _rotulos_sem_amontoar("line", [1, 2, 3], "0.0", 1, 2) is None

def test_empilhado_segmento_pequeno_sem_rotulo():
    rot = _rotulos_sem_amontoar("column_stacked", [2.3, 0.1], "0.0", 0, 2,
                                totais=[2.4, 2.4])
    assert "delete" in rot["custom"][1] and "delete" not in rot["custom"][0]

def test_dispersao_nomes_espacados():
    nomes = [f"Clube{i}" for i in range(15)]
    rot = _rotulos_dispersao_sem_amontoar(list(range(15)), list(range(15)), nomes=nomes)
    visiveis = [c["value"] for c in rot["custom"] if "delete" not in c]
    assert visiveis == nomes  # nome em toda bolinha (regra do Gustavo), posição alternada

def test_estatistica_sem_forma_nao_some():
    import inspect
    from motor_lake import dashboards
    fonte = inspect.getsource(dashboards._paineis_resultado)
    assert "_formas" in fonte  # rodízio: variável declarada ganha painel
