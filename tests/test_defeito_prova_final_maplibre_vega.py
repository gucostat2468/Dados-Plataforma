"""Regressões do defeito novo achado na prova final do PR #61 (frente E).

MapLibre sem internet: a frase de fallback repetia uma vez por erro de
tile (15x desktop / 6x celular), inflando o cartão e contradizendo a
tela (os círculos desenharam; só os tiles faltaram). Causa: a trava
procurava ".sem-mapa" dentro da área, mas o aviso entrava como irmão
(area.after). Correção: aviso único por cartão, como o Leaflet.
Evolução (defeito "mapa não desenhou", 22/12/2026): a base
cartográfica offline vendorizada desenha sempre e o tile só entra
com rede confirmada pela sonda — o texto do aviso acompanha.
Vega-Lite: rótulo parcial com contraste/tamanho fracos e eixo en-US
viram rótulo 12px negrito com halo e locale pt-BR.
"""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
HTML = (RAIZ / "motor_lake" / "templates" / "painel.html").read_text(
    encoding="utf-8")


def _funcao(nome):
    inicio = HTML.index(f"function {nome}(")
    proxima = HTML.index("\nfunction ", inicio + 1)
    return HTML[inicio:proxima]


def test_maplibre_aviso_tiles_unico_por_cartao():
    corpo = _funcao("desenharMapaRuas")
    # um só elemento de aviso nasce; erro de tile só exibe, nunca cria
    assert corpo.count('document.createElement("p")') == 1
    assert 'avisoTiles.className = "sem-mapa"; avisoTiles.hidden = true' in corpo
    assert 'mapa.on("error", mostrarAvisoTiles)' in corpo
    # a trava quebrada (procurar dentro da área aviso inserido como
    # irmão) não volta
    assert 'area.querySelector(".sem-mapa")' not in corpo
    # redesenho remove o aviso junto: único também entre redesenhos
    assert "avisoTiles.remove()" in corpo


def test_maplibre_texto_honesto_base_offline_desenhada():
    corpo = _funcao("desenharMapaRuas")
    # nunca mais "o mapa não desenhou" nem fundo vazio: a base
    # cartográfica offline (IBGE/Natural Earth) desenha sempre e o
    # aviso diz que só a melhoria de tiles não veio
    assert "O mapa de ruas não desenhou aqui" not in HTML
    assert "o mapa continua desenhado na base offline" in corpo
    assert "baseCartografica()" in corpo
    # tile só entra com rede confirmada pela sonda
    assert "tilesOnlineConfirmados()" in corpo


def test_leaflet_aviso_unico_tambem_entre_redesenhos():
    corpo = _funcao("desenharMapaLeve")
    assert corpo.count('document.createElement("p")') == 1
    assert "avisoTiles.remove()" in corpo


def test_vega_rotulo_contraste_e_tamanho():
    corpo = _funcao("desenharEspecificacaoVega")
    assert "fontSize: 12" in corpo
    assert 'fontWeight: "bold"' in corpo
    # cor do rótulo é valor constante na camada (branco no segmento,
    # escuro na linha temporal): sem isso herda a escala de cor do
    # gráfico; halo/contorno borrava o número no print conferido
    assert 'color: { value: temporal ? "#10151F" : "#FFFFFF" }' in corpo
    assert "fontSize: 10" not in corpo


def test_vega_eixo_e_rotulo_pt_br():
    corpo = _funcao("desenharEspecificacaoVega")
    # locale pt-BR aplicado ao Vega: 2.500.000, não 2,500,000
    assert "vega.formatLocale" in corpo
    assert 'decimal: ",", thousands: "."' in corpo
    assert "vega.timeFormatLocale" in corpo
    assert "shortMonths: MESES" in corpo
    # eixo y e rótulo usam o formato da medida, não o padrão en-US
    assert "axis: { format: formatoVega" in corpo
    assert "format: formatoVega" in corpo
    assert re.search(r'percentual: "\.1%"', corpo)
    # eixo/legenda legíveis: fonte e cor declaradas, não padrão cinza
    assert "labelFontSize: 11" in corpo
    assert 'labelColor: "#33404F"' in corpo
