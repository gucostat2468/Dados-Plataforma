"""
Os dois Excel do GOLD, montados para PESSOAS lerem:

  3_gold/<projeto>/<projeto>_relatorios.xlsx
      aba "Índice"  -> lista dos relatórios, na ordem de leitura, com link para cada aba
      uma aba por relatório, com NOME DE NEGÓCIO ("NPS por marca"), título, explicação,
      filtro aplicado, colunas com nome legível e números já em R$ / %.
      Ordem das abas = ordem do painel: resumo -> tendência no tempo -> comparações.

  3_gold/<projeto>/<projeto>_modelo.xlsx
      aba "Índice"  -> o star schema explicado: cada tabela, se é fato ou dimensão,
                       o que é UMA linha (o grão), quantas linhas tem e com quem se liga
      uma aba por tabela, com o MESMO nome do arquivo .parquet (dim_marca, fato_respostas).
      Aqui não há título em cima: a 1ª linha é o cabeçalho, como o Power BI espera.

Os números são exatamente os mesmos dos JSON do painel e dos .parquet do modelo.
"""

from datetime import datetime

import pandas as pd

from motor_lake import config as cfg

FORMATO_EXCEL = {"moeda": "R$ #,##0.00", "percentual": "0.0%", "inteiro": "#,##0",
                 "decimal": "#,##0.0", "data": "dd/mm/yyyy"}
LIMITE_LINHAS_EXCEL = 1_000_000
CARACTERES_PROIBIDOS = set('[]:*?/\\')   # o Excel não aceita estes no nome da aba
ROTULOS_ESPECIAIS = {"ano_mes": "Ano-mês", "uf": "UF", "evento_principal": "Evento"}
LINHA_CABECALHO = 5                      # 0 título, 1 explicação, 2 filtro, 3 link, 4 vazia

AZUL, CINZA, ALERTA = "#1F4E78", "#5F6B7A", "#A04000"


def _legivel(coluna):
    from motor_lake.painel import titulo_legivel
    return ROTULOS_ESPECIAIS.get(coluna) or titulo_legivel(coluna)


def nome_da_aba(nr, r, usados):
    """'aba' do projetos.yaml > título (se couber em 31 caracteres) > nome técnico legível."""
    from motor_lake.painel import titulo_legivel
    for candidato in (r.get("aba"), r.get("titulo"), titulo_legivel(nr)):
        if candidato and len(candidato) <= 31 and not (set(candidato) & CARACTERES_PROIBIDOS):
            nome = candidato
            break
    else:
        nome = "".join(c for c in titulo_legivel(nr) if c not in CARACTERES_PROIBIDOS)[:31]
    base, n = nome, 2
    while nome.lower() in {u.lower() for u in usados}:   # o Excel não diferencia maiúsculas
        sufixo = f" ({n})"
        nome, n = base[:31 - len(sufixo)] + sufixo, n + 1
    usados.add(nome)
    return nome


def ordem_de_leitura(projeto, nomes):
    """Resumo (sem agrupamento) -> tendência no tempo -> comparações, na ordem do yaml."""
    def peso(nr):
        r = (projeto.get("relatorios") or {}).get(nr, {})
        por = cfg._lista(r.get("agrupar_por"))
        if not por:
            return 0
        primeiro = str(por[0])
        return 1 if primeiro.startswith("calendario.") and primeiro.split(".")[-1] in ("ano_mes", "data", "ano") else 2
    return sorted(nomes, key=lambda nr: (peso(nr), nomes.index(nr)))


def _pagina(ws):
    """Impressão/PDF: paisagem, cabe na largura de uma folha, sem linhas de grade."""
    ws.hide_gridlines(2)
    ws.set_landscape()
    ws.set_paper(9)          # A4
    ws.fit_to_pages(1, 0)    # 1 página de largura, quantas precisar de altura
    ws.set_margins(left=0.5, right=0.5, top=0.6, bottom=0.6)


