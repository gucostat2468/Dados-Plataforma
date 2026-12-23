"""
RELATÓRIO COMPLETO: narrativa executiva sobre desempenho, descobertas e decisões de negócio.

Qualidade, erros, linhagem e modelo analítico são entregáveis separados. Este caderno
reúne apenas os resultados de negócio, com indicadores, tendências, segmentos, insights
e inteligência preditiva quando houver alvo declarado e evidência suficiente.
"""

import math
import os
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import xlsxwriter

from motor_lake import config as cfg
from motor_lake.design import (FORMATO_EXCEL, SERIE_GRAFICO, nome_exibicao, rotulo_valor,
                               tipo_sem_milhar,
                               semaforo)
from motor_lake.curadoria import RegistroAnalises, chave_analise
from motor_lake.excel_saida import _legivel, ordem_de_leitura
from motor_lake.lgpd import eh_coluna_pessoal
from motor_lake.star_schema_html import escrever_star_schema_html

NAVY, AZUL_MED, AZUL_CLARO = "#1F3864", "#2E75B6", "#D9E2F3"
CINZA, BRANCO, BORDA = "#F2F2F2", "#FFFFFF", "#D9D9D9"
VERDE, AMBAR, VERMELHO = "#4A7029", "#7A5C00", "#C00000"
VERDE_CLARO, AZUL_DIM, LILAS, AMARELO_CLARO = "#E2EFDA", "#DDEBF7", "#F0E6FF", "#FFF4E5"
TEXTO_SUAVE = "#605E5C"

ABAS = ["1. Visão Executiva", "2. Dashboard", "3. Indicadores", "4. Tendências",
        "5. Segmentos e Rankings", "6. Cruzamentos e Distribuição",
        "7. Análise Descritiva", "8. Descobertas e Soluções", "9. Tomada de Decisão",
        "10. Qualidade e Confiança", "11. Como Ler e Glossário",
        "12. Inteligência Preditiva"]
O_QUE_TEM = {
    "2. Qualidade": "o estado de cada coluna: preenchida, inválida, padronizada",
    "3. Descritiva": "média, mediana e a faixa do valor típico de cada número, com a leitura pronta",
    "4. Anomalias": "o que foi para a quarentena, por motivo, e o que fazer",
    "5. Correlações": "quais números andam juntos",
    "6. Distribuições": "o formato de cada número (histogramas)",
    "7. Star Schema": "o modelo para o Power BI: dimensões, fatos, ligações + link para o desenho interativo",
    "7. Modelagem": "tabelas, chaves e guia para escolher e montar a modelagem deste projeto",
    "8. Negócio": "os indicadores e relatórios do projeto + Curva ABC",
    "9. Insights": "as descobertas em frases",
    "10. Limpeza": "antes e depois de cada correção",
    "11. Glossário": "os termos técnicos explicados",
    "12. ML explicativo": "dá para prever o alvo com o que temos? o veredito, o que mais pesa e como melhorar",
}
ABA_ML = "12. Inteligência Preditiva"
TIPOS_PESSOAIS = {"email", "telefone", "cpf"}
PALAVRAS_PESSOAIS = {"nome", "email", "e_mail", "cpf", "telefone", "celular", "endereco", "rg", "whatsapp"}
PALAVRAS_MOEDA = {"valor", "preco", "receita", "faturamento", "custo", "salario", "frete", "desconto",
                  "ticket", "lucro", "pago", "montante",
                  # EN/ES: projeto em outro idioma também tem moeda
                  "amount", "revenue", "price", "cost", "salary", "income", "profit",
                  "importe", "precio", "ingresos", "ingreso", "gasto", "coste"}
COL_NAO_INFORMADO = "Ligadas a 'Não informado'"
MAX_LINHAS_BLOCO = 10      # curadoria: prévia enxuta; o completo vai para o anexo de dados

GLOSSARIO = [
    ("Bronze / Silver / Gold", "Bronze / Prata / Ouro", "⚙️ Dados", "As três camadas: o que chegou (intocado), o limpo e o pronto para análise.", "1. Capa"),
    ("Review queue", "Separadas para revisão", "⚙️ Dados", "Linhas com problema preservadas com o motivo; ficam fora dos cálculos até a correção.", "4. Anomalias"),
    ("Deduplication", "Deduplicação", "⚙️ Dados", "Tirar linhas repetidas (mesma chave). Fica a cópia válida e mais completa.", "10. Limpeza"),
    ("Mapping (de-para)", "De-para", "⚙️ Dados", "Tabela que traduz grafias diferentes para uma só ('sp ', 'São Paulo' → 'SP').", "10. Limpeza"),
    ("Data quality", "Qualidade de dados", "⚙️ Dados", "O quanto os dados estão completos, corretos e padronizados.", "2. Qualidade"),
    ("Null / missing", "Vazio (nulo)", "📊 Estatística", "Célula sem valor. Muito vazio numa coluna = pouco uso para análise.", "2. Qualidade"),
    ("Mean", "Média", "📊 Estatística", "Soma dividida pela quantidade. Puxada por valores muito altos.", "3. Descritiva"),
    ("Median", "Mediana", "📊 Estatística", "O valor do meio quando tudo é ordenado. Não é puxada por extremos.", "3. Descritiva"),
    ("Standard deviation", "Desvio padrão", "📊 Estatística", "O quanto os valores se espalham em volta da média.", "3. Descritiva"),
    ("Quartile (Q1, Q3)", "Quartil (metade do meio)", "📊 Estatística", "Q1 = onde começa a metade do meio (25% ficam abaixo); Q3 = onde ela termina (25% ficam acima). No relatório: 'Metade do meio: de / até'.", "3. Descritiva"),
    ("IQR", "Intervalo interquartil", "📊 Estatística", "Q3 − Q1: onde fica a metade central dos dados.", "2. Qualidade"),
    ("Outlier", "Valor atípico", "📊 Estatística", "Valor muito fora do comum (além de 1,5 × IQR). Pode ser erro ou evento real raro.", "2. Qualidade"),
    ("Skewness", "Assimetria", "📊 Estatística", "0 = simétrica. Acima de 1 = poucos valores muito altos puxando a média.", "3. Descritiva"),
    ("Kurtosis", "Curtose", "📊 Estatística", "Peso das pontas. Alta = muitos valores extremos. (Saiu da tabela: a coluna 'Como ler' já diz isso em palavras.)", "3. Descritiva"),
    ("Correlation", "Correlação", "📊 Estatística", "De −1 a 1: o quanto dois números sobem (ou descem) juntos. Não prova causa.", "5. Correlações"),
    ("Multicollinearity", "Multicolinearidade", "📊 Estatística", "Duas colunas quase iguais (correlação > 0,9). Uma costuma ser conta da outra.", "5. Correlações"),
    ("Histogram", "Histograma", "📊 Estatística", "Gráfico de quantas linhas caem em cada faixa de valor.", "6. Distribuições"),
    ("Star Schema", "Esquema estrela", "🏗️ Modelagem", "Fato no centro, dimensões em volta. O formato que o Power BI lê melhor.", "7. Star Schema"),
    ("Galaxy / constellation", "Constelação", "🏗️ Modelagem", "Vários fatos (várias estrelas) que dividem dimensões. Fato nunca liga em fato: quem conecta é a dimensão em comum.", "7. Star Schema"),
    ("Conformed dimension", "Dimensão conformada", "🏗️ Modelagem", "Dimensão usada por mais de um fato (ex.: cliente, calendário). Permite comparar fatos no mesmo gráfico.", "7. Star Schema"),
    ("Snowflake", "Floco de neve", "🏗️ Modelagem", "Dimensão ligada em outra dimensão (produto → categoria). Evite: deixa o Power BI mais lento e confuso.", "7. Star Schema"),
    ("Fact Table", "Tabela fato", "🏗️ Modelagem", "Os acontecimentos com números (vendas, respostas, chamados).", "7. Star Schema"),
    ("Dimension Table", "Tabela dimensão", "🏗️ Modelagem", "Quem, o quê, onde, quando: o que descreve o fato.", "7. Star Schema"),
    ("Grain", "Grão", "🏗️ Modelagem", "O que é UMA linha do fato (ex.: um item de um pedido).", "7. Star Schema"),
    ("Surrogate key (sk_)", "Chave substituta", "🏗️ Modelagem", "Número criado pelo modelo para ligar fato e dimensão.", "7. Star Schema"),
    ("Unknown member (−1)", "Membro 'Não informado'", "🏗️ Modelagem", "Linha −1 da dimensão: recebe o que veio sem chave, para nada sumir do total.", "7. Star Schema"),
    ("Referential integrity", "Integridade referencial", "🏗️ Modelagem", "Todo fato achar a sua dimensão. O que não acha vai para 'Não informado'.", "7. Star Schema"),
    ("Machine learning (ML)", "Aprendizado de máquina", "🤖 ML", "O computador acha sozinho o padrão entre as colunas e o alvo, a partir dos exemplos do passado.", "12. ML explicativo"),
    ("Target", "Alvo", "🤖 ML", "O que se quer prever (ex.: valor da venda, se o cliente vai cancelar). Declarado em 'ml: {alvo: ...}'.", "12. ML explicativo"),
    ("R² (R squared)", "Quanto explica", "🤖 ML", "De 0 a 100%: quanto das diferenças entre as linhas o modelo consegue explicar. O chute pela média fica em 0%.", "12. ML explicativo"),
    ("MAE", "Erro médio", "🤖 ML", "Em média, quanto a previsão erra para mais ou para menos, na unidade do alvo (ex.: R$).", "12. ML explicativo"),
    ("Data leakage", "Vazamento", "🤖 ML", "Coluna que já contém a resposta (ex.: valor = preço × quantidade). Faz o modelo parecer perfeito e falhar no uso real.", "12. ML explicativo"),
    ("Baseline", "Chute de referência", "🤖 ML", "Prever sempre a média (ou a classe mais comum). Modelo que não ganha do chute não serve.", "12. ML explicativo"),
    ("Permutation importance", "Importância por permutação", "🤖 ML", "Embaralha uma coluna e mede quanto o acerto cai: quanto mais cai, mais a coluna pesa.", "12. ML explicativo"),
    ("Balanced accuracy", "Acerto equilibrado", "🤖 ML", "O acerto médio de cada classe. Não se deixa enganar quando uma classe é rara (2% de devoluções).", "12. ML explicativo"),
    ("ABC curve / Pareto", "Curva ABC / Pareto", "📈 Negócio", "Poucos itens fazem a maior parte do total (classe A = até 80%).", "8. Negócio"),
    ("Minimum base", "Base mínima", "📈 Negócio", "Abaixo de 30 respostas, o número é instável: leitura com cuidado (*).", "8. Negócio"),
    ("LGPD", "Lei Geral de Proteção de Dados", "⚙️ Dados", "Dado pessoal serve para deduplicar no silver; não vai para o gold nem para o relatório.", "10. Limpeza"),
]


# ------------------------------------------------------------------ utilidades

def _pessoal(nome, tipo=None, classificacao=None):
    classe = str(classificacao or "").upper()
    return (
        tipo in TIPOS_PESSOAIS
        or classe in {"CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL"}
        or eh_coluna_pessoal(nome)
    )


def _link_aba(nome: str) -> str:
    """Link interno do Excel: apóstrofo no nome da aba é dobrado."""
    return "internal:'" + str(nome).replace("'", "''") + "'!A1"


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(f) or np.isinf(f) else f


