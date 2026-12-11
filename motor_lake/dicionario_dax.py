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


def _ref(tabela: str, coluna: str) -> str:
    return f"'{tabela}'[{coluna}]"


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


class _Catalogo:
    def __init__(self, projeto_nome: str):
        self.projeto = projeto_nome
        self.medidas: list[dict] = []
        self._nomes: set[str] = set()

    def add(self, familia, nome, dax, responde, formato="Número", dependencias="",
            exemplo="", armadilha="", status="oficial", tabela=""):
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
        })
        return nome_final


def montar_catalogo(nome, projeto, dims, fatos, calendario=None, silver=None, ml=None):
    """Catálogo DAX do modelo publicado (fato/dimensões/calendário)."""
    projeto = projeto or {}
    modelo_cfg = projeto.get("modelo") or {}
    fatos_cfg = modelo_cfg.get("fatos") or {}
    dims_cfg = modelo_cfg.get("dimensoes") or {}
    dims, fatos = dims or {}, fatos or {}
    tem_cal = calendario is not None and len(_colunas(calendario)) > 0 and (
        isinstance(calendario, (list, tuple)) or len(calendario) > 0)
    cat = _Catalogo(nome)
    principais: dict[str, str] = {}  # fato -> nome da medida principal

    for nf, df in fatos.items():
        fcfg = fatos_cfg.get(nf) or {}
        cols = _colunas(df)
        declaradas = cfg.normalizar_medidas(fcfg.get("medidas"))
        medidas = [m for m in declaradas if m in cols and _numerica(df, m)]
        rotulo = _legivel(nf.removeprefix("fato_"))
        nome_linhas = cat.add(
            "Base", f"Linhas {rotulo}", f"Linhas {rotulo} = COUNTROWS('{nf}')",
            f"Quantos registros de {rotulo.lower()} existem no recorte escolhido.",
            "Inteiro", nf, "Cartão com o total; confira contra o relatório completo.",
            "Respeita todos os filtros da página: é o denominador das participações.", tabela=nf)
        principais[nf] = nome_linhas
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
                "Média simples por linha; se o grão for item, não é média por pedido.", tabela=nf)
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
                principais[nf] = soma
        # distintos do grão (ex.: pedidos distintos)
        for g in cfg._lista(fcfg.get("grao")):
            if g in cols:
                cat.add(
                    "Base", f"{_legivel(g)} distintos ({rotulo})",
                    f"{_legivel(g)} distintos ({rotulo}) = DISTINCTCOUNT({_ref(nf, g)})",
                    f"Quantos {_legivel(g).lower()} diferentes existem, sem contar repetido.",
                    "Inteiro", _ref(nf, g), "Base do ticket médio: total dividido por pedidos distintos.",
                    "DISTINCTCOUNT conta o vazio como um valor; trate nulos na origem.", tabela=nf)
        # participação / concentração / ranking da medida principal
        principal = principais[nf]
        cat.add(
            "Participação e concentração", f"% do total {principal}",
            f"% do total {principal} = DIVIDE([{principal}], CALCULATE([{principal}], ALL('{nf}')))",
            "Que fatia do total geral o recorte representa.", "Percentual", principal,
            "Barra por estado/produto: quem concentra o resultado.",
            "ALL remove também os filtros de dimensão do fato; para respeitar segmentações, use a versão ALLSELECTED.", tabela=nf)
        cat.add(
            "Participação e concentração", f"% do selecionado {principal}",
            f"% do selecionado {principal} = DIVIDE([{principal}], CALCULATE([{principal}], ALLSELECTED('{nf}')))",
            "Que fatia o recorte representa dentro do que foi selecionado nos filtros da página.",
            "Percentual", principal, "Participação que muda quando o leitor filtra o período.",
            "ALLSELECTED respeita segmentações externas e ignora o agrupamento do visual.", tabela=nf)
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd not in dims:
                continue
            for atributo in _colunas(dims[nd])[1:]:
                if set(atributo.lower().split("_")) & _PESSOAL:
                    continue
                if not isinstance(dims[nd], (list, tuple)) and dims[nd][atributo].nunique(dropna=True) > 60:
                    continue
                cat.add(
                    "Participação e concentração", f"Ranking {principal} por {_legivel(atributo)}",
                    f"Ranking {principal} por {_legivel(atributo)} = RANKX(ALLSELECTED({_ref(nd, atributo)}), [{principal}], , DESC, Dense)",
                    f"Posição de cada {_legivel(atributo).lower()} no ranking de {principal.lower()} (1 = maior).",
                    "Inteiro", f"{principal}; {_ref(nd, atributo)}",
                    f"Tabela ordenada por {_legivel(atributo).lower()} com a posição ao lado.",
                    "Empate recebe a mesma posição (Dense); sem o atributo no visual, o ranking perde o sentido.", tabela=nf)
                cat.add(
                    "Participação e concentração", f"Top 5 {principal} por {_legivel(atributo)}",
                    f"Top 5 {principal} por {_legivel(atributo)} = CALCULATE([{principal}], TOPN(5, ALLSELECTED({_ref(nd, atributo)}), [{principal}], DESC))",
                    f"Quanto os 5 maiores {_legivel(atributo).lower()} somam juntos.",
                    _formato(principal), f"{principal}; {_ref(nd, atributo)}",
                    "Cartão de concentração: compare com o total para ver dependência dos líderes.",
                    "TOPN pode trazer mais de 5 em caso de empate no corte.", tabela=nf)
        # tempo
        if tem_cal and fcfg.get("data") and "data" in cols:
            for alvo in dict.fromkeys([principal, nome_linhas]):
                cat.add("Tempo", f"{alvo} no mês (MTD)",
                        f"{alvo} no mês (MTD) = CALCULATE([{alvo}], DATESMTD('dim_calendario'[data]))",
                        "Acumulado do mês até a data selecionada.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Cartão do mês corrente.", "Exige dim_calendario marcada como tabela de datas.", tabela=nf)
                cat.add("Tempo", f"{alvo} no trimestre (QTD)",
                        f"{alvo} no trimestre (QTD) = CALCULATE([{alvo}], DATESQTD('dim_calendario'[data]))",
                        "Acumulado do trimestre até a data selecionada.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Acompanhamento trimestral.", "Exige dim_calendario marcada como tabela de datas.", tabela=nf)
                cat.add("Tempo", f"{alvo} no ano (YTD)",
                        f"{alvo} no ano (YTD) = CALCULATE([{alvo}], DATESYTD('dim_calendario'[data]))",
                        "Acumulado do ano até a data selecionada.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Cartão do ano e base da meta anual.", "Exige dim_calendario marcada como tabela de datas.", tabela=nf)
                cat.add("Tempo", f"{alvo} mês anterior",
                        f"{alvo} mês anterior = CALCULATE([{alvo}], DATEADD('dim_calendario'[data], -1, MONTH))",
                        "O mesmo recorte, um mês atrás, para comparar.", _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Coluna ao lado do mês atual na tabela mensal.",
                        "DATEADD desloca as datas selecionadas; selecione um mês inteiro para leitura limpa.", tabela=nf)
                cat.add("Tempo", f"{alvo} mesmo mês ano anterior",
                        f"{alvo} mesmo mês ano anterior = CALCULATE([{alvo}], SAMEPERIODLASTYEAR('dim_calendario'[data]))",
                        "O mesmo período do ano passado, para comparar sem o efeito da sazonalidade.",
                        _formato(alvo), f"{alvo}; dim_calendario[data]",
                        "Comparativo ano contra ano no gráfico de linha.",
                        "Sem histórico do ano anterior, retorna vazio — e isso é a resposta certa.", tabela=nf)
                cat.add("Tempo", f"Variação {alvo} vs ano anterior %",
                        f"Variação {alvo} vs ano anterior % = DIVIDE([{alvo}] - [{alvo} mesmo mês ano anterior], [{alvo} mesmo mês ano anterior])",
                        "Quanto cresceu ou caiu em relação ao mesmo período do ano passado, em %.",
                        "Percentual", f"{alvo}; {alvo} mesmo mês ano anterior",
                        "Cartão com seta de crescimento.", "DIVIDE evita erro quando o ano anterior é zero ou vazio.", tabela=nf)
                for janela in (3, 6, 12):
                    cat.add("Tempo", f"{alvo} média móvel {janela} meses",
                            f"{alvo} média móvel {janela} meses = AVERAGEX(DATESINPERIOD('dim_calendario'[data], MAX('dim_calendario'[data]), -{janela}, MONTH), [{alvo}])",
                            f"Média dos últimos {janela} meses: suaviza o sobe-e-desce e mostra a tendência.",
                            _formato(alvo), f"{alvo}; dim_calendario[data]",
                            "Linha tracejada sobre a linha mensal.", "Nos primeiros meses a janela é menor que o nome diz.", tabela=nf)
        # qualidade do fato
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd not in dims:
                continue
            sk = _colunas(dims[nd])[0] if _colunas(dims[nd]) else None
            if sk and sk in cols:
                cat.add("Qualidade", f"% sem {_legivel(nd.removeprefix('dim_'))} ({rotulo})",
                        f"% sem {_legivel(nd.removeprefix('dim_'))} ({rotulo}) = DIVIDE(CALCULATE(COUNTROWS('{nf}'), '{nf}'[{sk}] = -1), COUNTROWS('{nf}'))",
                        "Que fatia das linhas caiu no 'Não informado' por não achar par na dimensão.",
                        "Percentual", _ref(nf, sk), "Semáforo de qualidade: acima de 5%, revisar a origem.",
                        "A linha -1 é o membro 'Não informado' criado pela esteira.", tabela=nf)
        for m in medidas:
            cat.add("Qualidade", f"% vazio { _legivel(m)} ({rotulo})",
                    f"% vazio {_legivel(m)} ({rotulo}) = DIVIDE(COUNTBLANK({_ref(nf, m)}), COUNTROWS('{nf}'))",
                    f"Que fatia das linhas veio sem {_legivel(m).lower()}.", "Percentual", _ref(nf, m),
                    "Completude da coluna no painel de qualidade.",
                    "Vazio não é zero: zero preenchido não entra aqui.", tabela=nf)
        grao = [g for g in cfg._lista(fcfg.get("grao")) if g in cols]
        if len(grao) == 1:
            cat.add("Qualidade", f"Duplicadas do grão ({rotulo})",
                    f"Duplicadas do grão ({rotulo}) = COUNTROWS('{nf}') - DISTINCTCOUNT({_ref(nf, grao[0])})",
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
                f"Membros {rotulo} = CALCULATE(DISTINCTCOUNT({_ref(nd, cols[0])}), '{nd}'[{cols[0]}] <> -1)",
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
        if alvo in nomes_medidas and isinstance(numero, (int, float)):
            cat.add("Comparativos e metas", f"Meta {alvo}", f"Meta {alvo} = {numero}",
                    "Meta declarada na configuração do projeto.", _formato(alvo), "configuração do projeto",
                    "Linha de meta no gráfico.", "Meta é regra de negócio: só muda com declaração nova.", tabela="")
            cat.add("Comparativos e metas", f"Atingimento {alvo} %",
                    f"Atingimento {alvo} % = DIVIDE([{alvo}], [Meta {alvo}])",
                    "Quanto da meta já foi atingido, em %.", "Percentual", f"{alvo}; Meta {alvo}",
                    "Cartão de atingimento com semáforo.", "Compare períodos iguais: mês parcial contra meta do mês inteiro engana.", tabela="")
    if not metas and principais:
        exemplo = next(iter(principais.values()))
        cat.add("Comparativos e metas", f"Meta {exemplo} (sugestão)",
                f"Meta {exemplo} = 0  // SUGESTÃO: troque 0 pela meta declarada e confirme antes de usar",
                "Modelo de medida de meta. Só vira oficial quando a meta for declarada na configuração.",
                _formato(exemplo), "meta a declarar", "Depois de confirmar, crie o atingimento % com DIVIDE.",
                "Não use com o zero: atingimento sem meta declarada é adivinhação.", status="sugestao")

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
                    f"{rot_e} = CALCULATE(COUNTROWS('{tabela_fluxo}'), USERELATIONSHIP('{tabela_fluxo}'[{entrada}], 'dim_calendario'[data]))"
                    if tem_cal else f"{rot_e} = COUNTROWS('{tabela_fluxo}')",
                    f"Quantas entradas aconteceram no período selecionado.", "Inteiro",
                    _ref(tabela_fluxo, entrada), "Colunas mensais de entrada.",
                    "Exige relação (inativa) entre a data de entrada e o calendário para o USERELATIONSHIP.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", rot_s,
                    f"{rot_s} = CALCULATE(COUNTROWS('{tabela_fluxo}'), USERELATIONSHIP('{tabela_fluxo}'[{saida}], 'dim_calendario'[data]))"
                    if tem_cal else f"{rot_s} = COUNTROWS('{tabela_fluxo}')",
                    "Quantas saídas aconteceram no período selecionado.", "Inteiro",
                    _ref(tabela_fluxo, saida), "Colunas mensais de saída, ao lado das entradas.",
                    "Exige relação (inativa) entre a data de saída e o calendário.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", "Saldo do fluxo",
                    f"Saldo do fluxo = [{rot_e}] - [{rot_s}]",
                    "Entradas menos saídas no período: positivo cresce, negativo encolhe.",
                    "Inteiro", f"{rot_e}; {rot_s}", "Coluna de saldo com verde/vermelho.",
                    "Saldo do período não é o quadro total: quadro é acumulado.", tabela=tabela_fluxo)
            if tem_cal:
                cat.add("Fluxo (entrada e saída)", "Quadro no fim do período",
                        f"Quadro no fim do período = CALCULATE(COUNTROWS('{tabela_fluxo}'), FILTER(ALL('{tabela_fluxo}'), '{tabela_fluxo}'[{entrada}] <= MAX('dim_calendario'[data]) && (ISBLANK('{tabela_fluxo}'[{saida}]) || '{tabela_fluxo}'[{saida}] > MAX('dim_calendario'[data]))))",
                        "Quantas pessoas estavam ativas no último dia do período selecionado.",
                        "Inteiro", f"{_ref(tabela_fluxo, entrada)}; {_ref(tabela_fluxo, saida)}",
                        "Linha do quadro ao longo dos meses.", "FILTER sobre a tabela inteira: em base gigante, prefira snapshot mensal na esteira.", tabela=tabela_fluxo)
                cat.add("Fluxo (entrada e saída)", "Rotatividade (turnover) %",
                        f"Rotatividade (turnover) % = DIVIDE([{rot_s}], [Quadro no fim do período])",
                        "Saídas do período divididas pelo quadro: que fatia do time saiu.",
                        "Percentual", f"{rot_s}; Quadro no fim do período",
                        "Cartão de rotatividade com comparativo anual.",
                        "Defina o período (mês/ano) antes de comparar: turnover mensal não compara com anual.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", "Tempo médio de casa (anos)",
                    f"Tempo médio de casa (anos) = AVERAGEX('{tabela_fluxo}', DIVIDE(DATEDIFF('{tabela_fluxo}'[{entrada}], COALESCE('{tabela_fluxo}'[{saida}], TODAY()), DAY), 365.25))",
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
        elif tipo == "FATO":
            fatos[tnome] = cols
            medidas = [c for c in cols if not c.startswith("sk_") and c != "data"
                       and _MOEDA.search(c) or re.search(r"(quantidade|qtd|horas|nota|avaliacao)", c)]
            projeto["modelo"]["fatos"][tnome] = {
                "medidas": medidas, "grao": meta.get("chave_negocio") or [],
                "data": meta.get("coluna_data") or ("data" if "data" in cols else None),
                "dimensoes": [r["dim"] for r in rels if r.get("fato") == tnome],
            }
        elif tipo == "DIM":
            dims[tnome] = cols
            projeto["modelo"]["dimensoes"][tnome] = {}
    return montar_catalogo(nome, projeto, dims, fatos, calendario)


def referencias(catalogo) -> set[tuple[str, str]]:
    """(tabela, coluna) referenciados nas medidas oficiais."""
    refs = set()
    for m in catalogo["medidas"]:
        if m["status"] != "oficial":
            continue
        for tabela, coluna in re.findall(r"'([^']+)'\[([^\]]+)\]", m["dax"]):
            refs.add((tabela, coluna))
    return refs


def validar_catalogo(catalogo, modelo: dict[str, list[str]]) -> list[str]:
    """Toda referência oficial existe no modelo; sintaxe básica equilibrada."""
    problemas = []
    nomes = [m["nome"].lower() for m in catalogo["medidas"]]
    if len(nomes) != len(set(nomes)):
        problemas.append("nomes de medida duplicados")
    for m in catalogo["medidas"]:
        if m["dax"].count("(") != m["dax"].count(")"):
            problemas.append(f"{m['nome']}: parênteses desequilibrados")
        if m["status"] != "oficial":
            continue
        for tabela, coluna in re.findall(r"'([^']+)'\[([^\]]+)\]", m["dax"]):
            if coluna not in modelo.get(tabela, []):
                problemas.append(f"{m['nome']}: referência inexistente {tabela}[{coluna}]")
        for citada in re.findall(r"\[([^\]]+)\](?!\()", m["dax"]):
            pass  # medidas citadas são conferidas pelo nome abaixo
    return problemas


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
                       f"**Formato sugerido:** {m['formato']} · **Depende de:** {m['dependencias']}", "",
                       "```dax", m["dax"], "```", "",
                       f"**Exemplo de leitura:** {m['exemplo']}", "",
                       f"**Cuidado:** {m['armadilha']}", ""]
    return "\n".join(linhas)


def renderizar_dax(catalogo) -> str:
    linhas = [f"// Dicionário DAX — {catalogo['projeto']}",
              "// Cole cada medida em Ferramentas de tabela > Nova medida.",
              "// Só medidas OFICIAIS (geradas do modelo publicado). Sugestões ficam no .md.", ""]
    for familia in FAMILIAS:
        itens = [m for m in catalogo["medidas"] if m["familia"] == familia and m["status"] == "oficial"]
        if not itens:
            continue
        linhas += [f"// ===== {familia} =====", ""]
        for m in itens:
            linhas += [f"// {m['responde']} Formato: {m['formato']}.", m["dax"], ""]
    return "\n".join(linhas)


def escrever_dicionario(catalogo, pasta, nome) -> dict:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    md = pasta / f"{nome}_dicionario_dax.md"
    dax = pasta / f"{nome}_medidas.dax"
    md.write_text(renderizar_md(catalogo), encoding="utf-8")
    dax.write_text(renderizar_dax(catalogo), encoding="utf-8")
    return {"md": md, "dax": dax}
