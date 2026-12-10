"""
RELATÓRIO COMPLETO: 3_gold/<projeto>/<projeto>_relatorio_completo.xlsx

Um Excel só, para ler a análise inteira em ordem, como um relatório de consultoria:

    1. Capa              o essencial em 30 segundos + índice clicável
    2. Qualidade         o estado de cada coluna (preenchida? teve valor inválido? foi padronizada?)
    3. Descritiva        média, mediana, quartis, assimetria; categorias e o valor mais frequente
    4. Anomalias         o que foi separado na quarentena, por motivo, com exemplo e O QUE FAZER
    5. Correlações       quais números andam juntos (matriz colorida + os 10 pares mais fortes)
    6. Distribuições     o formato de cada número (histogramas)
    7. Star Schema       o modelo: dimensões, fatos, grão e ligações
    8. Negócio           os indicadores e os relatórios do projeto + Curva ABC
    9. Insights          as descobertas em frases, em três caixas (qualidade, negócio, modelo)
   10. Limpeza           antes e depois: o que estava errado e o que foi feito
   11. Glossário         os termos técnicos em português e inglês

Decisões (diferentes de um relatório "bonito, mas morto"):
  * números ficam como NÚMERO (com formato R$ / % / 1.234), não como texto: dá para somar,
    filtrar e ordenar no Excel;
  * gráficos nativos do Excel (nada de imagem colada): clicáveis e sem biblioteca extra;
  * LGPD: colunas pessoais (nome, e-mail, CPF, telefone) não aparecem com valores, nem como
    exemplo da quarentena;
  * tudo sai das MESMAS contas da esteira: os números batem com o painel e com o Power BI.
"""

import math
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import xlsxwriter

from motor_lake import config as cfg
from motor_lake.excel_saida import FORMATO_EXCEL, _legivel, ordem_de_leitura
from motor_lake.star_schema_html import escrever_star_schema_html

NAVY, AZUL_MED, AZUL_CLARO = "#1F3864", "#4472C4", "#D9E1F2"
CINZA, BRANCO, BORDA = "#F2F2F2", "#FFFFFF", "#D9D9D9"
VERDE, AMBAR, VERMELHO = "#70AD47", "#FFC000", "#C00000"
VERDE_CLARO, AZUL_DIM, LILAS, AMARELO_CLARO = "#E2EFDA", "#DDEBF7", "#F0E6FF", "#FFF4E5"
TEXTO_SUAVE = "#605E5C"

ABAS = ["1. Capa", "2. Qualidade", "3. Descritiva", "4. Anomalias", "5. Correlações", "6. Distribuições",
        "7. Star Schema", "8. Negócio", "9. Insights", "10. Limpeza", "11. Glossário"]
O_QUE_TEM = {
    "2. Qualidade": "o estado de cada coluna: preenchida, inválida, padronizada",
    "3. Descritiva": "média, mediana e a faixa do valor típico de cada número, com a leitura pronta",
    "4. Anomalias": "o que foi para a quarentena, por motivo, e o que fazer",
    "5. Correlações": "quais números andam juntos",
    "6. Distribuições": "o formato de cada número (histogramas)",
    "7. Star Schema": "o modelo para o Power BI: dimensões, fatos, ligações + link para o desenho interativo",
    "8. Negócio": "os indicadores e relatórios do projeto + Curva ABC",
    "9. Insights": "as descobertas em frases",
    "10. Limpeza": "antes e depois de cada correção",
    "11. Glossário": "os termos técnicos explicados",
    "12. ML explicativo": "dá para prever o alvo com o que temos? o veredito, o que mais pesa e como melhorar",
}
ABA_ML = "12. ML explicativo"
TIPOS_PESSOAIS = {"email", "telefone", "cpf"}
PALAVRAS_PESSOAIS = {"nome", "email", "e_mail", "cpf", "telefone", "celular", "endereco", "rg", "whatsapp"}
PALAVRAS_MOEDA = {"valor", "preco", "receita", "faturamento", "custo", "salario", "frete", "desconto",
                  "ticket", "lucro", "pago", "montante"}
COL_NAO_INFORMADO = "Ligadas a 'Não informado'"
MAX_LINHAS_BLOCO = 15      # aba Negócio: cada relatório mostra no máximo 15 linhas (o completo está no _relatorios)

