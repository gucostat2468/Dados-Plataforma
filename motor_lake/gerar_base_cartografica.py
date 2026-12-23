"""Gera a base cartográfica OFFLINE do painel (vendor/base-cartografica-br.js).

Por que existe (defeito apontado pelo Gustavo em 22/12/2026): os mapas
do painel dependiam de tiles/contorno da internet; sem internet o
MapLibre desenhava círculos em fundo branco, o Leaflet fundo cinza e o
deck.gl cilindros em fundo vazio. Isso não é mapa. A correção é uma
base cartográfica real vendorizada, desenhada sempre (offline e
online); tile de rua da internet vira só melhoria por cima, nunca
requisito para o mapa parecer mapa.

Fontes abertas, com procedência (nada inventado):
- IBGE, API de Malhas Geográficas v3 (malha municipal e de UF,
  qualidade mínima) + API de Localidades v1 (nomes de municípios e
  UFs): dado público oficial brasileiro,
  https://servicodados.ibge.gov.br/api/docs/malhas
- Natural Earth 10m Roads (rodovias): domínio público,
  https://www.naturalearthdata.com/about/terms-of-use/

O arquivo gerado guarda: contorno das 27 UFs (com sigla, nome e
centro), contorno dos municípios (com nome e UF) e rodovias federais/
estaduais simplificadas recortadas no Brasil. Coordenadas quantizadas
(1/2000 de grau, ~55 m) e codificadas por diferença para o arquivo
cabir no painel; simplificação Douglas-Peucker leve. Nível declarado
no próprio painel: contexto é município/UF/rodovia — rua e bairro só
aparecem com tile online ou se o dado do projeto trouxer esse nível.

Uso (com internet, uma vez; o resultado fica vendorizado no repo):
    python -m motor_lake.gerar_base_cartografica
"""
from __future__ import annotations

import io
import json
import math
import struct
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

IBGE_MALHAS = "https://servicodados.ibge.gov.br/api/v3/malhas"
IBGE_LOCALIDADES = "https://servicodados.ibge.gov.br/api/v1/localidades"
NE_ROADS_ZIP = ("https://naciscdn.org/naturalearth/10m/cultural/"
                "ne_10m_roads.zip")
ESCALA = 2000            # quantização: 1/2000 de grau (~55 m)
TOL_MUNICIPIO = 0.003    # Douglas-Peucker em graus (~330 m)
TOL_UF = 0.006
TOL_RODOVIA = 0.004
DESTINO = (Path(__file__).resolve().parent / "templates" / "vendor"
           / "base-cartografica-br.js")
LICENCA = DESTINO.parent / "LICENCA-base-cartografica.txt"