class _Estilos:
    def __init__(self, livro):
        f = livro.add_format
        self.titulo = f({"bold": True, "font_size": 14, "font_color": AZUL})
        self.texto = f({"font_color": CINZA})
        self.pequeno = f({"font_color": CINZA, "italic": True, "font_size": 9})
        self.link = f({"font_color": AZUL, "underline": 1, "valign": "top"})
        self.topo = f({"valign": "top"})
        self.topo_int = f({"valign": "top", "num_format": "#,##0"})
        self.cab = f({"bold": True, "font_color": "#FFFFFF", "bg_color": AZUL, "border": 1, "border_color": AZUL})
        self.cab_num = f({"bold": True, "font_color": "#FFFFFF", "bg_color": AZUL, "align": "right",
                          "border": 1, "border_color": AZUL})
        self.quebra = f({"text_wrap": True, "valign": "top"})
        self.texto_direita = f({"align": "right", "bold": True})
        self.cab_recuo = f({"bold": True, "font_color": "#FFFFFF", "bg_color": AZUL, "indent": 1,
                            "border": 1, "border_color": AZUL})
        self.alerta = f({"font_color": ALERTA, "indent": 1})
        self.nao_informado = f({"font_color": "#8A94A3", "italic": True})
        self.numero = {nome: f({"num_format": fmt}) for nome, fmt in FORMATO_EXCEL.items()}
        self.numero_grande = {nome: f({"num_format": fmt, "bold": True, "font_size": 12})
                              for nome, fmt in FORMATO_EXCEL.items()}


# =========================================================================
# relatorios.xlsx
# =========================================================================

def escrever_livro_relatorios(relatorios, projeto, caminho, nome_projeto):
    """relatorios = {nome: (DataFrame, {medida: formato})}, já ordenados para leitura."""
    usados = {"Índice"}
    ordem = ordem_de_leitura(projeto, list(relatorios))
    abas = {nr: nome_da_aba(nr, (projeto.get("relatorios") or {}).get(nr, {}), usados) for nr in ordem}

    with pd.ExcelWriter(caminho, engine="xlsxwriter") as w:
        livro = w.book
        e = _Estilos(livro)

        # ----- Índice -----
        ws = livro.add_worksheet("Índice")
        _pagina(ws)
        ws.write(0, 0, f"Relatórios - {projeto.get('descricao') or nome_projeto}", e.titulo)
        ws.write(1, 0, f"Atualizado em {datetime.now():%d/%m/%Y %H:%M}. Clique no nome para abrir o relatório.", e.texto)
        cab = ["Nº", "Relatório", "O que mostra", "Filtro aplicado", "Linhas"]
        for j, c in enumerate(cab):
            ws.write(3, j, c, e.cab)
        for i, nr in enumerate(ordem, start=1):
            r = (projeto.get("relatorios") or {}).get(nr, {})
            df, _ = relatorios[nr]
            ws.write(3 + i, 0, i, e.topo)
            ws.write_url(3 + i, 1, f"internal:'{abas[nr]}'!A1", e.link, string=abas[nr])
            ws.write(3 + i, 2, r.get("descricao") or "", e.quebra)
            ws.write(3 + i, 3, _filtro_legivel(r.get("filtro")), e.topo)
            ws.write(3 + i, 4, len(df), e.topo_int)
        for j, largura in enumerate([5, 32, 62, 24, 8]):
            ws.set_column(j, j, largura)
        ws.freeze_panes(4, 0)

        # ----- uma aba por relatório -----
        for nr in ordem:
            r = (projeto.get("relatorios") or {}).get(nr, {})
            df, formatos = relatorios[nr]
            wsr = livro.add_worksheet(abas[nr])
            _pagina(wsr)
            wsr.write(0, 0, abas[nr] if not r.get("titulo") else r["titulo"], e.titulo)
            wsr.write(1, 0, r.get("descricao") or "", e.texto)
            wsr.write(2, 0, f"Filtro: {_filtro_legivel(r.get('filtro')) or 'nenhum'}  ·  "
                            f"Fonte: datalake/3_gold/{nome_projeto}", e.pequeno)
            wsr.write_url(3, 0, "internal:'Índice'!A1", e.link, string="← Voltar ao índice")
            zonas = projeto.get("zonas")
            if zonas and zonas["medida"] in df.columns:
                # coluna "Zona" ao lado do indicador (ex.: NPS 48,1 -> Zona de Aperfeiçoamento)
                df = df.copy()
                df.insert(df.columns.get_loc(zonas["medida"]) + 1, "zona",
                          df[zonas["medida"]].map(lambda v, zonas=zonas: cfg.zona_de(v, zonas)))
            if cfg._lista(r.get("agrupar_por")):
                _escrever_tabela(wsr, e, df, formatos, r)
            else:
                _escrever_resumo(wsr, e, df, formatos)
    return abas


