"""Dashboards comparativos: anatomia, ranking e reconciliação com o JSON."""
import json
import re

from motor_lake.dashboards_fontes_publicas import (
    ALGORITMOS_POR_FRENTE, gerar_dashboard_fontes_publicas, montar_cartoes)
from motor_lake.entregas import criar_estrutura_entrega
from motor_lake.fontes_publicas_reais import executar_prova_fontes_publicas
from motor_lake.fontes_publicas_reais import CATALOGO_FONTES_PUBLICAS
from tests.test_fontes_publicas_reais import _zip_vinho_fixture


def _relatorio(tmp_path):
    fixtures = {
        "bcb_ipca": json.dumps(
            [{"data": f"01/{(i % 12) + 1:02d}/2025", "valor": "0.40"}
             for i in range(20)]).encode(),
        "banco_mundial_pib_per_capita": json.dumps(
            [{"page": 1},
             [{"date": str(ano), "value": 8000.0 + ano}
              for ano in range(2015, 2025)]]).encode(),
        "ibge_estados": json.dumps([
            {"id": 35, "sigla": "SP", "nome": "São Paulo",
             "regiao": {"id": 3, "sigla": "SE", "nome": "Sudeste"}}]).encode(),
        "sec_apple_receita": json.dumps({"entityName": "Apple Inc.", "units": {"USD": [
            {"end": "2024-09-28", "val": 100, "form": "10-K", "fp": "FY", "frame": "CY2024"},
            {"end": "2025-09-27", "val": 110, "form": "10-K", "fp": "FY", "frame": "CY2025"},
        ]}}).encode(),
        "uci_vinho_qualidade": _zip_vinho_fixture(),
        "nyc_311_reclamacoes": json.dumps([
            {"complaint_type": "Illegal Parking", "n": "100"},
            {"complaint_type": "Noise", "n": "50"}]).encode(),
        "chicago_alvaras": json.dumps([
            {"permit_type": "PERMIT - RENOVATION", "n": "80"},
            {"permit_type": "PERMIT - NEW", "n": "20"}]).encode(),
    }
    por_url = {f.url: fixtures[f.chave] for f in CATALOGO_FONTES_PUBLICAS}
    entrega = criar_estrutura_entrega(
        "fontes-publicas-reais", "v1-teste", data="2027-01-02",
        ambiente={"ENTREGAS_DIR": str(tmp_path / "entregas")},
        repo_dir=tmp_path / "repo")
    return executar_prova_fontes_publicas(
        entrega, transporte=lambda url: por_url[url],
        acessado_em="2027-01-02T00:00:00+00:00"), entrega


def test_algoritmos_declarados_para_as_7_frentes_sem_inventar_modelo():
    assert len(ALGORITMOS_POR_FRENTE) == 7
    assert "sem modelo" in ALGORITMOS_POR_FRENTE["ibge_estados"][0]
    assert "scikit-learn" in ALGORITMOS_POR_FRENTE["uci_vinho_qualidade"][1]
    assert "média móvel" in ALGORITMOS_POR_FRENTE["bcb_ipca"][0]


def test_cartoes_anatomia_completa_e_legenda_acima_do_grafico(tmp_path):
    relatorio, _ = _relatorio(tmp_path)
    cartoes = montar_cartoes(relatorio)
    assert len(cartoes) == 8  # comparativo geral + 7 frentes
    for cartao in cartoes:
        for trecho in ("Como ler:", "Legenda:", "Leitura:", "Decisão:",
                       "Biblioteca escolhida pelo seletor das 32:",
                       "Fonte:", "Frescor:", "<table>"):
            assert trecho in cartao
        assert cartao.index("Legenda:") < cartao.index("<svg")


def test_ranking_maior_em_cima_e_numeros_reconciliados(tmp_path):
    relatorio, entrega = _relatorio(tmp_path)
    destino = gerar_dashboard_fontes_publicas(relatorio, entrega)
    pagina = destino.read_text(encoding="utf-8")
    blocos = re.findall(r'class="dados-cartao">(.*?)</script>', pagina, re.S)
    assert len(blocos) == 8
    for bloco in blocos:
        dados = json.loads(bloco.replace("&quot;", '"'))
        valores = [i["valor"] for i in dados["itens"]]
        assert valores == sorted(valores, reverse=True)
        assert dados["biblioteca"]
    analises = {r["chave"]: r["analise"] for r in relatorio["resultados"]}
    assert f"{analises['bcb_ipca']['acumulado_12_meses_pct']:.2f}".replace(
        ".", ",") in pagina
    assert str(analises["ibge_estados"]["registros"]) in pagina
    assert "API_KEY" not in pagina and "Bearer " not in pagina


def test_dashboard_grava_fora_do_repo_e_no_manifesto(tmp_path):
    relatorio, entrega = _relatorio(tmp_path)
    destino = gerar_dashboard_fontes_publicas(relatorio, entrega)
    assert destino.parent.name == "painel"
    assert str(tmp_path) in str(destino)
    manifesto = (entrega.caminho / "manifesto.json").read_text(encoding="utf-8")
    assert "dashboards_fontes_publicas.html" in manifesto
