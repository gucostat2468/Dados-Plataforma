"""Caça a defeitos — rodada 3 (fuzzing, invariantes, datas/números/texto,
ML extremo, fontes reais e performance).

Cada teste nasceu de defeito real encontrado atacando: injeção de fórmula
no Excel gerado, data ISO inválida virando outra data, categoria só com
emoji fundindo com outra, CSV UTF-16 do Excel virando lixo, consulta
declarada com SLEEP/LOAD_FILE/comentário condicional do MySQL, ML
publicando previsão infinita e monitoramento com NaN dizendo "tudo bem".
"""
import os
import random
import time

import numpy as np
import pandas as pd
import pytest
import yaml
from openpyxl import load_workbook

from ingestao.leitor import ArquivoIlegivel, ler_planilha
from motor.fontes import ConectorMongo, problema_consulta, validar_config_fonte
from motor_lake.limpeza import CONVERSORES, chave_texto, de_para_por_frequencia
from motor_lake.machine_learning import SemML, monitorar, prever_serie
from motor_lake.motor import escrever_excel, processar, tratar_tabela
from motor_lake.validacao_config import validar_projetos


# ------------------------------------------------------------------ Excel
def test_texto_de_origem_nao_vira_formula_no_excel(tmp_path):
    caminho = tmp_path / "saida.xlsx"
    escrever_excel({"Aba": pd.DataFrame(
        {"nome": ["=2+5+cmd|' /C calc'!A0", "+2+5", "@SUM(A1:A9)",
                  "https://exemplo.invalid/x"], "v": [1, 2, 3, 4]})}, caminho)
    wb = load_workbook(caminho)
    tipos = [c.data_type for ws in wb.worksheets for row in ws.iter_rows()
             for c in row]
    assert "f" not in tipos  # nenhuma célula virou fórmula


# ------------------------------------------------------------------ datas
def test_data_iso_invalida_nao_vira_outra_data():
    assert CONVERSORES["data"]("2024-13-01") == (None, False)
    assert CONVERSORES["data"]("2023-02-29") == (None, False)
    assert CONVERSORES["data"]("2024-02-29")[1] is True  # bissexto válido


def test_timestamp_unix_segundos_e_milissegundos():
    seg, ok = CONVERSORES["data"](1700000000)
    ms, ok2 = CONVERSORES["data"]("1700000000000")
    assert ok and ok2 and seg == ms == pd.Timestamp("2023-11-14")


def test_data_com_fuso_mantem_dia_local_declarado():
    valor, ok = CONVERSORES["data"]("2024-01-01T00:30:00+05:00")
    assert ok and valor == pd.Timestamp("2024-01-01")


# ------------------------------------------------------------ números/texto
@pytest.mark.parametrize("texto,esperado", [
    ("€ 1.234,56", 1234.56), ("£10", 10.0), ("US$ 99,90", 99.90),
    ("(R$ 1.234,56)", -1234.56), ("12%", 12.0), ("1.234.567,89", 1234567.89),
])
def test_numero_moeda_estrangeira_e_formatos(texto, esperado):
    assert CONVERSORES["numero"](texto) == (esperado, True)


def test_texto_sem_caractere_de_controle():
    valor, ok = CONVERSORES["texto"]("a\x00b\x07c\nd")
    assert ok and valor == "abc d"


def test_categoria_so_com_emoji_nao_funde_com_outra():
    mapa = de_para_por_frequencia(pd.Series(["🔥", "⭐", "🔥"]))
    assert mapa["🔥"] == "🔥" and mapa["⭐"] == "⭐"
    assert chave_texto("🔥") != chave_texto("⭐")


# ------------------------------------------------------------------ leitor
def test_csv_utf16_do_excel(tmp_path):
    p = tmp_path / "unicode.csv"
    p.write_bytes(b"\xff\xfe" + "id;nome\n1;José\n".encode("utf-16-le"))
    lida = ler_planilha(p)
    assert lida.colunas == ["id", "nome"]
    assert lida.linhas[0]["dados"]["nome"] == "José"
    assert lida.metadados["codificacao"] == "utf-16"


def test_csv_aspas_truncadas_erro_leigo(tmp_path):
    p = tmp_path / "truncado.csv"
    p.write_text('id;nome\n1;"sem fechar\n2;ok\n', encoding="utf-8")
    with pytest.raises(ArquivoIlegivel, match="truncado|aspas"):
        ler_planilha(p)


def test_cabecalho_duplicado_sinalizado(tmp_path):
    p = tmp_path / "dup.csv"
    p.write_text("id;valor;valor\n1;10;99\n", encoding="utf-8")
    lida = ler_planilha(p)
    assert lida.metadados["colunas_duplicadas"] == ["valor"]


