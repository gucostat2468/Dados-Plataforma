"""Camada de dashboards do relatório completo: painéis ricos, genéricos e coloridos com critério.

O motor escolhe o gráfico pelo formato do dado declarado (tendência vira linha,
ranking vira barra horizontal, participação vira pizza/rosca, composição vira
empilhado, duas medidas viram dispersão) e explica a ausência quando um tipo
não cabe — em vez de enfeitar com gráfico errado.

Sistema de cores (profissional e acessível):
- paleta categórica com contraste sobre branco e distinguível para daltonismo
  comum (azul/laranja/teal/roxo/tijolo/verde/rosa/marrom/ciano/cinza);
- a mesma categoria tem SEMPRE a mesma cor em todos os gráficos do relatório
  (SP é azul no ranking, na pizza e no empilhado);
- cor por família de análise diferencia as seções (tendência azul, ranking
  roxo, participação teal, composição laranja, fluxo verde/vermelho,
  dispersão rosa, qualidade âmbar) sem virar arco-íris aleatório;
- cor nunca carrega a informação sozinha: sempre há rótulo, legenda ou valor.
"""
import numpy as np
import pandas as pd

from motor_lake import config as cfg
from motor_lake.analise_descritiva import fmt_pct, fmt_valor
from motor_lake.design import rotulo_valor
from motor_lake.excel_saida import _legivel

PALETA_CATEGORICA = ["#2E75B6", "#B85518", "#0F766E", "#7C5CBF", "#C0504D",
                     "#548235", "#B04A78", "#8C6D31", "#1F7A8C", "#6B7280",
                     "#9C4221", "#276749", "#553C9A", "#975A16", "#2C5282",
                     "#702459", "#285E61", "#744210", "#4A5568", "#822727"]
COR_NEUTRA = "#9AA3AD"          # "Não informado" / "Outros": cinza, sem competir
FAMILIAS = {                    # família de análise -> (cor da faixa, fundo suave)
    "tendencia": ("#2E75B6", "#EAF1FA"),
    "ranking": ("#7C5CBF", "#F1EBFA"),
    "participacao": ("#0F766E", "#E6F4F1"),
    "composicao": ("#A85A16", "#FBF0E2"),
    "fluxo": ("#4A7029", "#EEF4E6"),
    "dispersao": ("#B04A7D", "#FAEEF3"),
    "qualidade": ("#7A5C00", "#FBF3D9"),
    "cruzamento": ("#1F7A8C", "#E8F3F6"),
}
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
NEUTRAS = {"não informado", "outros", "outras", "demais"}


class RegistroCores:
    """Categoria -> cor, estável durante todo o relatório."""

    def __init__(self):
        self._cores = {}

    def cor(self, categoria):
        nome = rotulo_valor(categoria)
        if nome.lower() in NEUTRAS:
            return COR_NEUTRA
        if nome not in self._cores:
            self._cores[nome] = PALETA_CATEGORICA[len(self._cores) % len(PALETA_CATEGORICA)]
        return self._cores[nome]

    def cores(self, categorias):
        return [self.cor(c) for c in categorias]

    @property
    def mapa(self):
        return dict(self._cores)


def _dim_texto(dimensao):
    rotulo = _legivel(dimensao)
    return rotulo if rotulo.isupper() else rotulo.lower()


def _rotulo_periodo(valor):
    texto = str(valor)
    if len(texto) == 7 and texto[4] == "-" and texto[5:7].isdigit() \
            and 1 <= int(texto[5:7]) <= 12:
        return f"{MESES[int(texto[5:7]) - 1]}/{texto[2:4]}"
    return rotulo_valor(valor)


def _painel(pid, familia, pergunta, leitura, tipo, categorias, series, formato,
            tabela, tipos_tabela, largura="metade", orientacao="vertical",
            barra_dados=None, mapa_calor=False, eixo_x=None, eixo_y=None,
            medida=None, dimensao=None, angulo=None, recorte=None):
    return {"id": pid, "familia": familia, "pergunta": pergunta, "leitura": leitura,
            "tipo": tipo, "categorias": categorias, "series": series, "formato": formato,
            "tabela": tabela, "tipos_tabela": tipos_tabela, "largura": largura,
            "orientacao": orientacao, "barra_dados": barra_dados, "mapa_calor": mapa_calor,
            "eixo_x": eixo_x, "eixo_y": eixo_y, "medida": medida,
            "dimensao": dimensao, "angulo": angulo or familia,
            "recorte": recorte}


def _serie(nome, valores, cor, pontos=None, tracejada=False):
    return {"nome": nome, "valores": [None if v is None or (isinstance(v, float) and np.isnan(v))
                                       else float(v) for v in valores],
            "cor": cor, "pontos": pontos, "tracejada": tracejada}


# ------------------------------------------------------------------ painéis

def _base_recorte(item, n_categorias, unidade="categoria(s) somadas"):
    """Base/exposição e recorte declarados; período nunca inventado."""
    titulo = item.get("titulo") or item.get("relatorio")
    descricao = (item.get("descricao") or "").strip()
    texto = f" Base: {n_categorias} {unidade}"
    if titulo:
        texto += f" do relatório '{titulo}'"
    texto += "."
    if descricao:
        texto += f" Recorte declarado: {descricao.rstrip('.')}."
    if item.get("periodo"):
        texto += f" Período: {item['periodo']}."
    else:
        texto += (" O período não vem declarado neste agrupamento; "
                  "não compare com outro período sem declará-lo.")
    return texto


def _recorte_periodos(completa, exibida):
    """Recorte de períodos declarado: título sem recorte engana.

    Série de 36 meses exibida nos últimos 24 saía com título
    "jan/24 a dez/25" sem dizer que era recorte (frente B). Sem corte,
    declara o período completo; com corte, declara os dois.
    """
    if len(exibida) >= len(completa):
        return (f"período completo de {_rotulo_periodo(completa.index[0])} "
                f"a {_rotulo_periodo(completa.index[-1])} "
                f"({len(completa)} períodos)")
    return (f"recorte dos últimos {len(exibida)} de {len(completa)} "
            f"períodos; histórico completo de "
            f"{_rotulo_periodo(completa.index[0])} a "
            f"{_rotulo_periodo(completa.index[-1])}")


def _painel_tendencia(t, cores):
    serie = t["serie"].tail(24)
    rotulos = [_rotulo_periodo(v) for v in serie.index]
    movel = serie.rolling(3, min_periods=1).mean()
    med = _legivel(t["medida"])
    validos = serie.dropna()
    ultimo, primeiro = float(validos.iloc[-1]), float(validos.iloc[0])
    rot_primeiro = _rotulo_periodo(validos.index[0])
    rot_ultimo = _rotulo_periodo(validos.index[-1])
    var = ultimo / primeiro - 1 if primeiro > 0 else None
    recorte_txt = _recorte_periodos(t["serie"], serie)
    leitura = (f"Período exibido: {recorte_txt}. "
               f"De {fmt_valor(primeiro, t['formato'])} ({rot_primeiro}) para "
               f"{fmt_valor(ultimo, t['formato'])} ({rot_ultimo})"
               + (f", variação de {fmt_pct(var, sinal=True)} no período. " if var is not None else ". ")
               + "A linha tracejada é a média móvel de 3 períodos: ela mostra a direção sem o ruído de cada "
               + ("ano." if all(len(str(v)) == 4 and str(v).isdigit() for v in serie.index)
                  else "mês."))
    faltantes = [rotulos[i] for i, v in enumerate(serie.values) if pd.isna(v)]
    if faltantes:
        leitura += (f" Período(s) sem dado na fonte: {', '.join(faltantes)} — "
                    "ficam vazios na tabela, não viram zero.")
    # Tabela vertical completa: a horizontal era cortada nas 8 colunas do
    # dashboard e escondia justamente os períodos mais recentes.
    tabela = pd.DataFrame({
        "Período": rotulos,
        med: [None if pd.isna(v) else float(v) for v in serie.values],
        "Média móvel (3 períodos)": [None if pd.isna(v) else float(v)
                                     for v in movel.values],
    })
    tipos = {med: t["formato"], "Média móvel (3 períodos)": t["formato"]}
    return _painel("tendencia", "tendencia",
                   f"Como {med.lower()} evoluiu de {rotulos[0]} a {rotulos[-1]} "
                   f"({recorte_txt})?",
                   leitura, "line", rotulos,
                   [_serie(med, serie.values, FAMILIAS["tendencia"][0]),
                    _serie("Média móvel (3 períodos)", movel.values, "#B85518", tracejada=True)],
                   t["formato"], tabela, tipos, largura="inteira",
                   eixo_y=med, medida=t["medida"], dimensao=t.get("dimensao"),
                   angulo="tendencia", recorte=t.get("filtro"))


