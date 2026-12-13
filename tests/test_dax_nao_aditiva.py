"""DAX oficial nunca soma medida não-aditiva (frente DAX, 2026-12-13).

Antes, toda medida declarada ganhava "Total X = SUM(...)" oficial,
ignorando a agregação declarada: média, distintos, único, mínimo,
máximo, nota, preço, taxa e estoque somavam no Power BI — número
bonito e errado. Agora cada agregação gera a oficial correta
(AVERAGE/MIN/MAX/último valor/ponderada) ou sugestão rotulada, e
validar_catalogo é trava de produção.
"""

import pandas as pd
import pytest

from motor_lake.dicionario_dax import (
    escrever_dicionario, montar_catalogo, montar_catalogo_sql,
    renderizar_dax, validar_catalogo,
)


def _catalogo(medidas, colunas=None, pesos=None, com_data=True):
    dados = {"pedido_id": [1, 2],
             "valor": [10.0, 20.0], "nota": [5.0, 4.0], "cupons": [2, 1],
             "frete": [10.0, 12.0], "preco": [100.0, 200.0],
             "taxa": [0.1, 0.2], "estoque": [50, 40], "saldo": [900, 850],
             "menor_preco": [90.0, 180.0], "maior_preco": [110.0, 220.0],
             "preco_total": [100.0, 400.0], "quantidade": [1, 3],
             "conversao": [0.5, 0.25]}
    if com_data:
        dados["data"] = pd.to_datetime(["2026-01-01", "2026-01-02"])
    if colunas:
        dados.update(colunas)
    fato_cfg = {"grao": ["pedido_id"], "medidas": medidas}
    if com_data:
        fato_cfg["data"] = "data"
    if pesos:
        fato_cfg["pesos"] = pesos
    projeto = {"modelo": {"fatos": {"fato_pedidos": fato_cfg}}}
    fatos = {"fato_pedidos": pd.DataFrame(dados)}
    calendario = pd.DataFrame(
        {"data": pd.date_range("2026-01-01", periods=60)})
    return montar_catalogo("demo", projeto, {}, fatos, calendario)


def _oficiais(cat):
    return [m for m in cat["medidas"] if m["status"] == "oficial"]


def _sem_soma_oficial(cat, coluna):
    assert not any(f"SUM('fato_pedidos'[{coluna}])" in m["dax"]
                   for m in _oficiais(cat)), coluna
    assert f"SUM('fato_pedidos'[{coluna}])" not in renderizar_dax(cat) \
        or coluna in ("estoque", "saldo")  # último valor filtra na data


@pytest.mark.parametrize("coluna,agg,esperado", [
    ("nota", "media", "AVERAGE('fato_pedidos'[nota])"),
    ("frete", "unico", "AVERAGE('fato_pedidos'[frete])"),
    ("menor_preco", "minimo", "MIN('fato_pedidos'[menor_preco])"),
    ("maior_preco", "maximo", "MAX('fato_pedidos'[maior_preco])"),
    # nome denuncia mesmo com soma declarada
    ("nota", "soma", "AVERAGE('fato_pedidos'[nota])"),
    ("preco", "soma", "AVERAGE('fato_pedidos'[preco])"),
    ("taxa", "soma", "AVERAGE('fato_pedidos'[taxa])"),
])
def test_nao_aditiva_gera_oficial_correta_sem_soma(coluna, agg, esperado):
    cat = _catalogo({coluna: agg})
    _sem_soma_oficial(cat, coluna)
    assert any(esperado in m["dax"] for m in _oficiais(cat))
    assert validar_catalogo(cat, cat["modelo"]) == []


@pytest.mark.parametrize("coluna,agg", [
    ("cupons", "distintos"), ("conversao", "percentual"),
])
def test_distintos_e_percentual_sem_peso_viram_sugestao(coluna, agg):
    cat = _catalogo({coluna: agg})
    _sem_soma_oficial(cat, coluna)
    assert not any(f"AVERAGE('fato_pedidos'[{coluna}])" in m["dax"]
                   for m in _oficiais(cat))
    sugestoes = [m for m in cat["medidas"] if m["status"] == "sugestao"
                 and coluna in m["dax"]]
    assert sugestoes and "SUGESTÃO" in sugestoes[0]["dax"]


