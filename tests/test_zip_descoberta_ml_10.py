"""ZIP na ingestão, descoberta TSV/JSONL e features ML vetorizadas."""
import zipfile

import numpy as np
import pandas as pd
import pytest

from descoberta import _perfil_tabular
from ingestao.leitor import ArquivoIlegivel, ler_planilha
from motor_lake.machine_learning import _features_serie
from motor_lake.validacao_config import validar_projetos


def _zip(caminho, membros):
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, conteudo in membros.items():
            z.writestr(nome, conteudo)
    return caminho


def test_zip_membro_unico_com_linhagem(tmp_path):
    caminho = _zip(tmp_path / "fonte.zip",
                   {"dados.csv": "categoria;valor\nA;10\nB;20\n"})
    lida = ler_planilha(caminho)
    assert len(lida.df) == 2
    assert lida.metadados["formato"] == "zip"
    assert lida.metadados["arquivo"] == "fonte.zip"
    assert lida.metadados["membro_zip"] == "dados.csv"
    assert lida.metadados["membro_sha256"]


def test_zip_varios_membros_exige_declaracao_e_padrao_resolve(tmp_path):
    caminho = _zip(tmp_path / "cvm.zip", {
        "dfp_DRE_con_2024.csv": "empresa;valor\nA;1\n",
        "dfp_BPA_con_2024.csv": "empresa;valor\nA;2\n"})
    with pytest.raises(ArquivoIlegivel, match="membro_zip"):
        ler_planilha(caminho)
    lida = ler_planilha(caminho, membro_zip="*DRE*.csv")
    assert lida.metadados["membro_zip"] == "dfp_DRE_con_2024.csv"
    with pytest.raises(ArquivoIlegivel):
        ler_planilha(caminho, membro_zip="*.csv")  # ambíguo
    with pytest.raises(ArquivoIlegivel):
        ler_planilha(caminho, membro_zip="*inexistente*.csv")


def test_zip_traversal_e_symlink_recusados(tmp_path):
    caminho = _zip(tmp_path / "mal.zip", {"../fora.csv": "a;b\n1;2\n"})
    # nome interno nunca vira caminho: lê sem escrever fora do temporário
    lida = ler_planilha(caminho)
    assert len(lida.df) == 1
    assert not (tmp_path.parent / "fora.csv").exists()
    caminho2 = tmp_path / "link.zip"
    with zipfile.ZipFile(caminho2, "w") as z:
        info = zipfile.ZipInfo("link.csv")
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(ArquivoIlegivel):
        ler_planilha(caminho2)


def test_zip_corrompido_e_membro_zip_em_nao_zip(tmp_path):
    caminho = tmp_path / "quebrado.zip"
    caminho.write_bytes(b"isto nao e um zip")
    with pytest.raises(ArquivoIlegivel):
        ler_planilha(caminho)
    csv = tmp_path / "dados.csv"
    csv.write_text("a;b\n1;2\n", encoding="utf-8")
    with pytest.raises(ArquivoIlegivel, match="membro_zip"):
        ler_planilha(csv, membro_zip="dados.csv")


def test_descoberta_tsv_jsonl_e_json_cp1252(tmp_path):
    tsv = tmp_path / "dados.tsv"
    tsv.write_text("categoria\tvalor\nA\t10\nB\t20\n", encoding="utf-8")
    perfil = _perfil_tabular(tsv)
    assert perfil[0]["linhas_de_dados_apos_cabecalho_candidato"] == 2

    jsonl = tmp_path / "dados.jsonl"
    jsonl.write_text('{"categoria": "A", "valor": 10}\n'
                     '{"categoria": "B", "valor": 20}\n', encoding="utf-8")
    perfil = _perfil_tabular(jsonl)
    assert perfil[0]["linhas_de_dados_apos_cabecalho_candidato"] == 2

    ndjson = tmp_path / "dados.ndjson"
    ndjson.write_text('{"categoria": "A"}\n', encoding="utf-8")
    assert _perfil_tabular(ndjson)

    js = tmp_path / "dados.json"
    js.write_bytes('[{"categoria": "Açúcar", "valor": 10}]'.encode("cp1252"))
    perfil = _perfil_tabular(js)
    assert perfil[0]["linhas_de_dados_apos_cabecalho_candidato"] == 1


def test_validacao_membro_zip_texto_nao_vazio():
    projeto = {"tabelas": {"vendas": {
        "arquivo": "fonte.zip", "membro_zip": "  ",
        "colunas": {"valor": {"tipo": "numero"}}}}}
    problemas = validar_projetos({"p": projeto})
    assert any("membro_zip" in p for p in problemas)


def test_features_serie_equivalentes_a_formula_manual():
    valores = np.arange(1.0, 31.0)
    datas = pd.date_range("2024-01-01", periods=30, freq="ME")
    X, y, idx = _features_serie(valores, datas, periodo=7)
    primeira = X.iloc[0]  # prevê o ponto 7 (valor 8)
    assert idx[0] == 7 and y[0] == 8
    assert primeira["lag1"] == 7
    assert primeira["lag2"] == 6
    assert primeira["lag_periodo"] == 1
    assert primeira["media_3"] == pytest.approx((5 + 6 + 7) / 3)
    assert primeira["media_periodo"] == pytest.approx(
        sum(range(1, 8)) / 7)
    # série curta: vazio com colunas, sem quebrar
    X2, y2, idx2 = _features_serie(valores[:3], datas[:3], periodo=7)
    assert X2.empty and len(y2) == 0 and idx2 == []
    assert "lag1" in X2.columns
