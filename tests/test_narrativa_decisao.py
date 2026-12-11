"""Abas Análise Descritiva (texto corrido) e Tomada de Decisão (caminho fundamentado)."""
import pandas as pd
from openpyxl import load_workbook

from motor_lake.analise_descritiva import analisar
from motor_lake.narrativa_decisao import decisao, narrativa
from motor_lake.relatorio_completo import escrever_relatorio_completo
from tests.test_analise_descritiva import _contexto_ecommerce


def _contexto_rh():
    colaboradores = pd.DataFrame({
        "departamento": ["Vendas"] * 30 + ["Operações"] * 30,
        "admissao": pd.to_datetime(
            [f"{ano}-{mes:02d}-10" for ano in (2022, 2023, 2024, 2025)
             for mes in range(1, 13)][:48] + ["2021-03-10"] * 12),
        "desligamento": pd.to_datetime(
            ["2025-06-01"] * 18 + [None] * 42),
        "salario": [4000.0 + 100 * i for i in range(60)],
    })
    return {
        "nome": "rh_teste",
        "projeto": {"nome_exibicao": "RH Teste",
                    "analise": {"fluxo": {"tabela": "colaboradores", "entrada": "admissao",
                                          "saida": "desligamento",
                                          "rotulo_entrada": "Admitidos",
                                          "rotulo_saida": "Demitidos",
                                          "recortes": ["departamento"]}},
                    "tabelas": {"colaboradores": {"colunas": {
                        "salario": {"tipo": "numero"}}}},
                    "relatorios": {}},
        "resultado": {"tabelas": {"colaboradores": {"linhas_bronze": 60,
                                                    "linhas_silver": 60,
                                                    "duplicadas": 0, "quarentena": 0}},
                      "validacoes": [("a", 1, True)]},
        "qualidade": [{"preenchido_pct": 100.0}],
        "silver": {"colaboradores": colaboradores},
        "dims": {}, "fatos": {}, "calendario": pd.DataFrame(), "relatorios": {},
    }


def test_descritiva_capitulos_com_numero_significado_e_ressalva():
    contexto = _contexto_ecommerce()
    analise = analisar(contexto)
    texto = narrativa(contexto, analise)
    temas = [c["tema"] for c in texto["capitulos"]]
    assert temas[0] == "abertura"
    assert {"evolucao", "composicao", "oportunidade", "qualidade"} <= set(temas)
    for capitulo in texto["capitulos"]:
        assert capitulo["titulo"] and capitulo["paragrafos"] and capitulo["significa"]
        assert all(len(p) > 60 for p in capitulo["paragrafos"])  # texto de verdade
    junto = " ".join(p for c in texto["capitulos"] for p in c["paragrafos"])
    assert "Notebook" in junto and "Cadeira" in junto  # números reais citados
    assert 1 <= len(texto["sintese"]) <= 5


def test_descritiva_fluxo_rh_e_omissao_por_configuracao():
    contexto = _contexto_rh()
    analise = analisar(contexto)
    texto = narrativa(contexto, analise)
    fluxo_cap = next(c for c in texto["capitulos"] if c["tema"] == "fluxo")
    assert "Admitidos" in fluxo_cap["titulo"]
    assert any("rotatividade" in p.lower() for p in fluxo_cap["paragrafos"])
    contexto["projeto"]["analise"]["descritiva"] = {"omitir": ["fluxo"]}
    texto2 = narrativa(contexto, analise)
    assert "fluxo" not in [c["tema"] for c in texto2["capitulos"]]
    assert texto2["omitidos"]  # omissão registrada, não silenciosa


def test_decisao_recomendacao_ligada_a_descoberta_e_opcoes_completas():
    contexto = _contexto_ecommerce()
    analise = analisar(contexto)
    dados = decisao(contexto, analise)
    assert dados["principal"] and dados["principal"]["acao"]
    assert "descoberta" in dados["principal"]["justificativa"].lower()
    assert dados["decisoes"]
    for d in dados["decisoes"]:
        assert d["descoberta"] and 2 <= len(d["opcoes"]) <= 4
        for op in d["opcoes"]:
            assert op["acao"] and op["porque"] and op["impacto_texto"]
            assert 1 <= op["impacto"] <= 5 and 1 <= op["esforco"] <= 5
            assert op["risco"] and op["prazo"] and op["metrica"] and op["meta"]
            assert op["revisao"]
        assert sum(1 for op in d["opcoes"] if op["recomendada"]) == 1
    assert set(dados["plano"]) == {"30 dias", "60 dias", "90 dias"}
    assert dados["nao_fazer"] and dados["riscos_nao_agir"] and dados["gatilhos"]
    # impacto quantificado carrega a premissa, nunca promessa seca
    quantificados = [op["impacto_texto"] for d in dados["decisoes"] for op in d["opcoes"]
                     if op["impacto_texto"].startswith("Estimativa")]
    assert quantificados and all("premissa" in t for t in quantificados)


