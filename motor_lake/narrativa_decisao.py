"""Narrativa descritiva e tomada de decisão dos relatórios Gold.

Transforma o pacote de ``analise_descritiva.analisar`` em duas leituras que
tabela e gráfico sozinhos não entregam:

1. **Análise descritiva** — texto corrido de analista, capítulo por tema
   (evolução, composição, oportunidade, cruzamentos, distribuição, fluxo,
   qualidade), cada um com números citados, "o que isso significa" e
   ressalva quando a leitura é fraca. Tema que não cabe no dado é omitido
   e registrado, nunca preenchido com texto genérico.
2. **Tomada de decisão** — recomendação principal fundamentada nas
   descobertas, opções por decisão (impacto estimado com premissa
   explícita, esforço, risco, prazo, como medir), priorização
   impacto × esforço, plano 30/60/90, o que não fazer, riscos de não
   agir e gatilhos para mudar de rota.

Genérico por tipo de achado (concentração, oportunidade, queda, fluxo,
qualidade...), nada preso a um domínio. Ajustes por projeto no YAML:

    analise:
      descritiva:
        omitir: [eventos]              # temas que o projeto não quer
      decisao:
        recomendacao: "Texto do dono do projeto (substitui a automática)"
        nao_fazer: ["Não abrir loja nova antes de..."]
        revisao_dias: 60               # prazo padrão de revisão das metas

Impacto quantificado é estimativa com premissa declarada, não promessa:
quem lê sabe exatamente o que foi assumido para chegar ao número.
"""
import numpy as np
import pandas as pd

from motor_lake.analise_descritiva import MESES, fmt_pct, fmt_valor
from motor_lake.design import rotulo_valor
from motor_lake.excel_saida import _legivel

TRIVIAIS = {"status", "situacao", "evento_principal", "classificacao", "tipo_evento"}
MEDIDAS_PESSOAS = {"colaboradores", "funcionarios", "pessoas", "headcount", "quadro"}


def _periodo_legivel(valor):
    texto = str(valor)
    if len(texto) == 7 and texto[4] == "-":
        try:
            mes = int(texto[5:7])
            if not 1 <= mes <= 12:
                return texto
            return f"{MESES[mes - 1]}/{texto[:4]}"
        except (ValueError, IndexError):
            return texto
    return texto


def _yoy_ano_mes(serie):
    """Variação contra o mesmo mês do ano anterior, pelo RÓTULO do mês.

    Com buraco na série, iloc[-13] após dropna compara o mês errado;
    aqui o mês-alvo é calculado do último mês com dado e procurado
    pelo nome — se ele não existe/sem dado, devolve None (não inventa).
    """
    valida = serie.dropna()
    if len(valida) < 2:
        return None
    ultimo_rotulo = str(valida.index[-1])
    if len(ultimo_rotulo) != 7 or ultimo_rotulo[4] != "-":
        return None
    try:
        ano, mes = int(ultimo_rotulo[:4]), int(ultimo_rotulo[5:7])
    except ValueError:
        return None
    alvo = f"{ano - 1:04d}-{mes:02d}"
    if alvo not in serie.index:
        return None
    base = serie.loc[alvo]
    if base is None or (isinstance(base, float) and base != base) or not float(base):
        return None
    return float(valida.iloc[-1]) / float(base) - 1


def _inteiro(valor):
    return f"{int(round(valor)):,}".replace(",", ".")


# ------------------------------------------------------------------ descritiva

def _capitulo(tema, titulo, paragrafos, significa, ressalva=None):
    return {"tema": tema, "titulo": titulo, "paragrafos": paragrafos,
            "significa": significa, "ressalva": ressalva}


def _abertura(contexto, analise):
    score = analise["score"]
    nome = contexto["projeto"].get("nome_exibicao") or _legivel(contexto.get("nome", "projeto"))
    periodo = ""
    tends = analise.get("tendencias") or []
    fluxo_dados = analise.get("fluxo")
    if tends and len(tends[0]["serie"]):
        serie = tends[0]["serie"]
        periodo = (f" de {_periodo_legivel(serie.index[0])} a "
                   f"{_periodo_legivel(serie.index[-1])}")
    elif fluxo_dados and len(fluxo_dados["por_ano"]):
        anos = fluxo_dados["por_ano"]["Ano"]
        periodo = f" de {int(anos.iloc[0])} a {int(anos.iloc[-1])}"
    paragrafo = (
        f"Esta análise cobre os dados de {nome}{periodo}. "
        f"Recebemos {_inteiro(score['chegaram'])} linhas e aproveitamos "
        f"{_inteiro(score['aproveitadas'])} ({fmt_pct(score['cobertura'])}) — "
        f"{_inteiro(score['quarentena'])} ficaram separadas para revisão e "
        f"{_inteiro(score['duplicadas'])} eram duplicadas. "
        f"A nota de qualidade do dado é {score['nota']:.0f} de 100, o que "
        + ("permite decidir com confiança sobre o que vem a seguir."
           if score["nota"] >= score["limiar_verde"] else
           "pede leitura com ressalva: o capítulo de qualidade explica onde está o buraco."
           if score["nota"] >= score["limiar_ambar"] else
           "recomenda corrigir a fonte antes de decidir qualquer coisa grande."))
    return _capitulo("abertura", "O retrato geral", [paragrafo],
                     "É o tamanho da base e o quanto dá para confiar nela antes de olhar "
                     "qualquer número de negócio.")