def test_json_lista_de_valores_soltos_erro_leigo(tmp_path):
    p = tmp_path / "x.json"
    p.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ArquivoIlegivel, match="valores soltos"):
        ler_planilha(p)


def test_fuzzing_leitor_e_config_nunca_traceback(tmp_path):
    rng = random.Random(42)
    pedacos = ["id", "nome", ";", ",", "\n", '"', "José", "🔥", "\x00",
               "2024-01-01", "{", "}", "[", "]", "null", "\\", "\r\n"]
    for i in range(300):
        ext = rng.choice([".csv", ".json", ".jsonl", ".tsv"])
        p = tmp_path / f"fuzz{i}{ext}"
        p.write_text("".join(rng.choice(pedacos)
                             for _ in range(rng.randint(1, 60))),
                     encoding="utf-8", errors="ignore")
        try:
            lida = ler_planilha(p)
            assert len(set(lida.colunas)) == len(lida.colunas)
        except ArquivoIlegivel:
            pass  # erro leigo é o comportamento certo
    valores = [None, True, 1, -1, 0, 1.5, "x", "", [], {}, [1], {"a": 1},
               float("inf"), "../evil"]
    chaves = ["tabelas", "modelo", "analise", "ml", "privacidade", "regras",
              "relatorios", "nome_exibicao", "limite_quarentena_pct"]
    for _ in range(300):
        proj = {rng.choice(chaves): rng.choice(valores)
                for _ in range(rng.randint(1, 5))}
        assert isinstance(validar_projetos({"projetos": {"p": proj}}), list)


# ------------------------------------------------------------------ fontes
@pytest.mark.parametrize("consulta", [
    "SELECT SLEEP(5)",
    "SELECT pg_sleep(5)",
    "SELECT LOAD_FILE('/etc/passwd')",
    "SELECT BENCHMARK(1000000, MD5('a'))",
    "SELECT id /*!50000 , SLEEP(1) AS x */ FROM vendas",
    "SELECT * FROM dblink('host=x', 'select 1') AS t(a int)",
])
def test_consulta_com_funcao_perigosa_recusada(consulta):
    assert problema_consulta(consulta) is not None


def test_mongo_valor_texto_where_passa_chave_perigosa_nao():
    cfg = {"tipo": "mongodb", "conexao_env": "MONGO_URL", "banco": "loja",
           "tabelas": {"pedidos": {"filtro": {"nome": "$where"}}}}
    assert not [p for p in validar_config_fonte("loja", cfg) if "filtro" in p]
    cfg["tabelas"]["pedidos"]["filtro"] = {"$expr": {"$function": {"body": "x"}}}
    assert [p for p in validar_config_fonte("loja", cfg) if "filtro" in p]
    with pytest.raises(Exception):
        ConectorMongo(cliente=None, banco="loja").ler(
            "pedidos", {"filtro": {"a": [{"$where": "1"}]}})


@pytest.mark.skipif(not os.getenv("LOJA_MYSQL_URL"),
                    reason="sem MariaDB/MySQL real neste ambiente")
def test_mysql_real_leitura_e_trava():
    from motor.fontes import ler_fonte
    cfg = {"tipo": "mysql", "conexao_env": "LOJA_MYSQL_URL",
           "tabelas": {"vendas": {"papel": "FATO"}}}
    tabelas, _ = ler_fonte("loja", cfg)
    assert len(tabelas["vendas"]) >= 1


# ---------------------------------------------------------------------- ML
def _serie(valores):
    return pd.Series(valores, index=pd.date_range("2022-01-01",
                                                   periods=len(valores),
                                                   freq="MS"))


def test_ml_serie_com_infinito_recusa():
    with pytest.raises(SemML, match="infinito"):
        prever_serie(_serie([100.0] * 35 + [np.inf]))


def test_ml_buraco_no_meio_nao_desalinha():
    valores = [100.0 + i for i in range(36)]
    for i in range(10, 16):
        valores[i] = np.nan
    r = prever_serie(_serie(valores))
    assert len(r["historico"]) == 36  # buraco recolocado na grade mensal
    assert all(np.isfinite(p["previsao"]) for p in r["previsoes"])


def test_monitoramento_com_nan_nao_diz_tudo_bem():
    with pytest.raises(SemML):
        monitorar([100.0, np.nan], [100.0, 100.0], mae_referencia=5)


def test_ml_constante_e_curta():
    r = prever_serie(_serie([100.0] * 36))
    assert all(p["previsao"] == pytest.approx(100.0) for p in r["previsoes"])
    with pytest.raises(SemML):
        prever_serie(_serie([1.0, 2, 3, 4, 5]))