class Livro:
    """Os formatos do relatório (o 'padrão visual') num lugar só."""

    def __init__(self, caminho):
        self.wb = xlsxwriter.Workbook(str(caminho), {
            "nan_inf_to_errors": True,
            "strings_to_formulas": False,
            "strings_to_urls": False,
        })
        self.wb.set_properties({"title": "Relatório de negócio", "author": "Plataforma de Dados",
                                "subject": "Desempenho, descobertas e inteligência de negócio"})
        f = self.wb.add_format
        self.titulo = f({"bold": True, "font_size": 16, "font_color": BRANCO, "bg_color": NAVY,
                         "valign": "vcenter", "indent": 1, "text_wrap": True})
        self.contexto = f({"italic": True, "font_size": 10, "font_color": NAVY, "bg_color": AZUL_CLARO,
                           "valign": "vcenter", "indent": 1, "text_wrap": True})
        self.secao = f({"bold": True, "font_size": 12, "font_color": BRANCO, "bg_color": AZUL_MED,
                        "valign": "vcenter", "indent": 1, "text_wrap": True})
        self.cab = f({"bold": True, "font_size": 10, "font_color": BRANCO, "bg_color": NAVY, "align": "center",
                      "valign": "vcenter", "text_wrap": True, "border": 1, "border_color": BORDA})
        self.link = f({"font_color": "#0563C1", "underline": 1, "font_size": 11})
        self.nota = f({"italic": True, "font_color": TEXTO_SUAVE, "font_size": 10, "text_wrap": True})
        self.negrito = f({"bold": True, "font_color": NAVY})
        self._cache = {}
        self._charts_negocio = 0
        # Curadoria do relatório inteiro: uma análise de cada coisa.
        self.registro = RegistroAnalises()
        self._colunas_visiveis = {}
        self._larguras = {}
        self._autofilter = set()

    def fmt(self, tipo="texto", zebra=False, **extra):
        chave = (tipo, zebra, tuple(sorted(extra.items())))
        if chave not in self._cache:
            props = {"font_size": 10, "border": 1, "border_color": BORDA, "valign": "vcenter"}
            if zebra:
                props["bg_color"] = CINZA
            if tipo in FORMATO_EXCEL:
                props["num_format"] = FORMATO_EXCEL[tipo]
            if tipo == "decimal2":
                props["num_format"] = "[$-416]#,##0.00"
            if tipo == "texto":
                props["text_wrap"] = True
            props.update(extra)
            self._cache[chave] = self.wb.add_format(props)
        return self._cache[chave]

    def aba(self, nome, titulo, contexto, colunas=8, larguras=None):
        ws = self.wb.add_worksheet(nome)
        self._colunas_visiveis[nome] = colunas
        ws.hide_gridlines(2)
        ws.set_zoom(90)
        cores_aba = {"7.": "#0F766E", "8.": "#7C5CBF", "9.": "#4A7029", "10.": "#7A5C00"}
        ws.set_tab_color(next((cor for prefixo, cor in cores_aba.items()
                               if nome.startswith(prefixo)),
                              AZUL_MED if nome.split(".")[0].isdigit()
                              and int(nome.split(".")[0]) <= 6 else NAVY))
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)
        ws.set_margins(0.3, 0.3, 0.55, 0.45)
        ws.repeat_rows(0, 1)
        ws.set_footer("&LPlataforma de Dados&CRelatório analítico&R Página &P de &N")
        larguras_aba = larguras or [24] + [14] * (colunas - 1)
        self._larguras[nome] = {i: w for i, w in enumerate(larguras_aba)}
        for i, w in enumerate(larguras_aba):
            ws.set_column(i, i, w)
        ws.merge_range(0, 0, 0, colunas - 1, titulo, self.titulo)
        ws.set_row(0, max(32, 22 * (-(-len(str(titulo)) // max(40, colunas * 13)))))
        ws.merge_range(1, 0, 1, colunas - 1, contexto, self.contexto)
        ws.set_row(1, max(22, 16 * (-(-len(str(contexto)) // max(50, colunas * 15)))))
        ws.set_row(2, 8)
        return ws

    def faixa(self, ws, linha, texto, colunas, formato=None, altura=24):
        ws.merge_range(linha, 0, linha, colunas - 1, texto, formato or self.secao)
        linhas = -(-len(str(texto)) // max(40, colunas * 13))
        ws.set_row(linha, max(altura, linhas * 18 + 6))

    def banner(self, ws, linha, texto, cor, colunas):
        fmt = self.fmt("texto", bold=True, font_size=11, bg_color=cor,
                       font_color=NAVY if cor in (VERDE_CLARO, AMARELO_CLARO) else BRANCO)
        self.faixa(ws, linha, texto, colunas, fmt, 26)

    def tabela(self, ws, linha, df, tipos=None, notas=None, coluna=0, destaques=None):
        """Cabeçalho navy + linhas em zebra. tipos: {coluna: 'moeda'|'percentual'|...}. Devolve a próxima linha livre."""
        tipos, notas, destaques = tipos or {}, notas or {}, destaques or {}
        # Larguras finais ANTES das alturas, acumulando o máximo por
        # coluna na aba: tabela nova não encolhe a anterior.
        nome_ws = ws.get_name()
        larguras_aba = self._larguras.setdefault(nome_ws, {})
        larguras = []
        teto = 70 if len(df.columns) <= 3 else 36
        for j, nome in enumerate(df.columns):
            valores = df[nome].dropna().astype(str).head(2_000)
            maior = max([len(str(nome)), *(len(v) for v in valores)],
                        default=len(str(nome)))
            largura = min(teto, max(12, maior + 2))
            if tipos.get(nome) in {"moeda", "percentual", "inteiro",
                                   "decimal", "decimal2"}:
                largura = min(20, max(largura, 14))
            largura = max(largura, larguras_aba.get(coluna + j, 0))
            larguras_aba[coluna + j] = largura
            larguras.append(largura)
            ws.set_column(coluna + j, coluna + j, largura)
        ws.set_row(linha, 54)
        for j, nome in enumerate(df.columns):
            ws.write(linha, coluna + j, nome, self.cab)
            if nome in notas:
                ws.write_comment(linha, coluna + j, notas[nome], {"author": "Plataforma de Dados", "x_scale": 2.2, "y_scale": 1.4})
        for i, registro in enumerate(df.itertuples(index=False), start=1):
            zebra = i % 2 == 0
            # Altura mínima para que cabeçalhos e descrições com quebra de linha
            # permaneçam legíveis no Excel, inclusive em colunas estreitas.
            # altura pela quebra real em cada coluna (largura estimada):
            # texto longo em coluna estreita sobrepunha a linha seguinte
            linhas_quebra = 1
            for (nome_c, v), largura_c in zip(zip(df.columns, registro),
                                              larguras):
                if v is None:
                    continue
                linhas_quebra = max(linhas_quebra,
                                    -(-len(str(v)) // max(int(largura_c) - 1, 8)))
            ws.set_row(linha + i, min(135, max(30, 15 * linhas_quebra + 8)))
            for j, (nome, valor) in enumerate(zip(df.columns, registro)):
                tipo = tipo_sem_milhar(nome, tipos.get(nome, "texto" if isinstance(valor, str) or valor is None else "decimal"))
                extra = destaques.get((i - 1, nome)) or {}
                fmt = self.fmt(tipo, zebra, **extra)
                if tipo != "texto" and _num(valor) is not None:
                    ws.write_number(linha + i, coluna + j, float(valor), fmt)
                elif valor is None or (not isinstance(valor, str) and pd.isna(valor)):
                    ws.write_blank(linha + i, coluna + j, None, fmt)
                else:
                    ws.write(linha + i, coluna + j, str(valor), fmt)
        # impressão cobre a tabela inteira: aba declarada com 9 colunas
        # mas tabela mais larga cortava à direita no PDF
        self._colunas_visiveis[nome_ws] = max(
            self._colunas_visiveis.get(nome_ws, 0), coluna + len(df.columns))
        if len(df):
            if not getattr(ws, "_congelado", False):
                ws.freeze_panes(linha + 1, coluna)
                ws._congelado = True
            # Excel aceita UM autofilter por aba: só tabela de dados
            # (>= 20 linhas) reivindica, e só a primeira dela.
            if len(df) >= 20 and nome_ws not in self._autofilter:
                self._autofilter.add(nome_ws)
                ws.autofilter(linha, coluna, linha + len(df),
                              coluna + len(df.columns) - 1)
        return linha + len(df) + 2

    def salvar(self):
        # Área de impressão só nas colunas visíveis: as colunas
        # auxiliares ocultas dos gráficos não podem virar páginas
        # em branco no PDF (eram a maior causa das 146 páginas).
        for ws in self.wb.worksheets():
            colunas = self._colunas_visiveis.get(ws.get_name())
            if colunas and not getattr(ws, "_print_area_definida", False):
                ws.print_area(0, 0, max(ws.dim_rowmax, 0), colunas - 1)
        self.wb.close()


# ------------------------------------------------------------------ preparo (as contas que as abas usam)

def _moeda(nome_coluna, projeto):
    """Coluna de dinheiro: pelo nome ou porque um relatório a usa com formato moeda."""
    for r in (projeto.get("relatorios") or {}).values():
        for m in (r.get("medidas") or {}).values():
            alvo = next((m.get(k) for k in ("soma", "media", "minimo", "maximo") if m.get(k)), None)
            if alvo == nome_coluna and m.get("formato") == "moeda":
                return True
    return bool(set(nome_coluna.split("_")) & PALAVRAS_MOEDA)


def _referencias(projeto):
    """Tabelas que só servem de consulta para 'enriquecer' (ex.: municípios com latitude): ficam fora
    das análises estatísticas (a média da latitude não diz nada ao negócio), mas não da Qualidade."""
    modelo = projeto.get("modelo") or {}
    usadas = {d.get("tabela") for d in (modelo.get("dimensoes") or {}).values()} | \
             {f.get("tabela") for f in (modelo.get("fatos") or {}).values()}
    consulta = {(d.get("enriquecer") or {}).get("tabela") for d in (modelo.get("dimensoes") or {}).values()}
    return {t for t in consulta if t and t not in usadas}


def _colunas_numericas(nt, df, projeto):
    if nt in _referencias(projeto):
        return []
    t = projeto["tabelas"][nt]
    chaves = set(cfg._lista(t.get("chave")))
    saida = []
    for nome, c in (t.get("colunas") or {}).items():
        c = c or {}
        if nome.casefold() in {"latitude", "longitude", "lat", "lon", "lng"}:
            continue
        if c.get("tipo") in ("numero", "inteiro") and nome in df and nome not in chaves \
                and not _pessoal(nome, c.get("tipo"), c.get("classificacao")) and not set(nome.split("_")) & {"id", "codigo", "cod"}:
            s = pd.to_numeric(df[nome], errors="coerce").dropna()
            if len(s) >= 3 and s.nunique() > 1:
                saida.append(nome)
    return saida


def _atipicos(s):
    s = pd.to_numeric(s, errors="coerce").dropna()
    if len(s) < 4:
        return 0
    q1, q3 = s.quantile(0.25), s.quantile(0.75)
    iqr = q3 - q1
    return int(((s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)).sum()) if iqr > 0 else 0


def _motivos(nt, q):
    """Quarentena de uma tabela -> contagem por motivo (uma linha pode ter mais de um motivo)."""
    if q is None or not len(q):
        return []
    linhas = []
    for i, texto in enumerate(q["motivos"].fillna("")):
        for m in [x.strip() for x in str(texto).split(";") if x.strip()]:
            linhas.append((m, i))
    contagem = {}
    for m, i in linhas:
        contagem.setdefault(m, []).append(i)
    return [(nt, m, idx) for m, idx in contagem.items()]


def _acao(motivo):
    m = motivo.lower()
    if "faixa" in m:
        return "Conferir na fonte. Se o valor é real, ajuste minimo/maximo nas regras."
    if "lista" in m:
        return "Valor novo ou grafia diferente: acrescente em 'valores' ou crie um de-para ('mapa')."
    if "ilegível" in m:
        return "Formato inesperado (ex.: texto onde devia ter número ou data): corrigir na fonte."
    if "obrigatória vazia" in m:
        return "Preencher na fonte, ou tornar a coluna opcional nas regras."
    if "ausente" in m:
        return "O arquivo veio sem a coluna: conferir o layout da exportação."
    if "duplicada" in m:
        return "A mesma linha veio mais de uma vez: verificar a exportação no sistema de origem."
    return "Revisar na fonte."


# ------------------------------------------------------------------ as abas

def _capa(lv, c):
    res, projeto = c["resultado"], c["projeto"]
    tab = res["tabelas"]
    chegaram = sum(r["linhas_bronze"] for r in tab.values())
    na_analise = sum(r["linhas_silver"] for r in tab.values())
    descartadas = sum(r["duplicadas"] + r["quarentena"] for r in tab.values())
    pct = descartadas / chegaram if chegaram else 0.0
    validacoes = res["validacoes"]
    aprovadas = sum(1 for _, _, ok in validacoes if ok)
    n_modelo = len(c["dims"]) + len(c["fatos"]) + (1 if len(c["calendario"]) else 0)
    agora = datetime.now().strftime("%d/%m/%Y %H:%M")
    ws = lv.aba("1. Capa", f"RELATÓRIO COMPLETO — {c['nome']}",
                f"{projeto.get('descricao') or c['nome']} · Executado em {agora} · "
        f"{sum(len(r.get('arquivos', [])) for r in tab.values())} arquivo(s) lido(s)", 10,
        [22, 14, 20, 14, 20, 20, 18, 16, 12, 12])
    lv.faixa(ws, 3, "MÉTRICAS PRINCIPAIS", 10)
    cor_desc = VERDE if pct < 0.10 else (AMBAR if pct < 0.20 else VERMELHO)
    kpis = [
        ("Linhas que chegaram", chegaram, "inteiro", NAVY, "Tudo o que veio nas planilhas e sistemas (bronze)."),
        ("Linhas na análise", na_analise, "inteiro", NAVY, "O que sobrou depois da limpeza (silver): é a base dos números."),
        ("Fora da análise", pct, "percentual", cor_desc,
         "Percentual de linhas repetidas removidas e linhas com problemas separadas para revisão."),
        ("Tabelas do modelo", n_modelo, "inteiro", NAVY, "Fatos + dimensões (+ calendário) prontos para o Power BI."),
        ("Validações", f"{aprovadas} de {len(validacoes)}", "texto", VERDE if aprovadas == len(validacoes) else VERMELHO,
         "Conferências automáticas antes de publicar (grão, ligações, somas). Todas precisam passar."),
    ]
    ws.set_row(4, 22)
    ws.set_row(5, 46)
    for i, (rotulo, valor, tipo, cor, nota) in enumerate(kpis):
        col = i * 2
        ws.merge_range(4, col, 4, col + 1, rotulo, lv.fmt("texto", bold=True, bg_color=AZUL_CLARO, font_color=NAVY,
                                                         align="center"))
        ws.write_comment(4, col, nota, {"author": "Plataforma de Dados", "x_scale": 2.2})
        fmt = lv.fmt(tipo, bold=True, font_size=24, font_color=cor, align="center")
        ws.merge_range(5, col, 5, col + 1, "", fmt)
        if tipo == "texto":
            ws.write_string(5, col, str(valor), fmt)
        else:
            ws.write_number(5, col, float(valor), fmt)

    lv.faixa(ws, 7, "RESUMO DO PROCESSAMENTO DOS DADOS", 10)
    ws.merge_range(8, 0, 8, 9,
                   "Fluxo: arquivos lidos → linhas repetidas removidas → registros com problema separados para revisão → dados válidos usados nas análises.",
                   lv.nota)
    ws.set_row(8, 32)
    linhas = pd.DataFrame([{
        "Conjunto de dados": nt, "Arquivos lidos": len(r.get("arquivos", [])),
        "Arquivos repetidos ignorados": len(r.get("copias", [])),
        "Linhas recebidas": r["linhas_bronze"], "Linhas repetidas removidas": r["duplicadas"],
        "Separadas para revisão": r["quarentena"], "Usadas na análise": r["linhas_silver"],
        "Aproveitamento": r["linhas_silver"] / r["linhas_bronze"] if r["linhas_bronze"] else 0.0,
    } for nt, r in tab.items()])
    tipos = {k: "inteiro" for k in linhas.columns if k not in ("Conjunto de dados", "Aproveitamento")} | {"Aproveitamento": "percentual"}
    proxima = lv.tabela(ws, 9, linhas, tipos, {
        "Arquivos repetidos ignorados": "Arquivos com conteúdo idêntico a outro foram ignorados para evitar reprocessamento.",
        "Linhas repetidas removidas": "Registros repetidos pela mesma chave; uma cópia válida foi mantida.",
        "Separadas para revisão": "Registros com algum problema, guardados com o motivo na aba 4. Não foram apagados.",
        "Aproveitamento": "Linhas usadas na análise ÷ linhas recebidas."})
    ws.set_row(9, 62)

    lv.faixa(ws, proxima, "ÍNDICE", 10)
    aba_modelagem = "7. Modelagem" if c.get("_modelo_analitico") == "relacional" else "7. Star Schema"
    abas = [aba_modelagem if a == "7. Star Schema" else a for a in ABAS[1:]] + ([ABA_ML] if c.get("_ml") else [])
    for i, aba in enumerate(abas, start=1):
        ws.write_url(proxima + i, 0, _link_aba(aba), lv.link, f"→ {aba}")
        ws.merge_range(proxima + i, 2, proxima + i, 9, O_QUE_TEM[aba], lv.nota)
    ws.write(proxima + len(abas) + 2, 0, "💡 Passe o mouse nos cabeçalhos com triângulo vermelho: aparece a "
             "explicação de cada número.", lv.nota)
    return {"chegaram": chegaram, "na_analise": na_analise, "descartadas": descartadas, "pct": pct, "cor": cor_desc}


def _qualidade(lv, c):
    projeto = c["projeto"]
    sql_amostral = bool(c.get("_sql_governanca"))
    ws = lv.aba("2. Qualidade", "QUALIDADE DOS DADOS (DATA QUALITY)",
                ("Perfil da amostra por coluna. Regras de validação não executadas nesta aba; consulte Anomalias e Governança."
                 if sql_amostral else
                 "Uma linha por coluna lida das planilhas. Ordenado das colunas com mais problema para as com menos."),
                12, [16, 22, 10, 26, 12, 11, 11, 11, 12, 11, 11, 22])
    linhas = []
    for q in c["qualidade"]:
        nt, nome = q["tabela"], q["coluna"]
        col_cfg = (projeto["tabelas"][nt]["colunas"].get(nome) or {})
        regra = []
        if col_cfg.get("obrigatoria") or nome in cfg._lista(projeto["tabelas"][nt].get("chave")):
            regra.append("obrigatória")
        if col_cfg.get("minimo") is not None or col_cfg.get("maximo") is not None:
            regra.append(f"faixa {col_cfg.get('minimo', '…')} a {col_cfg.get('maximo', '…')}")
        if col_cfg.get("valores"):
            regra.append(f"lista de {len(col_cfg['valores'])} valores")
        if col_cfg.get("padronizar"):
            regra.append("padronizar")
        if col_cfg.get("mapa"):
            regra.append("de-para")
        total = c["resultado"]["tabelas"][nt]["linhas_bronze"] or 1
        problemas = (q.get("invalidos") or 0) + (q.get("fora_da_faixa") or 0) + (q.get("fora_da_lista") or 0)
        preenchido_pct = q.get("preenchido_%")
        preenchido = float(preenchido_pct) / 100 if preenchido_pct is not None and pd.notna(preenchido_pct) else None
        s = c["silver"][nt][nome] if nome in c["silver"][nt] else pd.Series(dtype=object)
        if sql_amostral and not len(s):
            status = "Sem linhas na amostra"
        elif sql_amostral:
            status = "Perfil da amostra"
        elif problemas / total >= 0.05:
            status = "❌ Muitos inválidos"
        elif preenchido is not None and preenchido < 0.5:
            status = "⚠️ Mais da metade vazia"
        elif problemas:
            status = "⚠️ Teve correção"
        else:
            status = "✅ OK"
        linhas.append({
            "Tabela": nt, "Coluna": nome, "Tipo": q.get("tipo"), "Regra": ", ".join(regra) or "–",
            "Preenchido": preenchido if preenchido is not None else "n/d", "Ilegíveis": "n/d" if sql_amostral else q.get("invalidos", 0),
            "Fora da faixa": "n/d" if sql_amostral else q.get("fora_da_faixa", 0),
            "Fora da lista": "n/d" if sql_amostral else q.get("fora_da_lista", 0),
            "Grafias unificadas": "n/d" if sql_amostral else q.get("variacoes_unificadas", 0),
            "Únicos": int(s.nunique()) if len(s) else ("n/d" if sql_amostral else 0),
            "Atípicos": _atipicos(s) if q.get("tipo") in ("numero", "inteiro") else 0,
            "Status": status, "_ok": status.startswith("✅"), "_problemas": problemas / total, "_vazio": 1 - preenchido if preenchido is not None else 0,
        })
    df = (pd.DataFrame(linhas).sort_values(["_ok", "_problemas", "_vazio"], ascending=[True, False, False])
          .drop(columns=["_ok", "_problemas", "_vazio"]).reset_index(drop=True))
    cores = {"✅": VERDE, "⚠": "#7A5C00", "❌": VERMELHO}
    destaques = {(i, "Status"): {"bold": True, "font_color": cores.get(st[0], NAVY)} for i, st in enumerate(df["Status"])}
    inicio_tabela = 3
    preenchidos_num = pd.to_numeric(df["Preenchido"], errors="coerce")
    vazias = df.assign(Vazio=1 - preenchidos_num).sort_values("Vazio", ascending=False).head(12)
    vazias = vazias[vazias["Vazio"] > 0]
    if len(vazias):
        for i, r in enumerate(vazias.itertuples(), start=3):          # dados do gráfico (colunas escondidas)
            ws.write(i, 14, f"{r.Coluna} ({r.Tabela})")
            ws.write_number(i, 15, float(r.Vazio))
        ws.set_column(14, 15, None, None, {"hidden": True})
        criticas = vazias[vazias["Vazio"] > 0.20]
        titulo = (f"{len(criticas)} coluna(s) com mais de 20% vazio: "
                  + ", ".join(f"{r.Coluna} ({r.Tabela})" for r in criticas.head(3).itertuples())
                  + (" ..." if len(criticas) > 3 else "") + ". Use com cuidado nas análises."
                  if len(criticas) else "Nenhuma coluna passa de 20% vazio: as colunas estão bem preenchidas.")
        g = lv.wb.add_chart({"type": "bar"})
        g.show_hidden_data()
        g.add_series({"name": "% vazio", "categories": ["2. Qualidade", 3, 14, 2 + len(vazias), 14],
                      "values": ["2. Qualidade", 3, 15, 2 + len(vazias), 15],
                      "points": [{"fill": {"color": VERMELHO if v > 0.20 else CINZA_BARRA}} for v in vazias["Vazio"]],
                      "gap": 45, "data_labels": _rotulos("0%")})
        _grafico_limpo(g, mostrar_valores=True)
        g.set_y_axis({"reverse": True, "interval_unit": 1, "interval_tick": 1,
                      "label_position": "next_to",
                      "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
                      "line": {"color": BORDA}, "major_tick_mark": "none"})
        g.set_x_axis({"visible": False, "major_gridlines": {"visible": False}})
        altura = 30 + 28 * len(vazias)
        g.set_size({"width": 760, "height": altura})
        inicio_tabela = _bloco_grafico(lv, ws, 3, 0, 11, titulo, "Colunas com algum vazio, da mais para a menos "
                                       "vazia. Em vermelho: acima de 20%. Detalhe de todas as colunas na tabela abaixo.",
                                       g, altura)
        lv.faixa(ws, inicio_tabela, "TODAS AS COLUNAS (das com mais problema para as com menos)", 12)
        inicio_tabela += 1
    lv.tabela(ws, inicio_tabela, df, {"Preenchido": "percentual", "Ilegíveis": "inteiro", "Fora da faixa": "inteiro",
                                      "Fora da lista": "inteiro", "Grafias unificadas": "inteiro", "Únicos": "inteiro",
                                      "Atípicos": "inteiro"}, {
        "Tipo": "O tipo declarado nas regras (texto, número, data...).",
        "Regra": "O que o projetos.yaml exige desta coluna.",
        "Preenchido": "% das linhas com valor. Coluna muito vazia serve pouco para análise.",
        "Ilegíveis": "Valores que não deu para ler no tipo certo (ex.: 'abc' num campo de número).",
        "Fora da faixa": "Números abaixo do mínimo ou acima do máximo definido: ficam separados para revisão.",
        "Grafias unificadas": "Quantas grafias diferentes viraram uma só ('sp ', 'SP', 'São Paulo' → 'SP').",
        "Atípicos": "Valores muito fora do comum (bem além da metade do meio). Podem ser erro OU um evento real raro: "
                    "eles NÃO são removidos, só apontados.",
    }, destaques=destaques)
    if inicio_tabela == 3:
        ws.freeze_panes(4, 2)
    return df


def _br(x, moeda=False, casas=2):
    texto = f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    from motor_lake import config as _cfg
    return (f"{_cfg.simbolo_atual()} " if moeda else "") + texto


def _como_ler(s, moeda):
    """Uma frase em português para o número: qual valor resume a coluna e por quê."""
    if s.empty:
        return "Sem valores."
    inteiros = not moeda and bool((s % 1 == 0).all())       # quantidade: "1", não "1,00"

    def num(x, moeda):
        return _br(x, moeda, 0 if inteiros and float(x).is_integer() else 2)
    minimo, media, mediana = s.min(), s.mean(), s.median()
    no_minimo = (s == minimo).mean()
    if no_minimo >= 0.5 and s.max() > minimo:
        acima = (s > minimo).mean()
        return (f"{no_minimo:.0%} das linhas estão em {num(minimo, moeda)}; só {acima:.0%} têm valor acima disso. "
                f"Para entender esses casos, olhe a média só deles ({num(s[s > minimo].mean(), moeda)}).")
    assimetria = float(s.skew()) if len(s) > 2 else 0.0
    if assimetria > 1:
        return (f"Poucos valores altos puxam a média ({num(media, moeda)}) para cima. "
                f"O valor típico é a mediana: {num(mediana, moeda)}.")
    if assimetria < -1:
        return (f"Poucos valores baixos puxam a média ({num(media, moeda)}) para baixo. "
                f"O valor típico é a mediana: {num(mediana, moeda)}.")
    return f"Equilibrada: média e mediana contam a mesma história (valor típico perto de {num(mediana, moeda)})."


def _descritiva(lv, c):
    projeto = c["projeto"]
    ws = lv.aba("3. Descritiva", "ANÁLISE DESCRITIVA (DESCRIPTIVE STATS)",
                "Calculada sobre os dados limpos (silver). Colunas pessoais ficam de fora (LGPD). "
                "Passe o mouse nos cabeçalhos para a explicação de cada número.", 12,
                [14, 20, 10, 14, 14, 13, 14, 14, 14, 14, 11, 62])
    lv.faixa(ws, 3, "A — NÚMEROS", 12)
    linhas, destaques = [], {}
    for nt, df in c["silver"].items():
        for nome in _colunas_numericas(nt, df, projeto):
            s = pd.to_numeric(df[nome], errors="coerce").dropna()
            assim = float(s.skew()) if len(s) > 2 else 0.0
            eh_moeda = _moeda(nome, projeto)
            linhas.append({"Tabela": nt, "Coluna": nome, "Linhas": len(s), "Média": s.mean(), "Mediana": s.median(),
                           "Menor": s.min(), "Metade do meio: de": s.quantile(0.25), "até": s.quantile(0.75),
                           "Maior": s.max(), "Variação (desvio padrão)": s.std(), "Assimetria": assim,
                           "Como ler": _como_ler(s, eh_moeda), "_moeda": eh_moeda})
    proxima = 5
    if linhas:
        df = pd.DataFrame(linhas)
        # moeda e decimal na mesma tabela: escreve linha a linha com o formato certo
        tabela = df.drop(columns="_moeda")
        valores = ("Média", "Mediana", "Menor", "Metade do meio: de", "até", "Maior", "Variação (desvio padrão)")
        for i, (eh_moeda, assim) in enumerate(zip(df["_moeda"], df["Assimetria"])):
            for col in valores:
                destaques[(i, col)] = {"num_format": FORMATO_EXCEL["moeda"] if eh_moeda else "[$-416]#,##0.00",
                                       **({"bold": True} if col == "Mediana" else {})}
            if abs(assim) > 1:
                destaques[(i, "Assimetria")] = {"bg_color": AMBAR}
        proxima = lv.tabela(ws, 4, tabela, {"Linhas": "inteiro", "Assimetria": "decimal2",
                                            **{k: "decimal2" for k in valores}}, {
            "Média": "Soma dividida pela quantidade. Cuidado: poucos valores muito altos puxam a média para cima.",
            "Mediana": "O valor do MEIO quando tudo é posto em ordem: metade das linhas fica abaixo, metade acima. "
                       "Não é puxada por extremos, por isso costuma ser o melhor 'valor típico'.",
            "Metade do meio: de": "Tirando os 25% menores e os 25% maiores, a metade que sobra começa aqui. "
                                  "(Em estatística: 1º quartil, Q1.)",
            "até": "... e termina aqui. Entre 'de' e 'até' está a metade das linhas: a faixa do valor comum, "
                   "sem os extremos. (Em estatística: 3º quartil, Q3.)",
            "Variação (desvio padrão)": "O quanto os valores se afastam da média, em geral. Pequeno = valores "
                                        "parecidos; grande = valores muito diferentes entre si.",
            "Assimetria": "0 = equilibrada. Amarelo (acima de 1) = poucos valores muito altos puxam a média: "
                          "use a mediana para resumir.",
            "Como ler": "A leitura pronta: qual número usar para resumir esta coluna numa apresentação.",
        }, destaques=destaques)
        ex = df.sort_values("_moeda", ascending=False).iloc[0]        # o exemplo usa uma coluna do PRÓPRIO projeto
        de, ate = _br(ex["Metade do meio: de"], ex["_moeda"]), _br(ex["até"], ex["_moeda"])
        ws.merge_range(proxima - 1, 0, proxima - 1, 11,
                       f"Como ler a 'metade do meio' (exemplo: {_legivel(ex['Coluna']).lower()}): metade das linhas "
                       f"está entre {de} e {ate}; 1 em cada 4 fica abaixo de {de} e 1 em cada 4 fica acima de {ate}.",
                       lv.nota)
        ws.set_row(proxima - 1, 30)
        _regua_guia(lv, ws, proxima, 0, 12)     # 25% menores | METADE DO MEIO | 25% maiores
        proxima += 2
    else:
        ws.write(4, 0, "Nenhuma coluna numérica (além de chaves e códigos) neste projeto.", lv.nota)
    lv.faixa(ws, proxima, "B — CATEGORIAS", 12)
    cats = []
    for nt, df in c["silver"].items():
        if nt in _referencias(projeto):
            continue
        for nome, col in (projeto["tabelas"][nt].get("colunas") or {}).items():
            col = col or {}
            if col.get("tipo", "texto") not in ("texto", "booleano") or nome not in df or _pessoal(nome, col.get("tipo"), col.get("classificacao")):
                continue
            s = df[nome].dropna().astype(str)
            if s.empty or s.nunique() > 1000:
                continue
            vc = s.value_counts()
            cats.append({"Tabela": nt, "Coluna": nome, "Preenchidos": len(s), "Únicos": len(vc),
                         "Mais frequente": vc.index[0], "Vezes": int(vc.iloc[0]), "% do mais frequente": vc.iloc[0] / len(s),
                         "Variedade": "Baixa" if len(vc) < 10 else ("Média" if len(vc) < 50 else "Alta")})
    if cats:
        lv.tabela(ws, proxima + 1, pd.DataFrame(cats), {"Preenchidos": "inteiro", "Únicos": "inteiro", "Vezes": "inteiro",
                                                        "% do mais frequente": "percentual"}, {
            "Variedade": "Baixa (< 10 valores): ótima para gráfico. Alta (50+): melhor em tabela ou agrupada.",
            "% do mais frequente": "Acima de 90%: quase todo mundo igual, a coluna diz pouco."})
    ws.freeze_panes(5, 2)


def _anomalias(lv, c, capa):
    res = c["resultado"]
    ws = lv.aba("4. Anomalias", "ANOMALIAS E ERROS (ANOMALIES & ERRORS)",
                "Tudo o que NÃO entrou nos números, com o motivo, um exemplo e o que fazer. Nada some sem registro.",
                9, [5, 16, 40, 18, 12, 12, 24, 12, 52])
    pct = capa["pct"]
    texto = ("🟢 Descarte dentro do esperado (abaixo de 10%)" if pct < 0.10 else
             "⚠️ Descarte acima do esperado (10% a 20%): vale olhar a fonte" if pct < 0.20 else
             "🔴 Descarte crítico (20% ou mais): revisar a fonte antes de usar os números")
    lv.banner(ws, 3, f"{texto} · {capa['descartadas']:,} de {capa['chegaram']:,} linhas".replace(",", "."), capa["cor"], 9)
    projeto = c["projeto"]
    linhas = []
    for nt, q in c["quarentenas"].items():
        cols_cfg = projeto["tabelas"][nt]["colunas"]
        for _, motivo, idx in _motivos(nt, q):
            coluna = motivo.split(":")[0].strip() if ":" in motivo else "*"
            exemplo = "–"
            if coluna in cols_cfg and f"original_{coluna}" in q:
                if _pessoal(coluna, (cols_cfg[coluna] or {}).get("tipo"), (cols_cfg[coluna] or {}).get("classificacao")):
                    exemplo = "(dado pessoal, oculto)"
                else:
                    valores = q.iloc[idx][f"original_{coluna}"].dropna()
                    exemplo = str(valores.iloc[0])[:40] if len(valores) else "(vazio)"
                    if exemplo.strip() == "" or exemplo == "nan":
                        exemplo = "(vazio)"
            linhas.append({"Tabela": nt, "Motivo": motivo, "Coluna": coluna, "Linhas": len(idx), "Exemplo": exemplo})
    for nt, r in res["tabelas"].items():
        if r["duplicadas"]:
            linhas.append({"Tabela": nt, "Motivo": "linha duplicada (mesma chave)", "Coluna": " + ".join(
                cfg._lista(projeto["tabelas"][nt].get("chave"))), "Linhas": r["duplicadas"], "Exemplo": "2 iguais → 1 fica"})
    if linhas:
        df = pd.DataFrame(linhas).sort_values("Linhas", ascending=False).reset_index(drop=True)
        total = capa["chegaram"] or 1
        df.insert(0, "#", range(1, len(df) + 1))
        df["% do que chegou"] = df["Linhas"] / total
        df["Soma até aqui"] = df["Linhas"].cumsum() / df["Linhas"].sum()
        df["O que fazer"] = df["Motivo"].map(_acao)
        df = df[["#", "Tabela", "Motivo", "Coluna", "Linhas", "% do que chegou", "Exemplo", "Soma até aqui", "O que fazer"]]
        top = df.head(10)
        # os "poucos vitais" do Pareto: os motivos que, somados, chegam a 80% do descartado
        vitais = max(int((top["Soma até aqui"].shift(fill_value=0) < 0.80).sum()), 1)
        explica = float(top["Soma até aqui"].iloc[vitais - 1])
        titulo = (f"{'O primeiro motivo explica' if vitais == 1 else f'Os {vitais} primeiros motivos explicam'} "
                  f"{explica:.0%} das linhas descartadas: corrigir {'ele' if vitais == 1 else 'eles'} resolve quase tudo.")
        for i, r in enumerate(top.itertuples(), start=5):              # dados do gráfico (colunas escondidas)
            ws.write(i, 12, f"{r.Motivo} ({r.Tabela})")
            ws.write_number(i, 13, float(r.Linhas))
        ws.set_column(12, 13, None, None, {"hidden": True})
        g = lv.wb.add_chart({"type": "bar"})
        g.show_hidden_data()
        g.add_series({"name": "Linhas", "categories": ["4. Anomalias", 5, 12, 4 + len(top), 12],
                      "values": ["4. Anomalias", 5, 13, 4 + len(top), 13], "gap": 45,
                      "points": [{"fill": {"color": AZUL_DESTAQUE if i < vitais else CINZA_BARRA}} for i in range(len(top))],
                      "data_labels": _rotulos()})
        _grafico_limpo(g, mostrar_valores=True)
        g.set_y_axis({"reverse": True, "interval_unit": 1, "interval_tick": 1,
                      "label_position": "next_to",
                      "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
                      "line": {"color": BORDA}, "major_tick_mark": "none"})
        g.set_x_axis({"visible": False, "major_gridlines": {"visible": False}})
        altura = 30 + 32 * len(top)
        g.set_size({"width": 900, "height": altura})
        inicio = _bloco_grafico(lv, ws, 5, 1, 8, titulo, "Motivos do maior para o menor (Pareto). Em azul, os que "
                                "somam 80% do descartado: comece por eles.", g, altura)
        lv.faixa(ws, inicio, "O DETALHE: CADA MOTIVO, UM EXEMPLO E O QUE FAZER", 9)
        lv.tabela(ws, inicio + 1, df, {"#": "inteiro", "Linhas": "inteiro", "% do que chegou": "percentual",
                                       "Soma até aqui": "percentual"}, {
            "% do que chegou": "Linhas com este motivo ÷ tudo o que chegou. Acima de 10% = alerta.",
            "Soma até aqui": "Soma correndo de cima para baixo (leitura de Pareto): os primeiros motivos costumam explicar quase tudo. Corrija esses primeiro.",
            "Exemplo": "Um valor real que veio na planilha. Dado pessoal fica oculto (LGPD).",
            "O que fazer": "A ação sugerida. Essas linhas são preservadas; após corrigir a fonte, podem voltar na próxima execução."})
        return df
    ws.write(5, 0, "Nenhuma linha foi descartada: tudo o que chegou entrou na análise.", lv.nota)
    return pd.DataFrame()


def _correlacoes(lv, c):
    projeto = c["projeto"]
    ws = lv.aba("5. Correlações", "CORRELAÇÕES (CORRELATIONS)",
                "De −1 a 1: o quanto dois números sobem (azul) ou descem (vermelho) juntos. Correlação não prova causa.",
                10, [18, 16, 16, 12, 12, 22, 58, 12, 12, 12])
    linha, pares = 3, []
    for nt, df in c["silver"].items():
        cols = _colunas_numericas(nt, df, projeto)[:9]
        if len(cols) < 2:
            continue
        m = df[cols].apply(pd.to_numeric, errors="coerce").corr()
        lv.faixa(ws, linha, f"TABELA {nt.upper()}", 10)
        ws.set_row(linha + 1, 32)
        ws.write(linha + 1, 0, "", lv.cab)
        for j, nome in enumerate(cols, start=1):
            ws.write(linha + 1, j, _legivel(nome), lv.cab)
        for i, a in enumerate(cols):
            ws.write(linha + 2 + i, 0, _legivel(a), lv.fmt("texto", bold=True))
            for j, b in enumerate(cols, start=1):
                v = _num(m.loc[a, b])
                fmt = lv.fmt("decimal2", align="center")
                ws.write_number(linha + 2 + i, j, v, fmt) if v is not None else ws.write_blank(linha + 2 + i, j, None, fmt)
                if j - 1 > i and v is not None:
                    pares.append((nt, a, b, v))
        ws.conditional_format(linha + 2, 1, linha + 1 + len(cols), len(cols), {
            "type": "3_color_scale", "min_type": "num", "min_value": -1, "min_color": "#E06666",
            "mid_type": "num", "mid_value": 0, "mid_color": "#FFFFFF", "max_type": "num", "max_value": 1,
            "max_color": "#5B8DD6"})
        linha += len(cols) + 3
    if not pares:
        ws.write(3, 0, "É preciso pelo menos duas colunas numéricas na mesma tabela para medir correlação.", lv.nota)
        return []
    pares.sort(key=lambda p: abs(p[3]), reverse=True)
    lv.faixa(ws, linha, "OS 10 PARES MAIS FORTES", 10)

    def leitura(v):
        if abs(v) > 0.9:
            return "⚠️ Quase iguais: uma costuma ser conta da outra (ex.: valor = quantidade × preço)."
        if abs(v) > 0.7:
            return "Andam muito juntas."
        if abs(v) > 0.4:
            return "Relação moderada: vale investigar."
        return "Relação fraca."
    df = pd.DataFrame([{"Tabela": nt, "Coluna A": _legivel(a), "Coluna B": _legivel(b), "Correlação": v,
                        "Força": "Forte" if abs(v) > 0.7 else ("Moderada" if abs(v) > 0.4 else "Fraca"),
                        "Direção": "↗ sobem juntas" if v >= 0 else "↘ uma sobe, a outra desce", "Leitura": leitura(v)}
                       for nt, a, b, v in pares[:10]])
    lv.tabela(ws, linha + 1, df, {"Correlação": "decimal2"}, {
        "Força": "Forte acima de 0,7 · moderada de 0,4 a 0,7 · fraca abaixo de 0,4 (em valor absoluto).",
        "Leitura": "Acima de 0,9: provavelmente uma coluna é calculada a partir da outra. Para análise, use só uma."})
    return pares


# ------------------------------------------------------------------ padrão visual dos gráficos
# Regras (Storytelling with Data, IBCS, guias de dashboard em Excel):
#   * o título é a CONCLUSÃO e fica numa célula acima do gráfico (o gráfico não tem título próprio);
#   * cinza para o contexto, UMA cor para o que importa;
#   * sem borda, sem grade, sem eixo de números quando o número já está escrito na barra;
#   * fonte pequena e cinza nos eixos: o olho vai para as barras, não para a moldura.
CINZA_BARRA, AZUL_DESTAQUE, CINZA_TEXTO = "#C9CED6", "#2F5597", "#404040"
FONTE_GRAFICO = "Segoe UI"


def _grafico_limpo(g, eixo_categorias=None, mostrar_valores=False, formato_valores="[$-416]#,##0"):
    """Tira a moldura do Excel: borda, grade, legenda, título e (opcional) o eixo dos números."""
    g.set_title({"none": True})
    g.set_legend({"none": True})
    g.set_chartarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    g.set_plotarea({"border": {"none": True}, "fill": {"none": True}})
    fonte = {"name": FONTE_GRAFICO, "size": 8, "color": CINZA_TEXTO}
    g.set_x_axis({"num_font": fonte, "line": {"color": BORDA}, "major_tick_mark": "none",
                  "interval_unit": 1, "interval_tick": 1,
                  "label_position": "next_to", **(eixo_categorias or {})})
    g.set_y_axis({"visible": not mostrar_valores, "num_font": fonte, "major_gridlines": {"visible": False},
                  "line": {"none": True}, **({"num_format": formato_valores} if not mostrar_valores else {})})


def _eixo_categorias(n_categorias, tamanho=9, rotacionar=False):
    """Um rótulo por categoria, sempre: o renderizador (Excel/LibreOffice)
    nunca pode pular nome por falta de espaço. Se apertar, a fonte encolhe
    (e o chamador aumenta a área/rotaciona), mas nenhum nome some."""
    n = max(int(n_categorias or 0), 1)
    fonte = 7 if n > 18 else 8 if n > 12 else tamanho
    eixo = {"interval_unit": 1, "interval_tick": 1,
            "label_position": "next_to",
            "num_font": {"name": FONTE_GRAFICO, "size": fonte,
                         "color": CINZA_TEXTO}}
    if rotacionar:
        eixo["num_font"]["rotation"] = -45
    return eixo


def _eixo_categorias_barra(n_categorias):
    """Eixo de categorias da barra horizontal (set_y_axis no XlsxWriter).

    Contrato para qualquer renderizador (Excel, LibreOffice, iPhone):
    os dados são gravados do MAIOR para o menor e o eixo de categorias
    é invertido explicitamente (orientation=maxMin no XML). Quem honra
    a inversão põe o maior em cima; quem ignora e desenha na ordem dos
    dados também põe o maior em cima. Nome uma vez só, à esquerda."""
    eixo = _eixo_categorias(n_categorias, tamanho=9)
    eixo["reverse"] = True
    eixo["label_position"] = "next_to"
    return eixo


def _eixo_valores_barra(formato, maximo=None):
    """Eixo de valores da barra horizontal (set_x_axis no XlsxWriter):
    sempre começando em zero, nunca truncado."""
    eixo = {"min": 0, "major_gridlines": {"visible": True, "line": {"color": "#E5E7EB"}},
            "num_format": formato, "label_position": "low",
            "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO}}
    if maximo:
        eixo["max"] = maximo
    return eixo


def _ordenar_ranking_barra(categorias, series):
    """Ranking de série única gravado do maior para o menor."""
    if len(series) != 1:
        return categorias, series
    valores = list(series[0][1])
    ordem = sorted(range(len(categorias)),
                   key=lambda i: (_num(valores[i]) is not None, _num(valores[i]) or 0),
                   reverse=True)
    return ([categorias[i] for i in ordem],
            [(series[0][0], [valores[i] for i in ordem])])


def _altura_barras(n_categorias, altura_base=300):
    """Altura para caber todos os nomes: ~26px por categoria + título/eixo."""
    return max(int(altura_base), 76 + 26 * max(int(n_categorias or 0), 1))


def _rotulos(formato="[$-416]#,##0"):
    return {"value": True, "num_format": formato, "position": "outside_end",
            "font": {"name": FONTE_GRAFICO, "size": 8, "color": CINZA_TEXTO}}



def _fmt_rotulo(v):
    if v is None: return ""
    if abs(v) >= 1000: return f"{v:,.0f}".replace(",", ".")
    if abs(v) >= 100: return f"{v:.0f}"
    return f"{v:.1f}".replace(".", ",")


def _indices_rotulo_linha(vals, maximo=9):
    """Pontos-chave da linha: início, fim, mínimo, máximo e viradas
    (mudança de direção), espaçados para não amontoar."""
    limpos=[(v,i) for i,v in enumerate(vals) if v is not None]
    if not limpos: return set()
    n=len(vals)
    prioridade=[0,n-1,min(limpos)[1],max(limpos)[1]]
    viradas=[]
    for i in range(1,n-1):
        a,b,c=vals[i-1],vals[i],vals[i+1]
        if None in (a,b,c): continue
        if (b-a)*(c-b)<0:  # subia e passou a descer, ou o contrário
            viradas.append((abs(b-a)+abs(c-b),i))
    prioridade += [i for _,i in sorted(viradas,reverse=True)]
    idx=[]
    for i in prioridade:
        if vals[i] is None or i in idx: continue
        if idx and i not in (0,n-1) and min(abs(i-j) for j in idx)<2: continue
        idx.append(i)
        if len(idx)>=maximo: break
    return set(idx)


def _rotulos_sem_amontoar(tipo, valores, formato, serie_idx=0, n_series=1, totais=None):
    """Rótulo de dados legível, nunca amontoado.

    Linha/área com muitos pontos (ou série de apoio, ex.: média móvel):
    só primeiro, último, mínimo e máximo da série principal — o número
    completo está na tabela de apoio. Empilhado: segmento menor que 7%
    do total não ganha rótulo dentro (não cabe). Coluna com muitas
    categorias: um rótulo a cada passo, mais o maior. Barra horizontal
    mantém todos (a altura cresce com as categorias)."""
    vals=[_num(v) for v in valores]
    n=len(vals)
    base={"value":True,"num_format":formato,
          # "above" não existe em gráfico de área: o XlsxWriter
          # descartava os rótulos inteiros (gráfico sem número)
          "position":"center" if tipo in ("column_stacked","area") else "above" if tipo=="line" else "outside_end",
          "font":{"name":FONTE_GRAFICO,"size":8,"bold":tipo=="column_stacked",
                  "color":BRANCO if tipo=="column_stacked" else NAVY}}
    if tipo in ("line","area"):
        if serie_idx>0:
            return None
        base["font"]={"name":FONTE_GRAFICO,"size":9,"bold":True,"color":NAVY}
        if n<=14 and n_series==1:
            return base
        idx=_indices_rotulo_linha(vals)
        base["custom"]=[{"value":_fmt_rotulo(vals[i])} if i in idx and vals[i] is not None else {"delete":True} for i in range(n)]
        return base
    if tipo=="column_stacked" and totais:
        base["custom"]=[{"value":_fmt_rotulo(vals[i])} if vals[i] is not None and totais[i] and abs(vals[i])>=0.07*abs(totais[i]) else {"delete":True} for i in range(n)]
        return base
    if tipo=="column" and n>12:
        passo=max(1,round(n/10))
        idx=set(range(0,n,passo))|{n-1}
        limpos=[(v,i) for i,v in enumerate(vals) if v is not None]
        if limpos: idx.add(max(limpos)[1])
        base["custom"]=[{"value":_fmt_rotulo(vals[i])} if i in idx and vals[i] is not None else {"delete":True} for i in range(n)]
        return base
    return base


def _rotulos_dispersao_sem_amontoar(valores_x, valores_y, maximo=12, nomes=None):
    """Nome em toda bolinha quando cabe (até 20 pontos, fonte menor e
    posição à direita); acima disso, extremos e espaçados."""
    n=len(valores_y)
    if n<=20:
        fonte={"name":FONTE_GRAFICO,"size":8 if n>12 else 9,"bold":True,"color":NAVY}
        if nomes:
            # bolinhas próximas: alterna a posição do nome para não amontoar
            ordem=sorted(range(n), key=lambda i: (_num(valores_x[i]) or 0, _num(valores_y[i]) or 0))
            posicoes={}
            xs=[_num(v) for v in valores_x if _num(v) is not None]
            ys=[_num(v) for v in valores_y if _num(v) is not None]
            amp_x=(max(xs)-min(xs)) or 1; amp_y=(max(ys)-min(ys)) or 1
            anterior=None; alterna=0
            for i in ordem:
                perto = anterior is not None and abs((_num(valores_x[i]) or 0)-(_num(valores_x[anterior]) or 0))<0.09*amp_x \
                    and abs((_num(valores_y[i]) or 0)-(_num(valores_y[anterior]) or 0))<0.09*amp_y
                if perto:
                    alterna+=1
                    posicoes[i]=["above","below","left"][alterna%3]
                else:
                    posicoes[i]="right"; alterna=0
                anterior=i
            return {"category":True,"position":"right","font":fonte,
                    "custom":[{"value":str(nomes[i]),"position":posicoes[i]} for i in range(n)]}
        return {"category":True,"position":"right","font":fonte}
    ordem=sorted(range(n), key=lambda i: (_num(valores_x[i]) or 0))
    passo=max(1,round(n/maximo))
    idx=set(ordem[::passo][:maximo])
    ys=[(_num(v),i) for i,v in enumerate(valores_y) if _num(v) is not None]
    if ys: idx.add(max(ys)[1])
    return {"category":True,"position":"right","font":{"name":FONTE_GRAFICO,"size":9,"bold":True,"color":NAVY},
            "custom":[{"value":str(nomes[i])} if i in idx and nomes else {} if i in idx else {"delete":True} for i in range(n)]}

def _bloco_grafico(lv, ws, linha, coluna, ultima_coluna, titulo, subtitulo, g, altura_px):
    """Título-conclusão + subtítulo + gráfico, ANTES da tabela de detalhe. Devolve a próxima linha livre.
    (Gráfico abaixo de tabela com texto longo fica por cima dela quando as linhas crescem para caber o texto.)"""
    ws.merge_range(linha, coluna, linha, ultima_coluna, titulo,
                   lv.fmt("texto", bold=True, font_size=12, font_color=NAVY, border=0, valign="vcenter"))
    ws.merge_range(linha + 1, coluna, linha + 1, ultima_coluna, subtitulo,
                   lv.fmt("texto", font_size=9, font_color=CINZA_TEXTO, border=0, valign="top"))
    ws.set_row(linha, 24)
    ws.set_row(linha + 1, 18)
    ws.insert_chart(linha + 2, coluna, g, {"object_position": 1})
    return linha + 2 + int(np.ceil(altura_px / 20)) + 1


def _faixas(s, moeda):
    """
    As barras do histograma, legíveis. Devolve (rótulos, contagens, limites), na ordem do eixo:
      * coluna de poucos inteiros (1, 2, 3...): uma barra por valor;
      * muitos zeros (ex.: desconto): a barra "zero" fica separada, senão ela esmaga as outras;
      * cauda longa (poucos valores enormes): as barras vão até 95% dos dados e o resto vira "acima de X".
    'limites' = (menor, maior) de cada barra: serve para pintar as barras da metade do meio.
    """
    if (s % 1 == 0).all() and s.nunique() <= 15:
        contagem = s.value_counts().sort_index()
        return ([_br(v, moeda, 0) for v in contagem.index], [int(v) for v in contagem.values],
                [(float(v), float(v)) for v in contagem.index])

    def curto(x):
        return _br(x, moeda, 0 if abs(x) >= 100 else 1)
    rotulos, contagens, limites = [], [], []
    resto = s
    if s.min() >= 0 and (s == 0).mean() >= 0.3:
        rotulos.append(f"zero ({curto(0)})")
        contagens.append(int((s == 0).sum()))
        limites.append((0.0, 0.0))
        resto = s[s > 0]
    if resto.empty:
        return rotulos, contagens, limites
    teto = float(resto.max())
    cauda = 0
    if len(resto) > 20 and float(resto.skew()) > 1:
        p95 = float(resto.quantile(0.95))
        if teto > 1.5 * p95 > 0:
            teto, cauda = p95, int((resto > p95).sum())
    valores, bordas = np.histogram(resto[resto <= teto], bins=6, range=(float(resto.min()), teto))
    rotulos += [f"{curto(bordas[i])} a {curto(bordas[i + 1])}" for i in range(len(valores))]
    contagens += [int(v) for v in valores]
    limites += [(float(bordas[i]), float(bordas[i + 1])) for i in range(len(valores))]
    if cauda:
        rotulos.append(f"acima de {curto(teto)}")
        contagens.append(cauda)
        limites.append((teto, float("inf")))
    return rotulos, contagens, limites


def _regua_guia(lv, ws, linha, coluna, largura):
    """Explica a faixa central sem exigir vocabulário estatístico."""
    cinza = lv.fmt("texto", bg_color="#E7EAEE", font_color=CINZA_TEXTO, align="center", border=0, font_size=9)
    azul = lv.fmt("texto", bg_color=AZUL_DESTAQUE, font_color=BRANCO, align="center", bold=True, border=0, font_size=9)
    um = max(largura // 4, 1)
    meio = largura - 2 * um
    ws.merge_range(linha, coluna, linha, coluna + um - 1, "25% dos menores valores", cinza)
    ws.merge_range(linha, coluna + um, linha, coluna + um + meio - 1,
                   "50% centrais: faixa dos valores mais comuns", azul)
    ws.merge_range(linha, coluna + um + meio, linha, coluna + largura - 1, "25% dos maiores valores", cinza)
    ws.set_row(linha, 20)


def _frase_distribuicao(s, moeda, rotulo):
    """Resumo em linguagem direta sobre onde os valores costumam ficar."""
    q1, valor_tipico, q3 = s.quantile(0.25), s.median(), s.quantile(0.75)
    inteiros = not moeda and bool((s % 1 == 0).all())
    casas = 0 if inteiros else 2
    if q1 == q3:
        texto = f"Pelo menos metade dos registros tem {rotulo} igual a {_br(valor_tipico, moeda, casas)}"
        acima = (s > q3).mean()
        return texto + (f". {acima:.0%} ficam acima desse valor." if acima else ".")
    return (f"Metade dos registros fica entre {_br(q1, moeda, casas)} e {_br(q3, moeda, casas)}; "
            f"o valor típico é {_br(valor_tipico, moeda, casas)}.")


def _distribuicoes(lv, c):
    """
    Um painel de CARTÕES, dois por linha. Cada cartão:
      título (a coluna) · frase-conclusão · 3 indicadores · histograma com a metade do meio em azul.
    """
    projeto = c["projeto"]
    LARG_CARTAO, ESPACO = 7, 1                      # colunas por cartão e o corredor entre eles
    total_cols = 2 * LARG_CARTAO + ESPACO + 1       # +1: a margem da esquerda
    ws = lv.aba("6. Distribuições", "DISTRIBUIÇÕES (DISTRIBUTIONS)",
                "Veja quantos registros caem em cada faixa. Azul destaca a faixa central; cinza mostra as pontas. "
                "Os indicadores acima resumem o valor t\u00edpico, a faixa central e a m\u00e9dia.",
                total_cols, [2] + [12.5] * LARG_CARTAO + [3] + [12.5] * LARG_CARTAO)
    ws.set_row(1, 34)
    _regua_guia(lv, ws, 3, 1, 2 * LARG_CARTAO + ESPACO)
    graficos = []
    for nt, df in c["silver"].items():
        for nome in _colunas_numericas(nt, df, projeto):
            graficos.append((nt, nome, pd.to_numeric(df[nome], errors="coerce").dropna()))
    graficos = [g for g in graficos if len(g[2])]
    if not graficos:
        ws.write(5, 1, "Nenhuma coluna numérica para mostrar.", lv.nota)
        return
    f_tit = lv.fmt("texto", bold=True, font_size=12, font_color=NAVY, border=0, bottom=2, bottom_color=AZUL_DESTAQUE)
    f_frase = lv.fmt("texto", font_size=10, font_color=CINZA_TEXTO, border=0, valign="top")
    f_kpi_rot = lv.fmt("texto", font_size=8, bold=True, font_color="#6B7280", border=0, bg_color="#F3F5F8",
                       align="center", valign="bottom")
    f_leg = lv.fmt("texto", italic=True, font_size=8, font_color="#6B7280", border=0)
    ALTURA = 22                                      # linhas por cartão (incluindo o respiro)
    dados_col = 40                                   # os números de cada gráfico ficam escondidos à direita
    for k, (nt, nome, s) in enumerate(graficos):
        moeda = _moeda(nome, projeto)
        inteiros = not moeda and bool((s % 1 == 0).all())
        topo = 5 + (k // 2) * ALTURA
        col = 1 + (k % 2) * (LARG_CARTAO + ESPACO)
        rotulo = _legivel(nome).lower()
        # 1) título e frase-conclusão
        ws.merge_range(topo, col, topo, col + LARG_CARTAO - 1, f"Distribui\u00e7\u00e3o de {_legivel(nome)}", f_tit)
        resumo = _frase_distribuicao(s, moeda, rotulo)
        ws.merge_range(topo + 1, col, topo + 1, col + LARG_CARTAO - 1,
                       f"{nt} \u00b7 {len(s):,} registros v\u00e1lidos. {resumo}".replace(",", "."), f_frase)
        ws.set_row(topo, 22)
        ws.set_row(topo + 1, 30)
        # 2) três indicadores
        q1, q3, mediana, media = s.quantile(0.25), s.quantile(0.75), s.median(), s.mean()
        assim = float(s.skew()) if len(s) > 2 else 0.0
        fmt_num = FORMATO_EXCEL["moeda"] if moeda else ("[$-416]#,##0" if inteiros else "[$-416]#,##0.00")
        f_kpi = lv.fmt("texto", bold=True, font_size=15, font_color=NAVY, border=0, bg_color="#F3F5F8",
                       align="center", num_format=fmt_num)
        f_kpi_azul = lv.fmt("texto", bold=True, font_size=12, font_color=AZUL_DESTAQUE, border=0, bg_color="#F3F5F8",
                            align="center")
        f_kpi_media = lv.fmt("texto", bold=True, font_size=15, font_color="#7A5C00" if abs(assim) > 1 else NAVY,
                             border=0, bg_color="#F3F5F8", align="center",
                             num_format=FORMATO_EXCEL["moeda"] if moeda else "[$-416]#,##0.00")   # média 1,25 não vira "1"
        blocos = [(0, 2, "VALOR T\u00cdPICO"), (2, 5, "FAIXA DOS 50% CENTRAIS"), (5, 7, "M\u00c9DIA GERAL")]
        for a, b, texto in blocos:
            ws.merge_range(topo + 2, col + a, topo + 2, col + b - 1, texto, f_kpi_rot)
        ws.merge_range(topo + 3, col, topo + 3, col + 1, "", f_kpi)
        ws.write_number(topo + 3, col, float(mediana), f_kpi)
        casas = 0 if inteiros else 2
        faixa = (f"{_br(q1, moeda, casas)}  →  {_br(q3, moeda, casas)}" if q1 != q3
                 else f"{_br(q1, moeda, casas)} em {(s == q1).mean():.0%} das linhas")      # quase tudo igual
        ws.merge_range(topo + 3, col + 2, topo + 3, col + 4, faixa, f_kpi_azul)
        ws.merge_range(topo + 3, col + 5, topo + 3, col + 6, "", f_kpi_media)
        ws.write_number(topo + 3, col + 5, float(media), f_kpi_media)
        if abs(assim) > 1:
            ws.write_comment(topo + 3, col + 5, "Em amarelo: poucos valores extremos puxam a média. "
                             "Para resumir, use o valor típico (mediana).", {"author": "Plataforma de Dados", "x_scale": 2})
        ws.set_row(topo + 2, 16)
        ws.set_row(topo + 3, 30)
        # 3) histograma: azul = barras dentro da metade do meio
        rotulos, valores, limites = _faixas(s, moeda)
        base_col = dados_col + k * 3
        ws.write(4, base_col, f"{nt}.{nome}", lv.negrito)
        for i, (r, v) in enumerate(zip(rotulos, valores), start=5):
            ws.write(i, base_col, r)
            ws.write_number(i, base_col + 1, float(v))
        cores = [{"fill": {"color": AZUL_DESTAQUE if (hi >= q1 and lo <= q3) else CINZA_BARRA}, "border": {"none": True}}
                 for lo, hi in limites]
        g = lv.wb.add_chart({"type": "column"})
        g.show_hidden_data()
        g.add_series({"name": "linhas", "categories": ["6. Distribuições", 5, base_col, 4 + len(rotulos), base_col],
                      "values": ["6. Distribuições", 5, base_col + 1, 4 + len(rotulos), base_col + 1],
                      "points": cores, "gap": 25, "data_labels": _rotulos()})
        _grafico_limpo(g, {"num_font": {"name": FONTE_GRAFICO, "size": 8, "color": CINZA_TEXTO,
                                        "rotation": -45 if len(rotulos) > 6 else 0}}, mostrar_valores=True)
        g.set_size({"width": 7 * 92, "height": 290})
        ws.insert_chart(topo + 5, col, g, {"x_offset": 0, "y_offset": 4, "object_position": 1})
        ws.merge_range(topo + 20, col, topo + 20, col + LARG_CARTAO - 1,
                       "Cada barra mostra registros na faixa abaixo. A m\u00e9dia pode ser puxada por valores extremos.", f_leg)
    ws.merge_range(4, 1, 4, total_cols - 2,
                   f"{len(graficos)} distribui\u00e7\u00f5es num\u00e9ricas \u00b7 cada cart\u00e3o informa a base usada",
                   lv.fmt("texto", font_size=9, bold=True, font_color=NAVY, bg_color="#EAF0F6", border=0))
    ws.set_column(dados_col, dados_col + 3 * len(graficos), None, None, {"hidden": True})   # dados dos gráficos
    # impressão: uma fileira de cartões por página (nenhum cartão cortado ao meio)
    ws.set_h_pagebreaks([5 + i * ALTURA for i in range(1, (len(graficos) + 1) // 2)])
    ws.print_area(0, 0, 4 + ((len(graficos) + 1) // 2) * ALTURA, total_cols - 1)


def _star_schema(lv, c):
    projeto = c["projeto"]
    modelo = projeto.get("modelo") or {}
    dims_cfg, fatos_cfg = modelo.get("dimensoes") or {}, modelo.get("fatos") or {}
    if c.get("_modelo_analitico") == "relacional":
        ws = lv.aba("7. Modelagem", "GUIA DE MODELAGEM RELACIONAL",
                    "Gold preservada em tabelas relacionais; consulte o guia HTML interativo para revisar entidades e relações.",
                    7, [32, 16, 24, 36, 22, 22, 22])
        lv.faixa(ws, 3, "A — MODELO PUBLICADO", 7)
        if c.get("_star_html"):
            ws.merge_range(4, 0, 4, 6, "", lv.link)
            ws.write_url(4, 0, f"external:{c['_star_html']}", lv.link,
                         f"Abrir guia de modelagem e relações ({c['_star_html']}, na mesma pasta)")
        gold = c.get("_gold_info") or {}
        motivo = gold.get("motivo_modelagem") or "A configuração selecionou o modelo relacional."
        ws.merge_range(5, 0, 6, 6,
                       f"Critério desta execução: {motivo} O HTML lista tabelas, chaves e os passos para decidir a modelagem adequada às perguntas do projeto.",
                       lv.nota)
        dados = [{"Tabela Gold": n, "Linhas": meta.get("linhas", 0), "Colunas": len(meta.get("colunas") or []),
                  "Chave primária": ", ".join(meta.get("pk") or []), "Origem Silver": meta.get("origem", "")}
                 for n, meta in (gold.get("tabelas") or {}).items()]
        lv.faixa(ws, 8, "B — TABELAS E CHAVES", 7)
        if dados:
            lv.tabela(ws, 9, pd.DataFrame(dados), {"Linhas": "inteiro", "Colunas": "inteiro"})
        else:
            ws.merge_range(9, 0, 9, 6, "Nenhuma tabela foi incluída na Gold.", lv.nota)
        rels = [{"Origem": r.get("fato"), "Coluna": r.get("coluna_fato"),
                 "Relacionada": r.get("dim"), "Chave": r.get("coluna_dim")}
                for r in gold.get("relacionamentos", [])]
        inicio = 12 + len(dados)
        lv.faixa(ws, inicio, "C — RELAÇÕES IDENTIFICADAS", 7)
        if rels:
            lv.tabela(ws, inicio + 1, pd.DataFrame(rels))
        else:
            ws.merge_range(inicio + 1, 0, inicio + 1, 6,
                           "Nenhuma relação foi encontrada entre as tabelas selecionadas.", lv.nota)
        return []
    ws = lv.aba("7. Star Schema", "STAR SCHEMA (ESQUEMA ESTRELA)",
                f"{len(c['fatos'])} fato(s) e {len(c['dims'])} dimensão(ões){' + calendário' if len(c['calendario']) else ''}: "
                f"o que o Power BI lê (pasta {c.get('_pasta_modelo') or '3_gold/<projeto>/modelo'}, arquivos .parquet).", 7, [30, 14, 34, 14, 30, 22, 22])
    lv.faixa(ws, 3, "A — O DESENHO (FATO NO CENTRO, DIMENSÕES EM VOLTA)", 7)
    if c.get("_star_html"):
        ws.merge_range(4, 0, 4, 6, "", lv.link)
        ws.write_url(4, 0, f"external:{c['_star_html']}", lv.link,
                     f"🔍 Abrir o desenho interativo + passo a passo no Power BI ({c['_star_html']}, na mesma pasta)")
        ws.set_row(4, 22)
    else:
        ws.merge_range(4, 0, 4, 6, "O desenho interativo não foi gerado desta vez (veja o aviso no terminal).", lv.nota)
    fmt_dim = lv.fmt("texto", bold=True, bg_color=AZUL_DIM, font_color=NAVY, border=2, border_color=AZUL_MED, align="center")
    fmt_fato = lv.fmt("texto", bold=True, bg_color=VERDE_CLARO, font_color=NAVY, border=2, border_color=VERDE, align="center")
    nomes_dims = list(c["dims"]) + (["dim_calendario"] if len(c["calendario"]) else [])
    esquerda, direita = nomes_dims[0::2], nomes_dims[1::2]
    linha = 5
    for i in range(max(len(esquerda), len(direita), len(c["fatos"]), 1)):
        if i < len(esquerda):
            n = esquerda[i]
            linhas = len(c["calendario"]) if n == "dim_calendario" else len(c["dims"][n]) - 1
            ws.write(linha, 0, f"{n} ({linhas:,} linhas)".replace(",", "."), fmt_dim)
            ws.write(linha, 1, "── 1 : N ──▶", lv.fmt("texto", align="center", border=0))
        if i < len(c["fatos"]):
            n = list(c["fatos"])[i]
            ws.write(linha, 2, f"★ {n} ({len(c['fatos'][n]):,} linhas)".replace(",", "."), fmt_fato)
        if i < len(direita):
            n = direita[i]
            linhas = len(c["calendario"]) if n == "dim_calendario" else len(c["dims"][n]) - 1
            ws.write(linha, 3, "◀── N : 1 ──", lv.fmt("texto", align="center", border=0))
            ws.write(linha, 4, f"{n} ({linhas:,} linhas)".replace(",", "."), fmt_dim)
        ws.set_row(linha, 24)
        linha += 1
    linha += 1
    usos = {nd: [nf for nf, f in fatos_cfg.items() if nd in cfg._lista(f.get("dimensoes"))] for nd in dims_cfg}
    lv.faixa(ws, linha, "B — DIMENSÕES (QUEM, O QUÊ, ONDE)", 7)
    df = pd.DataFrame([{
        "Dimensão": nd, "Linhas": len(c["dims"][nd]) - 1, "Colunas": len(c["dims"][nd].columns),
        "Chave do modelo": c["dims"][nd].columns[0], "Chave de negócio": ", ".join(cfg._lista(d.get("chave"))),
        "Usada por": ", ".join(usos[nd]) or "–",
        "Situação": "✅ Ligada" if usos[nd] else "⚠️ Nenhum fato usa"} for nd, d in dims_cfg.items() if nd in c["dims"]])
    if len(df):
        linha = lv.tabela(ws, linha + 1, df, {"Linhas": "inteiro", "Colunas": "inteiro"}, {
            "Chave do modelo": "'sk_' = chave substituta: número criado pelo modelo para ligar fato e dimensão.",
            "Chave de negócio": "A chave que veio da planilha (código, e-mail...).",
            "Linhas": "Sem contar a linha −1 'Não informado'."})
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 6, "Este projeto não tem dimensões: " + (
            "o fato carrega tudo (uma tabela só)." if fatos_cfg else "ainda não tem modelo (star schema); "
            "o gold tem as tabelas limpas."), lv.nota)
        linha += 3
    lv.faixa(ws, linha, "C — FATOS (OS ACONTECIMENTOS, COM NÚMEROS)", 7)
    df = pd.DataFrame([{
        "Fato": nf, "Linhas": len(c["fatos"][nf]), "Grão (uma linha é...)": " + ".join(cfg._lista(f.get("grao"))),
        "Dimensões": ", ".join(cfg._lista(f.get("dimensoes"))) or "–",
        "Medidas": ", ".join(cfg.normalizar_medidas(f.get("medidas"))) or "–", "Data": f.get("data") or "–"}
        for nf, f in fatos_cfg.items() if nf in c["fatos"]])
    if len(df):
        linha = lv.tabela(ws, linha + 1, df, {"Linhas": "inteiro"}, {
            "Grão (uma linha é...)": "O que é UMA linha do fato. Somar no grão errado duplica número."})
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 6, "Este projeto não tem fato: o gold tem só as tabelas limpas. "
                       "Para medidas por loja, por mês etc., declare 'modelo' no projetos.yaml.", lv.nota)
        linha += 3
    lv.faixa(ws, linha, "D — LIGAÇÕES (CADA LINHA DO FATO ACHA A SUA DIMENSÃO?)", 7)
    ligacoes = []
    for nf, f in fatos_cfg.items():
        if nf not in c["fatos"]:
            continue
        fato = c["fatos"][nf]
        for nd in cfg._lista(f.get("dimensoes")):
            sk = c["dims"][nd].columns[0] if nd in c["dims"] else None
            if not sk or sk not in fato:
                continue
            n = int((fato[sk] == -1).sum())
            p = n / len(fato) if len(fato) else 0.0
            ligacoes.append({"Fato": nf, "Dimensão": nd, COL_NAO_INFORMADO: n, "%": p,
                             "Situação": "✅ Todas ligadas" if n == 0 else ("⚠️ Algumas sem par" if p < 0.05 else "❌ Revisar a fonte")})
    if ligacoes:
        df = pd.DataFrame(ligacoes)
        cores = {"✅": VERDE, "⚠": "#7A5C00", "❌": VERMELHO}
        lv.tabela(ws, linha + 1, df, {COL_NAO_INFORMADO: "inteiro", "%": "percentual"}, {
            COL_NAO_INFORMADO: "Linhas sem chave ou com chave que a dimensão não conhece. Continuam no "
                                         "total, na linha −1 'Não informado': nada some.",
        }, destaques={(i, "Situação"): {"bold": True, "font_color": cores.get(s[0], NAVY)} for i, s in enumerate(df["Situação"])})
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 6, "Nenhuma ligação para conferir (não há fato com dimensão).", lv.nota)
    return ligacoes


def _tipo_analise_negocio(nome, regra):
    """Classifica um relatorio pela pergunta respondida; deixa a escolha explicita no contrato quando houver."""
    declarado = str(regra.get("tipo_analise", "")).strip().lower()
    aliases = {
        "indicadores": "indicadores", "kpi": "indicadores", "resumo": "indicadores",
        "tendencia": "tendencias", "tendencias": "tendencias", "temporal": "tendencias",
        "segmento": "segmentos", "segmentos": "segmentos", "ranking": "segmentos", "composicao": "segmentos",
    }
    if declarado in aliases:
        return aliases[declarado]
    grupos = [str(x).rsplit(".", 1)[-1].lower() for x in cfg._lista(regra.get("agrupar_por"))]
    if not grupos:
        return "indicadores"
    marcadores_tempo = ("data", "date", "dia", "mes", "mês", "month", "ano", "year", "trimestre", "periodo", "período", "temporada", "season")
    if any(any(marcador in grupo for marcador in marcadores_tempo) for grupo in grupos):
        return "tendencias"
    if any(token in f"{nome} {regra.get('titulo', '')}".lower() for token in ("mensal", "diario", "diário", "temporal", "evolucao", "evolução")):
        return "tendencias"
    if len(grupos) >= 2:
        # dimensão × dimensão é cruzamento (aba própria + anexo), não
        # segmento: era o que enchia Segmentos com ranking de pares
        return "cruzamentos"
    return "segmentos"


def _coluna_ano(nome):
    """Reconhece campos de ano explícitos para evitar apresentá-los como decimais."""
    texto = str(nome).lower().replace("-", "_")
    if texto in ("ano_mes", "ano_mes_numero") or texto.endswith("_ano_mes"):
        return False
    partes = texto.split("_")
    return bool(set(partes) & {"ano", "year", "temporada", "season"})


def _ordenar_df_negocio(df, medida, grupos, tipo_analise):
    """Ordem de leitura antes de qualquer corte de prévia/gráfico.

    Segmento/cruzamento: maior medida primeiro (quem lidera não pode
    ficar fora por a fonte vir em ordem alfabética), com a categoria
    'Não informado' no fim. Tendência: cronológica, para a prévia poder
    mostrar os períodos mais recentes sem inverter a série.
    """
    if df is None or len(df) == 0:
        return df
    dados = df.copy()
    if tipo_analise == "tendencias" and grupos and grupos[0] in dados:
        coluna = grupos[0]
        ordem_data = pd.to_datetime(dados[coluna], errors="coerce",
                                    format="mixed")
        if ordem_data.notna().all():
            return dados.iloc[ordem_data.argsort(kind="stable")]
        ordem_num = pd.to_numeric(dados[coluna], errors="coerce")
        if ordem_num.notna().all():
            return dados.iloc[ordem_num.argsort(kind="stable")]
        return dados.sort_values(coluna, kind="stable")
    if medida and medida in dados:
        valores = pd.to_numeric(dados[medida], errors="coerce")
        dados["_ordem_medida"] = valores
        if grupos and grupos[0] in dados:
            dados["_ordem_nao_informado"] = dados[grupos[0]].astype(str) \
                .str.strip().str.casefold().isin(
                    {"não informado", "nao informado", "nan", "none", ""})
        else:
            dados["_ordem_nao_informado"] = False
        dados = dados.sort_values(
            ["_ordem_nao_informado", "_ordem_medida"],
            ascending=[True, False], kind="stable", na_position="last")
        dados = dados.drop(columns=["_ordem_medida",
                                    "_ordem_nao_informado"])
    return dados


def _adicionar_grafico_negocio(lv, ws, linha, df, formatos, regra, tipo_analise):
    medida = _medida_principal(regra, df)
    grupos = [str(x).rsplit(".", 1)[-1] for x in cfg._lista(regra.get("agrupar_por"))]
    if not medida or medida not in df or not grupos:
        return linha
    grupos = [col for col in grupos if col in df]
    categoria = grupos[0] if grupos else None
    if categoria is None:
        return linha
    valores = pd.to_numeric(df[medida], errors="coerce")
    validos = df.loc[valores.notna()].copy()
    if validos.empty:
        return linha
    validos = _ordenar_df_negocio(validos, medida, grupos, tipo_analise)
    limite_grafico = 24 if tipo_analise == "tendencias" else 12
    cores = [AZUL_MED, "#0F766E", "#B85518", "#7C5CBF", "#4B7BEC", "#2F7A4D"]
    series = []
    if tipo_analise == "tendencias" and len(grupos) > 1:
        dimensao_serie = grupos[1]
        dados = validos.pivot_table(index=categoria, columns=dimensao_serie, values=medida,
                                    aggfunc="sum", observed=False)
        ordem_data = pd.to_datetime(dados.index, errors="coerce", format="mixed")
        if ordem_data.notna().all():
            dados = dados.iloc[ordem_data.argsort()]
        else:
            ordem_num = pd.to_numeric(pd.Index(dados.index), errors="coerce")
            if ordem_num.notna().all():
                dados = dados.iloc[ordem_num.argsort()]
            else:
                dados = dados.sort_index()
        series_populares = dados.sum().sort_values(ascending=False).head(6).index
        dados = dados.loc[:, series_populares].tail(limite_grafico)
        series = [(str(nome), dados[nome].fillna(0).astype(float)) for nome in dados.columns]
        categorias = [str(x) for x in dados.index]
    elif len(grupos) > 1:
        usados = [col for col in grupos[:2] if col not in {"latitude", "longitude", "codigo_ibge"}]
        if not usados:
            usados = [categoria]
        dados = validos[usados + [medida]].head(limite_grafico).copy()
        categorias = [" · ".join(str(row[col]) for col in usados) for _, row in dados.iterrows()]
        series = [(_legivel(medida), pd.to_numeric(dados[medida], errors="coerce").astype(float))]
    else:
        dados = validos[[categoria, medida]]
        dados = dados.tail(limite_grafico).copy() \
            if tipo_analise == "tendencias" else dados.head(limite_grafico).copy()
        categorias = dados[categoria].astype(str).tolist()
        series = [(_legivel(medida), pd.to_numeric(dados[medida], errors="coerce").astype(float))]
    if not series or not categorias:
        return linha
    if tipo_analise != "tendencias":
        categorias, series = _ordenar_ranking_barra(categorias, series)
    # Usa colunas auxiliares ocultas, mantendo o gráfico nativo editável no Excel.
    col_cat = 20 + 8 * lv._charts_negocio
    col_fim = col_cat + len(series)
    lv._charts_negocio += 1
    ws.set_column(col_cat, col_fim, None, None, {"hidden": True})
    ws.write(linha, col_cat, "Categoria")
    for j, (nome_serie, _) in enumerate(series, start=1):
        ws.write(linha, col_cat + j, nome_serie)
    for idx, categoria_texto in enumerate(categorias, start=1):
        ws.write(linha + idx, col_cat, categoria_texto)
        for j, (_, valores_serie) in enumerate(series, start=1):
            valor = list(valores_serie)[idx - 1]
            ws.write_number(linha + idx, col_cat + j, float(valor))
    tipo_grafico = "line" if tipo_analise == "tendencias" else "bar"
    grafico = lv.wb.add_chart({"type": tipo_grafico})
    grafico.show_hidden_data()
    for j, (nome_serie, _) in enumerate(series, start=1):
        opcoes = {
            "name": nome_serie,
            "categories": [ws.get_name(), linha + 1, col_cat, linha + len(categorias), col_cat],
            "values": [ws.get_name(), linha + 1, col_cat + j, linha + len(categorias), col_cat + j],
            "fill": {"color": cores[(j - 1) % len(cores)]},
            "line": {"color": cores[(j - 1) % len(cores)], "width": 2.25},
        }
        rot=_rotulos_sem_amontoar(tipo_grafico, list(valores_serie),
            FORMATO_EXCEL.get(formatos.get(medida), "[$-416]#,##0.##"), j-1, len(series))
        if rot: opcoes["data_labels"]=rot
        grafico.add_series(opcoes)
    titulo_cfg = str(regra.get("titulo") or "").strip()
    if titulo_cfg.endswith("?") or len(titulo_cfg.split()) >= 5:
        titulo = titulo_cfg
    elif tipo_analise == "tendencias":
        titulo = f"Como {_legivel(medida).lower()} evoluiu período a período?"
    else:
        titulo = (f"Quem lidera em {_legivel(medida).lower()} "
                  f"por {_legivel(categoria).lower()}?")
    grafico.set_title({"name": titulo})
    grafico.set_legend({"none": len(series) == 1, "position": "bottom"})
    altura_grafico = _altura_barras(len(categorias), 320) if tipo_grafico == "bar" else 320
    grafico.set_size({"width": 760, "height": altura_grafico})
    grafico.set_chartarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    grafico.set_plotarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    if tipo_grafico == "bar":
        grafico.set_y_axis(_eixo_categorias_barra(len(categorias)))
        grafico.set_x_axis(_eixo_valores_barra(
            FORMATO_EXCEL.get(formatos.get(medida), "[$-416]#,##0.##")))
    else:
        grafico.set_y_axis({"major_gridlines": {"visible": True, "line": {"color": "#E5E7EB"}},
                            "num_format": FORMATO_EXCEL.get(formatos.get(medida), "[$-416]#,##0.##")})
        grafico.set_x_axis(_eixo_categorias(len(categorias),
                                            rotacionar=len(categorias) > 8))
    ws.insert_chart(linha, 0, grafico, {"x_offset": 4, "y_offset": 5})
    return linha + max(18, altura_grafico // 20 + 1)


def _explicacao_bloco(titulo, medida, dimensao, df, tipo_analise):
    """Toda análise se explica: o que é, base/exposição, como ler, limite."""
    med = _legivel(medida).lower() if medida else "o resultado"
    dim = _legivel(dimensao).lower() if dimensao else "o recorte"
    base = f"Base: {len(df)} grupo(s) neste recorte"
    if dimensao and dimensao in df and len(df):
        if tipo_analise == "tendencias":
            base += (f"; a tabela mostra os {min(len(df), MAX_LINHAS_BLOCO)} "
                     "períodos mais recentes, do mais antigo ao mais recente")
        else:
            base += f"; a tabela mostra os {min(len(df), MAX_LINHAS_BLOCO)} maiores de {dim}"
    if tipo_analise == "tendencias":
        leitura = ("Como ler: cada linha é um período, do mais antigo ao mais recente; "
                   "compare períodos de mesma exposição (mesmo número de registros) — "
                   "período com menos registros parece menor sem ter caído de verdade.")
    else:
        leitura = ("Como ler: maior em cima, menor embaixo; o valor de cada barra está "
                   "no fim dela. Total bruto favorece quem tem mais exposição "
                   "(mais períodos/registros) — para comparar desempenho, use taxa/"
                   "aproveitamento quando o relatório trouxer.")
    return (f"O que está sendo analisado: {med} por {dim}. {base}. {leitura} "
            "O que não conclui: diferença entre grupos não prova causa.")


def _negocio(lv, c, tipo_analise=None, nome_aba="8. Negócio", titulo_aba="ANÁLISE DE NEGÓCIO"):
    """Aba de negócio curada: uma análise de cada coisa, com teto.

    Mesma medida × dimensão já mostrada (dashboard ou outra aba) não
    entra de novo; o corte fica declarado e o dado completo vai para o
    anexo. Indicadores viram dicionário (o valor aparece uma vez, na
    Visão Executiva).
    """
    from motor_lake.curadoria import (MAX_ANALISES_SEGMENTOS,
                                      MAX_ANALISES_TENDENCIAS)
    projeto = c["projeto"]
    relatorios = {nr: val for nr, val in c["relatorios"].items()
                  if tipo_analise is None
                  or _tipo_analise_negocio(nr, projeto["relatorios"].get(nr, {})) == tipo_analise}
    contexto_aba = {
        "indicadores": "O que cada indicador significa e como é calculado. O valor de cada um aparece uma única vez, na Visão Executiva.",
        "tendencias": "Evolução no tempo que ainda não apareceu no dashboard — cada medida uma vez só, com período e exposição declarados.",
        "segmentos": "Segmentos que ainda não apareceram no dashboard — cada medida × dimensão uma vez só; o restante está no anexo de dados.",
    }.get(tipo_analise, "Resultados do negócio calculados pelas regras declaradas.")
    ws = lv.aba(nome_aba, f"{titulo_aba} — {nome_exibicao(projeto, c['nome'])}",
                contexto_aba, 9, [26] + [15] * 8)
    linha, achados = 3, {}
    if not relatorios:
        mensagem = {
            "indicadores": "Ainda não há indicadores de negócio configurados. Declare as métricas e sua interpretação no projeto.",
            "tendencias": "Ainda não há dados temporais configurados para comparar períodos.",
            "segmentos": "Ainda não há análises por segmento configuradas para este projeto.",
        }.get(tipo_analise, "Não há análises de negócio configuradas para este projeto.")
        ws.merge_range(3, 0, 5, 8, mensagem, lv.fmt("texto", bg_color=AZUL_CLARO, font_size=12, font_color=NAVY,
                                                      valign="vcenter", indent=1))
        return achados, ws, 7
    limite = {"segmentos": MAX_ANALISES_SEGMENTOS,
              "tendencias": MAX_ANALISES_TENDENCIAS}.get(tipo_analise, 99)
    curadoria_cfg = (projeto.get("analise") or {}).get("curadoria") or {}
    limite = int(curadoria_cfg.get(f"max_{tipo_analise}", limite)) if tipo_analise else limite
    if limite < 0:
        raise ValueError(f"analise.curadoria.max_{tipo_analise} precisa ser "
                         "inteiro maior ou igual a zero.")
    nomes = ordem_de_leitura(projeto, list(relatorios))
    mostrados, cortados, quebras = 0, [], []
    for nr in nomes:
        df, formatos = relatorios[nr]
        r = projeto["relatorios"][nr]
        titulo = r.get("titulo") or _legivel(nr)
        grupos = [str(x).rsplit(".", 1)[-1] for x in cfg._lista(r.get("agrupar_por"))]
        medida = _medida_principal(r, df)
        # --- indicadores: dicionário, sem repetir o valor da executiva
        if tipo_analise == "indicadores" or (not grupos and len(df) == 1):
            linhas_dic = []
            for col, cfg_m in (r.get("medidas") or {}).items():
                if col not in df:
                    continue
                operacao = next((k for k in ("soma", "media", "contagem", "minimo", "maximo")
                                 if cfg_m.get(k)), None)
                origem = cfg_m.get(operacao) if operacao else None
                como = (f"{operacao} de {_legivel(origem).lower()}" if operacao and origem
                        else "valor declarado no projeto")
                linhas_dic.append({
                    "Indicador": _legivel(col),
                    "O que significa": cfg_m.get("descricao") or r.get("descricao")
                    or f"Resultado de {como} no período analisado.",
                    "Como é calculado": como,
                    "Onde ver o valor": "Visão Executiva (uma vez só)"})
            if linhas_dic:
                lv.faixa(ws, linha, f"DICIONÁRIO DE INDICADORES — {titulo.upper()}", 9)
                linha = lv.tabela(ws, linha + 1, pd.DataFrame(linhas_dic))
            achados["resumo"] = (df, formatos)
            continue
        # --- curadoria: unicidade no relatório inteiro + teto da aba
        chave = chave_analise(medida, grupos[0] if grupos else None, titulo,
                              recorte=r.get("filtro"))
        if mostrados >= limite:
            cortados.append(titulo)
            continue
        if not lv.registro.reivindicar(chave, f"{nome_aba}: {titulo}"):
            cortados.append(titulo)
            continue
        mostrados += 1
        quebras.append(linha)
        texto_contexto = " ".join(
            texto.strip() for texto in (r.get("descricao"), r.get("interpretacao"))
            if texto and texto.strip())
        if tipo_analise == "tendencias" and grupos and grupos[0] in df and len(df):
            periodos = df[grupos[0]].dropna().tolist()
            periodo_final = max(periodos, key=lambda x: str(x)) if periodos else None
            incompleto = (_periodo_incompleto(c, r, grupos[0], periodo_final)
                          if periodo_final is not None else None)
            if incompleto:
                texto_contexto = (f"{texto_contexto} O período {incompleto} está "
                                  "incompleto na origem; evite compará-lo diretamente "
                                  "com períodos completos.").strip()
        explicacao = _explicacao_bloco(titulo, medida, grupos[0] if grupos else None,
                                       df, tipo_analise)
        lv.faixa(ws, linha, titulo.upper(), 9)
        ws.merge_range(linha + 1, 0, linha + 2, 8,
                       (texto_contexto + " " if texto_contexto else "") + explicacao,
                       lv.nota)
        ws.set_row(linha + 1, 26); ws.set_row(linha + 2, 26)
        linha += 2
        base_mostrar = df.drop(columns=[x for x in ("latitude", "longitude", "codigo_ibge")
                                        if x in df])
        # curadoria de colunas: dimensão + medida principal + apoios
        # (exposição primeiro); o restante está no anexo
        apoios = [c for c in base_mostrar.columns
                  if c not in grupos and c != medida]
        apoios.sort(key=lambda c: (0 if any(k in c for k in
                                            ("partida", "confronto", "registro", "quantidade"))
                                   else 1))
        colunas_mostrar = [c for c in grupos + [medida] + apoios
                           if c in base_mostrar][:5]
        ordenado = _ordenar_df_negocio(base_mostrar, medida, grupos,
                                       tipo_analise)
        mostrar = ordenado[colunas_mostrar]
        mostrar = mostrar.tail(MAX_LINHAS_BLOCO).copy() \
            if tipo_analise == "tendencias" \
            else mostrar.head(MAX_LINHAS_BLOCO).copy()
        for col in mostrar.columns:
            if col not in formatos and not pd.api.types.is_numeric_dtype(mostrar[col]):
                mostrar[col] = mostrar[col].astype(object).where(mostrar[col].notna(), "Não informado")
        tipos = {}
        for col in mostrar.columns:
            if _coluna_ano(col):
                valores_ano = pd.to_numeric(mostrar[col], errors="coerce")
                if valores_ano.dropna().eq(valores_ano.dropna().round()).all():
                    mostrar[col] = valores_ano.astype("Int64")
                tipos[_legivel(col)] = "ano"
            elif col in formatos:
                tipos[_legivel(col)] = formatos[col]
            elif pd.api.types.is_integer_dtype(mostrar[col]):
                tipos[_legivel(col)] = "inteiro"
        mostrar.columns = [_legivel(col) for col in mostrar.columns]
        linha = lv.tabela(ws, linha + 1, mostrar, tipos)
        if len(df) > MAX_LINHAS_BLOCO:
            ws.write(linha - 1, 0,
                     f"Prévia de {MAX_LINHAS_BLOCO} de {len(df)} grupos; o completo está no anexo de dados ao final.",
                     lv.nota)
            linha += 1
        if tipo_analise:
            quebras.append(linha)
            linha = _adicionar_grafico_negocio(lv, ws, linha, df, formatos, r, tipo_analise)
        achados[nr] = (df, formatos)
    if mostrados == 0 and tipo_analise in ("segmentos", "tendencias"):
        ws.merge_range(linha, 0, linha + 1, 8,
                       "Tudo o que havia para analisar aqui já apareceu uma vez no "
                       "dashboard — por curadoria, nada se repete nesta aba. "
                       "Os dados completos estão no anexo ao final.", lv.nota)
        ws.set_row(linha, 26); ws.set_row(linha + 1, 26)
        linha += 2
    if cortados:
        lv.faixa(ws, linha, "FORA DESTA ABA POR CURADORIA (SEM REPETIÇÃO)", 9)
        ws.merge_range(linha + 1, 0, linha + 2, 8,
                       "Não entraram de novo: " + "; ".join(cortados)
                       + ". Motivo: mesma medida/dimensão já analisada neste relatório "
                         "ou teto de análises da aba. Os dados completos estão no anexo.",
                       lv.nota)
        ws.set_row(linha + 1, 26); ws.set_row(linha + 2, 26)
        linha += 4
    if quebras:
        ws.set_h_pagebreaks(sorted(set(quebras[1:])))
    abc = _curva_abc(c) if tipo_analise in (None, "segmentos") else None
    if abc is not None:
        df_abc, dimensao, medida_abc = abc
        if lv.registro.reivindicar(chave_analise(medida_abc, dimensao, "Curva ABC"),
                                   f"{nome_aba}: Curva ABC"):
            lv.faixa(ws, linha, f"CURVA ABC — {_legivel(dimensao).upper()} POR {_legivel(medida_abc).upper()}", 9)
            ws.merge_range(linha + 1, 0, linha + 1, 8,
                           "O que está sendo analisado: concentração — poucos grupos "
                           "fazem a maior parte do total (classe A até 80%, B até 95%, "
                           "C o resto). Como ler: foque a classe A; a C só com motivo.",
                           lv.nota)
            linha = lv.tabela(ws, linha + 2, df_abc,
                              {"Itens": "inteiro", "% dos itens": "percentual",
                               _legivel(medida_abc): "moeda",
                               f"% do {_legivel(medida_abc).lower()}": "percentual"},
                              {"Classe": "A: os itens que somam os primeiros 80% · B: até 95% · C: o resto."})
            achados["abc"] = abc
    return achados, ws, linha

def _medida_principal(r, df):
    """A medida que o relatório destaca: 'principal' das regras > a primeira em R$ > a primeira que existe."""
    medidas = r.get("medidas") or {}
    if r.get("principal") in df:
        return r["principal"]
    for indicador in ("nps", "csat"):             # pesquisa: o indicador da pesquisa vem antes da contagem
        if indicador in df:
            return indicador
    em_reais = [m for m, cm in medidas.items() if cm.get("formato") == "moeda" and m in df]
    return (em_reais or [m for m in medidas if m in df] or [None])[0]


def _soma(r, medida):
    cm = (r.get("medidas") or {}).get(medida) or {}
    return bool(cm.get("soma") or cm.get("contagem"))


def _mes_incompleto(c, r):
    """'2026-11' se a base termina antes do fim desse mês (o fato do relatório vai só até o dia 5, por exemplo)."""
    fato = c["fatos"].get(r.get("fato"))
    if fato is None or "data" not in fato:
        return None
    ultima = pd.to_datetime(fato["data"], errors="coerce").max()
    if pd.isna(ultima) or ultima.day == ultima.days_in_month:
        return None
    return f"{ultima.year}-{ultima.month:02d}"


def _curva_abc(c):
    """Pela dimensão com MAIS itens (5 ou mais; ex.: produto) e a medida principal em R$, que soma."""
    projeto = c["projeto"]
    melhor = None
    for nr, (df, formatos) in c["relatorios"].items():
        r = projeto["relatorios"][nr]
        por = [str(x).split(".")[-1] for x in cfg._lista(r.get("agrupar_por"))]
        if len(por) != 1 or por[0] in ("ano_mes", "data", "ano", "mes") or por[0] not in df:
            continue
        medida = _medida_principal(r, df)
        if not medida or not _soma(r, medida) or formatos.get(medida) != "moeda":
            continue
        # medida mascarada por LGPD vira texto: coage sem quebrar
        serie = pd.to_numeric(df[medida], errors="coerce").groupby(
            df[por[0]]).sum().sort_values(ascending=False)
        serie = serie[serie > 0]
        if len(serie) >= 5 and (melhor is None or len(serie) > len(melhor[0])):
            melhor = (serie, por[0], medida)
    if melhor is None:
        return None
    serie, dimensao, medida = melhor
    acumulado = serie.cumsum() / serie.sum()
    classe = acumulado.map(lambda x: "A" if x <= 0.80 else ("B" if x <= 0.95 else "C"))
    classe.iloc[0] = "A"                  # o maior item é sempre A, mesmo que sozinho passe de 80%
    linhas = []
    for cl in ("A", "B", "C"):
        sub = serie[classe == cl]
        linhas.append({"Classe": cl, "Itens": len(sub), "% dos itens": len(sub) / len(serie),
                       _legivel(medida): float(sub.sum()), f"% do {_legivel(medida).lower()}": float(sub.sum() / serie.sum())})
    return pd.DataFrame(linhas), dimensao, medida



def _grafico_aux(lv, ws, linha, coluna, titulo, categorias, series, tipo="line",
                 formato="decimal", largura=720, altura=300, pontos=None):
    """Gráfico nativo do Excel ligado a colunas auxiliares ocultas (editável)."""
    if not categorias or not series:
        return linha
    if tipo == "bar":
        categorias, series = _ordenar_ranking_barra(categorias, series)
    col_cat = 24 + 9 * lv._charts_negocio
    col_fim = col_cat + len(series)
    lv._charts_negocio += 1
    ws.set_column(col_cat, col_fim, None, None, {"hidden": True})
    ws.write(linha, col_cat, "Categoria")
    for j, (nome_serie, _) in enumerate(series, start=1):
        ws.write(linha, col_cat + j, nome_serie)
    for idx, categoria in enumerate(categorias, start=1):
        ws.write(linha + idx, col_cat, str(categoria))
        for j, (_, valores) in enumerate(series, start=1):
            valor = _num(valores[idx - 1])
            if valor is not None:
                ws.write_number(linha + idx, col_cat + j, valor)

    grafico = lv.wb.add_chart({"type": tipo})
    grafico.show_hidden_data()
    grafico.show_blanks_as = "gap"  # lacuna de verdade, nunca zero disfarçado
    for j, (nome_serie, _) in enumerate(series, start=1):
        opcoes = {
            "name": nome_serie,
            "categories": [ws.get_name(), linha + 1, col_cat, linha + len(categorias), col_cat],
            "values": [ws.get_name(), linha + 1, col_cat + j, linha + len(categorias), col_cat + j],
            "fill": {"color": SERIE_GRAFICO[(j - 1) % len(SERIE_GRAFICO)]},
            "line": {"color": SERIE_GRAFICO[(j - 1) % len(SERIE_GRAFICO)], "width": 2.5},
            "marker": {"type": "circle", "size": 5,
                       "fill": {"color": SERIE_GRAFICO[(j - 1) % len(SERIE_GRAFICO)]}},
        }
        if tipo == "doughnut" or pontos:
            cores_pontos = pontos or [SERIE_GRAFICO[i % len(SERIE_GRAFICO)]
                                      for i in range(len(categorias))]
            opcoes["points"] = [{"fill": {"color": cor}, "border": {"color": BRANCO, "width": 1}}
                                for cor in cores_pontos]
            if tipo == "doughnut":
                opcoes["data_labels"] = {"percentage": True, "category": True,
                                         "leader_lines": True, "position": "outside_end",
                                         "font": {"size": 10, "bold": True, "color": NAVY}}
            else:  # barra colorida por categoria: rótulo é o valor, nunca o nome repetido
                opcoes["data_labels"] = {"value": True,
                                         "num_format": FORMATO_EXCEL.get(formato, "[$-416]#,##0.##"),
                                         "position": "outside_end",
                                         "font": {"size": 9, "bold": True, "color": NAVY}}
        else:
            rot=_rotulos_sem_amontoar(tipo, list(valores),
                FORMATO_EXCEL.get(formato, "[$-416]#,##0.##"), j-1, len(series))
            if rot: opcoes["data_labels"]=rot
        grafico.add_series(opcoes)
    if tipo == "doughnut":
        grafico.set_hole_size(55)
    grafico.set_title({"name": titulo, "name_font": {"size": 13, "bold": True, "color": NAVY}})
    grafico.set_legend({"none": len(series) == 1 and tipo != "doughnut", "position": "bottom"})
    if tipo == "bar":
        altura = _altura_barras(len(categorias), altura)
    grafico.set_size({"width": largura, "height": altura})
    grafico.set_chartarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    grafico.set_plotarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    if tipo != "doughnut":
        if tipo == "bar":
            grafico.set_y_axis(_eixo_categorias_barra(len(categorias)))
            grafico.set_x_axis(_eixo_valores_barra(
                FORMATO_EXCEL.get(formato, "[$-416]#,##0.##")))
        else:
            grafico.set_y_axis({"major_gridlines": {"visible": True, "line": {"color": "#E5E7EB"}},
                                "num_format": FORMATO_EXCEL.get(formato, "[$-416]#,##0.##")})
            grafico.set_x_axis({**_eixo_categorias(
                                    len(categorias),
                                    rotacionar=len(categorias) > 8),
                                "num_format": "General"})
    ws.insert_chart(linha, coluna, grafico, {"x_offset": 4, "y_offset": 5})
    return linha + max(16, altura // 20)


# ------------------------------------------------------------------ dashboard

def _grafico_painel(lv, ws, linha, coluna, painel, largura=660, altura=300):
    """Gráfico nativo do painel, ligado a colunas auxiliares ocultas (editável)."""
    from motor_lake.dashboards import FAMILIAS
    tipo = painel["tipo"]
    if tipo == "heatmap" or not painel["series"]:
        return
    categorias = painel["categorias"]
    series = painel["series"]
    # Barra: dados do maior para o menor + eixo de categorias invertido
    # explícito (ver _eixo_categorias_barra). Inverter só os dados fazia
    # o visualizador do iPhone mostrar o menor em cima.
    if tipo == "bar" and len(series) == 1:
        ordem = sorted(range(len(categorias)),
                       key=lambda i: (_num(series[0]["valores"][i]) is not None,
                                      _num(series[0]["valores"][i]) or 0),
                       reverse=True)
        categorias = [categorias[i] for i in ordem]
        series = [{**series[0],
                   "valores": [series[0]["valores"][i] for i in ordem],
                   "pontos": ([series[0]["pontos"][i] for i in ordem]
                              if series[0].get("pontos") else None)}]
    col_cat = 30 + 10 * lv._charts_negocio
    col_fim = col_cat + len(series) + (1 if tipo == "scatter" else 0)
    lv._charts_negocio += 1
    ws.set_column(col_cat, col_fim, None, None, {"hidden": True})
    ws.write(linha, col_cat, "Categoria")
    for idx, categoria in enumerate(categorias, start=1):
        ws.write(linha + idx, col_cat, str(categoria))
    if tipo == "scatter":
        ws.write(linha, col_cat + 1, painel.get("eixo_x") or "x")
        for idx, valor in enumerate(painel.get("valores_x") or [], start=1):
            ws.write_number(linha + idx, col_cat + 1, float(valor))
    for j, serie in enumerate(series, start=1):
        col = col_cat + j + (1 if tipo == "scatter" else 0)
        ws.write(linha, col, serie["nome"])
        for idx, valor in enumerate(serie["valores"], start=1):
            if valor is not None:
                ws.write_number(linha + idx, col, float(valor))
    n = len(categorias)
    nome_aba = ws.get_name()

    def montar(tipo_grafico, subtype=None):
        opcoes = {"type": tipo_grafico}
        if subtype:
            opcoes["subtype"] = subtype
        g = lv.wb.add_chart(opcoes)
        g.show_hidden_data()
        return g

    def opcoes_serie(j, serie):
        col = col_cat + j + (1 if tipo == "scatter" else 0)
        op = {"name": serie["nome"],
              "categories": [nome_aba, linha + 1, col_cat + (1 if tipo == "scatter" else 0),
                             linha + n, col_cat + (1 if tipo == "scatter" else 0)],
              "values": [nome_aba, linha + 1, col, linha + n, col],
              "fill": {"color": serie["cor"]},
              "line": ({"none": True} if tipo == "scatter" else
                       {"color": serie["cor"], "width": 2.5,
                        **({"dash_type": "dash"} if serie.get("tracejada") else {})}),
              "marker": {"type": "circle", "size": 6 if tipo == "scatter" else 5,
                         "fill": {"color": serie["cor"]},
                         "border": {"color": BRANCO, "width": 1}},
              "border": {"color": BRANCO, "width": 1}}
        if serie.get("pontos"):
            op["points"] = [{"fill": {"color": cor}, "border": {"color": BRANCO, "width": 1}}
                            for cor in serie["pontos"]]
        if tipo in ("pie", "doughnut"):
            op["data_labels"] = {"percentage": True, "category": True,
                                 "leader_lines": True, "position": "outside_end",
                                 "font": {"size": 10, "bold": True, "color": NAVY}}
        elif tipo == "scatter":
            op["data_labels"] = _rotulos_dispersao_sem_amontoar(
                painel.get("valores_x") or [0]*n, serie["valores"], nomes=categorias)
        elif tipo in ("bar", "column", "column_stacked", "column_line", "line", "area"):
            totais=None
            if tipo=="column_stacked":
                totais=[sum((_num(s2["valores"][i]) or 0) for s2 in series) for i in range(n)]
            rot=_rotulos_sem_amontoar(
                "line" if tipo=="column_line" and j>1 else tipo, serie["valores"],
                FORMATO_EXCEL.get("moeda0" if painel["formato"]=="moeda" else painel["formato"],
                                  "[$-416]#,##0.##"), j-1, len(series), totais)
            if rot: op["data_labels"]=rot
        return op

    if tipo == "column_line":
        grafico = montar("column")
        grafico.add_series(opcoes_serie(1, series[0]))
        linha_g = montar("line")
        linha_g.add_series(opcoes_serie(2, series[1]))
        linha_g.set_x_axis(_eixo_categorias(n, rotacionar=n > 8))
        # eixo secundário declarado: saldo (pequeno) e quadro (grande)
        # no mesmo eixo escondiam o saldo
        linha_g.set_y2_axis({"name": series[1]["nome"],
                             "name_font": {"size": 9, "color": TEXTO_SUAVE},
                             "num_font": {"size": 9, "color": TEXTO_SUAVE},
                             "major_gridlines": {"visible": False}})
        grafico.combine(linha_g)
    elif tipo == "column_stacked":
        grafico = montar("column", "stacked")
        for j, serie in enumerate(series, start=1):
            grafico.add_series(opcoes_serie(j, serie))
    elif tipo == "scatter":
        grafico = montar("scatter")
        grafico.add_series(opcoes_serie(1, series[0]))
    else:
        grafico = montar(tipo)
        for j, serie in enumerate(series, start=1):
            grafico.add_series(opcoes_serie(j, serie))
    if tipo == "doughnut":
        grafico.set_hole_size(52)
    # título uma vez só: na faixa do painel, não duplicado no gráfico
    grafico.set_title({"none": True})
    # pizza/rosca já rotula nome + % em cada fatia: legenda duplicaria o nome
    legenda = len(series) > 1 and tipo not in ("pie", "doughnut")
    grafico.set_legend({"none": not legenda, "position": "bottom",
                        "font": {"size": 9, "color": TEXTO_SUAVE}})
    if tipo in ("pie", "doughnut"):
        altura = max(altura, 380)
    if tipo == "bar":
        altura = _altura_barras(n, altura)
    grafico.set_size({"width": largura, "height": altura})
    grafico.set_chartarea({"border": {"color": BORDA, "width": 0.75}, "fill": {"color": BRANCO}})
    grafico.set_plotarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    if tipo not in ("pie", "doughnut"):
        fmt_eixo = FORMATO_EXCEL.get("moeda0" if painel["formato"] == "moeda"
                                     else painel["formato"], "[$-416]#,##0")
        if tipo == "bar":
            grafico.set_y_axis(_eixo_categorias_barra(n))
        else:
            folga={}
            if tipo=="scatter":
                _vals=[_num(v) for v in series[0]["valores"] if _num(v) is not None]
                if _vals:
                    _lo,_hi=min(_vals),max(_vals); _amp=(_hi-_lo) or abs(_hi) or 1
                    folga={"max":_hi+0.18*_amp,"min":_lo-0.18*_amp}
            if tipo in ("line","area"):
                _vals=[_num(v) for s2 in series for v in s2["valores"] if _num(v) is not None]
                if _vals:
                    _lo,_hi=min(_vals),max(_vals); _amp=(_hi-_lo) or abs(_hi) or 1
                    folga={"max":_hi+0.22*_amp,"min":max(0,_lo-0.12*_amp) if _lo>=0 else _lo-0.12*_amp}
            grafico.set_y_axis({"major_gridlines": {"visible": True, "line": {"color": "#E5E7EB"}},
                                "num_format": fmt_eixo, **folga,
                                **({"min": 0} if tipo in ("column", "column_stacked")
                                   else {}),
                                "name": painel.get("eixo_y"),
                                "name_font": {"size": 9, "color": TEXTO_SUAVE},
                                "num_font": {"size": 9, "color": TEXTO_SUAVE}})
        fmt_x = FORMATO_EXCEL.get("moeda0" if painel.get("formato_x") == "moeda"
                                  else painel.get("formato_x") or painel["formato"],
                                  "[$-416]#,##0")
        if tipo == "bar":
            eixo_val = _eixo_valores_barra(fmt_x, painel.get("eixo_max"))
            eixo_val["name"] = painel.get("eixo_x")
            eixo_val["name_font"] = {"size": 9, "color": TEXTO_SUAVE}
            grafico.set_x_axis(eixo_val)
        else:
            folga_x={}
            if tipo=="scatter" and painel.get("valores_x"):
                _vx=[_num(v) for v in painel["valores_x"] if _num(v) is not None]
                if _vx:
                    _lo,_hi=min(_vx),max(_vx); _amp=(_hi-_lo) or abs(_hi) or 1
                    folga_x={"max":_hi+0.16*_amp,"min":_lo-0.10*_amp}
            grafico.set_x_axis({**folga_x,
                            **({} if tipo in ("bar", "scatter") else
                               _eixo_categorias(n, rotacionar=n > 8)),
                            "num_font": (_eixo_categorias(n, rotacionar=n > 8)["num_font"]
                                         if tipo not in ("bar", "scatter") else
                                         {"size": 9, "color": TEXTO_SUAVE}),
                            "num_format": fmt_x if tipo in ("bar", "scatter") else "General",
                            "name": painel.get("eixo_x") if tipo in ("bar", "scatter") else None,
                            "name_font": {"size": 9, "color": TEXTO_SUAVE},
                                "label_position": "next_to" if tipo != "scatter"
                                                  else "low"})
    ws.insert_chart(linha, coluna, grafico, {"x_offset": 4, "y_offset": 4})


def _tabela_painel(lv, ws, linha, coluna, colunas_painel, painel):
    """Tabela de apoio compacta do painel: zebra suave, total, barras de dados/mapa de calor."""
    from motor_lake.dashboards import FAMILIAS
    df = painel["tabela"]
    if df is None or not len(df):
        return linha
    cor_familia, fundo = FAMILIAS[painel["familia"]]
    tipos = painel["tipos_tabela"] or {}
    # limita colunas exibidas ao espaço do painel (tabela horizontal já vem enxuta)
    mostrar = df.iloc[:, :max(2, colunas_painel)] if painel["orientacao"] == "horizontal" else df
    cab = lv.fmt("texto", bold=True, font_size=9, bg_color=cor_familia, font_color=BRANCO,
                 align="center", valign="vcenter", text_wrap=True)
    linhas_cab = max((-(-len(str(nome)) // 14) for nome in mostrar.columns),
                     default=1)
    ws.set_row(linha, max(30, linhas_cab * 13 + 4))
    for j, nome in enumerate(mostrar.columns):
        ws.write(linha, coluna + j, str(nome), cab)
    for i, registro in enumerate(mostrar.itertuples(index=False), start=1):
        rotulo = str(registro[0])
        eh_total = rotulo.lower().startswith("total")
        linhas_celula = max((-(-len(str(v)) // 15) for v in registro
                             if v is not None), default=1)
        ws.set_row(linha + i, max(17, linhas_celula * 13 + 4))
        for j, (nome, valor) in enumerate(zip(mostrar.columns, registro)):
            tipo = tipo_sem_milhar(nome, tipos.get(nome, "texto" if isinstance(valor, str) or valor is None else "decimal"))
            extra = {"font_size": 9, "bold": eh_total or j == 0,
                     "bg_color": fundo if eh_total else ("#F7F9FC" if i % 2 == 0 else BRANCO)}
            if j == 0 and painel["series"] and painel["series"][0].get("pontos") \
                    and i - 1 < len(painel["series"][0]["pontos"]) and not eh_total:
                extra["font_color"] = painel["series"][0]["pontos"][i - 1]
            fmt = lv.fmt(tipo, **extra)
            if tipo != "texto" and _num(valor) is not None:
                ws.write_number(linha + i, coluna + j, float(valor), fmt)
            elif valor is None or (not isinstance(valor, str) and pd.isna(valor)):
                ws.write_blank(linha + i, coluna + j, None, fmt)
            else:
                ws.write(linha + i, coluna + j, str(valor), fmt)
    ultima = linha + len(mostrar)
    if painel.get("barra_dados") and painel["barra_dados"] in mostrar.columns and len(mostrar) > 1:
        j = list(mostrar.columns).index(painel["barra_dados"])
        ws.conditional_format(linha + 1, coluna + j, ultima - 1, coluna + j,
                              {"type": "data_bar", "bar_color": cor_familia})
    if painel.get("mapa_calor") and len(mostrar.columns) > 2:
        ws.conditional_format(linha + 1, coluna + 1, ultima, coluna + len(mostrar.columns) - 2,
                              {"type": "3_color_scale", "min_color": "#EAF1FA",
                               "mid_color": "#7FB3D5", "max_color": "#1F3864"})
        limiar = painel.get("mapa_calor_limiar")
        if limiar:
            from xlsxwriter.utility import xl_rowcol_to_cell
            celula = xl_rowcol_to_cell(linha + 1, coluna + 1)
            ws.conditional_format(linha + 1, coluna + 1, ultima,
                                  coluna + len(mostrar.columns) - 2,
                                  {"type": "formula", "criteria": f"={celula}>={limiar}",
                                   "format": lv.wb.add_format({"font_color": BRANCO,
                                                                "bold": True})})
    return ultima + 1


def _dashboard(lv, c):
    from motor_lake.dashboards import FAMILIAS, montar_paineis
    projeto = c["projeto"]
    ws = lv.aba(ABAS[1], f"DASHBOARD — {nome_exibicao(projeto, c['nome'])}",
                "Cada painel responde uma pergunta: gráfico, leitura em uma frase e a tabela "
                "com os números. A mesma categoria tem sempre a mesma cor.", 8, [16] * 8)
    ws.freeze_panes(3, 0)
    ws.set_portrait()
    ws.fit_to_pages(1, 0)
    resultado = montar_paineis(c, c.get("_analise"))
    c["_dashboard"] = resultado
    linha = _banner_score(lv, ws, 3, c, colunas=8)
    ws.merge_range(linha, 0, linha + 1, 7,
                   "O que está sendo analisado: cada painel abaixo responde UMA pergunta, "
                   "uma única vez neste relatório (sem repetição em outra aba). A faixa "
                   "colorida é a pergunta; embaixo do gráfico, a leitura diz o que ele "
                   "mostra, a base/exposição considerada e o que ele não conclui; a "
                   "tabela de apoio traz os números do gráfico. Período (ou a ausência "
                   "dele neste agrupamento) e exposição estão escritos na leitura.",
                   lv.nota)
    ws.set_row(linha, 24); ws.set_row(linha + 1, 24)
    linha += 2
    paineis = resultado["paineis"]
    if not paineis:
        ws.merge_range(linha, 0, linha + 2, 7,
                       "Declare dimensões, medidas e períodos nos relatórios do projeto para "
                       "gerar os painéis automaticamente.", lv.nota)
        return
    # Coluna única, um painel por vez: no celular rola só na vertical e
    # nada fica cortado do lado; na impressão, quebra de página antes de
    # cada painel (gráfico nunca cortado entre páginas).
    quebras = []
    for painel in paineis:
        chave = chave_analise(painel.get("medida"), painel.get("dimensao"),
                              painel.get("pergunta"), painel.get("angulo"),
                              painel.get("recorte"))
        if not lv.registro.reivindicar(chave, f"Dashboard: {painel['pergunta']}"):
            continue
        quebras.append(linha)
        linha = _painel_na_grade(lv, ws, linha, 0, 8, painel, largura=920)
    ws.set_h_pagebreaks(quebras[1:])
    if resultado["ausencias"]:
        lv.faixa(ws, linha, "GRÁFICOS QUE NÃO ENTRARAM — E POR QUÊ", 8)
        for j, texto in enumerate(resultado["ausencias"]):
            ws.merge_range(linha + 1 + j, 0, linha + 1 + j, 7, f"• {texto}", lv.nota)
            ws.set_row(linha + 1 + j, 26)
        linha += len(resultado["ausencias"]) + 2
    ws.merge_range(linha, 0, linha, 7,
                   "Como ler as cores: a cor identifica a categoria (a mesma em todo o relatório) "
                   "e a faixa colorida identifica a família da análise — azul tendência, roxo ranking, "
                   "teal participação, laranja composição, verde/vermelho fluxo, rosa dispersão, "
                   "âmbar qualidade. Nenhuma informação depende só da cor: há sempre rótulo e número.",
                   lv.nota)
    ws.set_row(linha, 38)
    ws.print_area(0, 0, linha, 7)
    ws._print_area_definida = True


def _painel_na_grade(lv, ws, linha, coluna, colunas_painel, painel, largura):
    from motor_lake.dashboards import FAMILIAS
    cor_familia, fundo = FAMILIAS[painel["familia"]]
    ws.merge_range(linha, coluna, linha, coluna + colunas_painel - 1, painel["pergunta"],
                   lv.fmt("texto", bold=True, font_size=12, bg_color=cor_familia,
                          font_color=BRANCO, indent=1, valign="vcenter"))
    linhas_pergunta = -(-len(str(painel["pergunta"])) // max(40, colunas_painel * 13))
    ws.set_row(linha, max(26, linhas_pergunta * 20 + 6))
    altura_grafico = 0
    if painel["tipo"] != "heatmap":
        altura_px = (_altura_barras(len(painel["categorias"]), 300)
                     if painel["tipo"] == "bar"
                     else 380 if painel["tipo"] in ("pie", "doughnut") else 300)
        _grafico_painel(lv, ws, linha + 1, coluna, painel, largura=largura,
                        altura=altura_px)
        altura_grafico = max(16, altura_px // 20 + 1)
    linha_leitura = linha + 1 + altura_grafico
    leitura_painel = painel["leitura"]
    if painel["tipo"] in ("line", "area", "scatter"):
        # eixo fora do zero é exceção DECLARADA, nunca silenciosa:
        # barra/coluna sempre do zero; linha/dispersão aproxima a faixa
        # para a variação ser visível, e o leitor é avisado
        leitura_painel += (" Atenção ao eixo: neste gráfico o eixo de valores "
                           "não começa em zero (aproxima a faixa dos dados para "
                           "a variação aparecer) — compare pelos números "
                           "escritos, não pelo tamanho visual.")
    ws.merge_range(linha_leitura, coluna, linha_leitura + 1, coluna + colunas_painel - 1,
                   f"Leitura: {leitura_painel}",
                   lv.fmt("texto", font_size=10, bg_color=fundo, font_color=NAVY,
                          indent=1, valign="vcenter", text_wrap=True))
    linhas_leitura = -(-len(leitura_painel) // max(50, colunas_painel * 15))
    altura_leitura = max(24, linhas_leitura * 15 / 2 + 4)
    ws.set_row(linha_leitura, altura_leitura)
    ws.set_row(linha_leitura + 1, altura_leitura)
    fim = _tabela_painel(lv, ws, linha_leitura + 2, coluna, colunas_painel, painel)
    if painel.get("mapa_calor"):
        ws.merge_range(fim, coluna, fim, coluna + colunas_painel - 1,
                       "Legenda das cores:  ■ azul claro = valor baixo   "
                       "■ azul médio = valor intermediário   "
                       "■ azul escuro = valor alto   □ vazio = combinação inexistente. "
                       "O número está escrito em cada célula: a cor só ajuda a enxergar o padrão.",
                       lv.nota)
        ws.set_row(fim, 30)
        fim += 1
    return fim + 1



def _banner_score(lv, ws, linha, c, colunas=10):
    analise = c.get("_analise")
    if not analise:
        return linha
    score = analise["score"]
    icone, texto, cor, fundo = semaforo(score["nota"], score["limiar_verde"], score["limiar_ambar"])
    nota_txt = f"{score['nota']:.0f}" if score["nota"] >= 99.95 else f"{score['nota']:.1f}".replace(".", ",")
    cob_txt = "100" if score["cobertura"] >= 0.9995 else f"{score['cobertura'] * 100:.1f}".replace(".", ",")
    frase = (f"{icone} Qualidade do dado: {nota_txt}/100 — {texto}.  "
             f"Analisamos {br_int(score['aproveitadas'])} de {br_int(score['chegaram'])} linhas recebidas "
             f"({cob_txt}%).")
    if score["quarentena"] or score["duplicadas"]:
        frase += (f" {br_int(score['quarentena'])} ficaram separadas para revisão e "
                  f"{br_int(score['duplicadas'])} eram duplicadas (detalhe no relatório de erros).")
    qualidade = c.get("_qualidade") or {}
    if qualidade:
        resumo_q = qualidade.get("resumo") or {}
        arquivos = qualidade.get("arquivos") or {}
        frase += (f" Erros linha a linha: {arquivos.get('erros', 'relatório de erros')}; "
                  f"de onde cada número veio: {arquivos.get('governanca', 'relatório de governança')}. "
                  f"{resumo_q.get('regras_aplicadas', 0)} regra(s) declarada(s) aplicada(s); "
                  f"{resumo_q.get('hipoteses_pendentes', 0)} hipótese(s) aguardando confirmação "
                  f"(nenhuma aplicada sem confirmação).")
    ws.merge_range(linha, 0, linha, colunas - 1, frase,
                   lv.fmt("texto", bold=True, font_size=12, bg_color=fundo, font_color=NAVY,
                          indent=1, valign="vcenter"))
    ws.set_row(linha, 52 if qualidade else 34)
    return linha + 2


def _eh_identificador(coluna):
    """Código/ID não é medida: somar codigo_ibge como KPI é adivinhação."""
    nome = str(coluna).lower()
    return (nome in ("id", "codigo", "cod") or nome.startswith(("id_", "codigo_", "cod_"))
            or nome.endswith(("_id", "_codigo")))


def _visao_executiva(lv, c):
    projeto = c["projeto"]
    objetivo = (projeto.get("objetivo_analise") or projeto.get("descricao") or
                "Análise completa dos dados: o que aconteceu, onde estão as oportunidades e o que fazer.")
    ws = lv.aba(ABAS[0], f"VISÃO EXECUTIVA — {nome_exibicao(projeto, c['nome'])}",
                str(objetivo), 10, [23, 15, 23, 15, 23, 15, 23, 15, 20, 20])
    ws.freeze_panes(3, 0)
    linha = _banner_score(lv, ws, 3, c)
    analise_periodo = c.get("_analise") or {}
    tends_periodo = analise_periodo.get("tendencias") or []
    res_periodo = analise_periodo.get("resultados") or {}
    if res_periodo.get("periodo_texto"):
        texto_periodo = f"Período analisado: {res_periodo['periodo_texto']}."
    elif tends_periodo and len(tends_periodo[0]["serie"]):
        serie_periodo = tends_periodo[0]["serie"]
        texto_periodo = (f"Período analisado: de {serie_periodo.index[0]} "
                         f"a {serie_periodo.index[-1]} "
                         f"({tends_periodo[0].get('titulo') or 'série principal'}).")
    else:
        texto_periodo = ("Período analisado: não declarado nos agrupamentos "
                         "deste projeto — cada painel declara sua base.")
    ws.merge_range(linha, 0, linha, 9, texto_periodo, lv.nota)
    ws.set_row(linha, 22)
    linha += 1

    resumos = []
    for nome, (df, formatos) in c["relatorios"].items():
        regra = projeto.get("relatorios", {}).get(nome, {})
        if _tipo_analise_negocio(nome, regra) != "indicadores" or df.empty:
            continue
        for coluna in df.columns:
            valor = _num(df.iloc[0][coluna])
            if valor is not None and (coluna in formatos or pd.api.types.is_numeric_dtype(df[coluna])) \
                    and (regra.get("principal") == coluna or not _eh_identificador(coluna)):
                resumos.append((str(regra.get("titulo") or _legivel(nome)), _legivel(coluna), valor,
                                formatos.get(coluna, "decimal"), bool(regra.get("principal") == coluna)))
    lv.faixa(ws, linha, "RESULTADOS PRINCIPAIS", 10)
    if resumos:
        principais = [x for x in resumos if x[4]]
        principais.extend(x for x in resumos if x not in principais)
        principais = principais[:4]
        for _rel, nome_kpi, _v, _f, _p in principais:
            lv.registro.reivindicar(("kpi", nome_kpi), "Visão Executiva")
        for i, (relatorio, nome, valor, formato, _) in enumerate(principais):
            col = i * 2
            ws.merge_range(linha + 1, col, linha + 1, col + 1, nome,
                           lv.fmt("texto", bold=True, bg_color=AZUL_CLARO, font_color=NAVY, align="center"))
            fmt = lv.fmt(formato, bold=True, font_size=19, font_color=NAVY, align="center",
                         bg_color="#F7F9FC")
            ws.merge_range(linha + 2, col, linha + 2, col + 1, "", fmt)
            ws.write_number(linha + 2, col, valor, fmt)
            ws.merge_range(linha + 3, col, linha + 3, col + 1, relatorio,
                           lv.fmt("texto", font_size=8, font_color=TEXTO_SUAVE, align="center"))
        # cartão de confiança ao lado dos KPIs
        analise = c.get("_analise")
        if analise:
            score = analise["score"]
            icone, texto, cor, fundo = semaforo(score["nota"], score["limiar_verde"],
                                                score["limiar_ambar"])
            ws.merge_range(linha + 1, 8, linha + 1, 9, "Qualidade do dado",
                           lv.fmt("texto", bold=True, bg_color=AZUL_CLARO, font_color=NAVY, align="center"))
            fmt = lv.fmt("inteiro", bold=True, font_size=19, font_color=cor, align="center",
                         bg_color=fundo)
            ws.merge_range(linha + 2, 8, linha + 2, 9, "", fmt)
            ws.write_number(linha + 2, 8, round(score["nota"]), fmt)
            ws.merge_range(linha + 3, 8, linha + 3, 9, f"{icone} {texto} (0 a 100)",
                           lv.fmt("texto", font_size=8, font_color=TEXTO_SUAVE, align="center"))
        linha += 5
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 9,
                       "Os indicadores aparecem aqui quando o projeto declara um relatório de resumo.",
                       lv.fmt("texto", bg_color=AMARELO_CLARO, font_color=NAVY, indent=1))
        linha += 3

    lv.faixa(ws, linha, "O QUE MAIS IMPORTA NESTA ANÁLISE", 10)
    analise = c.get("_analise") or {}
    descobertas = analise.get("descobertas") or []
    if descobertas:
        for i, d in enumerate(descobertas[:3], start=linha + 1):
            ws.merge_range(i, 0, i, 9, f"{i - linha}. {d['titulo']} — {d['fato']}",
                           lv.fmt("texto", bg_color=VERDE_CLARO if i == linha + 1 else "#F3F5F8",
                                  font_size=11, indent=1, valign="vcenter"))
            ws.set_row(i, 42)
        linha += min(len(descobertas), 3) + 2
    else:
        achados = _gerar_insights_negocio(c)
        for i, insight in enumerate(achados[:3], start=linha + 1):
            ws.merge_range(i, 0, i, 9, insight,
                           lv.fmt("texto", bg_color="#F3F5F8", font_size=11, indent=1, valign="vcenter"))
            ws.set_row(i, 38)
        linha += min(len(achados), 3) + 2

    # Leitura e decisão: recomendação principal + portas para as abas 7 e 9
    dados_decisao = c.get("_decisao") or {}
    principal = dados_decisao.get("principal")
    lv.faixa(ws, linha, "LEITURA E DECISÃO", 10)
    linha += 1
    if principal:
        ws.merge_range(linha, 0, linha, 9,
                       f"★ Melhor caminho: {principal['acao']} "
                       f"(impacto {principal['impacto']}/5, esforço {principal['esforco']}/5; "
                       f"prazo {principal['prazo']}). Justificativa, alternativas e metas "
                       f"na aba 9. Tomada de Decisão.",
                       lv.fmt("texto", bold=True, bg_color=VERDE_CLARO, font_size=11,
                              indent=1, valign="vcenter"))
        ws.set_row(linha, 42)
        linha += 1
    resumo_ml = (c.get("_ml") or {}).get("resumo_executivo") if isinstance(c.get("_ml"), dict) else None
    if resumo_ml:
        ws.merge_range(linha, 0, linha, 9, f"Previsão: {_resumo_ml_leigo(resumo_ml)} Detalhes na aba 12. Inteligência Preditiva.",
                       lv.fmt("texto", bold=True, bg_color="#E8EAF6", font_size=11,
                              indent=1, valign="vcenter"))
        ws.set_row(linha, 42)
        linha += 1
    for aba_alvo, texto in [
            (ABAS[6], "→ Ler a história completa em texto corrido: aba 7. Análise Descritiva"),
            (ABAS[8], "→ Ver opções, matriz impacto × esforço e plano 30/60/90: aba 9. Tomada de Decisão")]:
        ws.merge_range(linha, 0, linha, 9, "", lv.fmt("texto", bg_color="#EDF2FA", indent=1))
        ws.write_url(linha, 0, _link_aba(aba_alvo),
                     lv.fmt("texto", bg_color="#EDF2FA", font_color="#0563C1",
                            underline=1, font_size=11, indent=1), texto)
        ws.set_row(linha, 24)
        linha += 1
    linha += 1

    # Sem gráfico repetido: tendência e ranking aparecem uma única vez,
    # na aba 2. Dashboard. Aqui fica só o ponteiro (curadoria).
    lv.faixa(ws, linha, "ONDE ESTÁ CADA ANÁLISE (UMA VEZ SÓ)", 10)
    linha += 1
    for aba_alvo, texto in [
            (ABAS[1], "→ Gráficos e painéis, cada pergunta uma vez: aba 2. Dashboard"),
            (ABAS[4], "→ Segmentos que não estão no dashboard: aba 5. Segmentos e Rankings"),
            (ABAS[5], "→ Cruzamentos, distribuição e confronto direto: aba 6. Cruzamentos e Distribuição")]:
        ws.merge_range(linha, 0, linha, 9, "", lv.fmt("texto", bg_color="#EDF2FA", indent=1))
        ws.write_url(linha, 0, _link_aba(aba_alvo),
                     lv.fmt("texto", bg_color="#EDF2FA", font_color="#0563C1",
                            underline=1, font_size=11, indent=1), texto)
        ws.set_row(linha, 24)
        linha += 1
    linha += 1
    perguntas = projeto.get("perguntas_negocio") or []
    if perguntas:
        lv.faixa(ws, linha, "PERGUNTAS QUE ESTE RELATÓRIO RESPONDE", 10)
        for i, pergunta in enumerate(perguntas[:5], start=linha + 1):
            ws.merge_range(i, 0, i, 9, f"• {pergunta}",
                           lv.fmt("texto", bg_color=AZUL_CLARO, font_size=11, indent=1))
            ws.set_row(i, 28)
        linha += min(len(perguntas), 5) + 2
    ws.merge_range(linha, 0, linha, 9,
                   "Como ler: fato é o número observado; hipótese é uma explicação possível, não uma causa "
                   "provada; recomendação é o próximo passo sugerido. História completa na aba 7, descobertas na aba 8, decisão na aba 9.",
                   lv.nota)
    ws.set_row(linha, 30)


def _comparativos_tendencia(lv, c, ws, linha):
    analise = c.get("_analise") or {}
    for t in (analise.get("tendencias") or []):
        # uma análise de cada coisa: comparativo da medida já vista não repete
        if not lv.registro.reivindicar(
                chave_analise(pergunta=f"Comparativos de {t['medida']}: variação, "
                                       "ano anterior e média móvel",
                              recorte=t.get("filtro")),
                f"Tendências: comparativos {t['titulo']}"):
            continue
        lv.faixa(ws, linha, f"COMPARATIVOS — {t['titulo'].upper()}", 9)
        mensal = t.get("dimensao") == "ano_mes"
        ws.merge_range(linha + 1, 0, linha + 1, 8,
                       "Variação período a período"
                       + (", contra o mesmo mês do ano anterior" if mensal else "")
                       + " e média móvel de 3 períodos (suaviza picos isolados). "
                       "Período incompleto no fim da base distorce "
                       "a última variação: confira a cobertura antes de concluir.", lv.nota)
        ws.set_row(linha + 1, 30)
        tipos = {_legivel(t["medida"]): t["formato"], "Variação no período": "percentual",
                 "Vs. mesmo período do ano anterior": "percentual",
                 "Média móvel (3 períodos)": t["formato"]}
        tabela_comp = t["tabela"].tail(24)
        if not mensal:
            # série anual: "ano anterior" é a própria variação — coluna
            # duplicada com outro nome não é análise nova
            tabela_comp = tabela_comp.drop(
                columns=["Vs. mesmo período do ano anterior"], errors="ignore")
        linha = lv.tabela(ws, linha + 2, tabela_comp, tipos)
        break  # curadoria: no máximo um comparativo nesta aba
    return linha


def _rankings_extra(lv, c, ws, linha):
    analise = c.get("_analise") or {}
    for r in (analise.get("rankings") or []):
        # ranking já mostrado (dashboard/segmentos) não aparece de novo
        if not lv.registro.reivindicar(
                chave_analise(r["medida"], r["dimensao"], r["titulo"],
                              recorte=r.get("filtro")),
                f"Segmentos: ranking {r['titulo']}"):
            continue
        lv.faixa(ws, linha, f"RANKING — {r['titulo'].upper()} (participação e concentração)", 9)
        tab = r["tabela"].head(12)
        tipos = {_legivel(r["medida"]): r["formato"], "Participação": "percentual",
                 "Soma até aqui": "percentual"}
        ws.merge_range(linha + 1, 0, linha + 1, 8,
                       "Como ler: 'Soma até aqui' é a soma correndo de cima para baixo — "
                       "o primeiro item sozinho, depois ele mais o segundo, e assim por diante. "
                       "Serve para ver quantos valores concentram metade (ou quase tudo) do total: "
                       "quanto mais rápido ela sobe, mais concentrado está o resultado.",
                       lv.nota)
        ws.set_row(linha + 1, 30)
        linha = lv.tabela(ws, linha + 2, tab, tipos)
        if len(r["tabela"]) > 12:
            ws.write(linha - 1, 0, f"Mostrando os 12 maiores de {len(r['tabela'])}; "
                                   "o completo está no anexo de dados.", lv.nota)
            linha += 1
        break  # curadoria: no máximo um ranking extra nesta aba
    return linha


def _recorte_fase(lv, c, ws, linha):
    """Fase da temporada (quartos): perspectiva de tempo, uma vez só."""
    res = (c.get("_analise") or {}).get("resultados") or {}
    fase = (res.get("recortes_tempo") or {}).get("fase")
    if fase is None or not len(fase):
        return linha
    pergunta = (f"Início, meio e fim da temporada de {res.get('periodo_curto') or ''}: "
                f"quando sai mais {res['rotulo_valor'].lower()}?")
    if not lv.registro.reivindicar(chave_analise(pergunta=pergunta),
                                   "Tendências: fase da temporada"):
        return linha
    lv.faixa(ws, linha, f"FASE DA TEMPORADA — {pergunta.upper()}", 9)
    ws.merge_range(linha + 1, 0, linha + 1, 8,
                   "Cada linha é um quarto da temporada (rodada dividida pelo total "
                   "de rodadas daquela temporada, para formatos diferentes caberem "
                   "na mesma leitura). A coluna Confrontos mostra a base de cada fase.",
                   lv.nota)
    ws.set_row(linha + 1, 30)
    col_gols = f"{res['rotulo_valor']} por confronto"
    tipos = {"Confrontos": "inteiro", col_gols: "decimal",
             f"Vitória de quem joga {res['rotulo_a']}": "percentual",
             "Empate": "percentual",
             f"Vitória de quem joga {res['rotulo_b']}": "percentual"}
    return lv.tabela(ws, linha + 2, fase, tipos)


def _estatisticas_por_entidade(lv, c, ws, linha):
    """Tabela de apoio: média de cada estatística declarada por entidade.

    Não é ranking novo: é a base numérica dos painéis de estatística,
    com jogos com dado e temporadas para a exposição ficar visível."""
    res = (c.get("_analise") or {}).get("resultados") or {}
    ests = res.get("estatisticas") or {}
    if not ests:
        return linha
    rot = res["rotulo_entidade"]
    tabela = None
    for est in ests.values():
        parte = est["por_entidade"][[rot, "media", "jogos_com_dado"]].rename(
            columns={"media": f"{est['rotulo']} por confronto",
                     "jogos_com_dado": f"Jogos com {est['rotulo'].lower()}"})
        tabela = parte if tabela is None else tabela.merge(parte, on=rot, how="outer")
    if tabela is None or not len(tabela):
        return linha
    if not lv.registro.reivindicar(
            chave_analise(pergunta="Estatísticas declaradas por entidade (tabela de apoio)"),
            "Segmentos: estatísticas por entidade"):
        return linha
    lv.faixa(ws, linha, f"ESTATÍSTICAS POR {rot.upper()} — MÉDIA POR CONFRONTO "
             "(TABELA DE APOIO DOS PAINÉIS)", 9)
    ws.merge_range(linha + 1, 0, linha + 1, 8,
                   "Média só dos confrontos em que a fonte registrou a variável; "
                   "coluna de jogos com dado mostra a base de cada média. Célula "
                   "vazia é lacuna da fonte, não zero. Cobertura completa de cada "
                   "variável está na aba Cruzamentos, em Variáveis desta base.",
                   lv.nota)
    ws.set_row(linha + 1, 30)
    tipos = {col: ("inteiro" if col.startswith("Jogos com") else "decimal")
             for col in tabela.columns if col != rot}
    return lv.tabela(ws, linha + 2, tabela, tipos)


def _cruzamentos_distribuicao(lv, c):
    projeto = c["projeto"]
    ws = lv.aba(ABAS[5], f"CRUZAMENTOS E DISTRIBUIÇÃO — {nome_exibicao(projeto, c['nome'])}",
                "Só o que ainda não apareceu: combinações, confronto direto e formato dos números — cada análise uma vez só.",
                10, [26, 18, 18, 18, 18, 18, 18, 18, 18, 18])
    ws.freeze_panes(3, 0)
    analise = c.get("_analise") or {}
    linha = 3
    fluxo_dados = analise.get("fluxo")
    if fluxo_dados and lv.registro.reivindicar(
            chave_analise(pergunta=f"Tabela de detalhe do fluxo "
                                   f"{fluxo_dados['rotulo_entrada']} x "
                                   f"{fluxo_dados['rotulo_saida']} por ano"),
            "Cruzamentos: fluxo"):
        rot_e, rot_s = fluxo_dados["rotulo_entrada"], fluxo_dados["rotulo_saida"]
        lv.faixa(ws, linha, f"FLUXO — {rot_e.upper()} × {rot_s.upper()} POR ANO", 10)
        por_ano = fluxo_dados["por_ano"]
        tipos = {"Ano": "ano", rot_e: "inteiro", rot_s: "inteiro", "Saldo": "inteiro",
                 "Quadro no fim do ano": "inteiro",
                 "Rotatividade (saídas ÷ quadro médio)": "percentual"}
        linha = lv.tabela(ws, linha + 1, por_ano, tipos)
        linha = _grafico_aux(lv, ws, linha, 0,
                             f"{rot_e} e {rot_s} por ano: o quadro está crescendo?",
                             por_ano["Ano"].astype(str).tolist(),
                             [(rot_e, por_ano[rot_e].astype(float).tolist()),
                              (rot_s, por_ano[rot_s].astype(float).tolist())],
                             "column", "inteiro", largura=760, altura=300)
        for nome_recorte, tabela in list(fluxo_dados["recortes"].items())[:1]:
            lv.faixa(ws, linha, f"FLUXO POR {nome_recorte.upper()}", 10)
            linha = lv.tabela(ws, linha + 1, tabela.head(15),
                              {rot_e: "inteiro", rot_s: "inteiro", "Saldo": "inteiro",
                               "Quadro atual": "inteiro"})
    from motor_lake.curadoria import MAX_CRUZAMENTOS
    mostrados_cz = 0
    for cz in (analise.get("cruzamentos") or []):
        if mostrados_cz >= MAX_CRUZAMENTOS:
            break
        if not lv.registro.reivindicar(
                chave_analise(pergunta=f"Tabela de detalhe do cruzamento "
                                       f"{cz['medida']} por {' x '.join(cz['grupos'])}",
                              recorte=cz.get("filtro")),
                f"Cruzamentos: {cz['titulo']}"):
            continue
        mostrados_cz += 1
        lv.faixa(ws, linha, f"CRUZAMENTO — {cz['titulo'].upper()}", 10)
        ws.merge_range(linha + 1, 0, linha + 1, 9,
                       f"O que está sendo analisado: {_legivel(cz['medida']).lower()} na "
                       f"combinação {_legivel(cz['grupos'][0]).lower()} × "
                       f"{_legivel(cz['grupos'][1]).lower()}, só as combinações que mais "
                       "pesam. Como ler: participação é a fatia do total; combinação "
                       "forte não prova que um lado causa o outro.", lv.nota)
        ws.set_row(linha + 1, 30)
        tipos = {_legivel(cz["medida"]): cz["formato"], "Participação": "percentual"}
        linha = lv.tabela(ws, linha + 2, cz["tabela"].head(12), tipos)
    res = analise.get("resultados")
    if res:
        rot = res["rotulo_entidade"]
        # classificação/distribuição já estão no dashboard: não repetem aqui
        if lv.registro.reivindicar(chave_analise(pergunta=
                f"Vitórias, empates e derrotas de {res.get('periodo_curto') or ''}: "
                f"de que é feita a campanha de cada {rot.lower()}?"),
                "Cruzamentos: classificação"):
            lv.faixa(ws, linha, f"CLASSIFICAÇÃO E FORMA — {rot.upper()} "
                     "(VITÓRIA, EMPATE, DERROTA, CASA × FORA)", 10)
            ws.merge_range(linha + 1, 0, linha + 1, 9,
                           f"Período analisado: {res.get('periodo_curto') or ''} "
                           f"({res.get('periodo_texto') or ''}). Aproveitamento é a fatia "
                           "dos pontos disputados que cada um conquistou (100% seria vencer "
                           f"tudo). Forma mostra os {res['janela']} jogos mais recentes de "
                           f"cada um até {res.get('referencia') or ''}, último jogo da base "
                           "(V vitória, E empate, D derrota, do mais antigo ao mais "
                           "recente; quem saiu da competição tem a janela encerrada no "
                           "último jogo que disputou). Sem sofrer/sem marcar/ambos "
                           "marcam são a fatia dos confrontos em que isso aconteceu.",
                           lv.nota)
            ws.set_row(linha + 1, 30)
            tipos = {"Posição": "inteiro", "Confrontos": "inteiro", "Vitórias": "inteiro",
                     "Empates": "inteiro", "Derrotas": "inteiro", "Saldo": "inteiro",
                     "Pontos": "inteiro", "Aproveitamento": "percentual",
                     f"Aproveitamento {res['rotulo_a']}": "percentual",
                     f"Aproveitamento {res['rotulo_b']}": "percentual",
                     f"Pontos nos últimos {res['janela']}": "inteiro",
                     "Invicto há": "inteiro", "Sem sofrer": "percentual",
                     "Sem marcar": "percentual", "Ambos marcam": "percentual"}
            colunas = ["Posição", rot, "Confrontos", "Vitórias", "Empates", "Derrotas",
                       f"{res['rotulo_valor']} a favor", f"{res['rotulo_valor']} contra",
                       "Saldo", "Pontos", "Aproveitamento",
                       f"Aproveitamento {res['rotulo_a']}",
                       f"Aproveitamento {res['rotulo_b']}",
                       f"Forma (últimos {res['janela']})", "Invicto há"]
            linha = lv.tabela(ws, linha + 2,
                              res["classificacao"].head(20)[colunas], tipos)
            lv.faixa(ws, linha, "COMO OS CONFRONTOS TERMINAM — RESULTADOS E PLACARES", 10)
            linha = lv.tabela(ws, linha + 1, res["distribuicao"],
                              {"Confrontos": "inteiro", "Participação": "percentual"})
            linha = lv.tabela(ws, linha, res["placares"],
                              {"Confrontos": "inteiro", "Participação": "percentual"})
        lv.registro.reivindicar(chave_analise(pergunta="Confronto direto: quem leva vantagem no duelo?"),
                                "Cruzamentos: confronto direto")
        lv.faixa(ws, linha, "CONFRONTO DIRETO — PARES QUE MAIS SE ENFRENTARAM", 10)
        rot_e = res["rotulo_entidade"].lower()
        ws.merge_range(linha + 1, 0, linha + 1, 9,
                       f"Como ler cada linha: o confronto é '{res['rotulo_entidade']} da esquerda "
                       f"× {res['rotulo_entidade']} da direita'. As colunas 'da esquerda' são do "
                       f"{rot_e} escrito antes do ×; as 'da direita', do {rot_e} depois do ×. "
                       "Não é primeiro/segundo turno: é a posição do nome na linha.",
                       lv.nota)
        ws.set_row(linha + 1, 30)
        tipos_conf = {c: "inteiro" for c in res["confronto_direto"].columns
                      if c != "Confronto"}
        linha = lv.tabela(ws, linha + 2, res["confronto_direto"], tipos_conf)
        # inventário honesto de variáveis: o que a fonte tem, com cobertura,
        # e o que NÃO tem (lacuna declarada, nunca número inventado)
        # seções declaradas pelo projeto (variáveis de outras tabelas da
        # fonte): cada uma uma vez, com pergunta, leitura, tabela e gráfico
        for secao in (c.get("secoes_extras") or []):
            if not lv.registro.reivindicar(
                    chave_analise(pergunta=secao.get("pergunta") or secao.get("titulo")),
                    f"Cruzamentos: {secao.get('titulo')}"):
                continue
            lv.faixa(ws, linha, str(secao.get("titulo") or "").upper(), 10)
            if secao.get("leitura"):
                ws.merge_range(linha + 1, 0, linha + 1, 9, secao["leitura"], lv.nota)
                ws.set_row(linha + 1, 42)
                linha += 1
            graf = secao.get("grafico")
            if graf:
                linha = _grafico_aux(lv, ws, linha + 1, 0,
                                     secao.get("pergunta") or secao.get("titulo"),
                                     graf["categorias"], graf["series"],
                                     graf.get("tipo", "bar"), graf.get("formato", "decimal"),
                                     largura=760, altura=graf.get("altura", 320))
            if secao.get("tabela") is not None:
                linha = lv.tabela(ws, linha, secao["tabela"], secao.get("tipos") or {})
        ests = res.get("estatisticas") or {}
        lacunas = res.get("lacunas") or []
        inventario = res.get("inventario") or []
        if ests or lacunas or inventario:
            lv.faixa(ws, linha, "VARIÁVEIS DESTA BASE — O QUE TEM, COM COBERTURA, "
                     "E O QUE NÃO TEM", 10)
            linhas_var = []
            # inventário completo declarado: TODA variável de TODAS as
            # tabelas da fonte, onde aparece ou fora com motivo — nada
            # ignorado em silêncio
            for item in inventario:
                if isinstance(item, dict):
                    linhas_var.append({
                        "Tabela da fonte": item.get("tabela") or "",
                        "Variável": item.get("variavel") or "",
                        "Situação": item.get("situacao") or "",
                        "Cobertura": item.get("cobertura") or ""})
            ja = {str(x.get("Variável", "")).lower() for x in linhas_var}
            for est in ests.values():
                if est["rotulo"].lower() in ja:
                    continue
                pers = est.get("periodos_com_dado") or []
                faixa = (f"{int(min(pers))} a {int(max(pers))}" if pers else "—")
                linhas_var.append({
                    "Tabela da fonte": "", "Variável": est["rotulo"],
                    "Situação": "Na base, analisada uma vez no Dashboard",
                    "Cobertura": f"{est['confrontos_com_dado']} confrontos ({faixa})".replace(
                        f"{est['confrontos_com_dado']}",
                        f"{est['confrontos_com_dado']:,}".replace(",", "."))})
            for lac in lacunas:
                if isinstance(lac, dict):
                    linhas_var.append({"Tabela da fonte": "— (não existe na fonte)",
                                       "Variável": lac.get("variavel") or "",
                                       "Situação": "NÃO está nesta base — não analisada",
                                       "Cobertura": lac.get("onde_buscar") or ""})
                else:
                    linhas_var.append({"Tabela da fonte": "— (não existe na fonte)",
                                       "Variável": str(lac),
                                       "Situação": "NÃO está nesta base — não analisada",
                                       "Cobertura": ""})
            import pandas as _pd
            linha = lv.tabela(ws, linha + 1, _pd.DataFrame(linhas_var), {})
    distribuicao = analise.get("distribuicoes")
    if distribuicao is not None and len(distribuicao):
        lv.faixa(ws, linha, "DISTRIBUIÇÃO — O VALOR TÍPICO DE CADA MEDIDA", 10)
        ws.merge_range(linha + 1, 0, linha + 1, 9,
                       "A mediana é o valor típico (metade fica abaixo, metade acima). Quando a média é bem "
                       "maior que a mediana, poucos valores muito altos estão puxando o resultado.", lv.nota)
        ws.set_row(linha + 1, 30)
        mostrar = distribuicao.drop(columns=["_moeda"])
        tipos = {"Registros": "inteiro", "Valores muito fora do padrão": "inteiro"}
        # formato por linha: moeda com R$, valor pequeno com 2 casas
        # (decimal de 1 casa virava 0,0 e escondia a medida)
        destaques = {}
        colunas_valor = [c for c in mostrar.columns
                         if c not in ("Tabela", "Medida", "Registros",
                                      "Valores muito fora do padrão")]
        for i, (_, registro) in enumerate(distribuicao.iterrows()):
            for coluna in colunas_valor:
                if registro.get("_moeda"):
                    destaques[(i, coluna)] = {
                        "num_format": FORMATO_EXCEL["moeda"]}
                elif abs(float(registro[coluna])) < 1:
                    destaques[(i, coluna)] = {
                        "num_format": "[$-416]#,##0.00"}
        linha = lv.tabela(ws, linha + 2, mostrar, tipos,
                          destaques=destaques)
    eventos_dados = analise.get("eventos")
    if eventos_dados:
        lv.faixa(ws, linha, f"EVENTOS DO CALENDÁRIO — {eventos_dados['titulo'].upper()}", 10)
        tab = eventos_dados["tabela"].copy()
        tab.columns = [_legivel(col) for col in tab.columns]
        linha = lv.tabela(ws, linha + 1, tab.head(12),
                          {_legivel(eventos_dados["medida"]): eventos_dados["formato"]})
    if linha == 3:
        ws.merge_range(3, 0, 5, 9,
                       "Declare dimensões e medidas nos relatórios do projeto para gerar cruzamentos, "
                       "distribuição e fluxo automaticamente.", lv.nota)


# ------------------------------------------------- narrativa e decisão (abas 7 e 9)

TEAL_ESCURO = "#0F766E"
VERDE_DECISAO = "#4A7029"


def _paragrafo(lv, ws, linha, texto, colunas=10, fundo=None, negrito=False,
               tamanho=11, italico=False):
    """Texto corrido legível: largura cheia, quebra automática, altura pela leitura."""
    fmt = lv.fmt("texto", font_size=tamanho, bold=negrito, italic=italico,
                 bg_color=fundo or BRANCO, font_color="#262626", indent=1,
                 valign="vcenter")
    ws.merge_range(linha, 0, linha, colunas - 1, texto, fmt)
    linhas = max(1, math.ceil(len(texto) / 168))
    ws.set_row(linha, linhas * 17 + 10)
    return linha + 1


def _analise_descritiva(lv, c):
    projeto = c["projeto"]
    ws = lv.aba(ABAS[6], f"ANÁLISE DESCRITIVA — {nome_exibicao(projeto, c['nome'])}",
                "A história que os dados contam, em texto corrido: o que aconteceu, "
                "o que isso significa e onde a leitura é fraca.",
                10, [18] * 10)
    ws.freeze_panes(3, 0)
    linha = 3  # banner de qualidade uma vez: executiva/dashboard/qualidade
    narrativa_dados = c.get("_narrativa")
    if not narrativa_dados:
        ws.merge_range(linha, 0, linha + 1, 9,
                       "Declare dimensões, medidas e datas nos relatórios do projeto para "
                       "gerar a narrativa descritiva automaticamente.", lv.nota)
        return
    for capitulo in narrativa_dados["capitulos"]:
        fmt = lv.fmt("texto", bold=True, font_size=12, bg_color=TEAL_ESCURO,
                     font_color=BRANCO, indent=1, valign="vcenter")
        lv.faixa(ws, linha, capitulo["titulo"].upper(), 10, fmt, 26)
        linha += 1
        for paragrafo in capitulo["paragrafos"]:
            linha = _paragrafo(lv, ws, linha, paragrafo)
        linha = _paragrafo(lv, ws, linha, f"O que isso significa: {capitulo['significa']}",
                           fundo="#EDF2FA", negrito=True)
        if capitulo.get("ressalva"):
            linha = _paragrafo(lv, ws, linha, f"Ressalva: {capitulo['ressalva']}",
                               fundo=AMARELO_CLARO, italico=True, tamanho=10)
        linha += 1
    linha = _capitulos_ml(lv, ws, linha, c,
                          "E O FUTURO? — PREVISÃO EM TEXTO (MACHINE LEARNING)")
    lv.faixa(ws, linha, "A HISTÓRIA QUE OS DADOS CONTAM (SÍNTESE)", 10)
    linha += 1
    for i, frase in enumerate(narrativa_dados["sintese"], start=1):
        linha = _paragrafo(lv, ws, linha, f"{i}. {frase}",
                           fundo=VERDE_CLARO if i == 1 else "#F3F5F8", negrito=(i == 1))
    if narrativa_dados.get("omitidos"):
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            "Capítulos omitidos por configuração do projeto: "
            + "; ".join(narrativa_dados["omitidos"]) + ".",
            italico=True, tamanho=10)
    linha = _paragrafo(
        lv, ws, linha,
        "Daqui para a decisão: as descobertas ranqueadas estão na aba 8 e o caminho "
        "recomendado, com opções e metas, na aba 9. Tomada de Decisão.",
        fundo="#EDF2FA", negrito=True)


def _tomada_decisao(lv, c):
    projeto = c["projeto"]
    ws = lv.aba(ABAS[8], f"TOMADA DE DECISÃO — {nome_exibicao(projeto, c['nome'])}",
                "Vendo toda a análise: o melhor caminho, as alternativas, o que medir "
                "e quando revisar. Impacto é estimativa com premissa explícita.",
                10, [18] * 10)
    ws.freeze_panes(3, 0)
    linha = 3  # banner de qualidade uma vez: executiva/dashboard/qualidade
    dados = c.get("_decisao")
    if not dados or not dados.get("decisoes"):
        ws.merge_range(linha, 0, linha + 1, 9,
                       "Sem descobertas suficientes para recomendar caminho: declare "
                       "dimensões e medidas nos relatórios e rode de novo.", lv.nota)
        return
    principal = dados["principal"]
    if principal:
        fmt = lv.fmt("texto", bold=True, font_size=12, bg_color=VERDE_DECISAO,
                     font_color=BRANCO, indent=1, valign="vcenter")
        lv.faixa(ws, linha, "★ MELHOR CAMINHO — RECOMENDAÇÃO PRINCIPAL", 10, fmt, 28)
        linha += 1
        linha = _paragrafo(lv, ws, linha, principal["acao"], fundo=VERDE_CLARO,
                           negrito=True, tamanho=12)
        linha = _paragrafo(lv, ws, linha,
                           f"Por quê: {principal['justificativa']} "
                           f"Impacto esperado: {principal['impacto_texto']} "
                           f"Prazo: {principal['prazo']}. Como medir: {principal['metrica']} — "
                           f"meta: {principal['meta']}; revisar em {principal['revisao']}.",
                           fundo="#F3F5F8")
        linha += 1
    for decisao_item in dados["decisoes"]:
        fmt = lv.fmt("texto", bold=True, font_size=12, bg_color=VERDE_DECISAO,
                     font_color=BRANCO, indent=1, valign="vcenter")
        lv.faixa(ws, linha, f"{decisao_item['codigo']} — {decisao_item['titulo'].upper()}",
                 10, fmt, 26)
        linha += 1
        linha = _paragrafo(lv, ws, linha,
                           f"Descoberta que sustenta: {decisao_item['descoberta']}",
                           fundo="#EDF2FA", italico=True, tamanho=10)
        tabela = pd.DataFrame([{
            "Código": op["codigo"] + (" ★" if op["recomendada"] else ""),
            "Opção (o que fazer)": op["acao"],
            "Por que os dados sugerem": op["porque"],
            "Impacto esperado (estimativa)": op["impacto_texto"],
            "Impacto (1–5)": op["impacto"], "Esforço (1–5)": op["esforco"],
            "Risco": op["risco"], "Prazo": op["prazo"],
            "Como medir se deu certo": f"{op['metrica']} — meta: {op['meta']}; "
                                       f"revisar em {op['revisao']}.",
        } for op in decisao_item["opcoes"]])
        destaques = {(0, nome): {"bg_color": VERDE_CLARO, "bold": True}
                     for nome in tabela.columns}
        for i in range(len(tabela)):
            for nome in ("Impacto (1–5)", "Esforço (1–5)", "Código", "Prazo"):
                destaques[(i, nome)] = {**destaques.get((i, nome), {}), "align": "center"}
        linha = lv.tabela(ws, linha, tabela,
                          {"Impacto (1–5)": "inteiro", "Esforço (1–5)": "inteiro"},
                          destaques=destaques)
        for j, largura in enumerate([11, 38, 38, 42, 11, 11, 30, 13, 42]):
            ws.set_column(j, j, largura)
    r_ml = c.get("_ml")
    if isinstance(r_ml, dict) and r_ml.get("serie"):
        from motor_lake import ml_apresentacao as _ap
        _ap, _moeda_ml, _rotulo_ml, _periodo_ml = _ml_apresentacao_contexto(c)
        _prox = r_ml["serie"]["previsoes"][0]
        _bt = r_ml["serie"]["backtest"]
        _ult_data, _ult_valor, _ = _ap.ultimo_real(r_ml["serie"]["historico"])
        lv.faixa(ws, linha, "COMO USAR A PREVISÃO NESTA DECISÃO (ATUAL × PREDITIVO)", 10)
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            f"Último resultado real de {_rotulo_ml}: "
            f"{_ap.fmt_valor(_ult_valor, _moeda_ml)} "
            f"({_ap.fmt_periodo(_ult_data)}). Próxima "
            f"previsão ({_ap.fmt_periodo(_prox['data'])}): "
            f"{_ap.fmt_valor(_prox['previsao'], _moeda_ml)}, com faixa provável de "
            f"{_ap.fmt_valor(_prox['min80'], _moeda_ml)} a "
            f"{_ap.fmt_valor(_prox['max80'], _moeda_ml)}. " +
            ("O modelo provou no teste com o passado que erra menos que o chute "
             "simples: dimensione capacidade/caixa perto do topo da faixa e cobre "
             "meta perto da previsão central. Detalhes e gráfico atual × "
             "preditivo na aba 12."
             if _bt["aprovado"] else
             "Nenhum modelo provou errar menos que o chute simples: trate o "
             "número como referência fraca e não dimensione compromisso caro "
             "sobre ele. Detalhes na aba 12."),
            fundo="#EDF2FA", tamanho=10)
        linha += 1
    # matriz impacto × esforço em células, largura cheia (códigos das opções)
    lv.faixa(ws, linha, "PRIORIZAÇÃO — IMPACTO × ESFORÇO (CÓDIGOS DAS OPÇÕES; ★ = RECOMENDADA)", 10)
    linha += 1
    opcoes = [op for d in dados["decisoes"] for op in d["opcoes"]]
    faixas_imp = [("Impacto alto (4–5)", (4, 5)), ("Impacto médio (3)", (3, 3)),
                  ("Impacto baixo (1–2)", (1, 2))]
    faixas_esf = [("Esforço baixo (1–2)", (1, 2), 2, 4), ("Esforço médio (3)", (3, 3), 5, 7),
                  ("Esforço alto (4–5)", (4, 5), 8, 9)]
    ws.merge_range(linha, 0, linha, 1, "Impacto \\ Esforço", lv.cab)
    for nome_esf, _, c0, c1 in faixas_esf:
        ws.merge_range(linha, c0, linha, c1, nome_esf, lv.cab)
    ws.set_row(linha, 30)
    linha += 1
    fundos = {(0, 0): VERDE_CLARO, (0, 1): "#FFF2CC", (2, 2): "#FCE4E4"}
    for i, (nome_imp, (i_min, i_max)) in enumerate(faixas_imp):
        ws.merge_range(linha, 0, linha, 1, nome_imp,
                       lv.fmt("texto", bold=True, bg_color=AZUL_CLARO, font_color=NAVY,
                              align="center", valign="vcenter"))
        for j, (_, (e_min, e_max), c0, c1) in enumerate(faixas_esf):
            codigos = [op["codigo"] + ("★" if op["recomendada"] else "") for op in opcoes
                       if i_min <= op["impacto"] <= i_max and e_min <= op["esforco"] <= e_max]
            ws.merge_range(linha, c0, linha, c1, ", ".join(codigos) or "—",
                           lv.fmt("texto", align="center", valign="vcenter", font_size=12,
                                  bold=bool(codigos), bg_color=fundos.get((i, j), BRANCO)))
        ws.set_row(linha, 34)
        linha += 1
    linha = _paragrafo(lv, ws, linha,
                       "Leitura: comece pelo canto superior esquerdo (impacto alto, esforço "
                       "baixo). Opção no canto inferior direito só com motivo muito forte.",
                       italico=True, tamanho=10)
    lv.faixa(ws, linha, "PLANO DE AÇÃO 30 / 60 / 90 DIAS (OPÇÕES RECOMENDADAS)", 10)
    linha += 1
    for quando, acoes in dados["plano"].items():
        fmt = lv.fmt("texto", bold=True, font_size=11, bg_color=AZUL_CLARO,
                     font_color=NAVY, indent=1, valign="vcenter")
        lv.faixa(ws, linha, quando.upper(), 10, fmt, 24)
        linha += 1
        for acao in acoes or ["Sem ação nova neste horizonte: executar e medir o que "
                              "já está em andamento."]:
            linha = _paragrafo(lv, ws, linha, f"• {acao}", tamanho=10)
    linha += 1
    for titulo, itens, fundo in [
            ("O QUE NÃO FAZER (E POR QUÊ)", dados["nao_fazer"], "#FCE4E4"),
            ("RISCOS DE NÃO AGIR", dados["riscos_nao_agir"], AMARELO_CLARO),
            ("GATILHOS PARA MUDAR DE ROTA", dados["gatilhos"], "#EDF2FA")]:
        if not itens:
            continue
        lv.faixa(ws, linha, titulo, 10)
        linha += 1
        for item in itens:
            linha = _paragrafo(lv, ws, linha, f"• {item}", fundo=fundo, tamanho=10)
        linha += 1


def _insights_negocio(lv, c):
    projeto = c["projeto"]
    ws = lv.aba(ABAS[7], f"DESCOBERTAS E SOLUÇÕES — {nome_exibicao(projeto, c['nome'])}",
                "O que aconteceu, por que pode ter acontecido (hipótese, não causa provada) e o que fazer.",
                10, [30, 15, 30, 15, 30, 15, 18, 15, 15, 15])
    ws.freeze_panes(3, 0)
    linha = 3  # banner de qualidade uma vez: executiva/dashboard/qualidade
    analise = c.get("_analise") or {}
    descobertas = analise.get("descobertas") or []
    lv.faixa(ws, linha, "DESCOBERTAS RANQUEADAS POR IMPACTO", 10)
    if descobertas:
        tabela = pd.DataFrame([{
            "Descoberta": d["titulo"], "O que aconteceu (fato)": d["fato"],
            "Por que pode ter acontecido (hipótese)": d["hipotese"],
            "Solução recomendada": d["recomendacao"], "Impacto": d["impacto"],
        } for d in descobertas[:12]])
        linha = lv.tabela(ws, linha + 1, tabela, {"Impacto": "inteiro"})
        for j, largura in enumerate([34, 52, 52, 52, 10]):
            ws.set_column(j, j, largura)
    else:
        achados = _gerar_insights_negocio(c)
        for i, texto in enumerate(achados[:10], start=linha + 1):
            ws.merge_range(i, 0, i, 9, f"• {texto}",
                           lv.fmt("texto", bg_color="#F3F5F8", font_size=11, indent=1, valign="vcenter"))
            ws.set_row(i, 40)
        linha += min(len(achados), 10) + 2
    nao_comp = analise.get("nao_comparaveis") or []
    if nao_comp:
        lv.faixa(ws, linha, "POUCA EXPOSIÇÃO — NÃO COMPARÁVEL (NÃO É DESCOBERTA DE DESEMPENHO)", 10)
        tabela_nc = pd.DataFrame([{
            (d.get("dimensao") or "Categoria").capitalize(): d["categoria"],
            "Por que não entra no ranking de descobertas": d["fato"],
        } for d in nao_comp])
        linha = lv.tabela(ws, linha + 1, tabela_nc)
        ws.set_column(0, 0, 34); ws.set_column(1, 1, 110)
    lv.faixa(ws, linha, "RISCOS, LIMITES E PRÓXIMOS PASSOS", 10)
    limites = [
        "Diferença entre grupos ou períodos indica associação; não prova que uma característica causou o resultado.",
        "Período incompleto no fim da base e linhas separadas para revisão podem enviesar comparações — veja Qualidade e Confiança.",
        "Recomendação é ponto de partida para validar com a área responsável, com meta, custo e prazo definidos.",
        "Próximo passo: a aba 9. Tomada de Decisão transforma estas descobertas em opções priorizadas, com meta e prazo de revisão.",
    ]
    for i, texto in enumerate(limites, start=linha + 1):
        ws.merge_range(i, 0, i, 9, f"• {texto}", lv.nota)
        ws.set_row(i, 30)


def _qualidade_confianca(lv, c):
    projeto = c["projeto"]
    ws = lv.aba(ABAS[9], f"QUALIDADE E CONFIANÇA — {nome_exibicao(projeto, c['nome'])}",
                "Dá para confiar nestes números? A nota, de onde ela vem e o que ficou de fora.",
                10, [30, 15, 30, 15, 20, 15, 20, 15, 15, 15])
    ws.freeze_panes(3, 0)
    analise = c.get("_analise") or {}
    score = analise.get("score")
    linha = _banner_score(lv, ws, 3, c)
    if score:
        lv.faixa(ws, linha, "NOTA DE QUALIDADE — COMPONENTES AUDITÁVEIS", 10)
        tabela = pd.DataFrame([{
            "Componente": nome, "Como é calculado": como, "Nota (0 a 100)": nota, "Peso": peso,
        } for nome, como, nota, peso in score["componentes"]])
        linha = lv.tabela(ws, linha + 1, tabela, {"Nota (0 a 100)": "decimal", "Peso": "inteiro"})
        for j, largura in enumerate([26, 58, 16, 10]):
            ws.set_column(j, j, largura)
        lv.faixa(ws, linha, "COBERTURA DA ANÁLISE", 10)
        cobertura = pd.DataFrame([
            {"Item": "Linhas recebidas", "Quantidade": score["chegaram"]},
            {"Item": "Linhas aproveitadas na análise", "Quantidade": score["aproveitadas"]},
            {"Item": "Separadas para revisão (erro de preenchimento/regra)", "Quantidade": score["quarentena"]},
            {"Item": "Duplicadas removidas", "Quantidade": score["duplicadas"]},
        ])
        linha = lv.tabela(ws, linha + 1, cobertura, {"Quantidade": "inteiro"})
    qualidade = c.get("_qualidade") or {}
    if qualidade:
        lv.faixa(ws, linha, "REGRAS: O QUE VALEU E O QUE É SÓ HIPÓTESE", 10)
        resumo_q = qualidade.get("resumo") or {}
        arquivos = qualidade.get("arquivos") or {}
        regras_df = pd.DataFrame([
            {"Item": "Regras declaradas aplicadas (só elas valem)",
             "Quantidade": resumo_q.get("regras_aplicadas", 0)},
            {"Item": "Problemas que tiraram linha da análise",
             "Quantidade": resumo_q.get("bloqueia", 0)},
            {"Item": "Alertas (linha continuou, vale conferir)",
             "Quantidade": resumo_q.get("alerta", 0)},
            {"Item": "Hipóteses aguardando confirmação (não aplicadas)",
             "Quantidade": resumo_q.get("hipoteses_pendentes", 0)},
            {"Item": "Versão da configuração/regras",
             "Quantidade": resumo_q.get("versao_config", "")},
            {"Item": "Arquivo de erros (linha a linha)",
             "Quantidade": arquivos.get("erros", "")},
            {"Item": "Arquivo de governança (de onde cada número veio)",
             "Quantidade": arquivos.get("governanca", "")},
            {"Item": "Arquivo de devolução (para quem gerou a fonte)",
             "Quantidade": arquivos.get("devolucao", "")},
        ])
        linha = lv.tabela(ws, linha + 1, regras_df)
        ws.set_column(0, 0, 58)
        ws.set_column(1, 1, 52)
    # cobertura de perspectivas: cada medida/dimensão declarada em algum
    # ângulo, e o que ficou de fora nomeado com o motivo
    from motor_lake.cobertura_perspectivas import cobertura as _cobertura
    cob = _cobertura(c, analise)
    lv.faixa(ws, linha, "COBERTURA DE PERSPECTIVAS — O QUE FOI ANALISADO E O QUE FICOU DE FORA", 10)
    ws.merge_range(linha + 1, 0, linha + 1, 9, cob["resumo"], lv.nota)
    ws.set_row(linha + 1, 36)
    linha = lv.tabela(ws, linha + 2, pd.DataFrame(cob["linhas"]))
    ws.set_column(0, 0, 34); ws.set_column(3, 3, 90)
    ws.merge_range(linha, 0, linha, 9,
                   "O detalhe linha a linha do que ficou de fora, com arquivo, linha e ação recomendada, "
                   "está no relatório de erros. Corrija na fonte e rode de novo: a nota deve subir.",
                   lv.nota)
    ws.set_row(linha, 32)


GLOSSARIO_LEIGO = [
    ("Mediana", "O valor típico: metade dos registros fica abaixo, metade acima."),
    ("Média", "Soma dividida pela quantidade. Valores muito altos puxam a média para cima."),
    ("Participação", "Quanto um item representa do total, em porcentagem."),
    ("Concentração", "Quando poucos itens respondem pela maior parte do total."),
    ("Soma até aqui", "Soma correndo de cima para baixo: o 1º sozinho, depois 1º+2º, "
     "e assim por diante. Mostra quantos valores concentram metade do total."),
    ("Saldo", "Entradas menos saídas no período, quando o projeto declara fluxo."),
    ("Média móvel", "Média dos últimos períodos; suaviza picos isolados para ver a tendência."),
    ("Valor atípico", "Valor muito fora do padrão. Pode ser caso real ou erro: confira antes de corrigir."),
    ("Separadas para revisão", "Linhas com problema que ficaram fora dos cálculos, com o motivo registrado."),
    ("Nota de qualidade", "Nota de 0 a 100 da confiança no dado, com componentes abertos na aba Qualidade e Confiança."),
    ("Correlação x causa", "Duas coisas variarem juntas não prova que uma causou a outra."),
]


def _como_ler(lv, c):
    projeto = c["projeto"]
    ws = lv.aba(ABAS[10], f"COMO LER ESTE RELATÓRIO — {nome_exibicao(projeto, c['nome'])}",
                "Glossário em linguagem simples, o que é cada arquivo do pacote e os limites da análise.",
                10, [30, 15, 40, 15, 20, 15, 20, 15, 15, 15])
    ws.freeze_panes(3, 0)
    linha = 3
    lv.faixa(ws, linha, "GLOSSÁRIO RÁPIDO", 10)
    glossario = list(GLOSSARIO_LEIGO)
    analise_cfg = projeto.get("analise") or {}
    if analise_cfg.get("fluxo"):
        fluxo_cfg = analise_cfg["fluxo"]
        glossario += [
            ("Rotatividade", "Saídas divididas pela média do quadro no período "
             f"({fluxo_cfg.get('rotulo_saida', 'saídas')} sobre a média do quadro)."),
            (str(fluxo_cfg.get("rotulo_entrada", "Entradas")),
             "Quantos entraram no período, pela data de entrada declarada."),
            (str(fluxo_cfg.get("rotulo_saida", "Saídas")),
             "Quantos saíram no período, pela data de saída declarada.")]
    tabela = pd.DataFrame(glossario, columns=["Termo", "O que significa"])
    linha = lv.tabela(ws, linha + 1, tabela)
    ws.set_column(0, 0, 30)
    ws.set_column(1, 1, 95)
    lv.faixa(ws, linha, "QUAL ARQUIVO ABRIR PARA QUÊ", 10)
    pacote = pd.DataFrame([
        {"Arquivo": "Relatório completo (este)", "Para quê": "Decidir: visão executiva, análise descritiva, descobertas e tomada de decisão."},
        {"Arquivo": "Relatórios", "Para quê": "Conferir o número detalhado de cada relatório declarado."},
        {"Arquivo": "Relatório de erros", "Para quê": "Corrigir a fonte: linha, campo, valor e ação recomendada, em linguagem simples."},
        {"Arquivo": "Relatório de governança", "Para quê": "Saber de onde cada número veio, quais regras valeram e o que é só hipótese."},
        {"Arquivo": "Devolução de erros", "Para quê": "Enviar a quem gerou os dados, para corrigir na origem."},
        {"Arquivo": "Regras sugeridas (YAML)", "Para quê": "Hipóteses do perfilamento com evidência; só valem depois de confirmadas na configuração."},
        {"Arquivo": "Modelo", "Para quê": "Conferir fato/dimensões; no Power BI, use os arquivos Parquet da pasta modelo."},
        {"Arquivo": "Dados e qualidade (Silver)", "Para quê": "Conferência técnica das tabelas tratadas."},
    ])
    linha = lv.tabela(ws, linha + 1, pacote)
    lv.faixa(ws, linha, "LIMITES DESTA ANÁLISE", 10)
    limites = [
        "Os números valem para o período e a cobertura declarados na Visão Executiva.",
        "Hipótese não é causa: valide com a área antes de investir ou mudar processo.",
        "Previsão só aparece quando há alvo declarado e validação fora da amostra (aba Inteligência Preditiva).",
    ]
    for i, texto in enumerate(limites, start=linha + 1):
        ws.merge_range(i, 0, i, 9, f"• {texto}", lv.nota)
        ws.set_row(i, 30)


def _gerar_insights_negocio(c):
    """Gera evidencias por metrica e dimensao, sem inferir causalidade."""
    saida = []
    projeto = c["projeto"]
    for nome, (df, formatos) in c["relatorios"].items():
        if df.empty:
            continue
        regra = projeto.get("relatorios", {}).get(nome, {})
        tipo = _tipo_analise_negocio(nome, regra)
        titulo = regra.get("titulo") or _legivel(nome)
        grupos = [str(x).rsplit(".", 1)[-1] for x in cfg._lista(regra.get("agrupar_por"))]
        medidas = [medida for medida in formatos if medida in df]
        if not medidas:
            principal = _medida_principal(regra, df)
            medidas = [principal] if principal in df else []
        for medida in medidas:
            valores = pd.to_numeric(df[medida], errors="coerce")
            validos = valores.dropna()
            if not len(validos):
                continue
            formato = formatos.get(medida, "decimal")
            if tipo == "indicadores" and len(df) == 1:
                saida.append(f"{titulo} - {_legivel(medida)}: {_valor(validos.iloc[0], formato)}.")
            elif tipo == "tendencias" and grupos and grupos[0] in df:
                # Nao agregamos medias de subgrupos sem denominadores para pondera-las.
                if len(grupos) > 1 and not _soma(regra, medida):
                    continue
                serie = df.groupby(grupos[0], dropna=False)[medida].sum(min_count=1).dropna()
                if len(serie) >= 2:
                    ordem = pd.to_datetime(serie.index, errors="coerce")
                    if ordem.notna().all():
                        serie = serie.iloc[ordem.argsort()]
                    else:
                        numericos = pd.to_numeric(pd.Index(serie.index), errors="coerce")
                        serie = serie.iloc[numericos.argsort()] if numericos.notna().all() else serie.sort_index()
                    incompleto = _periodo_incompleto(c, regra, grupos[0], serie.index[-1])
                    if incompleto is not None and str(serie.index[-1]) == incompleto:
                        serie = serie.iloc[:-1]
                    serie.index = serie.index.map(str)
                if len(serie) >= 2:
                    anterior, atual = float(serie.iloc[-2]), float(serie.iloc[-1])
                    variacao = (atual - anterior) / abs(anterior) if anterior else None
                    leitura = f"{variacao:+.1%}".replace(".", ",") if variacao is not None else "sem base anterior diferente de zero"
                    saida.append(f"{titulo} - {_legivel(medida)}: {_legivel(grupos[0]).lower()} mais recente ({serie.index[-1]}) "
                                 f"registrou {_valor(atual, formato)}; varia\u00e7\u00e3o sobre {serie.index[-2]}: {leitura}.")
                elif len(serie) == 1:
                    saida.append(f"{titulo} - {_legivel(medida)}: h\u00e1 resultado para {_legivel(grupos[0]).lower()} {serie.index[0]} "
                                 f"({_valor(serie.iloc[0], formato)}), mas falta outro per\u00edodo para avaliar tend\u00eancia.")
            elif grupos:
                pos_max, pos_min = validos.idxmax(), validos.idxmin()
                maior, menor = df.loc[pos_max], df.loc[pos_min]
                rotulo_maior = " | ".join(f"{_legivel(col)}: {rotulo_valor(maior[col])}" for col in grupos if col in df)
                saida.append(f"{titulo} - {_legivel(medida)}: maior valor em {rotulo_maior}, "
                             f"{_valor(maior[medida], formato)}.")
                if len(validos) > 1 and pos_max != pos_min:
                    rotulo_menor = " | ".join(f"{_legivel(col)}: {rotulo_valor(menor[col])}" for col in grupos if col in df)
                    diferenca = float(maior[medida]) - float(menor[medida])
                    saida.append(f"{titulo} - {_legivel(medida)}: menor valor em {rotulo_menor}, "
                                 f"{_valor(menor[medida], formato)}; diferenca entre extremos: {_valor(diferenca, formato)}.")
                total = float(validos.sum())
                if _soma(regra, medida) and total > 0 and float(maior[medida]) >= 0:
                    share = float(maior[medida]) / total
                    saida.append(f"{titulo} - {_legivel(medida)}: o maior grupo representa {share:.1%} "
                                 "do total dos grupos exibidos.".replace(".", ","))
    return saida

def _periodo_incompleto(c, regra, coluna_periodo, periodo_final):
    """Identifica mês/ano parcial usando a data máxima da base completa, não uma amostra SQL."""
    nome_fato = regra.get("fato")
    data_fim = (c.get("_periodos_fim") or {}).get(nome_fato)
    if data_fim is None:
        fato = (c.get("fatos") or {}).get(nome_fato)
        cfg_fato = c.get("projeto", {}).get("modelo", {}).get("fatos", {}).get(nome_fato, {}) or {}
        coluna_data = regra.get("coluna_data") or cfg_fato.get("data")
        if fato is not None and coluna_data in fato:
            datas = pd.to_datetime(fato[coluna_data], errors="coerce").dropna()
            data_fim = datas.max() if len(datas) else None
    if data_fim is None or pd.isna(data_fim):
        return None
    data_fim = pd.Timestamp(data_fim)
    periodo_txt = str(periodo_final)
    nome_coluna = str(coluna_periodo).lower()
    if "ano_mes" in nome_coluna or "ano-mes" in nome_coluna or "ano mes" in nome_coluna:
        incompleto = data_fim.day < data_fim.days_in_month
        return data_fim.strftime("%Y-%m") if incompleto and periodo_txt == data_fim.strftime("%Y-%m") else None
    if nome_coluna == "ano" or nome_coluna.startswith("ano_") or nome_coluna in {"year", "calendar_year"}:
        ano = str(data_fim.year)
        return ano if periodo_txt == ano and (data_fim.month < 12 or data_fim.day < 31) else None
    return None



def _sem_previsao_declarada(lv, c):
    ws = lv.aba(ABA_ML, "INTELIGÊNCIA PREDITIVA",
                "Previsões aparecem somente quando existe um resultado futuro definido, dados históricos adequados e validação fora da amostra.",
                10, [24] + [14] * 9)
    lv.banner(ws, 3, "PREVISÃO NÃO AVALIADA", AZUL_CLARO, 10)
    ws.merge_range(5, 0, 5, 9,
                   "Este projeto não declarou um resultado de negócio específico para prever. Nenhuma previsão foi inventada.",
                   lv.fmt("texto", bold=True, font_size=12, font_color=NAVY, bg_color="#F3F5F8", indent=1, valign="vcenter"))
    ws.set_row(5, 44)
    lv.faixa(ws, 7, "O QUE É NECESSÁRIO PARA UMA ANÁLISE PREDITIVA", 10)
    requisitos = [
        "Definir com a área de negócio o resultado que se quer antecipar e quando ele precisa ser conhecido.",
        "Confirmar que há histórico suficiente, datas confiáveis e exemplos representativos desse resultado.",
        "Declarar o alvo no contrato do projeto; separar treino e teste no tempo quando o objetivo for prever períodos futuros.",
        "Comparar o modelo com uma referência simples e mostrar erro, limites e variáveis associadas, sem tratar associação como causa.",
    ]
    for i, texto in enumerate(requisitos, start=8):
        ws.merge_range(i, 0, i, 9, f"{i - 7}. {texto}", lv.fmt("texto", bg_color=AZUL_CLARO if i % 2 == 0 else "#F3F5F8", indent=1))
        ws.set_row(i, 34)


def _nota_ml(lv, ws, linha, texto, colunas=10, altura=36, fundo="#F3F5F8"):
    ws.merge_range(linha, 0, linha, colunas - 1, texto,
                   lv.fmt("texto", bg_color=fundo, font_size=11, indent=1, valign="vcenter"))
    ws.set_row(linha, altura)
    return linha + 1


def _resumo_ml_leigo(texto):
    """Resumo executivo do ML sem jargão e com números em português."""
    if not texto:
        return texto
    texto = (texto
             .replace("bateu o baseline no backtest",
                      "errou menos que a conta simples no teste com o passado")
             .replace("Nenhum modelo bateu o baseline no backtest",
                      "Nenhum modelo passou no critério de aprovação contra "
                      "a conta simples no teste com o passado")
             .replace("faixa 80%:", "faixa provável:")
             .replace("tendência + sazonalidade + lags",
                      "tendência, sazonalidade e meses anteriores"))
    # 1,564,940 -> 1.564.940 (só grupos de milhar bem formados)
    return re.sub(r"\d{1,3}(?:,\d{3})+",
                  lambda m: m.group(0).replace(",", "."), texto)


def _ml_apresentacao_contexto(c):
    """Moeda e rótulo leigo do alvo da série, para frases e formatos."""
    from motor_lake import ml_apresentacao as ap
    cfg_serie = ((c.get("projeto") or {}).get("ml") or {}).get("serie") or {}
    coluna = cfg_serie.get("valor") or ""
    moeda = bool(coluna and _moeda(coluna, c.get("projeto") or {}))
    rotulo = _legivel(coluna).lower() if coluna else "o valor"
    periodo = {"MS": "mês", "ME": "mês", "W": "semana", "D": "dia",
               "QS": "trimestre", "YS": "ano"}.get(
                   str(cfg_serie.get("frequencia", "MS")).upper(), "período")
    return ap, moeda, rotulo, periodo


def _capitulos_ml(lv, ws, linha, c, titulo_secao=None):
    """Parte descritiva do ML: texto corrido curto por tarefa."""
    r = c.get("_ml")
    if not isinstance(r, dict) or not any(
            r.get(k) for k in ("serie", "classificacao", "segmentacao",
                               "anomalias", "texto", "monitoramento")):
        return linha
    ap, moeda, rotulo, periodo = _ml_apresentacao_contexto(c)
    capitulos = ap.narrativa_ml(r, moeda=moeda, rotulo_valor=rotulo, periodo=periodo)
    if not capitulos:
        return linha
    if titulo_secao:
        lv.faixa(ws, linha, titulo_secao, 10)
        linha += 1
    for capitulo in capitulos:
        fmt = lv.fmt("texto", bold=True, font_size=12, bg_color=TEAL_ESCURO,
                     font_color=BRANCO, indent=1, valign="vcenter")
        lv.faixa(ws, linha, capitulo["titulo"].upper(), 10, fmt, 26)
        linha += 1
        for paragrafo in capitulo["paragrafos"]:
            linha = _paragrafo(lv, ws, linha, paragrafo)
        linha = _paragrafo(lv, ws, linha,
                           f"O que isso significa: {capitulo['significa']}",
                           fundo="#EDF2FA", negrito=True)
        if capitulo.get("ressalva"):
            linha = _paragrafo(lv, ws, linha, f"Ressalva: {capitulo['ressalva']}",
                               fundo=AMARELO_CLARO, italico=True, tamanho=10)
        linha += 1
    return linha


def _grafico_atual_x_previsao(lv, ws, linha, serie, moeda, rotulo):
    """Atual (aconteceu) ao lado do preditivo, com o corte impossível de perder.

    Linha contínua azul = o que já aconteceu; linha tracejada laranja = a
    previsão; sombra laranja clara = faixa provável (80%). Faixa de células
    acima do gráfico marca onde termina o real e onde começa a previsão.
    """
    from motor_lake import ml_apresentacao as ap
    hist = serie["historico"].tail(18)
    previsoes = serie["previsoes"]
    n_hist, n_prev = len(hist), len(previsoes)
    # mês sem movimento (pd.NA) é buraco no gráfico, não erro nem zero;
    # cartão/âncora usam o último período COM valor (C-04)
    ultimo_data, ultimo_valor, pos_ultimo = ap.ultimo_real(hist)
    if ultimo_valor is None:
        return _paragrafo(lv, ws, linha,
                          "Sem período com valor no histórico recente: "
                          "gráfico atual × previsão não desenhado.",
                          fundo=AMARELO_CLARO, tamanho=10)
    prox = previsoes[0]

    lv.faixa(ws, linha,
             f"O QUE ACONTECEU E O QUE VEM A SEGUIR? — {rotulo.upper()} "
             "(ATUAL AO LADO DO PREDITIVO)", 10)
    linha += 1
    # cartões com os valores-chave, antes do gráfico
    cartoes = [
        (0, 2, f"ÚLTIMO QUE ACONTECEU ({ap.fmt_periodo(ultimo_data)})",
         ap.fmt_valor(ultimo_valor, moeda), AZUL_CLARO, NAVY),
        (3, 5, f"PRÓXIMA PREVISÃO ({ap.fmt_periodo(prox['data'])})",
         ap.fmt_valor(prox["previsao"], moeda), "#FCE4D6", "#7B2D0E"),
        (6, 9, "FAIXA PROVÁVEL DA PRÓXIMA PREVISÃO (80%)",
         f"{ap.fmt_valor(prox['min80'], moeda)} a {ap.fmt_valor(prox['max80'], moeda)}",
         "#FFF4E5", "#7B2D0E"),
    ]
    for c0, c1, titulo, valor, fundo, cor in cartoes:
        ws.merge_range(linha, c0, linha, c1, titulo,
                       lv.fmt("texto", bold=True, font_size=9, bg_color=fundo,
                              font_color=cor, align="center", valign="vcenter"))
        ws.merge_range(linha + 1, c0, linha + 1, c1, valor,
                       lv.fmt("texto", bold=True, font_size=15, bg_color=fundo,
                              font_color=cor, align="center", valign="vcenter"))
    ws.set_row(linha, 20)
    ws.set_row(linha + 1, 30)
    linha += 2
    linha = _paragrafo(lv, ws, linha,
                       "Como ler: a linha azul contínua é o que já aconteceu; a "
                       "linha laranja tracejada é a previsão; a sombra laranja "
                       "clara é a faixa provável — o real tende a cair dentro dela.",
                       fundo="#EDF2FA", tamanho=10)
    # faixa do corte, proporcional ao nº de períodos de cada lado
    corte_col = max(1, min(8, round(10 * n_hist / (n_hist + n_prev))))
    ws.merge_range(linha, 0, linha, corte_col - 1,
                   "ACONTECEU (resultado real)", lv.fmt(
                       "texto", bold=True, font_size=10, bg_color=AZUL_CLARO,
                       font_color=NAVY, align="center", valign="vcenter"))
    ws.merge_range(linha, corte_col, linha, 9,
                   "PREVISÃO (ainda não aconteceu)", lv.fmt(
                       "texto", bold=True, font_size=10, bg_color="#FCE4D6",
                       font_color="#7B2D0E", align="center", valign="vcenter"))
    ws.set_row(linha, 22)
    linha += 1

    rotulos = [d.strftime("%m/%y") for d in hist.index] + \
              [p["data"].strftime("%m/%y") for p in previsoes]
    rotulos[pos_ultimo] += "\núltimo real"
    rotulos[n_hist] += "\nprevisão começa"
    aconteceu = [ap.float_ou_none(v) for v in hist.values] + [None] * n_prev
    previsto = [None] * pos_ultimo + [ultimo_valor] + \
               [None] * (n_hist - pos_ultimo - 1) + \
               [float(p["previsao"]) for p in previsoes]
    # banda empilhada: piso invisível + largura (máx-mín) sombreada
    faixa_piso = [0.0] * pos_ultimo + [ultimo_valor] + \
                 [0.0] * (n_hist - pos_ultimo - 1) + \
                 [float(p["min80"]) for p in previsoes]
    faixa_largura = [0.0] * n_hist + \
                    [float(p["max80"]) - float(p["min80"]) for p in previsoes]

    col_cat = 40 + 10 * lv._charts_negocio
    lv._charts_negocio += 1
    ws.set_column(col_cat, col_cat + 4, None, None, {"hidden": True})
    for j, nome in enumerate(["Período", "Faixa provável (piso)",
                              "Faixa provável", "Aconteceu", "Previsão"]):
        ws.write(linha, col_cat + j, nome)
    for i, rotulo_cat in enumerate(rotulos):
        ws.write(linha + 1 + i, col_cat, rotulo_cat)
        for j, valores in enumerate((faixa_piso, faixa_largura, aconteceu, previsto), start=1):
            if valores[i] is not None:
                ws.write_number(linha + 1 + i, col_cat + j, valores[i])
    nome_aba = ws.get_name()
    cats = [nome_aba, linha + 1, col_cat, linha + len(rotulos), col_cat]

    def valores_col(j):
        return [nome_aba, linha + 1, col_cat + j, linha + len(rotulos), col_cat + j]

    area = lv.wb.add_chart({"type": "area", "subtype": "stacked"})
    area.show_hidden_data()
    area.show_blanks_as = "gap"
    # rótulo visível no gráfico de ML: piso da faixa em cada previsão
    # (número sem rótulo obriga o leitor a adivinhar; a trava reprova)
    area.add_series({"name": "Faixa provável (piso)", "categories": cats,
                     "values": valores_col(1),
                     "fill": {"none": True}, "line": {"none": True},
                     "data_labels": {
                         "value": True, "position": "center",
                         "font": {"name": FONTE_GRAFICO, "size": 8,
                                  "color": CINZA_TEXTO},
                         "custom": [
                             {"value": _fmt_rotulo(faixa_piso[i])}
                             if i >= n_hist else {"delete": True}
                             for i in range(len(rotulos))]}})
    area.add_series({"name": "Faixa provável", "categories": cats,
                     "values": valores_col(2),
                     "fill": {"color": "#F4B183", "transparency": 15},
                     "line": {"none": True}})
    linhas = lv.wb.add_chart({"type": "line"})
    linhas.show_hidden_data()
    linhas.show_blanks_as = "gap"
    linhas.add_series({
        "name": "Aconteceu", "categories": cats, "values": valores_col(3),
        "line": {"color": NAVY, "width": 3},
        "marker": {"type": "circle", "size": 5,
                   "fill": {"color": NAVY}, "border": {"color": BRANCO}}})
    linhas.add_series({
        "name": "Previsão", "categories": cats, "values": valores_col(4),
        "line": {"color": "#B85518", "width": 3, "dash_type": "dash"},
        "marker": {"type": "diamond", "size": 6,
                   "fill": {"color": "#B85518"}, "border": {"color": BRANCO}},
        "data_labels": {
            "value": True, "position": "above",
            "font": {"name": FONTE_GRAFICO, "size": 9, "bold": True,
                      "color": "#7B2D0E"},
            "custom": [
                {"value": _fmt_rotulo(previsto[i])}
                if i >= pos_ultimo and previsto[i] is not None
                else {"delete": True}
                for i in range(len(rotulos))]}})
    area.combine(linhas)
    area.set_title({"name": f"{rotulo.capitalize()}: aconteceu (azul) x previsão "
                            "(laranja tracejado) com faixa provável",
                    "name_font": {"size": 12, "bold": True, "color": NAVY}})
    area.set_legend({"position": "bottom", "delete_series": [0],
                     "font": {"name": FONTE_GRAFICO, "size": 10, "color": CINZA_TEXTO}})
    area.set_chartarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    area.set_plotarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    area.set_x_axis({**_eixo_categorias(len(rotulos), rotacionar=True),
                     "line": {"color": BORDA}, "major_tick_mark": "none"})
    area.set_y_axis({"num_font": {"name": FONTE_GRAFICO, "size": 9,
                                  "color": CINZA_TEXTO},
                     "num_format": FORMATO_EXCEL.get(
                         "moeda0" if moeda else "decimal", "[$-416]#,##0"),
                     "major_gridlines": {"visible": True,
                                         "line": {"color": "#E5E7EB"}},
                     "line": {"none": True}})
    area.set_size({"width": 1180, "height": 360})
    ws.insert_chart(linha, 0, area, {"x_offset": 4, "y_offset": 5})
    linha += max(16, 360 // 20) + 1
    linha = _paragrafo(lv, ws, linha,
                       "O que este gráfico está dizendo: "
                       + ap.leitura_grafico_serie(serie, moeda=moeda),
                       fundo=VERDE_CLARO, tamanho=10)
    return linha


def _inteligencia_preditiva_ml(lv, c):
    """Aba 12 humanizada: atual ao lado do preditivo primeiro, detalhe depois."""
    from motor_lake import ml_apresentacao as ap
    r = c["_ml"]
    _, moeda, rotulo, periodo = _ml_apresentacao_contexto(c)
    formato_valor = "moeda" if moeda else "decimal2"
    ws = lv.aba(ABA_ML, "INTELIGÊNCIA PREDITIVA — O QUE ACONTECEU E O QUE VEM A SEGUIR",
                "Resultado atual ao lado do preditivo, em linguagem simples. "
                "Modelo só é publicado se provar, no teste com o passado, que "
                "erra menos que o chute simples.",
                10, [34, 16, 16, 16, 16, 16, 16, 16, 18, 18])
    ws.freeze_panes(3, 0)
    linha = 3
    if r.get("resumo_executivo"):
        lv.banner(ws, linha, _resumo_ml_leigo(r["resumo_executivo"]),
                  VERDE_CLARO, 10)
        ws.set_row(linha, 40)
        linha += 2
    for erro in r.get("erros") or []:
        linha = _nota_ml(lv, ws, linha, f"⚠️ {erro}", fundo=AMARELO_CLARO)

    serie = r.get("serie")
    if serie:
        bt = serie["backtest"]
        linha = _grafico_atual_x_previsao(lv, ws, linha, serie, moeda, rotulo)
        lv.faixa(ws, linha, "ATUAL AO LADO DO PREDITIVO — OS NÚMEROS, PERÍODO A PERÍODO", 10)
        linha += 1
        linha = _paragrafo(lv, ws, linha,
                           "Leia de cima para baixo: primeiro o que já aconteceu, "
                           "depois a previsão. A diferença compara cada período "
                           "com o anterior — na primeira previsão, com o último "
                           "resultado real.", tamanho=10, italico=True)
        tabela = ap.tabela_atual_x_previsao(serie)
        destaques = {}
        for i, situacao in enumerate(tabela["Situação"]):
            fundo = AZUL_CLARO if situacao == "Aconteceu" else "#FCE4D6"
            for nome in tabela.columns:
                destaques[(i, nome)] = {"bg_color": fundo,
                                        "bold": nome in ("Situação", "Aconteceu (real)",
                                                         "Previsão")}
        linha = lv.tabela(
            ws, linha, tabela,
            {nome: formato_valor for nome in tabela.columns
             if nome not in ("Período", "Situação")},
            destaques=destaques)
        # teste com o passado: aconteceu x previu, lado a lado
        escolhido = bt["resultados"][bt["escolhido"]]
        chute = bt["resultados"][bt["melhor_baseline"]]
        lv.faixa(ws, linha,
                 "O MODELO ACERTA? — TESTE COM O PASSADO: ACONTECEU × O QUE ELE PREVIU", 10)
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            f"Ensaio honesto em {bt['janelas']} janelas: em cada uma, o modelo só "
            f"conhecia o passado e previu o período seguinte. Ele errou em média "
            f"{ap.fmt_valor(escolhido['mae'], moeda)} por período; o chute simples "
            f"errou {ap.fmt_valor(chute['mae'], moeda)}. " +
            (f"Modelo aprovado: {bt['escolhido']}."
             if bt["aprovado"] else
             "NENHUM modelo passou no critério de aprovação contra o chute "
             "simples (errar pelo menos 5% menos e vencer na maioria das "
             "janelas da metade de aprovação): o publicado é a referência "
             "simples, rotulada — sem fingir precisão."),
            fundo="#EDF2FA", tamanho=10)
        linha = lv.tabela(
            ws, linha, ap.tabela_backtest_lado_a_lado(bt),
            {nome: formato_valor for nome in
             ("Aconteceu (real)", "O modelo previu", "O chute simples previu",
              "Diferença do modelo")})
        lv.faixa(ws, linha, "TODOS OS MODELOS TESTADOS — QUEM ERROU MENOS NO ENSAIO", 10)
        linha += 1
        linha = _paragrafo(lv, ws, linha,
                           "Menor erro médio é melhor. Compare sempre com o chute "
                           "simples: modelo que não ganha dele não é publicado. "
                           "Termo técnico entre parênteses, para quem quiser conferir.",
                           tamanho=10, italico=True)
        comp = pd.DataFrame([{
            "Modelo": nome.replace("Baseline: ", "Conta simples: "),
            "Erro médio por período": v["mae"],
            "Erro típico (% do valor)": v["mape"],
            "Tende a prever": ("acima do real" if v["vies"] > 0 else
                               "abaixo do real" if v["vies"] < 0 else "sem viés"),
            "Veredito": ("★ escolhido" if nome == bt["escolhido"] else
                         "chute simples (referência)" if v["tipo"] == "baseline"
                         else "não escolhido"),
            "Detalhe técnico": f"RMSE {v['rmse']:,.2f} · sMAPE {v['smape']:.1%} · "
                               f"viés {v['vies']:,.2f}".replace(".", ","),
        } for nome, v in sorted(bt["resultados"].items(), key=lambda kv: kv[1]["mae"])])
        linha = lv.tabela(ws, linha, comp,
                          {"Erro médio por período": formato_valor,
                           "Erro típico (% do valor)": "percentual"})
        linha = _paragrafo(
            lv, ws, linha,
            "Traduzindo o escolhido: ele "
            + ap.traducao_erro_medio(escolhido["mae"], chute["mae"],
                                     ap.unidade_do_rotulo(rotulo, moeda, periodo), moeda)
            + "; " + ap.traducao_erro_percentual(escolhido["mape"], escolhido.get("fracao_zeros", 0), escolhido.get("smape")) + "; "
            + ap.traducao_rmse(escolhido["rmse"], escolhido["mae"], moeda) + ".",
            fundo=VERDE_CLARO, tamanho=10)
        faixa = bt["faixa"]
        cob = (f" No ensaio, a faixa de 80% conteve {faixa['cobertura80']:.0%} dos "
               f"valores reais e a de 95%, {faixa['cobertura95']:.0%}."
               if faixa.get("cobertura80") is not None else "")
        linha = _paragrafo(
            lv, ws, linha,
            f"A faixa provável vem do erro medido no ensaio "
            f"(±{faixa['q80']:.1%} para 80%, ±{faixa['q95']:.1%} para 95%).{cob} "
            "Leia assim: o valor real tende a cair dentro da faixa; fora dela, "
            "algo mudou e o modelo precisa ser revalidado.",
            fundo="#F3F5F8", tamanho=10)

    # parte descritiva: a história em texto, antes do panorama técnico
    linha = _capitulos_ml(lv, ws, linha, c,
                          "PARTE DESCRITIVA — A HISTÓRIA EM TEXTO, SEM JARGÃO")

    panorama = r.get("panorama")
    if panorama is not None and len(panorama):
        lv.faixa(ws, linha, "PANORAMA DOS MODELOS — TODOS OS TESTES, NUM LUGAR SÓ", 10)
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            f"Registro completo e acumulativo em {r.get('registro_caminho')} "
            f"({r.get('registro_total')} registro(s) no histórico; uma linha JSON "
            "por experimento, nunca sobrescreve o passado). Abaixo, a última "
            "situação de cada modelo testado neste projeto.", tamanho=10)
        pan = panorama.copy()
        if "Tarefa" in pan:
            pan["Tarefa"] = pan["Tarefa"].map(
                lambda t: ap.TAREFAS_LEIGAS.get(
                    t, "Classificação (quem tende a…)"
                    if str(t).startswith("classificacao") else t))
        if "Modelo" in pan:
            pan["Modelo"] = pan["Modelo"].astype(str).str.replace(
                "Baseline: ", "Conta simples: ", regex=False)
        if "Motivo da decisão" in pan:
            pan["Motivo da decisão"] = (pan["Motivo da decisão"].astype(str)
                .str.replace("não foi o melhor no backtest ou não bateu o baseline",
                             "não foi o modelo escolhido no teste com o "
                             "passado (só um modelo é publicado por tarefa)",
                             regex=False)
                .str.replace("bateu o baseline com margem e na maioria das janelas",
                             "errou menos que a conta simples, com margem e na maioria dos testes",
                             regex=False)
                .str.replace("superou o baseline em AUC e F1 fora da amostra",
                             "separou melhor que o chute no teste fora da amostra",
                             regex=False)
                .str.replace("não superou o baseline com margem",
                             "não separou melhor que o chute com margem",
                             regex=False))
        pan = pan.rename(columns={"Baseline (MAE)": "Erro do chute simples",
                                  "Erro no backtest": "Erro no teste com o passado"})
        if "Erro no teste com o passado" in pan:
            def _auc_leigo(valor):
                m = re.match(r"AUC ([0-9]+[.,][0-9]+)$", str(valor).strip())
                if not m:
                    return valor
                auc = float(m.group(1).replace(",", "."))
                return (f"separa em cerca de {int(round(auc, 3) * 100 + 0.5)} "
                        f"de 100 pares (AUC {m.group(1).replace('.', ',')}; "
                        "chute = 50)")
            pan["Erro no teste com o passado"] = \
                pan["Erro no teste com o passado"].map(_auc_leigo)
        for coluna in ("Erro no teste com o passado", "Erro do chute simples"):
            if coluna in pan:
                pan[coluna] = pan[coluna].astype(str).str.replace(
                    "MAE ", "erro médio ", regex=False)
        linha = lv.tabela(ws, linha, pan, {"Execuções registradas": "inteiro"})

    clf = r.get("classificacao")
    if clf:
        m = clf["resultados"][clf["melhor_modelo"]]
        lv.faixa(ws, linha,
                 f"QUEM TENDE A SER \"{str(clf['classe_positiva']).upper()}\"? "
                 f"({clf['alvo']})", 10)
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            f"O que este gráfico está dizendo: quando o modelo promete uma "
            f"probabilidade, ela acontece perto do prometido? Pontos sobre a "
            f"diagonal = promessa cumprida. No teste fora da amostra, "
            + ap.traducao_auc(m["auc"], clf["classe_positiva"],
                              "não " + str(clf["classe_positiva"])) + "; "
            + ap.traducao_precisao_revocacao(m["precisao"], m["revocacao"],
                                             clf["classe_positiva"]) + ".",
            fundo="#EDF2FA", tamanho=10)
        if clf.get("calibracao"):
            cal = pd.DataFrame(clf["calibracao"])
            linha = _grafico_aux(
                lv, ws, linha, 0,
                "Prometido x aconteceu: a probabilidade é confiável?",
                [str(f) for f in cal["faixa"]],
                [("O modelo prometeu", [float(v) for v in cal["prometido"]]),
                 ("Aconteceu de verdade", [float(v) for v in cal["real"]])],
                "line", "percentual", largura=980, altura=320)
            linha += 1
            cal_tab = cal.rename(columns={
                "faixa": "Faixa de probabilidade",
                "prometido": "O modelo prometeu (média)",
                "real": "Aconteceu de verdade", "n": "Casos"})
            linha = lv.tabela(ws, linha, cal_tab,
                              {"O modelo prometeu (média)": "percentual",
                               "Aconteceu de verdade": "percentual",
                               "Casos": "inteiro"})
            linha = _paragrafo(
                lv, ws, linha,
                "Traduzindo a calibração: "
                + ap.traducao_calibracao(clf["calibracao"]) + ".",
                fundo=VERDE_CLARO, tamanho=10)
        linha = _paragrafo(
            lv, ws, linha,
            f"Validação: {clf['como_testou']}. " +
            (f"Modelo aprovado: {clf['melhor_modelo']}. "
             if clf["aprovado"] else
             "Nenhum modelo superou o chute simples com margem: não publicar "
             "como classificador confiável. ") +
            f"Limiar sugerido pelo custo declarado: acima de "
            f"{clf['limiar_sugerido']:.0%} de probabilidade, tratar como "
            f"\"{clf['classe_positiva']}\" e revisar primeiro.",
            fundo="#F3F5F8", tamanho=10)
        comp = pd.DataFrame([{
            "Modelo": nome.replace("Baseline: ", "Conta simples: "),
            "Separa quem é de quem não é (AUC)": v["auc"],
            "Quando aponta, acerta": v["precisao"],
            "Dos casos reais, encontra": v["revocacao"],
            "Equilíbrio acerto × cobertura (F1)": v["f1"],
            "Detalhe técnico": f"Brier {v['brier']:.3f} · matriz VP/FP/FN/VN "
                               f"{v['matriz']['vp']}/{v['matriz']['fp']}/"
                               f"{v['matriz']['fn']}/{v['matriz']['vn']}",
        } for nome, v in clf["resultados"].items()])
        linha = lv.tabela(ws, linha, comp,
                          {"Separa quem é de quem não é (AUC)": "decimal2",
                           "Quando aponta, acerta": "percentual",
                           "Dos casos reais, encontra": "percentual",
                           "Equilíbrio acerto × cobertura (F1)": "decimal2"})

    seg = r.get("segmentacao")
    if seg:
        lv.faixa(ws, linha, "QUAIS SÃO OS GRUPOS DE CLIENTES?", 10)
        linha += 1
        resumo = seg["resumo"].copy()
        resumo["grupo"] = [f"Grupo {int(g) + 1}" for g in resumo["grupo"]]
        linha = _paragrafo(
            lv, ws, linha,
            f"O que este gráfico está dizendo: quantos clientes há em cada grupo "
            f"e quanto cada grupo vale. São {seg['grupos']} grupos por recência, "
            f"frequência e valor. Traduzindo a qualidade dos grupos: "
            + ap.traducao_silhueta(seg["silhueta"], seg["estabilidade_ari"]) + ".",
            fundo="#EDF2FA", tamanho=10)
        linha = _grafico_aux(
            lv, ws, linha, 0, "Quantos clientes há em cada grupo?",
            resumo["grupo"].tolist(),
            [("Clientes", [float(v) for v in resumo["clientes"]])],
            "column", "inteiro", largura=760, altura=300)
        linha += 1
        resumo = resumo.rename(columns={
            "grupo": "Grupo", "clientes": "Clientes",
            "recencia_media": "Comprou há (dias, média)",
            "frequencia_media": "Compras por cliente (média)",
            "monetario_medio": "Valor médio por cliente",
            "monetario_total": "Valor total do grupo",
            "participacao": "Participação no valor"})
        linha = lv.tabela(ws, linha, resumo,
                          {"Clientes": "inteiro",
                           "Participação no valor": "percentual",
                           "Valor médio por cliente": "decimal2",
                           "Valor total do grupo": "decimal2",
                           "Comprou há (dias, média)": "decimal",
                           "Compras por cliente (média)": "decimal2"})

    anom = r.get("anomalias")
    if anom:
        lv.faixa(ws, linha, "ALGUM PERÍODO FUGIU DO ESPERADO?", 10)
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            f"O que isto está dizendo: {len(anom['itens'])} de {anom['avaliados']} "
            f"períodos ficaram fora do padrão da época (taxa de alerta "
            f"{anom['taxa_alerta']:.1%}). Eventos declarados "
            f"({anom['eventos_ignorados']}) não contam como anomalia: Black "
            "Friday alta é evento, não erro.",
            fundo="#EDF2FA", tamanho=10)
        if anom["itens"]:
            tab = pd.DataFrame([{
                "Período": ap.fmt_periodo(i["data"]),
                "Aconteceu": i["valor"],
                "Esperado pelo padrão da época": i["esperado"],
                "Diferença": i["valor"] - i["esperado"],
                "Leitura": i["leitura"]} for i in anom["itens"]])
            linha = lv.tabela(ws, linha, tab,
                              {"Aconteceu": formato_valor,
                               "Esperado pelo padrão da época": formato_valor,
                               "Diferença": formato_valor})

    texto = r.get("texto")
    if texto:
        lv.faixa(ws, linha, "O QUE OS TEXTOS DIZEM? (TEMAS E SENTIMENTO)", 10)
        linha += 1
        sent = texto.get("sentimento") or {}
        if sent:
            linha = _paragrafo(
                lv, ws, linha,
                "O que este gráfico está dizendo: como os textos se dividem entre "
                "positivo, neutro e negativo, pela leitura de um dicionário de "
                "palavras declarado e auditável (sem caixa-preta).",
                fundo="#EDF2FA", tamanho=10)
            linha = _grafico_aux(
                lv, ws, linha, 0, "Como os textos se dividem por sentimento?",
                [str(k).capitalize() for k in sent],
                [("Textos", [float(v) for v in sent.values()])],
                "column", "inteiro", largura=760, altura=300)
            linha += 1
        temas = ", ".join(f"{k}: {v}" for k, v in texto["temas"].items()) \
            or "nenhum tema declarado"
        extra = (" Na amostra com resposta conhecida, a classificação "
                 + ap.traducao_acuracia_texto(texto["acuracia_rotulada"],
                                             texto["n_rotulados"]) + "."
                 if texto.get("acuracia_rotulada") is not None
                 else " Sem amostra rotulada declarada, a acurácia não foi medida — "
                      "não confie no percentual sem essa prova.")
        linha = _paragrafo(
            lv, ws, linha,
            f"{texto['n']} textos lidos. Temas mais citados: {temas}.{extra}",
            fundo="#F3F5F8", tamanho=10)

    mon = r.get("monitoramento")
    if mon:
        lv.faixa(ws, linha, "A PREVISÃO CONTINUA ACERTANDO? (PREVISTO × REALIZADO)", 10)
        linha += 1
        linha = _paragrafo(
            lv, ws, linha,
            f"Erro médio de {ap.fmt_valor(mon['mae'], casas=2)} por período no "
            f"acompanhamento. {mon['leitura']} (Detalhe técnico: viés "
            f"{mon['vies']:,.2f}, PSI {mon['psi']:.3f}.)".replace(".", ",", 2),
            fundo=AMARELO_CLARO if mon["retreinar"] else VERDE_CLARO, tamanho=10)

    if r.get("cartoes"):
        lv.faixa(ws, linha, "CARTÃO DE IDENTIDADE DO(S) MODELO(S) — PARA CONFERIR", 10)
        linha += 1
        for cartao in r["cartoes"]:
            tab = pd.DataFrame([{
                "Item": (k.replace("Erro no backtest", "Erro no teste com o passado")
                          .replace("Aprovado (bateu o baseline)",
                                   "Aprovado (errou menos que a conta simples)")),
                "Detalhe": (str(v).replace("MAE ", "erro médio ")
                            .replace("AUC ", "capacidade de separar (AUC) ")
                            .replace("backtest temporal", "teste com o passado")
                            .replace("lags", "meses anteriores"))}
                for k, v in cartao.items()])
            linha = lv.tabela(ws, linha, tab)
    linha = _paragrafo(lv, ws, linha, f"Deep learning: {r.get('deep_learning', '')}",
                       fundo="#F3F5F8", tamanho=10)
    linha = _paragrafo(
        lv, ws, linha,
        "Como ler esta aba: azul é o que aconteceu, laranja é previsão. Chute "
        "simples é a referência boba (média, último valor); modelo que não ganha "
        "dele não é publicado. Teste com o passado (backtest) é o ensaio com "
        "resposta conhecida. Faixa provável não é garantia: é o erro histórico "
        "medido. Associação não prova causa.",
        fundo="#EDF2FA", tamanho=10)



def _predicao_negocio(lv, c):
    if not c.get("_ml"):
        return _sem_previsao_declarada(lv, c)
    if isinstance(c["_ml"], dict) and ("cartoes" in c["_ml"] or "serie" in c["_ml"]):
        return _inteligencia_preditiva_ml(lv, c)
    resultado = c["_ml"]
    ws = lv.aba(ABA_ML, "INTELIGÊNCIA PREDITIVA",
                "O que os dados históricos permitem antecipar e com que margem de erro.", 10,
                [23, 15, 23, 15, 23, 15, 23, 15, 20, 20])
    ws.freeze_panes(3, 0)
    if resultado.get("erro"):
        lv.banner(ws, 3, "NÃO FOI POSSÍVEL VALIDAR UMA PREVISÃO", AMARELO_CLARO, 10)
        ws.merge_range(5, 0, 5, 9,
                       f"O resultado sobre {resultado.get('alvo') or 'o alvo definido'} não foi calculado: {resultado['erro']}",
                       lv.fmt("texto", bg_color="#F3F5F8", font_size=11, indent=1, valign="vcenter"))
        ws.set_row(5, 48)
        return
    situacao = resultado.get("situacao", "aviso")
    cor = VERDE if situacao == "ok" else AMBAR
    lv.banner(ws, 3, resultado.get("titulo", "Resultado da avaliação preditiva"), cor, 10)
    ws.merge_range(4, 0, 4, 9, resultado.get("frase", "A avaliação não gerou uma conclusão resumida."),
                   lv.fmt("texto", bold=True, font_size=12, font_color=NAVY, indent=1, valign="vcenter"))
    ws.set_row(4, 42)
    ws.merge_range(5, 0, 5, 9,
                   f"Resultado analisado: {resultado.get('alvo', 'não informado')} · "
                   f"{br_int(resultado.get('linhas', 0))} registros usados na avaliação.", lv.nota)
    indicadores = resultado.get("indicadores") or []
    linha = 7
    lv.faixa(ws, linha, "COMO LER O DESEMPENHO", 10)
    linha += 1
    for i, (nome, valor, tipo) in enumerate(indicadores[:4]):
        col = (i % 4) * 2
        linha_cartao = linha + (i // 4) * 2
        ws.merge_range(linha_cartao, col, linha_cartao, col + 1, nome,
                       lv.fmt("texto", bold=True, bg_color=AZUL_CLARO, font_color=NAVY, align="center"))
        fmt = lv.fmt("moeda" if tipo == "moeda" else ("percentual" if tipo == "percentual" else "decimal2"),
                     bold=True, font_size=16, font_color=NAVY, align="center")
        ws.merge_range(linha_cartao + 1, col, linha_cartao + 1, col + 1, "", fmt)
        ws.write_number(linha_cartao + 1, col, float(valor), fmt)
    linha += 4
    lv.faixa(ws, linha, "FATORES ASSOCIADOS AO RESULTADO", 10)
    fatores = pd.DataFrame(resultado.get("importancia") or [])
    if len(fatores):
        fatores = fatores.head(5).rename(columns={"Coluna": "Fator", "Peso": "Participação na explicação"})
        linha = lv.tabela(ws, linha + 1, fatores,
                          {"Participação na explicação": "percentual"},
                          {"Como pesa": "Associação observada no teste. Não demonstra causa nem efeito de uma ação."})
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 9,
                       "O modelo não identificou fatores consistentes para explicar o resultado.", lv.nota)
        linha += 3
    lv.faixa(ws, linha, "LIMITES E PRÓXIMOS PASSOS", 10)
    notas = [
        "A avaliação compara previsões com resultados que não foram usados para ajustar o modelo; o desempenho pode mudar em novos períodos.",
        "Os fatores mostram associação, não provam que uma mudança operacional causará a variação prevista.",
        *[str(x) for x in (resultado.get("melhorar") or [])[:4]],
    ]
    for i, nota in enumerate(notas, start=linha + 1):
        ws.merge_range(i, 0, i, 9, f"• {nota}", lv.nota)
        ws.set_row(i, 32)


def _insights(lv, c, capa, qualidade, anomalias, pares, ligacoes, negocio):
    ws = lv.aba("9. Insights", "INSIGHTS AUTOMÁTICOS", "As descobertas em frases, geradas pelas contas das outras abas. "
                "Os críticos primeiro.", 8, [110] + [10] * 7)
    br = lambda v: f"{v:,.0f}".replace(",", ".")
    pct = lambda v: f"{100 * v:.1f}%".replace(".", ",")
    qual = [(
        f"{'✅' if capa['pct'] < 0.10 else '⚠️'} {pct(capa['pct'])} das linhas foram descartadas "
        f"({br(capa['descartadas'])} de {br(capa['chegaram'])}); {br(capa['na_analise'])} entraram na análise."
    )]
    if len(anomalias):
        top = anomalias.iloc[0]
        qual.append(f"⚠️ O maior motivo de descarte é \"{top['Motivo']}\" ({br(top['Linhas'])} linhas, tabela {top['Tabela']}): "
                    f"{top['O que fazer'][0].lower()}{top['O que fazer'][1:]}")
    vazias = qualidade[qualidade["Preenchido"] < 0.5]
    for _, r in vazias.head(2).iterrows():
        qual.append(f"⚠️ A coluna {r['Coluna']} ({r['Tabela']}) está {pct(1 - r['Preenchido'])} vazia: serve pouco para análise.")
    unificadas = int(pd.to_numeric(qualidade["Grafias unificadas"], errors="coerce").fillna(0).sum())
    if unificadas:
        qual.append(f"💡 {br(unificadas)} grafias diferentes foram unificadas (ex.: 'sp ', 'SP', 'São Paulo' → uma só).")
    neg = []
    for nr, valor in negocio.items():
        if nr in ("resumo", "abc"):          # a Curva ABC é um trio (tabela, dimensão, medida): tem bloco próprio
            continue
        df, formatos = valor
        r = c["projeto"]["relatorios"][nr]
        por = [str(x).split(".")[-1] for x in cfg._lista(r.get("agrupar_por"))]
        medida = _medida_principal(r, df)
        if not medida or not por or por[0] not in df:
            continue
        titulo = r.get("titulo") or _legivel(nr)
        nome_medida = _legivel(medida) if _legivel(medida).isupper() else _legivel(medida).lower()   # NPS fica NPS
        if por[0] == "ano_mes":
            # tendência: o último mês contra o anterior (somando as outras quebras, se a medida soma)
            if not _soma(r, medida) and len(por) > 1:
                continue
            serie = df.groupby("ano_mes")[medida].sum() if _soma(r, medida) else df.set_index("ano_mes")[medida]
            serie = serie.sort_index().astype(float)
            # mês INCOMPLETO (a base termina no meio dele) não entra na comparação: compararia
            # 5 dias contra um mês inteiro e mostraria uma "queda" que não existe
            incompleto = _mes_incompleto(c, r)
            aviso = ""
            if incompleto and len(serie) and serie.index[-1] == incompleto:
                serie = serie.iloc[:-1]
                aviso = f"; {incompleto} ainda está incompleto e ficou fora da conta"
            if len(serie) >= 2 and serie.iloc[-2]:
                var = (serie.iloc[-1] - serie.iloc[-2]) / abs(serie.iloc[-2])
                neg.append(f"{'📈' if var >= 0 else '📉'} {_legivel(medida)}: {'alta' if var >= 0 else 'queda'} de "
                           f"{pct(abs(var))} no último mês completo ({serie.index[-1]} contra {serie.index[-2]}){aviso}.")
        elif len(por) == 1 and len(df) >= 2:
            serie = df.set_index(por[0])[medida].astype(float).sort_values(ascending=False)
            primeiro = serie.index[0]
            primeiro = "Não informado" if primeiro is None or (not isinstance(primeiro, str) and pd.isna(primeiro)) else primeiro
            if _soma(r, medida) and serie.sum():
                neg.append(f"💡 {titulo}: {primeiro} lidera em {nome_medida}, com {pct(serie.iloc[0] / serie.sum())} do total.")
            else:
                serie = serie.dropna()
                ultimo = serie.index[-1]
                ultimo = "Não informado" if ultimo is None or (not isinstance(ultimo, str) and pd.isna(ultimo)) else ultimo
                formato = formatos.get(medida, "decimal")
                zonas = c["projeto"].get("zonas")
                def com_zona(v, zonas=zonas, formato=formato, medida=medida):
                    texto = _valor(v, formato)
                    if zonas and zonas.get("medida") == medida and cfg.zona_de(v, zonas):
                        texto += f", {cfg.zona_de(v, zonas)}"
                    return texto
                neg.append(f"💡 {titulo}: maior {nome_medida} em {primeiro} ({com_zona(serie.iloc[0])}) "
                           f"e menor em {ultimo} ({com_zona(serie.iloc[-1])}).")
        if len(neg) >= 5:
            break
    if "abc" in negocio:
        df_abc, dimensao, medida = negocio["abc"]
        a = df_abc.iloc[0]
        neg.append(f"💡 Curva ABC: {pct(a['% dos itens'])} dos itens de {_legivel(dimensao).lower()} fazem "
                   f"{pct(a[f'% do {_legivel(medida).lower()}'])} do {_legivel(medida).lower()}.")
    for nt, a, b, v in pares[:1]:
        if abs(v) > 0.9:
            neg.append(f"⚠️ {_legivel(a)} e {_legivel(b)} ({nt}) andam quase iguais (correlação {f'{v:.2f}'.replace('.', ',')}): "
                       "uma provavelmente é conta da outra.")
    if c.get("_modelo_analitico") == "relacional":
        gold = c.get("_gold_info") or {}
        texto_modelagem = f"Gold relacional com {len(gold.get('tabelas') or {})} tabelas e {len(gold.get('relacionamentos') or [])} relacoes identificadas. O guia de modelagem esta na aba 7."
        mod = [texto_modelagem]
    else:
        mod = [f"✅ Star schema com {len(c['fatos'])} fato(s) e {len(c['dims'])} dimensão(ões), pronto para o Power BI."]
        ruins = [x for x in (ligacoes or []) if x[COL_NAO_INFORMADO]]
        if ruins:
            pior = max(ruins, key=lambda l: l["%"])
            sem_par = pior[COL_NAO_INFORMADO]
            mod.append(f"⚠️ {br(sem_par)} linhas de {pior['Fato']} sem par em {pior['Dimensão']} ({pct(pior['%'])}): "
                       "ficam como 'Não informado'.")
        else:
            mod.append("✅ Todas as linhas dos fatos acharam as suas dimensões.")
    validacoes = c["resultado"]["validacoes"]
    mod.append(f"✅ {sum(1 for _, _, ok in validacoes if ok)} de {len(validacoes)} validações aprovadas antes de publicar.")
    ml = c.get("_ml")
    if ml and not ml.get("erro"):
        mod.append(f"🤖 ML ({ml['alvo']}): {ml['titulo'][2:].strip()}. {ml['frase']}")
    elif ml:
        mod.append(f"🤖 O ML não rodou: {ml['erro']}.")
    linha = 3
    titulo_modelo = "MODELO RELACIONAL" if c.get("_modelo_analitico") == "relacional" else "MODELO (STAR SCHEMA)"
    for titulo, cor, frases in (("QUALIDADE DOS DADOS", "#E7F3FF", qual), ("NEGÓCIO", VERDE_CLARO, neg or
                                ["💡 Os relatórios do projeto estão na aba 8."]), (titulo_modelo, LILAS, mod)):
        lv.faixa(ws, linha, titulo, 8)
        linha += 1
        for f in frases:
            ws.merge_range(linha, 0, linha, 7, f, lv.fmt("texto", bg_color=cor, font_size=11))
            ws.set_row(linha, 30)
            linha += 1
        linha += 1


def _limpeza(lv, c, capa):
    projeto, res = c["projeto"], c["resultado"]
    ws = lv.aba("10. Limpeza", "LIMPEZA APLICADA (ANTES E DEPOIS)",
                f"{br_int(capa['chegaram'])} → {br_int(capa['na_analise'])} linhas · cada correção abaixo foi feita por "
                "uma regra do projetos.yaml (nada à mão).", 8, [5, 16, 18, 36, 34, 22, 22, 14])
    lv.banner(ws, 3, f"{'🟢' if capa['pct'] < 0.10 else ('⚠️' if capa['pct'] < 0.20 else '🔴')} "
              f"{100 * capa['pct']:.1f}% descartado".replace(".", ","), capa["cor"], 8)
    linhas = []
    dp = pd.DataFrame(c["de_paras"]) if c["de_paras"] else pd.DataFrame(columns=["tabela", "coluna", "como_chegou", "padronizado"])
    for (nt, col), g in dp.groupby(["tabela", "coluna"], sort=False):
        ex = g.iloc[0]
        linhas.append({"Tabela": nt, "Coluna": col, "O que estava errado": "A mesma informação escrita de jeitos diferentes",
                       "O que foi feito": "Padronizado pela grafia mais frequente", "Antes (exemplo)": f"'{ex['como_chegou']}'",
                       "Depois": f"'{ex['padronizado']}'", "Quanto": f"{len(g)} grafia(s) unificada(s)"})
    for nt, t in projeto["tabelas"].items():
        for col, cc in (t.get("colunas") or {}).items():
            cc = cc or {}
            if cc.get("mapa"):
                k, v = next(iter(cc["mapa"].items()))
                linhas.append({"Tabela": nt, "Coluna": col, "O que estava errado": "Código ou sigla que precisava de tradução",
                               "O que foi feito": "De-para das regras (mapa)", "Antes (exemplo)": f"'{k}'",
                               "Depois": f"'{v}'", "Quanto": f"{len(cc['mapa'])} valor(es) no de-para"})
        tipos = [cc2.get("tipo") for cc2 in (t.get("colunas") or {}).values() if cc2 and cc2.get("tipo") in ("numero", "inteiro", "data")]
        if tipos:
            linhas.append({"Tabela": nt, "Coluna": f"{len(tipos)} coluna(s)", "O que estava errado":
                           "Números e datas como texto, em formatos misturados", "O que foi feito":
                           "Convertidos para número e data (formato brasileiro e internacional)",
                           "Antes (exemplo)": "'R$ 1.234,56' · '05/01/2026'", "Depois": "1234,56 · 05/01/2026",
                           "Quanto": f"{br_int(res['tabelas'][nt]['linhas_bronze'])} linhas lidas"})
        r = res["tabelas"][nt]
        if r["duplicadas"]:
            linhas.append({"Tabela": nt, "Coluna": " + ".join(cfg._lista(t.get("chave"))), "O que estava errado":
                           "Linhas repetidas (mesma chave)", "O que foi feito": "Fica a cópia válida e mais completa",
                           "Antes (exemplo)": "2 linhas iguais", "Depois": "1 linha", "Quanto": f"{br_int(r['duplicadas'])} removida(s)"})
        for copia in r.get("copias", []):
            linhas.append({"Tabela": nt, "Coluna": "*", "O que estava errado": "Arquivo com conteúdo idêntico a outro",
                           "O que foi feito": "Ignorado (conteúdo comparado pela impressão digital, o hash)",
                           "Antes (exemplo)": str(copia.get("arquivo", copia))[:34], "Depois": "não lido",
                           "Quanto": "1 arquivo"})
        if r["quarentena"]:
            linhas.append({"Tabela": nt, "Coluna": "várias", "O que estava errado": "Linhas com valor inválido",
                           "O que foi feito": "Separadas para revisão, com o motivo (aba 4)", "Antes (exemplo)": "ver aba 4",
                           "Depois": "fora dos números", "Quanto": f"{br_int(r['quarentena'])} linha(s)"})
        pessoais = [col for col, cc2 in (t.get("colunas") or {}).items() if _pessoal(col, (cc2 or {}).get("tipo"), (cc2 or {}).get("classificacao"))]
        if pessoais:
            linhas.append({"Tabela": nt, "Coluna": ", ".join(pessoais), "O que estava errado": "Dado pessoal (LGPD)",
                           "O que foi feito": "Usado só para deduplicar no silver; não vai para o gold nem para este relatório",
                           "Antes (exemplo)": "(oculto)", "Depois": "(oculto)", "Quanto": f"{len(pessoais)} coluna(s)"})
    if linhas:
        df = pd.DataFrame(linhas)
        df.insert(0, "#", range(1, len(df) + 1))
        fim = lv.tabela(ws, 5, df, {"#": "inteiro"}, {
            "O que foi feito": "A regra aplicada. Está escrita no config/projetos.yaml: dá para auditar e repetir.",
            "Antes (exemplo)": "Um exemplo de como chegou.", "Depois": "Como ficou."},
            destaques={**{(i, "Antes (exemplo)"): {"bg_color": "#EDEDED"} for i in range(len(df))},
                       **{(i, "O que foi feito"): {"italic": True} for i in range(len(df))}})
        ws.freeze_panes(6, 0)
    else:
        fim = 6
    lv.faixa(ws, fim, "RESUMO DA LIMPEZA", 8)
    tab = res["tabelas"].values()
    resumo = [("Linhas que chegaram", capa["chegaram"]), ("Duplicadas removidas", sum(r["duplicadas"] for r in tab)),
              ("Separadas para revisão", sum(r["quarentena"] for r in tab)), ("Linhas na análise", capa["na_analise"]),
              ("Grafias unificadas", len(dp)), ("Arquivos repetidos ignorados", sum(len(r.get("copias", [])) for r in tab))]
    for i, (k, v) in enumerate(resumo, start=1):
        ws.merge_range(fim + i, 0, fim + i, 2, k, lv.fmt("texto", bold=True, zebra=i % 2 == 0))
        ws.write_number(fim + i, 3, float(v), lv.fmt("inteiro", zebra=i % 2 == 0))


def _valor(v, formato):
    """Número para frase, no formato brasileiro: R$ 1.234,56 · 37,7% · 1.234 · 12,3."""
    if formato == "moeda":
        from motor_lake import config as _cfg
        return f"{_cfg.simbolo_atual()} " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if formato == "percentual":
        return f"{100 * v:.1f}%".replace(".", ",")
    if formato == "inteiro":
        return f"{v:,.0f}".replace(",", ".")
    return f"{v:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")


def br_int(v):
    return f"{int(v):,}".replace(",", ".")


def _glossario(lv, com_ml=False, aba_modelagem="7. Star Schema"):
    ws = lv.aba("11. Glossário", "GLOSSÁRIO (INGLÊS ↔ PORTUGUÊS)", "Os termos técnicos do relatório, explicados. "
                "Clique em 'Onde aparece' para ir à aba.", 6, [5, 26, 28, 16, 70, 18])
    # termo de ML só entra se a aba 12 existe (senão o link "Onde aparece" levaria a uma aba que não há)
    linhas = sorted((g for g in GLOSSARIO if com_ml or g[4] != ABA_ML), key=lambda g: g[0].lower())
    ws.set_row(3, 32)
    for j, nome in enumerate(["#", "Inglês", "Português", "Categoria", "O que é", "Onde aparece"]):
        ws.write(3, j, nome, lv.cab)
    for i, (en, pt, cat, defi, aba) in enumerate(linhas, start=1):
        if aba == "7. Star Schema":
            aba = aba_modelagem
        z = i % 2 == 0
        ws.write_number(3 + i, 0, i, lv.fmt("inteiro", z))
        ws.write(3 + i, 1, en, lv.fmt("texto", z, font_name="Courier New", bg_color=CINZA))
        ws.write(3 + i, 2, pt, lv.fmt("texto", z, bold=True))
        ws.write(3 + i, 3, cat, lv.fmt("texto", z))
        ws.write(3 + i, 4, defi, lv.fmt("texto", z))
        ws.write_url(3 + i, 5, _link_aba(aba), lv.fmt("texto", z, font_color="#0563C1", underline=1), aba)
        # altura pela quantidade de linhas do texto mais longo (a coluna "O que é" cabe ~80 letras por linha)
        ws.set_row(3 + i, 16 * max(1, math.ceil(len(defi) / 80)) + 2)
    ws.autofilter(3, 0, 3 + len(linhas), 5)
    ws.freeze_panes(4, 0)


def _tabela_larga(lv, ws, linha, df, spans, tipos=None, notas=None, destaques=None, altura=None):
    """Como lv.tabela, mas cada coluna do df ocupa 'spans[i]' colunas da planilha (texto longo cabe numa linha)."""
    tipos, notas, destaques = tipos or {}, notas or {}, destaques or {}
    inicio = [sum(spans[:i]) for i in range(len(spans))]
    ws.set_row(linha, 28)
    for j, nome in enumerate(df.columns):
        a, b = inicio[j], inicio[j] + spans[j] - 1
        (ws.merge_range(linha, a, linha, b, nome, lv.cab) if b > a else ws.write(linha, a, nome, lv.cab))
        if nome in notas:
            ws.write_comment(linha, a, notas[nome], {"author": "Plataforma de Dados", "x_scale": 2.2, "y_scale": 1.4})
    for i, registro in enumerate(df.itertuples(index=False), start=1):
        for j, (nome, valor) in enumerate(zip(df.columns, registro)):
            a, b = inicio[j], inicio[j] + spans[j] - 1
            tipo = tipos.get(nome, "texto")
            fmt = lv.fmt(tipo, i % 2 == 0, **(destaques.get((i - 1, nome)) or {}))
            if b > a:
                ws.merge_range(linha + i, a, linha + i, b, "", fmt)
            if tipo != "texto" and _num(valor) is not None:
                ws.write_number(linha + i, a, float(valor), fmt)
            else:
                ws.write(linha + i, a, "" if valor is None else str(valor), fmt)
        if altura:
            ws.set_row(linha + i, altura)
    return linha + len(df) + 2


def _ml(lv, c):
    r = c["_ml"]
    ws = lv.aba(ABA_ML, f"ML EXPLICATIVO: DÁ PARA PREVER {str(r.get('alvo', '')).upper().replace('_', ' ')}?",
                "Só roda com o alvo declarado no projetos.yaml (ml: {alvo: ...}). Aprendizado de máquina para ENTENDER: "
                "o que explica o alvo e se dá para confiar numa previsão.", 12, [14] * 12)
    if r.get("erro"):
        lv.banner(ws, 3, f"🔴 O ML não rodou: {r['erro']}", VERMELHO, 12)
        ws.merge_range(5, 0, 5, 11, "Corrija no projetos.yaml (bloco 'ml') e rode a esteira de novo. O resto do "
                       "relatório não é afetado.", lv.nota)
        return
    cor = {"ok": VERDE, "aviso": AMBAR, "erro": VERMELHO}[r["situacao"]]
    lv.banner(ws, 3, r["titulo"], cor, 12)
    ws.merge_range(4, 0, 4, 11, r["frase"], lv.fmt("texto", bold=True, font_size=11, font_color=NAVY, border=0))
    ws.set_row(4, 22)
    ws.merge_range(5, 0, 5, 11, f"Alvo: {r['alvo']} (em {r['tabela']}) · {br_int(r['linhas'])} linhas · "
                   f"Teste: {r['como_testou']}.", lv.nota)
    # cartões de indicadores
    f_rot = lv.fmt("texto", font_size=8, bold=True, font_color="#6B7280", border=0, bg_color="#F3F5F8",
                   align="center", valign="bottom")
    for i, (rotulo, valor, tipo) in enumerate(r["indicadores"]):
        col = i * 3
        ws.merge_range(7, col, 7, col + 2, rotulo, f_rot)
        num = FORMATO_EXCEL["moeda"] if tipo == "moeda" else ("0%" if tipo == "percentual" else "[$-416]#,##0.00")
        f_val = lv.fmt("texto", bold=True, font_size=18, font_color=NAVY, border=0, bg_color="#F3F5F8",
                       align="center", num_format=num)
        ws.merge_range(8, col, 8, col + 2, "", f_val)
        ws.write_number(8, col, float(valor), f_val)
    ws.set_row(7, 16)
    ws.set_row(8, 34)
    linha = 10
    # A — os modelos comparados
    lv.faixa(ws, linha, "A — OS 3 MODELOS, NO MESMO TESTE", 12)
    comp = pd.DataFrame(r["comparacao"])
    chave = r["chave"]
    for i, reg in enumerate(r["comparacao"]):
        ws.write(linha + 1 + i, 20, reg["Modelo"])
        ws.write_number(linha + 1 + i, 21, max(float(reg[chave]), 0.0))
    ws.set_column(20, 21, None, None, {"hidden": True})
    g = lv.wb.add_chart({"type": "bar"})
    g.show_hidden_data()
    g.add_series({"categories": [ABA_ML, linha + 1, 20, linha + len(comp), 20],
                  "values": [ABA_ML, linha + 1, 21, linha + len(comp), 21], "gap": 45,
                  "points": [{"fill": {"color": AZUL_DESTAQUE if m == r["melhor"] else CINZA_BARRA}} for m in comp["Modelo"]],
                  "data_labels": _rotulos("0%")})
    _grafico_limpo(g, mostrar_valores=True)
    g.set_y_axis({"reverse": True, "interval_unit": 1, "interval_tick": 1,
                  "label_position": "next_to",
                  "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
                  "line": {"color": BORDA}, "major_tick_mark": "none"})
    g.set_x_axis({"visible": False, "major_gridlines": {"visible": False}, "min": 0, "max": 1})
    g.set_size({"width": 760, "height": 150})
    media_cv, desvio_cv = r["cv"]
    titulo = (f"O melhor foi {r['melhor']}: {chave.lower()} = {max(float(comp.loc[comp['Modelo'] == r['melhor'], chave].iloc[0]), 0):.0%}"
              f" no teste (nos 5 recortes do treino: {media_cv:.0%} ± {desvio_cv:.0%}).")
    linha = _bloco_grafico(lv, ws, linha + 1, 0, 11, titulo, "Em azul, o modelo usado no veredito. O chute é a "
                           "referência: modelo que não ganha dele não serve.", g, 150)
    tipos = {c: ("percentual" if c != "Erro médio" else ("moeda" if r["moeda"] else "decimal2"))
             for c in comp.columns if c != "Modelo"}
    linha = _tabela_larga(lv, ws, linha, comp, [4] + [2] * (len(comp.columns) - 1), tipos, {
        "Explica (R²)": "De 0 a 100%: quanto das diferenças entre as linhas o modelo explica. O chute fica em 0%.",
        "Erro médio": "Em média, quanto a previsão erra para mais ou para menos (MAE).",
        "Acerto (teste)": "Em quantos casos do teste ele acertou a classe.",
        "Acerto equilibrado": "O acerto médio de cada classe: não se deixa enganar quando uma classe é rara."})
    # B — o que mais pesa
    lv.faixa(ws, linha, "B — O QUE MAIS PESA NA PREVISÃO", 12)
    imp = pd.DataFrame(r["importancia"])
    if len(imp):
        relevantes = imp[imp["Peso"] >= 0.005]
        imp = (relevantes if len(relevantes) else imp.head(3)).reset_index(drop=True)
        r = {**r, "importancia": imp.to_dict("records")}
        for i, reg in enumerate(r["importancia"]):
            ws.write(linha + 1 + i, 22, reg["Coluna"])
            ws.write_number(linha + 1 + i, 23, float(reg["Peso"]))
        ws.set_column(22, 23, None, None, {"hidden": True})
        g = lv.wb.add_chart({"type": "bar"})
        g.show_hidden_data()
        g.add_series({"categories": [ABA_ML, linha + 1, 22, linha + len(imp), 22],
                      "values": [ABA_ML, linha + 1, 23, linha + len(imp), 23], "gap": 40,
                      "points": [{"fill": {"color": AZUL_DESTAQUE if i < 3 else CINZA_BARRA}} for i in range(len(imp))],
                      "data_labels": _rotulos("0%")})
        _grafico_limpo(g, mostrar_valores=True)
        g.set_y_axis({"reverse": True, "interval_unit": 1, "interval_tick": 1,
                      "label_position": "next_to",
                      "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
                      "line": {"color": BORDA}, "major_tick_mark": "none"})
        g.set_x_axis({"visible": False, "major_gridlines": {"visible": False}})
        altura = 30 + 28 * len(imp)
        g.set_size({"width": 760, "height": altura})
        topo = imp.iloc[0]
        linha = _bloco_grafico(lv, ws, linha + 1, 0, 11,
                               f"{_legivel(topo['Coluna'])} é o que mais pesa ({topo['Peso']:.0%} da explicação): "
                               f"{topo['Como pesa']}.", "Peso = quanto o acerto cai quando a coluna é embaralhada "
                               "(importância por permutação). Em azul, as 3 que mais pesam.", g, altura)
        tabela = imp.rename(columns={"Peso": "Peso na explicação"})
        linha = _tabela_larga(lv, ws, linha, tabela, [2, 1, 9], {"Peso na explicação": "percentual"}, {
            "Como pesa": "A direção do efeito, vista nas previsões do teste. Mostra ASSOCIAÇÃO, não prova causa."},
            altura=20)
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 11, "Nenhuma coluna ajudou a prever: o modelo não achou padrão.", lv.nota)
        linha += 3
    # C — como melhorar
    lv.faixa(ws, linha, "C — COMO MELHORAR", 12)
    for i, dica in enumerate(r["melhorar"], start=1):
        ws.merge_range(linha + i, 0, linha + i, 11, f"{i}. {dica}",
                       lv.fmt("texto", font_size=10, border=0, valign="top"))
        ws.set_row(linha + i, 32)
    linha += len(r["melhorar"]) + 2
    # D — o que ficou de fora
    lv.faixa(ws, linha, "D — COLUNAS QUE FICARAM DE FORA (E POR QUÊ)", 12)
    fora = pd.DataFrame(r["fora"]) if r["fora"] else pd.DataFrame({"Coluna": ["–"], "Por que ficou de fora": ["nenhuma"]})
    destaques = {(i, "Por que ficou de fora"): {"bold": True, "font_color": "#7A5C00"}
                 for i, m in enumerate(fora["Por que ficou de fora"]) if "VAZAMENTO" in m}
    linha = _tabela_larga(lv, ws, linha + 1, fora, [3, 9], destaques=destaques, altura=18, notas={
        "Por que ficou de fora": "Identificador e dado pessoal nunca entram. VAZAMENTO = a coluna já contém a "
                                 "resposta: deixaria o modelo 'perfeito' no teste e inútil no uso real."})
    # E — como foi feito
    lv.faixa(ws, linha, "E — COMO FOI FEITO (PARA QUEM QUER CONFERIR)", 12)
    notas = [
        (f"Tipo: {'prever um VALOR (regressão)' if r['tipo'] == 'valor' else 'prever uma CLASSE (classificação)'}; "
         f"{len(r['colunas'])} colunas explicativas: {', '.join(r['colunas'][:12])}{' ...' if len(r['colunas']) > 12 else ''}."),
        f"Teste: {r['como_testou']}. O modelo nunca vê o teste enquanto aprende.",
        ("Modelos: o chute (referência), um linear (Ridge / regressão logística) e Gradient Boosting (árvores em "
         "sequência). O veredito usa o que foi melhor NO TESTE."),
        "Vazamento: coluna que sozinha explica 95%+ do alvo, ou par de números cujo produto reproduz o alvo, sai antes de treinar.",
        "Semente fixa (42): rodar de novo com os mesmos dados dá o mesmo resultado. Acima de 30 mil linhas, uma amostra.",
        "ML mostra ASSOCIAÇÃO, não causa: 'canal pesa' não quer dizer que mudar o canal muda o resultado.",
    ]
    for i, n in enumerate(notas, start=1):
        ws.merge_range(linha + i, 0, linha + i, 11, f"• {n}", lv.nota)
        ws.set_row(linha + i, 28)


def escrever_relatorio_completo(contexto, caminho):
    """
    contexto: projeto e resultados analíticos de negócio; erros e governança são relatórios independentes.
    """
    from motor_lake import config as _cfg
    _cfg.definir_moeda_atual(contexto.get("projeto"))
    # o desenho interativo do star schema (HTML) vai junto, na mesma pasta; se falhar, o Excel sai assim mesmo
    sufixo_html = "guia_modelagem" if contexto.get("_modelo_analitico") == "relacional" else "star_schema"
    nome_html = f"{contexto['nome']}_{sufixo_html}.html"
    try:
        escrever_star_schema_html(contexto, Path(caminho).parent / nome_html)
        contexto = {**contexto, "_star_html": nome_html}
    except Exception as erro:  # noqa: BLE001
        if contexto.get("_gold_info"):
            # Esteira SQL: HTML divergente do publicado (ou DAX
            # reprovado) não vira aviso escondido — barra a entrega
            raise
        contexto["resultado"]["aviso_star_schema"] = f"{type(erro).__name__}: {erro}"
    # ML explicativo: só quando o projeto declara 'ml: {alvo: ...}'. Erro vira aviso na aba, nunca derruba o relatório
    ml_cfg = contexto["projeto"].get("ml")
    # LAKE_ML=0 desliga o ML (os testes gerais fazem isso: ficam rápidos e não dependem dele)
    if ml_cfg and os.environ.get("LAKE_ML", "1") != "0":
        try:
            # importado só aqui: sem o scikit-learn instalado, o resto do lake funciona e só a aba 12 avisa
            from motor_lake import machine_learning
            SemML = machine_learning.SemML
            executar_ml = lambda ctx, moeda_alvo=False: machine_learning.executar(ctx)
        except ImportError as erro:
            SemML, executar_ml = None, None
            resultado_ml = {"erro": f"falta instalar a biblioteca de ML ({erro.name}): pip install -r requirements-ml.txt", "alvo": ml_cfg.get("alvo")}
        try:
            if executar_ml:
                resultado_ml = executar_ml(contexto)
        except Exception as erro:  # noqa: BLE001
            if SemML and isinstance(erro, SemML):
                resultado_ml = {"erro": str(erro), "alvo": ml_cfg.get("alvo")}
            else:
                resultado_ml = {"erro": f"erro inesperado ({type(erro).__name__}: {erro})", "alvo": ml_cfg.get("alvo")}
        if isinstance(resultado_ml, dict) and "cartoes" in resultado_ml:
            try:
                from motor_lake import registro_modelos as _reg
                caminho_reg = _reg.caminho_registro(caminho, contexto)
                registros = _reg.montar_experimentos(resultado_ml, contexto)
                _reg.gravar_registro(caminho_reg, registros)
                cartoes_md = _reg.escrever_cartoes_md(caminho_reg, registros)
                historico = _reg.ler_registro(caminho_reg)
                resultado_ml = {**resultado_ml,
                                "registro_caminho": str(caminho_reg),
                                "cartoes_md": [str(c) for c in cartoes_md],
                                "registro_total": len(historico),
                                "panorama": _reg.panorama(historico, contexto.get("nome"))}
            except Exception as erro:  # noqa: BLE001 - registro nunca derruba o relatório
                resultado_ml = {**resultado_ml,
                                "erros": [*(resultado_ml.get("erros") or []),
                                          f"Registro de modelos: {type(erro).__name__}: {erro}"]}
        contexto = {**contexto, "_ml": resultado_ml}
        contexto["resultado"]["ml"] = {k: resultado_ml.get(k) for k in ("resumo_executivo", "erros", "erro")}
    try:
        from motor_lake.analise_descritiva import analisar
        from motor_lake.narrativa_decisao import decisao, narrativa
        analise = analisar(contexto)
        contexto = {**contexto, "_analise": analise,
                    "_narrativa": narrativa(contexto, analise),
                    "_decisao": decisao(contexto, analise)}
    except Exception as erro:  # noqa: BLE001 - análise extra nunca derruba o relatório
        contexto = {**contexto, "_analise": None}
        contexto["resultado"]["aviso_analise"] = f"{type(erro).__name__}: {erro}"
    lv = Livro(caminho)
    _visao_executiva(lv, contexto)
    _dashboard(lv, contexto)
    _negocio(lv, contexto, "indicadores", ABAS[2], "INDICADORES DO NEGÓCIO")
    _, ws_t, linha_t = _negocio(lv, contexto, "tendencias", ABAS[3], "TENDÊNCIAS E EVOLUÇÃO")
    linha_t = _comparativos_tendencia(lv, contexto, ws_t, linha_t)
    _recorte_fase(lv, contexto, ws_t, linha_t)
    _, ws_s, linha_s = _negocio(lv, contexto, "segmentos", ABAS[4], "SEGMENTOS E RANKINGS")
    linha_s = _rankings_extra(lv, contexto, ws_s, linha_s)
    _estatisticas_por_entidade(lv, contexto, ws_s, linha_s)
    _cruzamentos_distribuicao(lv, contexto)
    _analise_descritiva(lv, contexto)
    _insights_negocio(lv, contexto)
    _tomada_decisao(lv, contexto)
    _qualidade_confianca(lv, contexto)
    _como_ler(lv, contexto)
    _predicao_negocio(lv, contexto)
    _abas_detalhamento_negocio(lv, contexto)
    lv.wb.worksheets()[0].activate()
    lv.salvar()
    return caminho


def _abas_detalhamento_negocio(lv, contexto):
    """Inclui resultados agregados completos em abas consultáveis, sem limitar à prévia executiva."""
    projeto = contexto["projeto"]
    usados = {aba.get_name().casefold() for aba in lv.wb.worksheets()}
    limite_excel = 1_048_570  # reserva título, contexto e cabeçalho
    for nome, (df, formatos) in contexto.get("relatorios", {}).items():
        if len(df) <= MAX_LINHAS_BLOCO:
            continue
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        titulo = regra.get("titulo") or _legivel(nome)
        dados = df.drop(columns=[c for c in ("latitude", "longitude", "codigo_ibge") if c in df]).copy()
        base = re.sub(r"[\[\]:*?/\\]", " ", f"Dados - {titulo}").strip() or "Dados detalhados"
        partes = [dados.iloc[inicio:inicio + limite_excel]
                  for inicio in range(0, len(dados), limite_excel)] or [dados]
        for indice, parte in enumerate(partes, start=1):
            sufixo = f" ({indice})" if len(partes) > 1 else ""
            nome_aba = (base[:31 - len(sufixo)].rstrip() + sufixo)[:31]
            contador = 2
            while nome_aba.casefold() in usados:
                sufixo = f" ({contador})"
                nome_aba = (base[:31 - len(sufixo)].rstrip() + sufixo)[:31]
                contador += 1
            usados.add(nome_aba.casefold())
            contexto_aba = (f"ANEXO DE DADOS (consulta, não é análise): {titulo}. "
                            f"{len(df):,} grupos; parte {indice} de {len(partes)}. "
                            "A impressão cobre o anexo inteiro, com o cabeçalho "
                            "repetido em cada página.")
            if regra.get("resultado_truncado"):
                contexto_aba += (f" ATENCAO: o limite da consulta foi atingido; estes sao os primeiros "
                                 f"{len(df):,} grupos e ha mais grupos na Gold. "
                                 f"{regra.get('descricao', '')}")
            # largura mínima de página: anexo de 2 colunas cortava o
            # título/contexto na impressão (merge estreito demais)
            largura_aba = max(8, len(parte.columns))
            ws = lv.aba(nome_aba, titulo, contexto_aba, largura_aba,
                        [18] * largura_aba)
            tipos = {_legivel(col): formatos[col] for col in parte.columns if col in formatos}
            for col in parte.columns:
                if _coluna_ano(col):
                    valores = pd.to_numeric(parte[col], errors="coerce")
                    if valores.dropna().eq(valores.dropna().round()).all():
                        parte[col] = valores.astype("Int64")
                        tipos[_legivel(col)] = "inteiro"
                elif pd.api.types.is_integer_dtype(parte[col]):
                    tipos[_legivel(col)] = "inteiro"
            parte.columns = [_legivel(col) for col in parte.columns]
            lv.tabela(ws, 3, parte, tipos)
            # anexo imprime INTEIRO (cortar em 20 linhas escondia anos
            # inteiros no PDF); cabeçalho repete em cada página
            ws.print_area(0, 0, 3 + len(parte), largura_aba - 1)
            ws.repeat_rows(0, 3)
            ws._print_area_definida = True


def escrever_relatorio_erros(contexto, caminho):
    """Gera no Gold um registro audit\u00e1vel de valida\u00e7\u00f5es, duplicidades e grafias corrigidas."""
    nome = contexto["nome"]
    projeto = contexto["projeto"]
    tabela_cfg = projeto.get("tabelas") or {}
    erros = pd.DataFrame(contexto.get("erros_detalhados") or [])
    duplicadas = contexto.get("duplicadas") or {}
    de_paras = pd.DataFrame(contexto.get("de_paras") or [])

    detalhes = []
    if not erros.empty:
        for item in erros.to_dict("records"):
            tabela, campo = item.get("tabela", ""), item.get("campo", "")
            cfg_col = (tabela_cfg.get(tabela, {}).get("colunas", {}).get(campo) or {})
            valor = item.get("valor_recebido")
            valor_texto = "(oculto por privacidade)" if _pessoal(campo, cfg_col.get("tipo"), cfg_col.get("classificacao")) else str(valor)[:250]
            if valor is None or pd.isna(valor):
                valor_texto = "(vazio)"
            faixa = []
            if cfg_col.get("minimo") is not None or cfg_col.get("maximo") is not None:
                faixa.append("faixa " + str(cfg_col.get("minimo", "sem m\u00ednimo")) + " a " + str(cfg_col.get("maximo", "sem m\u00e1ximo")))
            if cfg_col.get("valores"):
                faixa.append("valores aceitos: " + ", ".join(map(str, cfg_col["valores"])))
            if cfg_col.get("obrigatoria") or campo in cfg._lista(tabela_cfg.get(tabela, {}).get("chave")):
                faixa.append("preenchimento obrigat\u00f3rio")
            if cfg_col.get("tipo"):
                faixa.append("formato esperado: " + str(cfg_col["tipo"]))
            detalhes.append({
                "Tabela": tabela, "Arquivo": item.get("arquivo"), "Linha na origem": item.get("linha"),
                "Campo": campo or "Arquivo", "Valor recebido": valor_texto,
                "Problema encontrado": item.get("problema"),
                "Regra esperada": "; ".join(faixa) or "verificar regra de qualidade",
                "A\u00e7\u00e3o recomendada": _acao(str(item.get("problema", ""))),
            })
    df_erros = pd.DataFrame(detalhes, columns=[
        "Tabela", "Arquivo", "Linha na origem", "Campo", "Valor recebido",
        "Problema encontrado", "Regra esperada", "A\u00e7\u00e3o recomendada",
    ])

    duplicadas_linhas = []
    for tabela, df in duplicadas.items():
        chaves = cfg._lista(tabela_cfg.get(tabela, {}).get("chave"))
        for item in df.to_dict("records"):
            chave = " | ".join(str(item.get(k, "")) for k in chaves)
            registro = {"Tabela": tabela, "Arquivo": item.get("arquivo"),
                        "Linha na origem": item.get("linha"), "Chave repetida": chave,
                        "Motivo": "Outra linha com a mesma chave foi mantida na Silver."}
            for coluna in tabela_cfg.get(tabela, {}).get("colunas", {}):
                if _pessoal(
                    coluna,
                    (tabela_cfg[tabela]["colunas"].get(coluna) or {}).get("tipo"),
                    (tabela_cfg[tabela]["colunas"].get(coluna) or {}).get("classificacao"),
                ):
                    registro[f"Original \u00b7 {coluna}"] = "(oculto por privacidade)"
                else:
                    registro[f"Original \u00b7 {coluna}"] = item.get(f"original_{coluna}")
            duplicadas_linhas.append(registro)
    df_duplicadas = pd.DataFrame(duplicadas_linhas)

    alertas_atipicos = []
    for tabela, dados in contexto.get("silver", {}).items():
        for campo in _colunas_numericas(tabela, dados, projeto):
            serie = pd.to_numeric(dados[campo], errors="coerce")
            validos = serie.dropna()
            if len(validos) < 4:
                continue
            q1, q3 = validos.quantile(0.25), validos.quantile(0.75)
            intervalo = q3 - q1
            if intervalo <= 0:
                continue
            # Critério robusto: só o extremo (3×IQR) vira alerta — produto caro
            # legítimo não pode gritar igual a erro de digitação. A faixa usual
            # nunca mostra limite impossível (negativo em coluna só positiva).
            inferior, superior = q1 - 3 * intervalo, q3 + 3 * intervalo
            if validos.min() >= 0:
                inferior = max(inferior, 0.0)
            mascara = (serie < inferior) | (serie > superior)
            for indice, valor in serie[mascara].items():
                linha = dados.loc[indice]
                alertas_atipicos.append({
                    "Tabela": tabela, "Arquivo": linha.get("_arquivo"),
                    "Linha na origem": linha.get("_linha"), "Campo": _legivel(campo),
                    "Valor observado": valor,
                    "Faixa usual nesta base": f"{_br(inferior)} a {_br(superior)}",
                    "Severidade": "Alta — conferir antes de usar",
                    "Leitura": "Valor muito distante do padr\u00e3o da coluna. Pode ser um caso real "
                               "(valor grande de verdade) ou erro de digita\u00e7\u00e3o — confira na fonte.",
                })
    df_atipicos = pd.DataFrame(alertas_atipicos)

    if not de_paras.empty:
        de_paras = de_paras.rename(columns={"tabela": "Tabela", "coluna": "Campo",
                                             "como_chegou": "Grafia recebida", "padronizado": "Grafia adotada"})
    col_depara = ["Tabela", "Campo", "Grafia recebida", "Grafia adotada"]
    df_deparas = de_paras.reindex(columns=col_depara)

    contagens = []
    if not df_erros.empty:
        contagens = (df_erros.groupby(["Tabela", "Campo", "Problema encontrado"], dropna=False)
                     .size().reset_index(name="Ocorr\u00eancias")
                     .sort_values("Ocorr\u00eancias", ascending=False).to_dict("records"))
    for tabela, df in duplicadas.items():
        if len(df):
            contagens.append({"Tabela": tabela, "Campo": "chave", "Problema encontrado": "registro duplicado",
                              "Ocorr\u00eancias": len(df)})
    for tabela, grupo in df_atipicos.groupby("Tabela") if len(df_atipicos) else []:
        contagens.append({"Tabela": tabela, "Campo": "colunas num\u00e9ricas",
                          "Problema encontrado": "poss\u00edvel valor at\u00edpico (revisar)",
                          "Ocorr\u00eancias": len(grupo)})
    df_resumo = pd.DataFrame(contagens, columns=["Tabela", "Campo", "Problema encontrado", "Ocorr\u00eancias"])

    total_quarentena = sum(len(df) for df in contexto.get("quarentenas", {}).values())
    # Um só relatório de erros para as duas esteiras (motor_lake/relatorios_qualidade).
    from motor_lake.relatorios_qualidade import escrever_relatorio_erros_unificado
    qualidade = contexto.get("_qualidade")
    if not qualidade:
        # caminho legado/amostral (SQL): violações a partir dos erros detalhados
        violacoes = [{
            "tabela": d["Tabela"], "origem": d["Arquivo"], "linha": d["Linha na origem"],
            "chave": "", "coluna": d["Campo"], "valor": d["Valor recebido"],
            "regra_id": f"{d['Tabela']}.{d['Campo']}", "tipo_regra": "obrigatoriedade"
            if "obrigat" in str(d["Problema encontrado"]) else "faixa"
            if "faixa" in str(d["Problema encontrado"]) else "dominio"
            if "lista" in str(d["Problema encontrado"]) else "formato",
            "esperado": d["Regra esperada"], "severidade": "bloqueia",
            "rejeitada": True, "mensagem": d["Problema encontrado"],
            "acao": d["Ação recomendada"], "detalhe": "", "_indice": None,
        } for d in detalhes]
        tabelas_res = (contexto.get("resultado") or {}).get("tabelas") or {}
        qualidade = {"nome": nome, "violacoes": violacoes,
                     "resumo": {"linhas_rejeitadas": total_quarentena,
                                "alerta": len(df_atipicos)},
                     "registro": {
                         "linhas_recebidas": sum(r.get("linhas_bronze", 0)
                                                 for r in tabelas_res.values()),
                         "linhas_aproveitadas": sum(r.get("linhas_silver", 0)
                                                    for r in tabelas_res.values())}}
    tabelas_res = (contexto.get("resultado") or {}).get("tabelas") or {}
    contagens = {
        "linhas_recebidas": sum(r.get("linhas_bronze", 0) for r in tabelas_res.values()),
        "linhas_aproveitadas": sum(r.get("linhas_silver", 0) for r in tabelas_res.values()),
    }
    return escrever_relatorio_erros_unificado(
        qualidade, caminho, duplicadas=df_duplicadas, de_paras=df_deparas,
        atipicos=df_atipicos, contagens=contagens, projeto=projeto)
