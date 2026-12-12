"""Regressão (iPhone do Gustavo): ranking de barras maior em cima em
qualquer renderizador, nome uma vez só no eixo, valor no fim da barra,
eixo de valores do zero e sem título duplicado no painel."""
import re
import zipfile

from motor_lake.analise_descritiva import analisar
from motor_lake.relatorio_completo import escrever_relatorio_completo
from tests.test_dashboard_celular import _contexto_confronto


def _graficos(caminho):
    with zipfile.ZipFile(caminho) as z:
        return [z.read(n).decode() for n in z.namelist()
                if "charts/chart" in n]


def _valores_cache(xml):
    bloco = re.search(r"<c:val>.*?</c:val>", xml)
    return [float(v) for v in re.findall(r"<c:v>([\d.eE+-]+)</c:v>",
                                         bloco.group(0))] if bloco else []


def test_barras_maior_primeiro_eixo_invertido_zero_sem_nome_repetido(tmp_path):
    contexto = _contexto_confronto()
    analisar(contexto)
    caminho = tmp_path / "relatorio.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    barras = [x for x in _graficos(caminho)
              if '<c:barDir val="bar"/>' in x]
    assert barras, "nenhum gráfico de barras gerado"
    for xml in barras:
        cat_ax = re.search(r"<c:catAx>.*?</c:catAx>", xml).group(0)
        val_ax = re.search(r"<c:valAx>.*?</c:valAx>", xml).group(0)
        # eixo de categorias invertido explícito e rótulos visíveis
        assert '<c:orientation val="maxMin"/>' in cat_ax
        assert '<c:tickLblPos val="nextTo"/>' in cat_ax
        assert '<c:delete val="1"/>' not in cat_ax
        # eixo de valores começa em zero, nunca truncado
        assert '<c:min val="0"/>' in val_ax
        assert '<c:orientation val="minMax"/>' in val_ax
        # nome uma vez só (eixo); rótulo da barra é só o valor
        assert '<c:showCatName val="1"/>' not in xml
        assert '<c:showVal val="1"/>' in xml
        # dados gravados do maior para o menor (1ª série)
        valores = _valores_cache(xml)
        if len(valores) > 1 and '<c:grouping val="stacked"/>' not in xml:
            assert valores == sorted(valores, reverse=True), valores


def test_painel_sem_titulo_duplicado_no_grafico(tmp_path):
    contexto = _contexto_confronto()
    analisar(contexto)
    caminho = tmp_path / "relatorio.xlsx"
    escrever_relatorio_completo(contexto, caminho)
    # a pergunta fica na faixa do painel; gráfico do dashboard sem título
    from openpyxl import load_workbook
    ws = load_workbook(caminho)["2. Dashboard"]
    perguntas = [c.value for row in ws.iter_rows() for c in row
                 if isinstance(c.value, str) and c.value.endswith("?")]
    assert perguntas
    # só os gráficos da aba Dashboard (a faixa do painel já é o título)
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(caminho) as z:
        wb_xml = z.read("xl/workbook.xml").decode()
        rels = z.read("xl/_rels/workbook.xml.rels").decode()
        rid = re.search(r'<sheet[^>]*name="2\. Dashboard"[^>]*r:id="(rId\d+)"',
                        wb_xml).group(1)
        alvo = re.search(rf'Id="{rid}"[^>]*Target="([^"]+)"', rels).group(1)
        folha = "xl/" + alvo.lstrip("/") if not alvo.startswith("xl/") else alvo
        desenho = re.search(r'<drawing r:id="(rId\d+)"',
                            z.read(folha).decode()).group(1)
        rels_folha = z.read(folha.replace("worksheets/", "worksheets/_rels/")
                            + ".rels").decode()
        alvo_desenho = re.search(rf'Id="{desenho}"[^>]*Target="([^"]+)"',
                                 rels_folha).group(1)
        desenho_xml = z.read("xl/drawings/" + alvo_desenho.split("/")[-1]).decode()
        rels_desenho = z.read("xl/drawings/_rels/"
                              + alvo_desenho.split("/")[-1] + ".rels").decode()
        graficos_aba = []
        for rid_grafico in re.findall(r'r:id="(rId\d+)"', desenho_xml):
            alvo_grafico = re.search(rf'Id="{rid_grafico}"[^>]*Target="([^"]+)"',
                                     rels_desenho)
            if alvo_grafico and "charts/" in alvo_grafico.group(1):
                graficos_aba.append(z.read(
                    "xl/charts/" + alvo_grafico.group(1).split("/")[-1]).decode())
    assert graficos_aba
    for xml in graficos_aba:
        titulos = re.findall(r"<c:title>.*?</c:title>", xml)
        for titulo in titulos:
            texto = "".join(re.findall(r"<a:t>([^<]+)</a:t>", titulo))
            assert texto not in perguntas
