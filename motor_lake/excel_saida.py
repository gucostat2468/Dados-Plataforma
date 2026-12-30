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

import re
from datetime import datetime
from pathlib import Path

import pandas as pd

from motor_lake import config as cfg
from motor_lake.design import (AZUL, AZUL_CLARO, BORDA, CINZA_TEXTO, FORMATO_EXCEL,
                               NAVY, ROTULOS_ESPECIAIS, configurar_pagina, filtro_legivel,
                               largura_coluna_numero, nome_exibicao, rotulo_valor,
                               tipo_sem_milhar)

# Dado de origem nunca vira fórmula/link executável no Excel de quem abre
_OPCOES_SEGURAS = {"strings_to_formulas": False, "strings_to_urls": False,
                   "nan_inf_to_errors": True}
LIMITE_LINHAS_EXCEL = 1_000_000
CARACTERES_PROIBIDOS = set('[]:*?/\\')   # o Excel não aceita estes no nome da aba
LINHA_CABECALHO = 5                      # 0 título, 1 explicação, 2 filtro, 3 link, 4 vazia

CINZA, ALERTA = CINZA_TEXTO, "#A04000"


def _link_aba(nome: str) -> str:
    """Link interno do Excel: apóstrofo no nome da aba é dobrado."""
    return "internal:'" + str(nome).replace("'", "''") + "'!A1"


def _legivel(coluna):
    from motor_lake.painel import titulo_legivel
    return ROTULOS_ESPECIAIS.get(coluna) or titulo_legivel(coluna)


def nome_da_aba(nr, r, usados):
    """'aba' do projetos.yaml > título (se couber em 31 caracteres) > nome técnico legível."""
    from motor_lake.painel import titulo_legivel
    def _valida(candidato):
        return (isinstance(candidato, str) and candidato.strip()
                and len(candidato) <= 31
                and not (set(candidato) & CARACTERES_PROIBIDOS)
                and not candidato.startswith("'") and not candidato.endswith("'")
                and candidato.strip().lower() != "history")
    for candidato in (r.get("aba"), r.get("titulo"), titulo_legivel(nr)):
        if _valida(candidato):
            nome = candidato
            break
    else:
        nome = "".join(c for c in titulo_legivel(nr)
                       if c not in CARACTERES_PROIBIDOS).strip(" '")[:31] or "Relatório"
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


def _pagina(ws, titulo=None, repetir=(0, 1)):
    configurar_pagina(ws, titulo, repetir_linhas=repetir)


class _Estilos:
    def __init__(self, livro):
        f = livro.add_format
        self.titulo = f({"bold": True, "font_size": 16, "font_color": "#FFFFFF", "bg_color": NAVY, "valign": "vcenter", "indent": 1})
        self.texto = f({"font_color": CINZA})
        self.pequeno = f({"font_color": CINZA, "italic": True, "font_size": 9})
        self.link = f({"font_color": AZUL, "underline": 1, "valign": "top"})
        self.topo = f({"valign": "top"})
        self.topo_int = f({"valign": "top", "num_format": FORMATO_EXCEL["inteiro"]})
        self.cab = f({"bold": True, "font_color": "#FFFFFF", "bg_color": NAVY, "border": 1, "border_color": BORDA, "align": "center", "valign": "vcenter", "text_wrap": True})
        self.cab_num = f({"bold": True, "font_color": "#FFFFFF", "bg_color": NAVY, "align": "center", "valign": "vcenter", "text_wrap": True,
                          "border": 1, "border_color": BORDA})
        self.quebra = f({"text_wrap": True, "valign": "top"})
        self.texto_direita = f({"align": "right", "bold": True})
        self.cab_recuo = f({"bold": True, "font_color": "#FFFFFF", "bg_color": NAVY, "indent": 1,
                            "border": 1, "border_color": BORDA})
        self.alerta = f({"font_color": ALERTA, "indent": 1})
        self.nao_informado = f({"font_color": "#5F6B7A", "italic": True})
        self.numero = {nome: f({"num_format": fmt}) for nome, fmt in FORMATO_EXCEL.items()}
        self.numero_grande = {nome: f({"num_format": fmt, "bold": True, "font_size": 12})
                              for nome, fmt in FORMATO_EXCEL.items()}
        self.data = f({"num_format": "dd/mm/yyyy"})
        self.texto_quebra = f({"text_wrap": True, "valign": "top",
                               "font_color": CINZA})


# =========================================================================
# relatorios.xlsx
# =========================================================================