def _filtro_legivel(filtro):
    """"status == 'Entregue'"  ->  "status = Entregue" """
    if not filtro:
        return ""
    return str(filtro).replace("==", "=").replace("'", "").replace('"', "")


def _escrever_tabela(ws, e, df, formatos, r):
    base = r.get("base_minima")
    colunas = list(df.columns)
    l0 = LINHA_CABECALHO
    for j, c in enumerate(colunas):
        ws.write(l0, j, _legivel(c), e.cab_num if c in formatos else e.cab)
    if base:
        ws.write(l0, len(colunas), "Leitura", e.cab_recuo)
    for i, linha in enumerate(df.itertuples(index=False), start=l0 + 1):
        for j, (c, v) in enumerate(zip(colunas, linha)):
            if c in formatos:
                if pd.isna(v):
                    ws.write_blank(i, j, None)
                else:
                    ws.write_number(i, j, float(v), e.numero.get(formatos[c]))
            elif pd.isna(v):
                ws.write(i, j, "Não informado", e.nao_informado)
            else:
                ws.write(i, j, str(v))
        if base:
            pequena = (getattr(linha, base["medida"], 0) or 0) < base["minimo"]
            if pequena:
                ws.write(i, len(colunas), f"Cautela: base abaixo de {base['minimo']}", e.alerta)
    total = len(colunas) + (1 if base else 0)
    for j, c in enumerate(colunas):
        largura = 16 if c in formatos else min(max(len(_legivel(c)) + 4, int(df[c].astype(str).str.len().max() or 0) + 2, 14), 40)
        ws.set_column(j, j, largura)
    if base:
        ws.set_column(len(colunas), len(colunas), 30)
    ws.freeze_panes(l0 + 1, 0)
    if len(df):
        ws.autofilter(l0, 0, l0 + len(df), total - 1)


def _escrever_resumo(ws, e, df, formatos):
    """Relatório de KPI (uma linha só): fica mais legível na vertical, um indicador por linha."""
    l0 = LINHA_CABECALHO
    ws.write(l0, 0, "Indicador", e.cab)
    ws.write(l0, 1, "Valor", e.cab_num)
    linha = df.iloc[0] if len(df) else {}
    for i, c in enumerate(df.columns, start=l0 + 1):
        ws.write(i, 0, _legivel(c))
        v = linha[c] if len(df) else None
        if v is None or pd.isna(v):
            ws.write_blank(i, 1, None)
        elif c not in formatos:            # texto (ex.: a zona do NPS)
            ws.write(i, 1, str(v), e.texto_direita)
        else:
            ws.write_number(i, 1, float(v), e.numero_grande.get(formatos.get(c, "decimal")))
    ws.set_column(0, 0, 28)
    ws.set_column(1, 1, 22)


# =========================================================================
# modelo.xlsx
# =========================================================================

