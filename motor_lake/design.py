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
LARANJA = "#B85518"  # contraste AA sobre branco (laranja antigo: 2,97:1)
ROXO = "#7C5CBF"
CINZA_FUNDO = "#F2F2F2"
CINZA_TEXTO = "#595959"
TEXTO = "#262626"
BORDA = "#D9D9D9"
BRANCO = "#FFFFFF"
VERDE, VERDE_CLARO = "#4A7029", "#E2EFDA"
AMBAR, AMBAR_CLARO = "#7A5C00", "#FFF2CC"
VERMELHO, VERMELHO_CLARO = "#C00000", "#FCE4E4"
# Paleta categórica acessível (contraste + daltonismo); a mesma categoria
# mantém a mesma cor em todo o relatório (ver motor_lake/dashboards.py).
SERIE_GRAFICO = ["#2E75B6", "#B85518", "#0F766E", "#7C5CBF", "#C0504D",
                 "#548235", "#B04A78", "#8C6D31", "#1F7A8C", "#6B7280"]

FONTE = "Calibri"

# Formatos pt-BR explícitos: o código de localidade 416 (português/Brasil)
# força milhar com ponto e decimal com vírgula em Excel e LibreOffice,
# em qualquer idioma de instalação.
# O prefixo [$-416] fixa o locale pt-BR: milhar com ponto e decimal com
# vírgula em Excel e LibreOffice, qualquer que seja o idioma instalado.
# (Os tokens do formato são universais: "," = milhar, "." = decimal.)
class _FormatoExcel(dict):
    """Formatos com o símbolo da moeda do projeto (regional.moeda).

    Projeto em USD/EUR saía com "R$" em todo Excel: o símbolo vem do
    ContextVar definido no início da rodada (padrão histórico: R$).
    """

    def _com_simbolo(self, nome, formato):
        if nome in ("moeda", "moeda0"):
            from motor_lake import config as cfg
            return formato.replace('"R$"', f'"{cfg.simbolo_atual()}"')
        return formato

    def __getitem__(self, nome):
        return self._com_simbolo(nome, super().__getitem__(nome))

    def get(self, nome, padrao=None):
        if nome in self:
            return self[nome]
        return padrao

    def items(self):
        return [(nome, self[nome]) for nome in self.keys()]


FORMATO_EXCEL = _FormatoExcel({
    "moeda": '[$-416]"R$" #,##0.00',
    "moeda0": '[$-416]"R$" #,##0',
    "percentual": "0.0%",  # sem prefixo de locale: visualizador do celular lia 100% como 1%
    "percentual0": "0%",
    "inteiro": "[$-416]#,##0",
    "decimal": "[$-416]#,##0.0",
    "decimal2": "[$-416]#,##0.00",
    "data": "dd/mm/yyyy",
    "ano": "0",
})

# Ano, código e ID são identificadores, não quantidades: nunca ganham
# separador de milhar ("2003", nunca "2.003"). Só medida de quantidade ganha.
_PARTES_IDENTIFICADOR = {"ano", "year", "temporada", "season", "codigo", "cod", "id", "sk", "chave",
                         "cep", "cpf", "cnpj", "telefone", "numero_documento"}


def eh_identificador(nome_coluna) -> bool:
    """True para ano/código/ID (pelo nome técnico ou pelo rótulo exibido)."""
    texto = str(nome_coluna or "").strip().lower()
    texto = texto.translate(str.maketrans("áàâãéêíóôõúç", "aaaaeeiooouc"))
    partes = [p for p in re.split(r"[^a-z0-9]+", texto) if p]
    if not partes:
        return False
    if partes[0] in _PARTES_IDENTIFICADOR or partes[-1] in {"id", "codigo", "cod"}:
        return True
    return texto in {"ano", "year", "codigo", "id"}


def tipo_sem_milhar(nome_coluna, tipo):
    """Formato seguro: identificador sempre sem milhar, mesmo se pedirem decimal."""
    if eh_identificador(nome_coluna) and tipo not in (None, "texto", "data", "ano"):
        return "ano"  # formato "0": inteiro puro, sem separador
    return tipo


def texto_numero_ptbr(valor, formato) -> str:
    """O número como ele aparece na célula formatada (pt-BR).

    Serve para medir a largura da coluna pelo texto FORMATADO: medir
    pelo valor cru ("13491645.95", 11) subdimensionava a coluna de
    moeda e "R$ 13.491.645,95" (16) saía da célula / virava ###.
    """
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return str(valor)
    if formato in ("moeda", "moeda0"):
        from motor_lake import config as cfg
        casas = 2 if formato == "moeda" else 0
        corpo = f"{abs(numero):,.{casas}f}".replace(",", "X") \
            .replace(".", ",").replace("X", ".")
        return f"{'-' if numero < 0 else ''}{cfg.simbolo_atual()} {corpo}"
    if formato in ("percentual", "percentual0"):
        casas = 1 if formato == "percentual" else 0
        return f"{numero * 100:.{casas}f}".replace(".", ",") + "%"
    if formato == "ano":
        return f"{numero:.0f}"
    casas = {"inteiro": 0, "decimal": 1, "decimal2": 2}.get(formato, 2)
    return f"{numero:,.{casas}f}".replace(",", "X") \
        .replace(".", ",").replace("X", ".")


def largura_coluna_numero(valores, formato, *, minima=13, maxima=42,
                          fator_fonte=1.0) -> float:
    """Largura (unidades Excel) p/ o maior número formatado caber inteiro."""
    maior = 0
    for valor in valores:
        if valor is None:
            continue
        try:
            if valor != valor:  # NaN
                continue
        except Exception:  # noqa: BLE001 - valor exótico: mede pelo texto
            pass
        maior = max(maior, len(texto_numero_ptbr(valor, formato)))
    return min(max((maior + 2) * fator_fonte, minima), maxima)


ROTULOS_ESPECIAIS = {
    "ano_mes": "Ano-mês", "uf": "UF", "evento_principal": "Evento",
    "data": "Data", "ano": "Ano", "mes": "Mês", "nome_mes": "Mês",
    "semestre": "Semestre", "bimestre": "Bimestre",
    "quadrimestre": "Quadrimestre", "quinzena": "Quinzena",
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
    if isinstance(valor, float) and valor in (float("inf"), float("-inf")):
        return "Não informado"
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)  # ano 2019.0 lê-se 2019, nunca "2019.0"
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
    try:
        nota = float(nota)
    except (TypeError, ValueError):
        nota = float("nan")
    if nota != nota:  # sem nota não é "corrija a fonte": é sem avaliação
        return "●", "sem avaliação de qualidade", AMBAR, AMBAR_CLARO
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
    titulo = str(titulo_impressao or "Plataforma de Dados").replace("&", "&&")
    ws.set_header(f"&L&\"{FONTE},Bold\"&10&K{NAVY[1:]}{titulo}")
    ws.set_footer(f"&L&\"{FONTE}\"&9&K{CINZA_TEXTO[1:]}Plataforma de Dados"
                  f"&C&\"{FONTE}\"&9&K{CINZA_TEXTO[1:]}Relatório analítico"
                  f"&R&\"{FONTE}\"&9&K{CINZA_TEXTO[1:]}Página &P de &N")