def _painel_acumulado(t):
    serie = t["serie"].tail(24)
    if (serie < 0).any() or serie.isna().any():
        # acumulado com buraco subcontaria em silêncio; sem o painel,
        # a tendência declara o período faltante
        return None
    acumulado = serie.cumsum()
    med = _legivel(t["medida"])
    rotulos = [_rotulo_periodo(v) for v in serie.index]
    tabela = pd.DataFrame({"Período": rotulos,
                           f"{med} acumulado": acumulado.values})
    recorte_txt = _recorte_periodos(t["serie"], serie)
    leitura = (f"Período exibido: {recorte_txt}. "
               f"Somando período a período, o acumulado chega a "
               f"{fmt_valor(float(acumulado.iloc[-1]), t['formato'])}. A inclinação da área mostra "
               "onde o ritmo acelerou ou desacelerou.")
    return _painel("acumulado", "tendencia",
                   f"Quanto {med.lower()} acumulou de {rotulos[0]} a {rotulos[-1]} "
                   f"({recorte_txt})?",
                   leitura, "area", rotulos,
                   [_serie(f"{med} acumulado", acumulado.values, FAMILIAS["tendencia"][0])],
                   t["formato"], tabela, {f"{med} acumulado": t["formato"]}, eixo_y=med,
                   medida=t["medida"], dimensao=t.get("dimensao"), angulo="tendencia",
                   recorte=t.get("filtro"))


def _tabela_ranking(r, limite=10):
    tab = r["tabela"].head(limite).copy()
    total = pd.DataFrame([{tab.columns[0]: "Total (todos)", tab.columns[1]: r["total"],
                           "Participação": 1.0, "Soma até aqui": np.nan}])
    return pd.concat([tab, total], ignore_index=True)


def _painel_ranking(r, cores):
    tab = r["tabela"].head(10)
    categorias = tab.iloc[:, 0].astype(str).tolist()
    med, dim = _legivel(r["medida"]), _dim_texto(r["dimensao"])
    lider = tab.iloc[0]
    if r.get("tem_negativo"):
        leitura = (f"{lider.iloc[0]} lidera com {fmt_valor(float(lider.iloc[1]), r['formato'])}. "
                   f"Há valores negativos neste recorte: participação "
                   f"sobre o total líquido não se aplica, leia os valores. "
                   f"Cada barra tem a cor fixa da categoria em todo o relatório. "
                   f"Na tabela, 'Soma até aqui' é a soma correndo de cima para baixo: "
                   f"mostra quantas categorias de {dim} concentram metade (ou quase tudo) do total.")
    else:
        concentracao = (f"são só {len(r['tabela'])} categorias neste recorte"
                        if len(r["tabela"]) <= 3 else
                        f"os 3 primeiros somam {fmt_pct(r['top3_share'])}")
        leitura = (f"{lider.iloc[0]} lidera com {fmt_valor(float(lider.iloc[1]), r['formato'])} "
                   f"({fmt_pct(float(lider['Participação']))} do total); {concentracao}. "
                   f"Cada barra tem a cor fixa da categoria em todo o relatório. "
                   f"Na tabela, 'Soma até aqui' é a soma correndo de cima para baixo: "
                   f"mostra quantas categorias de {dim} concentram metade (ou quase tudo) do total.")
    leitura += _base_recorte(r, len(r["tabela"]))
    tipos = {med: r["formato"], "Participação": "percentual", "Soma até aqui": "percentual"}
    return _painel(f"ranking-{r['dimensao']}", "ranking",
                   f"Quem mais pesa em {med.lower()} por {dim}?", leitura, "bar", categorias,
                   [_serie(med, tab.iloc[:, 1].astype(float), FAMILIAS["ranking"][0],
                           pontos=cores.cores(categorias))],
                   r["formato"], _tabela_ranking(r), tipos, barra_dados=med, eixo_x=med,
                   medida=r["medida"], dimensao=r["dimensao"], angulo="ranking",
                   recorte=r.get("filtro"))


def _agrupar_outros(tab, limite=5):
    """Top N + 'Outros' para pizza/rosca legível (nunca 20 fatias)."""
    if len(tab) <= limite + 1:
        return tab.iloc[:, 0].astype(str).tolist(), tab.iloc[:, 1].astype(float).tolist()
    topo = tab.head(limite)
    categorias = topo.iloc[:, 0].astype(str).tolist() + ["Outros"]
    valores = topo.iloc[:, 1].astype(float).tolist() + [float(tab.iloc[limite:, 1].sum())]
    return categorias, valores


def _painel_participacao(r, cores, tipo, pid):
    categorias, valores = _agrupar_outros(r["tabela"])
    med, dim = _legivel(r["medida"]), _dim_texto(r["dimensao"])
    total = sum(valores) or 1
    lider_i = int(np.argmax(valores))
    agrupou = "Outros" in categorias
    # fatia negativa não existe em pizza/rosca: vira barra e sem %
    tem_negativo = any(v < 0 for v in valores)
    if tem_negativo:
        tipo = "bar"
        leitura = (f"{categorias[lider_i]} lidera {med.lower()} com "
                   f"{fmt_valor(valores[lider_i], r['formato'])}. Há categorias "
                   f"negativas, então participação em "
                   f"fatia não se aplica; o detalhe está na tabela ao lado.")
    else:
        leitura = (f"{categorias[lider_i]} fica com {fmt_pct(valores[lider_i] / total)} de {med.lower()}. "
                   + ("Fatias pequenas foram agrupadas em 'Outros' para a leitura não virar confete; "
                      if agrupou else "")
                   + "o detalhe está na tabela ao lado.")
    tabela = pd.DataFrame({_legivel(r["dimensao"]): categorias, med: valores,
                           "Participação": [np.nan if tem_negativo else v / total
                                            for v in valores]})
    total_linha = pd.DataFrame([{_legivel(r["dimensao"]): "Total", med: total,
                                 "Participação": np.nan if tem_negativo else 1.0}])
    tabela = pd.concat([tabela, total_linha], ignore_index=True)
    # Fatia pequena demais não cabe número legível dentro da pizza/rosca:
    # troca a forma para barras (toda barra com valor) em vez de fatia muda.
    if tipo in ("pie", "doughnut") and not tem_negativo and total > 0 \
            and min(valores) / total < 0.08:
        tipo = "bar"
        leitura += (" Como há fatia pequena demais para caber o número dentro "
                    "da pizza, o gráfico virou barras: cada barra mostra seu valor.")
    leitura += _base_recorte(r, len(r["tabela"]))
    return _painel(pid, "participacao",
                   f"De onde vem {med.lower()}, por {dim} (participação de cada um no total)?",
                   leitura, tipo, categorias,
                   [_serie(med, valores, FAMILIAS["participacao"][0],
                           pontos=cores.cores(categorias))],
                   r["formato"], tabela, {med: r["formato"], "Participação": "percentual"},
                   barra_dados=None, medida=r["medida"], dimensao=r["dimensao"],
                   angulo="participacao", recorte=r.get("filtro"))


def _painel_colunas_ranking(r, cores):
    tab = r["tabela"].head(8)
    categorias = tab.iloc[:, 0].astype(str).tolist()
    med, dim = _legivel(r["medida"]), _dim_texto(r["dimensao"])
    leitura = (f"Comparação direta por {dim}: a altura da coluna é {med.lower()}; "
               f"{categorias[0]} está na frente e {categorias[-1]} fecha a lista mostrada."
               + _base_recorte(r, len(r["tabela"])))
    tipos = {med: r["formato"], "Participação": "percentual", "Soma até aqui": "percentual"}
    return _painel(f"colunas-{r['dimensao']}", "ranking",
                   f"Como {med.lower()} se compara entre {dim}?", leitura, "column", categorias,
                   [_serie(med, tab.iloc[:, 1].astype(float), FAMILIAS["ranking"][0],
                           pontos=cores.cores(categorias))],
                   r["formato"], _tabela_ranking(r, 8), tipos, barra_dados=med, eixo_y=med,
                   medida=r["medida"], dimensao=r["dimensao"], angulo="ranking",
                   recorte=r.get("filtro"))


def _painel_fluxo(fluxo_dados, cores):
    por_ano = fluxo_dados["por_ano"]
    rot_e, rot_s = fluxo_dados["rotulo_entrada"], fluxo_dados["rotulo_saida"]
    ultimo = por_ano.iloc[-1]
    leitura = (f"Em {int(ultimo['Ano'])}: {int(ultimo[rot_e])} {rot_e.lower()} (verde) e "
               f"{int(ultimo[rot_s])} {rot_s.lower()} (vermelho); saldo {int(ultimo['Saldo']):+d} e "
               f"quadro de {int(ultimo['Quadro no fim do ano'])} no fim do ano.")
    tabela = por_ano[["Ano", rot_e, rot_s, "Saldo",
                      "Quadro no fim do ano"]].copy()
    tipos = {c: "inteiro" for c in tabela.columns}
    tipos["Ano"] = "ano"
    return _painel("fluxo", "fluxo",
                   f"{rot_e} e {rot_s} de {int(por_ano['Ano'].min())} a "
                   f"{int(por_ano['Ano'].max())}: o quadro está crescendo?",
                   leitura, "column", por_ano["Ano"].astype(int).astype(str).tolist(),
                   [_serie(rot_e, por_ano[rot_e].astype(float), "#548235"),
                    _serie(rot_s, por_ano[rot_s].astype(float), "#C0504D")],
                   "inteiro", tabela, tipos, eixo_y="Pessoas")


