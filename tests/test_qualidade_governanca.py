"""Anti-adivinhação + erros + governança: provas com erros plantados.

Princípio provado aqui: regra só vale declarada/confirmada; sugestão do
perfilamento é hipótese com evidência e confiança e NÃO é aplicada.
"""
import json
import sqlite3

import pandas as pd
import pytest
import yaml
from openpyxl import load_workbook

from motor.fontes import validar_config_fonte
from motor.relatorio_fonte import gerar_relatorio_fonte
from motor_lake.analise_descritiva import score_qualidade
from motor_lake.motor import processar
from motor_lake.qualidade import avaliar_regras, perfilar_tabelas, validar_regras
from motor_lake.relatorios_qualidade import frase_humana
from motor_lake.validacao_config import validar_bancos, validar_projetos


def _textos(caminho):
    wb = load_workbook(caminho, data_only=True)
    return wb, " ".join(str(c.value) for ws in wb.worksheets
                        for row in ws.iter_rows() for c in row if c.value)


def test_validacao_de_regras_antes_de_rodar():
    tabelas = {"vendas": ["valor", "uf"]}
    problemas = validar_regras([
        {"tipo": "inventado", "tabela": "vendas", "coluna": "valor"},
        {"tipo": "faixa", "tabela": "vendas", "coluna": "valor"},
        {"tipo": "formato", "tabela": "vendas", "coluna": "uf", "padrao": "["},
        {"tipo": "formula", "tabela": "vendas", "coluna": "valor",
         "expressao": "__import__('os')"},
        {"tipo": "dominio", "tabela": "fantasma", "coluna": "uf", "valores": ["SP"]},
        {"tipo": "volume", "tabela": "vendas", "severidade": "talvez",
         "minimo_linhas": 1},
    ], tabelas)
    texto = " ".join(problemas)
    for trecho in ("tipo", "minimo", "regex inválida", "expressao",
                   "não declarada", "severidade"):
        assert trecho in texto
    assert validar_regras([{"tipo": "faixa", "tabela": "vendas",
                            "coluna": "valor", "minimo": 0}], tabelas) == []


def test_config_invalida_nas_duas_esteiras():
    projeto = {"p": {"tabelas": {"v": {"arquivos": "v.csv", "chave": ["id"],
                                       "colunas": {"id": {"origem": "id"}}}},
                     "regras": [{"tipo": "faixa", "tabela": "v", "coluna": "id"}]}}
    assert any("regras[0]" in p for p in validar_projetos(projeto))
    banco = {"b": {"tabelas": ["v"], "regras": [{"tipo": "volume", "tabela": "v"}]}}
    assert any("regras[0]" in p for p in validar_bancos(banco))
    fonte = {"tipo": "sqlite", "arquivo": "x.db", "tabelas": ["v"],
             "regras": [{"tipo": "frescor", "tabela": "v", "coluna": "data"}]}
    assert any("max_dias" in p for p in validar_config_fonte("f", fonte))


def test_sugestao_nao_e_aplicada_sem_confirmacao():
    df = pd.DataFrame({"id": range(1, 21), "valor": [100.0] * 20,
                       "uf": ["SP", "RJ"] * 10})
    regra_sugerida = {"tipo": "faixa", "tabela": "v", "coluna": "valor",
                      "maximo": 10, "status": "sugerida"}
    assert avaliar_regras({"v": df}, [regra_sugerida]) == []
    regra_nao_confirmada = {**regra_sugerida, "status": None, "confirmada": False}
    assert avaliar_regras({"v": df}, [regra_nao_confirmada]) == []
    confirmada = {k: v for k, v in regra_sugerida.items() if k != "status"}
    assert len(avaliar_regras({"v": df}, [confirmada])) == 20


