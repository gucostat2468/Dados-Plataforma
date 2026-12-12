import html
from datetime import datetime
from pathlib import Path

from motor.catalogo import InfoTabela, eh_coluna_lgpd
from motor.silver_sql import normalizar_nome

DESCRICOES_PADRAO = {
    "sk_id": "Chave substituta única (Surrogate Key) de cada linha da tabela Fato.",
    "sk_tempo": "Chave de ligação com a dim_calendario no formato AAAAMMDD (-1 = data não informada).",
    "data": "Data completa do calendário (DD/MM/AAAA).",
    "ano": "Ano numérico (ex.: 2026).",
    "trimestre": "Trimestre do ano (1 a 4).",
    "mes": "Mês numérico (1 a 12).",
    "ano_mes": "Ano e mês no formato AAAA-MM para gráficos mensais.",
    "dia": "Dia do mês (1 a 31).",
    "dia_semana_num": "Dia da semana ISO (1 = Segunda até 7 = Domingo).",
    "status_data": "Indica se a data é válida ou se pertence à linha padrão 'Data não informada' (-1).",
    "valor_bruto": "Valor bruto monetário padronizado em R$ (sem descontos).",
    "valor_liquido": "Valor líquido monetário calculado por regra de negócio.",
    "valor_venda": "Valor monetário da venda em R$.",
    "desconto": "Valor de desconto concedido na transação.",
    "quantidade": "Quantidade de itens/unidades movimentadas.",
    "status": "Situação atual do registro/pedido.",
    "cidade": "Cidade padronizada (sem espaços extras).",
    "estado": "Sigla do estado (UF) padronizada em maiúsculas.",
    "categoria": "Categoria de negócio para agrupamento analítico.",
    "marca": "Marca comercial do item/produto.",
}


def _descrever_coluna(nome_tab: str, tipo_tab: str, col: str, pk_tab: str | list[str], fks_tab: dict[str, str]) -> tuple[str, str]:
    """Retorna (papel, descricao_humana) de uma coluna na camada Gold."""
    pks = set(pk_tab) if isinstance(pk_tab, (list, tuple, set)) else {pk_tab}
    if col in pks:
        papel = "PK"
        if col.startswith("sk_"):
            return papel, f"Chave primária substituta (Surrogate Key) da tabela {nome_tab} usada nos relacionamentos do Power BI."
        return papel, f"Chave primária da tabela {nome_tab}."
    if col in fks_tab:
        if tipo_tab == "TABELA":
            return "Chave relacionada", f"Relaciona {nome_tab}.{col} com {fks_tab[col]}; confirme a cardinalidade no modelo de consumo."
        return "FK", f"Chave estrangeira ligada à dimensão {fks_tab[col]} (padrão Kimball: -1 representa 'Não informado')."
    if col in DESCRICOES_PADRAO:
        return "Atributo" if tipo_tab in {"DIM", "TABELA"} else "Métrica / Atributo", DESCRICOES_PADRAO[col]
    if col.startswith("id_"):
        return "Chave Natural", f"Identificador original vindo do sistema de origem ({col})."
    if any(p in col for p in ("valor", "preco", "receita", "custo", "salario", "frete", "mrr", "lucro", "bonus")):
        return "Métrica (R$)", f"Valor monetário padronizado ({col.replace('_', ' ')})."
    if any(p in col for p in ("data", "dt_", "atualizado", "criado")):
        return "Data / Hora", f"Carimbo temporal padronizado ({col.replace('_', ' ')})."
    papel = "Atributo" if tipo_tab in {"DIM", "TABELA"} else "Métrica / Atributo"
    return papel, f"Campo de dados '{col.replace('_', ' ')}' da tabela {nome_tab}."