def _painel_saldo(fluxo_dados):
    por_ano = fluxo_dados["por_ano"]
    if len(por_ano) < 3:
        return None
    rot_e, rot_s = fluxo_dados["rotulo_entrada"], fluxo_dados["rotulo_saida"]
    saldo = por_ano["Saldo"].astype(float)
    pontos = ["#548235" if v >= 0 else "#C0504D" for v in saldo]
    leitura = (f"Saldo de cada ano ({rot_e.lower()} menos {rot_s.lower()}): verde é crescimento, "
               "vermelho é encolhimento. A linha mostra o quadro no fim de cada ano.")
    tabela = por_ano[["Ano", rot_e, rot_s, "Saldo", "Quadro no fim do ano",
                      "Rotatividade (saídas ÷ quadro médio)"]].copy()
    tipos = {"Ano": "ano", rot_e: "inteiro", rot_s: "inteiro", "Saldo": "inteiro",
             "Quadro no fim do ano": "inteiro",
             "Rotatividade (saídas ÷ quadro médio)": "percentual"}
    return _painel("saldo", "fluxo", "Em quais anos o quadro cresceu ou encolheu?",
                   leitura, "column_line", por_ano["Ano"].astype(int).astype(str).tolist(),
                   [_serie("Saldo do ano", saldo, "#548235", pontos=pontos),
                    _serie("Quadro no fim do ano", por_ano["Quadro no fim do ano"].astype(float),
                           "#1F3864")],
                   "inteiro", tabela, tipos, eixo_y="Pessoas")