def test_perfilamento_sugere_com_evidencia_e_yaml():
    vendas = pd.DataFrame({
        "id_venda": range(1, 31), "id_cliente": [1, 2, 3] * 10,
        "uf": ["SP", "RJ", "MG"] * 10, "qtd": [2] * 30,
        "preco": [10.0] * 30, "total": [20.0] * 30,
        "email": [f"c{i}@exemplo.com" for i in range(30)]})
    clientes = pd.DataFrame({"id_cliente": [1, 2, 3]})
    perfil, sugestoes = perfilar_tabelas(
        {"vendas": vendas, "clientes": clientes},
        chaves={"clientes": ["id_cliente"]})
    tipos = {(s["coluna"], s["tipo_sugerido"]) for s in sugestoes}
    assert ("total", "formula") in tipos
    assert ("uf", "dominio") in tipos
    assert ("id_cliente", "referencial") in tipos
    assert ("email", "formato (email)") in tipos
    formula = next(s for s in sugestoes if s["tipo_sugerido"] == "formula")
    assert "30 de 30" in formula["evidencia"] and formula["confianca"] >= 0.9
    assert "status: sugerida" in formula["yaml_para_confirmar"]
    assert "não aplicada" in formula["status"]
    perfil_total = next(p for p in perfil if p["coluna"] == "total")
    assert perfil_total["tipo_inferido"].endswith("(hipótese)")
    assert perfil_total["significado_declarado"] == "(não declarado)"


