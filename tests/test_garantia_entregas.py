"""Trava transversal de garantia das entregas (frente 7).

Regra do Gustavo: nenhuma entrega pode sair errada em silêncio, em
nenhum projeto — arquivos, SQL ou fontes. Cada trava nova tem aqui o
teste de regressão que prova que ela reprova a publicação/entrega.
"""
import json
import sqlite3

import pandas as pd
import pytest
import yaml

from motor_lake.garantia_entregas import (
    ErroGarantiaEntrega, auditar_catalogo_dax, conferir_contagens,
    conferir_planilha, conferir_promessa_dax_no_html,
    conferir_promessas_no_texto, conferir_texto_entregue)


def _catalogo(medidas):
    oficiais = sum(1 for m in medidas if m["status"] == "oficial")
    return {"projeto": "teste", "medidas": medidas, "oficiais": oficiais,
            "sugestoes": len(medidas) - oficiais}


def _medida(nome, dax, status="oficial", formato="Número"):
    return {"nome": nome, "dax": dax, "status": status,
            "formato": formato, "responde": "pergunta de negócio",
            "familia": "Totais", "dependencias": "", "exemplo": "",
            "armadilha": ""}


MODELO = {"fato_vendas": ["pedido", "data", "valor", "nota"],
          "dim_calendario": ["data", "ano", "mes"]}


def test_dax_oficial_referenciando_coluna_inexistente_reprova():
    cat = _catalogo([_medida("Total X", "Total X = SUM('fato_vendas'[sumiu])")])
    problemas = auditar_catalogo_dax(cat, MODELO,
                                     relacoes=[("fato_vendas",
                                                "dim_calendario")])
    assert any("inexistente" in p for p in problemas)


def test_dax_somando_medida_declarada_media_reprova():
    cat = _catalogo([_medida("Total Nota",
                             "Total Nota = SUM('fato_vendas'[nota])")])
    problemas = auditar_catalogo_dax(
        cat, MODELO, relacoes=[("fato_vendas", "dim_calendario")],
        agregacoes_declaradas={("fato_vendas", "nota"): "media"})
    assert any("declarada 'media'" in p for p in problemas)


def test_dax_auxiliar_menor_maior_de_coluna_somavel_nao_reprova():
    cat = _catalogo([
        _medida("Total Valor", "Total Valor = SUM('fato_vendas'[valor])",
                formato="Moeda (R$)"),
        _medida("Menor Valor", "Menor Valor = MIN('fato_vendas'[valor])",
                formato="Moeda (R$)"),
    ])
    problemas = auditar_catalogo_dax(
        cat, MODELO, relacoes=[("fato_vendas", "dim_calendario")],
        agregacoes_declaradas={("fato_vendas", "valor"): "soma"})
    assert problemas == []


def test_dax_time_intelligence_sem_calendario_ligado_reprova():
    cat = _catalogo([
        _medida("Total Valor", "Total Valor = SUM('fato_vendas'[valor])"),
        _medida("Total Valor MTD",
                "Total Valor MTD = CALCULATE([Total Valor], "
                "DATESMTD('dim_calendario'[data]))"),
    ])
    sem_relacao = auditar_catalogo_dax(cat, MODELO, relacoes=[])
    assert any("time intelligence" in p for p in sem_relacao)
    com_relacao = auditar_catalogo_dax(
        cat, MODELO, relacoes=[("fato_vendas", "dim_calendario")])
    assert com_relacao == []


def test_dax_sem_formato_ou_sem_rotulo_reprova():
    cat = _catalogo([_medida("Total Valor",
                             "Total Valor = SUM('fato_vendas'[valor])",
                             formato="")])
    assert any("sem formato" in p
               for p in auditar_catalogo_dax(cat, MODELO))
    cat = _catalogo([_medida("Total Valor",
                             "Total Valor = SUM('fato_vendas'[valor])",
                             status="talvez")])
    assert any("sem rótulo" in p
               for p in auditar_catalogo_dax(cat, MODELO))


def test_dax_userelationship_sem_relacionamento_reprova():
    cat = _catalogo([_medida(
        "Total Entrega",
        "Total Entrega = CALCULATE(SUM('fato_vendas'[valor]), "
        "USERELATIONSHIP('fato_vendas'[data], 'dim_calendario'[data]))")])
    problemas = auditar_catalogo_dax(cat, MODELO, relacoes_colunas=[])
    assert any("USERELATIONSHIP" in p for p in problemas)


def test_promessa_de_arquivo_quebrada_reprova(tmp_path):
    texto = "Veja `projeto_dicionario_dax.md` e `projeto_medidas.dax`."
    problemas = conferir_promessas_no_texto(texto, tmp_path, "guia")
    assert len(problemas) == 2
    (tmp_path / "projeto_dicionario_dax.md").write_text("x", encoding="utf-8")
    (tmp_path / "projeto_medidas.dax").write_text("x", encoding="utf-8")
    assert conferir_promessas_no_texto(texto, tmp_path, "guia") == []
    html = "arquivos <b>${esc(D.projeto)}_dicionario_dax.md</b> na mesma pasta"
    assert conferir_promessa_dax_no_html(html, tmp_path, "outro", "HTML")


