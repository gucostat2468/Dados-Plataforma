"""Motor de análise descritiva genérico e configurável dos relatórios Gold.

A partir dos relatórios declarados do projeto (dimensões, medidas e datas já
configuradas), gera automaticamente: rankings com participação e
concentração, séries temporais com comparativos (mês anterior, mesmo mês do
ano anterior, média móvel), cruzamentos, distribuição robusta, leitura de
eventos do calendário e fluxo de entrada/saída (ex.: admitidos/demitidos).
Nenhuma regra de um domínio mora aqui: templates de domínio são configuração
no YAML do projeto, na chave opcional ``analise``:

    analise:
      destaques: [produto, uf]            # dimensões que merecem ranking primeiro
      fluxo:                              # entrada/saída (RH e afins)
        tabela: colaboradores
        entrada: admissao
        saida: desligamento
        rotulo_entrada: Admitidos
        rotulo_saida: Demitidos
        recortes: [departamento, uf]
      resultado:                          # confronto pareado (jogo, disputa, meta)
        tabela: partidas
        entidade_a: mandante
        entidade_b: visitante
        valor_a: gols_mandante
        valor_b: gols_visitante
        data: data
        periodo: temporada
        rotulo_entidade: Time
        rotulo_valor: Gols
      qualidade:
        limiar_verde: 90
        limiar_ambar: 75

Sem a chave, o automático já entrega a análise completa a partir dos
relatórios declarados; o fluxo também é detectado quando a tabela tem o par
admissão/desligamento (ou contratação/demissão).

Toda descoberta separa fato (número), interpretação (hipótese, sem inventar
causa) e recomendação acionável, com impacto estimado para ranquear.
"""
import numpy as np
import pandas as pd

from motor_lake import config as cfg
from motor_lake.design import rotulo_valor
from motor_lake.excel_saida import _legivel

MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]


def fmt_valor(valor, formato="decimal"):
    if valor is None or (isinstance(valor, float) and not np.isfinite(valor)):
        return "—"
    if formato == "moeda":
        texto = f"{abs(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return f"{'-' if valor < 0 else ''}{cfg.simbolo_atual()} {texto}"
    if formato == "percentual":
        return f"{valor * 100:.1f}%".replace(".", ",")
    if formato == "inteiro":
        return f"{valor:,.0f}".replace(",", ".")
    return f"{valor:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_pct(valor, sinal=False):
    if valor is None or (isinstance(valor, float) and not np.isfinite(valor)):
        return "—"
    texto = f"{abs(valor) * 100:.1f}%".replace(".", ",")
    if valor < 0:
        return f"-{texto}"
    return f"+{texto}" if sinal else texto


def _grupos(regra):
    return [str(x).rsplit(".", 1)[-1] for x in cfg._lista(regra.get("agrupar_por"))]


def _medida_principal(regra, df, formatos):
    if regra.get("principal") in df:
        return regra["principal"]
    em_reais = [m for m, f in formatos.items() if f == "moeda" and m in df]
    return (em_reais or [m for m in formatos if m in df] or [None])[0]


def _medidas_declaradas(regra, df, formatos, somente_soma=False):
    """Medida principal primeiro, depois as demais declaradas: é o que
    permite diversificar painéis em vez de repetir a mesma medida."""
    principal = _medida_principal(regra, df, formatos)
    medidas = [m for m in formatos if m in df]
    if somente_soma:
        medidas = [m for m in medidas if _soma(regra, m)]
    return sorted(medidas, key=lambda m: m != principal)


def _ordem_diversa(itens):
    """Intercala por medida/dimensão: os primeiros itens (que viram painéis
    e destaques) não repetem o mesmo ângulo várias vezes seguidas."""
    saida, restantes = [], list(itens)
    while restantes:
        escolhido = None
        for item in restantes:
            chave = (item.get("medida"), item.get("dimensao") or tuple(item.get("grupos") or ()))
            if not saida or all(
                    (x.get("medida"), x.get("dimensao") or tuple(x.get("grupos") or ())) != chave
                    for x in saida[-2:]):
                escolhido = item
                break
        escolhido = escolhido or restantes[0]
        saida.append(escolhido)
        restantes.remove(escolhido)
    return saida


def _soma(regra, medida):
    cm = (regra.get("medidas") or {}).get(medida) or {}
    return bool(cm.get("soma") or cm.get("contagem") or cm.get("distintos"))


def _variacao(atual, base):
    """Variação percentual só com base positiva: de -100 para +50 não é
    '-150%' nem de 0 para 80 é 'infinito' — é virada de sinal, e a frase
    certa é o valor absoluto, não um percentual inventado."""
    if base is None or atual is None or not np.isfinite(base) or base <= 0 \
            or not np.isfinite(atual):
        return None
    return float(atual) / float(base) - 1


def _eh_tempo(coluna):
    return (coluna in ("ano_mes", "data", "ano", "mes", "trimestre", "temporada", "season")
            or "ano_mes" in coluna or coluna.startswith("ano_")
            or coluna.endswith("_ano"))


# ------------------------------------------------------------------ score

def score_qualidade(contexto):
    """Nota 0–100 com componentes auditáveis (não é caixa-preta)."""
    projeto = contexto["projeto"]
    cfg_q = (projeto.get("analise") or {}).get("qualidade") or {}
    tabelas = contexto["resultado"].get("tabelas") or {}
    chegaram = sum(r.get("linhas_bronze", 0) for r in tabelas.values())
    aproveitadas = sum(r.get("linhas_silver", 0) for r in tabelas.values())
    duplicadas = sum(r.get("duplicadas", 0) for r in tabelas.values())
    quarentena = sum(r.get("quarentena", 0) for r in tabelas.values())
    qualidade = contexto.get("qualidade") or []
    preenchidos = [min(100.0, max(0.0, float(q.get("preenchido_pct", q.get("preenchido_%")))))
                   for q in qualidade
                   if isinstance(q.get("preenchido_pct", q.get("preenchido_%")), (int, float))
                   and np.isfinite(q.get("preenchido_pct", q.get("preenchido_%")))]
    validacoes = contexto["resultado"].get("validacoes") or []
    componentes = []
    def nota_pct(parte, todo):
        if not todo:
            return 100.0
        return round(min(100.0, max(0.0, 100 * parte / todo)), 1)
    componentes.append(("Cobertura", "linhas aproveitadas ÷ linhas recebidas",
                        nota_pct(aproveitadas, chegaram), 30))
    componentes.append(("Completude", "preenchimento médio das colunas",
                        round(float(np.mean(preenchidos)), 1) if preenchidos else 100.0, 20))
    componentes.append(("Sem duplicidade", "1 − duplicadas ÷ recebidas",
                        nota_pct(chegaram - duplicadas, chegaram), 15))
    # Regras declaradas: bloqueia já virou quarentena (contada acima); alerta e
    # regra de conjunto (volume/frescor) penalizam aqui, sem dupla contagem.
    violacoes = (contexto.get("_qualidade") or {}).get("violacoes") or []
    alertas = sum(1 for v in violacoes if v.get("severidade") == "alerta")
    conjunto = sum(1 for v in violacoes if v.get("severidade") == "bloqueia"
                   and v.get("_indice") is None
                   and v.get("tipo_regra") in {"volume", "frescor"})
    # Conflito de grão e escala misturada publicam número errado com cara
    # de certo: penalizam como quarentena, nunca passam com nota alta.
    conflitos = sum(r.get("conflitos_grao", 0) for r in tabelas.values())
    escalas = sum(len(r.get("alertas_escala") or []) for r in tabelas.values())
    componentes.append(("Dentro das regras",
                        "1 − (separadas para revisão + ½ alertas + volume/frescor "
                        "+ conflitos de grão + escalas misturadas) ÷ recebidas",
                        max(0.0, nota_pct(chegaram - quarentena - 0.5 * alertas - conjunto
                                          - conflitos - escalas * max(chegaram, 1) * 0.05,
                                          chegaram)), 20))
    componentes.append(("Reconciliação", "validações aprovadas (Silver × Gold, grão, ligações)",
                        nota_pct(sum(1 for _, _, ok in validacoes if ok), len(validacoes)), 15))
    pesos = cfg_q.get("pesos") or {}
    def _peso(nome, peso):
        try:
            p = float(pesos.get(nome, peso))
        except (TypeError, ValueError):
            return float(peso)
        return p if np.isfinite(p) and p > 0 else float(peso)
    componentes = [(nome, como, nota, _peso(nome, peso))
                   for nome, como, nota, peso in componentes]
    total_peso = sum(p for *_, p in componentes) or 1
    nota = round(sum(n * p for _, _, n, p in componentes) / total_peso, 1)
    if not chegaram:
        nota = 0.0  # sem nenhum dado não é qualidade perfeita
    return {
        "nota": nota, "componentes": componentes,
        "chegaram": chegaram, "aproveitadas": aproveitadas,
        "duplicadas": duplicadas, "quarentena": quarentena,
        "cobertura": aproveitadas / chegaram if chegaram else 0.0,
        "alertas_regras": alertas,
        "conflitos_grao": conflitos, "alertas_escala": escalas,
        "limiar_verde": float(cfg_q.get("limiar_verde", 90)),
        "limiar_ambar": float(cfg_q.get("limiar_ambar", 75)),
    }


