"""Regressões das provas visuais das frentes B (painel) e C (Excel).

Frente B fotografou estado anterior; cada defeito foi conferido no
código atual: corrigido agora ou já corrigido com trava para não
voltar em silêncio. Frente C: motor Excel é XlsxWriter (não openpyxl
para gráfico); os defeitos viram trava na garantia que lê o arquivo
entregue, e o slicer fica ausência declarada nomeada.
"""
from pathlib import Path

from motor_lake.contrato_entregas import AUSENCIAS_EXCEL_DECLARADAS
from motor_lake.garantia_entregas import conferir_planilha
from motor_lake.visualizacao_web import (
    BIBLIOTECAS, conferir_visualizacao, remover_scripts_inativos)

RAIZ = Path(__file__).resolve().parent.parent
HTML = (RAIZ / "motor_lake" / "templates" / "painel.html").read_text(
    encoding="utf-8")


# --- frente B -------------------------------------------------------

def test_tooltip_linha_nao_mostra_object_object():
    # dataset+encode: p.value é a linha; o número é p.value[seriesName]
    assert "p.value[p.seriesName]" in HTML
    assert "formatar(bruto, formato)" in HTML


def test_tabela_celular_sem_clip_375():
    assert "overflow-wrap: anywhere" in HTML
    assert "td.numero, th.numero { white-space: nowrap" in HTML
    assert "@media (max-width: 600px)" in HTML


def test_vendor_inativo_nao_carrega_arquivo_ausente():
    decisao = {"bibliotecas": {
        nome: {"ativa": nome in ("echarts", "observable_plot"),
               "motivo_ausencia": "fora neste projeto"}
        for nome in BIBLIOTECAS}}
    saida = remover_scripts_inativos(HTML, decisao)
    assert "d3-sankey" not in saida.split("</head>")[0].split("<style>")[0] \
        or 'data-biblioteca="d3" src="vendor/d3-sankey' not in saida
    manifesto = {"visualizacao_web": {**decisao,
                                      "total_bibliotecas": len(BIBLIOTECAS),
                                      "recursos": {}}}
    problemas = conferir_visualizacao(manifesto, HTML)
    assert any("inativa" in p for p in problemas), problemas


def test_baixar_png_modo_tabela_reexibe_grafico():
    assert "modo tabela esconde o gráfico" in HTML
    assert 'area.style.display = "none"' in HTML


def test_offline_tiles_declarado_com_base_desenhada():
    # evolução 22/12/2026: offline não é mais "fundo sem ruas" — a
    # base cartográfica vendorizada desenha e o aviso diz que só o
    # tile (melhoria online) está indisponível
    assert "tileerror" in HTML
    assert "Tiles de rua do OpenStreetMap indisponíveis agora" in HTML
    assert "o mapa continua desenhado na base offline" in HTML
    assert "bindTooltip" in HTML  # nome permanente na bolha Leaflet


def test_deckgl_sem_webgl_mensagem_nao_branco():
    assert "WebGL indisponível neste navegador" in HTML
    assert "onError" in HTML


def test_vega_rotulo_valor_nos_segmentos():
    assert "camada de texto: valor visível" in HTML
    assert 'mark: { type: "text"' in HTML


# --- frente C (Excel) ----------------------------------------------

def _xlsx(tmp_path, nome="prova.xlsx"):
    import xlsxwriter
    caminho = tmp_path / nome
    wb = xlsxwriter.Workbook(str(caminho))
    ws = wb.add_worksheet("Dashboard")
    ws.write(0, 0, "Pergunta que o gráfico responde?")
    ws.write_column(1, 0, ["a", "b"])
    ws.write_column(1, 1, [10, 20])
    grafico = wb.add_chart({"type": "column"})
    grafico.add_series({
        "values": ["Dashboard", 1, 1, 2, 1],
        "categories": ["Dashboard", 1, 0, 2, 0],
        "name": "Faturamento",
        "data_labels": {"value": True}})
    grafico.show_hidden_data()
    ws.insert_chart(4, 0, grafico)
    wb.close()
    return caminho


def test_excel_titulo_serie_nao_vaza_repr_openpyxl(tmp_path):
    assert conferir_planilha(_xlsx(tmp_path), "excel") == []


def test_excel_rotulo_show_explicito(tmp_path):
    # XlsxWriter omite show* falso (padrão falso no XML); o defeito da
    # frente C é dLbls sem nenhum show* verdadeiro — garantia reprova
    import xlsxwriter
    caminho = tmp_path / "sem-rotulo.xlsx"
    wb = xlsxwriter.Workbook(str(caminho))
    ws = wb.add_worksheet("Dashboard")
    ws.write(0, 0, "Pergunta que o gráfico responde?")
    ws.write_column(1, 1, [10, 20])
    grafico = wb.add_chart({"type": "column"})
    grafico.add_series({"values": ["Dashboard", 1, 1, 2, 1],
                        "name": "Faturamento"})
    ws.insert_chart(4, 0, grafico)
    wb.close()
    problemas = conferir_planilha(caminho, "excel")
    assert any("rótulo" in p for p in problemas), problemas


def test_excel_fonte_grafico_nao_oculta(tmp_path):
    # fonte oculta + plotVisOnly ligado = gráfico vazio no render
    import xlsxwriter
    caminho = tmp_path / "oculta.xlsx"
    wb = xlsxwriter.Workbook(str(caminho))
    ws = wb.add_worksheet("Dashboard")
    ws.write(0, 0, "Pergunta que o gráfico responde?")
    ws.write_column(1, 1, [10, 20])
    ws.set_column(1, 1, None, None, {"hidden": True})
    grafico = wb.add_chart({"type": "column"})
    grafico.add_series({"values": ["Dashboard", 1, 1, 2, 1],
                        "name": "Faturamento",
                        "data_labels": {"value": True}})
    ws.insert_chart(4, 0, grafico)  # sem show_hidden_data: defeito
    wb.close()
    problemas = conferir_planilha(caminho, "excel")
    assert any("plotVisOnly" in p for p in problemas), problemas


def test_excel_slicer_ausencia_declarada():
    assert "slicer" in AUSENCIAS_EXCEL_DECLARADAS
    assert "substituto" in AUSENCIAS_EXCEL_DECLARADAS["slicer"]


def test_regra_maximo_visual_gravada_painel_e_excel():
    from motor_lake.contrato_entregas import REGRA_MAXIMO_VISUAL
    assert "print e video de tudo" in REGRA_MAXIMO_VISUAL
    for doc in ("docs/visualizacao_web.md",
                "docs/padroes_relatorios_excel.md"):
        texto = " ".join((RAIZ / doc).read_text(encoding="utf-8").split())
        assert "Regra permanente — máximo visual" in texto, doc
        assert "print e vídeo de tudo" in texto, doc