def _cap_evolucao(analise):
    tends = analise.get("tendencias") or []
    if not tends:
        return None
    t = tends[0]
    serie = t["serie"].astype(float).dropna()
    if len(serie) < 3:
        return None
    med = _legivel(t["medida"]).lower()
    primeiro, ultimo = float(serie.iloc[0]), float(serie.iloc[-1])
    crescimento = t.get("crescimento_total")
    media_movel = float(serie.tail(3).mean())
    melhor_i, pior_i = serie.idxmax(), serie.idxmin()
    paragrafos = []
    if crescimento is not None:
        direcao = "cresceu" if crescimento > 0.02 else "encolheu" if crescimento < -0.02 \
            else "ficou praticamente estável"
        paragrafos.append(
            f"{_legivel(t['medida'])} {direcao} no período: saiu de "
            f"{fmt_valor(primeiro, t['formato'])} em {_periodo_legivel(serie.index[0])} para "
            f"{fmt_valor(ultimo, t['formato'])} em {_periodo_legivel(serie.index[-1])} "
            f"({fmt_pct(crescimento, sinal=True)}). O melhor período foi "
            f"{_periodo_legivel(melhor_i)}, com {fmt_valor(float(serie.max()), t['formato'])}; "
            f"o mais fraco, {_periodo_legivel(pior_i)}, com "
            f"{fmt_valor(float(serie.min()), t['formato'])}.")
    anterior = float(serie.iloc[-2])
    if anterior > 0:
        var = ultimo / anterior - 1
        texto_var = (f"No último período, a variação foi de {fmt_pct(var, sinal=True)} "
                     f"sobre o anterior.")
        # "Mesmo mês do ano anterior" só existe em série mensal; em série
        # anual, iloc[-13] compararia com 13 anos atrás.
        yoy = _yoy_ano_mes(t["serie"].astype(float)) \
            if t.get("dimensao") == "ano_mes" else None
        if yoy is not None:
            texto_var += (f" Contra o mesmo mês do ano anterior, a variação é de "
                          f"{fmt_pct(yoy, sinal=True)} — é essa a comparação que "
                          f"desconta a sazonalidade.")
        paragrafos.append(
            texto_var + f" A média móvel dos 3 últimos períodos está em "
            f"{fmt_valor(media_movel, t['formato'])} — é esse o patamar recente de "
            f"{med}, sem o ruído de um período isolado.")
    # sazonalidade: só com 2 anos ou mais de meses
    meses = [str(v)[5:7] for v in serie.index if len(str(v)) == 7 and str(v)[4] == "-"]
    if len(meses) == len(serie) and len(serie) >= 24:
        por_mes = pd.Series(serie.values).groupby(meses).mean()
        # Diferença de 1% entre meses não é "sazonalidade clara": exige
        # magnitude mínima declarada (10%) para afirmar o padrão.
        if len(por_mes) == 12 and por_mes.min() > 0 \
                and float(por_mes.max() / por_mes.min() - 1) >= 0.10:
            forte, fraco = por_mes.idxmax(), por_mes.idxmin()
            paragrafos.append(
                f"Há sazonalidade clara: {MESES[int(forte) - 1]} é historicamente o mês "
                f"mais forte (média de {fmt_valor(float(por_mes.max()), t['formato'])}) e "
                f"{MESES[int(fraco) - 1]} o mais fraco "
                f"({fmt_valor(float(por_mes.min()), t['formato'])}), uma diferença de "
                f"{fmt_pct(float(por_mes.max() / por_mes.min() - 1))} entre os extremos. "
                f"Comparar um mês forte com um fraco sem esse contexto gera conclusão errada.")
    eventos_dados = analise.get("eventos")
    if eventos_dados is not None:
        df, medida = eventos_dados["tabela"], eventos_dados["medida"]
        if "evento_principal" in df and medida in df:
            por_evento = df.groupby(df["evento_principal"].map(rotulo_valor))[medida].sum()
            total = float(por_evento.sum())
            com_evento = por_evento.drop(labels=[x for x in por_evento.index
                                                 if "sem evento" in str(x).lower()],
                                         errors="ignore")
            if total > 0 and len(com_evento):
                topo = com_evento.idxmax()
                paragrafos.append(
                    f"Nos dias de evento do calendário, o destaque é {topo}, que concentra "
                    f"{fmt_pct(float(com_evento.max() / total))} de {med} do período. "
                    f"Evento explica pico; não explica tendência.")
    return _capitulo(
        "evolucao", f"Como {_legivel(t['medida']).lower()} evoluiu", paragrafos,
        "A direção e o ritmo recentes dizem se o plano deve ser de expansão, "
        "de defesa ou de correção de rota.",
        "O último período pode estar incompleto na base; se a queda for só nele, "
        "confirme a cobertura antes de tratar como tendência.")