def _composicao_tempo(contexto, cores):
    """Tempo × dimensão declarado: colunas empilhadas da composição por período."""
    projeto = contexto["projeto"]
    for nome, (df, formatos) in (contexto.get("relatorios") or {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        grupos = [str(g).rsplit(".", 1)[-1] for g in cfg._lista(regra.get("agrupar_por"))]
        if len(grupos) != 2 or grupos[0] not in ("ano_mes", "ano", "mes") \
                or any(g not in df for g in grupos):
            continue
        # Empilhar média/percentual inventa um "total" sem sentido:
        # só medida somável declarada (soma/contagem/distintos) compõe.
        medidas_cfg = regra.get("medidas") or {}
        medida = next((m for m in formatos if m in df and (
            (medidas_cfg.get(m) or {}).get("soma")
            or (medidas_cfg.get(m) or {}).get("contagem")
            or (medidas_cfg.get(m) or {}).get("distintos"))), None)
        if not medida:
            continue
        dados = df[grupos + [medida]].copy()
        dados[medida] = pd.to_numeric(dados[medida], errors="coerce")
        dados = dados.dropna(subset=[medida])
        dados[grupos[1]] = dados[grupos[1]].map(rotulo_valor)
        pivo = dados.pivot_table(index=grupos[0], columns=grupos[1], values=medida,
                                 aggfunc="sum", fill_value=0)
        ordem = pd.to_datetime(pivo.index.astype(str), errors="coerce")
        if ordem.notna().all():
            pivo = pivo.iloc[ordem.argsort()]
        else:
            pivo = pivo.sort_index()
        recorte_txt = _recorte_periodos(pivo, pivo.tail(12))
        pivo = pivo.tail(12)
        principais = pivo.sum().sort_values(ascending=False).head(5).index.tolist()
        resto = [c for c in pivo.columns if c not in principais]
        if resto:
            # categoria real chamada "Outros" não pode ser sobrescrita:
            # ela entra na soma do resto e o total continua fechando
            if "Outros" in pivo.columns and "Outros" not in resto:
                resto = resto + ["Outros"]
                principais = [c for c in principais if c != "Outros"]
            pivo["Outros"] = pivo[resto].sum(axis=1)
            principais = principais + ["Outros"]
        if len(pivo) < 3 or len(principais) < 2:
            continue
        categorias = [_rotulo_periodo(v) for v in pivo.index]
        series = [_serie(str(c), pivo[c].astype(float), cores.cor(c)) for c in principais]
        med, dim = _legivel(medida), _dim_texto(grupos[1])
        total_periodo = pivo[principais].sum(axis=1)
        lider = principais[int(np.argmax([pivo[c].sum() for c in principais]))]
        leitura = (f"Período exibido: {recorte_txt}. "
                   f"Cada coluna é um período e cada cor é um {dim} (a mesma cor em todo o relatório). "
                   f"{lider} é a maior fatia da composição; compare a altura total e a mistura de cores "
                   "entre o primeiro e o último período.")
        tabela = pd.DataFrame({"Período": categorias, **{str(c): pivo[c].astype(float).values
                                                         for c in principais},
                               f"Total de {med.lower()} no período": total_periodo.values})
        tipos = {c: formatos.get(medida, "decimal") for c in tabela.columns if c != "Período"}
        return _painel("composicao-tempo", "composicao",
                       f"Como a mistura de {dim} em {med.lower()} mudou de "
                       f"{categorias[0]} a {categorias[-1]} ({recorte_txt})?",
                       leitura, "column_stacked", categorias, series,
                       formatos.get(medida, "decimal"), tabela, tipos,
                       largura="inteira", eixo_y=med, medida=medida,
                       dimensao=grupos[1], angulo="composicao-tempo",
                       recorte=regra.get("filtro"))
    return None


def _pivo_cruzamento(contexto, cz):
    """Pivot completo dimensão × dimensão a partir do relatório declarado."""
    grupos, medida = cz["grupos"], cz["medida"]
    entrada = (contexto.get("relatorios") or {}).get(cz.get("relatorio"))
    if entrada is None:
        return None
    df = entrada[0]
    if any(g not in df for g in grupos) or medida not in df:
        return None
    dados = df[grupos + [medida]].copy()
    dados[medida] = pd.to_numeric(dados[medida], errors="coerce")
    dados = dados.dropna(subset=[medida])
    for g in grupos:
        dados[g] = dados[g].map(rotulo_valor)
    # Sem fill_value: combinação ausente é vazia (não existe/sem dado),
    # não zero medido. Quem empilha preenche explicitamente.
    pivo = dados.pivot_table(index=grupos[0], columns=grupos[1], values=medida,
                             aggfunc="sum")
    pivo.index.name, pivo.columns.name = _legivel(grupos[0]), _legivel(grupos[1])
    return pivo


def _composicao_cruzamento(contexto, cz, cores):
    """Dimensão × dimensão: empilhado por categoria (composição dentro de cada grupo)."""
    grupos, medida = cz["grupos"], cz["medida"]
    col_dim = [_legivel(g) for g in grupos]
    col_med = _legivel(medida)
    pivo = _pivo_cruzamento(contexto, cz)
    if pivo is None:
        return None
    pivo = pivo.fillna(0)  # empilhar exige número; ausência soma zero aqui
    pivo = pivo.loc[pivo.sum(axis=1).sort_values(ascending=False).head(8).index]
    principais = pivo.sum().sort_values(ascending=False).head(5).index.tolist()
    resto = [c for c in pivo.columns if c not in principais]
    if resto:
        if "Outros" in pivo.columns and "Outros" not in resto:
            resto = resto + ["Outros"]
            principais = [c for c in principais if c != "Outros"]
        pivo["Outros"] = pivo[resto].sum(axis=1)
        principais = principais + ["Outros"]
    if len(pivo) < 2 or len(principais) < 2:
        return None
    categorias = [str(v) for v in pivo.index]
    series = [_serie(str(c), pivo[c].astype(float), cores.cor(c)) for c in principais]
    leitura = (f"Dentro de cada {_legivel(grupos[0]).lower()}, as cores mostram quanto vem de cada "
               f"{_dim_texto(grupos[1])}. Coluna alta com uma cor só é dependência; "
               "coluna misturada é diversificação.")
    tabela = pd.DataFrame({col_dim[0]: categorias,
                           **{str(c): pivo[c].astype(float).values for c in principais},
                           f"Total de {col_med.lower()} da linha": pivo[principais].sum(axis=1).values})
    tipos = {c: cz["formato"] for c in tabela.columns if c != col_dim[0]}
    return _painel("composicao-cruzamento", "composicao",
                   f"Do que é feito {col_med.lower()} em cada {_dim_texto(grupos[0])}?",
                   leitura, "column_stacked", categorias, series, cz["formato"],
                   tabela, tipos, largura="inteira", eixo_y=col_med,
                   medida=medida, dimensao=" x ".join(grupos), angulo="cruzamento")


def _painel_heatmap(contexto, cz):
    grupos, medida = cz["grupos"], cz["medida"]
    col_dim = [_legivel(g) for g in grupos]
    col_med = _legivel(medida)
    pivo = _pivo_cruzamento(contexto, cz)
    if pivo is None:
        return None
    pivo = pivo.loc[pivo.sum(axis=1).sort_values(ascending=False).head(10).index,
                    pivo.sum().sort_values(ascending=False).head(8).index]
    if pivo.shape[0] < 2 or pivo.shape[1] < 2:
        return None
    # Diagonal (grupo contra ele mesmo) sai ANTES de eleger o ponto mais
    # quente e dos totais: anunciar A+A e mostrar a célula vazia era
    # contradição direta entre texto e tabela.
    for rotulo_diag in set(pivo.index) & set(pivo.columns):
        pivo.loc[rotulo_diag, rotulo_diag] = np.nan
    if pivo.stack().empty:
        return None
    melhor = pivo.stack().idxmax()
    leitura = (f"Como ler as cores: azul bem claro é valor baixo, azul médio é valor "
               f"intermediário e azul escuro é valor alto de {col_med.lower()} — a cor "
               f"acompanha o número escrito em cada célula, nunca substitui. "
               f"O ponto mais quente (azul mais escuro) é {melhor[0]} + {melhor[1]} "
               f"({fmt_valor(float(pivo.loc[melhor]), cz['formato'])}). "
               "Célula clara é combinação fraca ou não explorada; célula vazia é "
               "combinação que não existe ou sem dado (ex.: um grupo contra ele mesmo)."
               + _base_recorte(cz, int(pivo.notna().sum().sum()),
                               "combinação(ões) com dado"))
    tabela = pivo.reset_index().rename(columns={col_dim[0]: col_dim[0]})
    tabela[f"Total de {col_med.lower()} da linha"] = pivo.sum(axis=1).values
    tipos = {c: cz["formato"] for c in tabela.columns if c != col_dim[0]}
    return _painel("heatmap", "cruzamento",
                   f"Onde {_dim_texto(grupos[0])} × {_dim_texto(grupos[1])} esquenta?",
                   leitura, "heatmap", [str(v) for v in pivo.index], [], cz["formato"],
                   tabela, tipos, largura="inteira", mapa_calor=True,
                   medida=medida, dimensao=" x ".join(grupos), angulo="cruzamento",
                   recorte=cz.get("filtro")) | {
                       "mapa_calor_limiar": float(pivo.values.max()) * 0.55}


def _como_ler_dispersao(entidade, esquerda, direita, embaixo, em_cima, canto):
    """Explicação dos quatro lados da dispersão em linguagem leiga."""
    return (f"Como ler as bolinhas: cada bolinha é um {entidade}. "
            f"À esquerda = {esquerda}; à direita = {direita}; "
            f"embaixo = {embaixo}; em cima = {em_cima}. {canto} ")


def _separar_periodos_parciais(pp, col_base="jogos_com_dado", limiar=0.25):
    """Período com base ínfima (<25% da mediana) não é comparável:
    sai da linha e fica declarado. Devolve (comparáveis, parciais)."""
    if col_base not in pp or len(pp) < 3:
        return pp, pp.iloc[0:0]
    base = pd.to_numeric(pp[col_base], errors="coerce")
    mediana = base.median()
    if not mediana or pd.isna(mediana):
        return pp, pp.iloc[0:0]
    mascara = base >= limiar * mediana
    if mascara.sum() < 3:  # não esvazia a série
        return pp, pp.iloc[0:0]
    return pp[mascara], pp[~mascara]


def _painel_dispersao(contexto, cores):
    """Duas medidas por categoria: preço/volume × resultado (associação, não causa)."""
    projeto = contexto["projeto"]
    for nome, (df, formatos) in (contexto.get("relatorios") or {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        grupos = [str(g).rsplit(".", 1)[-1] for g in cfg._lista(regra.get("agrupar_por"))]
        medidas = [m for m in formatos if m in df]
        if len(grupos) != 1 or len(medidas) < 2 or grupos[0] not in df or len(df) < 4:
            continue
        y = next((m for m in medidas if formatos.get(m) == "moeda"), medidas[0])
        x = next((m for m in medidas if m != y), None)
        if not x:
            continue
        dados = df[[grupos[0], x, y]].copy()
        for c in (x, y):
            dados[c] = pd.to_numeric(dados[c], errors="coerce")
        dados = dados.dropna()
        if len(dados) < 4 or dados[x].nunique() < 3:
            continue
        total_categorias = len(dados)
        dados = dados.sort_values(y, ascending=False).head(12)
        categorias = [rotulo_valor(v) for v in dados[grupos[0]]]
        correlacao = float(dados[x].corr(dados[y])) if dados[y].nunique() > 1 else 0.0
        forca = ("forte" if abs(correlacao) >= 0.7 else "moderada" if abs(correlacao) >= 0.4
                 else "fraca")
        leitura = (_como_ler_dispersao(
                       _legivel(grupos[0]).lower(),
                       f"menos {_legivel(x).lower()}", f"mais {_legivel(x).lower()}",
                       f"menos {_legivel(y).lower()}", f"mais {_legivel(y).lower()}",
                       "O canto superior esquerdo entrega mais com menos; o inferior "
                       "direito, menos com mais.")
                   + f"Mostrando {len(dados)} de {total_categorias} categorias "
                   f"(as maiores em {_legivel(y).lower()}); a correlação é calculada "
                   "sobre as bolinhas mostradas. "
                   + f"A associação é {forca} "
                   f"(correlação {correlacao:.2f}".replace(".", ",") + ") — associação não prova causa; "
                   "pontos isolados no alto são os que mais entregam com menos volume.")
        tabela = pd.DataFrame({_legivel(grupos[0]): categorias,
                               _legivel(x): dados[x].astype(float).values,
                               _legivel(y): dados[y].astype(float).values})
        tipos = {_legivel(x): formatos.get(x, "decimal"), _legivel(y): formatos.get(y, "decimal")}
        return _painel("dispersao", "dispersao",
                       f"Quem entrega mais {_legivel(y).lower()} com menos {_legivel(x).lower()}?",
                       leitura, "scatter", categorias,
                       [_serie(_legivel(y), dados[y].astype(float), FAMILIAS["dispersao"][0],
                               pontos=cores.cores(categorias))],
                       formatos.get(y, "decimal"), tabela, tipos,
                       eixo_x=_legivel(x), eixo_y=_legivel(y),
                       medida=y, dimensao=f"{grupos[0]}:{x}", angulo="dispersao",
                       ) | {"valores_x": dados[x].astype(float).tolist(),
                            "formato_x": formatos.get(x, "decimal")}
    return None


def _painel_qualidade(score):
    componentes = score["componentes"]
    categorias = [c[0] for c in componentes]
    notas = [float(c[2]) for c in componentes]
    pontos = ["#4A7029" if n >= score["limiar_verde"] else "#7A5C00" if n >= score["limiar_ambar"]
              else "#C00000" for n in notas]  # vira cor de texto: AA sobre fundo claro
    pior = categorias[int(np.argmin(notas))]
    leitura = (f"Nota geral {score['nota']:.0f}/100. O componente mais fraco é {pior} "
               f"({min(notas):.0f}/100) — é onde corrigir a fonte rende mais confiança. "
               "Verde, âmbar e vermelho sempre vêm com o número ao lado.")
    tabela = pd.DataFrame({"Componente": categorias, "Nota (0 a 100)": notas,
                           "Peso": [c[3] for c in componentes]})
    return _painel("qualidade", "qualidade", "Dá para confiar nestes números?",
                   leitura, "bar", categorias,
                   [_serie("Nota (0 a 100)", notas, FAMILIAS["qualidade"][0], pontos=pontos)],
                   "decimal", tabela, {"Nota (0 a 100)": "decimal", "Peso": "inteiro"},
                   barra_dados="Nota (0 a 100)", eixo_x="Nota (0 a 100)") | {
                       "eixo_min": 0, "eixo_max": 100}


def _paineis_resultado(res, cores):
    """Perspectivas do confronto pareado: V/E/D, forma, casa×fora, evolução."""
    if not res:
        return []
    cla = res["classificacao"].head(10)
    rot, janela = res["rotulo_entidade"], res["janela"]
    per = res.get("periodo_curto") or res.get("periodo_texto") or ""
    ref = res.get("referencia") or ""
    nomes = cla[rot].astype(str).tolist()
    paineis = []
    lider = cla.iloc[0]
    leitura = (f"{lider[rot]} lidera a classificação histórica com "
               f"{fmt_valor(float(lider['Pontos']), 'inteiro')} pontos "
               f"({int(lider['Vitórias'])} vitórias, {int(lider['Empates'])} empates, "
               f"{int(lider['Derrotas'])} derrotas; aproveitamento de "
               f"{fmt_pct(float(lider['Aproveitamento']))} dos pontos disputados). "
               "Verde é vitória, cinza é empate, vermelho é derrota — a barra "
               "mostra do que é feita a campanha de cada um.")
    tabela = cla[[rot, "Vitórias", "Empates", "Derrotas", "Pontos",
                  "Aproveitamento"]].copy()
    paineis.append(_painel(
        "resultado-ved", "fluxo",
        f"Vitórias, empates e derrotas de {per}: de que é feita a campanha de cada {rot.lower()}?",
        leitura, "column_stacked", nomes,
        [_serie("Vitórias", cla["Vitórias"].astype(float), "#548235"),
         _serie("Empates", cla["Empates"].astype(float), "#9AA3AD"),
         _serie("Derrotas", cla["Derrotas"].astype(float), "#C0504D")],
        "inteiro", tabela,
        {"Vitórias": "inteiro", "Empates": "inteiro", "Derrotas": "inteiro",
         "Pontos": "inteiro", "Aproveitamento": "percentual"},
        largura="inteira", eixo_y="Confrontos", angulo="resultado"))
    forma = res["classificacao"].sort_values(
        f"Pontos nos últimos {janela}", ascending=False).head(10)
    melhor = forma.iloc[0]
    leitura = (f"Forma recente: {melhor[rot]} somou "
               f"{fmt_valor(float(melhor[f'Pontos nos últimos {janela}']), 'inteiro')} "
               f"pontos nos {janela} jogos mais recentes até {ref} "
               f"({melhor[f'Forma (últimos {janela})']}, do mais antigo ao mais "
               "recente; V vitória, E empate, D derrota). Atenção: quem não disputa "
               f"a competição em {str(per).split(' a ')[-1]} tem a forma encerrada no "
               "último jogo que disputou — a coluna 'Último confronto na base' mostra "
               "até quando vai a janela de cada um. Forma recente não é título: "
               "quem está quente agora não é necessariamente quem lidera a história.")
    cols_forma = [rot, f"Forma (últimos {janela})",
                  f"Pontos nos últimos {janela}", "Sequência mais recente (V/E/D seguidos)",
                  "Invicto há"]
    if "Último confronto na base" in forma:
        cols_forma.append("Último confronto na base")
    tabela = forma[cols_forma].copy()
    paineis.append(_painel(
        "resultado-forma", "fluxo",
        f"Quem somou mais pontos nos {janela} jogos mais recentes de cada {rot.lower()} "
        f"até {ref} (último jogo da base)?",
        leitura, "bar", forma[rot].astype(str).tolist(),
        [_serie(f"Pontos nos últimos {janela}",
                forma[f"Pontos nos últimos {janela}"].astype(float),
                FAMILIAS["fluxo"][0],
                pontos=cores.cores(forma[rot].astype(str).tolist()))],
        "inteiro", tabela,
        {f"Pontos nos últimos {janela}": "inteiro", "Invicto há": "inteiro"},
        eixo_x="Pontos", angulo="forma"))
    col_a = f"Aproveitamento {res['rotulo_a']}"; col_b = f"Aproveitamento {res['rotulo_b']}"
    if col_a in cla and col_b in cla:
        dif = (cla[col_a] - cla[col_b])
        i = int(dif.abs().idxmax()) if len(dif) else 0
        linha_i = cla.loc[i]
        leitura = (f"Aproveitamento é a fatia dos pontos disputados que cada um "
                   f"conquistou. {linha_i[rot]} é quem mais muda de ambiente: "
                   f"{fmt_pct(float(linha_i[col_a]))} {res['rotulo_a']} contra "
                   f"{fmt_pct(float(linha_i[col_b]))} {res['rotulo_b']}. "
                   "Barra verde e vermelha lado a lado mostram quem depende do mando.")
        tabela = cla[[rot, col_a, col_b, "Aproveitamento"]].copy()
        paineis.append(_painel(
            "resultado-casa-fora", "cruzamento",
            f"Quem rende {res['rotulo_a']} e quem rende {res['rotulo_b']} de {per}?",
            leitura, "column", nomes,
            [_serie(f"Aproveitamento {res['rotulo_a']}",
                    (cla[col_a] * 100).astype(float), "#548235"),
             _serie(f"Aproveitamento {res['rotulo_b']}",
                    (cla[col_b] * 100).astype(float), "#C0504D")],
            "decimal", tabela,
            {col_a: "percentual", col_b: "percentual",
             "Aproveitamento": "percentual"},
            largura="inteira", eixo_y="Aproveitamento (%)", angulo="casa-fora"))
    dist = res["distribuicao"]
    leitura = (f"Em {fmt_valor(float(res['confrontos']), 'inteiro')} confrontos: "
               + "; ".join(f"{r['Resultado'].lower()} em {fmt_pct(float(r['Participação']))}"
                           for _, r in dist.iterrows())
               + f". Média de {fmt_valor(float(res['media_valor']), 'decimal')} "
               f"{res['rotulo_valor'].lower()} por confronto; os dois marcam em "
               f"{fmt_pct(float(res['ambos_marcam']))} e ninguém marca em "
               f"{fmt_pct(float(res['sem_gols']))}.")
    paineis.append(_painel(
        "resultado-distribuicao", "participacao",
        f"Como os confrontos de {per} costumam terminar?",
        leitura, "bar", dist["Resultado"].astype(str).tolist(),
        [_serie("Confrontos", dist["Confrontos"].astype(float),
                FAMILIAS["participacao"][0],
                pontos=["#548235", "#9AA3AD", "#C0504D"])],
        "inteiro", dist, {"Confrontos": "inteiro", "Participação": "percentual"},
        eixo_x="Confrontos", angulo="distribuicao-resultado"))
    evo = res.get("evolucao")
    if evo is not None and len(evo) >= 3:
        entidades = [c for c in evo.columns if c != "Período"]
        series = [_serie(str(c), evo[c].astype(float), cores.cor(c))
                  for c in entidades]
        leitura = ("Pontos acumulados período a período dos cinco primeiros: "
                   "linha que sobe rápido é época de domínio; linhas que se "
                   "cruzam são virada de hegemonia.")
        tipos = {str(c): "inteiro" for c in entidades} | {"Período": "ano"}
        paineis.append(_painel(
            "resultado-evolucao", "tendencia",
            f"Como a liderança em pontos se acumulou de {per}?",
            leitura, "line", evo["Período"].astype(str).tolist(), series,
            "inteiro", evo, tipos, largura="inteira", eixo_y="Pontos acumulados",
            angulo="evolucao-acumulada"))
    # --- perspectivas a mais do inventário (sem repetir ângulo) ---
    cla_todas = res["classificacao"]
    from motor_lake.curadoria import exposicao_minima_taxa
    mediana_confrontos = exposicao_minima_taxa(cla_todas["Confrontos"]) or 1
    comparaveis = cla_todas[cla_todas["Confrontos"] >= mediana_confrontos].copy()
    rot_per = res.get("rotulo_periodo") or "Períodos"
    col_pro, col_contra = f"{res['rotulo_valor']} a favor", f"{res['rotulo_valor']} contra"
    if len(comparaveis) >= 4 and col_pro in comparaveis:
        comparaveis["pro_por"] = comparaveis[col_pro] / comparaveis["Confrontos"]
        comparaveis["contra_por"] = comparaveis[col_contra] / comparaveis["Confrontos"]
        melhor_ataque = comparaveis.loc[comparaveis["pro_por"].idxmax()]
        melhor_defesa = comparaveis.loc[comparaveis["contra_por"].idxmin()]
        # quem a leitura cita precisa estar na bolinha/tabela
        top = comparaveis.head(10)
        extras = comparaveis.loc[[melhor_ataque.name, melhor_defesa.name]]
        top = pd.concat([top, extras]).drop_duplicates(subset=[rot]).head(12)
        leitura = (_como_ler_dispersao(
                       rot.lower(),
                       f"sofre poucos {res['rotulo_valor'].lower()} (defesa boa)",
                       f"sofre muitos {res['rotulo_valor'].lower()} (defesa vazada)",
                       f"marca poucos {res['rotulo_valor'].lower()} (ataque fraco)",
                       f"marca muitos {res['rotulo_valor'].lower()} (ataque forte)",
                       "O melhor canto é o superior esquerdo: marca muito e sofre pouco. "
                       "O pior é o inferior direito: marca pouco e sofre muito.")
                   + f"Mostrando {len(top)} de {len(comparaveis)} com exposição "
                   "comparável. "
                   + f"Só entra {rot.lower()} com exposição comparável "
                   f"(pelo menos a mediana de {fmt_valor(mediana_confrontos, 'inteiro')} confrontos; quem disputou pouco "
                   f"fica fora para não distorcer). Melhor ataque: {melhor_ataque[rot]} "
                   f"({fmt_valor(float(melhor_ataque['pro_por']), 'decimal')} por confronto); "
                   f"melhor defesa: {melhor_defesa[rot]} "
                   f"({fmt_valor(float(melhor_defesa['contra_por']), 'decimal')} sofridos por confronto).")
        tabela = top[[rot, "Confrontos", col_pro, col_contra]].copy()
        tabela[f"{res['rotulo_valor']} marcados por confronto"] = top["pro_por"].values
        tabela[f"{res['rotulo_valor']} sofridos por confronto"] = top["contra_por"].values
        paineis.append(_painel(
            "resultado-ataque-defesa", "dispersao",
            f"Ataque × defesa de {per}: quem marca muito e sofre pouco?",
            leitura, "scatter", top[rot].astype(str).tolist(),
            [_serie(f"{res['rotulo_valor']} marcados por confronto",
                    top["pro_por"].astype(float), FAMILIAS["dispersao"][0],
                    pontos=cores.cores(top[rot].astype(str).tolist()))],
            "decimal", tabela,
            {"Confrontos": "inteiro", col_pro: "inteiro", col_contra: "inteiro",
             f"{res['rotulo_valor']} marcados por confronto": "decimal",
             f"{res['rotulo_valor']} sofridos por confronto": "decimal"},
            largura="inteira",
            eixo_x=f"{res['rotulo_valor']} sofridos por confronto",
            eixo_y=f"{res['rotulo_valor']} marcados por confronto",
            angulo="ataque-defesa") | {
                "valores_x": top["contra_por"].astype(float).tolist(),
                "formato_x": "decimal"})
        saldo_top = comparaveis.sort_values("Saldo", ascending=False).head(10)
        leitura = (f"Saldo é {res['rotulo_valor'].lower()} a favor menos contra, "
                   f"só entre {rot.lower()}s com exposição comparável. "
                   f"{saldo_top.iloc[0][rot]} tem o maior saldo "
                   f"({fmt_valor(float(saldo_top.iloc[0]['Saldo']), 'inteiro')}); "
                   "saldo alto com poucos pontos indica ataque forte e defesa vazada, "
                   "ou o contrário — cruze com a classificação.")
        paineis.append(_painel(
            "resultado-saldo", "ranking",
            f"Quem tem o maior saldo de {res['rotulo_valor'].lower()} de {per}?",
            leitura, "bar", saldo_top[rot].astype(str).tolist(),
            [_serie("Saldo", saldo_top["Saldo"].astype(float),
                    FAMILIAS["ranking"][0],
                    pontos=cores.cores(saldo_top[rot].astype(str).tolist()))],
            "inteiro", saldo_top[[rot, "Saldo", col_pro, col_contra, "Pontos"]].copy(),
            {"Saldo": "inteiro", col_pro: "inteiro", col_contra: "inteiro",
             "Pontos": "inteiro"},
            eixo_x="Saldo", angulo="saldo"))
        col_ef = "Pontos por " + res["rotulo_valor"].lower() + " a favor"
        if col_ef in comparaveis:
            ef = comparaveis.sort_values(col_ef, ascending=False).head(10)
            fora = cla_todas[cla_todas["Confrontos"] < mediana_confrontos]
            lider_bruto = cla_todas.sort_values(col_ef, ascending=False).iloc[0]
            nota_fora = ""
            if lider_bruto[rot] not in set(ef[rot]):
                nota_fora = (f" Sem o corte, {lider_bruto[rot]} apareceria no topo "
                             f"({fmt_valor(float(lider_bruto[col_ef]), 'decimal')} pontos por "
                             f"{res['rotulo_valor'].lower()}), mas com base pequena: "
                             f"{fmt_valor(float(lider_bruto['Confrontos']), 'inteiro')} confrontos"
                             + (f" em {int(lider_bruto[rot_per])} {rot_per.lower()}"
                                if rot_per in cla_todas else "")
                             + " — taxa de quem disputou pouco não é comparável e fica fora do ranking.")
            leitura = (f"Eficiência: quantos pontos cada {rot.lower()} tira de cada "
                       f"{res['rotulo_valor'].lower()} marcado. Só entra quem tem exposição "
                       f"comparável (pelo menos {fmt_valor(mediana_confrontos, 'inteiro')} confrontos, "
                       f"a mediana do grupo; {len(fora)} ficaram fora por base pequena). "
                       f"{ef.iloc[0][rot]} lidera entre os comparáveis com "
                       f"{fmt_valor(float(ef.iloc[0][col_ef]), 'decimal')} pontos por "
                       f"{res['rotulo_valor'].lower()}, em "
                       f"{fmt_valor(float(ef.iloc[0]['Confrontos']), 'inteiro')} confrontos"
                       + (f" e {int(ef.iloc[0][rot_per])} {rot_per.lower()}"
                          if rot_per in ef else "")
                       + ": marca pouco e pontua muito, ou segura resultado como ninguém."
                       + nota_fora)
            paineis.append(_painel(
                "resultado-eficiencia", "ranking",
                f"Quem transforma {res['rotulo_valor'].lower()} em ponto com mais eficiência de {per}?",
                leitura, "bar", ef[rot].astype(str).tolist(),
                [_serie(col_ef, ef[col_ef].astype(float), FAMILIAS["ranking"][0],
                        pontos=cores.cores(ef[rot].astype(str).tolist()))],
                "decimal", ef[[rot, col_ef, "Pontos", col_pro, "Confrontos"]
                              + ([rot_per] if rot_per in ef else [])].copy(),
                {col_ef: "decimal", "Pontos": "inteiro", col_pro: "inteiro",
                 "Confrontos": "inteiro", rot_per: "inteiro"},
                eixo_x=col_ef, angulo="eficiencia"))
    # --- estatísticas declaradas: posse, escanteios, cartões, chutes ---
    # Cada variável uma vez, em forma diferente (dispersão, evolução,
    # composição) — nada de ranking repetido da mesma coisa.
    ests = res.get("estatisticas") or {}
    def _faixa_est(est):
        pers = [int(x) for x in (est.get("periodos_com_dado") or [])]
        return f"{min(pers)} a {max(pers)}" if pers else per
    def _cobertura(est):
        pers = [int(x) for x in (est.get("periodos_com_dado") or [])]
        faltando = [a for a in range(min(pers), max(pers) + 1)
                    if a not in pers] if pers else []
        nota_falta = (f" Temporada(s) sem registro dentro da faixa: "
                      f"{', '.join(str(a) for a in faltando)}." if faltando else "")
        return (f"Base: {fmt_valor(est['confrontos_com_dado'], 'inteiro')} confrontos "
                f"com a variável registrada ({_faixa_est(est)}; temporadas "
                f"completas e parciais somadas, a tabela mostra os jogos com dado "
                f"de cada clube); fora dessa faixa a fonte não registrou — "
                f"lacuna declarada, não zero.{nota_falta}")
    _formas = ["evolucao", "dispersao_aproveitamento", "dispersao_conversao"]
    for _i_est, (est_id, est) in enumerate(ests.items()):
        por_ent = est["por_entidade"]
        # variável declarada sem forma escolhida NÃO some: ganha a forma
        # seguinte do rodízio (evolução/dispersão), uma vez só
        _pares = {e.get("par") for e in ests.values() if e.get("par")}
        visao = est.get("visao") or (None if est_id in _pares
                                     else _formas[_i_est % len(_formas)])
        mediana_jogos = por_ent["jogos_com_dado"].median() if len(por_ent) else 0
        comp = por_ent[por_ent["jogos_com_dado"] >= mediana_jogos].copy()
        if visao == "dispersao_aproveitamento" and len(comp) >= 4:
            top = comp.sort_values("media", ascending=False).head(12)
            corr = float(comp["media"].corr(comp["Aproveitamento"]))
            leitura = (_como_ler_dispersao(
                           rot.lower(),
                           f"menos {est['rotulo'].lower()} por confronto",
                           f"mais {est['rotulo'].lower()} por confronto",
                           "aproveita poucos pontos", "aproveita muitos pontos",
                           "O canto superior direito junta as duas coisas: muito "
                           f"{est['rotulo'].lower()} e muito ponto. Bolinha em cima à "
                           "esquerda pontua bem mesmo com pouco.")
                       + f"Mostrando {len(top)} de {len(comp)} com exposição "
                       f"comparável; a correlação é calculada sobre os {len(comp)}. "
                       f"Correlação de {corr:.2f}".replace(".", ",") +
                       " — associação, não prova de causa: um número maior aqui não garante "
                       f"pontuar. {_cobertura(est)}")
            tabela = top[[rot, "media", "Aproveitamento", "jogos_com_dado",
                          "temporadas"]].rename(columns={
                              "media": f"{est['rotulo']} média por confronto",
                              "jogos_com_dado": "Jogos com dado",
                              "temporadas": "Temporadas com dado"})
            paineis.append(_painel(
                f"resultado-est-{est_id}", "dispersao",
                f"{est['rotulo']} maior significa mais ponto? ({_faixa_est(est)})",
                leitura, "scatter", top[rot].astype(str).tolist(),
                [_serie("Aproveitamento (%)",
                        (top["Aproveitamento"] * 100).astype(float),
                        FAMILIAS["dispersao"][0],
                        pontos=cores.cores(top[rot].astype(str).tolist()))],
                "decimal", tabela,
                {f"{est['rotulo']} média por confronto": "decimal",
                 "Aproveitamento": "percentual", "Jogos com dado": "inteiro",
                 "Temporadas com dado": "inteiro"},
                largura="inteira",
                eixo_x=f"{est['rotulo']} média por confronto",
                eixo_y="Aproveitamento (%)", angulo=f"est-{est_id}") | {
                    "valores_x": top["media"].astype(float).tolist(),
                    "formato_x": "decimal"})
        elif visao == "dispersao_conversao" and len(comp) >= 4:
            col_gols = f"{res['rotulo_valor']} por confronto"
            top = comp.sort_values("media", ascending=False).head(12)
            corr = float(comp["media"].corr(comp[col_gols]))
            leitura = (_como_ler_dispersao(
                           rot.lower(),
                           f"menos {est['rotulo'].lower()} por confronto",
                           f"mais {est['rotulo'].lower()} por confronto",
                           f"marca poucos {res['rotulo_valor'].lower()}",
                           f"marca muitos {res['rotulo_valor'].lower()}",
                           "O canto superior esquerdo é eficiência: marca muito "
                           "finalizando pouco. O inferior direito finaliza muito "
                           "e marca pouco.")
                       + f"Mostrando {len(top)} de {len(comp)} com exposição "
                       f"comparável; a correlação é calculada sobre os {len(comp)}. "
                       f"Correlação de {corr:.2f}".replace(".", ",") +
                       " — finalizar mais costuma acompanhar marcar mais, mas "
                       f"ponto alto com valor baixo no eixo horizontal é eficiência. {_cobertura(est)}")
            tabela = top[[rot, "media", col_gols, "jogos_com_dado",
                          "temporadas"]].rename(columns={
                              "media": f"{est['rotulo']} por confronto",
                              "jogos_com_dado": "Jogos com dado",
                              "temporadas": "Temporadas com dado"})
            paineis.append(_painel(
                f"resultado-est-{est_id}", "dispersao",
                f"Quem finaliza mais marca mais de {_faixa_est(est)}? ({est['rotulo'].lower()} × {res['rotulo_valor'].lower()} por confronto)",
                leitura, "scatter", top[rot].astype(str).tolist(),
                [_serie(col_gols, top[col_gols].astype(float),
                        FAMILIAS["dispersao"][0],
                        pontos=cores.cores(top[rot].astype(str).tolist()))],
                "decimal", tabela,
                {f"{est['rotulo']} por confronto": "decimal",
                 col_gols: "decimal", "Jogos com dado": "inteiro",
                 "Temporadas com dado": "inteiro"},
                largura="inteira", eixo_x=f"{est['rotulo']} por confronto",
                eixo_y=col_gols, angulo=f"est-{est_id}") | {
                    "valores_x": top["media"].astype(float).tolist(),
                    "formato_x": "decimal"})
        elif visao == "evolucao" and est.get("por_periodo") is not None \
                and len(est["por_periodo"]) >= 3:
            pp = est["por_periodo"]
            col_per = pp.columns[0]
            comparaveis_pp, parciais_pp = _separar_periodos_parciais(pp)
            nota_parcial = ""
            faixa = _faixa_est(est)
            if len(parciais_pp):
                detalhes = "; ".join(
                    f"{int(r[col_per])} tinha só {fmt_valor(float(r['jogos_com_dado']), 'inteiro')} "
                    f"linhas com dado (contra ~{fmt_valor(float(pp['jogos_com_dado'].median()), 'inteiro')} "
                    "numa temporada típica), então o valor dele não é comparável"
                    for _, r in parciais_pp.iterrows())
                nota_parcial = (f" Atenção ao começo da série: {detalhes}. Por isso a "
                                "linha começa no primeiro período comparável e o período "
                                "parcial fica só na tabela, marcado como parcial — ele "
                                "parece diferente porque a base é ínfima, não porque o "
                                "jogo mudou.")
                faixa = (f"{int(comparaveis_pp[col_per].min())} a "
                         f"{int(comparaveis_pp[col_per].max())}")
            leitura = (f"Média de {est['rotulo'].lower()} por {rot.lower()} em cada "
                       f"confronto, temporada a temporada. {_cobertura(est)} "
                       "Temporada sem ponto na linha é temporada sem registro na fonte."
                       + nota_parcial)
            tabela = pp.rename(columns={"media": f"{est['rotulo']} por confronto",
                                        "jogos_com_dado": "Linhas com dado"})
            if len(parciais_pp):
                tabela["Situação"] = ["parcial"
                                      if int(v) in set(parciais_pp[col_per].astype(int))
                                      else "comparável" for v in pp[col_per]]
            paineis.append(_painel(
                f"resultado-est-{est_id}", "tendencia",
                f"Como {est['rotulo'].lower()} por confronto mudou de {faixa}?",
                leitura, "line", comparaveis_pp[col_per].astype(int).astype(str).tolist(),
                [_serie(f"{est['rotulo']} por confronto",
                        comparaveis_pp["media"].astype(float), FAMILIAS["tendencia"][0])],
                "decimal", tabela,
                {col_per: "ano", f"{est['rotulo']} por confronto": "decimal",
                 "Linhas com dado": "inteiro"},
                largura="inteira", eixo_y=f"{est['rotulo']} por confronto",
                angulo=f"est-{est_id}"))
        elif visao == "empilhado" and est.get("par") in ests and len(comp) >= 4:
            par = ests[est["par"]]["por_entidade"].set_index(rot)["media"]
            comp["par_media"] = comp[rot].map(par)
            top = comp.sort_values("media", ascending=False).head(12)
            leitura = (f"Disciplina por confronto: barra empilhada com "
                       f"{est['rotulo'].lower()} (amarelo) e "
                       f"{ests[est['par']]['rotulo'].lower()} (vermelho) por jogo, "
                       f"só {rot.lower()}s com exposição comparável. "
                       f"{_cobertura(est)}")
            tabela = top[[rot, "media", "par_media", "jogos_com_dado",
                          "temporadas"]].rename(columns={
                              "media": f"{est['rotulo']} por confronto",
                              "par_media": f"{ests[est['par']]['rotulo']} por confronto",
                              "jogos_com_dado": "Jogos com dado",
                              "temporadas": "Temporadas com dado"})
            paineis.append(_painel(
                f"resultado-est-{est_id}", "composicao",
                f"Quem é mais indisciplinado de {_faixa_est(est)}? {est['rotulo']} e {ests[est['par']]['rotulo'].lower()} por confronto",
                leitura, "column_stacked", top[rot].astype(str).tolist(),
                [_serie(f"{est['rotulo']} por confronto",
                        top["media"].astype(float), "#D9A400"),
                 _serie(f"{ests[est['par']]['rotulo']} por confronto",
                        top["par_media"].astype(float), "#C0504D")],
                "decimal", tabela,
                {f"{est['rotulo']} por confronto": "decimal",
                 f"{ests[est['par']]['rotulo']} por confronto": "decimal",
                 "Jogos com dado": "inteiro", "Temporadas com dado": "inteiro"},
                largura="inteira", eixo_y="Cartões por confronto",
                angulo=f"est-{est_id}"))
    # --- recortes de tempo: ida × volta, fase, década (não é ranking) ---
    recortes = res.get("recortes_tempo") or {}
    perguntas_recorte = {
        "turno": f"1º turno (ida) × 2º turno (volta) de {per}: o jogo muda?",
        "fase": f"Início, meio e fim da temporada de {per}: quando sai mais {res['rotulo_valor'].lower()}?",
        "decada": f"Como {res['rotulo_valor'].lower()} por confronto e o mando mudaram por década ({per})?",
    }
    for nome_rec, tabela_rec in recortes.items():
        if tabela_rec is None or len(tabela_rec) < 2:
            continue
        col_gols = f"{res['rotulo_valor']} por confronto"
        col_va = f"Vitória de quem joga {res['rotulo_a']}"
        leitura = (f"Cada barra é um recorte de tempo de {per}, com todos os "
                   f"confrontos daquele recorte (a coluna Confrontos mostra a base). "
                   f"Altura: {res['rotulo_valor'].lower()} por confronto. "
                   "A tabela traz também vitória de quem joga "
                   f"{res['rotulo_a']}, empate e vitória de quem joga {res['rotulo_b']}.")
        tipos_rec = {"Confrontos": "inteiro", col_gols: "decimal",
                     col_va: "percentual", "Empate": "percentual",
                     f"Vitória de quem joga {res['rotulo_b']}": "percentual"}
        paineis.append(_painel(
            f"resultado-recorte-{nome_rec}", "tendencia" if nome_rec == "decada" else "cruzamento",
            perguntas_recorte.get(nome_rec, f"Recorte {nome_rec} de {per}?"),
            leitura, "line" if nome_rec == "decada" else "column",
            tabela_rec["Recorte"].astype(str).tolist(),
            [_serie(col_gols, tabela_rec[col_gols].astype(float),
                    FAMILIAS["tendencia"][0])],
            "decimal", tabela_rec, tipos_rec, largura="inteira",
            eixo_y=col_gols, angulo=f"recorte-{nome_rec}"))
    placares = res.get("placares")
    if placares is not None and len(placares):
        comum = placares.iloc[0]
        leitura = (f"O placar mais comum é {comum['Placar']}, em "
                   f"{fmt_pct(float(comum['Participação']))} dos confrontos "
                   f"({fmt_valor(float(comum['Confrontos']), 'inteiro')} vezes). "
                   "Placar é lido como mandante × visitante: 1 x 0 é vitória magra de quem joga em casa.")
        paineis.append(_painel(
            "resultado-placares", "participacao",
            f"Quais placares mais se repetem de {per}?",
            leitura, "bar", placares["Placar"].astype(str).tolist(),
            [_serie("Confrontos", placares["Confrontos"].astype(float),
                    FAMILIAS["participacao"][0],
                    pontos=cores.cores(placares["Placar"].astype(str).tolist()))],
            "inteiro", placares,
            {"Confrontos": "inteiro", "Participação": "percentual"},
            eixo_x="Confrontos", angulo="placares"))
    return paineis


# ------------------------------------------------------------------ montagem

def _fatia_legivel(r):
    """Pizza/rosca só quando a menor fatia cabe número (>= 8%)."""
    _, valores = _agrupar_outros(r["tabela"])
    total = sum(valores)
    return total > 0 and min(valores) / total >= 0.08 and all(v >= 0 for v in valores)


def _escolher_ranking(ranks, usados, preferir_fatia=False):
    """Próximo ranking com ângulo novo: medida diferente primeiro,
    depois dimensão diferente; nunca o mesmo par já usado."""
    candidatos = [r for r in ranks if (r["medida"], r["dimensao"]) not in usados]
    if not candidatos:
        return None
    medidas_usadas = {m for m, _ in usados}
    def menor_fatia(r):
        _, valores = _agrupar_outros(r["tabela"])
        return min(valores) / sum(valores) if sum(valores) else 0
    candidatos.sort(key=lambda r: (
        bool(r.get("tem_negativo")),
        not (preferir_fatia and _fatia_legivel(r)),
        r["medida"] in medidas_usadas,
        -menor_fatia(r) if preferir_fatia else 0))
    return candidatos[0]


def montar_paineis(contexto, analise):
    """Painéis do dashboard na ordem de leitura + ausências explicadas.

    Diversificação: no máximo um ranking, uma participação e uma
    tendência por medida; os demais painéis buscam outra medida ou
    dimensão declarada em vez de repetir o mesmo ângulo."""
    cores = RegistroCores()
    paineis, ausencias = [], []
    if not analise:
        return {"paineis": [], "ausencias": ["Sem análise descritiva: declare dimensões e "
                                             "medidas nos relatórios do projeto."], "cores": {}}
    tends = analise.get("tendencias") or []
    ranks = analise.get("rankings") or []
    cruzes = analise.get("cruzamentos") or []
    fluxo_dados = analise.get("fluxo")

    for r in ranks[:6]:
        cores.cores(r["tabela"].iloc[:10, 0].astype(str).tolist())

    tendencia = tends[0] if tends else None
    if tendencia:
        paineis.append(_painel_tendencia(tendencia, cores))
    else:
        ausencias.append("Linha de tendência e área acumulada: o projeto não declarou relatório "
                         "por período (ano-mês/ano), então não há evolução para desenhar.")

    usados = set()
    tem_resultado = bool(analise.get("resultados"))
    ranking = None if tem_resultado else (ranks[0] if ranks else None)
    if tem_resultado and ranks:
        ausencias.append(
            "Ranking/participação genéricos por medida×dimensão não entraram: "
            "o confronto pareado já cobre classificação, casa × fora, forma, "
            "ataque × defesa e eficiência — repetir ranking seria a mesma "
            "análise com outro nome.")
    participacao = None
    if ranking:
        paineis.append(_painel_ranking(ranking, cores))
        usados.add((ranking["medida"], ranking["dimensao"]))
        # participação: outro ângulo se existir; senão o mesmo ranking
        # (um painel de participação por medida continua valendo)
        participacao = _escolher_ranking(ranks, usados, preferir_fatia=True) or ranking
        paineis.append(_painel_participacao(participacao, cores, "pie",
                                            "participacao-pizza"))
        usados.add((participacao["medida"], participacao["dimensao"]))
    elif not tem_resultado:
        ausencias.append("Barras de ranking e pizza de participação: nenhuma dimensão declarada "
                         "com medida somável para ranquear.")

    if fluxo_dados:
        paineis.append(_painel_fluxo(fluxo_dados, cores))
        saldo = _painel_saldo(fluxo_dados)
        if saldo:
            paineis.append(saldo)
    else:
        # colunas só com medida nova: repetir o ranking em outro formato
        # não é ângulo novo
        colunas = None if tem_resultado else next(
            (r for r in ranks if r["medida"] not in {m for m, _ in usados}), None)
        if colunas:
            paineis.append(_painel_colunas_ranking(colunas, cores))
            usados.add((colunas["medida"], colunas["dimensao"]))

    # segunda participação (rosca) só com medida ainda não usada nela
    rosca = None if tem_resultado else next(
        (r for r in ranks
         if participacao is None or r["medida"] != participacao["medida"]), None)
    if rosca and (rosca["medida"], rosca["dimensao"]) not in usados:
        paineis.append(_painel_participacao(rosca, cores, "doughnut",
                                            "participacao-rosca"))
        usados.add((rosca["medida"], rosca["dimensao"]))
    elif fluxo_dados and fluxo_dados.get("recortes"):
        nome_recorte, tabela_recorte = next(iter(fluxo_dados["recortes"].items()))
        rot_s = fluxo_dados["rotulo_saida"]
        if rot_s in tabela_recorte and len(tabela_recorte) >= 2:
            fake = {"dimensao": nome_recorte.lower(), "medida": rot_s.lower(), "formato": "inteiro",
                    "tabela": pd.DataFrame({nome_recorte: tabela_recorte.iloc[:, 0],
                                            rot_s: tabela_recorte[rot_s].astype(float),
                                            "Participação": tabela_recorte[rot_s] /
                                            max(tabela_recorte[rot_s].sum(), 1)})}
            paineis.append(_painel_participacao(fake, cores, "doughnut", "participacao-rosca"))

    # cruzamento dimensão×dimensão entra como mapa de calor (abaixo),
    # não também como empilhado: uma análise de cada coisa
    composicao = _composicao_tempo(contexto, cores)
    if composicao:
        paineis.append(composicao)
    elif not tem_resultado:
        ausencias.append("Colunas empilhadas de composição: falta um cruzamento período × dimensão "
                         "ou dimensão × dimensão declarado.")

    # acumulado só de outra medida: da mesma, é a tendência repetida
    outra_tendencia = next((t for t in tends
                            if tendencia is None or t["medida"] != tendencia["medida"]), None)
    if outra_tendencia:
        acumulado = _painel_acumulado(outra_tendencia)
        if acumulado:
            paineis.append(acumulado)

    dispersao = None if tem_resultado else _painel_dispersao(contexto, cores)
    if dispersao:
        paineis.append(dispersao)
    elif not tem_resultado:
        ausencias.append("Dispersão: nenhum relatório por categoria com duas medidas comparáveis "
                         "(duas medidas por categoria).")
    if cruzes:
        heatmap = _painel_heatmap(contexto, cruzes[0])
        if heatmap:
            paineis.append(heatmap)
    paineis.extend(_paineis_resultado(analise.get("resultados"), cores))
    # qualidade não vira painel: a nota já está no banner e o detalhe,
    # uma vez só, na aba Qualidade e Confiança (curadoria).

    # projeto com uma medida só: explica a concentração e o caminho
    medidas_declaradas = {m for nome, (df, formatos)
                          in (contexto.get("relatorios") or {}).items()
                          for m in formatos if m in df}
    if len(medidas_declaradas) == 1 and paineis:
        unica = next(iter(medidas_declaradas))
        nota = (f" Os painéis se concentram em {_legivel(unica).lower()} porque é a única "
                "medida declarada neste projeto; declare outras medidas ou dimensões "
                "nos relatórios (ex.: uma segunda medida somável e um cruzamento) "
                "para o dashboard diversificar os ângulos automaticamente.")
        paineis[0]["leitura"] += nota
        ausencias.append("Diversificação limitada:" + nota)
    # Curadoria: nenhuma análise repetida e teto de painéis. O que sai
    # fica declarado na cobertura, não some em silêncio.
    from motor_lake.curadoria import MAX_PAINEIS_DASHBOARD, curar_paineis
    try:
        limite = int(((contexto["projeto"].get("analise") or {}).get("curadoria") or {})
                     .get("max_paineis", MAX_PAINEIS_DASHBOARD))
    except (TypeError, ValueError):
        limite = MAX_PAINEIS_DASHBOARD
    if limite < 1:
        limite = MAX_PAINEIS_DASHBOARD
    paineis, cortados = curar_paineis(paineis, limite)
    if cortados:
        ausencias.append(
            "Curadoria (uma análise de cada coisa): "
            + "; ".join(f"'{p['pergunta']}'" for p in cortados)
            + " não entraram no Dashboard — mesma medida/dimensão já "
              "analisada neste relatório ou excedente do teto de painéis; "
              "o que couber em outra aba aparece lá uma vez só, e os dados "
              "completos estão no anexo.")
    return {"paineis": paineis, "ausencias": ausencias, "cores": cores.mapa,
            "cortados": cortados}