def test_decisao_qualidade_ruim_vira_portao_e_config_sobrescreve():
    contexto = _contexto_ecommerce()
    contexto["resultado"]["tabelas"]["pedidos"] = {
        "linhas_bronze": 1000, "linhas_silver": 300, "duplicadas": 200,
        "quarentena": 500}
    analise = analisar(contexto)
    assert analise["score"]["nota"] < analise["score"]["limiar_ambar"]
    dados = decisao(contexto, analise)
    assert "motivos" in dados["principal"]["acao"].lower()
    contexto["projeto"]["analise"]["decisao"] = {
        "recomendacao": "Segurar o lançamento até corrigir o cadastro.",
        "nao_fazer": ["Não abrir filial nova neste trimestre."]}
    dados2 = decisao(contexto, analise)
    assert dados2["principal"]["acao"].startswith("Segurar o lançamento")
    assert dados2["nao_fazer"][0].startswith("Não abrir filial")


def test_sem_dado_ausencia_graciosa():
    contexto = {"nome": "vazio", "projeto": {"nome_exibicao": "Vazio"},
                "resultado": {"tabelas": {}, "validacoes": []}, "qualidade": [],
                "silver": {}, "dims": {}, "fatos": {}, "calendario": pd.DataFrame(),
                "relatorios": {}}
    analise = analisar(contexto)
    texto = narrativa(contexto, analise)
    assert [c["tema"] for c in texto["capitulos"]] == ["abertura", "qualidade"]
    dados = decisao(contexto, analise)
    assert dados["decisoes"] == [] or dados["principal"] is not None


def test_relatorio_completo_abas_novas_e_apontamento_na_executiva(tmp_path):
    caminho = tmp_path / "completo.xlsx"
    escrever_relatorio_completo(_contexto_ecommerce(), caminho)
    livro = load_workbook(caminho)
    assert livro.sheetnames[:12] == [
        "1. Visão Executiva", "2. Dashboard", "3. Indicadores", "4. Tendências",
        "5. Segmentos e Rankings", "6. Cruzamentos e Distribuição",
        "7. Análise Descritiva", "8. Descobertas e Soluções", "9. Tomada de Decisão",
        "10. Qualidade e Confiança", "11. Como Ler e Glossário",
        "12. Inteligência Preditiva"]
    descritiva = " ".join(str(c.value) for linha in livro["7. Análise Descritiva"].iter_rows()
                          for c in linha if c.value)
    assert "O QUE ISSO SIGNIFICA" in descritiva.upper()
    assert "HISTÓRIA QUE OS DADOS CONTAM" in descritiva.upper()
    decisao_txt = " ".join(str(c.value) for linha in livro["9. Tomada de Decisão"].iter_rows()
                           for c in linha if c.value)
    for trecho in ("MELHOR CAMINHO", "IMPACTO × ESFORÇO", "30 / 60 / 90",
                   "O QUE NÃO FAZER", "GATILHOS"):
        assert trecho in decisao_txt.upper()
    executiva = " ".join(str(c.value) for linha in livro["1. Visão Executiva"].iter_rows()
                         for c in linha if c.value)
    assert "Melhor caminho" in executiva
    assert "7. Análise Descritiva" in executiva and "9. Tomada de Decisão" in executiva


def test_decisao_rh_e_rotatividade_nao_concentracao_de_quadro():
    contexto = _contexto_rh()
    # concentra as saídas num departamento: é isso que pede decisão no RH
    contexto["silver"]["colaboradores"].loc[:17, "desligamento"] = pd.Timestamp("2025-06-01")
    dados = decisao(contexto, analisar(contexto))
    titulos = [d["titulo"] for d in dados["decisoes"]]
    assert any("rotatividade" in t.lower() for t in titulos)
    assert not any("dependência" in t.lower() for t in titulos)