def escrever_livro_modelo(dims, fatos, calendario, projeto, caminho):
    modelo_cfg = projeto.get("modelo") or {}
    dims_cfg, fatos_cfg = modelo_cfg.get("dimensoes") or {}, modelo_cfg.get("fatos") or {}
    sk_para_dim = {f"sk_{nd.removeprefix('dim_')}": nd for nd in dims}

    tabelas = []  # (nome, tipo, grão, ligações, DataFrame)
    for nf, df in fatos.items():
        f = fatos_cfg.get(nf, {})
        liga = [f"{c} → {sk_para_dim[c]}" for c in df.columns if c in sk_para_dim]
        if "data" in df.columns and len(calendario):
            liga.append("data → dim_calendario")
        grao = " + ".join(cfg._lista(f.get("grao"))) or "linha da tabela"
        tabelas.append((nf, "Fato (o que se mede)", f"uma por {grao}", ";  ".join(liga), df))
    for nd, df in dims.items():
        chave = " + ".join(cfg._lista(dims_cfg.get(nd, {}).get("chave")))
        sk = f"sk_{nd.removeprefix('dim_')}"
        usam = [nf for nf, dff in fatos.items() if sk in dff.columns]
        tabelas.append((nd, "Dimensão (o que descreve)", f"uma por {chave} (+ a linha -1 'Não informado')",
                        f"{sk} → " + ", ".join(usam) if usam else "", df))
    if len(calendario):
        usam = [nf for nf, dff in fatos.items() if "data" in dff.columns]
        tabelas.append(("dim_calendario", "Dimensão de tempo", "uma por dia",
                        "data → " + ", ".join(usam), calendario))

    with pd.ExcelWriter(caminho, engine="xlsxwriter", datetime_format="dd/mm/yyyy",
                        date_format="dd/mm/yyyy") as w:
        livro = w.book
        e = _Estilos(livro)
        ws = livro.add_worksheet("Índice")
        _pagina(ws)
        ws.write(0, 0, "Star schema - o modelo que vai para o Power BI", e.titulo)
        ws.write(1, 0, "No Power BI, use os arquivos .parquet da pasta modelo/ (mesmo conteúdo destas abas, "
                       "com o tipo de cada coluna garantido).", e.texto)
        ws.write(2, 0, "Os fatos ficam no centro; cada dimensão se liga ao fato pela chave sk_ "
                       "(relação muitos-para-um, filtro em direção única).", e.texto)
        cab = ["Tabela", "Tipo", "O que é UMA linha (grão)", "Linhas", "Liga com"]
        for j, c in enumerate(cab):
            ws.write(4, j, c, e.cab)
        for i, (nome, tipo, grao, liga, df) in enumerate(tabelas, start=5):
            cabe = len(df) <= LIMITE_LINHAS_EXCEL
            if cabe:
                ws.write_url(i, 0, f"internal:'{nome}'!A1", e.link, string=nome)
            else:
                ws.write(i, 0, f"{nome} (só no Parquet: passa de 1 milhão de linhas)", e.quebra)
            ws.write(i, 1, tipo, e.topo)
            ws.write(i, 2, grao, e.quebra)
            ws.write(i, 3, len(df), e.topo_int)
            ws.write(i, 4, liga, e.quebra)
        for j, largura in enumerate([22, 26, 44, 10, 60]):
            ws.set_column(j, j, largura)

        for nome, _, _, _, df in tabelas:
            if len(df) > LIMITE_LINHAS_EXCEL:
                continue
            df.to_excel(w, sheet_name=nome, index=False)
            wst = w.sheets[nome]
            wst.freeze_panes(1, 0)
            if len(df):
                wst.autofilter(0, 0, len(df), max(len(df.columns) - 1, 0))
            for j, col in enumerate(df.columns):
                wst.write(0, j, str(col), e.cab)
                wst.set_column(j, j, min(max(len(str(col)) + 4, 12), 40))
    return [t[0] for t in tabelas]