def test_preco_total_declarado_soma_continua_aditivo():
    cat = _catalogo({"preco_total": "soma"})
    assert any("Total Preco total (Pedidos) = SUM('fato_pedidos'[preco_total])"
               == m["dax"] for m in _oficiais(cat))


@pytest.mark.parametrize("coluna,agg", [
    ("estoque", "semiaditiva"), ("estoque", "soma"), ("saldo", "soma"),
])
def test_semiaditiva_ultimo_valor_no_tempo(coluna, agg):
    cat = _catalogo({coluna: agg})
    ultimo = [m for m in _oficiais(cat) if "último valor" in m["nome"]]
    assert ultimo and "MAX('fato_pedidos'[data])" in ultimo[0]["dax"]
    assert not any(m["nome"].startswith("Total") for m in _oficiais(cat))


def test_semiaditiva_sem_data_bloqueia_soma_com_sugestao():
    cat = _catalogo({"estoque": "semiaditiva"}, com_data=False)
    _sem_soma_oficial(cat, "estoque")
    assert any(m["status"] == "sugestao" and "semi-aditiva" in m["dax"]
               for m in cat["medidas"])


def test_media_ponderada_com_peso_declarado_e_simples_sem_peso():
    com_peso = _catalogo({"nota": "media"}, pesos={"nota": "quantidade"})
    ponderada = [m for m in _oficiais(com_peso)
                 if m["nome"].startswith("Média ponderada Nota")]
    assert ponderada and "SUMX('fato_pedidos'" in ponderada[0]["dax"]
    assert "SUM('fato_pedidos'[quantidade])" in ponderada[0]["dax"]

    sem_peso = _catalogo({"nota": "media"})
    simples = [m for m in _oficiais(sem_peso)
               if m["nome"] == "Média Nota (Pedidos)"]
    assert simples and "simples" in simples[0]["responde"].lower()
    assert "pesos" in simples[0]["armadilha"]


def test_percentual_com_peso_gera_ponderada_oficial():
    cat = _catalogo({"conversao": "percentual"},
                    pesos={"conversao": "quantidade"})
    assert any(m["nome"].startswith("Média ponderada Conversao")
               for m in _oficiais(cat))
    _sem_soma_oficial(cat, "conversao")


def test_validar_catalogo_reprova_soma_nao_aditiva_e_referencia():
    modelo = {"fato_pedidos": ["pedido_id", "nota", "valor"]}
    soma_nota = {"projeto": "x", "medidas": [
        {"nome": "Total Nota", "familia": "Base", "status": "oficial",
         "tabela": "fato_pedidos",
         "dax": "Total Nota = SUM('fato_pedidos'[nota])"}]}
    problemas = validar_catalogo(soma_nota, modelo)
    assert any("não-aditiva" in p for p in problemas)

    referencia = {"projeto": "x", "medidas": [
        {"nome": "Total Fantasma", "familia": "Base", "status": "oficial",
         "tabela": "fato_pedidos",
         "dax": "Total Fantasma = SUM('fato_pedidos'[fantasma])"}]}
    assert any("referência inexistente" in p
               for p in validar_catalogo(referencia, modelo))


def test_escrever_dicionario_e_trava_de_producao(tmp_path):
    invalido = {"projeto": "x", "oficiais": 1, "sugestoes": 0,
                "modelo": {"fato_pedidos": ["nota"]},
                "medidas": [
                    {"nome": "Total Nota", "familia": "Base",
                     "status": "oficial", "tabela": "fato_pedidos",
                     "responde": "x", "formato": "Número",
                     "dependencias": "x", "exemplo": "x", "armadilha": "x",
                     "persona": "Diretoria",
                     "dax": "Total Nota = SUM('fato_pedidos'[nota])"}]}
    with pytest.raises(ValueError, match="não-aditiva"):
        escrever_dicionario(invalido, tmp_path, "x")
    assert list(tmp_path.iterdir()) == []  # nada foi escrito