# ------------------------------------------------------- invariantes ponta a ponta
def _projeto(tmp_path, linhas, nome_dir="datalake"):
    proj = {"nome_exibicao": "Loja Teste", "limite_quarentena_pct": 60,
            "privacidade": {"mascarar": ["nome"]},
            "tabelas": {"vendas": {"arquivos": "vendas.csv", "chave": ["id"],
                                   "colunas": {
                                       "id": {"tipo": "inteiro"},
                                       "nome": {"tipo": "texto"},
                                       "data": {"tipo": "data", "obrigatoria": True},
                                       "canal": {"tipo": "texto"},
                                       "valor": {"tipo": "numero"}}}},
            "modelo": {"dimensoes": {}, "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "dimensoes": [], "medidas": ["valor"],
                "degeneradas": ["canal"]}}},
            "analise": {"destaques": ["canal"]},
            "relatorios": {"resumo": {"fato": "fato_vendas", "medidas": {
                "total": {"soma": "valor", "formato": "moeda"}}}}}
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump({"loja": proj}, allow_unicode=True),
                       encoding="utf-8")
    bronze = tmp_path / nome_dir / "1_bronze" / "loja"
    bronze.mkdir(parents=True)
    (bronze / "vendas.csv").write_text(
        "id;nome;data;canal;valor\n" + "\n".join(linhas) + "\n",
        encoding="utf-8")
    return arquivo, tmp_path / nome_dir


def _total_fato(lake):
    fato = lake / "3_gold" / "loja" / "modelo" / "fato_vendas.parquet"
    return pd.read_parquet(fato)["valor"].sum()


def test_invariantes_ordem_repeticao_e_mascaramento(tmp_path):
    linhas = [f"{i};Maria Silva {i};2024-{(i % 12) + 1:02d}-15;Loja;{i * 10}"
              for i in range(1, 61)]
    arquivo, lake = _projeto(tmp_path, linhas)
    # coluna sem 'origem' declarada procura o próprio nome (antes KeyError)
    r1 = processar("loja", raiz_lake=str(lake), arquivo_config=str(arquivo),
                   raiz_projeto=tmp_path)
    assert r1["publicado"], r1.get("validacoes")
    total1 = _total_fato(lake)
    assert total1 == sum(i * 10 for i in range(1, 61))
    # rodar de novo: mesmo resultado
    assert processar("loja", raiz_lake=str(lake), arquivo_config=str(arquivo),
                     raiz_projeto=tmp_path)["publicado"]
    assert _total_fato(lake) == total1
    # embaralhar as linhas da fonte: mesmo total
    embaralhadas = linhas[:]
    random.Random(7).shuffle(embaralhadas)
    arquivo2, lake2 = _projeto(tmp_path, embaralhadas, nome_dir="lake2")
    assert processar("loja", raiz_lake=str(lake2),
                     arquivo_config=str(arquivo2),
                     raiz_projeto=tmp_path)["publicado"]
    assert _total_fato(lake2) == total1
    # mascaramento: nome íntegro em nenhum artefato fora do Bronze
    for caminho in lake.rglob("*"):
        if caminho.is_file() and "1_bronze" not in caminho.parts:
            assert b"Maria Silva" not in caminho.read_bytes(), caminho
    # recuperação: Gold corrompido à mão, rodada regenera e publica
    fato = lake / "3_gold" / "loja" / "modelo" / "fato_vendas.parquet"
    fato.write_bytes(b"lixo truncado")
    assert processar("loja", raiz_lake=str(lake), arquivo_config=str(arquivo),
                     raiz_projeto=tmp_path)["publicado"]
    assert _total_fato(lake) == total1


def test_caminho_com_espaco_e_acento(tmp_path):
    linhas = [f"{i};Maria;2024-01-15;Loja;10" for i in range(1, 31)]
    arquivo, lake = _projeto(tmp_path, linhas, nome_dir="meu lake ção")
    assert processar("loja", raiz_lake=str(lake), arquivo_config=str(arquivo),
                     raiz_projeto=tmp_path)["publicado"]


# ------------------------------------------------------------- performance
def test_tratar_tabela_200k_linhas_rapido():
    n = 200_000
    bruto = pd.DataFrame({
        "id": np.arange(n).astype(str), "data": "2024-01-15",
        "categoria": [f"cat_{i % 5000}" for i in range(n)],
        "valor": "123,45", "_arquivo": "g.csv", "_linha": range(2, n + 2),
        "_ordem": 0, "_ausentes": ""})
    cfg = {"chave": ["id"], "colunas": {
        "id": {"tipo": "inteiro"}, "data": {"tipo": "data"},
        "categoria": {"tipo": "texto", "padronizar": True},
        "valor": {"tipo": "numero"}}}
    inicio = time.time()
    silver, quarentena, duplicadas, resumo, *_ = tratar_tabela(bruto, cfg)
    assert resumo["linhas_silver"] == n
    assert time.time() - inicio < 30  # antes: ~17s só em 200k, 85s em 1M