def _baixar(url: str) -> bytes:
    req = urllib.request.Request(
        url, headers={"User-Agent": "Dados-Plataforma/base-cartografica"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.read()


def _baixar_json(url: str):
    return json.loads(_baixar(url).decode("utf-8"))


# --- simplificação e codificação -------------------------------------------
def _dp(pontos, tol):
    """Douglas-Peucker numa cadeia aberta."""
    if len(pontos) <= 2:
        return list(pontos)
    manter = [False] * len(pontos)
    manter[0] = manter[-1] = True
    pilha = [(0, len(pontos) - 1)]
    while pilha:
        a, b = pilha.pop()
        ax, ay = pontos[a]
        bx, by = pontos[b]
        dx, dy = bx - ax, by - ay
        norma = math.hypot(dx, dy)
        dmax, idx = 0.0, -1
        for i in range(a + 1, b):
            px, py = pontos[i]
            d = (math.hypot(px - ax, py - ay) if norma == 0
                 else abs(dy * px - dx * py + bx * ay - by * ax) / norma)
            if d > dmax:
                dmax, idx = d, i
        if dmax > tol and idx > 0:
            manter[idx] = True
            pilha.append((a, idx))
            pilha.append((idx, b))
    return [p for p, k in zip(pontos, manter) if k]


def _dp_anel(anel, tol):
    """DP num anel fechado: divide no ponto mais distante do primeiro
    (anel fechado tem início=fim e o DP aberto degeneraria)."""
    pts = anel[:-1] if len(anel) > 1 and anel[0] == anel[-1] else list(anel)
    if len(pts) <= 4:
        return [list(p) for p in anel]
    longe = max(range(len(pts)),
                key=lambda i: (pts[i][0] - pts[0][0]) ** 2
                + (pts[i][1] - pts[0][1]) ** 2)
    return _dp(pts[:longe + 1], tol)[:-1] + _dp(pts[longe:] + [pts[0]], tol)


def _codificar(pontos):
    """Quantiza e codifica por diferença: [x0,y0],[dx,dy],..."""
    q = []
    for x, y in pontos:
        p = [round(x * ESCALA), round(y * ESCALA)]
        if not q or p != q[-1]:
            q.append(p)
    if len(q) < 2:
        return None
    return [q[0]] + [[q[i][0] - q[i - 1][0], q[i][1] - q[i - 1][1]]
                     for i in range(1, len(q))]


def _aneis(geometria, tol):
    if geometria["type"] == "Polygon":
        brutos = geometria["coordinates"]
    elif geometria["type"] == "MultiPolygon":
        brutos = [anel for pol in geometria["coordinates"] for anel in pol]
    else:
        return []
    saida = []
    for anel in brutos:
        cod = _codificar(_dp_anel(anel, tol))
        if cod and len(cod) >= 4:
            saida.append(cod)
    return saida


def _centroide(anel):
    """Centroide (área) do anel; cai para a média dos vértices se degenerado."""
    area = cx = cy = 0.0
    for (x1, y1), (x2, y2) in zip(anel, anel[1:] + anel[:1]):
        cruz = x1 * y2 - x2 * y1
        area += cruz
        cx += (x1 + x2) * cruz
        cy += (y1 + y2) * cruz
    if abs(area) < 1e-12:
        return [sum(p[0] for p in anel) / len(anel),
                sum(p[1] for p in anel) / len(anel)]
    return [cx / (3 * area), cy / (3 * area)]


def _anel_maior(geometria):
    if geometria["type"] == "Polygon":
        aneis = geometria["coordinates"]
    else:
        aneis = [a for pol in geometria["coordinates"] for a in pol]
    return max(aneis, key=len) if aneis else []


# --- rodovias Natural Earth (SHP/DBF mínimos, só biblioteca padrão) --------
def _ler_dbf(dados: bytes):
    n_reg = struct.unpack_from("<I", dados, 4)[0]
    tam_cab = struct.unpack_from("<H", dados, 8)[0]
    tam_reg = struct.unpack_from("<H", dados, 10)[0]
    campos = []
    pos = 32
    while dados[pos] != 0x0D:
        nome = dados[pos:pos + 11].split(b"\0")[0].decode("ascii", "ignore")
        campos.append((nome, dados[pos + 16]))
        pos += 32
    registros = []
    for i in range(n_reg):
        ini = tam_cab + i * tam_reg
        if dados[ini:ini + 1] == b"*":     # registro apagado
            registros.append({})
            continue
        reg, p = {}, ini + 1
        for nome, tam in campos:
            reg[nome] = dados[p:p + tam].decode("utf-8", "ignore").strip()
            p += tam
        registros.append(reg)
    return registros


def _ler_shp_linhas(dados: bytes):
    """Shapefile PolyLine (tipo 3/13/23): lista de partes por registro."""
    registros = []
    pos = 100
    while pos + 8 <= len(dados):
        _num, tam_palavras = struct.unpack_from(">II", dados, pos)
        ini = pos + 8
        tipo = struct.unpack_from("<I", dados, ini)[0]
        partes = []
        if tipo in (3, 13, 23):
            n_partes, n_pontos = struct.unpack_from("<II", dados, ini + 36)
            inicios = struct.unpack_from(f"<{n_partes}I", dados, ini + 44)
            base = ini + 44 + 4 * n_partes
            pontos = [struct.unpack_from("<dd", dados, base + 16 * i)
                      for i in range(n_pontos)]
            limites = list(inicios) + [n_pontos]
            partes = [pontos[limites[i]:limites[i + 1]]
                      for i in range(n_partes)]
        registros.append(partes)
        pos = ini + tam_palavras * 2
    return registros


def _dentro(x, y, aneis_com_caixa):
    """Ponto dentro de algum anel de UF (ray casting com pré-filtro)."""
    for (x0, y0, x1, y1), anel in aneis_com_caixa:
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            continue
        dentro = False
        for (ax, ay), (bx, by) in zip(anel, anel[1:] + anel[:1]):
            if (ay > y) != (by > y):
                if x < (bx - ax) * (y - ay) / (by - ay) + ax:
                    dentro = not dentro
        if dentro:
            return True
    return False


def _rodovias(aneis_uf):
    bruto = _baixar(NE_ROADS_ZIP)
    with zipfile.ZipFile(io.BytesIO(bruto)) as z:
        shp = z.read("ne_10m_roads.shp")
        dbf = z.read("ne_10m_roads.dbf")
    linhas = _ler_shp_linhas(shp)
    registros = _ler_dbf(dbf)
    principais, secundarias = [], []
    for partes, reg in zip(linhas, registros):
        try:
            rank = int(float(reg.get("scalerank") or 99))
        except ValueError:
            rank = 99
        if rank > 6:
            continue
        destino = (principais if reg.get("type") == "Major Highway"
                   or rank <= 3 else secundarias)
        for parte in partes:
            # recorta no Brasil: só trechos contínuos dentro de alguma UF
            trecho = []
            for x, y in parte:
                if -74.5 <= x <= -34 and -34.5 <= y <= 5.5 \
                        and _dentro(x, y, aneis_uf):
                    trecho.append([x, y])
                else:
                    if len(trecho) >= 2:
                        cod = _codificar(_dp(trecho, TOL_RODOVIA))
                        if cod:
                            destino.append(cod)
                    trecho = []
            if len(trecho) >= 2:
                cod = _codificar(_dp(trecho, TOL_RODOVIA))
                if cod:
                    destino.append(cod)
    return principais, secundarias


def gerar(destino: Path = DESTINO) -> dict:
    estados = _baixar_json(f"{IBGE_LOCALIDADES}/estados?orderBy=nome")
    uf_por_codigo = {str(e["id"]): e for e in estados}
    malha_uf = _baixar_json(
        f"{IBGE_MALHAS}/paises/BR?formato=application/vnd.geo+json"
        "&qualidade=minima&intrarregiao=UF")
    ufs, aneis_com_caixa = [], []
    for f in malha_uf["features"]:
        info = uf_por_codigo.get(str(f["properties"]["codarea"]), {})
        centro = _centroide(_anel_maior(f["geometry"]))
        ufs.append({
            "sigla": info.get("sigla", ""), "nome": info.get("nome", ""),
            "centro": [round(centro[0], 3), round(centro[1], 3)],
            "aneis": _aneis(f["geometry"], TOL_UF),
        })
        aneis = (f["geometry"]["coordinates"]
                 if f["geometry"]["type"] == "Polygon"
                 else [a for pol in f["geometry"]["coordinates"]
                       for a in pol])
        for anel in aneis:
            xs = [p[0] for p in anel]
            ys = [p[1] for p in anel]
            aneis_com_caixa.append(((min(xs), min(ys), max(xs), max(ys)),
                                    anel))
    ufs.sort(key=lambda u: u["sigla"])

    nomes = {str(m["id"]): m for m in _baixar_json(
        f"{IBGE_LOCALIDADES}/municipios?orderBy=nome")}
    malha_mun = _baixar_json(
        f"{IBGE_MALHAS}/paises/BR?formato=application/vnd.geo+json"
        "&qualidade=minima&intrarregiao=municipio")
    mun_nomes, mun_ufs, mun_aneis = [], [], []
    for f in malha_mun["features"]:
        codigo = str(f["properties"]["codarea"])
        info = nomes.get(codigo) or {}
        uf = ((info.get("microrregiao") or {}).get("mesorregiao") or {}) \
            .get("UF") or {}
        aneis = _aneis(f["geometry"], TOL_MUNICIPIO)
        if not aneis:
            continue
        mun_nomes.append(info.get("nome") or codigo)
        mun_ufs.append(uf.get("sigla")
                       or uf_por_codigo.get(codigo[:2], {}).get("sigla", ""))
        mun_aneis.append(aneis)

    principais, secundarias = _rodovias(aneis_com_caixa)

    base = {
        "fonte": ("IBGE (malhas geográficas e localidades, dado público "
                  "oficial) + Natural Earth 10m Roads (domínio público)"),
        "gerado_em": date.today().isoformat(),
        "nivel": ("município, UF e rodovias — rua/bairro só com tile "
                  "online ou dado do projeto nesse nível"),
        "escala": ESCALA,
        "ufs": ufs,
        "municipios": {"nomes": mun_nomes, "ufs": mun_ufs,
                       "aneis": mun_aneis},
        "rodovias": {"principais": principais,
                     "secundarias": secundarias},
    }
    cabecalho = (
        "/* Base cartográfica offline do painel — GERADO por "
        "motor_lake/gerar_base_cartografica.py, não editar à mão.\n"
        "   Fontes: IBGE, API de Malhas Geográficas v3 + Localidades v1 "
        "(dado público oficial);\n"
        "   Natural Earth 10m Roads (domínio público). Licença e "
        "procedência: LICENCA-base-cartografica.txt.\n"
        "   Nível: município/UF/rodovias. Coordenadas quantizadas "
        f"(1/{ESCALA} de grau) e codificadas por diferença. */\n")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        cabecalho + "window.__BASE_CARTOGRAFICA_BR__ = "
        + json.dumps(base, ensure_ascii=False, separators=(",", ":"))
        + ";\n", encoding="utf-8")
    LICENCA.write_text(
        "Base cartográfica offline do painel (base-cartografica-br.js)\n"
        "================================================================\n\n"
        "Gerada por motor_lake/gerar_base_cartografica.py em "
        f"{base['gerado_em']} a partir de dado geográfico aberto:\n\n"
        "1. IBGE — Instituto Brasileiro de Geografia e Estatística.\n"
        "   API de Malhas Geográficas v3 (malha de UF e malha municipal,\n"
        "   qualidade mínima) e API de Localidades v1 (nomes).\n"
        "   https://servicodados.ibge.gov.br/api/docs/malhas\n"
        "   Dado público oficial brasileiro; atribuição ao IBGE.\n\n"
        "2. Natural Earth — 10m Roads (rodovias simplificadas,\n"
        "   recortadas no Brasil).\n"
        "   https://www.naturalearthdata.com/about/terms-of-use/\n"
        "   Domínio público (CC0 na prática): uso livre, atribuição\n"
        "   apreciada e registrada aqui.\n\n"
        "Transformações aplicadas (declaradas, sem inventar geografia):\n"
        f"- coordenadas quantizadas em 1/{ESCALA} de grau (~55 m);\n"
        "- simplificação Douglas-Peucker leve (município "
        f"{TOL_MUNICIPIO}°, UF {TOL_UF}°, rodovia {TOL_RODOVIA}°);\n"
        "- rodovias recortadas aos trechos dentro das UFs;\n"
        "- centro de cada UF calculado do próprio contorno (rótulo).\n\n"
        "Nível cartográfico: município, UF e rodovias. Rua e bairro NÃO\n"
        "estão nesta base: só aparecem com tile online (OpenStreetMap,\n"
        "© contribuidores do OpenStreetMap, ODbL) ou se o dado do\n"
        "projeto trouxer esse nível — o painel declara o nível na tela.\n",
        encoding="utf-8")
    return {"ufs": len(ufs), "municipios": len(mun_nomes),
            "rodovias_principais": len(principais),
            "rodovias_secundarias": len(secundarias),
            "bytes": destino.stat().st_size}


if __name__ == "__main__":
    print(gerar())