GLOSSARIO = [
    ("Bronze / Silver / Gold", "Bronze / Prata / Ouro", "⚙️ Dados", "As três camadas: o que chegou (intocado), o limpo e o pronto para análise.", "1. Capa"),
    ("Quarantine", "Quarentena", "⚙️ Dados", "Linhas com problema separadas COM o motivo; não entram nos números, mas não somem.", "4. Anomalias"),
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

def _pessoal(nome, tipo=None):
    return tipo in TIPOS_PESSOAIS or bool(set(str(nome).split("_")) & PALAVRAS_PESSOAIS)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(f) or np.isinf(f) else f


class Livro:
    """Os formatos do relatório (o 'padrão visual') num lugar só."""

    def __init__(self, caminho):
        self.wb = xlsxwriter.Workbook(str(caminho), {"nan_inf_to_errors": True})
        f = self.wb.add_format
        self.titulo = f({"bold": True, "font_size": 16, "font_color": BRANCO, "bg_color": NAVY,
                         "valign": "vcenter", "indent": 1})
        self.contexto = f({"italic": True, "font_size": 10, "font_color": NAVY, "bg_color": AZUL_CLARO,
                           "valign": "vcenter", "indent": 1, "text_wrap": True})
        self.secao = f({"bold": True, "font_size": 12, "font_color": BRANCO, "bg_color": AZUL_MED,
                        "valign": "vcenter", "indent": 1})
        self.cab = f({"bold": True, "font_size": 10, "font_color": BRANCO, "bg_color": NAVY, "align": "center",
                      "valign": "vcenter", "text_wrap": True, "border": 1, "border_color": BORDA})
        self.link = f({"font_color": "#0563C1", "underline": 1, "font_size": 11})
        self.nota = f({"italic": True, "font_color": TEXTO_SUAVE, "font_size": 10, "text_wrap": True})
        self.negrito = f({"bold": True, "font_color": NAVY})
        self._cache = {}

    def fmt(self, tipo="texto", zebra=False, **extra):
        chave = (tipo, zebra, tuple(sorted(extra.items())))
        if chave not in self._cache:
            props = {"font_size": 10, "border": 1, "border_color": BORDA, "valign": "vcenter"}
            if zebra:
                props["bg_color"] = CINZA
            if tipo in FORMATO_EXCEL:
                props["num_format"] = FORMATO_EXCEL[tipo]
            if tipo == "decimal2":
                props["num_format"] = "#,##0.00"
            if tipo == "texto":
                props["text_wrap"] = True
            props.update(extra)
            self._cache[chave] = self.wb.add_format(props)
        return self._cache[chave]

    def aba(self, nome, titulo, contexto, colunas=8, larguras=None):
        ws = self.wb.add_worksheet(nome)
        ws.hide_gridlines(2)
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)
        for i, w in enumerate(larguras or [24] + [14] * (colunas - 1)):
            ws.set_column(i, i, w)
        ws.merge_range(0, 0, 0, colunas - 1, titulo, self.titulo)
        ws.set_row(0, 32)
        ws.merge_range(1, 0, 1, colunas - 1, contexto, self.contexto)
        ws.set_row(1, 22)
        ws.set_row(2, 8)
        return ws

    def faixa(self, ws, linha, texto, colunas, formato=None, altura=24):
        ws.merge_range(linha, 0, linha, colunas - 1, texto, formato or self.secao)
        ws.set_row(linha, altura)

    def banner(self, ws, linha, texto, cor, colunas):
        fmt = self.fmt("texto", bold=True, font_size=11, bg_color=cor,
                       font_color=NAVY if cor in (AMBAR, VERDE_CLARO, AMARELO_CLARO) else BRANCO)
        self.faixa(ws, linha, texto, colunas, fmt, 26)

    def tabela(self, ws, linha, df, tipos=None, notas=None, coluna=0, destaques=None):
        """Cabeçalho navy + linhas em zebra. tipos: {coluna: 'moeda'|'percentual'|...}. Devolve a próxima linha livre."""
        tipos, notas, destaques = tipos or {}, notas or {}, destaques or {}
        ws.set_row(linha, 32)
        for j, nome in enumerate(df.columns):
            ws.write(linha, coluna + j, nome, self.cab)
            if nome in notas:
                ws.write_comment(linha, coluna + j, notas[nome], {"author": "Plataforma de Dados", "x_scale": 2.2, "y_scale": 1.4})
        for i, registro in enumerate(df.itertuples(index=False), start=1):
            zebra = i % 2 == 0
            for j, (nome, valor) in enumerate(zip(df.columns, registro)):
                tipo = tipos.get(nome, "texto" if isinstance(valor, str) or valor is None else "decimal")
                extra = destaques.get((i - 1, nome)) or {}
                fmt = self.fmt(tipo, zebra, **extra)
                if tipo != "texto" and _num(valor) is not None:
                    ws.write_number(linha + i, coluna + j, float(valor), fmt)
                elif valor is None or (not isinstance(valor, str) and pd.isna(valor)):
                    ws.write_blank(linha + i, coluna + j, None, fmt)
                else:
                    ws.write(linha + i, coluna + j, str(valor), fmt)
        return linha + len(df) + 2

    def salvar(self):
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
        if c.get("tipo") in ("numero", "inteiro") and nome in df and nome not in chaves \
                and not _pessoal(nome, c.get("tipo")) and not set(nome.split("_")) & {"id", "codigo", "cod"}:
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
                f"{sum(len(r.get('arquivos', [])) for r in tab.values())} arquivo(s) lido(s)", 10, [16] * 10)
    lv.faixa(ws, 3, "MÉTRICAS PRINCIPAIS", 10)
    cor_desc = VERDE if pct < 0.10 else (AMBAR if pct < 0.20 else VERMELHO)
    kpis = [
        ("Linhas que chegaram", chegaram, "inteiro", NAVY, "Tudo o que veio nas planilhas e sistemas (bronze)."),
        ("Linhas na análise", na_analise, "inteiro", NAVY, "O que sobrou depois da limpeza (silver): é a base dos números."),
        ("Descartadas", pct, "percentual", cor_desc,
         "Duplicadas + quarentena, sobre o que chegou. Até 10% é normal; acima de 20%, revise a fonte."),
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

    lv.faixa(ws, 7, "O QUE ACONTECEU COM CADA TABELA", 10)
    linhas = pd.DataFrame([{
        "Tabela": nt, "Arquivos": len(r.get("arquivos", [])), "Cópias ignoradas": len(r.get("copias", [])),
        "Chegaram": r["linhas_bronze"], "Duplicadas": r["duplicadas"], "Quarentena": r["quarentena"],
        "Na análise": r["linhas_silver"],
        "Aproveitado": r["linhas_silver"] / r["linhas_bronze"] if r["linhas_bronze"] else 0.0,
    } for nt, r in tab.items()])
    tipos = {k: "inteiro" for k in linhas.columns if k not in ("Tabela", "Aproveitado")} | {"Aproveitado": "percentual"}
    proxima = lv.tabela(ws, 8, linhas, tipos, {
        "Cópias ignoradas": "Arquivo com conteúdo idêntico a outro (ex.: baixado duas vezes): ignorado pelo hash.",
        "Duplicadas": "Linhas repetidas (mesma chave): fica a cópia válida e mais completa.",
        "Quarentena": "Linhas com problema, separadas com o motivo (aba 4).",
        "Aproveitado": "Na análise ÷ chegaram."})

    lv.faixa(ws, proxima, "ÍNDICE", 10)
    abas = ABAS[1:] + ([ABA_ML] if c.get("_ml") else [])
    for i, aba in enumerate(abas, start=1):
        ws.write_url(proxima + i, 0, f"internal:'{aba}'!A1", lv.link, f"→ {aba}")
        ws.merge_range(proxima + i, 2, proxima + i, 9, O_QUE_TEM[aba], lv.nota)
    ws.write(proxima + len(abas) + 2, 0, "💡 Passe o mouse nos cabeçalhos com triângulo vermelho: aparece a "
             "explicação de cada número.", lv.nota)
    return {"chegaram": chegaram, "na_analise": na_analise, "descartadas": descartadas, "pct": pct, "cor": cor_desc}


def _qualidade(lv, c):
    projeto = c["projeto"]
    ws = lv.aba("2. Qualidade", "QUALIDADE DOS DADOS (DATA QUALITY)",
                "Uma linha por coluna lida das planilhas. Ordenado das colunas com mais problema para as com menos.",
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
        problemas = q.get("invalidos", 0) + q.get("fora_da_faixa", 0) + q.get("fora_da_lista", 0)
        preenchido = q.get("preenchido_%", 0) / 100
        s = c["silver"][nt][nome] if nome in c["silver"][nt] else pd.Series(dtype=object)
        if problemas / total >= 0.05:
            status = "❌ Muitos inválidos"
        elif preenchido < 0.5:
            status = "⚠️ Mais da metade vazia"
        elif problemas:
            status = "⚠️ Teve correção"
        else:
            status = "✅ OK"
        linhas.append({
            "Tabela": nt, "Coluna": nome, "Tipo": q.get("tipo"), "Regra": ", ".join(regra) or "–",
            "Preenchido": preenchido, "Ilegíveis": q.get("invalidos", 0),
            "Fora da faixa": q.get("fora_da_faixa", 0), "Fora da lista": q.get("fora_da_lista", 0),
            "Grafias unificadas": q.get("variacoes_unificadas", 0),
            "Únicos": int(s.nunique()) if len(s) else 0,
            "Atípicos": _atipicos(s) if q.get("tipo") in ("numero", "inteiro") else 0,
            "Status": status, "_ok": status.startswith("✅"), "_problemas": problemas / total, "_vazio": 1 - preenchido,
        })
    df = (pd.DataFrame(linhas).sort_values(["_ok", "_problemas", "_vazio"], ascending=[True, False, False])
          .drop(columns=["_ok", "_problemas", "_vazio"]).reset_index(drop=True))
    cores = {"✅": VERDE, "⚠": "#B8860B", "❌": VERMELHO}
    destaques = {(i, "Status"): {"bold": True, "font_color": cores.get(st[0], NAVY)} for i, st in enumerate(df["Status"])}
    inicio_tabela = 3
    vazias = df.assign(Vazio=1 - df["Preenchido"]).sort_values("Vazio", ascending=False).head(12)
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
        g.set_y_axis({"reverse": True, "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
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
        "Fora da faixa": "Números abaixo do mínimo ou acima do máximo das regras: foram para a quarentena.",
        "Grafias unificadas": "Quantas grafias diferentes viraram uma só ('sp ', 'SP', 'São Paulo' → 'SP').",
        "Atípicos": "Valores muito fora do comum (bem além da metade do meio). Podem ser erro OU um evento real raro: "
                    "eles NÃO são removidos, só apontados.",
    }, destaques=destaques)
    if inicio_tabela == 3:
        ws.freeze_panes(4, 2)
    return df


def _br(x, moeda=False, casas=2):
    texto = f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("R$ " if moeda else "") + texto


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
                destaques[(i, col)] = {"num_format": FORMATO_EXCEL["moeda"] if eh_moeda else "#,##0.00",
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
            if col.get("tipo", "texto") not in ("texto", "booleano") or nome not in df or _pessoal(nome, col.get("tipo")):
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
                if _pessoal(coluna, (cols_cfg[coluna] or {}).get("tipo")):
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
        df["Acumulado"] = df["Linhas"].cumsum() / df["Linhas"].sum()
        df["O que fazer"] = df["Motivo"].map(_acao)
        df = df[["#", "Tabela", "Motivo", "Coluna", "Linhas", "% do que chegou", "Exemplo", "Acumulado", "O que fazer"]]
        top = df.head(10)
        # os "poucos vitais" do Pareto: os motivos que, somados, chegam a 80% do descartado
        vitais = max(int((top["Acumulado"].shift(fill_value=0) < 0.80).sum()), 1)
        explica = float(top["Acumulado"].iloc[vitais - 1])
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
        g.set_y_axis({"reverse": True, "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
                      "line": {"color": BORDA}, "major_tick_mark": "none"})
        g.set_x_axis({"visible": False, "major_gridlines": {"visible": False}})
        altura = 30 + 32 * len(top)
        g.set_size({"width": 900, "height": altura})
        inicio = _bloco_grafico(lv, ws, 5, 1, 8, titulo, "Motivos do maior para o menor (Pareto). Em azul, os que "
                                "somam 80% do descartado: comece por eles.", g, altura)
        lv.faixa(ws, inicio, "O DETALHE: CADA MOTIVO, UM EXEMPLO E O QUE FAZER", 9)
        lv.tabela(ws, inicio + 1, df, {"#": "inteiro", "Linhas": "inteiro", "% do que chegou": "percentual",
                                       "Acumulado": "percentual"}, {
            "% do que chegou": "Linhas com este motivo ÷ tudo o que chegou. Acima de 10% = alerta.",
            "Acumulado": "Leitura de Pareto: os primeiros motivos costumam explicar quase tudo. Corrija esses primeiro.",
            "Exemplo": "Um valor real que veio na planilha. Dado pessoal fica oculto (LGPD).",
            "O que fazer": "A ação sugerida. Quarentena não é lixo: corrigida a fonte, a linha volta na próxima esteira."})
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


def _grafico_limpo(g, eixo_categorias=None, mostrar_valores=False, formato_valores="#,##0"):
    """Tira a moldura do Excel: borda, grade, legenda, título e (opcional) o eixo dos números."""
    g.set_title({"none": True})
    g.set_legend({"none": True})
    g.set_chartarea({"border": {"none": True}, "fill": {"color": BRANCO}})
    g.set_plotarea({"border": {"none": True}, "fill": {"none": True}})
    fonte = {"name": FONTE_GRAFICO, "size": 8, "color": CINZA_TEXTO}
    g.set_x_axis({"num_font": fonte, "line": {"color": BORDA}, "major_tick_mark": "none",
                  **(eixo_categorias or {})})
    g.set_y_axis({"visible": not mostrar_valores, "num_font": fonte, "major_gridlines": {"visible": False},
                  "line": {"none": True}, **({"num_format": formato_valores} if not mostrar_valores else {})})


def _rotulos(formato="#,##0"):
    return {"value": True, "num_format": formato, "position": "outside_end",
            "font": {"name": FONTE_GRAFICO, "size": 8, "color": CINZA_TEXTO}}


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
    valores, bordas = np.histogram(resto[resto <= teto], bins=10, range=(float(resto.min()), teto))
    rotulos += [f"{curto(bordas[i])} a {curto(bordas[i + 1])}" for i in range(len(valores))]
    contagens += [int(v) for v in valores]
    limites += [(float(bordas[i]), float(bordas[i + 1])) for i in range(len(valores))]
    if cauda:
        rotulos.append(f"acima de {curto(teto)}")
        contagens.append(cauda)
        limites.append((teto, float("inf")))
    return rotulos, contagens, limites


def _regua_guia(lv, ws, linha, coluna, largura):
    """
    A 'régua' que explica Q1 e Q3 sem a sigla: 25% menores | METADE DO MEIO | 25% maiores.
    Feita com células coloridas (não é imagem): imprime e copia junto com a planilha.
    """
    cinza = lv.fmt("texto", bg_color="#E7EAEE", font_color=CINZA_TEXTO, align="center", border=0, font_size=9)
    azul = lv.fmt("texto", bg_color=AZUL_DESTAQUE, font_color=BRANCO, align="center", bold=True, border=0, font_size=9)
    um = max(largura // 4, 1)
    meio = largura - 2 * um
    ws.merge_range(linha, coluna, linha, coluna + um - 1, "25% menores", cinza)
    ws.merge_range(linha, coluna + um, linha, coluna + um + meio - 1,
                   "METADE DO MEIO: onde está o valor comum (a mediana fica aqui dentro)", azul)
    ws.merge_range(linha, coluna + um + meio, linha, coluna + largura - 1, "25% maiores", cinza)
    ws.set_row(linha, 20)


def _frase_distribuicao(s, moeda, rotulo):
    """O título-conclusão do cartão: o valor comum, em uma frase."""
    q1, mediana, q3 = s.quantile(0.25), s.median(), s.quantile(0.75)
    inteiros = not moeda and bool((s % 1 == 0).all())
    casas = 0 if inteiros else 2
    if q1 == q3:
        texto = f"A maioria das linhas tem {rotulo} = {_br(mediana, moeda, casas)}"
        acima = (s > q3).mean()
        return texto + (f"; só {acima:.0%} passam disso." if acima else ".")
    return (f"Metade das linhas tem {rotulo} entre {_br(q1, moeda, casas)} e {_br(q3, moeda, casas)}; "
            f"o valor típico é {_br(mediana, moeda, casas)}.")


def _distribuicoes(lv, c):
    """
    Um painel de CARTÕES, dois por linha. Cada cartão:
      título (a coluna) · frase-conclusão · 3 indicadores · histograma com a metade do meio em azul.
    """
    projeto = c["projeto"]
    LARG_CARTAO, ESPACO = 7, 1                      # colunas por cartão e o corredor entre eles
    total_cols = 2 * LARG_CARTAO + ESPACO + 1       # +1: a margem da esquerda
    ws = lv.aba("6. Distribuições", "DISTRIBUIÇÕES (DISTRIBUTIONS)",
                "Como cada número se espalha. Em cada gráfico, a barra mostra QUANTAS LINHAS caem naquela faixa de valor; "
                "as barras AZUIS são a metade do meio (onde está o valor comum); as CINZAS, os 25% menores e os 25% maiores.",
                total_cols, [2] + [12.5] * LARG_CARTAO + [3] + [12.5] * LARG_CARTAO)
    ws.set_row(1, 34)
    _regua_guia(lv, ws, 3, 1, 2 * LARG_CARTAO + ESPACO)
    graficos = []
    for nt, df in c["silver"].items():
        for nome in _colunas_numericas(nt, df, projeto):
            graficos.append((nt, nome, pd.to_numeric(df[nome], errors="coerce").dropna()))
    graficos = [g for g in graficos if len(g[2])][:10]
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
        ws.merge_range(topo, col, topo, col + LARG_CARTAO - 1, f"{_legivel(nome)}  ·  {nt}", f_tit)
        ws.merge_range(topo + 1, col, topo + 1, col + LARG_CARTAO - 1, _frase_distribuicao(s, moeda, rotulo), f_frase)
        ws.set_row(topo, 22)
        ws.set_row(topo + 1, 30)
        # 2) três indicadores
        q1, q3, mediana, media = s.quantile(0.25), s.quantile(0.75), s.median(), s.mean()
        assim = float(s.skew()) if len(s) > 2 else 0.0
        fmt_num = FORMATO_EXCEL["moeda"] if moeda else ("#,##0" if inteiros else "#,##0.00")
        f_kpi = lv.fmt("texto", bold=True, font_size=15, font_color=NAVY, border=0, bg_color="#F3F5F8",
                       align="center", num_format=fmt_num)
        f_kpi_azul = lv.fmt("texto", bold=True, font_size=12, font_color=AZUL_DESTAQUE, border=0, bg_color="#F3F5F8",
                            align="center")
        f_kpi_media = lv.fmt("texto", bold=True, font_size=15, font_color="#B7791F" if abs(assim) > 1 else NAVY,
                             border=0, bg_color="#F3F5F8", align="center",
                             num_format=FORMATO_EXCEL["moeda"] if moeda else "#,##0.00")   # média 1,25 não vira "1"
        blocos = [(0, 2, "VALOR TÍPICO (mediana)"), (2, 5, "METADE DO MEIO (de → até)"), (5, 7, "MÉDIA")]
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
                       f"Cada barra = nº de linhas com {rotulo} na faixa escrita embaixo. "
                       f"Média ≠ mediana? Poucos valores extremos puxam a média.", f_leg)
    ws.set_column(dados_col, dados_col + 3 * len(graficos), None, None, {"hidden": True})   # dados dos gráficos
    # impressão: uma fileira de cartões por página (nenhum cartão cortado ao meio)
    ws.set_h_pagebreaks([5 + i * ALTURA for i in range(1, (len(graficos) + 1) // 2)])
    ws.print_area(0, 0, 4 + ((len(graficos) + 1) // 2) * ALTURA, total_cols - 1)


def _star_schema(lv, c):
    projeto = c["projeto"]
    modelo = projeto.get("modelo") or {}
    dims_cfg, fatos_cfg = modelo.get("dimensoes") or {}, modelo.get("fatos") or {}
    ws = lv.aba("7. Star Schema", "STAR SCHEMA (ESQUEMA ESTRELA)",
                f"{len(c['fatos'])} fato(s) e {len(c['dims'])} dimensão(ões){' + calendário' if len(c['calendario']) else ''}: "
                "o que o Power BI lê (pasta 3_gold/<projeto>/modelo, arquivos .parquet).", 7, [30, 14, 34, 14, 30, 22, 22])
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
        cores = {"✅": VERDE, "⚠": "#B8860B", "❌": VERMELHO}
        lv.tabela(ws, linha + 1, df, {COL_NAO_INFORMADO: "inteiro", "%": "percentual"}, {
            COL_NAO_INFORMADO: "Linhas sem chave ou com chave que a dimensão não conhece. Continuam no "
                                         "total, na linha −1 'Não informado': nada some.",
        }, destaques={(i, "Situação"): {"bold": True, "font_color": cores.get(s[0], NAVY)} for i, s in enumerate(df["Situação"])})
    else:
        ws.merge_range(linha + 1, 0, linha + 1, 6, "Nenhuma ligação para conferir (não há fato com dimensão).", lv.nota)
    return ligacoes


def _negocio(lv, c):
    projeto = c["projeto"]
    relatorios = c["relatorios"]
    ws = lv.aba("8. Negócio", f"ANÁLISE DE NEGÓCIO — {c['nome']}",
                f"Os relatórios do projeto, na ordem de leitura (até {MAX_LINHAS_BLOCO} linhas cada; o completo está em "
                f"{c['nome']}_relatorios.xlsx).", 9, [26] + [15] * 8)
    linha, achados = 3, {}
    nomes = ordem_de_leitura(projeto, list(relatorios))
    for nr in nomes:
        df, formatos = relatorios[nr]
        r = projeto["relatorios"][nr]
        if not cfg._lista(r.get("agrupar_por")) and len(df) == 1:          # o resumo vira cartões de KPI
            lv.faixa(ws, linha, (r.get("titulo") or _legivel(nr)).upper(), 9)
            cols = [col for col in df.columns if col in formatos][:8]
            for k, col in enumerate(cols):          # cartões de 2 colunas, 4 por fileira (cabe R$ 17 milhões)
                lin, cj = linha + 1 + (k // 4) * 2, (k % 4) * 2
                ws.set_row(lin, 22)
                ws.set_row(lin + 1, 40)
                ws.merge_range(lin, cj, lin, cj + 1, _legivel(col), lv.fmt("texto", bold=True, bg_color=AZUL_CLARO,
                                                                            font_color=NAVY, align="center"))
                v = _num(df.iloc[0][col])
                fmt = lv.fmt(formatos.get(col, "decimal"), bold=True, font_size=16, font_color=NAVY, align="center")
                ws.merge_range(lin + 1, cj, lin + 1, cj + 1, "", fmt)
                ws.write_number(lin + 1, cj, v, fmt) if v is not None else ws.write_blank(lin + 1, cj, None, fmt)
            achados["resumo"] = (df, formatos)
            linha += 2 + 2 * ((len(cols) + 3) // 4) + 1
            continue
        titulo = r.get("titulo") or _legivel(nr)
        lv.faixa(ws, linha, titulo.upper(), 9)
        if r.get("descricao"):
            ws.merge_range(linha + 1, 0, linha + 1, 8, r["descricao"], lv.nota)
            linha += 1
        # coordenadas e códigos servem ao mapa e ao Power BI; para leitura, são ruído
        mostrar = df.drop(columns=[x for x in ("latitude", "longitude", "codigo_ibge") if x in df]).head(MAX_LINHAS_BLOCO).copy()
        for col in mostrar.columns:
            if col not in formatos and not pd.api.types.is_numeric_dtype(mostrar[col]):
                mostrar[col] = mostrar[col].astype(object).where(mostrar[col].notna(), "Não informado")
        tipos = {}
        for col in mostrar.columns:
            if col in formatos:
                tipos[_legivel(col)] = formatos[col]
        mostrar.columns = [_legivel(col) for col in mostrar.columns]
        linha = lv.tabela(ws, linha + 1, mostrar, tipos)
        if len(df) > MAX_LINHAS_BLOCO:
            ws.write(linha - 1, 0, f"(mostrando {MAX_LINHAS_BLOCO} de {len(df)} linhas)", lv.nota)
            linha += 1
        achados[nr] = (df, formatos)
    abc = _curva_abc(c)
    if abc is not None:
        df_abc, dimensao, medida = abc
        lv.faixa(ws, linha, f"CURVA ABC — {_legivel(dimensao).upper()} POR {_legivel(medida).upper()}", 9)
        linha = lv.tabela(ws, linha + 1, df_abc, {"Itens": "inteiro", "% dos itens": "percentual",
                                                  _legivel(medida): "moeda", f"% do {_legivel(medida).lower()}": "percentual"}, {
            "Classe": "A: os itens que somam os primeiros 80% · B: até 95% · C: o resto."})
        achados["abc"] = abc
    return achados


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
        serie = df.groupby(por[0])[medida].sum().sort_values(ascending=False)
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
    unificadas = int(qualidade["Grafias unificadas"].sum())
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
    mod = [f"✅ Star schema com {len(c['fatos'])} fato(s) e {len(c['dims'])} dimensão(ões), pronto para o Power BI."]
    ruins = [x for x in ligacoes if x[COL_NAO_INFORMADO]]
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
    for titulo, cor, frases in (("QUALIDADE DOS DADOS", "#E7F3FF", qual), ("NEGÓCIO", VERDE_CLARO, neg or
                                ["💡 Os relatórios do projeto estão na aba 8."]), ("MODELO (STAR SCHEMA)", LILAS, mod)):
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
                           "O que foi feito": "Separadas na quarentena, com o motivo (aba 4)", "Antes (exemplo)": "ver aba 4",
                           "Depois": "fora dos números", "Quanto": f"{br_int(r['quarentena'])} linha(s)"})
        pessoais = [col for col, cc2 in (t.get("colunas") or {}).items() if _pessoal(col, (cc2 or {}).get("tipo"))]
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
              ("Na quarentena", sum(r["quarentena"] for r in tab)), ("Linhas na análise", capa["na_analise"]),
              ("Grafias unificadas", len(dp)), ("Arquivos repetidos ignorados", sum(len(r.get("copias", [])) for r in tab))]
    for i, (k, v) in enumerate(resumo, start=1):
        ws.merge_range(fim + i, 0, fim + i, 2, k, lv.fmt("texto", bold=True, zebra=i % 2 == 0))
        ws.write_number(fim + i, 3, float(v), lv.fmt("inteiro", zebra=i % 2 == 0))


def _valor(v, formato):
    """Número para frase, no formato brasileiro: R$ 1.234,56 · 37,7% · 1.234 · 12,3."""
    if formato == "moeda":
        return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if formato == "percentual":
        return f"{100 * v:.1f}%".replace(".", ",")
    if formato == "inteiro":
        return f"{v:,.0f}".replace(",", ".")
    return f"{v:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")


def br_int(v):
    return f"{int(v):,}".replace(",", ".")


def _glossario(lv, com_ml=False):
    ws = lv.aba("11. Glossário", "GLOSSÁRIO (INGLÊS ↔ PORTUGUÊS)", "Os termos técnicos do relatório, explicados. "
                "Clique em 'Onde aparece' para ir à aba.", 6, [5, 26, 28, 16, 70, 18])
    # termo de ML só entra se a aba 12 existe (senão o link "Onde aparece" levaria a uma aba que não há)
    linhas = sorted((g for g in GLOSSARIO if com_ml or g[4] != ABA_ML), key=lambda g: g[0].lower())
    ws.set_row(3, 32)
    for j, nome in enumerate(["#", "Inglês", "Português", "Categoria", "O que é", "Onde aparece"]):
        ws.write(3, j, nome, lv.cab)
    for i, (en, pt, cat, defi, aba) in enumerate(linhas, start=1):
        z = i % 2 == 0
        ws.write_number(3 + i, 0, i, lv.fmt("inteiro", z))
        ws.write(3 + i, 1, en, lv.fmt("texto", z, font_name="Courier New", bg_color=CINZA))
        ws.write(3 + i, 2, pt, lv.fmt("texto", z, bold=True))
        ws.write(3 + i, 3, cat, lv.fmt("texto", z))
        ws.write(3 + i, 4, defi, lv.fmt("texto", z))
        ws.write_url(3 + i, 5, f"internal:'{aba}'!A1", lv.fmt("texto", z, font_color="#0563C1", underline=1), aba)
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
        num = FORMATO_EXCEL["moeda"] if tipo == "moeda" else ("0%" if tipo == "percentual" else "#,##0.00")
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
    g.set_y_axis({"reverse": True, "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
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
        g.set_y_axis({"reverse": True, "num_font": {"name": FONTE_GRAFICO, "size": 9, "color": CINZA_TEXTO},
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
    destaques = {(i, "Por que ficou de fora"): {"bold": True, "font_color": "#B7791F"}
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
    contexto: nome, projeto, resultado, silver, quarentenas, qualidade, de_paras, dims, fatos,
              calendario, relatorios  (tudo o que a esteira já calculou)
    """
    # o desenho interativo do star schema (HTML) vai junto, na mesma pasta; se falhar, o Excel sai assim mesmo
    nome_html = f"{contexto['nome']}_star_schema.html"
    try:
        escrever_star_schema_html(contexto, Path(caminho).parent / nome_html)
        contexto = {**contexto, "_star_html": nome_html}
    except Exception as erro:  # noqa: BLE001
        contexto["resultado"]["aviso_star_schema"] = f"{type(erro).__name__}: {erro}"
    # ML explicativo: só quando o projeto declara 'ml: {alvo: ...}'. Erro vira aviso na aba, nunca derruba o relatório
    ml_cfg = contexto["projeto"].get("ml")
    # LAKE_ML=0 desliga o ML (os testes gerais fazem isso: ficam rápidos e não dependem dele)
    if ml_cfg and os.environ.get("LAKE_ML", "1") != "0":
        try:
            # importado só aqui: sem o scikit-learn instalado, o resto do lake funciona e só a aba 12 avisa
            from motor_lake import ml_explicativo
            SemML = ml_explicativo.SemML
            executar_ml = ml_explicativo.executar
        except ImportError as erro:
            SemML, executar_ml = None, None
            resultado_ml = {"erro": f"falta instalar a biblioteca de ML ({erro.name}). No PowerShell, com o (.venv) "
                                    "ativo: pip install scikit-learn", "alvo": ml_cfg.get("alvo")}
        try:
            if executar_ml:
                resultado_ml = executar_ml(contexto, moeda_alvo=_moeda(ml_cfg["alvo"], contexto["projeto"]))
        except Exception as erro:  # noqa: BLE001
            if SemML and isinstance(erro, SemML):
                resultado_ml = {"erro": str(erro), "alvo": ml_cfg.get("alvo")}
            else:
                resultado_ml = {"erro": f"erro inesperado ({type(erro).__name__}: {erro})", "alvo": ml_cfg.get("alvo")}
        contexto = {**contexto, "_ml": resultado_ml}
        contexto["resultado"]["ml"] = {k: resultado_ml.get(k) for k in ("alvo", "titulo", "frase", "erro")}
    lv = Livro(caminho)
    capa = _capa(lv, contexto)
    qualidade = _qualidade(lv, contexto)
    _descritiva(lv, contexto)
    anomalias = _anomalias(lv, contexto, capa)
    pares = _correlacoes(lv, contexto)
    _distribuicoes(lv, contexto)
    ligacoes = _star_schema(lv, contexto)
    negocio = _negocio(lv, contexto)
    _insights(lv, contexto, capa, qualidade, anomalias, pares, ligacoes, negocio)
    _limpeza(lv, contexto, capa)
    _glossario(lv, com_ml=bool(contexto.get("_ml")))
    if contexto.get("_ml"):
        _ml(lv, contexto)
    lv.wb.worksheets()[0].activate()
    lv.salvar()
    return caminho
