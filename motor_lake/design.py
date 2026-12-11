"""Design system único dos relatórios Excel (padrão diretoria).

Uma identidade só para todos os arquivos entregues: paleta sóbria,
formatos brasileiros explícitos (não dependem do idioma de quem abre),
semáforo sempre com ícone + texto (acessível a daltonismo) e linguagem
leiga nos rótulos que o leitor vê.
"""
import re

import pandas as pd

# Paleta institucional única
NAVY = "#1F3864"        # título / cabeçalho
AZUL = "#2E75B6"        # seção
AZUL_CLARO = "#D9E2F3"  # apoio
AZUL_SUAVE = "#EDF2FA"  # fundo de cartão
TEAL = "#0F766E"        # destaque secundário (gráficos)
LARANJA = "#E07B39"
ROXO = "#7C5CBF"
CINZA_FUNDO = "#F2F2F2"
CINZA_TEXTO = "#595959"
TEXTO = "#262626"
BORDA = "#D9D9D9"
BRANCO = "#FFFFFF"
VERDE, VERDE_CLARO = "#548235", "#E2EFDA"
AMBAR, AMBAR_CLARO = "#BF8F00", "#FFF2CC"
VERMELHO, VERMELHO_CLARO = "#C00000", "#FCE4E4"
# Paleta categórica acessível (contraste + daltonismo); a mesma categoria
# mantém a mesma cor em todo o relatório (ver motor_lake/dashboards.py).
SERIE_GRAFICO = ["#2E75B6", "#E07B39", "#0F766E", "#7C5CBF", "#C0504D",
                 "#548235", "#C55A8A", "#8C6D31", "#1F7A8C", "#6B7280"]

FONTE = "Calibri"

# Formatos pt-BR explícitos: o código de localidade 416 (português/Brasil)
# força milhar com ponto e decimal com vírgula em Excel e LibreOffice,
# em qualquer idioma de instalação.
# O prefixo [$-416] fixa o locale pt-BR: milhar com ponto e decimal com
# vírgula em Excel e LibreOffice, qualquer que seja o idioma instalado.
# (Os tokens do formato são universais: "," = milhar, "." = decimal.)
FORMATO_EXCEL = {
    "moeda": '[$-416]"R$" #,##0.00',
    "moeda0": '[$-416]"R$" #,##0',
    "percentual": "[$-416]0.0%",
    "percentual0": "[$-416]0%",
    "inteiro": "[$-416]#,##0",
    "decimal": "[$-416]#,##0.0",
    "decimal2": "[$-416]#,##0.00",
    "data": "dd/mm/yyyy",
    "ano": "0",
}

ROTULOS_ESPECIAIS = {
    "ano_mes": "Ano-mês", "uf": "UF", "evento_principal": "Evento",
    "data": "Data", "ano": "Ano", "mes": "Mês", "nome_mes": "Mês",
    "trimestre": "Trimestre", "dia": "Dia",
}


def nome_exibicao(projeto, nome_tecnico):
    """Nome que o leitor vê: 'nome_exibicao' do YAML > descrição curta > nome legível."""
    if isinstance(projeto, dict):
        if projeto.get("nome_exibicao"):
            return str(projeto["nome_exibicao"])
        descricao = str(projeto.get("descricao") or "")
        # descrição curta serve de título; descrição longa vira subtítulo
        if descricao and len(descricao) <= 60:
            return descricao
    from motor_lake.painel import titulo_legivel
    return titulo_legivel(nome_tecnico)


def rotulo_valor(valor):
    """Valor de grupo para leitura humana: vazio/NaN vira 'Não informado'."""
    if valor is None:
        return "Não informado"
    try:
        if pd.isna(valor):
            return "Não informado"
    except (TypeError, ValueError):
        pass
    texto = str(valor).strip()
    if texto.lower() in {"nan", "none", "nat", "<na>", ""}:
        return "Não informado"
    if texto.lower() == "true":
        return "Sim"
    if texto.lower() == "false":
        return "Não"
    return texto


def filtro_legivel(filtro):
    """'status == 'Entregue'' -> 'Status igual a Entregue' (linguagem de leitor)."""
    if not filtro:
        return ""
    from motor_lake.painel import titulo_legivel
    texto = str(filtro)
    texto = re.sub(r"['\"]([^'\"]+)['\"]", r"\1", texto)
    texto = texto.replace("!=", " diferente de ").replace(">=", " maior ou igual a ")
    texto = texto.replace("<=", " menor ou igual a ").replace("==", " igual a ")
    texto = texto.replace(">", " maior que ").replace("<", " menor que ")
    texto = re.sub(r"\band\b", "e", texto)
    texto = re.sub(r"\bor\b", "ou", texto)
    # primeiro identificador (coluna) vira rótulo legível
    texto = re.sub(r"^\s*([a-zA-Z_][\w.]*)",
                   lambda m: titulo_legivel(m.group(1).rsplit(".", 1)[-1]), texto)
    return re.sub(r"\s+", " ", texto).strip()


def semaforo(nota, limiar_verde=90, limiar_ambar=75):
    """(ícone, texto, cor, cor_fundo) — nunca cor sozinha."""
    if nota >= limiar_verde:
        return "●", "dá para decidir", VERDE, VERDE_CLARO
    if nota >= limiar_ambar:
        return "●", "decida sabendo do buraco", AMBAR, AMBAR_CLARO
    return "●", "corrija a fonte antes de decidir", VERMELHO, VERMELHO_CLARO


def configurar_pagina(ws, titulo_impressao=None, repetir_linhas=(0, 1)):
    """Impressão profissional: A4 paisagem, cabe na largura, rodapé com página."""
    ws.hide_gridlines(2)
    ws.set_landscape()
    ws.set_paper(9)  # A4
    ws.fit_to_pages(1, 0)
    ws.set_margins(0.35, 0.35, 0.5, 0.5)
    if repetir_linhas:
        ws.repeat_rows(*repetir_linhas)
    ws.set_header(f"&L&\"{FONTE},Bold\"&10&K{NAVY[1:]}{titulo_impressao or 'Plataforma de Dados'}")
    ws.set_footer(f"&L&\"{FONTE}\"&9&K{CINZA_TEXTO[1:]}Plataforma de Dados"
                  f"&C&\"{FONTE}\"&9&K{CINZA_TEXTO[1:]}Relatório analítico"
                  f"&R&\"{FONTE}\"&9&K{CINZA_TEXTO[1:]}Página &P de &N")
