"""Ano/código/ID nunca ganham separador de milhar (2003, não 2.003)."""
import pandas as pd

from motor_lake.design import eh_identificador, tipo_sem_milhar
from motor_lake.relatorio_completo import Livro


def test_identificador_reconhecido_e_quantidade_nao():
    for nome in ("Ano", "ano", "ano_temporada", "codigo_cliente", "cliente_id",
                 "sk_time", "Código", "id"):
        assert eh_identificador(nome), nome
        assert tipo_sem_milhar(nome, "decimal") == "ano"
        assert tipo_sem_milhar(nome, "inteiro") == "ano"
    for nome in ("Gols total", "partidas", "faturamento", "quantidade"):
        assert not eh_identificador(nome), nome
        assert tipo_sem_milhar(nome, "inteiro") == "inteiro"


def test_tabela_excel_ano_sem_formato_de_milhar(tmp_path):
    caminho = tmp_path / "rel.xlsx"
    lv = Livro(caminho)
    ws = lv.aba("4. Tendências", "TENDÊNCIAS", "contexto", 3)
    df = pd.DataFrame({"Ano": [2003, 2025], "Gols total": [1592, 1592]})
    lv.tabela(ws, 3, df)  # sem tipos declarados: o caso do defeito
    lv.salvar()
    from openpyxl import load_workbook
    ws2 = load_workbook(caminho)["4. Tendências"]
    # ano: inteiro puro, sem milhar; quantidade mantém separador
    assert ws2.cell(row=5, column=1).number_format == "0"
    assert "#,##0" in ws2.cell(row=5, column=2).number_format


def test_confronto_direto_sem_cabecalho_ambiguo():
    """Nada de 'primeiro/segundo': esquerda/direita do ×, com a entidade nomeada."""
    from motor_lake.analise_descritiva import resultados
    df = pd.DataFrame({
        "mandante": ["A", "B", "A", "B", "A", "C"],
        "visitante": ["B", "A", "C", "C", "B", "A"],
        "gols_mandante": [2, 0, 1, 3, 0, 1],
        "gols_visitante": [1, 0, 1, 1, 2, 0],
        "data": pd.date_range("2025-01-01", periods=6, freq="7D")})
    ctx = {"projeto": {"analise": {"resultado": {
        "tabela": "partidas", "entidade_a": "mandante",
        "entidade_b": "visitante", "valor_a": "gols_mandante",
        "valor_b": "gols_visitante", "data": "data",
        "rotulo_entidade": "Time", "rotulo_valor": "Gols"}}},
        "silver": {"partidas": df}}
    colunas = list(resultados(ctx)["confronto_direto"].columns)
    assert not any("primeiro" in c or "segundo" in c for c in colunas), colunas
    assert "Vitórias do time da esquerda" in colunas
    assert "Vitórias do time da direita" in colunas
    assert "Gols do time da esquerda" in colunas


def test_descoberta_sem_vocabulario_de_outro_dominio_nem_sem_exposicao():
    """Clube com 1 temporada não vira 'item sem demanda': pouca exposição."""
    from motor_lake.analise_descritiva import analisar
    linhas = []
    for time, temporadas, gols in [("Grande", 23, 30), ("Medio", 20, 20),
                                   ("Outro", 18, 18), ("Pequeno", 15, 15),
                                   ("America-RN", 1, 2)]:
        for t in range(temporadas):
            linhas.append({"mandante": time, "temporada": 2003 + t,
                           "gols_casa": gols})
    silver = pd.DataFrame(linhas)
    por_mandante = silver.groupby("mandante", as_index=False)["gols_casa"].sum()
    ctx = {"projeto": {"analise": {"destaques": ["mandante"]},
                       "tabelas": {}, "modelo": {"dimensoes": {}, "fatos": {}},
                       "relatorios": {"por_mandante": {
                           "titulo": "Mandantes", "agrupar_por": ["mandante"],
                           "principal": "gols_casa",
                           "medidas": {"gols_casa": {"soma": "gols_casa",
                                                     "formato": "inteiro"}}}}},
           "silver": {"partidas": silver}, "dims": {}, "fatos": {},
           "calendario": pd.DataFrame(),
           "resultado": {"tabelas": {"partidas": {
               "linhas_bronze": len(silver), "linhas_silver": len(silver),
               "duplicadas": 0, "quarentena": 0}}, "validacoes": [("a", 1, True)]},
           "qualidade": [{"preenchido_pct": 100.0}],
           "relatorios": {"por_mandante": (por_mandante, {"gols_casa": "inteiro"})}}
    analise = analisar(ctx)
    texto = " ".join(d["titulo"] + d["fato"] + d["hipotese"] + d["recomendacao"]
                     for d in analise["descobertas"]).lower()
    for proibido in ("item novo", "descontinuar", "sem demanda", "pouco visível",
                     "quase não aparece"):
        assert proibido not in texto
    assert not any("America-RN" in d["titulo"] for d in analise["descobertas"])
    nc = analise["nao_comparaveis"]
    assert any(d["categoria"] == "America-RN" and "não comparável" in d["fato"]
               and "1 período" in d["fato"] for d in nc), nc
