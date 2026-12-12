"""Dicionário DAX completo de cada projeto, gerado do modelo publicado.

Princípio anti-adivinhação: só entra como medida OFICIAL o que o modelo
publicado suporta (tabela/coluna declarada e presente). Medida que depende
de regra de negócio não declarada (meta, tabela de previsão) sai marcada
como SUGESTÃO a confirmar, nunca como oficial, e fica fora do arquivo .dax
de colar.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pandas as pd

from motor_lake import config as cfg

FAMILIAS = [
    "Base", "Participação e concentração", "Tempo", "Comparativos e metas",
    "Dimensões", "Fluxo (entrada e saída)", "Qualidade", "Machine Learning",
]

# palavras que indicam medida de média (somar não faz sentido)
_MEDIA = re.compile(r"(^|_)(nota|nps|csat|satisfacao|media|tempo|horas|minutos|dias|preco|taxa|pct|percentual|idade|avaliacao)(_|$)")
_MOEDA = re.compile(r"(valor|receita|faturamento|preco|custo|lucro|desconto|frete|salario|total|mrr|ticket)")
_PESSOAL = {"nome", "email", "e_mail", "cpf", "telefone", "celular", "endereco", "rg", "whatsapp"}


def _legivel(nome: str) -> str:
    texto = str(nome).replace("_", " ").strip()
    return texto[:1].upper() + texto[1:] if texto else texto


def _tab(tabela: str) -> str:
    """Nome de tabela DAX: apóstrofo interno é dobrado ('d''loja')."""
    return "'" + str(tabela).replace("'", "''") + "'"


def _col(coluna: str) -> str:
    """Nome de coluna DAX: ']' interno é dobrado ([valor]]total])."""
    return "[" + str(coluna).replace("]", "]]") + "]"


def _ref(tabela: str, coluna: str) -> str:
    return f"{_tab(tabela)}{_col(coluna)}"


def _mref(nome_medida: str) -> str:
    return _col(nome_medida)


def _nome_seguro(nome: str) -> str:
    """Nome de medida sem caracteres que quebram a referência [nome]."""
    texto = re.sub(r"[\[\]\r\n]+", " ", str(nome))
    return re.sub(r"\s+", " ", texto).strip() or "Medida"


def _formato(coluna: str, padrao: str = "Número") -> str:
    if _MOEDA.search(coluna):
        return "Moeda (R$)"
    if re.search(r"(pct|percentual|taxa|participacao)", coluna):
        return "Percentual"
    return padrao


def _colunas(df) -> list[str]:
    if df is None:
        return []
    if isinstance(df, (list, tuple)):
        return [str(c) for c in df]
    return [str(c) for c in df.columns]


def _numerica(df, coluna: str) -> bool:
    if df is None or isinstance(df, (list, tuple)) or coluna not in df:
        return True  # sem o dado na mão (SQL), vale a declaração da medida
    return bool(pd.api.types.is_numeric_dtype(df[coluna]))


def _persona(familia: str, nome: str, personas: dict | None = None) -> str:
    """Quem pede esta medida na reunião: persona dona da pergunta.

    Os rótulos são do PROJETO (``analise.personas: {gerencia: ..., fluxo: ...}``):
    cada negócio chama suas áreas do seu jeito. Sem declarar, usa nomes
    genéricos — nunca presume que é comércio ou RH.
    """
    personas = personas or {}
    texto = nome.lower()
    if familia == "Fluxo (entrada e saída)" or any(
            p in texto for p in ("turnover", "rotatividade", "admitid", "demitid", "quadro")):
        return personas.get("fluxo") or "Gestão"
    if familia == "Qualidade" or texto.startswith(("linhas", "membros", "% sem", "% vazio", "duplicadas")):
        return "Operação"
    if any(p in texto for p in ("margem", "meta", "atingimento", "acumulado", "ytd", "ano fiscal")):
        return "Financeiro"
    if familia in ("Participação e concentração",) or any(
            p in texto for p in ("ranking", "top 5", "ticket", "oportunidade", "maior ", "menor ")):
        return personas.get("gerencia") or "Gerência"
    if familia in ("Tempo", "Machine Learning", "Comparativos e metas"):
        return "Diretoria"
    return "Diretoria"


class _Catalogo:
    def __init__(self, projeto_nome: str, reservados=(), personas=None):
        self.projeto = projeto_nome
        self.personas = personas or {}
        self.medidas: list[dict] = []
        # medida não pode colidir com outra medida nem com nome de coluna/tabela
        self._nomes: set[str] = {str(r).strip().lower() for r in reservados if str(r).strip()}

    def add(self, familia, nome, dax, responde, formato="Número", dependencias="",
            exemplo="", armadilha="", status="oficial", tabela=""):
        nome = _nome_seguro(nome)
        # o DAX nasce com o nome original; se ele foi saneado, acompanha
        if not dax.startswith(f"{nome} =") and " = " in dax and not dax.startswith("//"):
            dax = nome + dax[dax.index(" = "):]
        base, nome_final, n = nome, nome, 2
        while nome_final.lower() in self._nomes:
            nome_final = f"{base} ({n})"
            n += 1
        self._nomes.add(nome_final.lower())
        # o nome técnico dentro do DAX acompanha o nome final (sem duplicar)
        if nome_final != nome and dax.startswith(f"{nome} ="):
            dax = nome_final + dax[len(nome):]
        self.medidas.append({
            "familia": familia, "nome": nome_final, "nome_leigo": nome_final,
            "dax": dax, "responde": responde, "formato": formato,
            "dependencias": dependencias, "exemplo": exemplo,
            "armadilha": armadilha, "status": status, "tabela": tabela,
            "persona": _persona(familia, nome_final, self.personas),
        })
        return nome_final


def _calendario_confiavel(calendario, projeto) -> tuple[bool, str]:
    """Time intelligence oficial só com calendário contínuo e comprovado.

    DataFrame: confere unicidade e continuidade diária. Lista de colunas
    (SQL, sem o dado na mão): só vale se o relacionamento fato-calendário
    foi declarado no modelo; sem prova, vira sugestão, nunca oficial.
    """
    if calendario is None or not _colunas(calendario):
        return False, "sem tabela de calendário no modelo"
    if isinstance(calendario, (list, tuple)):
        if (projeto.get("modelo") or {}).get("calendario_relacionado"):
            return True, ""
        return False, "calendário sem relacionamento declarado com o fato"
    if "data" not in calendario or len(calendario) == 0:
        return False, "calendário sem coluna de data"
    datas = pd.to_datetime(calendario["data"], errors="coerce").dropna()
    if len(datas) != len(calendario) or datas.duplicated().any():
        return False, "calendário com data vazia ou duplicada"
    ordenadas = datas.sort_values()
    if len(ordenadas) > 1 and (ordenadas.diff().dropna() != pd.Timedelta(days=1)).any():
        return False, "calendário com buracos (dias faltando)"
    return True, ""


def _fim_ano_fiscal(projeto) -> str | None:
    bruto = ((projeto.get("analise") or {}).get("ano_fiscal_fim")
             or (projeto.get("modelo") or {}).get("ano_fiscal_fim"))
    if not bruto:
        return None
    texto = str(bruto).strip()
    if re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", texto):
        mes, dia = int(texto[:2]), int(texto[3:])
        # 02-29/02-30/04-31 não existem todo ano: DATESYTD recusaria a medida
        if dia <= (28 if mes == 2 else 30 if mes in (4, 6, 9, 11) else 31):
            return texto
    return None


def montar_catalogo(nome, projeto, dims, fatos, calendario=None, silver=None, ml=None):
    """Catálogo DAX do modelo publicado (fato/dimensões/calendário)."""
    projeto = projeto or {}
    modelo_cfg = projeto.get("modelo") or {}
    fatos_cfg = modelo_cfg.get("fatos") or {}
    dims_cfg = modelo_cfg.get("dimensoes") or {}
    dims, fatos = dims or {}, fatos or {}
    tem_cal, motivo_cal = _calendario_confiavel(calendario, projeto)
    fim_fiscal = _fim_ano_fiscal(projeto)
    reservados = [c for df in {**dims, **fatos}.values() for c in _colunas(df)]
    reservados += list(dims) + list(fatos)
    cat = _Catalogo(nome, reservados, (projeto.get("analise") or {}).get("personas"))
    analise_cfg = projeto.get("analise") if isinstance(projeto.get("analise"), dict) else {}
    dax_cfg = analise_cfg.get("dax") if isinstance(analise_cfg.get("dax"), dict) else {}
    limite_bruto = dax_cfg.get("limite_rankings_por_fato")
    limite_rankings = limite_bruto if isinstance(limite_bruto, int) \
        and not isinstance(limite_bruto, bool) and limite_bruto >= 0 else 36
    principais: dict[str, str] = {}  # fato -> nome da medida principal
    somas_por_fato: dict[str, list[str]] = {}

    for nf, df in fatos.items():
        fcfg = fatos_cfg.get(nf) or {}
        cols = _colunas(df)
        declaradas = cfg.normalizar_medidas(fcfg.get("medidas"))
        medidas = [m for m in declaradas if m in cols and _numerica(df, m)]
        rotulo = _legivel(nf.removeprefix("fato_"))
        nome_linhas = cat.add(
            "Base", f"Linhas {rotulo}", f"Linhas {rotulo} = COUNTROWS({_tab(nf)})",
            f"Quantos registros de {rotulo.lower()} existem no recorte escolhido.",
            "Inteiro", nf, "Cartão com o total; confira contra o relatório completo.",
            "Respeita todos os filtros da página: é o denominador das participações.", tabela=nf)
        principais[nf] = nome_linhas
        somas_por_fato[nf] = []
        for m in medidas:
            leg = _legivel(m)
            soma = cat.add(
                "Base", f"Total {leg} ({rotulo})", f"Total {leg} ({rotulo}) = SUM({_ref(nf, m)})",
                f"Quanto {leg.lower()} soma no recorte escolhido.", _formato(m), _ref(nf, m),
                f"Cartão ou barra por dimensão: onde {leg.lower()} se concentra.",
                "Somar média/nota/preço não tem sentido: para essas, use a medida de média.", tabela=nf)
            cat.add(
                "Base", f"Média {leg} ({rotulo})", f"Média {leg} ({rotulo}) = AVERAGE({_ref(nf, m)})",
                f"Valor típico de {leg.lower()} por linha, no recorte escolhido.", _formato(m), _ref(nf, m),
                "Compare a média entre categorias para achar onde o valor por linha é maior.",
                "Média simples por linha do fato; confira o grão antes de comparar.", tabela=nf)
            cat.add(
                "Base", f"Menor {leg} ({rotulo})", f"Menor {leg} ({rotulo}) = MIN({_ref(nf, m)})",
                f"O menor {leg.lower()} encontrado no recorte.", _formato(m), _ref(nf, m),
                "Acha o piso: valor zerado ou negativo aqui costuma ser erro de origem.",
                "Um único registro errado derruba o mínimo: confira no relatório de erros.", tabela=nf)
            cat.add(
                "Base", f"Maior {leg} ({rotulo})", f"Maior {leg} ({rotulo}) = MAX({_ref(nf, m)})",
                f"O maior {leg.lower()} encontrado no recorte.", _formato(m), _ref(nf, m),
                "Acha o teto: valor gigante aqui pode ser erro de digitação na origem.",
                "Um único registro errado infla o máximo: confira no relatório de erros.", tabela=nf)
            cat.add(
                "Base", f"Valores preenchidos {leg} ({rotulo})",
                f"Valores preenchidos {leg} ({rotulo}) = COUNT({_ref(nf, m)})",
                f"Em quantas linhas {leg.lower()} veio preenchido.", "Inteiro", _ref(nf, m),
                "Compare com Linhas para enxergar buraco de preenchimento.",
                "COUNT ignora vazio; COUNTROWS conta a linha mesmo vazia.", tabela=nf)
            if declaradas.get(m) == "soma" and not _MEDIA.search(m):
                somas_por_fato[nf].append(soma)
                if principais[nf] == nome_linhas:
                    # a primeira medida de soma declarada é a principal do fato
                    principais[nf] = soma
        # distintos do grão (ex.: pedidos distintos)
        for g in cfg._lista(fcfg.get("grao")):
            if g in cols:
                cat.add(
                    "Base", f"{_legivel(g)} distintos ({rotulo})",
                    f"{_legivel(g)} distintos ({rotulo}) = DISTINCTCOUNT({_ref(nf, g)})",
                    f"Quantos {_legivel(g).lower()} diferentes existem, sem contar repetido.",
                    "Inteiro", _ref(nf, g), "Base da média por registro distinto: total dividido pela quantidade distinta.",
                    "DISTINCTCOUNT conta o vazio como um valor; trate nulos na origem.", tabela=nf)
        # participação / concentração / ranking de TODAS as medidas de soma
        # (máximo que o modelo suporta, com teto anti-explosão configurável)
        principal = principais[nf]
        alvos = somas_por_fato[nf][:12] or [principal]
        for alvo in alvos:
            cat.add(
                "Participação e concentração", f"% do total {alvo}",
                f"% do total {alvo} = DIVIDE({_mref(alvo)}, CALCULATE({_mref(alvo)}, REMOVEFILTERS()))",
                "Que fatia do total geral o recorte representa.", "Percentual", alvo,
                "Barra por categoria: quem concentra o resultado.",
                "REMOVEFILTERS ignora todos os filtros, inclusive segmentações; para respeitar a seleção da página, use a versão ALLSELECTED.", tabela=nf)
            cat.add(
                "Participação e concentração", f"% do selecionado {alvo}",
                f"% do selecionado {alvo} = DIVIDE({_mref(alvo)}, CALCULATE({_mref(alvo)}, ALLSELECTED()))",
                "Que fatia o recorte representa dentro do que foi selecionado nos filtros da página.",
                "Percentual", alvo, "Participação que muda quando o leitor filtra o período.",
                "ALLSELECTED respeita segmentações externas e ignora o agrupamento do visual.", tabela=nf)
        atributos_ranking = []
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd not in dims:
                continue
            for atributo in _colunas(dims[nd])[1:]:
                if set(atributo.lower().split("_")) & _PESSOAL:
                    continue
                if not isinstance(dims[nd], (list, tuple)) and dims[nd][atributo].nunique(dropna=True) > 60:
                    continue
                atributos_ranking.append((nd, atributo))
        pares = [(alvo, nd, atributo) for alvo in alvos[:6]
                 for nd, atributo in atributos_ranking][:limite_rankings]
        for alvo, nd, atributo in pares:
            cat.add(
                "Participação e concentração", f"Ranking {alvo} por {_legivel(atributo)}",
                f"Ranking {alvo} por {_legivel(atributo)} = RANKX(ALLSELECTED({_ref(nd, atributo)}), {_mref(alvo)}, , DESC, Dense)",
                f"Posição de cada {_legivel(atributo).lower()} no ranking de {alvo.lower()} (1 = maior).",
                "Inteiro", f"{alvo}; {_ref(nd, atributo)}",
                f"Tabela ordenada por {_legivel(atributo).lower()} com a posição ao lado.",
                "Empate recebe a mesma posição (Dense); sem o atributo no visual, o ranking perde o sentido.", tabela=nf)
            cat.add(
                "Participação e concentração", f"Top 5 {alvo} por {_legivel(atributo)}",
                f"Top 5 {alvo} por {_legivel(atributo)} = CALCULATE({_mref(alvo)}, TOPN(5, ALLSELECTED({_ref(nd, atributo)}), {_mref(alvo)}, DESC))",
                f"Quanto os 5 maiores {_legivel(atributo).lower()} somam juntos.",
                _formato(alvo), f"{alvo}; {_ref(nd, atributo)}",
                "Cartão de concentração: compare com o total para ver dependência dos líderes.",
                "TOPN pode trazer mais de 5 em caso de empate no corte.", tabela=nf)
        # extremos COM NOME: quem é o maior/menor, não só o valor
        for nd, atributo in atributos_ranking[:12]:
            for rot, ordem, func in (("Maior", "DESC", "MAXX"), ("Menor", "ASC", "MINX")):
                cat.add(
                    "Participação e concentração",
                    f"{rot} {_legivel(atributo)} em {principal} (nome)",
                    f"{rot} {_legivel(atributo)} em {principal} (nome) = {func}(TOPN(1, ALLSELECTED({_ref(nd, atributo)}), {_mref(principal)}, {ordem}), {_ref(nd, atributo)})",
                    f"O nome do {_legivel(atributo).lower()} {'líder' if rot == 'Maior' else 'mais fraco'} em {principal.lower()}.",
                    "Texto", f"{principal}; {_ref(nd, atributo)}",
                    "Cartão com o nome do líder ao lado do valor.",
                    "Empate no topo: o nome mostrado é um dos empatados; confira o ranking completo.", tabela=nf)
        # médias por unidade: por dia, por grão distinto e por dimensão
        if tem_cal:
            cat.add("Base", f"{principal} por dia",
                    f"{principal} por dia = DIVIDE({_mref(principal)}, DISTINCTCOUNT('dim_calendario'[data]))",
                    "Quanto o resultado rende por dia do período selecionado.",
                    _formato(principal), f"{principal}; dim_calendario[data]",
                    "Comparar meses de tamanhos diferentes sem distorcer.",
                    "Conta os dias do calendário no filtro, não só os dias com registro.", tabela=nf)
        for g in cfg._lista(fcfg.get("grao"))[:2]:
            if g in cols:
                cat.add("Base", f"{principal} por {_legivel(g)}",
                        f"{principal} por {_legivel(g)} = DIVIDE({_mref(principal)}, DISTINCTCOUNT({_ref(nf, g)}))",
                        f"Valor médio por {_legivel(g).lower()} distinto.",
                        _formato(principal), f"{principal}; {_ref(nf, g)}",
                        "Cartão com a média ao lado do total.",
                        "DISTINCTCOUNT conta o vazio como um valor; trate nulos na origem.", tabela=nf)
        # tempo: oficial só com calendário confiável E data ativa declarada
        # presente no fato; várias datas sem declarar qual manda = sugestão
        data_ativa = fcfg.get("data")
        colunas_data = [c for c in cols if c == "data" or c.startswith("data_") or c.endswith("_data")]
        motivo_tempo = ""
        if not tem_cal:
            motivo_tempo = motivo_cal
        elif not data_ativa:
            motivo_tempo = ("fato com várias datas e nenhuma declarada como ativa"
                            if len(colunas_data) > 1 else "data ativa do fato não declarada")
        elif data_ativa not in cols and "data" not in cols:
            motivo_tempo = f"data ativa declarada ({data_ativa}) não está no fato publicado"
        if motivo_tempo:
            cat.add("Tempo", f"Medidas de tempo {principal} (sugestão)",
                    f"// SUGESTÃO: {motivo_tempo}. Corrija/declare e rode de novo para gerar "
                    "MTD/QTD/YTD, comparativos e médias móveis oficiais.",
                    "Medidas de tempo não foram geradas como oficiais porque falta prova no modelo.",
                    "Número", motivo_tempo, "Declare a data ativa e um calendário contínuo relacionado ao fato.",
                    "Time intelligence com calendário furado ou data errada devolve número bonito e errado.",
                    status="sugestao", tabela=nf)
        if not motivo_tempo:
            for alvo in dict.fromkeys([principal, nome_linhas] + somas_por_fato[nf][:6]):
                cat.add("Tempo", f"{alvo} no mês (MTD)",
                        f"{alvo} no mês (MTD) = CALCULATE({_mref(alvo)}, DATESMTD('dim_calendario'[data]))",
                        "Acumulado do mês até a data selecionada.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Cartão do mês corrente.", "Exige dim_calendario marcada como tabela de datas.", tabela=nf)
                cat.add("Tempo", f"{alvo} no trimestre (QTD)",
                        f"{alvo} no trimestre (QTD) = CALCULATE({_mref(alvo)}, DATESQTD('dim_calendario'[data]))",
                        "Acumulado do trimestre até a data selecionada.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Acompanhamento trimestral.", "Exige dim_calendario marcada como tabela de datas.", tabela=nf)
                cat.add("Tempo", f"{alvo} no ano (YTD)",
                        f"{alvo} no ano (YTD) = CALCULATE({_mref(alvo)}, DATESYTD('dim_calendario'[data]))",
                        "Acumulado do ano até a data selecionada.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Cartão do ano e base da meta anual.", "Exige dim_calendario marcada como tabela de datas.", tabela=nf)
                if fim_fiscal:
                    cat.add("Tempo", f"{alvo} no ano fiscal (YTD fiscal)",
                            f"{alvo} no ano fiscal (YTD fiscal) = CALCULATE({_mref(alvo)}, DATESYTD('dim_calendario'[data], \"{fim_fiscal}\"))",
                            f"Acumulado do ano fiscal (fecha em {fim_fiscal}) até a data selecionada.",
                            _formato(alvo), f"{alvo}; dim_calendario[data]; ano fiscal declarado",
                            "Cartão do ano fiscal ao lado do ano civil.",
                            "Ano fiscal é regra do projeto: só existe porque foi declarado na configuração.", tabela=nf)
                cat.add("Tempo", f"{alvo} mês anterior",
                        f"{alvo} mês anterior = CALCULATE({_mref(alvo)}, DATEADD('dim_calendario'[data], -1, MONTH))",
                        "O mesmo recorte, um mês atrás, para comparar.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Coluna ao lado do mês atual na tabela mensal.",
                        "DATEADD desloca as datas selecionadas; selecione um mês inteiro para leitura limpa.", tabela=nf)
                cat.add("Tempo", f"{alvo} mesmo mês ano anterior",
                        f"{alvo} mesmo mês ano anterior = CALCULATE({_mref(alvo)}, SAMEPERIODLASTYEAR('dim_calendario'[data]))",
                        "O mesmo período do ano passado, para comparar sem o efeito da sazonalidade.",
                        _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Comparativo ano contra ano no gráfico de linha.",
                        "Sem histórico do ano anterior, retorna vazio — e isso é a resposta certa.", tabela=nf)
                cat.add("Tempo", f"Variação {alvo} vs ano anterior %",
                        f"Variação {alvo} vs ano anterior % = DIVIDE({_mref(alvo)} - {_mref(alvo + ' mesmo mês ano anterior')}, {_mref(alvo + ' mesmo mês ano anterior')})",
                        "Quanto cresceu ou caiu em relação ao mesmo período do ano passado, em %.",
                        "Percentual", f"{alvo}; {alvo} mesmo mês ano anterior",
                        "Cartão com seta de crescimento.", "DIVIDE evita erro quando o ano anterior é zero ou vazio.", tabela=nf)
                for janela in (3, 6, 12):
                    cat.add("Tempo", f"{alvo} média móvel {janela} meses",
                            f"{alvo} média móvel {janela} meses = DIVIDE(CALCULATE({_mref(alvo)}, DATESINPERIOD('dim_calendario'[data], MAX('dim_calendario'[data]), -{janela}, MONTH)), {janela})",
                            f"Média dos últimos {janela} meses: suaviza o sobe-e-desce e mostra a tendência.",
                            _formato(alvo), f"{alvo}; dim_calendario[data]",
                            "Linha tracejada sobre a linha mensal.", "É a média mensal da janela; nos primeiros meses, sem histórico cheio, ela subestima.", tabela=nf)
        # qualidade do fato
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd not in dims:
                continue
            sk = _colunas(dims[nd])[0] if _colunas(dims[nd]) else None
            if sk and sk in cols:
                cat.add("Qualidade", f"% sem {_legivel(nd.removeprefix('dim_'))} ({rotulo})",
                        f"% sem {_legivel(nd.removeprefix('dim_'))} ({rotulo}) = DIVIDE(CALCULATE(COUNTROWS({_tab(nf)}), {_ref(nf, sk)} = -1), COUNTROWS({_tab(nf)}))",
                        "Que fatia das linhas caiu no 'Não informado' por não achar par na dimensão.",
                        "Percentual", _ref(nf, sk), "Semáforo de qualidade: acima de 5%, revisar a origem.",
                        "A linha -1 é o membro 'Não informado' criado pela esteira.", tabela=nf)
        for m in medidas:
            cat.add("Qualidade", f"% vazio { _legivel(m)} ({rotulo})",
                    f"% vazio {_legivel(m)} ({rotulo}) = DIVIDE(COUNTBLANK({_ref(nf, m)}), COUNTROWS({_tab(nf)}))",
                    f"Que fatia das linhas veio sem {_legivel(m).lower()}.", "Percentual", _ref(nf, m),
                    "Completude da coluna no painel de qualidade.",
                    "Vazio não é zero: zero preenchido não entra aqui.", tabela=nf)
        grao = [g for g in cfg._lista(fcfg.get("grao")) if g in cols]
        if len(grao) == 1:
            cat.add("Qualidade", f"Duplicadas do grão ({rotulo})",
                    f"Duplicadas do grão ({rotulo}) = COUNTROWS({_tab(nf)}) - DISTINCTCOUNT({_ref(nf, grao[0])})",
                    "Quantas linhas repetem a mesma chave do grão.", "Inteiro", _ref(nf, grao[0]),
                    "Zero é o esperado; acima disso, investigar duplicidade na origem.",
                    "Só vale para grão de uma coluna; grão composto pede checagem na esteira.", tabela=nf)

    # dimensões: membros e cobertura
    for nd, df in dims.items():
        cols = _colunas(df)
        if not cols:
            continue
        rotulo = _legivel(nd.removeprefix("dim_"))
        cat.add("Dimensões", f"Membros {rotulo}",
                f"Membros {rotulo} = CALCULATE(DISTINCTCOUNT({_ref(nd, cols[0])}), {_ref(nd, cols[0])} <> -1)",
                f"Quantos {rotulo.lower()} diferentes existem no cadastro (sem o 'Não informado').",
                "Inteiro", _ref(nd, cols[0]), "Cartão de tamanho do cadastro.",
                "A linha -1 é o 'Não informado' e fica fora desta contagem.", tabela=nd)

    # metas declaradas (oficial) ou sugestão (não declarada)
    metas = {}
    for fonte in (projeto.get("metas"), (projeto.get("analise") or {}).get("metas")):
        if isinstance(fonte, dict):
            metas.update(fonte)
    nomes_medidas = {m["nome"] for m in cat.medidas}
    for alvo, valor in metas.items():
        numero = valor.get("valor") if isinstance(valor, dict) else valor
        if alvo in nomes_medidas and isinstance(numero, (int, float)) \
                and not isinstance(numero, bool) and numero == numero \
                and abs(numero) != float("inf") and numero >= 0:
            cat.add("Comparativos e metas", f"Meta {alvo}", f"Meta {alvo} = {numero}",
                    "Meta declarada na configuração do projeto.", _formato(alvo), "configuração do projeto",
                    "Linha de meta no gráfico.", "Meta é regra de negócio: só muda com declaração nova.", tabela="")
            cat.add("Comparativos e metas", f"Atingimento {alvo} %",
                    f"Atingimento {alvo} % = DIVIDE({_mref(alvo)}, {_mref('Meta ' + alvo)})",
                    "Quanto da meta já foi atingido, em %.", "Percentual", f"{alvo}; Meta {alvo}",
                    "Cartão de atingimento com semáforo.", "Compare períodos iguais: mês parcial contra meta do mês inteiro engana.", tabela="")
    if not metas and principais:
        exemplo = next(iter(principais.values()))
        cat.add("Comparativos e metas", f"Meta {exemplo} (sugestão)",
                f"Meta {exemplo} = 0  // SUGESTÃO: troque 0 pela meta declarada e confirme antes de usar",
                "Modelo de medida de meta. Só vira oficial quando a meta for declarada na configuração.",
                _formato(exemplo), "meta a declarar", "Depois de confirmar, crie o atingimento % com DIVIDE.",
                "Não use com o zero: atingimento sem meta declarada é adivinhação.", status="sugestao")

    # razões declaradas por projeto (ticket médio, margem %...): regra de
    # negócio só vira oficial se declarada NESTE projeto e se numerador e
    # denominador existirem como medidas do catálogo dele
    razoes = (projeto.get("analise") or {}).get("razoes") or {}
    nomes_agora = {m["nome"] for m in cat.medidas}
    for nome_razao, regra in razoes.items():
        if not isinstance(regra, dict):
            continue
        num, den = regra.get("numerador"), regra.get("denominador")
        rotulo_razao = regra.get("rotulo") or _legivel(nome_razao)
        if num in nomes_agora and den in nomes_agora:
            cat.add("Comparativos e metas", rotulo_razao,
                    f"{rotulo_razao} = DIVIDE({_mref(num)}, {_mref(den)})",
                    regra.get("responde") or f"{num} dividido por {den}, no recorte escolhido.",
                    regra.get("formato") or "Decimal", f"{num}; {den}",
                    "Cartão ou coluna ao lado do total: eficiência, não volume.",
                    "DIVIDE devolve vazio com denominador zero; média de razões não é a razão dos totais.")
        else:
            cat.add("Comparativos e metas", f"{rotulo_razao} (sugestão)",
                    f"// SUGESTÃO: razão declarada, mas numerador ({num}) ou denominador ({den}) "
                    "não existe como medida deste projeto. Confira os nomes e rode de novo.",
                    "Razão declarada sem as medidas-base neste projeto não vira oficial.",
                    regra.get("formato") or "Decimal", f"{num}; {den}",
                    "Declare as medidas-base no modelo deste projeto.",
                    "Cada projeto é um projeto: regra de outro projeto não se aplica aqui.",
                    status="sugestao")

    # contagens condicionais declaradas (ex.: pedidos entregues, NPS promotor):
    # só oficial com fato/coluna/operador válidos neste projeto
    condicoes = (projeto.get("analise") or {}).get("condicoes") or {}
    for nome_cond, regra in condicoes.items():
        if not isinstance(regra, dict):
            continue
        fato_c, coluna_c = regra.get("fato"), regra.get("coluna")
        operador = str(regra.get("operador") or "=")
        valor_c = regra.get("valor")
        rotulo_c = _nome_seguro(regra.get("rotulo") or _legivel(nome_cond))
        tabelas_todas = {**fatos, **dims}
        literal_ok = isinstance(valor_c, (str, bool)) or (
            isinstance(valor_c, (int, float)) and valor_c == valor_c
            and abs(valor_c) != float("inf"))
        if fato_c in tabelas_todas and coluna_c in _colunas(tabelas_todas[fato_c]) \
                and operador in ("=", "<>", ">", ">=", "<", "<=") and literal_ok:
            if isinstance(valor_c, bool):
                literal = "TRUE()" if valor_c else "FALSE()"
            elif isinstance(valor_c, str):
                literal = f'"{valor_c.replace(chr(34), chr(34) * 2)}"'
            elif isinstance(valor_c, (int, float)) and valor_c == valor_c \
                    and abs(valor_c) != float("inf"):
                literal = repr(valor_c)
            else:
                literal = None
            cat.add("Base", rotulo_c,
                    f"{rotulo_c} = CALCULATE(COUNTROWS({_tab(fato_c)}), "
                    f"{_ref(fato_c, coluna_c)} {operador} {literal})",
                    regra.get("responde") or
                    f"Quantas linhas têm {_legivel(coluna_c).lower()} {operador} {valor_c}.",
                    "Inteiro", _ref(fato_c, coluna_c),
                    "Cartão do recorte declarado, ao lado do total.",
                    "Condição é regra deste projeto: mudou a regra, declare de novo.",
                    tabela=fato_c)
            cat.add("Base", f"% {rotulo_c}",
                    f"% {rotulo_c} = DIVIDE({_mref(rotulo_c)}, COUNTROWS({_tab(fato_c)}))",
                    "Que fatia do total o recorte declarado representa.",
                    "Percentual", rotulo_c, "Taxa de conversão/atingimento do recorte.",
                    "Denominador é a tabela inteira no filtro; confira o recorte da página.",
                    tabela=fato_c)
        else:
            cat.add("Base", f"{rotulo_c} (sugestão)",
                    f"// SUGESTÃO: condição declarada, mas fato/coluna/operador não confere "
                    f"neste projeto ({fato_c}.{coluna_c} {operador} {valor_c}).",
                    "Contagem condicional declarada sem base válida neste projeto.",
                    "Inteiro", f"{fato_c}.{coluna_c}", "Corrija a declaração e rode de novo.",
                    "Cada projeto é um projeto: condição de outro não se aplica aqui.",
                    status="sugestao")

    # fluxo entrada/saída (RH e afins), só com colunas presentes no modelo
    fluxo = (projeto.get("analise") or {}).get("fluxo") or {}
    tabelas_modelo = {**fatos, **dims}
    if fluxo.get("entrada") and fluxo.get("saida"):
        entrada, saida = fluxo["entrada"], fluxo["saida"]
        tabela_fluxo = next((t for t, df in tabelas_modelo.items()
                             if entrada in _colunas(df) and saida in _colunas(df)), None)
        rot_e = fluxo.get("rotulo_entrada") or "Entradas"
        rot_s = fluxo.get("rotulo_saida") or "Saídas"
        if tabela_fluxo:
            cat.add("Fluxo (entrada e saída)", rot_e,
                    f"{rot_e} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), USERELATIONSHIP({_ref(tabela_fluxo, entrada)}, 'dim_calendario'[data]))"
                    if tem_cal else f"{rot_e} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), NOT ISBLANK({_ref(tabela_fluxo, entrada)}))",
                    f"Quantas entradas aconteceram no período selecionado.", "Inteiro",
                    _ref(tabela_fluxo, entrada), "Colunas mensais de entrada.",
                    "Exige relação (inativa) entre a data de entrada e o calendário para o USERELATIONSHIP.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", rot_s,
                    f"{rot_s} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), USERELATIONSHIP({_ref(tabela_fluxo, saida)}, 'dim_calendario'[data]))"
                    if tem_cal else f"{rot_s} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), NOT ISBLANK({_ref(tabela_fluxo, saida)}))",
                    "Quantas saídas aconteceram no período selecionado.", "Inteiro",
                    _ref(tabela_fluxo, saida), "Colunas mensais de saída, ao lado das entradas.",
                    "Exige relação (inativa) entre a data de saída e o calendário.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", "Saldo do fluxo",
                    f"Saldo do fluxo = {_mref(rot_e)} - {_mref(rot_s)}",
                    "Entradas menos saídas no período: positivo cresce, negativo encolhe.",
                    "Inteiro", f"{rot_e}; {rot_s}", "Coluna de saldo com verde/vermelho.",
                    "Saldo do período não é o quadro total: quadro é acumulado.", tabela=tabela_fluxo)
            if tem_cal:
                cat.add("Fluxo (entrada e saída)", "Quadro no fim do período",
                        f"Quadro no fim do período = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), FILTER(ALL({_tab(tabela_fluxo)}), {_ref(tabela_fluxo, entrada)} <= MAX('dim_calendario'[data]) && (ISBLANK({_ref(tabela_fluxo, saida)}) || {_ref(tabela_fluxo, saida)} > MAX('dim_calendario'[data]))))",
                        "Quantas pessoas estavam ativas no último dia do período selecionado.",
                        "Inteiro", f"{_ref(tabela_fluxo, entrada)}; {_ref(tabela_fluxo, saida)}",
                        "Linha do quadro ao longo dos meses.", "FILTER sobre a tabela inteira: em base gigante, prefira snapshot mensal na esteira.", tabela=tabela_fluxo)
                cat.add("Fluxo (entrada e saída)", "Rotatividade (turnover) %",
                        f"Rotatividade (turnover) % = DIVIDE({_mref(rot_s)}, {_mref('Quadro no fim do período')})",
                        "Saídas do período divididas pelo quadro: que fatia do time saiu.",
                        "Percentual", f"{rot_s}; Quadro no fim do período",
                        "Cartão de rotatividade com comparativo anual.",
                        "Defina o período (mês/ano) antes de comparar: turnover mensal não compara com anual.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", "Tempo médio de casa (anos)",
                    f"Tempo médio de casa (anos) = AVERAGEX({_tab(tabela_fluxo)}, DIVIDE(DATEDIFF({_ref(tabela_fluxo, entrada)}, COALESCE({_ref(tabela_fluxo, saida)}, TODAY()), DAY), 365.25))",
                    "Há quanto tempo, em média, as pessoas estão (ou ficaram) na casa.",
                    "Decimal", f"{_ref(tabela_fluxo, entrada)}; {_ref(tabela_fluxo, saida)}",
                    "Cartão de senioridade média.", "TODAY() muda todo dia: para foto fixa, troque pela data de corte declarada.", tabela=tabela_fluxo)
        else:
            cat.add("Fluxo (entrada e saída)", f"{rot_e} / {rot_s} (sugestão)",
                    f"// SUGESTÃO: declare a tabela do fluxo no modelo com as colunas {entrada} e {saida} para gerar as medidas oficiais",
                    "O fluxo foi declarado, mas as datas não estão numa tabela do modelo publicado.",
                    "Inteiro", f"{entrada}; {saida}", "Publique a tabela do fluxo no modelo e rode de novo.",
                    "Sem a tabela no modelo, qualquer DAX aqui seria adivinhação.", status="sugestao")

    # ML aprovado: só oficial se houver tabela de previsão no modelo
    ml_cfg = projeto.get("ml") or {}
    tabela_prev = next((t for t, df in tabelas_modelo.items()
                        if {"previsao"} & set(_colunas(df))), None)
    if tabela_prev:
        cols = _colunas(tabelas_modelo[tabela_prev])
        cat.add("Machine Learning", "Previsão do modelo",
                f"Previsão do modelo = SUM({_ref(tabela_prev, 'previsao')})",
                "Valor previsto pelo modelo aprovado no backtest, no recorte escolhido.",
                "Número", _ref(tabela_prev, "previsao"), "Linha tracejada depois do realizado.",
                "Previsão sem faixa engana: mostre sempre junto da faixa provável.", tabela=tabela_prev)
        for col, rot in (("min80", "Faixa provável mínima"), ("max80", "Faixa provável máxima")):
            if col in cols:
                cat.add("Machine Learning", rot, f"{rot} = SUM({_ref(tabela_prev, col)})",
                        "Limite da faixa onde o resultado real caiu em 80% dos testes com o passado.",
                        "Número", _ref(tabela_prev, col), "Sombra da faixa no gráfico de previsão.",
                        "Fora da faixa não é impossível: é o que aconteceu em 20% dos testes.", tabela=tabela_prev)
    elif ml_cfg:
        cat.add("Machine Learning", "Previsão do modelo (sugestão)",
                "// SUGESTÃO: publique a tabela de previsões do modelo aprovado (data, previsao, min80, max80) no modelo para gerar as medidas oficiais",
                "Há ML declarado, mas nenhuma tabela de previsão publicada no modelo.",
                "Número", "tabela de previsões a publicar", "Depois de publicar, rode a esteira de novo.",
                "Modelo sem backtest aprovado não vira medida oficial.", status="sugestao")

    return {"projeto": nome, "medidas": cat.medidas,
            "contagem_por_familia": dict(Counter(m["familia"] for m in cat.medidas)),
            "contagem_por_persona": dict(Counter(m["persona"] for m in cat.medidas)),
            "oficiais": sum(1 for m in cat.medidas if m["status"] == "oficial"),
            "sugestoes": sum(1 for m in cat.medidas if m["status"] != "oficial")}


def montar_catalogo_sql(nome, gold_info):
    """Catálogo a partir do gold_info da esteira SQL (tabelas/colunas publicadas)."""
    tabelas = (gold_info or {}).get("tabelas") or {}
    fatos, dims, calendario = {}, {}, None
    projeto = {"modelo": {"fatos": {}, "dimensoes": {}}}
    rels = (gold_info or {}).get("relacionamentos") or []
    for tnome, meta in tabelas.items():
        cols = [str(c) for c in meta.get("colunas") or []]
        tipo = str(meta.get("tipo") or "").upper()
        if tnome == "dim_calendario" or tipo == "CALENDARIO":
            calendario = cols
        elif tipo in ("FATO", "TABELA"):
            # TABELA = modelo relacional sem star: entra como fato de si mesma,
            # sem dimensão inventada; medidas declaradas vencem a heurística
            fatos[tnome] = cols
            declaradas = meta.get("medidas")
            if declaradas:
                medidas = [str(c) for c in declaradas if str(c) in cols]
            else:
                excluir = {str(meta.get("pk") or "")} | {str(c) for c in meta.get("chave_negocio") or []}
                medidas = [c for c in cols
                           if c not in excluir and not c.startswith("sk_") and c != "data"
                           and (_MOEDA.search(c)
                                or re.search(r"(quantidade|qtd|horas|nota|avaliacao)", c))]
            projeto["modelo"]["fatos"][tnome] = {
                "medidas": medidas, "grao": meta.get("chave_negocio") or [],
                "data": meta.get("coluna_data") or ("data" if "data" in cols else None),
                "dimensoes": [r["dim"] for r in rels if r.get("fato") == tnome],
            }
        elif tipo == "DIM":
            dims[tnome] = cols
            projeto["modelo"]["dimensoes"][tnome] = {}
    # calendário SQL só é confiável com relacionamento fato-calendário declarado
    if calendario and any(r.get("dim") == "dim_calendario" for r in rels):
        projeto["modelo"]["calendario_relacionado"] = True
    # regras do projeto SQL (metas/razoes/fluxo/ano fiscal) vêm do gold_info
    for chave in ("analise", "metas", "ml"):
        if (gold_info or {}).get(chave):
            projeto[chave] = gold_info[chave]
    return montar_catalogo(nome, projeto, dims, fatos, calendario)


_RE_REF = re.compile(r"'((?:[^']|'')+)'\[((?:[^\]]|\]\])+)\]")
_RE_MEDIDA = re.compile(r"\[((?:[^\]]|\]\])+)\]")
_FUNCOES = {  # função DAX conhecida -> (min, max) de argumentos
    "SUM": (1, 1), "AVERAGE": (1, 1), "MIN": (1, 2), "MAX": (1, 2),
    "COUNT": (1, 1), "COUNTROWS": (1, 1), "COUNTBLANK": (1, 1),
    "DISTINCTCOUNT": (1, 1), "DIVIDE": (2, 3), "CALCULATE": (1, 99),
    "ALL": (0, 99), "ALLSELECTED": (0, 99), "RANKX": (2, 5), "TOPN": (2, 99),
    "DATESMTD": (1, 1), "DATESQTD": (1, 1), "DATESYTD": (1, 2),
    "DATEADD": (3, 3), "SAMEPERIODLASTYEAR": (1, 1), "DATESINPERIOD": (4, 4),
    "AVERAGEX": (2, 2), "MAXX": (2, 2), "MINX": (2, 2), "FILTER": (2, 2), "ISBLANK": (1, 1),
    "USERELATIONSHIP": (2, 2), "DATEDIFF": (3, 3), "COALESCE": (2, 99), "NOT": (1, 1),
    "REMOVEFILTERS": (0, 99), "TRUE": (0, 0), "FALSE": (0, 0),
    "TODAY": (0, 0),
}


def _limpar_dax(dax: str) -> str:
    """DAX sem strings nem comentários (conteúdo vira ""), para validar a gramática.

    Respeita aspas dobradas ("a ""b"" c"), apóstrofo dobrado em tabela
    ('d''loja'[col]) e colchete dobrado ([valor]]total]).
    """
    saida, i, n = [], 0, len(dax)
    while i < n:
        ch = dax[i]
        if dax.startswith("//", i):
            fim = dax.find("\n", i)
            i = n if fim < 0 else fim
        elif dax.startswith("/*", i):
            fim = dax.find("*/", i + 2)
            i = n if fim < 0 else fim + 2
        elif ch == '"':
            i += 1
            while i < n:
                if dax[i] == '"':
                    if i + 1 < n and dax[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            saida.append('""')
        elif ch == "'":
            inicio = i
            i += 1
            while i < n:
                if dax[i] == "'":
                    if i + 1 < n and dax[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            saida.append(dax[inicio:i])
        elif ch == "[":
            inicio = i
            i += 1
            while i < n:
                if dax[i] == "]":
                    if i + 1 < n and dax[i + 1] == "]":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            saida.append(dax[inicio:i])
        else:
            saida.append(ch)
            i += 1
    return "".join(saida)


_RE_REF_SEM_ASPAS = re.compile(r"(?<![\w'])([A-Za-z_]\w*)\[((?:[^\]]|\]\])+)\]")


def _refs_sem_aspas(dax: str) -> list[tuple[str, str]]:
    return [(t, c.replace("]]", "]")) for t, c in _RE_REF_SEM_ASPAS.findall(_limpar_dax(dax))]


def _refs_dax(dax: str) -> list[tuple[str, str]]:
    return [(t.replace("''", "'"), c.replace("]]", "]"))
            for t, c in _RE_REF.findall(dax)]


def _citadas_dax(dax: str) -> list[str]:
    sem_refs = _RE_REF_SEM_ASPAS.sub("", _RE_REF.sub("", _limpar_dax(dax)))
    corpo = sem_refs.split("=", 1)[1] if "=" in sem_refs else sem_refs
    return [c.replace("]]", "]") for c in _RE_MEDIDA.findall(corpo)]


def referencias(catalogo) -> set[tuple[str, str]]:
    """(tabela, coluna) referenciados nas medidas oficiais."""
    refs = set()
    for m in catalogo["medidas"]:
        if m["status"] == "oficial":
            refs.update(_refs_dax(m["dax"]))
    return refs


def _argumentos(dax: str, inicio: int) -> int:
    """Conta argumentos de topo da chamada que abre em dax[inicio] == '('."""
    profundidade, virgulas, tem_conteudo = 0, 0, False
    i = inicio
    while i < len(dax):
        ch = dax[i]
        if ch == '"':
            i += 1
            while i < len(dax) and dax[i] != '"':
                i += 1
        elif ch == "(":
            profundidade += 1
        elif ch == ")":
            profundidade -= 1
            if profundidade == 0:
                return virgulas + 1 if tem_conteudo else 0
        elif profundidade == 1 and ch == ",":
            virgulas += 1
        elif profundidade >= 1 and not ch.isspace():
            tem_conteudo = True
        i += 1
    return -1


def validar_catalogo(catalogo, modelo: dict[str, list[str]]) -> list[str]:
    """Validação forte: referências, medidas citadas, funções, divisão, ciclo."""
    problemas = []
    nomes = [m["nome"].lower() for m in catalogo["medidas"]]
    if len(nomes) != len(set(nomes)):
        problemas.append("nomes de medida duplicados")
    oficiais = {m["nome"] for m in catalogo["medidas"] if m["status"] == "oficial"}
    grafo: dict[str, set[str]] = {}
    for m in catalogo["medidas"]:
        dax = m["dax"]
        limpo = _limpar_dax(dax)
        if limpo.count("(") != limpo.count(")"):
            problemas.append(f"{m['nome']}: parênteses desequilibrados")
        if m["status"] != "oficial":
            continue
        for tabela, coluna in _refs_dax(dax) + _refs_sem_aspas(dax):
            if coluna not in modelo.get(tabela, []):
                problemas.append(f"{m['nome']}: referência inexistente {tabela}[{coluna}]")
        citadas = _citadas_dax(dax)
        grafo[m["nome"]] = set()
        for citada in citadas:
            if citada == m["nome"]:
                problemas.append(f"{m['nome']}: medida cita a si mesma")
            elif citada not in oficiais:
                problemas.append(f"{m['nome']}: medida citada inexistente [{citada}]")
            else:
                grafo[m["nome"]].add(citada)
        corpo = limpo.split("=", 1)[1] if "=" in limpo else limpo
        # nome de medida/coluna entre colchetes nao e chamada de funcao
        corpo = _RE_MEDIDA.sub("[]", _RE_REF.sub("[]", corpo))
        if "/" in corpo:
            problemas.append(f"{m['nome']}: divisão crua fora de DIVIDE")
        for func in re.finditer(r"\b([A-Za-z][A-Za-z0-9.]*)\s*\(", corpo):
            nome_func = func.group(1).upper()
            if nome_func not in _FUNCOES:
                problemas.append(f"{m['nome']}: função desconhecida {nome_func}")
                continue
            n_args = _argumentos(corpo, func.end() - 1)
            minimo, maximo = _FUNCOES[nome_func]
            if not minimo <= n_args <= maximo:
                problemas.append(f"{m['nome']}: {nome_func} com {n_args} argumentos")
    # ciclo de dependência entre medidas oficiais
    visitando, visitado = set(), set()

    def dfs(no, caminho):
        if no in visitando:
            problemas.append("ciclo de dependência: " + " -> ".join(caminho + [no]))
            return
        if no in visitado:
            return
        visitando.add(no)
        for dep in grafo.get(no, ()):
            dfs(dep, caminho + [no])
        visitando.discard(no)
        visitado.add(no)

    for no in list(grafo):
        dfs(no, [])
    return problemas


def _ordenar_por_dependencia(medidas: list[dict]) -> list[dict]:
    """Ordem de criação: medida citada sempre aparece antes de quem a cita."""
    por_nome = {m["nome"]: m for m in medidas}
    ordenadas, vistos = [], set()

    def visita(m):
        if m["nome"] in vistos:
            return
        vistos.add(m["nome"])
        for citada in _citadas_dax(m["dax"]):
            if citada in por_nome:
                visita(por_nome[citada])
        ordenadas.append(m)

    for m in medidas:
        visita(m)
    return ordenadas


def renderizar_md(catalogo) -> str:
    linhas = [f"# Dicionário DAX — {catalogo['projeto']}", "",
              f"{catalogo['oficiais']} medidas oficiais geradas do modelo publicado"
              + (f" e {catalogo['sugestoes']} sugestão(ões) a confirmar (não usar sem declarar a regra)."
                 if catalogo["sugestoes"] else "."),
              "", "Como usar: no Power BI, Ferramentas de tabela → Nova medida → cole o DAX. "
              "Ajuste o formato da medida para o formato sugerido.", ""]
    for familia in FAMILIAS:
        itens = [m for m in catalogo["medidas"] if m["familia"] == familia]
        if not itens:
            continue
        linhas += [f"## {familia}", ""]
        for m in itens:
            selo = " ⚠️ SUGESTÃO A CONFIRMAR" if m["status"] != "oficial" else ""
            linhas += [f"### {m['nome']}{selo}", "", f"**Responde:** {m['responde']}", "",
                       f"**Formato sugerido:** {m['formato']} · **Depende de:** {m['dependencias']} · "
                       f"**Quem pede:** {m.get('persona', 'Diretoria')}", "",
                       "```dax", m["dax"], "```", "",
                       f"**Exemplo de leitura:** {m['exemplo']}", "",
                       f"**Cuidado:** {m['armadilha']}", ""]
    return "\n".join(linhas)


def renderizar_dax(catalogo) -> str:
    linhas = [f"// Dicionário DAX — {catalogo['projeto']}",
              "// Cole cada medida em Ferramentas de tabela > Nova medida.",
              "// Só medidas OFICIAIS (geradas do modelo publicado). Sugestões ficam no .md.", ""]
    oficiais = _ordenar_por_dependencia(
        [m for m in catalogo["medidas"] if m["status"] == "oficial"])
    familia_atual = None
    for m in oficiais:
        if m["familia"] != familia_atual:
            familia_atual = m["familia"]
            linhas += [f"// ===== {familia_atual} =====", ""]
        linhas += [f"// {m['responde']} Formato: {m['formato']}.", m["dax"], ""]
    return "\n".join(linhas)


def escrever_dicionario(catalogo, pasta, nome) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", str(nome)) or ".." in str(nome):
        raise ValueError(f"nome de projeto inválido para arquivo: {nome!r}")
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    md = pasta / f"{nome}_dicionario_dax.md"
    dax = pasta / f"{nome}_medidas.dax"
    md.write_text(renderizar_md(catalogo), encoding="utf-8")
    dax.write_text(renderizar_dax(catalogo), encoding="utf-8")
    return {"md": md, "dax": dax}