def test_planilha_aba_vazia_e_grafico_sem_rotulo_reprovam(tmp_path):
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference

    livro = Workbook()
    ws = livro.active
    ws.title = "Dados"
    ws["A1"] = "categoria"
    ws["B1"] = "valor"
    ws["A2"] = "A"
    ws["B2"] = 10
    livro.create_sheet("Vazia")
    grafico = BarChart()
    grafico.add_data(Reference(ws, min_col=2, min_row=1, max_row=2))
    ws.add_chart(grafico, "D1")
    caminho = tmp_path / "teste.xlsx"
    livro.save(caminho)
    problemas = conferir_planilha(caminho, "dashboard")
    assert any("está vazia" in p for p in problemas)
    assert any("sem título" in p for p in problemas)
    assert any("sem rótulo" in p for p in problemas)


def test_texto_com_vazamento_e_contagem_divergente_reprovam(tmp_path):
    caminho = tmp_path / "painel.json"
    caminho.write_text('{"valor": undefined}', encoding="utf-8")
    assert conferir_texto_entregue(caminho, "painel web")
    assert conferir_contagens("governança", {"recebidas": 10},
                              {"recebidas": 9})
    assert conferir_contagens("governança", {"recebidas": 10},
                              {"recebidas": 10}) == []


def _projeto_arquivos(tmp_path, agregacao_nota="soma"):
    bronze = tmp_path / "datalake" / "1_bronze" / "loja_teste"
    bronze.mkdir(parents=True)
    linhas = ["pedido;data;cliente;valor;nota"]
    for i in range(1, 25):
        linhas.append(f"{i};2026-{(i - 1) % 12 + 1:02d}-10;"
                      f"Cliente {i % 5};{100 * i};{3 + i % 3}")
    (bronze / "vendas.csv").write_text("\n".join(linhas), encoding="utf-8")
    config = {"loja_teste": {
        "descricao": "Loja Teste",
        "tabelas": {"vendas": {"arquivos": "vendas.csv", "chave": ["pedido"],
                               "colunas": {
                                   "pedido": {"origem": "pedido",
                                              "tipo": "inteiro"},
                                   "data": {"origem": "data", "tipo": "data",
                                            "obrigatoria": True},
                                   "cliente": {"origem": "cliente",
                                               "tipo": "texto"},
                                   "valor": {"origem": "valor",
                                             "tipo": "numero",
                                             "obrigatoria": True},
                                   "nota": {"origem": "nota",
                                            "tipo": "numero"}}}},
        "modelo": {"dimensoes": {"dim_clientes": {
                       "tabela": "vendas", "chave": "cliente",
                       "atributos": ["cliente"]}},
                   "fatos": {"fato_vendas": {
                       "tabela": "vendas", "grao": ["pedido"], "data": "data",
                       "dimensoes": ["dim_clientes"],
                       "medidas": {"valor": "soma",
                                   "nota": agregacao_nota}}}},
        "relatorios": {"resumo": {
            "fato": "fato_vendas", "agrupar_por": ["dim_clientes.cliente"],
            "medidas": {"faturamento": {"soma": "valor",
                                        "formato": "moeda"}}}}}}
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump(config, allow_unicode=True),
                       encoding="utf-8")
    return arquivo


def test_esteira_arquivos_publica_com_manifesto_de_garantia(tmp_path):
    from motor_lake.motor import processar

    arquivo = _projeto_arquivos(tmp_path)
    resultado = processar("loja_teste",
                          raiz_lake=str(tmp_path / "datalake"),
                          arquivo_config=str(arquivo), raiz_projeto=tmp_path)
    assert resultado["publicado"]
    assert resultado["garantia_entregas"] == "aprovada"
    gold = tmp_path / "datalake" / "3_gold" / "loja_teste"
    manifesto = json.loads((gold / "_garantia_entregas.json").read_text(
        encoding="utf-8"))
    for entrega in ("relatorio_completo", "dicionario_dax", "governanca",
                    "erros", "guia_power_bi", "painel_web",
                    "star_schema_html", "dashboard"):
        assert entrega in manifesto["entregas"], entrega
        assert manifesto["entregas"][entrega]["lacuna_declarada"]
    guia = (gold / "loja_teste_guia_power_bi.md").read_text(encoding="utf-8")
    assert "Garantia das entregas e lacunas declaradas" in guia


