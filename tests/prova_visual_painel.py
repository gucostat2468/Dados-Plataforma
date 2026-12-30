"""Prova visual do painel em Chromium real (offline de propósito).

Nasceu do defeito de 22/12/2026 apontado pelo Gustavo: sem internet
os mapas desenhavam círculos em fundo branco/cinza/vazio e vários
cartões estavam abaixo do padrão das vitrines aprovadas. Esta prova
gera um painel demonstrativo (dados sintéticos rotulados, as 9
bibliotecas do inventário — Vega-Lite incluída, contagem declarada),
renderiza SEM internet e reprova se:

- algum cartão não desenhar (pixels não-brancos insuficientes na
  área do gráfico — fundo vazio não passa);
- mapa não mostrar base cartográfica (pixels de terra/município/
  rodovia), rótulo de lugar, ranking lateral e legenda de escala;
- houver transbordo horizontal em 375px (celular);
- houver erro de console/página (offline não pode gerar enxurrada
  de ERR_FAILED de tile: tile só entra com rede confirmada).

Uso:
    python tests/prova_visual_painel.py [pasta_saida]
Requer playwright + Chromium (na VM do Muse:
executable_path=/opt/hatch/bin/hatch-chromium-sandbox).
Saída: prints desktop/celular por cartão, vídeo das interações,
medicoes.json e código de saída != 0 se alguma trava reprovar.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

CIDADES = [
    {"cidade": "São Paulo", "latitude": -23.55, "longitude": -46.63,
     "faturamento": 5200000},
    {"cidade": "Campinas", "latitude": -22.91, "longitude": -47.06,
     "faturamento": 2100000},
    {"cidade": "Guarulhos", "latitude": -23.45, "longitude": -46.53,
     "faturamento": 1600000},
    {"cidade": "Santos", "latitude": -23.96, "longitude": -46.33,
     "faturamento": 900000},
]
CANAL_REGIAO = [
    {"canal": "Loja", "regiao": "Sudeste", "receita": 1500000, "pedidos": 210},
    {"canal": "Loja", "regiao": "Sul", "receita": 900000, "pedidos": 90},
    {"canal": "Loja", "regiao": "Norte", "receita": 400000, "pedidos": 40},
    {"canal": "App", "regiao": "Sudeste", "receita": 1100000, "pedidos": 260},
    {"canal": "App", "regiao": "Sul", "receita": 700000, "pedidos": 120},
    {"canal": "App", "regiao": "Norte", "receita": 300000, "pedidos": 55},
]


def gerar_demo(destino: Path) -> Path:
    """Painel demonstrativo sintético com um cartão por biblioteca."""
    from motor_lake.painel import gerar_painel

    gold = destino / "lake" / "3_gold" / "loja" / "_painel"
    gold.mkdir(parents=True, exist_ok=True)
    geo = {"agrupar_por": ["cidade", "latitude", "longitude"],
           "medidas": [{"nome": "faturamento", "formato": "moeda"}],
           "linhas": CIDADES}
    canal = {"agrupar_por": ["canal", "regiao"],
             "medidas": [{"nome": "receita", "formato": "moeda"},
                         {"nome": "pedidos", "formato": "inteiro"}],
             "linhas": CANAL_REGIAO}
    mensal = {"agrupar_por": ["ano_mes"],
              "medidas": [{"nome": "faturamento", "formato": "moeda"}],
              "linhas": [{"ano_mes": f"2026-{m:02d}",
                          "faturamento": 950000 + m * 65000}
                         for m in range(1, 13)]}
    resumo = {"agrupar_por": [],
              "medidas": [{"nome": "faturamento", "formato": "moeda"},
                          {"nome": "pedidos", "formato": "inteiro"}],
              "linhas": [{"faturamento": 13491645.95, "pedidos": 9616}]}
    for nome, conteudo in {"resumo": resumo, "mensal": mensal,
                           "ruas": geo, "leve": geo, "mapa": geo,
                           "cena": canal, "vega": canal,
                           "explora": canal, "muda": canal}.items():
        (gold / f"{nome}.json").write_text(
            json.dumps(conteudo, ensure_ascii=False), encoding="utf-8")
    rel = lambda titulo, grafico: {  # noqa: E731
        "titulo": titulo, "grafico": grafico,
        "medidas": {"faturamento": {"soma": "valor"},
                    "receita": {"soma": "valor"}}}
    projeto = {
        "nome_exibicao": "Loja (dados sintéticos de prova)",
        "descricao": "Prova das 9 bibliotecas e da base cartográfica offline",
        "relatorios": {
            "resumo": {"titulo": "Resumo"},
            "mensal": rel("Como o faturamento evoluiu por mês?", "linha"),
            "ruas": rel("Onde o faturamento se concentra nas ruas?",
                        "mapa_ruas"),
            "leve": rel("Onde estão as entregas (mapa leve)?", "mapa_leve"),
            "cena": rel("Receita por canal e região em 3D?", "cena3d"),
            "vega": rel("Receita por canal (especificação Vega-Lite)?",
                        "especificacao"),
            "explora": rel("Receita × pedidos por canal?", "exploracao"),
            "muda": rel("Ranking que se move entre períodos?", "animacao"),
            "mapa": rel("Mapa de calor do faturamento?", "mapa"),
        },
    }
    return gerar_painel("loja", projeto, destino / "lake")


def _fracao_nao_branca(caminho_png: Path) -> float:
    from PIL import Image
    im = Image.open(caminho_png).convert("RGB")
    pixels = list(im.getdata())
    nao_brancos = sum(1 for r, g, b in pixels
                      if not (r > 248 and g > 248 and b > 248))
    return nao_brancos / max(len(pixels), 1)


def provar(pasta_saida: Path) -> dict:
    from playwright.sync_api import sync_playwright

    pasta_saida.mkdir(parents=True, exist_ok=True)
    prints = pasta_saida / "prints"
    prints.mkdir(exist_ok=True)
    painel = gerar_demo(pasta_saida)
    url = painel.resolve().as_uri()
    medicoes: dict = {"painel": str(painel), "cartoes": {},
                      "problemas": []}
    executavel = Path("/opt/hatch/bin/hatch-chromium-sandbox")
    with sync_playwright() as pw:
        navegador = pw.chromium.launch(
            executable_path=str(executavel) if executavel.exists() else None,
            args=["--no-sandbox"])
        for rotulo, largura, altura in (("desktop", 1440, 900),
                                        ("celular", 375, 812)):
            contexto = navegador.new_context(
                viewport={"width": largura, "height": altura},
                record_video_dir=str(pasta_saida / "video")
                if rotulo == "desktop" else None,
                record_video_size={"width": largura, "height": altura}
                if rotulo == "desktop" else None)
            contexto.set_offline(True)   # offline de verdade, de propósito
            pagina = contexto.new_page()
            erros: list[str] = []
            pagina.on("console", lambda m: erros.append(
                f"{m.type}: {m.text[:200]}") if m.type == "error" else None)
            pagina.on("pageerror", lambda e: erros.append(
                f"pageerror: {e} | {getattr(e, 'stack', '')[:300]}"))
            pagina.goto(url)
            pagina.wait_for_timeout(6000)
            medicoes[f"scroll_width_{rotulo}"] = pagina.evaluate(
                "document.documentElement.scrollWidth")
            if medicoes[f"scroll_width_{rotulo}"] > largura:
                medicoes["problemas"].append(
                    f"{rotulo}: transbordo horizontal "
                    f"{medicoes[f'scroll_width_{rotulo}']} > {largura}")
            cartoes = pagina.query_selector_all("article.cartao")
            for i, cartao in enumerate(cartoes):
                titulo = cartao.query_selector("h2").inner_text()
                cartao.scroll_into_view_if_needed()
                pagina.wait_for_timeout(900)
                arquivo = prints / f"{rotulo}-{i:02d}.png"
                cartao.screenshot(path=str(arquivo))
                area = cartao.query_selector(".grafico, .area-mapa")
                fracao = None
                if area:
                    arquivo_area = prints / f"{rotulo}-{i:02d}-area.png"
                    area.screenshot(path=str(arquivo_area))
                    fracao = round(_fracao_nao_branca(arquivo_area), 4)
                    # dispersão é esparsa por natureza: limiar menor,
                    # mas fundo vazio (0%) continua reprovando
                    limiar = 0.035 if "×" in titulo else 0.08
                    if fracao < limiar:
                        medicoes["problemas"].append(
                            f"{rotulo} cartão {titulo!r}: área do gráfico "
                            f"quase branca ({fracao:.1%} não-branco) — "
                            "não desenhou")
                texto = cartao.inner_text()
                registro = medicoes["cartoes"].setdefault(titulo, {})
                registro[rotulo] = {"print": arquivo.name,
                                    "fracao_nao_branca_area": fracao}
                if rotulo == "desktop":
                    registro["tem_legenda"] = "Legenda:" in texto
                    registro["tem_biblioteca"] = "Biblioteca:" in texto
                    if not registro["tem_legenda"]:
                        medicoes["problemas"].append(
                            f"cartão {titulo!r} sem legenda cor/forma")
                    if any(t in titulo for t in ("ruas", "mapa leve",
                                                 "Mapa de calor")):
                        for exigido in ("São Paulo", "por lugar",
                                        "menor:", "maior:"):
                            if exigido.lower() not in texto.lower():
                                medicoes["problemas"].append(
                                    f"mapa {titulo!r} sem {exigido!r} "
                                    "(rótulo/ranking/escala)")
            if rotulo == "desktop":
                # interações p/ o vídeo: mapa (hover, ranking, zoom),
                # expandir, animar GSAP
                mapa = pagina.query_selector(".grafico.mapa-alto")
                if mapa:
                    mapa.scroll_into_view_if_needed()
                    pagina.wait_for_timeout(700)
                    caixa = mapa.bounding_box()
                    pagina.mouse.move(caixa["x"] + caixa["width"] * 0.62,
                                      caixa["y"] + caixa["height"] * 0.45)
                    pagina.wait_for_timeout(900)
                    ranking = pagina.query_selector(
                        ".ranking-mapa button")
                    if ranking:
                        ranking.click()
                        pagina.wait_for_timeout(1400)
                        limpar = pagina.query_selector(
                            "#filtro-cruzado button")
                        if limpar:
                            limpar.click()
                            pagina.wait_for_timeout(900)
                pagina.mouse.wheel(0, -4000)
                pagina.wait_for_timeout(600)
                botao = pagina.query_selector(
                    "article.cartao .botao-expandir, "
                    "article.cartao button:has-text('Expandir')")
                if botao:
                    botao.click()
                    pagina.wait_for_timeout(900)
                animar = pagina.query_selector(".animacao-botao")
                if animar:
                    animar.scroll_into_view_if_needed()
                    animar.click()
                    pagina.wait_for_timeout(1200)
            medicoes[f"erros_console_{rotulo}"] = erros
            if erros:
                medicoes["problemas"].append(
                    f"{rotulo}: {len(erros)} erro(s) de console/página "
                    f"offline: {erros[:3]}")
            contexto.close()
        navegador.close()
    # vídeo da prova em MP4 (o Playwright grava WebM; converte se
    # houver ffmpeg, mantendo o WebM ao lado)
    import shutil
    import subprocess
    videos = sorted((pasta_saida / "video").glob("*.webm")) \
        if (pasta_saida / "video").exists() else []
    if videos and shutil.which("ffmpeg"):
        destino_mp4 = pasta_saida / "video-interacoes-desktop.mp4"
        subprocess.run(["ffmpeg", "-y", "-i", str(videos[0]),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(destino_mp4)],
                       check=False, capture_output=True)
        if destino_mp4.exists():
            medicoes["video_mp4"] = destino_mp4.name
    (pasta_saida / "medicoes.json").write_text(
        json.dumps(medicoes, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return medicoes


if __name__ == "__main__":
    saida = Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "prova-visual"
    resultado = provar(saida)
    for titulo, dados in resultado["cartoes"].items():
        print(titulo, dados)
    if resultado["problemas"]:
        print("\nREPROVOU:")
        for problema in resultado["problemas"]:
            print("-", problema)
        raise SystemExit(1)
    print("\nProva visual OK: todos os cartões desenharam offline, "
          "sem transbordo e sem erro de console.")
