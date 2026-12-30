"""Regressões do defeito "mapa não desenhou" (22/12/2026) e do
máximo visual em TODOS os cartões (complemento permanente).

Evidência do defeito: MapLibre só com 4 círculos azuis em fundo
branco, Leaflet em fundo cinza sem tiles e deck.gl com cilindros
esparsos em fundo vazio — os três dependiam de tile/contorno da
internet. Correção: base cartográfica offline vendorizada
(municípios/UFs do IBGE + rodovias do Natural Earth) desenhada
sempre; tile do OpenStreetMap só como melhoria com rede confirmada.

A prova de pixels/rótulos/overflow/console em Chromium real é
``tests/prova_visual_painel.py``; aqui ficam as travas
estáticas e de geração que rodam na suíte/CI sem navegador.
"""
import json
from pathlib import Path

from motor_lake.painel import gerar_painel
from motor_lake.visualizacao_web import (BASE_CARTOGRAFICA,
                                         conferir_visualizacao,
                                         decidir_visualizacao,
                                         remover_scripts_inativos)

RAIZ = Path(__file__).resolve().parent.parent
TEMPLATES = RAIZ / "motor_lake" / "templates"
HTML = (TEMPLATES / "painel.html").read_text(encoding="utf-8")


def _funcao(nome):
    inicio = HTML.index(f"function {nome}(")
    proxima = HTML.index("\nfunction ", inicio + 1)
    return HTML[inicio:proxima]


def _base():
    texto = (TEMPLATES / BASE_CARTOGRAFICA).read_text(encoding="utf-8")
    return json.loads(texto[texto.index("= ") + 2:].rstrip().rstrip(";"))


def _decodificar(cod, escala):
    x, y = cod[0]
    pontos = [(x / escala, y / escala)]
    for dx, dy in cod[1:]:
        x += dx
        y += dy
        pontos.append((x / escala, y / escala))
    return pontos


def test_base_cartografica_real_com_procedencia():
    base = _base()
    assert "IBGE" in base["fonte"] and "Natural Earth" in base["fonte"]
    assert "município" in base["nivel"]
    assert len(base["ufs"]) == 27
    assert {u["sigla"] for u in base["ufs"]} >= {"SP", "RJ", "AM", "RS"}
    assert len(base["municipios"]["nomes"]) >= 5500
    rodovias = (len(base["rodovias"]["principais"])
                + len(base["rodovias"]["secundarias"]))
    assert rodovias >= 800
    licenca = (TEMPLATES / "vendor" / "LICENCA-base-cartografica.txt") \
        .read_text(encoding="utf-8")
    assert "IBGE" in licenca and "Natural Earth" in licenca
    assert "omínio público" in licenca
    # gerador versionado ao lado (regenerável, nada de arquivo órfão)
    assert (RAIZ / "motor_lake" / "gerar_base_cartografica.py").exists()


def test_base_contem_sao_paulo_de_verdade():
    """O ponto de São Paulo cai dentro do município de São Paulo/SP
    da malha — contexto geográfico real, não desenho inventado."""
    base = _base()
    escala = base["escala"]

    def dentro(x, y, anel):
        d = False
        for (ax, ay), (bx, by) in zip(anel, anel[1:] + anel[:1]):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                d = not d
        return d

    achados = []
    for nome, uf, aneis in zip(base["municipios"]["nomes"],
                               base["municipios"]["ufs"],
                               base["municipios"]["aneis"]):
        if any(dentro(-46.63, -23.55, _decodificar(a, escala))
               for a in aneis):
            achados.append((nome, uf))
    assert achados == [("São Paulo", "SP")]


def test_nenhum_mapa_depende_de_contorno_externo():
    assert "click_that_hood" not in HTML
    assert "CONTORNO_ESTADOS" not in HTML
    assert "fundo simples" not in HTML
    for funcao in ("desenharMapaRuas", "desenharMapaLeve", "camadasDeck"):
        assert "baseCartografica()" in _funcao(funcao), funcao
    # tile só com rede confirmada (sonda), nos três mapas
    assert "tilesOnlineConfirmados" in HTML
    assert "navigator.onLine" in HTML
    assert "__TILES_ONLINE__" in _funcao("camadasDeck")


def test_mapa_rico_nao_circulo_generico():
    ruas = _funcao("desenharMapaRuas")
    assert "fill-extrusion" in ruas          # município elevado em 3D
    assert "rodoviasPri" in ruas and "municipios" in ruas
    assert "ScaleControl" in ruas and "NavigationControl" in ruas
    leve = _funcao("desenharMapaLeve")
    assert "geoMunicipios" in leve and "geoRodoviasPrincipais" in leve
    assert "setView" in leve                 # vista antes das camadas
    assert "control.scale" in leve
    deck = _funcao("camadasDeck")
    assert "base-municipios" in deck and "base-vias-pri" in deck
    assert "halo-" in deck and "corValor" in deck
    assert "siglas-uf" in deck
    # cor por valor com escala + ranking + norte + nível, nos três
    palco = _funcao("montarPalcoMapa")
    for exigido in ("ranking-mapa", "legenda-escala-mapa", "norte-mapa",
                    "nivel-mapa", "menor:", "maior:"):
        assert exigido in palco, exigido
    assert "candidatosRotulo" in HTML        # rótulo sem sobrepor
    assert "participacao" in _funcao("popupPontoHTML")
    # regressão do SVG do Leaflet colapsado pela regra genérica
    assert ".grafico .leaflet-pane svg" in HTML
    assert ".grafico svg { max-width: 100%; height: auto; }" not in HTML


