"""Cobertura de perspectivas e roteiro Power BI.

Regra do relatório (qualquer projeto): nenhuma medida/dimensão declarada
relevante fica sem ângulo, nenhum ângulo se repete sem perspectiva nova, e
o relatório declara a cobertura — o que foi analisado, o que ficou de fora
e por quê. O mesmo mapa vira o roteiro "o que levantar no Power BI":
páginas, visuais, medidas DAX por visual, segmentações e ordem de leitura,
espelhando as perspectivas do relatório para o Gustavo executar na empresa.
"""
from motor_lake import config as cfg
from motor_lake.excel_saida import _legivel


def _grupos(regra):
    return [str(x).rsplit(".", 1)[-1] for x in cfg._lista(regra.get("agrupar_por"))]


def cobertura(contexto, analise):
    """Mapa medida/dimensão declarada -> ângulos em que aparece."""
    projeto = contexto.get("projeto") or {}
    analise = analise or {}
    medidas, dimensoes = {}, {}
    for nome, (df, formatos) in (contexto.get("relatorios") or {}).items():
        regra = (projeto.get("relatorios") or {}).get(nome, {})
        grupos = _grupos(regra)
        for medida in formatos:
            if medida not in df:
                continue
            item = medidas.setdefault(medida, {"angulos": set(), "relatorios": set(),
                                               "somavel": False})
            item["relatorios"].add(nome)
            cm = (regra.get("medidas") or {}).get(medida) or {}
            item["somavel"] = item["somavel"] or bool(
                cm.get("soma") or cm.get("contagem") or cm.get("distintos"))
        for grupo in grupos:
            if grupo in df:
                dimensoes.setdefault(grupo, {"angulos": set(), "relatorios": set()})
                dimensoes[grupo]["relatorios"].add(nome)
    for r in analise.get("rankings") or []:
        medidas.setdefault(r["medida"], {"angulos": set(), "relatorios": set(),
                                         "somavel": True})["angulos"].add(
            f"ranking por {_legivel(r['dimensao']).lower()}")
        dimensoes.setdefault(r["dimensao"], {"angulos": set(), "relatorios": set()}
                             )["angulos"].add(f"ranking de {_legivel(r['medida']).lower()}")
    for t in analise.get("tendencias") or []:
        medidas.setdefault(t["medida"], {"angulos": set(), "relatorios": set(),
                                         "somavel": True})["angulos"].add(
            "tendência no tempo")
        if t.get("dimensao"):
            dimensoes.setdefault(t["dimensao"], {"angulos": set(),
                                                 "relatorios": set()}
                                 )["angulos"].add("tendência no tempo")
    for cz in analise.get("cruzamentos") or []:
        medidas.setdefault(cz["medida"], {"angulos": set(), "relatorios": set(),
                                          "somavel": True})["angulos"].add(
            "cruzamento " + " × ".join(_legivel(g).lower() for g in cz["grupos"]))
        for g in cz["grupos"]:
            dimensoes.setdefault(g, {"angulos": set(), "relatorios": set()}
                                 )["angulos"].add("cruzamento")
    distribuicoes = analise.get("distribuicoes")
    if distribuicoes is not None and len(distribuicoes):
        for medida_legivel in distribuicoes["Medida"]:
            for medida in medidas:
                if _legivel(medida) == medida_legivel:
                    medidas[medida]["angulos"].add("distribuição (mediana/quartis)")
    linhas = []
    for medida, item in sorted(medidas.items()):
        if item["angulos"]:
            situacao, motivo = "Analisada", "; ".join(sorted(item["angulos"]))
        elif not item["somavel"]:
            situacao = "Fora de ranking/tendência"
            motivo = ("medida não somável declarada (média/percentual): somar "
                      "não tem sentido; aparece nas tabelas dos relatórios e "
                      "na dispersão quando há par comparável")
        else:
            situacao = "Fora"
            motivo = ("sem relatório agrupado por dimensão ou período que a "
                      "sustente; declare um agrupamento para ela entrar")
        linhas.append({"Item": _legivel(medida), "Tipo": "Medida",
                       "Situação": situacao, "Onde aparece / por quê": motivo})
    for dimensao, item in sorted(dimensoes.items()):
        if item["angulos"]:
            situacao, motivo = "Analisada", "; ".join(sorted(item["angulos"]))
        else:
            situacao = "Fora"
            motivo = ("dimensão só aparece como recorte de tabela; declare um "
                      "relatório agrupado por ela para virar ranking/cruzamento")
        linhas.append({"Item": _legivel(dimensao), "Tipo": "Dimensão",
                       "Situação": situacao, "Onde aparece / por quê": motivo})
    analisadas = sum(1 for l in linhas if l["Situação"] == "Analisada")
    return {"linhas": linhas, "analisadas": analisadas, "total": len(linhas),
            "resumo": (f"Cobertura de perspectivas: {analisadas} de {len(linhas)} "
                       "medidas/dimensões declaradas aparecem em algum ângulo "
                       "registrado (ranking, tendência, cruzamento ou "
                       "distribuição). Painel cortado por curadoria/teto é "
                       "declarado no Dashboard; o que ficou de fora aqui "
                       "está nomeado com o motivo.")}


