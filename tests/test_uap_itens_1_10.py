"""Regressões da camada aditiva UAP, itens 1 a 10."""
import pytest

from motor_lake import uap


def test_item1_ids_unicos_e_tipo_invalido_reprova():
    ids = {uap.gerar_id("projeto", "Vendas 2026") for _ in range(50)}
    assert len(ids) == 50
    assert all(i.startswith("PRJ-VENDAS-2026-") for i in ids)
    with pytest.raises(ValueError):
        uap.gerar_id("inventado")


def test_item2_orquestrador_classifica_e_declara_pendencia():
    plano = uap.interpretar_demanda(
        "Consolide minhas planilhas de vendas de 2026 para Power BI")
    assert plano["natureza"] in ("power_bi", "consolidacao")
    assert plano["motores"]
    vago = uap.interpretar_demanda("Analise isso aí")
    assert vago["pendencias"] and vago["precisa_aprovacao"]
    replanejado = uap.replanejar(plano, "fonte indisponível")
    assert replanejado["risco"] == "alto" and replanejado["replanejado"]


def test_itens_3_4_5_6_regras_banco_confiabilidade_observabilidade(tmp_path):
    con = uap.abrir_banco(tmp_path / "uap.sqlite3")
    ctx = uap.novo_contexto("vendas", "faturamento")
    uap.registrar_contexto(con, ctx, demanda="faturamento 2026")
    regra = uap.registrar_regra(
        con, nome="faturamento", descricao="soma líquida",
        criterio="pedidos entregues", dono="Gustavo")
    assert regra["status"] == "pendente_homologacao"
    uap.homologar_regra(con, regra["rule_id"], 1, "Gustavo")
    uap.registrar_uso_regra(con, regra["rule_id"], 1, ctx)
    assert uap.impacto_regra(con, regra["rule_id"])["analises_afetadas"]
    with uap.etapa_observada(con, ctx, "extracao", linhas=100) as etapa:
        etapa["linhas"] = 100
    resumo = uap.resumo_observabilidade(con, ctx["run_id"])
    assert resumo["etapas"][0]["linhas"] == 100 and resumo["erros"] == 0
    bloqueado = uap.avaliar_confiabilidade(
        [{"nome": "reconciliação", "critico": True, "aprovado": False}])
    assert bloqueado["status"] == "BLOCKED" and not bloqueado["liberado"]
    ok = uap.avaliar_confiabilidade(
        [{"nome": "reconciliação", "critico": True, "aprovado": True}])
    assert ok["status"] == "VALIDATED" and ok["liberado"]
    uap.fechar_execucao(con, ctx, ok)
    historico = uap.consultar_historico(con)
    assert historico["execucoes"][0]["confiabilidade"] == "VALIDATED"


def test_item7_casos_referencia():
    resultado = uap.executar_casos_referencia()
    assert resultado["todos_aprovados"] and resultado["total"] >= 5


def test_item8_exportacoes_modelo(tmp_path):
    modelo = {"nome": "Vendas", "tabelas": [
        {"nome": "fato_vendas",
         "colunas": [{"nome": "valor", "tipo": "double"}],
         "medidas": [{"nome": "Receita", "dax": "SUM(fato_vendas[valor])"}]}],
        "relacionamentos": []}
    saida = uap.exportar_modelo(modelo, tmp_path)
    assert "measure 'Receita'" in (tmp_path / "modelo.tmdl").read_text()
    assert "<svg" in (tmp_path / "modelo.svg").read_text()
    assert saida["png"]["gerado"] in (True, False)  # ausência declarada


def test_item9_interface_legenda_dentro_do_cartao(tmp_path):
    destino = uap.gerar_interface(
        {"projetos": [{"project_id": "PRJ-X", "nome": "vendas",
                       "status": "ativo", "criado_em": "2026-12-21"}],
         "execucoes": [{"run_id": "RUN-X", "project_id": "PRJ-X",
                        "confiabilidade": "VALIDATED",
                        "iniciado_em": "2026-12-21", "terminado_em": None}],
         "regras": [], "entregaveis": [], "aprovacoes": []},
        tmp_path / "index.html")
    pagina = destino.read_text(encoding="utf-8")
    assert "Legenda — o que cada cor e forma significa" in pagina
    assert pagina.index("Legenda") < pagina.index('class="linha"')
    assert "Biblioteca:" in pagina and "Gestão dos projetos" in pagina


def test_item10_motores_opcionais_declarados(tmp_path):
    disponibilidade = uap.disponibilidade_motores()
    assert set(disponibilidade) == {"duckdb", "polars", "pandera"}
    if disponibilidade["polars"]:
        csv = tmp_path / "dados.csv"
        csv.write_text("valor\n1\n2\n", encoding="utf-8")
        assert uap.ler_com_polars(csv).height == 2
    if disponibilidade["pandera"]:
        import pandas as pd
        assert uap.validar_contrato_pandera(
            pd.DataFrame({"valor": [1]}), ["valor"])["aprovado"]
        assert not uap.validar_contrato_pandera(
            pd.DataFrame({"valor": [None]}), ["valor"])["aprovado"]