def _montar_catalogo_estruturado(
    nome_banco: str,
    infos_origem: list[InfoTabela],
    resumos_silver: list[dict],
    gold_info: dict,
) -> dict:
    """Consolida metadados de Origem, Silver (regras/quarentena) e Gold em estrutura única."""
    mapa_silver = {r["tabela"]: r for r in resumos_silver}
    mapa_tipos_origem: dict[str, dict[str, str]] = {}
    colunas_lgpd_removidas: list[dict] = []

    for info in infos_origem:
        t_norm = normalizar_nome(info.nome)
        mapa_tipos_origem[t_norm] = {normalizar_nome(c.nome): c.tipo_sql for c in info.colunas}
        for c in info.colunas:
            if c.eh_lgpd or eh_coluna_lgpd(c.nome):
                colunas_lgpd_removidas.append({
                    "tabela_origem": info.nome,
                    "coluna": c.nome,
                    "tipo_sql": c.tipo_sql,
                    "tratamento": "Mantida apenas na Silver (acesso restrito); excluída da Gold e do Parquet (LGPD).",
                })

    fks_por_fato: dict[str, dict[str, str]] = {}
    for rel in gold_info["relacionamentos"]:
        fks_por_fato.setdefault(rel["fato"], {})[rel["coluna_fato"]] = f"{rel['dim']}.{rel['coluna_dim']}"

    tabelas_doc = []
    colunas_doc = []

    for nome_tab, meta in gold_info["tabelas"].items():
        origem_str = meta.get("origem", "-")
        tab_sil = origem_str.split(".", 1)[-1] if "." in origem_str else ""
        res_sil = mapa_silver.get(tab_sil, {})
        regra_neg = res_sil.get("regra_negocio") or "Padronização automática (Silver)"
        if nome_tab == "dim_calendario":
            desc_tab = "Dimensão de calendário contínua gerada automaticamente para inteligência de tempo no Power BI (+ linha -1)."
        elif meta["tipo"] == "DIM":
            desc_tab = f"Dimensão descritiva originada de {origem_str} com chave substituta {meta['pk']} e linha -1 ('Não informado')."
        elif meta["tipo"] == "FATO":
            desc_tab = f"Tabela Fato analítica originada de {origem_str} com integridade referencial garantida (0 órfãos)."
        else:
            desc_tab = f"Tabela relacional originada de {origem_str}, preservada na Gold sem classificação como fato ou dimensão."
        desc_tab = meta.get("descricao") or desc_tab
        regra_neg = meta.get("regra_negocio") or regra_neg
        if meta.get("grao"):
            desc_tab = f"{desc_tab} Grao declarado: {meta['grao']}"

        tabelas_doc.append({
            "tabela": nome_tab,
            "tipo": meta["tipo"],
            "linhas": int(meta["linhas"]),
            "qtd_colunas": len(meta["colunas"]),
            "pk": ", ".join(map(str, meta["pk"])) if isinstance(meta["pk"], (list, tuple)) else str(meta["pk"]),
            "origem": origem_str,
            "regra_negocio": regra_neg,
            "quarentena": int(res_sil.get("linhas_quarentena", 0)),
            "descricao": desc_tab,
        })

        tipos_orig_tab = mapa_tipos_origem.get(tab_sil, {})
        fks_tab = fks_por_fato.get(nome_tab, {})
        metadados_col = meta.get("metadados_colunas") or {}
        for col in meta["colunas"]:
            papel, desc_col = _descrever_coluna(nome_tab, meta["tipo"], col, meta["pk"], fks_tab)
            declarado = metadados_col.get(normalizar_nome(col), {})
            if declarado:
                papel = str(declarado.get("uso_analitico", papel)).replace("_", " ").title()
                desc_col = str(declarado.get("descricao", desc_col))
                desc_col += (f" Semantica: {declarado.get('semantica')}. "
                             f"Uso analitico: {declarado.get('uso_analitico')}.")
            tipo_dado = "bigint (SK)" if col.startswith("sk_") else tipos_orig_tab.get(col, "padronizado (SQL)")
            colunas_doc.append({
                "tabela": nome_tab,
                "tipo_tabela": meta["tipo"],
                "coluna": col,
                "papel": papel,
                "tipo_dado": tipo_dado,
                "origem": origem_str,
                "descricao": desc_col,
            })

    return {
        "banco": nome_banco,
        "modelo_analitico": gold_info.get("modelo_analitico", "estrela"),
        "gerado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "tabelas": tabelas_doc,
        "colunas": colunas_doc,
        "relacionamentos": gold_info["relacionamentos"],
        "lgpd": colunas_lgpd_removidas,
    }