def escrever_livro_relatorios(relatorios, projeto, caminho, nome_projeto):
    """relatorios = {nome: (DataFrame, {medida: formato})}, já ordenados para leitura."""
    usados = {"Índice"}
    ordem = ordem_de_leitura(projeto, list(relatorios))
    abas = {nr: nome_da_aba(nr, (projeto.get("relatorios") or {}).get(nr, {}), usados) for nr in ordem}

    with pd.ExcelWriter(caminho, engine="xlsxwriter", engine_kwargs={"options": _OPCOES_SEGURAS}) as w:
        livro = w.book
        e = _Estilos(livro)

        # ----- Índice -----
        ws = livro.add_worksheet("Índice")
        _pagina(ws, repetir=(0, 3))
        ws.merge_range(0, 0, 0, 4, f"Relatórios — {nome_exibicao(projeto, nome_projeto)}", e.titulo)
        ws.set_row(0, 32)
        ws.set_tab_color(NAVY)
        ws.write(1, 0, f"Atualizado em {datetime.now():%d/%m/%Y %H:%M}. Clique no nome para abrir o relatório.", e.texto)
        cab = ["Nº", "Relatório", "O que mostra", "Filtro aplicado", "Linhas"]
        for j, c in enumerate(cab):
            ws.write(3, j, c, e.cab)
        for i, nr in enumerate(ordem, start=1):
            r = (projeto.get("relatorios") or {}).get(nr, {})
            df, _ = relatorios[nr]
            ws.write(3 + i, 0, i, e.topo)
            ws.write_url(3 + i, 1, _link_aba(abas[nr]), e.link, string=abas[nr])
            ws.write(3 + i, 2, r.get("descricao") or "—", e.quebra)
            ws.set_row(3 + i, 30)
            ws.write(3 + i, 3, _filtro_legivel(r.get("filtro")) or "sem filtro", e.quebra)
            ws.write(3 + i, 4, len(df), e.topo_int)
        for j, largura in enumerate([5, 32, 62, 24, 8]):
            ws.set_column(j, j, largura)
        ws.freeze_panes(4, 0)
        ws.print_area(0, 0, 3 + len(ordem), 4)

        # ----- uma aba por relatório -----
        for nr in ordem:
            r = (projeto.get("relatorios") or {}).get(nr, {})
            df, formatos = relatorios[nr]
            wsr = livro.add_worksheet(abas[nr])
            _pagina(wsr, abas[nr], repetir=(0, LINHA_CABECALHO))
            wsr.merge_range(0, 0, 0, max(len(df.columns) - 1, 3),
                            (r.get("titulo") or abas[nr]).upper(), e.titulo)
            wsr.set_row(0, 32)
            wsr.set_tab_color(AZUL)
            fim_texto = max(len(df.columns) - 1, 3)
            descricao = r.get("descricao") or ""
            wsr.merge_range(1, 0, 1, fim_texto, descricao, e.texto_quebra)
            wsr.set_row(1, max(15, 15 * (-(-len(descricao) // 110))))
            wsr.merge_range(2, 0, 2, fim_texto,
                            f"Filtro: {_filtro_legivel(r.get('filtro')) or 'nenhum'}  ·  "
                            "Fonte: dados tratados e publicados (camada Gold)", e.pequeno)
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
    return filtro_legivel(filtro)


def _escrever_numero_ou_texto(ws, i, j, v, formato, estilo_texto=None):
    """Valor mascarado (LGPD, ex. '1***') não é número: escreve o texto
    mascarado em vez de derrubar o livro inteiro com ValueError."""
    try:
        ws.write_number(i, j, float(v), formato)
    except (TypeError, ValueError):
        ws.write(i, j, str(v), estilo_texto)


def _escrever_tabela(ws, e, df, formatos, r):
    # limite físico do Excel: relatório gigante é cortado com aviso
    # visível na própria aba, nunca quebra a escrita
    limite = 1_048_576 - LINHA_CABECALHO - 2
    if len(df) > limite:
        ws.merge_range(3, 1, 3, max(len(df.columns) - 1, 3),
                       f"⚠ Mostrando as primeiras {limite:,} de {len(df):,} linhas "
                       "(limite do Excel); o completo está no JSON do painel.".replace(",", "."),
                       e.alerta)
        df = df.head(limite)
    base = r.get("base_minima")
    colunas = list(df.columns)
    l0 = LINHA_CABECALHO
    for j, c in enumerate(colunas):
        ws.write(l0, j, _legivel(c), e.cab_num if c in formatos else e.cab)
    if base:
        ws.write(l0, len(colunas), "Leitura", e.cab_recuo)
    for i, linha in enumerate(df.itertuples(index=False), start=l0 + 1):
        for j, (c, v) in enumerate(zip(colunas, linha)):
            if isinstance(v, (pd.Timestamp, datetime)) and not pd.isna(v):
                ws.write_datetime(i, j, v.to_pydatetime()
                                  if isinstance(v, pd.Timestamp) else v, e.data)
            elif c in formatos:
                if pd.isna(v):
                    ws.write_blank(i, j, None)
                else:
                    _escrever_numero_ou_texto(
                        ws, i, j, v,
                        e.numero.get(tipo_sem_milhar(c, formatos[c])),
                        e.texto_direita)
            elif pd.isna(v):
                ws.write(i, j, rotulo_valor(v), e.nao_informado)
            else:
                ws.write(i, j, rotulo_valor(v))
        if base:
            idx_base = colunas.index(base["medida"]) \
                if base["medida"] in colunas else None
            valor_base = linha[idx_base] if idx_base is not None else 0
            pequena = (valor_base or 0) < base["minimo"]
            if pequena:
                ws.write(i, len(colunas), f"Cautela: base abaixo de {base['minimo']}", e.alerta)
    total = len(colunas) + (1 if base else 0)
    for j, c in enumerate(colunas):
        if c in formatos:
            # largura pelo texto FORMATADO pt-BR: 16 fixo cortava
            # "R$ 13.491.645,95" (16 caracteres) da célula
            largura = largura_coluna_numero(
                df[c].tolist(), tipo_sem_milhar(c, formatos[c]),
                minima=max(16, len(_legivel(c)) + 2), maxima=44)
        else:
            largura = min(max(len(_legivel(c)) + 4, int(df[c].astype(str).str.len().max() or 0) + 2, 14), 40)
        ws.set_column(j, j, largura)
    if base:
        ws.set_column(len(colunas), len(colunas), 30)
    ws.freeze_panes(l0 + 1, 0)
    if len(df):
        ws.autofilter(l0, 0, l0 + len(df), total - 1)
    ws.print_area(0, 0, l0 + len(df), max(total - 1, 0))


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
            _escrever_numero_ou_texto(
                ws, i, 1, v,
                e.numero_grande.get(tipo_sem_milhar(
                    c, formatos.get(c, "decimal"))), e.texto_direita)
    ws.set_column(0, 0, 28)
    # valor em fonte 12 negrito: largura pelo maior número formatado
    largura_valor = 22
    for c in df.columns:
        if c in formatos and len(df):
            largura_valor = max(largura_valor, largura_coluna_numero(
                [linha[c]], tipo_sem_milhar(c, formatos[c]),
                minima=22, maxima=48, fator_fonte=1.15))
    ws.set_column(1, 1, largura_valor)
    ws.print_area(0, 0, l0 + len(df.columns), 1)


# =========================================================================
# modelo.xlsx
# =========================================================================

def escrever_livro_modelo(dims, fatos, calendario, projeto, caminho, pontes=None):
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
    pontes = pontes or {}
    pontes_cfg = modelo_cfg.get("pontes") or {}
    for np_, df in pontes.items():
        pcfg = pontes_cfg.get(np_) or {}
        grao_p = cfg._lista((fatos_cfg.get(pcfg.get("fato")) or {}).get("grao"))
        tabelas.append((
            np_, "Ponte M:N (liga fato a dimensão muitos-para-muitos)",
            "uma por " + " + ".join(grao_p + [c for c in df.columns
                                              if c.startswith("sk_")]),
            f"{pcfg.get('fato')} → {np_} → {pcfg.get('dimensao')}"
            + (f"; peso {pcfg['peso']}" if pcfg.get("peso") else ""),
            df))

    # nome de tabela longo/proibido não pode quebrar a escrita nem
    # colidir com as abas fixas (o Parquet guarda o nome inteiro)
    abas_modelo, usados = {}, {"índice", "dicionário dax"}
    for nome, *_ in tabelas:
        aba = re.sub(r"[\[\]:*?/\\]", " ", str(nome)).strip()[:31] or "tabela"
        base_aba, n = aba, 2
        while aba.lower() in usados:
            sufixo = f" ({n})"
            aba, n = base_aba[:31 - len(sufixo)] + sufixo, n + 1
        usados.add(aba.lower())
        abas_modelo[nome] = aba
    with pd.ExcelWriter(caminho, engine="xlsxwriter", datetime_format="dd/mm/yyyy",
                        date_format="dd/mm/yyyy",
                        engine_kwargs={"options": _OPCOES_SEGURAS}) as w:
        livro = w.book
        e = _Estilos(livro)
        ws = livro.add_worksheet("Índice")
        _pagina(ws, repetir=(0, 4))
        ws.merge_range(0, 0, 0, 4, "Modelo de dados — o que vai para o Power BI", e.titulo)
        ws.set_row(0, 32)
        ws.set_tab_color(NAVY)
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
                ws.write_url(i, 0, _link_aba(abas_modelo[nome]), e.link, string=nome)
            else:
                ws.write(i, 0, f"{nome} (só no Parquet: passa de 1 milhão de linhas)", e.quebra)
            ws.write(i, 1, tipo, e.topo)
            ws.write(i, 2, grao, e.quebra)
            ws.write(i, 3, len(df), e.topo_int)
            ws.write(i, 4, liga, e.quebra)
        for j, largura in enumerate([22, 26, 44, 10, 60]):
            ws.set_column(j, j, largura)
        ws.print_area(0, 0, 4 + len(tabelas), 4)

        # aba do dicionário DAX completo (mesmo catálogo do .md/.dax e do HTML)
        from motor_lake.dicionario_dax import montar_catalogo
        nome_projeto = Path(caminho).stem.removesuffix("_modelo")
        catalogo = montar_catalogo(nome_projeto, projeto, dims, fatos, calendario, pontes=pontes)
        ws_dax = livro.add_worksheet("Dicionário DAX")
        _pagina(ws_dax, "Dicionário DAX", repetir=(0, 3))
        ws_dax.set_tab_color(NAVY)
        ws_dax.merge_range(0, 0, 0, 8, "Dicionário DAX — todas as medidas deste projeto", e.titulo)
        ws_dax.set_row(0, 32)
        ws_dax.write(1, 0, f"{catalogo['oficiais']} medidas oficiais geradas do modelo publicado"
                           + (f" e {catalogo['sugestoes']} sugestão(ões) a confirmar (marcadas, não usar sem declarar a regra)."
                              if catalogo["sugestoes"] else ".")
                           + " Cole o DAX em Ferramentas de tabela → Nova medida.", e.texto)
        cab_dax = ["Família", "Medida", "O que responde", "DAX (copiar)", "Formato",
                   "Depende de", "Quem pede", "Exemplo de leitura", "Cuidado"]
        for j, c in enumerate(cab_dax):
            ws_dax.write(3, j, c, e.cab)
        for i, m in enumerate(catalogo["medidas"], start=4):
            ws_dax.write(i, 0, m["familia"], e.topo)
            ws_dax.write(i, 1, m["nome"] + (" ⚠️ sugestão" if m["status"] != "oficial" else ""), e.quebra)
            ws_dax.write(i, 2, m["responde"], e.quebra)
            ws_dax.write(i, 3, m["dax"], e.quebra)
            ws_dax.write(i, 4, m["formato"], e.topo)
            ws_dax.write(i, 5, m["dependencias"], e.quebra)
            ws_dax.write(i, 6, m.get("persona") or "Diretoria", e.topo)
            ws_dax.write(i, 7, m["exemplo"], e.quebra)
            ws_dax.write(i, 8, m["armadilha"], e.quebra)
            ws_dax.set_row(i, 42)
        ws_dax.freeze_panes(4, 0)
        if catalogo["medidas"]:
            ws_dax.autofilter(3, 0, 3 + len(catalogo["medidas"]), 8)
        for j, largura in enumerate([24, 34, 44, 62, 14, 36, 22, 44, 44]):
            ws_dax.set_column(j, j, largura)
        ws_dax.print_area(0, 0, 3 + len(catalogo["medidas"]), 8)

        for nome, _, _, _, df in tabelas:
            if len(df) > LIMITE_LINHAS_EXCEL:
                continue
            df.to_excel(w, sheet_name=abas_modelo[nome], index=False)
            wst = w.sheets[abas_modelo[nome]]
            _pagina(wst, abas_modelo[nome], repetir=(0, 0))
            wst.print_area(0, 0, len(df), max(len(df.columns) - 1, 0))
            wst.set_tab_color(AZUL)
            wst.freeze_panes(1, 0)
            if len(df):
                wst.autofilter(0, 0, len(df), max(len(df.columns) - 1, 0))
            for j, col in enumerate(df.columns):
                wst.write(0, j, str(col), e.cab)
                wst.set_column(j, j, min(max(len(str(col)) + 4, 12), 40))
    return [t[0] for t in tabelas]