def _medidas_familia(catalogo, palavras, limite=4):
    oficiais = [m for m in catalogo.get("medidas") or []
                if m.get("status") == "oficial"]
    escolhidas = [m["nome"] for m in oficiais
                  if any(p in m["familia"].lower() or p in m["nome"].lower()
                         for p in palavras)]
    return escolhidas[:limite]


def roteiro_power_bi(catalogo, projeto=None, dims=None):
    """Páginas/visuais/medidas/segmentações espelhando o relatório."""
    projeto = projeto or {}
    personas = []
    for m in catalogo.get("medidas") or []:
        if m.get("persona") and m["persona"] not in personas:
            personas.append(m["persona"])
    segmentacoes = []
    for nd, df in (dims or {}).items():
        colunas = list(df.columns) if hasattr(df, "columns") else list(df or [])
        pessoais = {"nome", "cpf", "cnpj", "email", "telefone", "celular",
                    "endereco", "nascimento", "rg", "pix"}
        validas = [c for c in colunas
                   if not str(c).startswith("sk_")
                   and not set(str(c).lower().split("_")) & ({"id", "codigo", "cod"} | pessoais)]
        for coluna in validas[:3]:
            segmentacoes.append(f"`{nd}[{coluna}]`")
    if not segmentacoes:
        for nome, regra in ((projeto.get("relatorios") or {}).items()):
            for grupo in _grupos(regra):
                if grupo not in ("ano_mes", "ano", "mes"):
                    segmentacoes.append(f"`{_legivel(grupo)}`")
    segmentacoes = list(dict.fromkeys(segmentacoes))[:6]
    base = _medidas_familia(catalogo, ["base", "total"], 4)
    tempo = _medidas_familia(catalogo, ["tempo", "mês", "mes", "ano anterior"], 4)
    participacao = _medidas_familia(catalogo, ["participa", "concentra"], 4)
    ranking = _medidas_familia(catalogo, ["ranking", "top"], 4)
    qualidade = _medidas_familia(catalogo, ["qualidade", "preenchid"], 3)
    paginas = [
        ("1. Visão executiva", personas[0] if personas else "Diretoria",
         [("Cartões (KPI)", base[:3] or ["medidas base do dicionário"]),
          ("Gráfico de linhas — tendência", tempo[:2] or base[:1]),
          ("Barras horizontais — ranking principal", ranking[:2] or base[:1])]),
        ("2. Tendência e comparativos", "Gerência",
         [("Linhas com média móvel", tempo or base[:2]),
          ("Colunas — período atual × anterior", tempo[2:4] or tempo[:2]),
          ("Tabela de variação por período", tempo[:3])]),
        ("3. Rankings e participação", "Gerência",
         [("Barras horizontais por dimensão (rótulo em toda barra)",
           ranking or base[:2]),
          ("Pizza/rosca só se a menor fatia couber número; senão barras",
           participacao or base[:2]),
          ("Tabela com participação e soma até aqui", participacao[:2])]),
        ("4. Cruzamentos e distribuição", "Análise",
         [("Matriz (heatmap) dimensão × dimensão", base[:2]),
          ("Dispersão — duas medidas por categoria", base[:2]),
          ("Colunas empilhadas — composição no tempo", participacao[:2] or base[:2])]),
        ("5. Qualidade e confiança", "Análise",
         [("Cartões de cobertura/completude", qualidade or base[:2]),
          ("Tabela do que ficou de fora e por quê", qualidade[:2])]),
    ]
    linhas = ["## O que levantar no Power BI (roteiro por projeto)", "",
              "Este relatório é o espelho: monte as páginas abaixo na mesma "
              "ordem de leitura, com os visuais e as medidas DAX indicadas "
              "(nomes exatos do dicionário). Regra anti-repetição: um "
              "ranking, uma participação e uma tendência por medida; os "
              "demais visuais usam outra medida ou dimensão declarada. "
              "Todo rótulo de categoria aparece sempre — se apertar, "
              "aumente o visual ou reduza a fonte, nunca oculte nome.", ""]
    if personas:
        linhas += [f"Personas declaradas: {', '.join(personas)}. "
                   "Página 1 é para a primeira persona; as demais descem "
                   "para gerência e análise.", ""]
    for titulo, persona, visuais in paginas:
        linhas += [f"### Página {titulo} — para {persona}", ""]
        for ordem, (visual, medidas) in enumerate(visuais, 1):
            nomes = ", ".join(f"`[{m}]`" for m in medidas if m) or "—"
            linhas.append(f"{ordem}. **{visual}** — medidas: {nomes}")
        if segmentacoes:
            linhas.append(f"- Segmentações da página: {', '.join(segmentacoes)}"
                          " (e período do calendário, quando houver).")
        linhas.append("- Ordem de leitura: de cima para baixo, da esquerda "
                      "para a direita; título de cada visual em pergunta.")
        linhas.append("")
    linhas += ["Manutenção: quando uma medida ou dimensão nova for declarada, "
               "ela entra em um ângulo novo (não repete o existente) e este "
               "roteiro é regenerado junto com o relatório.", ""]
    return "\n".join(linhas)