def _escrever_markdown(cat: dict, dest: Path) -> Path:
    linhas = [
        f"# Dicionário de Dados — {cat['banco']}",
        "",
        f"> Gerado automaticamente em **{cat['gerado_em']}** · Camada Gold ({cat['modelo_analitico']} + Parquet).",
        "",
        "## 1. Visão Geral das Tabelas",
        "",
        "| Tabela | Tipo | Linhas | Colunas | Chave (PK) | Origem | Regra Aplicada | Descrição |",
        "| :--- | :---: | ---: | ---: | :--- | :--- | :--- | :--- |",
    ]
    for t in cat["tabelas"]:
        linhas.append(
            f"| `{t['tabela']}` | **{t['tipo']}** | {t['linhas']:,} | {t['qtd_colunas']} | `{t['pk']}` | `{t['origem']}` | {t['regra_negocio']} | {t['descricao']} |".replace(",", ".")
        )

    linhas += ["", "## 2. Catálogo Completo de Colunas", ""]
    for t in cat["tabelas"]:
        linhas += [
            f"### `{t['tabela']}` ({t['tipo']})",
            f"_{t['descricao']}_",
            "",
            "| Coluna | Papel | Tipo | Descrição |",
            "| :--- | :---: | :--- | :--- |",
        ]
        for c in cat["colunas"]:
            if c["tabela"] == t["tabela"]:
                linhas.append(f"| `{c['coluna']}` | {c['papel']} | `{c['tipo_dado']}` | {c['descricao']} |")
        linhas.append("")

    linhas += [
        "## 3. Relacionamentos (Power BI)",
        "",
        "| Tabela Fato | Coluna FK | → | Dimensão | Coluna PK | Órfãos |",
        "| :--- | :--- | :---: | :--- | :--- | ---: |",
    ]
    for r in cat["relacionamentos"]:
        linhas.append(f"| `{r['fato']}` | `{r['coluna_fato']}` | → | `{r['dim']}` | `{r['coluna_dim']}` | {r.get('orfaos', 0)} |")

    if cat["lgpd"]:
        linhas += [
            "",
            "## 4. Proteção LGPD (Colunas Sensíveis Isoladas)",
            "",
            "| Tabela de Origem | Coluna Sensível | Tipo | Tratamento Aplicado |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for lg in cat["lgpd"]:
            linhas.append(f"| `{lg['tabela_origem']}` | `{lg['coluna']}` | `{lg['tipo_sql']}` | {lg['tratamento']} |")

    dest.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return dest


def _escrever_html(cat: dict, dest: Path) -> Path:
    linhas_tab = "".join(
        f"<tr>"
        f"<td><strong>{html.escape(t['tabela'])}</strong></td>"
        f"<td><span class='badge badge-{html.escape(str(t['tipo']).lower(), quote=True)}'>{html.escape(str(t['tipo']))}</span></td>"
        f"<td class='num'>{t['linhas']:,}</td>".replace(",", ".")
        + f"<td class='num'>{t['qtd_colunas']}</td>"
        f"<td><code>{html.escape(t['pk'])}</code></td>"
        f"<td><code>{html.escape(t['origem'])}</code></td>"
        f"<td>{html.escape(t['regra_negocio'])}</td>"
        f"<td>{html.escape(t['descricao'])}</td>"
        f"</tr>"
        for t in cat["tabelas"]
    )

    linhas_col = "".join(
        f'<tr class="col-row" data-tab="{html.escape(c["tabela"], quote=True)}" data-papel="{html.escape(c["papel"], quote=True)}">'
        f"<td><strong>{html.escape(c['tabela'])}</strong></td>"
        f"<td><code>{html.escape(c['coluna'])}</code></td>"
        f"<td><span class='badge badge-papel'>{html.escape(c['papel'])}</span></td>"
        f"<td><code>{html.escape(c['tipo_dado'])}</code></td>"
        f"<td>{html.escape(c['descricao'])}</td>"
        f"</tr>"
        for c in cat["colunas"]
    )

    linhas_rel = "".join(
        f"<tr><td><code>{html.escape(r['fato'])}.{html.escape(r['coluna_fato'])}</code></td>"
        f"<td><code>{html.escape(r['dim'])}.{html.escape(r['coluna_dim'])}</code></td>"
        f"<td>Relação declarada</td><td>{r.get('orfaos', 0) or 0} sem correspondência</td></tr>"
        for r in cat["relacionamentos"]
    ) or "<tr><td colspan='4'>Nenhuma relação foi identificada.</td></tr>"

    sec_lgpd = ""
    if cat["lgpd"]:
        rows_lg = "".join(
            f"<tr><td><code>{html.escape(x['tabela_origem'])}</code></td>"
            f"<td><code>{html.escape(x['coluna'])}</code></td>"
            f"<td>{html.escape(x['tratamento'])}</td></tr>"
            for x in cat["lgpd"]
        )
        sec_lgpd = f"""
        <section>
          <h2>🛡️ Proteção LGPD — Colunas Sensíveis Isoladas</h2>
          <table>
            <thead><tr><th>Tabela de Origem</th><th>Coluna</th><th>Tratamento</th></tr></thead>
            <tbody>{rows_lg}</tbody>
          </table>
        </section>"""

    opts_tab = "".join(f'<option value="{html.escape(t["tabela"], quote=True)}">{html.escape(t["tabela"])} ({html.escape(str(t["tipo"]))})</option>' for t in cat["tabelas"])

    doc = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>Dicionário de Dados — {html.escape(cat['banco'])}</title>
  <style>
    body {{ font-family: "Segoe UI", system-ui, sans-serif; margin: 24px; background: #F8FAFC; color: #0F172A; }}
    header, section {{ background: #FFF; border: 1px solid #E2E8F0; border-radius: 12px; padding: 20px 24px; margin-bottom: 18px; box-shadow: 0 1px 3px rgba(0,0,0,0.04); }}
    h1 {{ margin: 0 0 6px; color: #1F3864; font-size: 22px; }}
    h2 {{ margin: 0 0 12px; color: #1F3864; font-size: 16px; }}
    .meta {{ color: #64748B; font-size: 13px; }}
    .filtros {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }}
    input, select {{ padding: 8px 12px; border: 1px solid #CBD5E1; border-radius: 8px; font-size: 13px; }}
    input {{ min-width: 280px; flex: 1; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ border-bottom: 1px solid #E2E8F0; padding: 9px 10px; text-align: left; vertical-align: top; }}
    th {{ background: #1F3864; color: #FFF; font-weight: 600; }}
    tr:hover td {{ background: #F1F5F9; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    code {{ background: #F1F5F9; padding: 2px 6px; border-radius: 4px; font-size: 12px; color: #0F172A; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 99px; font-size: 11px; font-weight: 700; }}
    .badge-fato {{ background: #DCFCE7; color: #166534; }}
    .badge-dim {{ background: #DBEAFE; color: #1E40AF; }}
    .badge-papel {{ background: #F1F5F9; color: #334155; }}
  </style>
</head>
<body>
  <header>
    <h1>📖 Dicionário de Dados — {html.escape(cat['banco'])}</h1>
    <div class="meta">Gerado em {html.escape(str(cat['gerado_em']))} · {len(cat['tabelas'])} tabelas Gold · {len(cat['colunas'])} colunas documentadas · {len(cat['relacionamentos'])} relacionamentos</div>
  </header>

  <section>
    <h2>1. Tabelas do Modelo (Camada Gold / Power BI)</h2>
    <table>
      <thead><tr><th>Tabela</th><th>Tipo</th><th class="num">Linhas</th><th class="num">Colunas</th><th>PK</th><th>Origem</th><th>Regra Aplicada</th><th>Descrição</th></tr></thead>
      <tbody>{linhas_tab}</tbody>
    </table>
  </section>

  <section>
    <h2>2. Catálogo Pesquisável de Colunas</h2>
    <div class="filtros">
      <input id="busca" type="text" placeholder="🔎 Buscar por nome da coluna, tabela ou descrição..." oninput="filtrar()"/>
      <select id="filtroTab" onchange="filtrar()">
        <option value="">Todas as tabelas</option>
        {opts_tab}
      </select>
    </div>
    <table>
      <thead><tr><th>Tabela</th><th>Coluna</th><th>Papel</th><th>Tipo</th><th>O que significa</th></tr></thead>
      <tbody id="tbodyCols">{linhas_col}</tbody>
    </table>
  </section>

  <section>
    <h2>3. Relações entre as tabelas Gold</h2>
    <table>
      <thead><tr><th>Tabela e coluna de origem</th><th>Tabela e coluna relacionada</th><th>Tipo</th><th>Sem correspondência</th></tr></thead>
      <tbody>{linhas_rel}</tbody>
    </table>
  </section>
  {sec_lgpd}

  <script>
    function filtrar() {{
      const q = document.getElementById("busca").value.trim().toLowerCase();
      const tab = document.getElementById("filtroTab").value;
      document.querySelectorAll(".col-row").forEach(tr => {{
        const okTab = !tab || tr.dataset.tab === tab;
        const okTxt = !q || tr.textContent.toLowerCase().includes(q);
        tr.style.display = (okTab && okTxt) ? "" : "none";
      }});
    }}
  </script>
</body>
</html>
"""
    dest.write_text(doc, encoding="utf-8")
    return dest


def _impressao(ws, titulo):
    """Mesmo padrão dos demais relatórios: A4 paisagem, cabe na largura, rodapé."""
    ws.hide_gridlines(2)
    ws.set_landscape()
    ws.set_paper(9)  # A4
    ws.fit_to_pages(1, 0)
    ws.set_margins(0.35, 0.35, 0.5, 0.5)
    ws.repeat_rows(0, 3)
    ws.set_header(f"&L&\"Calibri,Bold\"&10&K1F3864{titulo}")
    ws.set_footer("&L&\"Calibri\"&9&K595959Plataforma de Dados"
                  "&C&\"Calibri\"&9&K595959Dicionário de dados"
                  "&R&\"Calibri\"&9&K595959Página &P de &N")

def _escrever_excel(cat: dict, dest: Path) -> Path | None:
    try:
        import xlsxwriter
    except ImportError:
        return None

    wb = xlsxwriter.Workbook(str(dest), {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True})
    f = wb.add_format
    f_tit = f({"bold": True, "font_size": 15, "font_color": "#FFFFFF", "bg_color": "#1F3864", "valign": "vcenter", "indent": 1})
    f_sub = f({"italic": True, "font_size": 10, "font_color": "#1F3864", "bg_color": "#D9E1F2", "valign": "vcenter", "indent": 1})
    f_cab = f({"bold": True, "font_size": 10, "font_color": "#FFFFFF", "bg_color": "#1F3864", "border": 1, "border_color": "#D9D9D9", "align": "center", "valign": "vcenter"})
    f_txt = f({"font_size": 10, "border": 1, "border_color": "#D9D9D9", "valign": "vcenter", "text_wrap": True})
    f_txt_z = f({"font_size": 10, "border": 1, "border_color": "#D9D9D9", "valign": "vcenter", "text_wrap": True, "bg_color": "#F2F2F2"})
    f_int = f({"font_size": 10, "border": 1, "border_color": "#D9D9D9", "valign": "vcenter", "num_format": "[$-416]#,##0"})
    f_int_z = f({"font_size": 10, "border": 1, "border_color": "#D9D9D9", "valign": "vcenter", "num_format": "[$-416]#,##0", "bg_color": "#F2F2F2"})

    # Aba 1: Tabelas
    ws1 = wb.add_worksheet("1. Tabelas")
    _impressao(ws1, "Dicionário de dados — Tabelas")
    ws1.merge_range("A1:H1", f"DICIONÁRIO DE DADOS — {cat['banco']}", f_tit)
    ws1.set_row(0, 30)
    ws1.merge_range("A2:H2", f"Gerado em {cat['gerado_em']} · Camada Gold (PostgreSQL + Parquet Power BI)", f_sub)
    ws1.set_row(1, 20)
    h1 = ["Tabela", "Tipo", "Linhas", "Colunas", "Chave (PK)", "Origem", "Regra Aplicada", "Descrição"]
    for j, h_t in enumerate(h1):
        ws1.write(3, j, h_t, f_cab)
    ws1.set_row(3, 26)
    for i, t in enumerate(cat["tabelas"], start=1):
        z = i % 2 == 0
        ft, fi = (f_txt_z, f_int_z) if z else (f_txt, f_int)
        ws1.write_string(3 + i, 0, t["tabela"], ft)
        ws1.write_string(3 + i, 1, t["tipo"], ft)
        ws1.write_number(3 + i, 2, t["linhas"], fi)
        ws1.write_number(3 + i, 3, t["qtd_colunas"], fi)
        ws1.write_string(3 + i, 4, t["pk"], ft)
        ws1.write_string(3 + i, 5, t["origem"], ft)
        ws1.write_string(3 + i, 6, t["regra_negocio"], ft)
        ws1.write_string(3 + i, 7, t["descricao"], ft)
    for j, w in enumerate([24, 10, 12, 10, 16, 22, 26, 52]):
        ws1.set_column(j, j, w)
    ws1.freeze_panes(4, 0)

    # Aba 2: Colunas
    ws2 = wb.add_worksheet("2. Colunas")
    _impressao(ws2, "Dicionário de dados — Colunas")
    ws2.merge_range("A1:F1", f"CATÁLOGO DE COLUNAS — {cat['banco']}", f_tit)
    ws2.set_row(0, 30)
    ws2.merge_range("A2:F2", "Use os filtros no cabeçalho para pesquisar por tabela, papel (PK/FK/Métrica) ou tipo.", f_sub)
    ws2.set_row(1, 20)
    h2 = ["Tabela", "Tipo Tabela", "Coluna", "Papel", "Tipo de Dado", "O que significa"]
    for j, h_t in enumerate(h2):
        ws2.write(3, j, h_t, f_cab)
    ws2.set_row(3, 26)
    for i, c in enumerate(cat["colunas"], start=1):
        ft = f_txt_z if i % 2 == 0 else f_txt
        ws2.write_string(3 + i, 0, c["tabela"], ft)
        ws2.write_string(3 + i, 1, c["tipo_tabela"], ft)
        ws2.write_string(3 + i, 2, c["coluna"], ft)
        ws2.write_string(3 + i, 3, c["papel"], ft)
        ws2.write_string(3 + i, 4, c["tipo_dado"], ft)
        ws2.write_string(3 + i, 5, c["descricao"], ft)
    for j, w in enumerate([22, 12, 24, 18, 20, 60]):
        ws2.set_column(j, j, w)
    ws2.autofilter(3, 0, 3 + len(cat["colunas"]), 5)
    ws2.freeze_panes(4, 0)

    # Aba 3: Relacionamentos & LGPD
    ws3 = wb.add_worksheet("3. Relacionamentos & LGPD")
    _impressao(ws3, "Dicionário de dados — Relacionamentos e LGPD")
    ws3.merge_range("A1:D1", f"RELACIONAMENTOS & LGPD — {cat['banco']}", f_tit)
    ws3.set_row(0, 30)
    for j, h_t in enumerate(["Tabela.coluna de origem", "Tabela.coluna relacionada", "Tipo de relação", "Sem correspondência"]):
        ws3.write(3, j, h_t, f_cab)
    for i, r in enumerate(cat["relacionamentos"], start=1):
        ft, fi = (f_txt_z, f_int_z) if i % 2 == 0 else (f_txt, f_int)
        ws3.write_string(3 + i, 0, f"{r['fato']}.{r['coluna_fato']}", ft)
        ws3.write_string(3 + i, 1, f"{r['dim']}.{r['coluna_dim']}", ft)
        ws3.write_string(3 + i, 2, "Declarada", ft)
        ws3.write_number(3 + i, 3, int(r.get("orfaos") or 0), fi)
    for j, w in enumerate([32, 32, 18, 12]):
        ws3.set_column(j, j, w)
    ws3.freeze_panes(4, 0)

    wb.close()
    return dest


def gerar_dicionario_dados(
    nome_banco: str,
    infos_origem: list[InfoTabela],
    resumos_silver: list[dict],
    gold_info: dict,
    pasta_gold: Path,
    *,
    incluir_excel: bool = True,
) -> dict[str, Path]:
    """Gera o Dicionário de Dados em 3 formatos amigáveis: HTML pesquisável, Markdown e Excel."""
    pasta_gold = Path(pasta_gold)
    pasta_gold.mkdir(parents=True, exist_ok=True)
    cat = _montar_catalogo_estruturado(nome_banco, infos_origem, resumos_silver, gold_info)

    saidas: dict[str, Path] = {
        "html": _escrever_html(cat, pasta_gold / "dicionario_dados.html"),
        "md": _escrever_markdown(cat, pasta_gold / "DICIONARIO_DADOS.md"),
    }
    if incluir_excel:
        xlsx_p = _escrever_excel(cat, pasta_gold / "dicionario_dados.xlsx")
        if xlsx_p:
            saidas["xlsx"] = xlsx_p
    return saidas