def test_esteira_arquivos_medida_media_publica_sem_somar_no_dax(tmp_path):
    """Medida declarada média: publica, e o DAX oficial não a soma.

    Antes da correção de geração (PR #47) este mesmo projeto reprovava
    na trava nomeando `Total Nota usa SUM ..., declarada 'media'` e
    nada publicava. Com a geração respeitando a declaração, a trava
    aprova — e este teste confere o artefato entregue.
    """
    from motor_lake.motor import processar

    arquivo = _projeto_arquivos(tmp_path, agregacao_nota="media")
    resultado = processar("loja_teste",
                          raiz_lake=str(tmp_path / "datalake"),
                          arquivo_config=str(arquivo), raiz_projeto=tmp_path)
    assert resultado["publicado"]
    assert resultado["garantia_entregas"] == "aprovada"
    gold = tmp_path / "datalake" / "3_gold" / "loja_teste"
    dax = (gold / "loja_teste_medidas.dax").read_text(encoding="utf-8")
    assert "SUM('fato_vendas'[nota])" not in dax
    assert "SUM(fato_vendas[nota])" not in dax


def test_esteira_fontes_entrega_com_manifesto(tmp_path):
    from motor.relatorio_fonte import gerar_relatorio_fonte

    db = tmp_path / "loja.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE vendas(id INTEGER, data_venda TEXT, "
                "valor REAL)")
    con.executemany("INSERT INTO vendas VALUES(?,?,?)", [
        (i, f"2026-{(i - 1) % 12 + 1:02d}-10", 10.0 * i)
        for i in range(1, 13)])
    con.commit()
    con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(db),
           "tabelas": {"vendas": {"papel": "FATO",
                                  "coluna_data": "data_venda"}}}
    saida = tmp_path / "saida"
    resultado = gerar_relatorio_fonte("loja_fonte", cfg, saida)
    assert resultado["aviso_qualidade"] is None
    manifesto = json.loads((saida / "_garantia_entregas.json").read_text(
        encoding="utf-8"))
    assert "fontes" in manifesto["esteira"]
    assert "não publica modelo Gold" in (
        manifesto["entregas"]["star_schema_html"]["lacuna_declarada"])


def test_painel_relatorio_declarado_sem_dados_reprova(tmp_path):
    from motor_lake.painel import gerar_painel

    projeto = {"descricao": "Loja", "relatorios": {
        "sumiu": {"titulo": "Sumiu", "medidas": {
            "receita": {"soma": "valor"}}}}}
    with pytest.raises(ErroGarantiaEntrega, match="sumiu"):
        gerar_painel("loja", projeto, tmp_path)


def test_garantia_sql_reprova_sem_dax_prometido(tmp_path):
    """Esteira SQL: HTML promete DAX na mesma pasta; sem os arquivos, a
    trava reprova antes da troca atômica (defeito grave da auditoria)."""
    from rodar_sql import _garantia_entregas_sql

    report = tmp_path / "relatorios"
    report.mkdir()
    completo = report / "banco_relatorio_executivo_analitico.xlsx"
    pd.DataFrame({"a": [1]}).to_excel(completo, index=False)
    governanca_xlsx = report / "banco_governanca_rastreabilidade.xlsx"
    pd.DataFrame({"a": [1]}).to_excel(governanca_xlsx, index=False)
    governanca_json = report / "banco_governanca.json"
    governanca_json.write_text("{}", encoding="utf-8")
    (report / "banco_star_schema.html").write_text(
        "<html>arquivos <b>${esc(D.projeto)}_dicionario_dax.md</b> e "
        "<b>${esc(D.projeto)}_medidas.dax</b>, na mesma pasta</html>",
        encoding="utf-8")
    dic = report / "dicionario_dados.html"
    dic.write_text("<html>dic</html>", encoding="utf-8")
    gold_info = {
        "modelo_analitico": "estrela",
        "tabelas": {
            "fato_vendas": {"tipo": "FATO",
                            "colunas": ["pedido", "sk_tempo", "valor"],
                            "chave_negocio": ["pedido"],
                            "coluna_data": "data"},
            "dim_calendario": {"tipo": "CALENDARIO",
                               "colunas": ["sk_tempo", "data", "ano"]}},
        "relacionamentos": [{"fato": "fato_vendas",
                             "coluna_fato": "sk_tempo",
                             "dim": "dim_calendario",
                             "coluna_dim": "sk_tempo"}]}
    problemas = _garantia_entregas_sql(
        "banco", gold_info, report, {"completo": completo},
        {"xlsx": governanca_xlsx, "json": governanca_json},
        {"html": dic}, {"aprovado": True})
    assert any("_dicionario_dax.md" in p for p in problemas)
    assert any("_medidas.dax" in p for p in problemas)
    # com os arquivos DAX entregues, a mesma conferência aprova
    (report / "banco_dicionario_dax.md").write_text("# DAX",
                                                    encoding="utf-8")
    (report / "banco_medidas.dax").write_text("// DAX", encoding="utf-8")
    problemas = _garantia_entregas_sql(
        "banco", gold_info, report, {"completo": completo},
        {"xlsx": governanca_xlsx, "json": governanca_json},
        {"html": dic}, {"aprovado": True})
    assert problemas == []
    assert (report / "_garantia_entregas.json").is_file()