def test_todos_os_tipos_de_regra():
    df = pd.DataFrame({
        "id": [1, 2, 2, 4], "valor": [10.0, -1.0, 10.0, None],
        "uf": ["SP", "XX", "RJ", "MG"], "inicio": pd.to_datetime(
            ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"]),
        "fim": pd.to_datetime(["2026-01-05", "2026-01-01", "2026-01-06", None]),
        "status": ["entregue", "pendente", "entregue", "entregue"]})
    regras = [
        {"tipo": "obrigatoriedade", "tabela": "v", "coluna": "valor"},
        {"tipo": "unicidade", "tabela": "v", "coluna": "id"},
        {"tipo": "dominio", "tabela": "v", "coluna": "uf", "valores": ["SP", "RJ", "MG"]},
        {"tipo": "faixa", "tabela": "v", "coluna": "valor", "minimo": 0},
        {"tipo": "formato", "tabela": "v", "coluna": "uf", "padrao": r"[A-Z]{2}",
         "severidade": "alerta"},
        {"tipo": "comparacao", "tabela": "v", "coluna": "fim", "operador": ">=",
         "coluna_comparacao": "inicio"},
        {"tipo": "condicional", "tabela": "v",
         "quando": {"coluna": "status", "valor": "entregue"},
         "entao": {"coluna": "fim", "obrigatoria": True}},
        {"tipo": "volume", "tabela": "v", "minimo_linhas": 10},
        {"tipo": "frescor", "tabela": "v", "coluna": "inicio", "max_dias": 1,
         "referencia": "2026-02-01"},
    ]
    violacoes = avaliar_regras({"v": df}, regras, chaves={"v": ["id"]})
    por_tipo = {}
    for v in violacoes:
        por_tipo[v["tipo_regra"]] = por_tipo.get(v["tipo_regra"], 0) + 1
    assert por_tipo == {"obrigatoriedade": 1, "unicidade": 1, "dominio": 1,
                        "faixa": 1, "comparacao": 1, "condicional": 1,
                        "volume": 1, "frescor": 1}
    assert "sem valor" in frase_humana(violacoes[0])


def test_score_reflete_alerta_de_regra_declarada():
    contexto = {"projeto": {}, "resultado": {
        "tabelas": {"v": {"linhas_bronze": 100, "linhas_silver": 100,
                          "duplicadas": 0, "quarentena": 0}},
        "validacoes": [("a", 1, True)]}, "qualidade": []}
    sem = score_qualidade(contexto)["nota"]
    contexto["_qualidade"] = {"violacoes": [
        {"severidade": "alerta", "tipo_regra": "formato", "_indice": 1}] * 20}
    assert score_qualidade(contexto)["nota"] < sem


# ---------------------------------------------------------- esteira planilhas
def _projeto_planilha(tmp_path):
    bronze = tmp_path / "datalake" / "1_bronze" / "loja_q"
    bronze.mkdir(parents=True)
    clientes = ["id_cliente;nome_cliente;email"]
    clientes += [f"{i};Cliente {i} Silva;c{i}@exemplo.com" for i in range(1, 6)]
    (bronze / "clientes.csv").write_text("\n".join(clientes), encoding="utf-8")
    linhas = ["id;id_cliente;data_venda;data_entrega;status;uf;qtd;preco;total"]
    for i in range(1, 21):  # 20 linhas boas
        linhas.append(f"{i};{(i % 5) + 1};2026-01-{i:02d};2026-01-{i:02d};"
                      f"entregue;SP;2;10;20")
    linhas += [
        "101;1;2026-02-01;2026-02-02;entregue;SP;2;10;999",   # fórmula
        "102;999;2026-02-01;2026-02-02;entregue;SP;2;10;20",  # órfã
        "103;1;2026-02-01;;entregue;SP;2;10;20",              # condicional
        "104;1;2026-02-10;2026-02-01;entregue;SP;2;10;20",    # comparação (alerta)
        "105;1;2026-02-01;2026-02-02;entregue;SPO;2;10;20",   # formato (alerta)
        "106;1;2026-02-01;2026-02-02;entregue;SP;0;10;0",     # faixa qtd
        "107;1;2026-02-01;2026-02-02;entregue;;2;10;20",      # obrigatória uf
        "1;1;2026-01-01;2026-01-01;entregue;SP;2;10;20",      # duplicada
        "108;1;2026-02-01;2026-02-02;cancelado;SP;2;10;20",   # domínio status
    ]
    (bronze / "vendas.csv").write_text("\n".join(linhas), encoding="utf-8")
    config = {"loja_q": {
        "descricao": "Loja Qualidade", "limite_quarentena_pct": 60,
        "privacidade": {"mascarar": ["nome_cliente", "email"]},
        "tabelas": {
            "clientes": {"arquivos": "clientes.csv", "chave": ["id_cliente"],
                         "colunas": {
                             "id_cliente": {"origem": "id_cliente", "tipo": "inteiro"},
                             "nome_cliente": {"origem": "nome_cliente", "tipo": "texto",
                                              "descricao": "Nome do cliente"},
                             "email": {"origem": "email", "tipo": "email"}}},
            "vendas": {"arquivos": "vendas.csv", "chave": ["id"], "colunas": {
                "id": {"origem": "id", "tipo": "inteiro"},
                "id_cliente": {"origem": "id_cliente", "tipo": "inteiro"},
                "data_venda": {"origem": "data_venda", "tipo": "data",
                               "obrigatoria": True},
                "data_entrega": {"origem": "data_entrega", "tipo": "data"},
                "status": {"origem": "status", "tipo": "texto",
                           "valores": ["entregue", "pendente"]},
                "uf": {"origem": "uf", "tipo": "texto", "obrigatoria": True},
                "qtd": {"origem": "qtd", "tipo": "inteiro"},
                "preco": {"origem": "preco", "tipo": "numero"},
                "total": {"origem": "total", "tipo": "numero"}}}},
        "regras": [
            {"id": "total_confere", "tipo": "formula", "tabela": "vendas",
             "coluna": "total", "expressao": "qtd * preco", "tolerancia": 0.01,
             "mensagem": "O total não bate com quantidade × preço."},
            {"id": "cliente_existe", "tipo": "referencial", "tabela": "vendas",
             "coluna": "id_cliente", "tabela_referencia": "clientes",
             "coluna_referencia": "id_cliente"},
            {"id": "entregue_tem_data", "tipo": "condicional", "tabela": "vendas",
             "quando": {"coluna": "status", "valor": "entregue"},
             "entao": {"coluna": "data_entrega", "obrigatoria": True}},
            {"id": "entrega_depois_da_venda", "tipo": "comparacao", "tabela": "vendas",
             "coluna": "data_entrega", "operador": ">=",
             "coluna_comparacao": "data_venda", "severidade": "alerta"},
            {"id": "uf_duas_letras", "tipo": "formato", "tabela": "vendas",
             "coluna": "uf", "padrao": "[A-Z]{2}", "severidade": "alerta"},
            {"id": "qtd_positiva", "tipo": "faixa", "tabela": "vendas",
             "coluna": "qtd", "minimo": 1},
            {"id": "total_barato_sugerido", "tipo": "faixa", "tabela": "vendas",
             "coluna": "total", "maximo": 10, "status": "sugerida"},
        ],
        "modelo": {"dimensoes": {"dim_clientes": {
                       "tabela": "clientes", "chave": ["id_cliente"],
                       "atributos": ["nome_cliente", "uf"]}},
                   "fatos": {"fato_vendas": {
                       "tabela": "vendas", "grao": ["id"], "data": "data_venda",
                       "dimensoes": ["dim_clientes"], "medidas": ["total"],
                       "degeneradas": ["status", "uf"]}}},
        "relatorios": {"resumo": {"fato": "fato_vendas", "medidas": {
            "faturamento": {"soma": "total", "formato": "moeda"}}}},
    }}
    # dim_clientes não tem uf na tabela clientes: atributo só nome
    config["loja_q"]["modelo"]["dimensoes"]["dim_clientes"]["atributos"] = ["nome_cliente"]
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    return arquivo


def test_planilha_erros_plantados_100pct_e_governanca(tmp_path):
    arquivo = _projeto_planilha(tmp_path)
    resultado = processar("loja_q", raiz_lake=str(tmp_path / "datalake"),
                          arquivo_config=str(arquivo), raiz_projeto=tmp_path)
    assert resultado["publicado"], resultado["validacoes"]
    gold = tmp_path / "datalake" / "3_gold" / "loja_q"
    for nome_arquivo in ("loja_q_relatorio_erros.xlsx",
                         "loja_q_governanca_rastreabilidade.xlsx",
                         "loja_q_devolucao_erros.xlsx",
                         "loja_q_regras_sugeridas.yaml",
                         "loja_q_auditoria.jsonl",
                         "loja_q_relatorio_completo.xlsx"):
        assert (gold / nome_arquivo).exists(), nome_arquivo
    # 9 problemas plantados, todos no detalhe linha a linha
    wb, texto_erros = _textos(gold / "loja_q_relatorio_erros.xlsx")
    detalhe = wb["2. Erros por linha"]
    assert detalhe.max_row - 4 == 9  # título, contexto, vazio, cabeçalho
    for trecho in ("O QUE PRECISA SER CORRIGIDO?", "ficaram fora da análise",
                   "Precisa corrigir", "Vale conferir",
                   "aponta para um cadastro que não existe",
                   "A conta desta linha não fecha", "total_confere",
                   "cliente_existe", "entregue_tem_data"):
        assert trecho in texto_erros, trecho
    assert "Cliente 1 Silva" not in texto_erros
    # sugestão pendente NÃO rejeitou as linhas boas de total=20
    silver = pd.read_parquet(tmp_path / "datalake" / "2_silver" / "loja_q"
                             / "vendas.parquet")
    assert len(silver) == 22  # 20 boas + 2 alertas que continuam
    assert (silver["total"] == 20).sum() == 22
    wb_gov, texto_gov = _textos(gold / "loja_q_governanca_rastreabilidade.xlsx")
    for aba in ("1. Resumo", "2. Linhagem", "3. Catálogo", "4. Perfil das colunas",
                "5. Regras aplicadas", "6. Hipóteses pendentes", "7. Privacidade",
                "8. Histórico", "9. Auditoria"):
        assert aba in wb_gov.sheetnames
    for trecho in ("DE ONDE CADA NÚMERO VEIO?", "nenhuma foi aplicada",
                   "Nome do cliente", "(não declarado)", "total_barato_sugerido",
                   "HIPÓTESE", "hash:"):
        assert trecho in texto_gov, trecho
    sugeridas = (gold / "loja_q_regras_sugeridas.yaml").read_text(encoding="utf-8")
    assert "NADA aqui está aplicado" in sugeridas
    auditoria = [json.loads(l) for l in
                 (gold / "loja_q_auditoria.jsonl").read_text(encoding="utf-8").splitlines()]
    assert auditoria[0]["violacoes_bloqueia"] == 7
    assert auditoria[0]["violacoes_alerta"] == 2
    _, texto_completo = _textos(gold / "loja_q_relatorio_completo.xlsx")
    assert "loja_q_relatorio_erros.xlsx" in texto_completo
    assert "loja_q_governanca_rastreabilidade.xlsx" in texto_completo
    assert "hipótese(s) aguardando confirmação" in texto_completo
    assert resultado["qualidade_resumo"]["linhas_rejeitadas"] >= 6


# ------------------------------------------------------------- esteira fonte
def test_sqlite_erros_plantados_e_governanca(tmp_path):
    db = tmp_path / "loja.db"
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE clientes(id_cliente INTEGER, nome_cliente TEXT, email TEXT);"
        "CREATE TABLE vendas(id_venda INTEGER, id_cliente INTEGER, data_venda TEXT,"
        " status TEXT, uf TEXT, qtd INTEGER, preco REAL, total REAL);")
    for i in range(1, 6):
        con.execute("INSERT INTO clientes VALUES(?,?,?)",
                    (i, f"Cliente {i} Silva", f"c{i}@exemplo.com"))
    vid = 1
    for mes in range(1, 13):
        for _ in range(10):
            con.execute("INSERT INTO vendas VALUES(?,?,?,?,?,?,?,?)",
                        (vid, (vid % 5) + 1, f"2026-{mes:02d}-15", "entregue",
                         "SP", 2, 10.0, 20.0))
            vid += 1
    plantadas = [
        (901, 1, "2026-03-01", "entregue", "SP", 2, 10.0, 999.0),   # fórmula
        (902, 999, "2026-03-01", "entregue", "SP", 2, 10.0, 20.0),  # órfã
        (903, 1, "2026-03-01", "entregue", None, 2, 10.0, 20.0),    # obrigatória
        (904, 1, "2026-03-01", "cancelado", "SP", 2, 10.0, 20.0),   # domínio
        (905, 1, "2026-03-01", "entregue", "SPO", 2, 10.0, 20.0),   # formato alerta
        (1, 1, "2026-01-15", "entregue", "SP", 2, 10.0, 20.0),      # duplicada
    ]
    con.executemany("INSERT INTO vendas VALUES(?,?,?,?,?,?,?,?)", plantadas)
    con.commit()
    con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(db), "descricao": "Loja SQLite",
           "tabelas": {
               "vendas": {"papel": "FATO", "chave": "id_venda",
                          "coluna_data": "data_venda",
                          "obrigatorias": ["id_venda", "uf"]},
               "clientes": {"papel": "DIM", "chave": "id_cliente"}},
           "regras": [
               {"id": "total_confere", "tipo": "formula", "tabela": "vendas",
                "coluna": "total", "expressao": "qtd * preco"},
               {"id": "cliente_existe", "tipo": "referencial", "tabela": "vendas",
                "coluna": "id_cliente", "tabela_referencia": "clientes",
                "coluna_referencia": "id_cliente"},
               {"id": "status_valido", "tipo": "dominio", "tabela": "vendas",
                "coluna": "status", "valores": ["entregue", "pendente"]},
               {"id": "uf_duas_letras", "tipo": "formato", "tabela": "vendas",
                "coluna": "uf", "padrao": "[A-Z]{2}", "severidade": "alerta"},
               {"id": "total_barato", "tipo": "faixa", "tabela": "vendas",
                "coluna": "total", "maximo": 10, "status": "sugerida"},
           ],
           "privacidade": {"mascarar": ["nome_cliente", "email"]}}
    resultado = gerar_relatorio_fonte("loja_sqlite", cfg, tmp_path / "saida")
    resumo = resultado["qualidade_resumo"]
    # 6 plantadas: 5 bloqueia (fórmula, órfã, obrigatória, domínio, duplicada)
    # + 1 alerta (formato); a sugerida não rejeita nada
    assert resumo["bloqueia"] == 5 and resumo["alerta"] == 1
    for chave in ("erros", "governanca", "devolucao", "regras_sugeridas",
                  "auditoria"):
        assert resultado[chave] and resultado[chave].exists(), chave
    wb, texto_erros = _textos(resultado["erros"])
    assert wb["2. Erros por linha"].max_row - 4 == 6
    assert "Cliente 1 Silva" not in texto_erros
    assert "c1@exemplo.com" not in texto_erros
    _, texto_gov = _textos(resultado["governanca"])
    assert "DE ONDE CADA NÚMERO VEIO?" in texto_gov
    assert "total_barato" in texto_gov and "HIPÓTESE" in texto_gov
    _, texto_completo = _textos(resultado["completo"])
    assert "loja_sqlite_relatorio_erros.xlsx" in texto_completo
    # segunda execução: histórico comparável cresce no JSONL
    gerar_relatorio_fonte("loja_sqlite", cfg, tmp_path / "saida")
    linhas = resultado["auditoria"].read_text(encoding="utf-8").strip().splitlines()
    assert len(linhas) == 2
    assert json.loads(linhas[0])["linhas_recebidas"] == 131