def test_time_intelligence_so_fato_ligado_ao_calendario_sql():
    # formato publicado da esteira SQL: ligação ao calendário é por
    # sk_tempo; fato sem sk_tempo não ganha time intelligence oficial
    gold = {"tabelas": {
                "dim_calendario": {"tipo": "CALENDARIO",
                                   "colunas": ["sk_tempo", "data", "ano", "mes"]},
                "fato_vendas": {"tipo": "FATO", "coluna_data": "data",
                                "chave_negocio": ["pedido_id"],
                                "colunas": ["pedido_id", "sk_tempo", "data", "valor"]},
                "fato_estoque": {"tipo": "FATO", "coluna_data": "data",
                                 "chave_negocio": ["produto_id"],
                                 "colunas": ["produto_id", "data", "estoque"]}},
            "relacionamentos": [
                {"fato": "fato_vendas", "dim": "dim_calendario",
                 "coluna_fato": "sk_tempo", "coluna_dim": "sk_tempo"}]}
    cat = montar_catalogo_sql("loja", gold)
    mtd_vendas = [m for m in _oficiais(cat)
                  if m["tabela"] == "fato_vendas" and "(MTD)" in m["nome"]]
    mtd_estoque = [m for m in _oficiais(cat)
                   if m["tabela"] == "fato_estoque" and "(MTD)" in m["nome"]]
    assert mtd_vendas and not mtd_estoque
    assert any(m["status"] == "sugestao" and m["tabela"] == "fato_estoque"
               and "sem ligação" in m["dax"] for m in cat["medidas"])
    # estoque da esteira SQL também não soma: último valor oficial
    assert any("último valor" in m["nome"] for m in _oficiais(cat))
    assert validar_catalogo(cat, cat["modelo"]) == []


def test_basicas_do_html_sao_as_do_catalogo(tmp_path):
    from motor_lake.star_schema_html import escrever_star_schema_html

    projeto = {"modelo": {"fatos": {"fato_pedidos": {
        "grao": ["pedido_id"], "data": "data",
        "medidas": {"valor": "soma", "nota": "media",
                    "preco_total": "soma", "estoque": "semiaditiva"}}}}}
    fatos = {"fato_pedidos": pd.DataFrame({
        "pedido_id": [1, 2],
        "data": pd.to_datetime(["2026-01-01", "2026-01-02"]),
        "valor": [10.0, 20.0], "nota": [5.0, 4.0],
        "preco_total": [100.0, 400.0], "estoque": [50, 40]})}
    calendario = pd.DataFrame(
        {"data": pd.date_range("2026-01-01", periods=60)})
    contexto = {"nome": "demo", "projeto": projeto, "dims": {},
                "fatos": fatos, "calendario": calendario, "silver": {}}
    caminho = escrever_star_schema_html(contexto, tmp_path / "star.html")
    html = caminho.read_text(encoding="utf-8")
    assert "Média Nota (Pedidos) = AVERAGE('fato_pedidos'[nota])" in html
    assert "Total Preco total (Pedidos) = SUM('fato_pedidos'[preco_total])" in html
    assert "Total Nota" not in html
    assert "eMedia" not in html  # heurística JS divergente removida


def test_config_semiaditiva_e_pesos_validados():
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "tabelas": {"estoque": {"arquivos": "e.csv", "chave": "id",
                                "colunas": {
                                    "id": {"tipo": "inteiro"},
                                    "data": {"tipo": "data"},
                                    "estoque": {"tipo": "numero"},
                                    "nota": {"tipo": "numero"},
                                    "quantidade": {"tipo": "numero"}}}},
        "modelo": {"dimensoes": {}, "fatos": {"fato_estoque": {
            "tabela": "estoque", "grao": ["id"], "data": "data",
            "dimensoes": [],
            "medidas": {"estoque": "semiaditiva", "nota": "media"},
            "pesos": {"nota": "quantidade"}}}}}
    assert validar_projetos({"loja": projeto}) == []

    projeto["modelo"]["fatos"]["fato_estoque"]["pesos"] = {"nota": "fantasma"}
    problemas = validar_projetos({"loja": projeto})
    assert any("pesos.nota" in p and "fantasma" in p for p in problemas)
