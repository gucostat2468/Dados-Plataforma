import html
from datetime import datetime
from pathlib import Path

LARG_CARD = 270
MARGEM_X = 40
MARGEM_Y = 50
GAP_H = 120
GAP_V = 36
H_HDR = 36
H_COL = 24
MAX_COLS = 12


def _altura_card(n_cols: int) -> int:
    vis = min(n_cols, MAX_COLS)
    extra = H_COL if n_cols > MAX_COLS else 0
    return H_HDR + vis * H_COL + extra + 8


def gerar_diagrama_e_dax(
    nome_banco: str,
    gold_info: dict,
    reconciliacao: dict,
    pasta_gold: Path,
) -> Path:
    tabelas = gold_info["tabelas"]
    rels = gold_info["relacionamentos"]
    fatos = sorted(k for k, v in tabelas.items() if v["tipo"] == "FATO")
    dims = sorted(k for k, v in tabelas.items() if v["tipo"] == "DIM")
    dims_esq, dims_dir = dims[0::2], dims[1::2]

    def h_col(nomes):
        if not nomes:
            return 0
        return sum(_altura_card(len(tabelas[n]["colunas"])) for n in nomes) + GAP_V * (len(nomes) - 1)

    h_e, h_c, h_d = h_col(dims_esq), h_col(fatos), h_col(dims_dir)
    h_max = max(h_e, h_c, h_d, 280)
    total_h = h_max + 2 * MARGEM_Y
    total_w = MARGEM_X * 2 + LARG_CARD * 3 + GAP_H * 2

    pos = {}

    def posicionar(nomes, x, h_tot):
        y = MARGEM_Y + (h_max - h_tot) // 2
        for n in nomes:
            h = _altura_card(len(tabelas[n]["colunas"]))
            pos[n] = {"x": x, "y": y, "h": h, "cols": tabelas[n]["colunas"]}
            y += h + GAP_V

    posicionar(dims_esq, MARGEM_X, h_e)
    posicionar(fatos, MARGEM_X + LARG_CARD + GAP_H, h_c)
    posicionar(dims_dir, MARGEM_X + (LARG_CARD + GAP_H) * 2, h_d)

    svg_edges = []
    for r in rels:
        fn, dn, cf, cd = r["fato"], r["dim"], r["coluna_fato"], r["coluna_dim"]
        if fn not in pos or dn not in pos:
            continue
        pf, pd_p = pos[fn], pos[dn]
        cor = "#107C10" if r.get("orfaos", 0) == 0 else "#D13438"
        iy_f = min(pf["cols"].index(cf), MAX_COLS - 1) if cf in pf["cols"] else 0
        iy_d = min(pd_p["cols"].index(cd), MAX_COLS - 1) if cd in pd_p["cols"] else 0
        y1 = pf["y"] + H_HDR + iy_f * H_COL + H_COL // 2
        y2 = pd_p["y"] + H_HDR + iy_d * H_COL + H_COL // 2
        if pd_p["x"] < pf["x"]:
            x1, x2 = pf["x"], pd_p["x"] + LARG_CARD
            lf_x, ld_x = x1 - 14, x2 + 10
        else:
            x1, x2 = pf["x"] + LARG_CARD, pd_p["x"]
            lf_x, ld_x = x1 + 10, x2 - 14
        xm = (x1 + x2) / 2
        d_path = f"M {x2},{y2} L {x1},{y1}" if y1 == y2 else f"M {x2},{y2} L {xm},{y2} L {xm},{y1} L {x1},{y1}"
        svg_edges.append(
            f'<g class="rel-edge" data-fato="{html.escape(fn)}" data-dim="{html.escape(dn)}" data-col="{html.escape(cf)}" data-orfaos="{r.get("orfaos", 0)}">'
            f'<path d="{d_path}" stroke="{cor}" stroke-width="2.2" fill="none" marker-end="url(#arrow-ok)"/>'
            f'<text x="{lf_x}" y="{y1 - 4}" font-size="12" font-weight="bold" fill="{cor}">*</text>'
            f'<text x="{ld_x}" y="{y2 - 4}" font-size="11" font-weight="bold" fill="{cor}">1</text>'
            f'</g>'
        )

    svg_cards = []
    for nome, p in pos.items():
        meta = tabelas[nome]
        x, y, h = p["x"], p["y"], p["h"]
        hdr_bg = "#1F3864" if meta["tipo"] == "FATO" else "#0F6CBD"
        partes = [
            f'<g class="table-card" data-table="{html.escape(nome)}" style="cursor:pointer;">',
            f'<rect class="card-bg" x="{x}" y="{y}" rx="6" width="{LARG_CARD}" height="{h}" fill="#FFFFFF" stroke="#605E5C" stroke-width="1"/>',
            f'<path d="M {x},{y+6} Q {x},{y} {x+6},{y} L {x+LARG_CARD-6},{y} Q {x+LARG_CARD},{y} {x+LARG_CARD},{y+6} L {x+LARG_CARD},{y+H_HDR} L {x},{y+H_HDR} Z" fill="{hdr_bg}"/>',
            f'<text x="{x+12}" y="{y+22}" fill="#FFFFFF" font-size="13" font-weight="600">{html.escape(nome)}</text>',
            f'<text x="{x+LARG_CARD-12}" y="{y+22}" fill="#FFFFFF" font-size="11" text-anchor="end">{meta["linhas"]:,} linhas</text>'.replace(",", "."),
        ]
        for idx, col in enumerate(meta["colunas"][:MAX_COLS]):
            yc = y + H_HDR + idx * H_COL
            bg = "#FAFAFA" if idx % 2 == 1 else "#FFFFFF"
            is_pk = col == meta["pk"]
            is_fk = (not is_pk) and col.startswith("sk_") and meta["tipo"] == "FATO"
            ico = "🔑" if is_pk else ("🔗" if is_fk else "")
            partes.append(f'<rect x="{x+1}" y="{yc}" width="{LARG_CARD-2}" height="{H_COL}" fill="{bg}"/>')
            partes.append(f'<text x="{x+12}" y="{yc+16}" font-size="11" font-weight="{"bold" if is_pk else "normal"}" fill="#201F1E">{html.escape(col)}</text>')
            if ico:
                partes.append(f'<text x="{x+LARG_CARD-12}" y="{yc+16}" text-anchor="end" font-size="11">{ico}</text>')
        if len(meta["colunas"]) > MAX_COLS:
            yc = y + H_HDR + MAX_COLS * H_COL
            partes.append(f'<text x="{x+12}" y="{yc+16}" font-size="10" font-style="italic" fill="#605E5C">+ {len(meta["colunas"]) - MAX_COLS} colunas…</text>')
        partes.append("</g>")
        svg_cards.append("\n".join(partes))

    svg = f"""<svg id="erd-svg" viewBox="0 0 {total_w} {total_h}" width="100%" height="auto" xmlns="http://www.w3.org/2000/svg" style="background:#FFF;border:1px solid #E1DFDD;border-radius:8px;">
  <defs>
    <marker id="arrow-ok" markerWidth="10" markerHeight="10" refX="9" refY="3" orient="auto"><path d="M0,0 L0,6 L9,3 z" fill="#107C10"/></marker>
  </defs>
  <g id="viewport">
    {"".join(svg_edges)}
    {"".join(svg_cards)}
  </g>
</svg>"""

    from motor_lake.dicionario_dax import escrever_dicionario, montar_catalogo_sql
    catalogo = montar_catalogo_sql(nome_banco, gold_info)
    escrever_dicionario(catalogo, pasta_gold, nome_banco,
                        modelo={t: list(m.get("colunas") or [])
                                for t, m in tabelas.items()})
    familias = sorted({m["familia"] for m in catalogo["medidas"]})
    dax_html = "".join(
        f'<div class="dax-card{" sugestao" if m["status"] != "oficial" else ""}" '
        f'data-familia="{html.escape(m["familia"], quote=True)}" '
        f'data-busca="{html.escape((m["nome"] + " " + m["responde"] + " " + m["dax"]).lower(), quote=True)}">'
        f'<div class="dax-familia">{html.escape(m["familia"])}'
        f'{" · ⚠️ sugestão a confirmar" if m["status"] != "oficial" else ""}</div>'
        f'<div class="dax-head"><strong>{html.escape(m["nome"])}</strong>'
        f'<button onclick="copiar({i}, this)">📋 Copiar DAX</button></div>'
        f'<p><b>Responde:</b> {html.escape(m["responde"])}</p>'
        f'<pre id="dax-{i}">{html.escape(m["dax"])}</pre>'
        f'<p class="nota"><b>Formato:</b> {html.escape(m["formato"])} · <b>Depende de:</b> {html.escape(m["dependencias"])} · <b>Quem pede:</b> {html.escape(m.get("persona") or "Diretoria")}</p>'
        f'<p class="nota"><b>Exemplo:</b> {html.escape(m["exemplo"])}</p>'
        f'<p class="nota"><b>Cuidado:</b> {html.escape(m["armadilha"])}</p></div>'
        for i, m in enumerate(catalogo["medidas"])
    )
    opcoes_familia = "".join(f"<option>{html.escape(f)}</option>" for f in familias)

    selo_cls = "selo-ok" if reconciliacao["aprovado"] else "selo-err"
    selo_txt = (
        f"✅ Reconciliacao aprovada por chave, atributos e Parquet (Silver = Gold = Parquet) · Divergência R$ {reconciliacao['divergencia_max']:.2f} · {reconciliacao['total_orfaos']} órfãos"
        if reconciliacao["aprovado"]
        else f"❌ Divergência detectada ({reconciliacao['divergencia_max']})"
    )

    doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8"/>
  <title>Star Schema PostgreSQL — {html.escape(nome_banco)}</title>
  <style>
    body {{ font-family: "Segoe UI", Arial, sans-serif; margin: 24px; background: #FAF9F8; color: #201F1E; }}
    header, section {{ background: #FFF; border: 1px solid #E1DFDD; border-radius: 10px; padding: 18px 22px; margin-bottom: 18px; }}
    h1 {{ margin: 0 0 8px; color: #1F3864; font-size: 22px; }}
    .selo {{ display: inline-block; padding: 6px 12px; border-radius: 6px; font-size: 12px; font-weight: 700; margin-bottom: 10px; }}
    .selo-ok {{ background: #E6F4EA; color: #137333; border: 1px solid #B7DFC1; }}
    .selo-err {{ background: #FCE8E6; color: #C5221F; border: 1px solid #F5C2C0; }}
    .dax-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }}
    .dax-card {{ border: 1px solid #E1DFDD; border-radius: 8px; padding: 12px; background: #FAFAFA; }}
    .dax-head {{ display: flex; justify-content: space-between; align-items: center; }}
    button {{ background: #1F3864; color: #FFF; border: none; border-radius: 5px; padding: 5px 10px; cursor: pointer; font-size: 11px; font-weight: 600; }}
    pre {{ background: #F3F2F1; padding: 10px; border-radius: 6px; font-size: 12px; overflow-x: auto; }}
    .dax-familia {{ font-size: 11px; font-weight: 700; text-transform: uppercase; color: #2E7D7A; }}
    .dax-card.sugestao {{ border-left: 5px solid #F0B429; }}
    .nota {{ color: #605E5C; font-size: 12px; }}
    .barra {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 12px; }}
    .barra input, .barra select {{ font: inherit; padding: 7px 10px; border: 1px solid #C8C6C4; border-radius: 6px; }}
  </style>
</head>
<body>
  <header>
    <h1>⭐ Star Schema PostgreSQL — {html.escape(nome_banco)}</h1>
    <div class="selo {selo_cls}">{html.escape(selo_txt)}</div>
    <div style="font-size:13px;color:#605E5C;">Gerado em {datetime.now().strftime("%d/%m/%Y %H:%M")} · {len(fatos)} FATO(s) · {len(dims)} DIM(s) · {len(rels)} relacionamento(s) · Pasta Parquet: <code>datalake_sql/{html.escape(nome_banco)}/02_gold/modelo/</code></div>
  </header>
  <section>{svg}</section>
  <section><h2>Dicionário DAX completo</h2>
    <p>{catalogo["oficiais"]} medidas oficiais geradas do modelo publicado. Também em
    <code>{html.escape(nome_banco)}_dicionario_dax.md</code> e <code>{html.escape(nome_banco)}_medidas.dax</code>, nesta pasta.</p>
    <div class="barra"><label>Buscar: <input id="dax-busca" type="search" placeholder="ex.: participação, ano anterior"></label>
    <label>Família: <select id="dax-familia"><option value="">Todas</option>{opcoes_familia}</select></label>
    <span class="nota" id="dax-contagem"></span></div>
    <div class="dax-grid">{dax_html}</div></section>
  <script>
    function copiar(i, btn) {{
      navigator.clipboard.writeText(document.getElementById("dax-" + i).textContent).then(() => {{
        btn.textContent = "✅ Copiado!";
        setTimeout(() => btn.textContent = "📋 Copiar DAX", 1500);
      }});
    }}
    function filtrarDax() {{
      const termo = document.getElementById("dax-busca").value.trim().toLowerCase();
      const familia = document.getElementById("dax-familia").value;
      let visiveis = 0;
      document.querySelectorAll(".dax-card").forEach(card => {{
        const mostra = (!familia || card.dataset.familia === familia) &&
          (!termo || card.dataset.busca.includes(termo));
        card.hidden = !mostra;
        if (mostra) visiveis++;
      }});
      document.getElementById("dax-contagem").textContent = visiveis + " medida(s)";
    }}
    document.getElementById("dax-busca").addEventListener("input", filtrarDax);
    document.getElementById("dax-familia").addEventListener("change", filtrarDax);
    filtrarDax();
  </script>
</body>
</html>
"""
    dest = pasta_gold / "star_schema.html"
    dest.write_text(doc, encoding="utf-8")
    return dest