def _cap_composicao(analise):
    ranks = [r for r in (analise.get("rankings") or []) if r["dimensao"] not in TRIVIAIS]
    if not ranks:
        return None
    r = ranks[0]
    tab = r["tabela"]
    med, dim = _legivel(r["medida"]).lower(), _legivel(r["dimensao"]).lower()
    lider = tab.iloc[0]
    # Com 3 itens ou menos, "os 3 primeiros" são o total por definição.
    if r.get("tem_negativo"):
        paragrafos = [
            f"Por {dim}, quem lidera é {lider.iloc[0]}, com "
            f"{fmt_valor(float(lider.iloc[1]), r['formato'])}. Há categorias "
            f"negativas entre as {len(tab)} categorias de {dim}, "
            f"então participação sobre o total líquido "
            f"({fmt_valor(r['total'], r['formato'])}) não se aplica — "
            f"leia os valores absolutos na tabela."]
        concentracao = ""
    else:
        concentracao = (f"São só {len(tab)} categorias de {dim} neste recorte"
                        if len(tab) <= 3 else
                        f"Os 3 primeiros somam {fmt_pct(r['top3_share'])}")
        paragrafos = [
            f"Por {dim}, quem lidera é {lider.iloc[0]}, com "
            f"{fmt_valor(float(lider.iloc[1]), r['formato'])} — "
            f"{fmt_pct(float(lider['Participação']))} de {med}. {concentracao} "
            f"de um total de {fmt_valor(r['total'], r['formato'])}, "
            f"distribuído entre {len(tab)} categorias de {dim}."]
    if r["medida"] in MEDIDAS_PESSOAS:
        paragrafos.append(
            "É o desenho atual do quadro: onde as pessoas estão diz onde a operação "
            "acontece — e onde uma saída em massa doeria mais.")
    elif len(tab) > 3 and (r["top3_share"] or 0) >= 0.7:
        paragrafos.append(
            "Isso é concentração alta: o resultado depende de poucas categorias. "
            "É força quando é escolha (foco no que funciona) e risco quando é "
            "dependência (se um deles tropeçar, o total sente na hora).")
    elif r["top3_share"] is not None and r["top3_share"] <= 0.4:
        paragrafos.append(
            "A distribuição é pulverizada: nenhuma categoria manda sozinha no resultado. "
            "O risco de dependência é baixo, mas também pode faltar um campeão "
            "para puxar o crescimento.")
    if len(tab) >= 4 and not r.get("tem_negativo"):
        cauda = tab.tail(max(1, len(tab) // 4))
        paragrafos.append(
            f"Na outra ponta, a menor categoria é {tab.iloc[-1].iloc[0]}, com apenas "
            f"{fmt_pct(float(tab.iloc[-1]['Participação']))} de participação; o quarto "
            f"final da lista soma {fmt_pct(float(cauda['Participação'].sum()))}. "
            f"Cauda longa consome atenção, recursos e operação — vale decidir categoria a categoria "
            f"o que merece investimento e o que deve sair.")
    segundo = next((x for x in ranks[1:] if x["dimensao"] != r["dimensao"]
                    and not x.get("tem_negativo")), None)
    if segundo is not None:
        tab2, lider2 = segundo["tabela"], segundo["tabela"].iloc[0]
        paragrafos.append(
            f"Olhando por {_legivel(segundo['dimensao']).lower() if len(_legivel(segundo['dimensao'])) > 2 else _legivel(segundo['dimensao'])}, o líder é "
            f"{lider2.iloc[0]} ({fmt_pct(float(lider2['Participação']))} de "
            f"{_legivel(segundo['medida']).lower()}). Cruzar as duas leituras mostra "
            f"onde o resultado realmente nasce.")
    return _capitulo(
        "composicao", f"De onde vem {_legivel(r['medida']).lower()}", paragrafos,
        "Saber quem pesa diz onde proteger, onde investir e onde cortar — "
        "e o tamanho do risco se o líder falhar."
        if r["medida"] not in MEDIDAS_PESSOAS else
        "A distribuição do quadro mostra onde a operação se apoia e onde "
        "contratar ou perder gente muda o desenho.")


def _cap_oportunidade(analise):
    ranks = [r for r in (analise.get("rankings") or []) if r["dimensao"] not in TRIVIAIS]
    com_op = [r for r in ranks if r.get("oportunidade")]
    if not com_op:
        return None
    r = com_op[0]
    op = r["oportunidade"]
    paragrafos = [
        f"{op['item']} chama atenção: valor médio alto "
        f"({fmt_valor(op['medio'], r['formato'])} por {_legivel(op['volume']).lower()}) "
        f"com só {fmt_pct(op['share'])} de participação em "
        f"{_legivel(r['medida']).lower()}. O valor por registro já é alto — o gargalo "
        f"parece ser volume/alcance.",
        f"Se a participação de {op['item']} dobrasse mantendo o valor médio, "
        f"o ganho seria da ordem de {fmt_valor(op['share'] * r['total'], r['formato'])} "
        f"no período (estimativa com premissa explícita: mesmo valor médio, "
        f"dobro do volume). É hipótese para testar com mais visibilidade ou "
        f"capacidade, não promessa."]
    return _capitulo(
        "oportunidade", "Onde está a oportunidade", paragrafos,
        "Item de valor alto e volume baixo é o candidato natural a teste de "
        "crescimento: o valor por registro já se sustenta, falta volume/alcance.",
        "Valor médio alto com volume baixo também pode ser nicho pequeno por "
        "natureza; o teste de 30–60 dias é o que separa oportunidade de ilusão.")


def _cap_cruzamentos(analise):
    cruzes = analise.get("cruzamentos") or []
    if not cruzes:
        return None
    cz = cruzes[0]
    melhor = cz["melhor"]
    combo = " + ".join(rotulo_valor(melhor[g]) for g in cz["grupos"])
    paragrafos = [
        (f"A combinação mais forte é {combo} "
         f"({fmt_valor(float(melhor[cz['medida']]), cz['formato'])} de "
         f"{_legivel(cz['medida']).lower()}); há combinações negativas, "
         f"então concentração não se aplica."
         if cz["share_melhor"] is None else
         f"A combinação mais forte é {combo}: {fmt_pct(cz['share_melhor'])} de "
         f"{_legivel(cz['medida']).lower()} "
         f"({fmt_valor(float(melhor[cz['medida']]), cz['formato'])}). "
         f"É onde oferta e público se encontram hoje.")]
    if len(cz["tabela"]) >= 3:
        tab = cz["tabela"]
        paragrafos.append(
            f"As 3 melhores combinações somam "
            f"{fmt_pct(float(tab['Participação'].head(3).sum())) if tab['Participação'].notna().any() else '—'} do total. "
            f"Replicar a combinação vencedora num recorte parecido, como teste "
            f"controlado, é o jeito seguro de saber se o efeito viaja ou se é "
            f"particular daquele recorte.")
    return _capitulo(
        "cruzamentos", "As combinações que mais pesam", paragrafos,
        "Cruzamento mostra o que ranking sozinho esconde: às vezes o campeão "
        "só é campeão num recorte específico dos dados.",
        "Combinação forte é associação, não causa: replicar sem testar pode "
        "não repetir o resultado.")


def _cap_distribuicao(analise):
    dist = analise.get("distribuicoes")
    if dist is None or not len(dist):
        return None
    linha = dist.iloc[0]
    for _, candidata in dist.iterrows():
        if candidata.get("_moeda"):
            linha = candidata
            break
    mediana, media = float(linha["Mediana (valor típico)"]), float(linha["Média"])
    paragrafos = [
        f"O valor típico de {str(linha['Medida']).lower()} é "
        f"{fmt_valor(mediana, 'moeda' if linha.get('_moeda') else 'decimal')} "
        f"(mediana), com a metade do meio entre "
        f"{fmt_valor(float(linha['Metade do meio começa em']), 'moeda' if linha.get('_moeda') else 'decimal')} "
        f"e {fmt_valor(float(linha['Metade do meio termina em']), 'moeda' if linha.get('_moeda') else 'decimal')}. "
        f"A média é {fmt_valor(media, 'moeda' if linha.get('_moeda') else 'decimal')}."]
    if mediana > 0 and media / mediana >= 1.3:
        paragrafos.append(
            "A média está bem acima da mediana: poucos valores muito altos "
            "puxam o resultado. Planejar pela média, aqui, é planejar pelo "
            "caso raro — a mediana descreve melhor o dia a dia.")
    atipicos = int(linha["Valores muito fora do padrão"])
    if atipicos:
        paragrafos.append(
            f"Há {_inteiro(atipicos)} valores muito fora do padrão em "
            f"{str(linha['Medida']).lower()}. Podem ser casos reais raros ou erro "
            f"de preenchimento; a lista está no relatório de erros para conferência "
            f"antes de qualquer correção.")
    return _capitulo(
        "distribuicao", "O valor típico e os extremos", paragrafos,
        "Mediana e faixa do meio dizem o que esperar num dia normal; a média "
        "sozinha esconde os extremos que distorcem a leitura.")


def _cap_fluxo(analise):
    fluxo_dados = analise.get("fluxo")
    if not fluxo_dados or not len(fluxo_dados["por_ano"]):
        return None
    por_ano = fluxo_dados["por_ano"]
    rot_e, rot_s = fluxo_dados["rotulo_entrada"], fluxo_dados["rotulo_saida"]
    ultimo = por_ano.iloc[-1]
    saldo_total = int(por_ano["Saldo"].sum())
    paragrafos = [
        f"Entre {int(por_ano['Ano'].iloc[0])} e {int(ultimo['Ano'])}, foram "
        f"{_inteiro(por_ano[rot_e].sum())} {rot_e.lower()} e "
        f"{_inteiro(por_ano[rot_s].sum())} {rot_s.lower()}, saldo de "
        f"{saldo_total:+d}. O quadro fechou {int(ultimo['Ano'])} com "
        f"{_inteiro(ultimo['Quadro no fim do ano'])} pessoas "
        f"({rot_e.lower()} {int(ultimo[rot_e])} × {rot_s.lower()} "
        f"{int(ultimo[rot_s])} no ano)."]
    rotatividade = por_ano.iloc[:, -1]
    paragrafos.append(
        f"A rotatividade de {int(ultimo['Ano'])} foi de "
        f"{fmt_pct(float(rotatividade.iloc[-1]))}; o ano mais intenso foi "
        f"{int(por_ano.loc[rotatividade.idxmax(), 'Ano'])}, com "
        f"{fmt_pct(float(rotatividade.max()))}. "
        + ("Saldo positivo com rotatividade alta significa reposição intensa, não "
           "necessariamente crescimento saudável: contrata-se muito para ficar no "
           "mesmo lugar." if float(rotatividade.iloc[-1]) >= 0.15 else
           "Nesse patamar, a rotatividade não é o gargalo principal; o que merece "
           "atenção é onde as saídas se concentram."))
    for nome_recorte, tabela in (fluxo_dados.get("recortes") or {}).items():
        if len(tabela):
            topo = tabela.iloc[0]
            paragrafos.append(
                f"Por {nome_recorte.lower()}, quem mais perdeu gente foi "
                f"{topo.iloc[0]}: {int(topo[rot_s])} {rot_s.lower()} contra "
                f"{int(topo[rot_e])} {rot_e.lower()} no período. É o primeiro "
                f"lugar para investigar causa antes de acelerar contratações.")
            break
    return _capitulo(
        "fluxo", f"{rot_e} × {rot_s}: o movimento de pessoas", paragrafos,
        "Quadro, saldo e rotatividade juntos dizem se a empresa está crescendo, "
        "repondo ou encolhendo — e onde a perda se concentra.",
        "Rotatividade sem tempo de casa e motivo de saída aponta onde olhar, "
        "não o motivo; entrevista de desligamento estruturada fecha essa lacuna.")


def _cap_qualidade(analise):
    score = analise["score"]
    fraco = min(score["componentes"], key=lambda c: c[2])
    paragrafos = [
        f"A nota de qualidade é {score['nota']:.0f} de 100. O componente mais "
        f"fraco é {fraco[0].lower()} ({fraco[2]:.0f}/100 — {fraco[1]}). "
        f"De {_inteiro(score['chegaram'])} linhas recebidas, "
        f"{_inteiro(score['aproveitadas'])} entraram na análise; "
        f"{_inteiro(score['quarentena'])} ficaram separadas para revisão e "
        f"{_inteiro(score['duplicadas'])} eram duplicadas."]
    if score["nota"] >= score["limiar_verde"]:
        paragrafos.append(
            "Com essa nota, os números deste relatório sustentam decisão. "
            "O trabalho de qualidade aqui é manter: corrigir os motivos "
            "restantes na fonte para a nota não cair na próxima carga.")
    else:
        paragrafos.append(
            "Se as linhas que ficaram de fora forem diferentes das que "
            "entraram — por exemplo, um grupo que preenche pior — os números "
            "ficam enviesados para o perfil que preenche melhor. Corrigir os "
            "principais motivos no relatório de erros e rodar de novo é o "
            "caminho mais curto para uma leitura confiável.")
    return _capitulo(
        "qualidade", "Dá para confiar nestes números?", paragrafos,
        "A nota resume cobertura, completude, duplicidade, regras e "
        "reconciliação; componente fraco é onde o próximo esforço rende mais.")


def _sintese(analise, capitulos):
    linhas = []
    descobertas = analise.get("descobertas") or []
    for d in descobertas[:3]:
        linhas.append(d["titulo"] + ".")
    score = analise["score"]
    linhas.append(f"Qualidade do dado em {score['nota']:.0f}/100, com "
                  f"{fmt_pct(score['cobertura'])} das linhas aproveitadas.")
    if len(linhas) < 5 and len(capitulos) > 1:
        linhas.append(f"O capítulo \"{capitulos[1]['titulo']}\" detalha o movimento "
                      f"principal; a aba Tomada de Decisão traduz tudo isso em caminho.")
    return linhas[:5]


def narrativa(contexto, analise):
    """Capítulos descritivos + síntese; tema sem dado é omitido e registrado."""
    omitir = {str(x).lower() for x in
              ((contexto["projeto"].get("analise") or {}).get("descritiva") or {})
              .get("omitir") or []}
    construtores = [_cap_evolucao, _cap_composicao, _cap_oportunidade,
                    _cap_cruzamentos, _cap_distribuicao, _cap_fluxo, _cap_qualidade]
    capitulos, omitidos = [_abertura(contexto, analise)], []
    for construir in construtores:
        capitulo = construir(analise)
        if capitulo is None:
            continue
        if capitulo["tema"] in omitir:
            omitidos.append(capitulo["titulo"])
            continue
        capitulos.append(capitulo)
    return {"capitulos": capitulos, "omitidos": omitidos,
            "sintese": _sintese(analise, capitulos)}


# ------------------------------------------------------------------ decisão

def _opcao(acao, porque, impacto_texto, impacto, esforco, risco, prazo,
           metrica, meta, revisao):
    return {"acao": acao, "porque": porque, "impacto_texto": impacto_texto,
            "impacto": impacto, "esforco": esforco, "risco": risco,
            "prazo": prazo, "metrica": metrica, "meta": meta, "revisao": revisao}


def _decisoes(contexto, analise, revisao_padrao):
    decisoes = []
    score = analise["score"]
    ranks = [r for r in (analise.get("rankings") or []) if r["dimensao"] not in TRIVIAIS]
    tends = analise.get("tendencias") or []
    fluxo_dados = analise.get("fluxo")

    if score["nota"] < score["limiar_verde"]:
        ganho = score["quarentena"] / score["chegaram"] if score["chegaram"] else 0
        decisoes.append({
            "qualidade": True,
            "titulo": "Corrigir a fonte antes de escalar decisão",
            "descoberta": f"Nota de qualidade {score['nota']:.0f}/100; "
                          f"{_inteiro(score['quarentena'])} linhas separadas para revisão.",
            "opcoes": [
                _opcao("Corrigir os 3 principais motivos do relatório de erros na origem",
                       "É a causa-raiz: sem isso, toda análise nova nasce com o mesmo buraco.",
                       f"Recuperar até {fmt_pct(ganho)} das linhas hoje fora da análise "
                       f"(premissa: motivos corrigíveis na fonte).",
                       5 if score["nota"] < score["limiar_ambar"] else 4, 2,
                       "Baixo — não muda regra de negócio, só preenchimento.",
                       "30 dias", "Nota de qualidade e cobertura",
                       f"Nota ≥ {score['limiar_verde']:.0f} e cobertura ≥ 98%",
                       f"{revisao_padrao} dias"),
                _opcao("Validar na entrada (regra no formulário/sistema de origem)",
                       "Impede o erro de nascer, em vez de corrigir depois.",
                       "Qualitativo: queda sustentada da quarentena nas próximas cargas.",
                       4, 3, "Médio — depende do dono do sistema de origem.",
                       "60 dias", "Linhas em quarentena por carga",
                       "Quarentena abaixo de 1% das linhas", f"{revisao_padrao} dias"),
                _opcao("Seguir decidindo com ressalva explícita",
                       "Quando a decisão não pode esperar a correção.",
                       "Qualitativo: velocidade agora, risco de viés assumido e registrado.",
                       2, 1, "Alto se o buraco for concentrado num recorte.",
                       "Imediato", "Decisões tomadas com ressalva registrada",
                       "100% das decisões com ressalva documentada", "30 dias"),
            ]})

    for r in [x for x in ranks if x["medida"] not in MEDIDAS_PESSOAS][:3]:
        tab = r["tabela"]
        lider = tab.iloc[0]
        med = _legivel(r["medida"]).lower()
        # Com 3 categorias ou menos, os "3 primeiros" são o total por
        # definição: concentração não é descoberta nem dependência.
        if (r["top3_share"] or 0) >= 0.6 and len(tab) > 3:
            decisoes.append({
                "titulo": f"Reduzir a dependência de poucos itens em {med}",
                "descoberta": f"{lider.iloc[0]} lidera com "
                              f"{fmt_pct(float(lider['Participação']))}; os 3 primeiros "
                              f"somam {fmt_pct(r['top3_share'])} de {med}.",
                "opcoes": [
                    _opcao(f"Proteger {lider.iloc[0]} (capacidade, qualidade e continuidade)",
                           "O líder sustenta o resultado; tropeço dele é tropeço do total.",
                           f"Qualitativo: defender {fmt_pct(float(lider['Participação']))} "
                           f"de {med} que já existe.",
                           4, 2, "Baixo.", "30 dias",
                           f"Participação e valor de {lider.iloc[0]}",
                           "Sem queda de participação por 2 períodos seguidos",
                           f"{revisao_padrao} dias"),
                    _opcao("Desenvolver o 4º–6º colocados até virarem alternativas reais",
                           "Diversifica sem apostar em item desconhecido.",
                           f"Estimativa: levar os 3 primeiros de {fmt_pct(r['top3_share'])} "
                           f"para abaixo de 60% exige crescer o restante em "
                           f"{fmt_valor(max(0.0, r['total'] * (r['top3_share'] / 0.6 - 1)), r['formato'])} "
                           f"(premissa: valor dos 3 primeiros constante; o "
                           f"crescimento vem do restante).",
                           4, 3, "Médio — investimento pode não converter.",
                           "90 dias", "Participação acumulada dos 3 primeiros",
                           "Abaixo de 60%", "90 dias"),
                    _opcao("Manter a concentração como estratégia de foco",
                           "Se a concentração é escolha deliberada, diversificar dilui o foco.",
                           "Qualitativo: foco e simplicidade operacional.",
                           2, 1, "Alto se o líder perder relevância.",
                           "Imediato", f"Valor e participação de {lider.iloc[0]}",
                           "Revisar se a participação cair 5 p.p.", f"{revisao_padrao} dias"),
                ]})
            break

    for r in ranks[:4]:
        if r.get("oportunidade"):
            op = r["oportunidade"]
            med = _legivel(r["medida"]).lower()
            decisoes.append({
                "titulo": f"Testar o crescimento de {op['item']}",
                "descoberta": f"Valor médio alto ({fmt_valor(op['medio'], r['formato'])}) "
                              f"com só {fmt_pct(op['share'])} de participação em {med}.",
                "opcoes": [
                    _opcao(f"Teste de visibilidade/capacidade para {op['item']} por 30–60 dias",
                           "Valor por registro já validado; falta volume/alcance.",
                           f"Estimativa: dobrar a participação rende "
                           f"{fmt_valor(op['share'] * r['total'], r['formato'])} no período "
                           f"(premissa: mesmo valor médio, dobro do volume).",
                           4, 2, "Baixo-médio — custo do teste é limitado e mensurável.",
                           "30–60 dias", f"Participação e volume de {op['item']}",
                           f"Participação de {fmt_pct(op['share'])} para "
                           f"{fmt_pct(op['share'] * 1.5)} ou mais", "60 dias"),
                    _opcao("Investir direto em escala sem teste",
                           "Ganha tempo se a hipótese estiver certa.",
                           "Mesma estimativa do teste, sem a proteção de validar antes.",
                           3, 4, "Alto — nicho pequeno por natureza não escala.",
                           "60 dias", f"Participação de {op['item']}",
                           "Dobrar a participação", "60 dias"),
                    _opcao("Não mexer: tratar como nicho lucrativo",
                           "Se o volume baixo for característica do item, forçar pode destruir valor.",
                           "Qualitativo: preserva valor e atenção.",
                           1, 1, "Baixo.", "Imediato",
                           f"Valor médio de {op['item']}", "Manter o valor médio atual",
                           f"{revisao_padrao} dias"),
                ]})
            break

    if tends:
        t = tends[0]
        serie = t["serie"].astype(float).dropna()
        if len(serie) >= 3 and float(serie.iloc[-2]):
            var = float(serie.iloc[-1] / serie.iloc[-2] - 1)
            med = _legivel(t["medida"]).lower()
            yoy = (_yoy_ano_mes(t["serie"].astype(float))
                   if t.get("dimensao") == "ano_mes" else None)
            if var <= -0.05 and (yoy is None or yoy < 0):
                perda = float(serie.iloc[-2] - serie.iloc[-1])
                decisoes.append({
                    "titulo": f"Diagnosticar a queda de {med} no último período",
                    "descoberta": f"{_legivel(t['medida'])} caiu {fmt_pct(abs(var))} em "
                                  f"{_periodo_legivel(serie.index[-1])} "
                                  f"({fmt_valor(float(serie.iloc[-1]), t['formato'])}). "
                                  "Antes de reagir, confirme se o período está "
                                  "completo na fonte: período incompleto parece "
                                  "queda sem ter caído.",
                    "opcoes": [
                        _opcao("Diagnosticar antes de agir: cobertura, calendário e mudanças recentes",
                               "Queda de um período é sintoma; agir sem causa é chute caro.",
                               f"Estimativa: recuperar metade da queda vale "
                               f"{fmt_valor(perda / 2, t['formato'])} por período "
                               f"(premissa: queda não é só período incompleto).",
                               5, 1, "Baixo.", "7–14 dias",
                               f"{_legivel(t['medida'])} do próximo período",
                               "Voltar ao patamar da média móvel de 3 períodos",
                               "30 dias"),
                        _opcao("Ação imediata no recorte que caiu, sem esperar diagnóstico completo",
                               "Se a causa for demanda, velocidade importa.",
                               "Qualitativo: pode recuperar volume, com custo a medir.",
                               3, 3, "Médio-alto — agir sem diagnóstico pode virar hábito caro.",
                               "30 dias", f"{_legivel(t['medida'])} e valor médio do recorte",
                               "Recuperar a queda sem perder valor médio", "30 dias"),
                        _opcao("Esperar mais um período para confirmar tendência",
                               "Um período pode ser ruído ou sazonalidade.",
                               "Qualitativo: evita reação desnecessária.",
                               2, 1, "Médio — se for tendência, perde-se um período.",
                               "30 dias", "Variação do próximo período",
                               "Decidir se cair de novo", "30 dias"),
                    ]})
            elif t.get("crescimento_total") is not None and t["crescimento_total"] >= 0.2:
                decisoes.append({
                    "titulo": f"Sustentar o crescimento de {med} sem quebrar a operação",
                    "descoberta": f"Trajetória de {fmt_pct(t['crescimento_total'], sinal=True)} "
                                  f"no período, patamar recente de "
                                  f"{fmt_valor(float(serie.tail(3).mean()), t['formato'])} "
                                  f"(média móvel).",
                    "opcoes": [
                        _opcao("Planejar capacidade pela média móvel, não pelo pico",
                               "Crescimento consistente pede capacidade/equipe no patamar, não no recorde.",
                               "Qualitativo: menos ruptura e menos excesso.",
                               4, 2, "Baixo.", "30 dias",
                               "Ruptura/atraso e nível de capacidade ou fila",
                               "Sem ruptura nos itens líderes", f"{revisao_padrao} dias"),
                        _opcao("Registrar o que mudou e repetir deliberadamente",
                               "Sem registro, o crescimento vira sorte não replicável.",
                               "Qualitativo: transforma acerto em processo.",
                               3, 1, "Baixo.", "30 dias",
                               "Ações registradas × resultado do período",
                               "Hipótese documentada e testada", "90 dias"),
                    ]})

    if fluxo_dados and len(fluxo_dados["por_ano"]):
        por_ano = fluxo_dados["por_ano"]
        rot_e, rot_s = fluxo_dados["rotulo_entrada"], fluxo_dados["rotulo_saida"]
        ultimo = por_ano.iloc[-1]
        rotatividade = float(por_ano.iloc[-1, -1])
        concentra_saida = False
        for tabela_recorte in (fluxo_dados.get("recortes") or {}).values():
            total_saidas = float(tabela_recorte[rot_s].sum())
            if total_saidas and float(tabela_recorte[rot_s].max()) / total_saidas >= 0.4:
                concentra_saida = True
        if rotatividade >= 0.15 or int(ultimo["Saldo"]) < 0 or concentra_saida:
            quadro = float(ultimo["Quadro no fim do ano"])
            decisoes.append({
                "titulo": "Atacar a rotatividade antes de acelerar contratações",
                "descoberta": f"Rotatividade de {fmt_pct(rotatividade)} em "
                              f"{int(ultimo['Ano'])} ({int(ultimo[rot_e])} {rot_e.lower()} × "
                              f"{int(ultimo[rot_s])} {rot_s.lower()}).",
                "opcoes": [
                    _opcao("Entrevistas de desligamento estruturadas + causa por departamento/tempo de casa",
                           "O dado mostra onde; só a causa diz o que corrigir.",
                           f"Estimativa: reduzir a rotatividade em 5 p.p. evita cerca de "
                           f"{_inteiro(0.05 * quadro)} saídas por ano num quadro de "
                           f"{_inteiro(quadro)} (premissa: quadro estável).",
                           5, 2, "Baixo.", "30 dias",
                           "Rotatividade anual e saídas no 1º ano",
                           f"Rotatividade abaixo de {fmt_pct(max(0.05, rotatividade - 0.05))}",
                           "90 dias"),
                    _opcao("Plano de retenção no recorte que mais perde gente",
                           "Concentrar esforço onde a perda se concentra.",
                           "Qualitativo: efeito rápido se a causa for local (gestão, escala, salário).",
                           4, 3, "Médio — retenção sem causa vira benefício genérico.",
                           "60 dias", f"{rot_s} do recorte crítico",
                           "Queda de 20% nas saídas do recorte", "90 dias"),
                    _opcao("Acelerar contratações para compensar as saídas",
                           "Mantém o quadro no curto prazo.",
                           "Qualitativo: quadro estável, custo de reposição crescente.",
                           2, 3, "Alto — enche um balde furado.",
                           "30 dias", "Saldo e custo por contratação",
                           "Saldo ≥ 0 sem aumentar custo por vaga", f"{revisao_padrao} dias"),
                ]})

    for cz in (analise.get("cruzamentos") or [])[:2]:
        if (cz["share_melhor"] or 0) >= 0.25:
            melhor = cz["melhor"]
            combo = " + ".join(rotulo_valor(melhor[g]) for g in cz["grupos"])
            decisoes.append({
                "titulo": f"Replicar a combinação vencedora ({combo}) com teste controlado",
                "descoberta": f"{combo} concentra {fmt_pct(cz['share_melhor'])} de "
                              f"{_legivel(cz['medida']).lower()}.",
                "opcoes": [
                    _opcao("Teste controlado num recorte parecido, com grupo de comparação",
                           "Separa efeito real de característica do recorte original.",
                           "Qualitativo até o teste medir; depois, quantificado pelo próprio teste.",
                           4, 2, "Baixo-médio.", "60 dias",
                           f"{_legivel(cz['medida'])} do recorte testado × comparação",
                           "Diferença positiva e repetível por 2 períodos", "60 dias"),
                    _opcao("Expandir direto para todos os recortes",
                           "Velocidade máxima se o efeito for geral.",
                           "Qualitativo: ganho potencial alto, sem prova.",
                           3, 4, "Alto — pode não viajar para outro público.",
                           "60 dias", f"{_legivel(cz['medida'])} total",
                           "Crescimento sem canibalizar o recorte original", "60 dias"),
                ]})
            break

    if not decisoes:
        # Descoberta sem decisão mapeada (ex.: confronto páreado) não pode
        # virar aba vazia contradizendo a visão executiva: nasce uma
        # decisão de validação a partir da descoberta principal.
        for d in (analise.get("descobertas") or [])[:2]:
            fato = str(d.get("fato") or d.get("titulo") or "")
            acao = str(d.get("acao") or d.get("solucao") or
                       "Validar a hipótese com a área e acompanhar o indicador no próximo período")
            decisoes.append({
                "titulo": str(d.get("titulo") or "Agir sobre a descoberta principal"),
                "descoberta": fato,
                "opcoes": [
                    _opcao(acao,
                           "É o caminho que a descoberta sustenta; hipótese não é causa provada.",
                           "Qualitativo até medir no próximo período, com a mesma base de comparação.",
                           4, 2, "Baixo-medio — validar antes de escalar.",
                           "30 dias", "Indicador da descoberta, no mesmo periodo e exposição",
                           "Movimento na direção esperada por 2 períodos seguidos",
                           f"{revisao_padrao} dias"),
                    _opcao("Acompanhar sem intervir por um período",
                           "Separa variação passageira de mudança estrutural.",
                           "Qualitativo: evita custo sobre ruído.",
                           2, 1, "Médio se o quadro piorar sem resposta.",
                           "30 dias", "Mesmo indicador, mesma exposição",
                           "Quadro estável ou melhor sem intervenção",
                           f"{revisao_padrao} dias"),
                ]})

    # ordena pela melhor opção recomendada (primeira) de cada decisão;
    # abaixo do âmbar, qualidade é o portão e vem primeiro de verdade
    abaixo_ambar = score["nota"] < score["limiar_ambar"]
    decisoes.sort(key=lambda d: (
        not (abaixo_ambar and d.get("qualidade")),
        -(d["opcoes"][0]["impacto"] * 2 - d["opcoes"][0]["esforco"])))
    for i, d in enumerate(decisoes[:4], start=1):
        d["codigo"] = f"D{i}"
        for j, op in enumerate(d["opcoes"]):
            op["codigo"] = f"{d['codigo']}{chr(65 + j)}"
            op["recomendada"] = j == 0
    return decisoes[:4]


def decisao(contexto, analise):
    """Recomendação principal, opções, plano 30/60/90 e salvaguardas."""
    cfg_decisao = (contexto["projeto"].get("analise") or {}).get("decisao") or {}
    revisao_padrao = int(cfg_decisao.get("revisao_dias") or 60)
    decisoes = _decisoes(contexto, analise, revisao_padrao)
    score = analise["score"]

    principal = None
    if decisoes:
        candidatas = [op for d in decisoes for op in d["opcoes"] if op["recomendada"]]
        if score["nota"] < score["limiar_ambar"]:
            dona_qualidade = next(
                (d for d in decisoes if d.get("qualidade")), decisoes[0])
            escolhida = dona_qualidade["opcoes"][0]  # qualidade primeiro: é o portão
        else:
            escolhida = max(candidatas, key=lambda op: op["impacto"] * 2 - op["esforco"])
        dona = next(d for d in decisoes if escolhida in d["opcoes"])
        principal = {**escolhida, "decisao": dona["titulo"],
                     "justificativa": f"Nasce da descoberta: {dona['descoberta']} "
                                      f"É a opção de melhor relação impacto × esforço "
                                      f"(impacto {escolhida['impacto']}/5, esforço "
                                      f"{escolhida['esforco']}/5) entre as recomendadas."}
        if cfg_decisao.get("recomendacao"):
            principal = {**principal, "acao": str(cfg_decisao["recomendacao"]),
                         "justificativa": "Recomendação definida pelo dono do projeto "
                                          "na configuração; as opções abaixo seguem como "
                                          "alternativas fundamentadas nos dados."}

    plano = {"30 dias": [], "60 dias": [], "90 dias": []}
    for d in decisoes:
        op = d["opcoes"][0]
        prazo = op["prazo"]
        chave = "30 dias" if prazo.startswith(("7", "14", "30", "Imediato")) else \
            "60 dias" if "60" in prazo else "90 dias"
        plano[chave].append(f"{op['codigo']} — {op['acao']} (medir: {op['metrica']}; "
                            f"meta: {op['meta']})")
    if not plano["90 dias"] and decisoes:
        plano["90 dias"].append("Revisar todas as metas com a nova execução do relatório "
                                "e decidir o que escala, o que para e o que muda de rota.")

    nao_fazer = [str(x) for x in cfg_decisao.get("nao_fazer") or []]
    nao_fazer += [
        "Não decidir investimento grande sobre um único período: confirme com a média móvel e o mesmo período do ano anterior.",
        "Não tratar hipótese como causa: toda recomendação aqui nasce de associação observada e pede validação com a área.",
        "Não perseguir todos os itens da cauda ao mesmo tempo: escolha, teste, meça e só então escale.",
    ]
    riscos = []
    for d in decisoes:
        riscos.append(f"Se nada for feito em \"{d['titulo'].lower()}\": o quadro descrito "
                      f"({d['descoberta']}) tende a se repetir ou piorar na próxima execução.")
    gatilhos = [
        f"Nota de qualidade cair abaixo de {score['limiar_ambar']:.0f}: pausar decisão grande e corrigir a fonte.",
        "A variação do último período se repetir por 2–3 períodos: tratar como tendência e revisar meta/plano.",
        "Participação do líder mudar 5 p.p. ou mais: revisar a estratégia de concentração.",
        "Meta de uma opção não atingida na data de revisão: trocar para a opção seguinte da mesma decisão, sem insistir no mesmo caminho.",
    ]
    return {"principal": principal, "decisoes": decisoes, "plano": plano,
            "nao_fazer": nao_fazer, "riscos_nao_agir": riscos, "gatilhos": gatilhos}
