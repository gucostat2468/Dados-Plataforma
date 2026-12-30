"""Gerador de guia offline por projeto: portões, LGPD, decisão e pacote."""
import json
from pathlib import Path

from motor.guia_offline import coluna_sensivel, gerar, perguntas_faltantes

BASE = {
    "empresa": "X", "projeto": "p1", "nicho_confirmado": "varejo",
    "confirmado": True, "personas": ["diretoria"],
    "regras_negocio": ["uma venda = pedido pago"],
    "medidas_dax": [{"nome": "Receita", "formula": "SUM(f[v])", "leitura": "entrou"}],
    "tabelas": [{"nome": "f", "linhas": 10, "colunas": [
        {"nome": "data", "tipo": "data", "papel": "data"},
        {"nome": "uf", "tipo": "texto", "papel": "dimensao"},
        {"nome": "cpf_cliente", "tipo": "cpf"}]}],
}


def test_sem_confirmacao_nao_gera_guia(tmp_path):
    p = {**BASE, "confirmado": False}
    r = gerar(p, tmp_path / "g")
    assert not r["gerado"] and r["perguntas"]
    assert (tmp_path / "g" / "PERGUNTAS-ANTES-DE-GUIAR.md").exists()
    assert not (tmp_path / "g" / "GUIA.md").exists()


def test_nicho_nunca_adivinhado():
    p = {k: v for k, v in BASE.items() if k != "nicho_confirmado"}
    assert any("nicho" in f for f in perguntas_faltantes(p))


def test_lgpd_bloqueada_sem_valor(tmp_path):
    assert coluna_sensivel({"nome": "cpf_cliente", "tipo": "texto"})
    r = gerar(BASE, tmp_path / "g")
    assert r["lgpd_bloqueadas"] == ["f.cpf_cliente"]
    assert "cpf_cliente" in (tmp_path / "g" / "GUIA.md").read_text(encoding="utf-8")


def test_pacote_offline_completo(tmp_path):
    r = gerar(BASE, tmp_path / "guia-p1")
    assert r["gerado"] and r["abas"] >= 2 and r["quadrados"] >= 4
    for nome in ("GUIA.md", "GUIA.html", "mapa-quadrados.json",
                 "tema.json", "FONTES.md", "CHECKPOINT.md"):
        assert (tmp_path / "guia-p1" / nome).exists(), nome
    assert Path(r["zip"]).exists()
    mapa = json.loads((tmp_path / "guia-p1" / "mapa-quadrados.json")
                      .read_text(encoding="utf-8"))
    assert mapa["nicho_confirmado"] == "varejo"
    assert all(q["x"] >= 320 for a in mapa["abas"] for q in a["quadrados"])


def test_projetos_diferentes_guias_diferentes(tmp_path):
    outro = {**BASE, "projeto": "p2", "nicho_confirmado": "saúde",
             "personas": ["diretoria", "operação", "qualidade"]}
    a = gerar(BASE, tmp_path / "a")
    b = gerar(outro, tmp_path / "b")
    assert b["abas"] > a["abas"]  # decisão pelo projeto, não molde fixo


def test_lgpd_sem_falso_positivo_margem_carga_energia():
    # regressão bateria 2026-12-24: "rg" dentro da palavra bloqueava negócio
    for nome in ("margem_bruta", "carga_kg", "energia_kwh"):
        assert not coluna_sensivel({"nome": nome, "tipo": "numero"})
    assert coluna_sensivel({"nome": "rg_cliente", "tipo": "texto"})


def test_muitos_sinais_nunca_fora_da_grade(tmp_path):
    p = {**BASE, "personas": ["a", "b", "c", "d"],
         "sinais": ["tempo", "categoria", "geo", "funil", "relacao", "composicao"]}
    r = gerar(p, tmp_path / "g")
    assert r["gerado"] and r["fora_da_grade"] == []
