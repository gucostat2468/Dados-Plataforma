"""Gerador de guia offline por projeto — um projeto, um guia, sem adivinhação.

Pedido do Gustavo (2026-12-24): o guia offline do Santander não serve para
os próximos projetos. O que serve é o Dados-Plataforma GERAR, de maneira
inteligente, o guia completo de QUALQUER projeto que aparecer — sabendo de
qual projeto está falando mesmo sem ver background nenhum — para ele
continuar trabalhando se o crédito do chat acabar.

Como funciona
-------------
Entra um **inventário confirmado** do projeto (JSON ou YAML): empresa,
nicho CONFIRMADO, personas/decisões, regras de negócio declaradas,
tabelas/colunas (estrutura e contagens, nunca valores sensíveis), modelo
(fatos/dimensões ou outro desenho declarado) e medidas DAX declaradas.

Portões (sem eles, NÃO gera guia — gera perguntas nomeadas):
  1. nicho/segmento confirmado (nunca adivinhado de nome de coluna);
  2. personas/decisões declaradas;
  3. regras de negócio declaradas;
  4. inventário de tabelas/colunas presente;
  5. confirmação explícita do Gustavo (``confirmado: true``).
Coluna sensível (LGPD: cpf, e-mail, telefone, cartão, saúde...) é
bloqueada pelo nome/tipo e nunca entra em visual, DAX ou brief com valor.

Decisão inteligente (projeto-dependente, nunca receita fixa):
  - abas nascem das decisões/personas e dos sinais dos dados
    (tempo, categoria, geo, funil, hierarquia, meta);
  - quadrados nascem das perguntas deriváveis, com formato pelo visual
    (tempo largo, ranking alto, mapa pelo território, tabela embaixo);
  - coordenadas numa grade 1920x1080 (margem 48, gutter 24), fonte da
    verdade em ``mapa-quadrados.json``;
  - cada quadrado leva o porquê, a medida, a legenda de cor/forma e o
    clique a clique em linguagem natural pt-BR ("agora clica em..."),
    com prints da interface do Power BI em português apontando onde clicar.

Sai um pacote offline (abre sem internet e sem o chat):
  GUIA.md / GUIA.html autocontido / mapa-quadrados.json / tema.json /
  FONTES.md / CHECKPOINT.md / prints/ + ZIP com tudo.

Uso:
  python -m motor.guia_offline projeto_confirmado.json --saida pasta/
  python -m motor.guia_offline projeto_confirmado.yaml --saida pasta/

Limites honestos: o gerador não lê banco nem planilha (quem inventaria é a
esteira/intake, com LGPD bloqueada); não inventa medida, regra, meta nem
denominador — o que não foi declarado vira pergunta ou ausência nomeada.
Prints são render fiel pt-BR para apontar onde clicar, não captura do PC
do Gustavo. Prova final é montar no Power BI Desktop dele.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import re
import sys
import unicodedata
import zipfile
from pathlib import Path

# ---------------------------------------------------------------- constantes
LARGURA, ALTURA, MARGEM, GUTTER = 1920, 1080, 48, 24
SIDEBAR = 248  # largura da barra de navegação do background
TOPO = 148     # título + chips de filtro
SENSIVEIS = ("cpf", "cnpj", "email", "e-mail", "e_mail", "mail", "telefone", "celular",
             "cartao", "senha", "endereco", "nascimento", "saude",
             "diagnostico", "rg", "conta_bancaria", "pix")
PRINTS_PADRAO = Path(__file__).parent / "assets" / "prints-powerbi-ptbr"

# formato do quadrado pelo tipo de visual: (largura, altura) na grade
# larguras fecham na área útil (1920 - margem - sidebar - gutter = 1552);
# alturas fecham KPI + duas fileiras dentro de 1080 (trava fora_da_grade)
FORMATOS = {
    "kpi": (370, 132), "tempo": (940, 420), "ranking": (588, 420),
    "composicao": (588, 420), "mapa": (764, 440), "dispersao": (764, 440),
    "funil": (588, 420), "matriz": (1552, 300), "tabela": (1552, 300),
    "alerta": (588, 260),
}
VISUAL_POR_SINAL = {  # sinal dos dados -> (visual, formato, porquê)
    "tempo": ("Gráfico de linhas", "tempo",
              "tempo se lê da esquerda para a direita, largo, com linha de média/meta"),
    "categoria": ("Gráfico de barras horizontais", "ranking",
                  "ranking alto, maior em cima, nome de cada categoria uma única vez"),
    "geo": ("Mapa", "mapa",
            "mapa pelo território, sempre com denominador (taxa, não só total bruto)"),
    "funil": ("Funil", "funil",
              "funil alto e estreito mostra onde vaza entre uma etapa e outra"),
    "relacao": ("Dispersão", "dispersao",
                "dispersão quase quadrada, nome em toda bolinha, leitura dos quatro lados"),
    "composicao": ("Rosca", "composicao",
                   "participação de cada parte no todo, percentual em toda fatia"),
    "detalhe": ("Tabela", "tabela",
                "tabela larga embaixo para conferir linha a linha"),
}


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.lower())
                   if not unicodedata.combining(c))


def coluna_sensivel(coluna: dict) -> bool:
    nome = _sem_acento(str(coluna.get("nome", "")))
    tipo = _sem_acento(str(coluna.get("tipo", "")))
    if coluna.get("lgpd") or tipo in ("cpf", "email", "telefone"):
        return True
    tokens = set(re.split(r"[^a-z0-9]+", nome))
    # token inteiro: "rg" não pode bloquear margem/carga/energia
    return any(s in tokens or (len(s) > 3 and s in nome) for s in SENSIVEIS)


# ------------------------------------------------------------------- portões
def perguntas_faltantes(p: dict) -> list[str]:
    """Sem confirmação não guia: devolve perguntas nomeadas, nunca chute."""
    faltas = []
    if not p.get("confirmado"):
        faltas.append("Confirmação do Gustavo: o inventário foi conferido e aprovado? (confirmado: true)")
    if not p.get("nicho_confirmado"):
        faltas.append("Qual é o nicho/segmento do negócio? (declarado, nunca adivinhado de nome de coluna)")
    if not p.get("personas"):
        faltas.append("Quem decide com este painel e qual decisão cada pessoa toma? (personas)")
    if not p.get("regras_negocio"):
        faltas.append("Quais são as regras de negócio declaradas? (meta, denominador, o que é 'uma venda')")
    if not p.get("tabelas"):
        faltas.append("Inventário de tabelas/colunas (estrutura e contagens, sem valores sensíveis)")
    if not p.get("empresa") or not p.get("projeto"):
        faltas.append("Empresa e nome do projeto")
    return faltas


# ------------------------------------------------------------- decisão abas
def sinais_dos_dados(p: dict) -> set[str]:
    sinais = set(p.get("sinais", []))
    for tab in p.get("tabelas", []):
        for col in tab.get("colunas", []):
            if coluna_sensivel(col):
                continue
            papel = _sem_acento(str(col.get("papel", "")))
            tipo = _sem_acento(str(col.get("tipo", "")))
            nome = _sem_acento(str(col.get("nome", "")))
            if tipo == "data" or papel == "data":
                sinais.add("tempo")
            if papel in ("dimensao", "categoria", "status"):
                sinais.add("categoria")
            if any(g in nome for g in ("uf", "cidade", "regiao", "estado", "bairro", "municipio")):
                sinais.add("geo")
            if any(f in nome for f in ("etapa", "fase", "status_funil", "conversao")):
                sinais.add("funil")
    return sinais


def decidir_abas(p: dict) -> list[dict]:
    """Abas por decisão/persona + sinais. Cada projeto é um projeto."""
    if p.get("abas_declaradas"):
        return p["abas_declaradas"]
    sinais = sinais_dos_dados(p)
    abas = [{"nome": "Visão executiva", "persona": p["personas"][0],
             "pergunta": "Como está o negócio e o que mudou?",
             "sinais": sorted({"tempo", "categoria"} & sinais) or ["categoria"]}]
    for persona in p["personas"][1:]:
        abas.append({"nome": f"Decisão — {persona}", "persona": persona,
                     "pergunta": f"O que {persona} precisa decidir?",
                     "sinais": sorted(sinais - {"tempo"})[:3] or ["categoria"]})
    if "geo" in sinais:
        abas.append({"nome": "Regiões", "persona": p["personas"][0],
                     "pergunta": "Onde acontece, com denominador comparável?",
                     "sinais": ["geo", "ranking"]})
    abas.append({"nome": "Detalhe e conferência", "persona": p["personas"][-1],
                 "pergunta": "Conferir linha a linha, sem sensível.",
                 "sinais": ["detalhe"]})
    return abas


def montar_quadrados(aba: dict, medidas: list[dict]) -> list[dict]:
    """Quadrados com coordenada na grade; KPI no topo, herói, apoio, tabela."""
    x0, y = MARGEM + SIDEBAR + GUTTER, TOPO
    largura_util = LARGURA - x0 - MARGEM
    quadrados, idx = [], 0

    def add(tipo, titulo, porque, medida=None):
        nonlocal idx
        idx += 1
        w, h = FORMATOS[tipo]
        quadrados.append({"id": f"Q{idx}", "tipo": tipo, "titulo": titulo,
                          "porque": porque, "medida": medida,
                          "largura": min(w, largura_util), "altura": h})

    for m in medidas[:4]:
        add("kpi", m["nome"], "KPI no topo: primeira leitura, com delta e base", m["nome"])
    sinais = [s for s in aba.get("sinais", []) if s in VISUAL_POR_SINAL]
    for sinal in sinais:
        visual, formato, porque = VISUAL_POR_SINAL[sinal]
        add(formato, f"{visual} — {aba['pergunta']}", porque,
            medidas[0]["nome"] if medidas else None)
    # posiciona: KPIs em fileira; demais em fluxo esquerda->direita, quebra linha
    cx, cy, altura_linha = x0, y, 0
    for q in quadrados:
        if cx + q["largura"] > LARGURA - MARGEM:
            cx, cy, altura_linha = x0, cy + altura_linha + GUTTER, 0
        q["x"], q["y"] = cx, cy
        cx += q["largura"] + GUTTER
        altura_linha = max(altura_linha, q["altura"])
        q["fora_da_grade"] = q["y"] + q["altura"] > ALTURA - MARGEM
    return quadrados


# ------------------------------------------------------------------ clique
# cada passo aponta o print pt-BR de onde apertar (render fiel, declarado)
def passos_clique(q: dict, cor: str) -> list[dict]:
    visual = q["titulo"].split(" — ")[0]
    return [
        {"texto": f"Agora clica no visual **{visual}** no painel **Visualizações**.",
         "print": "03-escolher-visual-anotado.svg"},
        {"texto": f"Agora arrasta a medida **{q['medida'] or '(medida declarada do projeto)'}** para a caixinha de valores.",
         "print": "04-arrastar-campos-anotado.svg"},
        {"texto": f"Clica no visual, abre **Formatar visual** e digita posição X **{q['x']}**, Y **{q['y']}**, largura **{q['largura']}**, altura **{q['altura']}**.",
         "print": "05-formatar-visual-anotado.svg"},
        {"texto": f"Escreve o título exatamente assim: “{q['titulo']}”.",
         "print": "05-formatar-visual-anotado.svg"},
        {"texto": f"Na cor da série, cola o código **{cor}**. Cantinho arredondado: raio 16. Rótulo de dados: ligado, sempre visível.",
         "print": "06-cor-personalizada-anotado.svg"},
        {"texto": "Legenda dentro do cartão, acima do gráfico, dizendo o que cada cor/forma significa. Se tiver meta/média declarada, coloca a linha tracejada em **Analisar**.",
         "print": "07-linha-meta-media-anotado.svg"},
        {"texto": f"Confira assim: quadrado em X {q['x']} Y {q['y']}, título-pergunta legível, número visível, nada cortado.",
         "print": "01-editor-geral-anotado.svg"},
    ]


PASSOS_PREPARACAO = [
    {"texto": "Agora abre o Power BI Desktop. Você vai ver **Arquivo, Página Inicial, Inserir, Modelagem, Exibir** no topo.",
     "print": "01-editor-geral-anotado.svg"},
    {"texto": "Clica em **Formatar página → Configurações da tela** e digita **1920 × 1080**.",
     "print": "02-tamanho-e-fundo-anotado.svg"},
    {"texto": "Em **Tela de fundo**, escolhe o background limpo do projeto, ajuste **Preencher**, transparência **0%**.",
     "print": "02-tamanho-e-fundo-anotado.svg"},
    {"texto": "Confere no painel **Dados** se tabelas e medidas do projeto estão lá. Coluna sensível (LGPD) não entra em visual nenhum.",
     "print": "10-campos-dados-anotado.svg"},
    {"texto": "Clica em **Inserir → Botões → Navegador → Navegador da página** para ligar as abas.",
     "print": "08-botoes-navegacao-anotado.svg"},
    {"texto": "Coloca os filtros principais como **Segmentação de dados**, com nome humano e seleção ativa visível.",
     "print": "09-filtro-segmentador-anotado.svg"},
    {"texto": "Confira assim: página 1920×1080, fundo certo, navegação e filtros no lugar, antes de qualquer gráfico.",
     "print": "01-editor-geral-anotado.svg"},
]

PASSOS_FINALIZACAO = [
    {"texto": "Agora clica em cada aba pelo navegador de páginas e confere: título-pergunta, legenda, rótulo e número visíveis em todo quadrado.",
     "print": "08-botoes-navegacao-anotado.svg"},
    {"texto": "Clica num gráfico e vê se os outros respondem (filtro cruzado). Se não responder, abre **Formatar → Interações** e liga.",
     "print": "05-formatar-visual-anotado.svg"},
    {"texto": "Confere os filtros: limpa tudo, aplica um de cada vez e vê se o número muda do jeito esperado pela regra declarada.",
     "print": "09-filtro-segmentador-anotado.svg"},
    {"texto": "Salva com **Arquivo → Salvar** e guarda uma cópia com a data no nome (versão).",
     "print": "01-editor-geral-anotado.svg"},
    {"texto": "Para publicar: **Página Inicial → Publicar**, escolhe o workspace combinado e espera terminar. RLS só vale publicado com papel configurado — confere com **Modelagem → Exibir como**.",
     "print": "01-editor-geral-anotado.svg"},
    {"texto": "Abre no celular e confere sem corte, ranking maior em cima, nome uma única vez. Achou divergência? Não publica fingindo certo: anota o quadrado e corrige.",
     "print": "01-editor-geral-anotado.svg"},
    {"texto": "Confira assim: todas as abas navegáveis, números batendo com a regra declarada, publicado e conferido no aparelho. Projeto finalizado.",
     "print": "01-editor-geral-anotado.svg"},
]


# ------------------------------------------------------------------- gerar
def gerar(p: dict, saida: Path, prints_dir: Path = PRINTS_PADRAO) -> dict:
    faltas = perguntas_faltantes(p)
    saida.mkdir(parents=True, exist_ok=True)
    if faltas:
        (saida / "PERGUNTAS-ANTES-DE-GUIAR.md").write_text(
            f"# {p.get('projeto', 'Projeto')} — entendendo, não guiar ainda\n\n"
            "Falta confirmar (nada foi adivinhado):\n\n" +
            "\n".join(f"- {f}" for f in faltas) + "\n", encoding="utf-8")
        return {"gerado": False, "perguntas": faltas}

    cor = (p.get("identidade") or {}).get("cor_principal", "#0071E3")
    medidas = p.get("medidas_dax", [])
    bloqueadas = [f"{t['nome']}.{c['nome']}" for t in p["tabelas"]
                  for c in t.get("colunas", []) if coluna_sensivel(c)]
    abas = []
    for aba in decidir_abas(p):
        sinais = [s for s in aba.get("sinais", []) if s in VISUAL_POR_SINAL]
        # KPI + uma fileira cabem na página; sinal excedente vira aba de
        # continuação nomeada, nunca quadrado fora da grade em silêncio
        partes = [sinais[i:i + 2] for i in range(0, len(sinais), 2)] or [[]]
        for j, parte in enumerate(partes):
            sub = {**aba, "sinais": parte}
            if j:
                sub["nome"] = f"{aba['nome']} (continuação {j + 1})"
            qs = montar_quadrados(sub, medidas if j == 0 else [])
            abas.append({**sub, "quadrados": qs})
    mapa = {"projeto": p["projeto"], "empresa": p["empresa"],
            "nicho_confirmado": p["nicho_confirmado"],
            "grade": {"largura": LARGURA, "altura": ALTURA,
                      "margem": MARGEM, "gutter": GUTTER},
            "abas": abas, "colunas_lgpd_bloqueadas": bloqueadas}
    (saida / "mapa-quadrados.json").write_text(
        json.dumps(mapa, ensure_ascii=False, indent=2), encoding="utf-8")
    (saida / "tema.json").write_text(json.dumps(
        {"cor_principal": cor, "identidade": p.get("identidade", {})},
        ensure_ascii=False, indent=2), encoding="utf-8")

    md = [f"# Guia offline — {p['empresa']} · {p['projeto']}",
          f"\nNicho confirmado: **{p['nicho_confirmado']}**. Um projeto, um guia: "
          "nada aqui veio de molde de outro projeto.\n",
          "## Regras de negócio declaradas\n" +
          "\n".join(f"- {r}" for r in p["regras_negocio"]),
          "\n## Modelo\n" + json.dumps(p.get("modelo", {"declarado": "ausente — declarar desenho"}),
                                        ensure_ascii=False, indent=2),
          "\n## Medidas DAX declaradas\n" +
          ("\n".join(f"- **{m['nome']}**: `{m.get('formula', 'fórmula não declarada — não inventar')}`"
                     f" — {m.get('leitura', '')}" for m in medidas)
           or "- Nenhuma medida declarada: ausência nomeada, não inventar."),
          f"\n## LGPD bloqueado (valor nunca inspecionado)\n" +
          ("\n".join(f"- {b}" for b in bloqueadas) or "- Nenhuma coluna sensível no inventário."),
          "\n## Começo: preparar a página (print de cada clique na pasta prints/ e no HTML)\n" +
          "\n".join(f"{i}. {x['texto']} [print: prints/{x['print']}]"
                    for i, x in enumerate(PASSOS_PREPARACAO, 1)) + "\n"]
    for aba in abas:
        md.append(f"\n## Aba: {aba['nome']}\nPersona: {aba['persona']} · "
                  f"Pergunta: {aba['pergunta']}\n")
        for q in aba["quadrados"]:
            md.append(f"### {q['id']} — {q['titulo']}\nPor quê aqui: {q['porque']}. "
                      f"Posição X {q['x']} Y {q['y']}, tamanho {q['largura']}×{q['altura']}.\n")
            md += [f"{i}. {x['texto']} [print: prints/{x['print']}]" for i, x in enumerate(passos_clique(q, cor), 1)]
            md.append("")
    md.append("\n## Fim: conferir, salvar e publicar\n" +
              "\n".join(f"{i}. {x['texto']} [print: prints/{x['print']}]"
                        for i, x in enumerate(PASSOS_FINALIZACAO, 1)))
    guia_md = "\n".join(md)
    (saida / "GUIA.md").write_text(guia_md, encoding="utf-8")

    # prints pt-BR + HTML autocontido: cada clique com print de onde apertar.
    # Imagem embutida UMA vez (dicionário JS); cada passo só referencia a chave.
    prints_saida = saida / "prints"
    prints_saida.mkdir(exist_ok=True)
    banco = {}
    if prints_dir.exists():
        for imagem in sorted(prints_dir.iterdir()):
            if imagem.suffix.lower() not in (".svg", ".png"):
                continue
            (prints_saida / imagem.name).write_bytes(imagem.read_bytes())
            mime = ("image/svg+xml" if imagem.suffix.lower() == ".svg"
                    else "image/png")
            banco[imagem.name] = f"data:{mime};base64," + base64.b64encode(
                imagem.read_bytes()).decode()

    def passo_html(i, x):
        return (f'<li class="passo"><p><strong>Passo {i}.</strong> '
                f'{html.escape(x["texto"]).replace("**", "")}</p>'
                f'<figure><img data-print="{x["print"]}" '
                f'alt="Onde clicar: {html.escape(x["print"])}">'
                f'<figcaption>Onde apertar — print em português '
                f'({html.escape(x["print"])}), render fiel, não é captura '
                f'do seu PC.</figcaption></figure></li>')

    secoes = [f"<h1>Guia completo — {html.escape(p['empresa'])} · "
              f"{html.escape(p['projeto'])}</h1>",
              f"<p>Nicho confirmado: <strong>{html.escape(p['nicho_confirmado'])}"
              "</strong>. Eu te guio do começo ao fim, um clique de cada vez. "
              "Este arquivo abre offline, sem internet e sem chat.</p>",
              "<h2>Começo: preparar a página</h2><ol>" +
              "".join(passo_html(i, x) for i, x in enumerate(PASSOS_PREPARACAO, 1)) +
              "</ol>"]
    for aba in abas:
        secoes.append(f"<h2>Aba: {html.escape(aba['nome'])}</h2>"
                      f"<p>Quem usa: {html.escape(str(aba['persona']))} · "
                      f"Pergunta: {html.escape(aba['pergunta'])}</p>")
        for q in aba["quadrados"]:
            secoes.append(
                f"<section class='quadrado'><h3>{q['id']} — "
                f"{html.escape(q['titulo'])}</h3><p>Por quê aqui: "
                f"{html.escape(q['porque'])}. Posição X {q['x']} Y {q['y']}, "
                f"tamanho {q['largura']}×{q['altura']}.</p><ol>" +
                "".join(passo_html(i, x)
                        for i, x in enumerate(passos_clique(q, cor), 1)) +
                "</ol></section>")
    secoes.append("<h2>Fim: conferir, salvar e publicar</h2><ol>" +
                  "".join(passo_html(i, x)
                          for i, x in enumerate(PASSOS_FINALIZACAO, 1)) + "</ol>")
    (saida / "GUIA.html").write_text(
        "<!DOCTYPE html><html lang=\"pt-BR\"><meta charset=\"utf-8\">"
        f"<title>Guia completo — {html.escape(p['projeto'])}</title>"
        "<style>body{font-family:system-ui;max-width:880px;margin:40px auto;"
        "padding:0 20px;line-height:1.6;color:#1d1d1f}"
        ".quadrado{border:1px solid #d2d2d7;border-radius:16px;padding:20px;"
        "margin:24px 0}.passo{margin:18px 0}figure{margin:10px 0}"
        "img{max-width:100%;border-radius:12px;border:1px solid #d2d2d7}"
        "figcaption{color:#6e6e73;font-size:14px}</style><body>" +
        "".join(secoes) +
        "<script>const PRINTS=" + json.dumps(banco) + ";"
        "document.querySelectorAll('img[data-print]').forEach(i=>{"
        "i.src=PRINTS[i.dataset.print]||''});</script></body></html>",
        encoding="utf-8")
    (saida / "FONTES.md").write_text(
        "# Fontes\n\nPrints: render fiel da interface do Power BI em português "
        "(pt-BR), nomes de menu conferidos na documentação oficial em "
        "português; não são captura do computador do Gustavo.\n"
        f"Identidade declarada do projeto: {json.dumps(p.get('identidade', {}), ensure_ascii=False)}\n",
        encoding="utf-8")
    hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:16]
              for f in sorted(saida.iterdir()) if f.is_file()}
    (saida / "CHECKPOINT.md").write_text(
        f"# Checkpoint — {p['projeto']}\n\nGerado offline pelo motor, sem chat. "
        f"Abas: {len(abas)} · Quadrados: {sum(len(a['quadrados']) for a in abas)} · "
        f"LGPD bloqueado: {len(bloqueadas)} coluna(s).\n\nHashes: "
        + json.dumps(hashes, indent=2) + "\n", encoding="utf-8")
    zip_path = saida.parent / f"{saida.name}-offline.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(saida.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(saida.parent))
    return {"gerado": True, "abas": len(abas),
            "quadrados": sum(len(a["quadrados"]) for a in abas),
            "lgpd_bloqueadas": bloqueadas, "zip": str(zip_path),
            "fora_da_grade": [q["id"] for a in abas for q in a["quadrados"]
                              if q["fora_da_grade"]]}


def carregar(caminho: Path) -> dict:
    texto = caminho.read_text(encoding="utf-8")
    if caminho.suffix in (".yaml", ".yml"):
        import yaml  # dependência já do motor
        return yaml.safe_load(texto)
    return json.loads(texto)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("projeto", type=Path, help="inventário confirmado .json/.yaml")
    ap.add_argument("--saida", type=Path, required=True)
    ap.add_argument("--prints", type=Path, default=PRINTS_PADRAO)
    args = ap.parse_args(argv)
    resultado = gerar(carregar(args.projeto), args.saida, args.prints)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    return 0 if resultado["gerado"] else 2


if __name__ == "__main__":
    sys.exit(main())