def _painel(tmp_path, grafico):
    gold = tmp_path / "3_gold" / "loja" / "_painel"
    gold.mkdir(parents=True)
    geo = {"agrupar_por": ["cidade", "latitude", "longitude"],
           "medidas": [{"nome": "entregas", "formato": "inteiro"}],
           "linhas": [{"cidade": "São Paulo", "latitude": -23.55,
                       "longitude": -46.63, "entregas": 320}]}
    (gold / "analise.json").write_text(json.dumps(geo), encoding="utf-8")
    projeto = {"descricao": "Loja sintética", "relatorios": {
        "analise": {"titulo": "Onde?", "grafico": grafico}}}
    painel = gerar_painel("loja", projeto, tmp_path)
    manifesto = json.loads(
        (painel.parent / "manifesto.json").read_text(encoding="utf-8"))
    return painel, manifesto, painel.read_text(encoding="utf-8")


def test_base_so_entra_com_mapa_ativo(tmp_path):
    for grafico in ("mapa_ruas", "mapa_leve", "mapa"):
        painel, manifesto, html = _painel(tmp_path / grafico, grafico)
        assert f'data-biblioteca="base_cartografica" src="{BASE_CARTOGRAFICA}"' in html
        assert (painel.parent / BASE_CARTOGRAFICA).exists(), grafico
        assert manifesto["visualizacao_web"]["recursos"][
            "base_cartografica"] is True
        assert conferir_visualizacao(manifesto, html) == [], grafico
    # sem mapa: base não carrega nem copia (peso à toa reprova)
    painel, manifesto, html = _painel(tmp_path / "barras", "barras")
    assert 'data-biblioteca="base_cartografica"' not in html
    assert not (painel.parent / BASE_CARTOGRAFICA).exists()
    assert conferir_visualizacao(manifesto, html) == []


def test_trava_reprova_mapa_sem_base_e_base_sem_mapa():
    decisao = decidir_visualizacao(
        {}, relatorios=[{"grafico": "mapa_ruas", "medidas": [{"nome": "e"}]}],
        camadas_mapa=[], fluxo=False)
    manifesto = {"visualizacao_web": decisao}
    html_sem_base = ('<script data-biblioteca="maplibre" '
                     'src="vendor/maplibre-gl.js"></script>\n')
    problemas = conferir_visualizacao(manifesto, html_sem_base)
    assert any("base cartográfica offline" in p for p in problemas)
    decisao2 = decidir_visualizacao(
        {}, relatorios=[{"grafico": "barras", "medidas": [{"nome": "e"}]}],
        camadas_mapa=[], fluxo=False)
    html_com_base = (f'<script data-biblioteca="base_cartografica" '
                     f'src="{BASE_CARTOGRAFICA}"></script>\n')
    problemas2 = conferir_visualizacao(
        {"visualizacao_web": decisao2}, html_com_base)
    assert any("sem nenhuma biblioteca de mapa" in p for p in problemas2)
    # remoção de inativos mantém a base só com mapa ativo
    limpo = remover_scripts_inativos(html_com_base, decisao)
    assert "base-cartografica" in limpo
    limpo2 = remover_scripts_inativos(html_com_base, decisao2)
    assert "base-cartografica" not in limpo2


def test_todos_os_cartoes_no_maximo_da_biblioteca():
    """Complemento permanente: nenhum dashboard básico/genérico —
    cada biblioteca com o recurso forte dela no cartão."""
    linha = _funcao("opcaoLinha")
    assert "areaStyle" in linha and "markPoint" in linha
    assert "endLabel" in linha and "average" in linha
    barras = _funcao("opcaoBarras")
    assert "linear" in barras and "participação" not in barras  # % no rótulo
    assert "formatadores.percentual.format(p.value / total)" in barras
    assert "borderRadius" in _funcao("opcaoHeatmap")
    assert "nodeWidth" in _funcao("opcaoSankey")
    cena = _funcao("desenharCena3d")
    assert "legenda-cena3d" in cena and "castShadow" in cena
    assert "EdgesGeometry" in cena
    vega = _funcao("desenharEspecificacaoVega")
    assert "total_pilha" in vega and "cornerRadiusEnd" in vega
    assert "labelAngle: 0" in vega and "ordemX" in vega
    plot = _funcao("desenharExploracaoPlot")
    assert "Plot.density" in plot and "Plot.text" in plot
    assert "mediana" in plot
    gsap = _funcao("desenharAnimacaoGsap")
    assert "animacao-delta" in gsap and "animacao-posicao" in gsap
    # Flip registrado ANTES do getState (erro de console conferido)
    assert gsap.index("gsap.registerPlugin(Flip)") < gsap.index("Flip.getState")
    assert "data-flip-id" in gsap
    d3 = _funcao("desenharCartaoD3")
    assert "formatar(d.value, formato, true)" in d3   # chord com total


def test_prova_visual_reproduzivel_no_repo():
    prova = (RAIZ / "tests" / "prova_visual_painel.py").read_text(encoding="utf-8")
    assert "set_offline(True)" in prova
    assert "fracao_nao_branca" in prova
    assert "375" in prova and "scroll" in prova
    assert "erros_console" in prova
