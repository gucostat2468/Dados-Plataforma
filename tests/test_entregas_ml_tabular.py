import json

import pytest

from motor_lake.entregas import (
    SUBPASTAS_ENTREGA,
    EntregaDentroDoRepositorio,
    criar_estrutura_entrega,
    registrar_manifesto,
)
from motor_lake.ml_tabular import backtest_tabular, executar_prova_ml_tabular, gerar_dados_sinteticos_tabular


def test_estrutura_automatica_fora_do_repo(tmp_path):
    repo = tmp_path / "Dados-Plataforma"
    repo.mkdir()
    raiz = tmp_path / "Dados-Plataforma-Entregas"
    entrega = criar_estrutura_entrega(
        "Loja Exemplo", "v1 prova", cliente="Cliente A", data="2027-01-02",
        ambiente={"ENTREGAS_DIR": str(raiz)}, repo_dir=repo)
    assert entrega.caminho == raiz / "cliente-a" / "loja-exemplo" / "2027-01-02_v1-prova"
    for subpasta in SUBPASTAS_ENTREGA:
        assert (entrega.caminho / subpasta).is_dir()
    # idempotente: rodar de novo não apaga o que já existe
    (entrega.subpastas["relatorio"] / "ok.txt").write_text("ok", encoding="utf-8")
    criar_estrutura_entrega("Loja Exemplo", "v1 prova", cliente="Cliente A",
                            data="2027-01-02", ambiente={"ENTREGAS_DIR": str(raiz)},
                            repo_dir=repo)
    assert (entrega.subpastas["relatorio"] / "ok.txt").exists()


def test_entrega_dentro_do_repo_reprova_nomeado(tmp_path):
    repo = tmp_path / "Dados-Plataforma"
    repo.mkdir()
    with pytest.raises(EntregaDentroDoRepositorio, match="dentro do repositorio reprovada"):
        criar_estrutura_entrega("loja", ambiente={"ENTREGAS_DIR": str(repo / "saida")},
                                repo_dir=repo)


def test_manifesto_hash_sem_segredo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    entrega = criar_estrutura_entrega(
        "loja", "v1", data="2027-01-02",
        ambiente={"ENTREGAS_DIR": str(tmp_path / "entregas")}, repo_dir=repo)
    (entrega.subpastas["excel"] / "relatorio.xlsx").write_bytes(b"excel-de-prova")
    manifesto = registrar_manifesto(
        entrega, origem="teste", modelo_ia={"provedor": "gemini", "api_key": "NAO-GRAVAR"},
        detalhes={"token": "NAO-GRAVAR", "linhas": 10})
    texto = (entrega.caminho / "manifesto.json").read_text(encoding="utf-8")
    assert "NAO-GRAVAR" not in texto
    arquivo = manifesto["arquivos"][0]
    assert arquivo["caminho"] == "excel/relatorio.xlsx"
    assert arquivo["bytes"] == len(b"excel-de-prova")
    assert len(arquivo["sha256"]) == 64
    assert json.loads(texto)["versao_legivel"] == "v1"


def test_ml_tabular_baseline_backtest_e_ausencia_declarada():
    resultado = backtest_tabular(gerar_dados_sinteticos_tabular(n=360))
    assert "Baseline: taxa historica" in resultado["resultados"]
    assert resultado["janelas_temporais"] == 4
    assert resultado["natureza"].startswith("prova sintetica")
    assert "de cada 100" in resultado["leitura_leiga"]
    # extra ausente é declarado; extra instalado entra como candidato
    for rotulo in ("LightGBM", "XGBoost", "CatBoost"):
        assert rotulo in resultado["resultados"] or rotulo in resultado["ausencias_declaradas"]
    assert resultado["optuna"]["estado"] in {"disponivel_opcional", "ausente_declarado"}
    assert resultado["mlflow"]["estado"] in {"disponivel_opcional", "ausente_declarado"}


def test_prova_ml_grava_fora_do_repo_com_real_ao_lado(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    entrega = criar_estrutura_entrega(
        "prova-ml", "v1", data="2027-01-02",
        ambiente={"ENTREGAS_DIR": str(tmp_path / "entregas")}, repo_dir=repo)
    resultado = executar_prova_ml_tabular(entrega)
    assert (entrega.subpastas["relatorio"] / "prova_ml_tabular.md").exists()
    assert (entrega.subpastas["modelo"] / "prova_ml_tabular.json").exists()
    evidencias = (entrega.subpastas["evidencias"] / "real_ao_lado_do_preditivo.csv").read_text()
    assert "real,probabilidade" in evidencias or "modelo,real,probabilidade" in evidencias
    manifesto = json.loads((entrega.caminho / "manifesto.json").read_text(encoding="utf-8"))
    caminhos = {a["caminho"] for a in manifesto["arquivos"]}
    assert "relatorio/prova_ml_tabular.md" in caminhos
    assert resultado["melhor_modelo"]
    assert not list(repo.rglob("prova_ml_tabular*"))