# ------------------------------------------------------------------ rankings

def rankings(contexto):
    """Ranking por dimensão declarada: participação, concentração, extremos, oportunidade."""
    projeto = contexto["projeto"]
    destaques = [str(d).rsplit(".", 1)[-1]
                 for d in cfg._lista((projeto.get("analise") or {}).get("destaques"))]
    saida = []
    for nome, (df, formatos) in contexto.get("relatorios", {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        grupos = _grupos(regra)
        if len(grupos) != 1 or _eh_tempo(grupos[0]) or grupos[0] not in df or len(df) < 2:
            continue
        for medida in _medidas_declaradas(regra, df, formatos, somente_soma=True):
            dados = df[[grupos[0], medida]].copy()
            dados[medida] = pd.to_numeric(dados[medida], errors="coerce")
            dados[grupos[0]] = dados[grupos[0]].map(rotulo_valor)
            dados = dados.dropna(subset=[medida]).groupby(grupos[0], dropna=False)[medida].sum()
            dados = dados.sort_values(ascending=False)
            total = float(dados.sum())
            if not np.isfinite(total) or total <= 0:
                continue
            # Categoria negativa (devolução/estorno) torna a participação
            # sobre o total líquido absurda (90% + 45% = acumulado 136%):
            # nesses casos participação/concentração não se aplicam.
            tem_negativo = bool((dados.values < 0).any())
            participacao = (np.full(len(dados), np.nan) if tem_negativo
                            else dados.values / total)
            tabela = pd.DataFrame({
                _legivel(grupos[0]): [rotulo_valor(v) for v in dados.index],
                _legivel(medida): dados.values,
                "Participação": participacao,
                "Soma até aqui": (np.full(len(dados), np.nan) if tem_negativo
                              else np.cumsum(dados.values) / total),
            })
            oportunidade = _oportunidade(df, grupos[0], medida, formatos)
            saida.append({
                "relatorio": nome, "titulo": regra.get("titulo") or _legivel(nome),
                "descricao": regra.get("descricao") or "",
                "filtro": regra.get("filtro") or "",
                "dimensao": grupos[0], "medida": medida, "formato": formatos.get(medida, "decimal"),
                "tabela": tabela, "total": total, "destaque": grupos[0] in destaques,
                "top3_share": (None if tem_negativo
                               else float(dados.head(3).sum() / total)),
                "tem_negativo": tem_negativo,
                "oportunidade": oportunidade,
            })
    # sem duplicar o mesmo ângulo vindo de relatórios diferentes
    vistos, unicos = set(), []
    for r in saida:
        chave = (r["dimensao"], r["medida"])
        if chave not in vistos:
            vistos.add(chave); unicos.append(r)
    unicos.sort(key=lambda r: (not r["destaque"], -len(r["tabela"])))
    return _ordem_diversa(unicos)


def _oportunidade(df, dimensao, medida, formatos):
    """Item com valor médio alto e volume baixo: potencial, não certeza."""
    numericas = [c for c in df.columns if c != dimensao and c != medida
                 and pd.api.types.is_numeric_dtype(df[c])]
    volume = next((c for c in numericas if any(k in c for k in
                   ("unidade", "quantidade", "pedido", "cliente", "resposta", "chamado"))), None)
    if not volume or len(df) < 4:
        return None
    dados = df[[dimensao, medida, volume]].copy()
    for c in (medida, volume):
        dados[c] = pd.to_numeric(dados[c], errors="coerce")
    dados = dados.dropna().groupby(dimensao, dropna=False).sum(numeric_only=True)
    dados = dados[dados[volume] > 0]
    if len(dados) < 4:
        return None
    dados["medio"] = dados[medida] / dados[volume]
    dados["share"] = dados[medida] / dados[medida].sum()
    candidatos = dados[(dados["medio"] >= dados["medio"].median())
                       & (dados["share"] <= dados["share"].median())]
    if candidatos.empty:
        return None
    nome = candidatos["medio"].idxmax()
    return {"item": rotulo_valor(nome), "medio": float(candidatos.loc[nome, "medio"]),
            "share": float(candidatos.loc[nome, "share"]), "volume": volume}


# ------------------------------------------------------------------ tendências

def tendencias(contexto):
    """Série mensal/anual com variação, mesmo período do ano anterior e média móvel."""
    projeto = contexto["projeto"]
    saida = []
    for nome, (df, formatos) in contexto.get("relatorios", {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        grupos = _grupos(regra)
        if not grupos or not _eh_tempo(grupos[0]) or grupos[0] not in df:
            continue
        for medida in _medidas_declaradas(regra, df, formatos,
                                           somente_soma=len(grupos) > 1):
            serie = df.groupby(grupos[0], dropna=False)[medida].sum(min_count=1).dropna()
            ordem = pd.to_datetime(serie.index.astype(str), errors="coerce")
            if ordem.notna().all():
                serie = serie.iloc[ordem.argsort()]
            else:
                serie = serie.sort_index()
            if len(serie) < 2:
                continue
            valores = serie.astype(float)
            if grupos[0] == "ano_mes":
                # Buraco na série (mês sem linha): sem a grade, a "variação do
                # mês" comparava 2 meses como 1 e o "ano anterior" caía no
                # mês errado. Grade completa, buraco = sem dado (NaN).
                meses = pd.to_datetime(valores.index.astype(str), errors="coerce")
                if meses.notna().all():
                    grade = pd.period_range(meses.min(), meses.max(), freq="M")
                    valores.index = meses.strftime("%Y-%m")
                    valores = valores.reindex(grade.strftime("%Y-%m"))
            def _pct(serie_v, passo=1):
                base = serie_v.shift(passo)
                return pd.Series(
                    [_variacao(a, b) if pd.notna(a) and pd.notna(b) else np.nan
                     for a, b in zip(serie_v, base)], index=serie_v.index,
                    dtype=float)
            variacao = _pct(valores)
            # mesmo período do ano anterior: 12 meses atrás (ou 1 ano, se anual)
            # "ano anterior" só existe em ano_mes (12 meses) e ano (1 ano);
            # em mes/data/trimestre o passo 1 é período anterior, não ano.
            passo = 12 if grupos[0] == "ano_mes" else 1 if grupos[0] == "ano" else None
            variacao_ano = (_pct(valores, passo)
                            if passo and len(valores) > passo else pd.Series(dtype=float))
            tabela = pd.DataFrame({
                "Período": [rotulo_valor(v) for v in valores.index],
                _legivel(medida): valores.values,
                "Variação no período": variacao.values,
                "Vs. mesmo período do ano anterior": (variacao_ano.reindex(valores.index).values
                                                     if len(variacao_ano) else [np.nan] * len(valores)),
                "Média móvel (3 períodos)": valores.rolling(3, min_periods=1).mean().values,
            })
            saida.append({
                "relatorio": nome, "titulo": regra.get("titulo") or _legivel(nome),
                "descricao": regra.get("descricao") or "",
                "filtro": regra.get("filtro") or "",
                "medida": medida, "dimensao": grupos[0],
                "formato": formatos.get(medida, "decimal"),
                "tabela": tabela, "serie": valores,
                "crescimento_total": _variacao(
                    valores.dropna().iloc[-1] if valores.notna().any() else None,
                    valores.dropna().iloc[0] if valores.notna().any() else None),
                })
    vistos, unicos = set(), []
    for t in saida:
        chave = (t["medida"],)
        if chave not in vistos:
            vistos.add(chave); unicos.append(t)
    return _ordem_diversa(unicos)


# ------------------------------------------------------------------ cruzamentos e distribuição

def cruzamentos(contexto, limite=4):
    """Dimensão × dimensão: melhor combinação e concentração."""
    projeto = contexto["projeto"]
    saida = []
    for nome, (df, formatos) in contexto.get("relatorios", {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        grupos = [g for g in _grupos(regra) if not _eh_tempo(g)]
        if len(grupos) != 2 or any(g not in df for g in grupos) or len(df) < 4:
            continue
        for medida in _medidas_declaradas(regra, df, formatos, somente_soma=True):
            dados = df[grupos + [medida]].copy()
            dados[medida] = pd.to_numeric(dados[medida], errors="coerce")
            dados = dados.dropna(subset=[medida])
            for g in grupos:
                dados[g] = dados[g].map(rotulo_valor)
            dados = (dados.groupby(grupos, dropna=False)[medida].sum()
                     .reset_index().sort_values(medida, ascending=False))
            total = float(dados[medida].sum())
            if not np.isfinite(total) or total <= 0:
                continue
            tabela = dados.head(15).copy()
            tem_negativo = bool((dados[medida] < 0).any())
            tabela["Participação"] = (np.nan if tem_negativo
                                      else tabela[medida] / total)
            for g in grupos:
                tabela[g] = tabela[g].map(rotulo_valor)
            tabela.columns = [_legivel(c) if c != "Participação" else c for c in tabela.columns]
            saida.append({"relatorio": nome, "titulo": regra.get("titulo") or _legivel(nome),
                          "descricao": regra.get("descricao") or "",
                          "filtro": regra.get("filtro") or "", "grupos": grupos,
                          "medida": medida, "formato": formatos.get(medida, "decimal"),
                          "tabela": tabela, "total": total,
                          "melhor": dados.iloc[0],
                          "share_melhor": (None if tem_negativo
                                           else float(dados.iloc[0][medida] / total))})
            if len(saida) >= limite * 3:
                break
    vistos, unicos = set(), []
    for cz in saida:
        chave = (tuple(cz["grupos"]), cz["medida"])
        if chave not in vistos:
            vistos.add(chave); unicos.append(cz)
    return _ordem_diversa(unicos)[:limite]


def distribuicoes(contexto):
    """Distribuição robusta das medidas numéricas do Silver (mediana/quartis)."""
    projeto = contexto["projeto"]
    linhas = []
    for nt, df in (contexto.get("silver") or {}).items():
        colunas_cfg = ((projeto.get("tabelas") or {}).get(nt) or {}).get("colunas") or {}
        for coluna, c in colunas_cfg.items():
            c = c or {}
            if c.get("tipo") not in ("numero", "inteiro") or coluna not in df:
                continue
            if any(k in coluna.split("_") for k in ("id", "codigo", "cod", "ano", "temporada", "season")):
                continue  # identificador/ano não é medida: distribuição dele não informa
            serie = pd.to_numeric(df[coluna], errors="coerce").dropna()
            if len(serie) < 10 or serie.nunique() < 3:
                continue
            q1, mediana, q3 = serie.quantile([0.25, 0.5, 0.75])
            iqr = q3 - q1
            atipicos = int(((serie < q1 - 3 * iqr) | (serie > q3 + 3 * iqr)).sum()) if iqr > 0 else 0
            linhas.append({
                "Tabela": _legivel(nt), "Medida": _legivel(coluna), "Registros": len(serie),
                "Mínimo": float(serie.min()), "Metade do meio começa em": float(q1),
                "Mediana (valor típico)": float(mediana), "Metade do meio termina em": float(q3),
                "Máximo": float(serie.max()), "Média": float(serie.mean()),
                "Valores muito fora do padrão": atipicos,
                "_moeda": any(k in coluna for k in ("valor", "preco", "salario", "custo", "receita",
                                                     "amount", "revenue", "price", "salary", "cost",
                                                     "importe", "precio", "ingreso", "gasto")),
            })
    return pd.DataFrame(linhas)


# ------------------------------------------------------------------ fluxo (RH)

_PARES_FLUXO = [("admissao", "desligamento"), ("contratacao", "demissao"),
                ("data_admissao", "data_desligamento"), ("entrada", "saida")]


def fluxo(contexto):
    """Entrada × saída por ano e recorte (admitidos/demitidos, saldo, turnover)."""
    projeto = contexto["projeto"]
    cfg_fluxo = (projeto.get("analise") or {}).get("fluxo") or {}
    silver = contexto.get("silver") or {}
    tabela = cfg_fluxo.get("tabela")
    if not tabela:  # detecção pelo par de colunas conhecido
        for nt, df in silver.items():
            for entrada, saida_ in _PARES_FLUXO:
                if entrada in df.columns and saida_ in df.columns:
                    tabela, cfg_fluxo = nt, {"entrada": entrada, "saida": saida_}
                    break
            if tabela:
                break
    if not tabela or tabela not in silver:
        return None
    df = silver[tabela]
    entrada, saida_ = cfg_fluxo.get("entrada"), cfg_fluxo.get("saida")
    if entrada not in df.columns:
        return None
    rot_e = cfg_fluxo.get("rotulo_entrada", "Entradas")
    rot_s = cfg_fluxo.get("rotulo_saida", "Saídas")
    datas_e = pd.to_datetime(df[entrada], errors="coerce")
    datas_s = (pd.to_datetime(df[saida_], errors="coerce") if saida_ in df.columns
               else pd.Series(pd.NaT, index=df.index))
    anos = sorted({int(a) for a in pd.concat([datas_e, datas_s]).dropna().dt.year
                   if 1950 <= a <= 2100})
    if not anos:
        return None
    linhas, quadro = [], 0
    for ano in anos:
        entraram = int((datas_e.dt.year == ano).sum())
        sairam = int((datas_s.dt.year == ano).sum())
        quadro_antes = quadro
        # quadro no início do ano: entrou antes e ainda não saiu
        quadro_antes = int(((datas_e.dt.year < ano)
                            & (datas_s.isna() | (datas_s.dt.year >= ano))).sum())
        quadro = quadro_antes + entraram - sairam
        medio = (quadro_antes + quadro) / 2
        linhas.append({"Ano": ano, rot_e: entraram, rot_s: sairam,
                       "Saldo": entraram - sairam, "Quadro no fim do ano": quadro,
                       "Rotatividade (saídas ÷ quadro médio)": sairam / medio if medio else np.nan})
    por_ano = pd.DataFrame(linhas)
    recortes = {}
    for recorte in cfg._lista(cfg_fluxo.get("recortes")) or [
            c for c in ("departamento", "area", "uf", "cidade", "cargo") if c in df.columns][:2]:
        if recorte not in df.columns:
            continue
        base = pd.DataFrame({"grupo": df[recorte].map(rotulo_valor),
                             "entrou": datas_e.notna(), "saiu": datas_s.notna()})
        agg = base.groupby("grupo").agg(**{rot_e: ("entrou", "sum"), rot_s: ("saiu", "sum")})
        agg["Saldo"] = agg[rot_e] - agg[rot_s]
        agg["Quadro atual"] = agg[rot_e] - agg[rot_s]
        recortes[_legivel(recorte)] = agg.sort_values(rot_s, ascending=False).reset_index() \
            .rename(columns={"grupo": _legivel(recorte)})
    return {"tabela": tabela, "rotulo_entrada": rot_e, "rotulo_saida": rot_s,
            "por_ano": por_ano, "recortes": recortes,
            "ativos": int(datas_s.isna().sum()), "total": len(df)}


# ------------------------------------------------------------------ resultado pareado

def resultados(contexto):
    """Confronto pareado declarado: vitória/empate/derrota, forma, casa×fora.

    Genérico: qualquer linha com duas entidades e dois valores comparáveis
    (partida, disputa comercial, meta × realizado por dupla). Só roda com
    ``analise.resultado`` declarado — sem declaração, nada é adivinhado.
    Pontos (3/1/0 por padrão) e rótulos são configuração do projeto.
    """
    projeto = contexto["projeto"]
    cfg_r = (projeto.get("analise") or {}).get("resultado") or {}
    if not isinstance(cfg_r, dict) or not cfg_r:
        return None
    silver = contexto.get("silver") or {}
    tabela = cfg_r.get("tabela")
    df = silver.get(tabela) if tabela else None
    if df is None and len(silver) == 1:
        df = next(iter(silver.values()))
    cols = [cfg_r.get(k) for k in ("entidade_a", "entidade_b", "valor_a", "valor_b")]
    if df is None or any(c not in df.columns for c in cols):
        return None
    ea, eb, va, vb = cols
    dados = df.copy()
    dados[va] = pd.to_numeric(dados[va], errors="coerce")
    dados[vb] = pd.to_numeric(dados[vb], errors="coerce")
    dados = dados.dropna(subset=[va, vb, ea, eb])
    if len(dados) < 4:
        return None
    col_data = cfg_r.get("data") if cfg_r.get("data") in dados.columns else None
    col_periodo_exp = cfg_r.get("periodo") if cfg_r.get("periodo") in dados.columns else None
    rot_periodo = cfg_r.get("rotulo_periodo") or "Períodos"
    if col_data:
        dados["_data"] = pd.to_datetime(dados[col_data], errors="coerce")
        dados = dados.sort_values("_data", kind="stable")
    pv = float(cfg_r.get("pontos_vitoria", 3)); pe = float(cfg_r.get("pontos_empate", 1))
    rot_ent = cfg_r.get("rotulo_entidade") or "Entidade"
    rot_val = cfg_r.get("rotulo_valor") or "Valor"
    rot_a = cfg_r.get("rotulo_a") or "em casa"
    rot_b = cfg_r.get("rotulo_b") or "fora"
    # visão longa: uma linha por entidade por confronto
    partes = []
    for lado, ent, adv, pro, contra in (("a", ea, eb, va, vb), ("b", eb, ea, vb, va)):
        parte = pd.DataFrame({
            "entidade": dados[ent].map(rotulo_valor),
            "adversario": dados[adv].map(rotulo_valor),
            "lado": rot_a if lado == "a" else rot_b,
            "pro": dados[pro].astype(float), "contra": dados[contra].astype(float),
            "_data": dados["_data"] if col_data else pd.NaT,
            "_periodo": dados[col_periodo_exp] if col_periodo_exp else None,
            "_ordem": range(len(dados))})
        partes.append(parte)
    longo = pd.concat(partes, ignore_index=True).sort_values(
        ["_data", "_ordem"], kind="stable") if col_data else pd.concat(partes)
    longo["resultado"] = np.where(longo["pro"] > longo["contra"], "V",
                           np.where(longo["pro"] == longo["contra"], "E", "D"))
    longo["pontos"] = longo["resultado"].map({"V": pv, "E": pe, "D": 0.0})
    try:
        janela = int(cfg_r.get("forma_janela", 5))
    except (TypeError, ValueError):
        janela = 5
    if janela < 1:
        janela = 5
    linhas = []
    for entidade, g in longo.groupby("entidade", sort=False):
        g = g.sort_values(["_data", "_ordem"], kind="stable") if col_data else g
        ult = g.tail(janela)
        # sequência atual: mesmo resultado repetido do fim para trás
        seq, ultimo = 0, g["resultado"].iloc[-1]
        for r in reversed(g["resultado"].tolist()):
            if r != ultimo: break
            seq += 1
        invicto = 0
        for r in reversed(g["resultado"].tolist()):
            if r == "D": break
            invicto += 1
        casa = g[g["lado"] == rot_a]; fora = g[g["lado"] == rot_b]
        def aprov(x): return float(x["pontos"].sum() / (pv * len(x))) if len(x) and pv else np.nan
        linhas.append({
            rot_ent: entidade, "Confrontos": len(g),
            rot_periodo: int(g["_periodo"].nunique()) if col_periodo_exp else len(g),
            "Vitórias": int((g["resultado"] == "V").sum()),
            "Empates": int((g["resultado"] == "E").sum()),
            "Derrotas": int((g["resultado"] == "D").sum()),
            f"{rot_val} a favor": float(g["pro"].sum()),
            f"{rot_val} contra": float(g["contra"].sum()),
            "Saldo": float(g["pro"].sum() - g["contra"].sum()),
            "Pontos": float(g["pontos"].sum()),
            "Aproveitamento": aprov(g),
            f"Aproveitamento {rot_a}": aprov(casa),
            f"Aproveitamento {rot_b}": aprov(fora),
            f"Forma (últimos {janela})": "".join(ult["resultado"]),
            "Último confronto na base": (g["_data"].max().strftime("%d/%m/%Y")
                                         if col_data and pd.notna(g["_data"].max())
                                         else "sem data declarada"),
            f"Pontos nos últimos {janela}": float(ult["pontos"].sum()),
            "Sequência mais recente (V/E/D seguidos)": f"{seq}{ultimo}",
            "Invicto há": invicto,
            "Sem sofrer": float((g["contra"] == 0).mean()),
            "Sem marcar": float((g["pro"] == 0).mean()),
            "Ambos marcam": float(((g["pro"] > 0) & (g["contra"] > 0)).mean()),
            "Pontos por " + rot_val.lower() + " a favor":
                float(g["pontos"].sum() / g["pro"].sum()) if g["pro"].sum() else np.nan,
        })
    classificacao = pd.DataFrame(linhas).sort_values(
        ["Pontos", "Vitórias", "Saldo", f"{rot_val} a favor"], ascending=False
    ).reset_index(drop=True)
    classificacao.insert(0, "Posição", range(1, len(classificacao) + 1))
    # distribuição dos resultados do confronto (lado A × empate × lado B)
    total = len(dados)
    dist = pd.DataFrame([
        {"Resultado": f"Vitória de quem joga {rot_a}",
         "Confrontos": int((dados[va] > dados[vb]).sum())},
        {"Resultado": "Empate", "Confrontos": int((dados[va] == dados[vb]).sum())},
        {"Resultado": f"Vitória de quem joga {rot_b}",
         "Confrontos": int((dados[va] < dados[vb]).sum())}])
    dist["Participação"] = dist["Confrontos"] / total
    def _placar(v):
        v = float(v)
        return str(int(v)) if v.is_integer() else f"{v:g}".replace(".", ",")
    placares = (dados[va].map(_placar) + " x " +
                dados[vb].map(_placar)).value_counts().head(10)
    dist_placares = pd.DataFrame({"Placar": placares.index,
                                  "Confrontos": placares.values})
    dist_placares["Participação"] = dist_placares["Confrontos"] / total
    # confronto direto: pares mais frequentes, com vitórias de cada lado
    pares = longo.groupby(["entidade", "adversario"]).agg(
        confrontos=("resultado", "size"),
        vitorias=("resultado", lambda s: int((s == "V").sum())),
        empates=("resultado", lambda s: int((s == "E").sum())),
        derrotas=("resultado", lambda s: int((s == "D").sum())),
        pro=("pro", "sum"), contra=("contra", "sum")).reset_index()
    pares = pares[pares["entidade"] < pares["adversario"]].sort_values(
        "confrontos", ascending=False).head(15)
    confronto = pd.DataFrame({
        "Confronto": pares["entidade"] + " × " + pares["adversario"],
        "Confrontos": pares["confrontos"].values,
        f"Vitórias do {rot_ent.lower()} da esquerda": pares["vitorias"].values,
        "Empates entre os dois": pares["empates"].values,
        f"Vitórias do {rot_ent.lower()} da direita": pares["derrotas"].values,
        f"{rot_val} do {rot_ent.lower()} da esquerda": pares["pro"].values,
        f"{rot_val} do {rot_ent.lower()} da direita": pares["contra"].values})
    # evolução acumulada de pontos por período (top entidades)
    evolucao = None
    col_periodo = cfg_r.get("periodo") if cfg_r.get("periodo") in dados.columns else None
    if col_periodo:
        mapa = {}
        for lado, ent, pro, contra in (("a", ea, va, vb), ("b", eb, vb, va)):
            tmp = pd.DataFrame({"entidade": dados[ent].map(rotulo_valor),
                                "periodo": dados[col_periodo],
                                "pontos": np.where(dados[pro] > dados[contra], pv,
                                            np.where(dados[pro] == dados[contra], pe, 0.0))})
            mapa[lado] = tmp
        por_periodo = pd.concat(mapa.values()).groupby(
            ["periodo", "entidade"])["pontos"].sum().unstack(fill_value=0).sort_index()
        top = classificacao[rot_ent].head(5).tolist()
        evolucao = por_periodo[[c for c in top if c in por_periodo]].cumsum().reset_index()
        evolucao.columns = ["Período"] + [str(c) for c in evolucao.columns[1:]]
    # --- período e referência explícitos (nenhuma pergunta vaga) ---
    if col_data and dados["_data"].notna().any():
        d_ini, d_fim = dados["_data"].min(), dados["_data"].max()
        periodo_texto = f"{d_ini.strftime('%d/%m/%Y')} a {d_fim.strftime('%d/%m/%Y')}"
        referencia = d_fim.strftime("%d/%m/%Y")
    else:
        periodo_texto, referencia = "período sem data declarada", "sem data declarada"
    if col_periodo_exp:
        p_ini, p_fim = dados[col_periodo_exp].min(), dados[col_periodo_exp].max()
        periodo_curto = (f"{int(p_ini)} a {int(p_fim)}"
                         if float(p_ini).is_integer() and float(p_fim).is_integer()
                         else f"{p_ini} a {p_fim}")
    else:
        periodo_curto = periodo_texto
    # --- estatísticas declaradas por confronto (posse, escanteios...) ---
    # Só entram colunas declaradas em analise.resultado.estatisticas;
    # valor ausente (NaN) é lacuna da fonte, nunca zero inventado.
    estatisticas = {}
    for decl in cfg_r.get("estatisticas") or []:
        if not isinstance(decl, dict):
            continue
        ca, cb = decl.get("coluna_a"), decl.get("coluna_b")
        if ca not in dados.columns or cb not in dados.columns:
            continue
        rot_est = decl.get("rotulo") or _legivel(ca)
        partes_est = []
        for ent, col, adv_col in ((ea, ca, cb), (eb, cb, ca)):
            partes_est.append(pd.DataFrame({
                "entidade": dados[ent].map(rotulo_valor),
                "valor": pd.to_numeric(dados[col], errors="coerce"),
                "adversario_valor": pd.to_numeric(dados[adv_col], errors="coerce"),
                "_periodo": dados[col_periodo_exp] if col_periodo_exp else None,
                "_data": dados["_data"] if col_data else pd.NaT}))
        longo_est = pd.concat(partes_est, ignore_index=True).dropna(subset=["valor"])
        if len(longo_est) < 20:
            continue
        por_ent = longo_est.groupby("entidade").agg(
            media=("valor", "mean"), jogos_com_dado=("valor", "size"),
            temporadas=("_periodo", "nunique") if col_periodo_exp else ("valor", "size")
        ).reset_index().rename(columns={"entidade": rot_ent})
        por_ent = por_ent.merge(
            classificacao[[rot_ent, "Aproveitamento", "Confrontos",
                           f"{rot_val} a favor"]], on=rot_ent, how="left")
        por_ent[f"{rot_val} por confronto"] = (
            por_ent[f"{rot_val} a favor"] / por_ent["Confrontos"])
        por_per = None
        if col_periodo_exp:
            por_per = longo_est.groupby("_periodo").agg(
                media=("valor", "mean"), jogos_com_dado=("valor", "size")
            ).reset_index().rename(columns={"_periodo": rot_periodo.rstrip("s")})
        estatisticas[decl.get("id") or rot_est] = {
            "rotulo": rot_est, "formato": decl.get("formato") or "decimal",
            "unidade": decl.get("unidade") or "", "visao": decl.get("visao"),
            "par": decl.get("par"), "por_entidade": por_ent,
            "por_periodo": por_per,
            "jogos_com_dado": int(longo_est["valor"].size),
            "confrontos_com_dado": int(longo_est["valor"].size // 2),
            "periodos_com_dado": (sorted(longo_est["_periodo"].dropna().unique().tolist())
                                  if col_periodo_exp else []),
            "media_geral": float(longo_est["valor"].mean())}
    # --- recortes de tempo não-ranking: turno, fase e década ---
    recortes_tempo = {}
    def _agregar_recorte(rotulos_recorte):
        tmp = pd.DataFrame({
            "recorte": rotulos_recorte,
            "valor_total": dados[va] + dados[vb],
            "vitoria_a": (dados[va] > dados[vb]).astype(float),
            "empate": (dados[va] == dados[vb]).astype(float),
            "vitoria_b": (dados[va] < dados[vb]).astype(float)})
        agg = tmp.groupby("recorte", sort=False).agg(
            Confrontos=("valor_total", "size"),
            **{f"{rot_val} por confronto": ("valor_total", "mean"),
               f"Vitória de quem joga {rot_a}": ("vitoria_a", "mean"),
               "Empate": ("empate", "mean"),
               f"Vitória de quem joga {rot_b}": ("vitoria_b", "mean")})
        return agg.reset_index().rename(columns={"recorte": "Recorte"})
    col_rodada = cfg_r.get("rodada") if cfg_r.get("rodada") in dados.columns else None
    if col_rodada and col_periodo_exp:
        rod = pd.to_numeric(dados[col_rodada], errors="coerce")
        max_rod = dados.groupby(col_periodo_exp)[col_rodada].transform(
            lambda x: pd.to_numeric(x, errors="coerce").max())
        fracao = rod / max_rod
        recortes_tempo["turno"] = _agregar_recorte(np.where(
            fracao <= 0.5, "1º turno (ida)", "2º turno (volta)"))
        recortes_tempo["fase"] = _agregar_recorte(pd.cut(
            fracao, bins=[0, 0.25, 0.5, 0.75, 1.0],
            labels=["1º quarto da temporada", "2º quarto da temporada",
                    "3º quarto da temporada", "Último quarto da temporada"],
            include_lowest=True).astype(str))
    if col_periodo_exp and pd.api.types.is_numeric_dtype(dados[col_periodo_exp]):
        decada_ini = (dados[col_periodo_exp] // 10 * 10).astype(int)
        rot_dec = decada_ini.map(
            lambda d: f"{max(d, int(dados[col_periodo_exp].min()))}–"
                      f"{min(d + 9, int(dados[col_periodo_exp].max()))}")
        recortes_tempo["decada"] = _agregar_recorte(rot_dec)
    return {"tabela": tabela, "rotulo_entidade": rot_ent, "rotulo_valor": rot_val,
            "periodo_texto": periodo_texto, "periodo_curto": periodo_curto,
            "referencia": referencia, "estatisticas": estatisticas,
            "recortes_tempo": recortes_tempo,
            "lacunas": cfg_r.get("lacunas") or [],
            "inventario": cfg_r.get("inventario_variaveis") or [],
            "rotulo_a": rot_a, "rotulo_b": rot_b, "janela": janela,
            "rotulo_periodo": rot_periodo,
            "classificacao": classificacao, "distribuicao": dist,
            "placares": dist_placares, "confronto_direto": confronto,
            "evolucao": evolucao, "confrontos": total,
            "media_valor": float((dados[va].sum() + dados[vb].sum()) / total),
            "ambos_marcam": float(((dados[va] > 0) & (dados[vb] > 0)).mean()),
            "sem_gols": float(((dados[va] == 0) & (dados[vb] == 0)).mean())}


# ------------------------------------------------------------------ eventos

def eventos(contexto):
    """Média por dia em evento × fora de evento, pela medida principal do fato."""
    calendario = contexto.get("calendario")
    if calendario is None or not len(calendario) or "evento_principal" not in calendario:
        return None
    projeto = contexto["projeto"]
    for nome, (df, formatos) in contexto.get("relatorios", {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        if "evento_principal" not in _grupos(regra):
            continue
        medida = _medida_principal(regra, df, formatos)
        if not medida:
            continue
        return {"titulo": regra.get("titulo") or _legivel(nome), "tabela": df,
                "medida": medida, "formato": formatos.get(medida, "decimal")}
    return None


# ------------------------------------------------------------------ descobertas

def _exposicao(contexto, dimensao):
    """Exposição por categoria: registros e períodos distintos na fonte.

    Sem normalizar por exposição, quem disputou 1 temporada parece "pequeno"
    perto de quem disputou 23 — conclusão trivial e errada. Devolve
    {categoria: (registros, períodos)} ou {} sem fonte com a dimensão.
    """
    for df in (contexto.get("silver") or {}).values():
        if dimensao not in df or not len(df):
            continue
        periodo = next((c for c in ("temporada", "ano", "ano_mes", "periodo")
                        if c in df), None)
        saida = {}
        for valor, g in df.groupby(dimensao, dropna=False):
            saida[rotulo_valor(valor)] = (
                len(g), int(g[periodo].nunique()) if periodo else None)
        return saida
    return {}



def descobertas(contexto, ranks, tends, cruzes, fluxo_dados, score):
    """Top descobertas ranqueadas por impacto: fato, hipótese e recomendação."""
    achados, nao_comparaveis = [], []
    contexto["_nao_comparaveis"] = nao_comparaveis
    def add(titulo, fato, hipotese, recomendacao, impacto):
        achados.append({"titulo": titulo, "fato": fato, "hipotese": hipotese,
                        "recomendacao": recomendacao, "impacto": round(float(impacto), 1)})
    triviais = {"status", "situacao", "evento_principal", "classificacao", "tipo_evento"}
    for r in [x for x in ranks if x["dimensao"] not in triviais][:6]:
        tab, dim, med = r["tabela"], _legivel(r["dimensao"]).lower(), _legivel(r["medida"]).lower()
        lider, ultimo = tab.iloc[0], tab.iloc[-1]
        # Com 3 categorias ou menos, "os 3 primeiros somam 100%" é verdade
        # por definição, não concentração: não vira fato nem recomendação.
        poucos = len(tab) <= 3
        participacao_lider = lider["Participação"]
        add(f"{lider.iloc[0]} lidera em {med}",
            (f"{lider.iloc[0]} lidera {med} com "
             f"{fmt_valor(lider.iloc[1], r['formato'])}; há categorias "
             f"negativas, então participação sobre o "
             f"total líquido não se aplica."
             if r.get("tem_negativo") else
             f"{lider.iloc[0]} responde por {fmt_pct(participacao_lider)} de {med} "
             f"({fmt_valor(lider.iloc[1], r['formato'])} de {fmt_valor(r['total'], r['formato'])})"
             + (f"; são só {len(tab)} {dim}s neste recorte."
                if poucos else
                f"; os 3 primeiros somam {fmt_pct(r['top3_share'])}.")),
            f"Concentração alta pode ser força (foco) ou risco (dependência de poucos {dim}s) — "
            "o dado sozinho não diz qual dos dois.",
            (f"Proteja o líder (capacidade, qualidade e continuidade); com "
             f"poucos {dim}s, acompanhe a participação de cada um."
             if poucos else
             f"Proteja o líder (capacidade, qualidade e continuidade) e defina um plano para reduzir a "
             f"dependência se os 3 primeiros passarem de 70%."),
            40 + 60 * (float(participacao_lider)
                       if pd.notna(participacao_lider) else 0.5))
        if (len(tab) >= 4 and pd.notna(ultimo["Participação"])
                and float(ultimo["Participação"]) < 0.02):
            exposicao = _exposicao(contexto, r["dimensao"])
            registros, periodos = exposicao.get(str(ultimo.iloc[0]), (None, None))
            exposicoes = [v[0] for v in exposicao.values()] or [0]
            mediana_exp = float(pd.Series(exposicoes).median()) or 1.0
            # Pouca exposição (disputou pouquíssimas temporadas/registros):
            # não é descoberta de desempenho, é falta de base comparável.
            if registros is not None and registros < 0.25 * mediana_exp:
                if any(d["categoria"] == str(ultimo.iloc[0])
                       and d["dimensao"] == dim for d in nao_comparaveis):
                    continue
                nao_comparaveis.append({
                    "categoria": str(ultimo.iloc[0]), "dimensao": dim,
                    "medida": med,
                    "fato": (f"{ultimo.iloc[0]} soma {fmt_valor(ultimo.iloc[1], r['formato'])} "
                             f"({fmt_pct(ultimo['Participação'])} do total), mas com pouca "
                             f"exposição: {registros} registros"
                             + (f" em {periodos} período(s)" if periodos else "")
                             + f", contra uma mediana de {mediana_exp:.0f} registros "
                             f"por {dim}. Pouca exposição, não comparável: o total "
                             "baixo reflete quanto participou, não desempenho."),
                })
            else:
                taxa = (f" Normalizando pela exposição, são "
                        f"{float(ultimo.iloc[1]) / registros:.2f} de {med} por registro "
                        f"({registros} registros)."
                        if registros else "")
                add(f"{ultimo.iloc[0]} tem a menor participação em {med}",
                    f"{ultimo.iloc[0]} é o menor {dim}: {fmt_valor(ultimo.iloc[1], r['formato'])} "
                    f"({fmt_pct(ultimo['Participação'])} do total).{taxa}",
                    f"Com exposição comparável aos demais {dim}s, a "
                    "participação baixa não se explica só por ter participado menos; "
                    "a causa não está nestes dados e precisa ser validada com a área.",
                    f"Investigue com a área responsável por {dim} o que limita "
                    f"{ultimo.iloc[0]} e defina se há ação possível neste domínio "
                    "antes de tratar como prioridade.",
                    25 + 30 * (1 - float(ultimo["Participação"])))
        if r["oportunidade"]:
            op = r["oportunidade"]
            add(f"Oportunidade: {op['item']}",
                f"{op['item']} tem valor médio alto ({fmt_valor(op['medio'], r['formato'])} por "
                f"{_legivel(op['volume']).lower()}) mas só {fmt_pct(op['share'])} de participação.",
                "O valor por registro já é alto; a participação baixa acompanha "
                "volume baixo — hipótese a validar com a área responsável.",
                f"Valide com a área responsável por {dim} se há ação possível "
                "para ampliar a participação e meça o efeito antes de escalar.",
                55)
    for t in tends[:4]:
        serie, med = t["serie"], _legivel(t["medida"]).lower()
        if len(serie) >= 3:
            ultimo, anterior = float(serie.iloc[-1]), float(serie.iloc[-2])
            var = _variacao(ultimo, anterior)
            if var is not None and abs(var) >= 0.05:
                direcao = "subiu" if var > 0 else "caiu"
                add(f"{_legivel(t['medida'])} {direcao} {fmt_pct(abs(var))} no último período",
                    f"{rotulo_valor(serie.index[-1])} fechou em {fmt_valor(ultimo, t['formato'])}, "
                    f"contra {fmt_valor(anterior, t['formato'])} em {rotulo_valor(serie.index[-2])}.",
                    "Pode ser efeito do calendário, mudança de exposição ou mudança "
                    "real no comportamento medido; compare com um período comparável "
                    "anterior (mesma base e exposição) antes de concluir.",
                    "Confirme se o período está completo e cruze com o calendário de eventos; "
                    "se a variação se repetir por 2–3 períodos, trate como tendência.",
                    45 + min(abs(var), 1) * 50)
        if t["crescimento_total"] is not None and abs(t["crescimento_total"]) >= 0.2 and len(serie) >= 6:
            # exposição mudou (ex.: formato do campeonato, 552 -> 380
            # partidas)? normaliza por unidade antes de concluir queda
            exposicao_t = next((x for x in tends if x is not t
                                and x["dimensao"] == t["dimensao"]
                                and any(k in x["medida"] for k in
                                        ("partida", "registro", "jogo", "quantidade"))), None)
            fato_traj = (f"De {fmt_valor(float(serie.iloc[0]), t['formato'])} ({rotulo_valor(serie.index[0])}) "
                f"para {fmt_valor(float(serie.iloc[-1]), t['formato'])} ({rotulo_valor(serie.index[-1])}).")
            titulo_traj = f"Trajetória de {med}: {fmt_pct(t['crescimento_total'], sinal=True)} no período analisado"
            if exposicao_t is not None:
                exp = exposicao_t["serie"].reindex(serie.index)
                if exp.notna().all() and (exp > 0).all() and abs(exp.iloc[-1] / exp.iloc[0] - 1) >= 0.1:
                    por_unidade = serie / exp
                    var_unidade = float(por_unidade.iloc[-1] / por_unidade.iloc[0] - 1)
                    titulo_traj = (f"Trajetória de {med} por {_legivel(exposicao_t['medida']).lower()[:-1] if _legivel(exposicao_t['medida']).lower().endswith('s') else _legivel(exposicao_t['medida']).lower()}: "
                                   f"{fmt_pct(var_unidade, sinal=True)} (normalizado pela exposição)")
                    fato_traj += (f" A exposição mudou no período ({_legivel(exposicao_t['medida']).lower()}: "
                                  f"{fmt_valor(float(exp.iloc[0]), 'inteiro')} para "
                                  f"{fmt_valor(float(exp.iloc[-1]), 'inteiro')}), então o total bruto "
                                  f"({fmt_pct(t['crescimento_total'], sinal=True)}) mistura formato com desempenho; "
                                  f"por unidade, foi de {fmt_valor(float(por_unidade.iloc[0]), 'decimal')} para "
                                  f"{fmt_valor(float(por_unidade.iloc[-1]), 'decimal')}.")
            add(titulo_traj, fato_traj,
                "A média móvel de 3 períodos na aba Tendências mostra se é movimento consistente "
                "ou um pico isolado.",
                "Use a média móvel para planejar (não o pico) e registre o que mudou no período "
                "para repetir o que funcionou.",
                50)
    for cz in cruzes[:3]:
        melhor = cz["melhor"]
        combo = " + ".join(rotulo_valor(melhor[g]) for g in cz["grupos"])
        add(f"Melhor combinação: {combo}",
            (f"{combo} é a combinação mais forte de {_legivel(cz['medida']).lower()} "
             f"({fmt_valor(float(melhor[cz['medida']]), cz['formato'])}); há "
             f"combinações negativas, então concentração não se aplica."
             if cz["share_melhor"] is None else
             f"{combo} concentra {fmt_pct(cz['share_melhor'])} de {_legivel(cz['medida']).lower()} "
             f"({fmt_valor(float(melhor[cz['medida']]), cz['formato'])})."),
            "Combinações fortes indicam onde o resultado se concentra; "
            "não prova que replicar a combinação em outro recorte dê o mesmo resultado.",
            "Replique a combinação em um recorte parecido como teste controlado e compare.",
            35 + 50 * (cz["share_melhor"] or 0.3))
    if fluxo_dados:
        por_ano = fluxo_dados["por_ano"]
        rot_e, rot_s = fluxo_dados["rotulo_entrada"], fluxo_dados["rotulo_saida"]
        if len(por_ano):
            ultimo = por_ano.iloc[-1]
            add(f"Quadro {'cresceu' if ultimo['Saldo'] >= 0 else 'encolheu'} em {int(ultimo['Ano'])}",
                f"{rot_e}: {int(ultimo[rot_e])}; {rot_s}: {int(ultimo[rot_s])}; "
                f"saldo {int(ultimo['Saldo']):+d}; quadro no fim do ano: {int(ultimo['Quadro no fim do ano'])}; "
                f"rotatividade de {fmt_pct(ultimo.iloc[-1])}.",
                "Saldo positivo com rotatividade alta indica reposição intensa, não necessariamente crescimento saudável.",
                "Cruze as saídas por departamento/tempo de casa e ataque a causa das saídas "
                "antes de acelerar contratações.",
                60)
            pior = por_ano.loc[por_ano.iloc[:, -1].idxmax()]
            if len(por_ano) > 1 and float(pior.iloc[-1]) > 0.2:
                add(f"Rotatividade mais alta em {int(pior['Ano'])}: {fmt_pct(pior.iloc[-1])}",
                    f"Foram {int(pior[rot_s])} {rot_s.lower()} num quadro médio de "
                    f"{pior[rot_s] / pior.iloc[-1]:.0f} pessoas.",
                    "Anos de rotatividade alta costumam coincidir com reestruturação, mercado aquecido "
                    "ou problema de gestão — o dado aponta onde olhar, não o motivo.",
                    "Faça entrevistas de desligamento estruturadas e compare com o mercado do setor.",
                    55)
    if score["nota"] < score["limiar_verde"]:
        add(f"Qualidade do dado em {score['nota']:.0f}/100: leia com ressalva",
            f"Analisamos {score['aproveitadas']} de {score['chegaram']} linhas "
            f"({fmt_pct(score['cobertura'])}); {score['quarentena']} ficaram separadas para revisão "
            f"e {score['duplicadas']} eram duplicadas.",
            "Se as linhas de fora forem diferentes das que entraram, os números podem estar "
            "enviesados para o perfil que preenche melhor.",
            "Corrija os principais motivos no relatório de erros e rode de novo; acompanhe a nota por execução.",
            70 if score["nota"] < score["limiar_ambar"] else 45)
    # dedup por título, maior impacto primeiro
    vistos, unicos = set(), []
    for a in sorted(achados, key=lambda x: -x["impacto"]):
        if a["titulo"] not in vistos:
            vistos.add(a["titulo"])
            unicos.append(a)
    return unicos


def descobertas_resultado(res):
    """Descobertas do confronto pareado: fato, hipótese investigada, ação.

    Hipótese só com evidência e exposição: mando, posse, disciplina e
    recorte de tempo, sempre com período e base declarados."""
    if not res:
        return []
    achados = []
    def add(titulo, fato, hipotese, recomendacao, impacto):
        achados.append({"titulo": titulo, "fato": fato, "hipotese": hipotese,
                        "recomendacao": recomendacao,
                        "impacto": round(float(impacto), 1)})
    per, rot = res.get("periodo_curto") or "", res["rotulo_entidade"].lower()
    dist = res["distribuicao"].set_index("Resultado")["Participação"]
    va = float(dist.iloc[0]); vb = float(dist.iloc[2])
    add(f"Mando pesa de {per}",
        f"Quem joga {res['rotulo_a']} vence {fmt_pct(va)} dos "
        f"{fmt_valor(res['confrontos'], 'inteiro')} confrontos; quem joga "
        f"{res['rotulo_b']} vence {fmt_pct(vb)}.",
        "Vantagem de ambiente consistente no período inteiro; o dado não "
        "separa torcida, viagem e arbitragem — não atribuir a um fator só.",
        "Planejar meta e leitura de desempenho separando casa e fora; "
        "comparar clube só contra a própria base no mesmo ambiente.", 80)
    ests = res.get("estatisticas") or {}
    for est_id, est in ests.items():
        por_ent = est["por_entidade"]
        comp = por_ent[por_ent["jogos_com_dado"] >= por_ent["jogos_com_dado"].median()]
        if est.get("visao") == "dispersao_aproveitamento" and len(comp) >= 4:
            corr = float(comp["media"].corr(comp["Aproveitamento"]))
            add(f"{est['rotulo']} × aproveitamento",
                f"Correlação de {corr:.2f}".replace(".", ",") +
                f" entre {est['rotulo'].lower()} média e aproveitamento, "
                f"em {fmt_valor(est['confrontos_com_dado'], 'inteiro')} confrontos "
                f"com registro e {len(comp)} {rot}s de exposição comparável.",
                "Associação investigada com exposição comparável; correlação "
                "não prova que ter mais a bola cause o ponto — time forte "
                "tende a ter os dois.",
                "Usar como leitura de estilo, não como meta isolada; cruzar "
                "com chutes e gols antes de decidir.", 70)
        if est.get("visao") == "empilhado" and len(comp) >= 4:
            pior = comp.sort_values("media", ascending=False).iloc[0]
            add(f"Disciplina: {pior[res['rotulo_entidade']]} no topo",
                f"{pior[res['rotulo_entidade']]} média de "
                f"{fmt_valor(float(pior['media']), 'decimal')} "
                f"{est['rotulo'].lower()} por confronto em "
                f"{fmt_valor(float(pior['jogos_com_dado']), 'inteiro')} jogos com dado.",
                "Base comparável (mediana de jogos com dado ou mais); "
                "indisciplina pode refletir estilo de marcação ou passar "
                "mais tempo defendendo — investigar antes de punir.",
                "Revisar lances e contexto dos cartões antes de tratar como "
                "problema de comportamento.", 60)
    dec = (res.get("recortes_tempo") or {}).get("decada")
    if dec is not None and len(dec) >= 2:
        col = f"{res['rotulo_valor']} por confronto"
        add(f"{res['rotulo_valor']} por confronto por década",
            f"De {fmt_valor(float(dec[col].iloc[0]), 'decimal')} em "
            f"{dec['Recorte'].iloc[0]} para "
            f"{fmt_valor(float(dec[col].iloc[-1]), 'decimal')} em "
            f"{dec['Recorte'].iloc[-1]}, com a base de confrontos de cada "
            "década na tabela do Dashboard.",
            "Mudança de formato e de número de confrontos por temporada "
            "entra na conta: por confronto, não total bruto, é a leitura "
            "comparável entre décadas.",
            "Comparar épocas sempre por confronto e com a base visível.", 65)
    return achados


def analisar(contexto):
    """Pacote completo da análise descritiva para o relatório."""
    cfg.definir_moeda_atual(contexto.get("projeto"))
    score = score_qualidade(contexto)
    ranks = rankings(contexto)
    tends = tendencias(contexto)
    cruzes = cruzamentos(contexto)
    fluxo_dados = fluxo(contexto)
    res = resultados(contexto)
    return {
        "score": score, "rankings": ranks, "tendencias": tends,
        "cruzamentos": cruzes, "distribuicoes": distribuicoes(contexto),
        "fluxo": fluxo_dados, "eventos": eventos(contexto),
        "resultados": res,
        "descobertas": descobertas(contexto, ranks, tends, cruzes, fluxo_dados, score)
        + descobertas_resultado(res),
        "nao_comparaveis": contexto.get("_nao_comparaveis") or [],
    }
