"""Apresentação humanizada dos resultados de Machine Learning.

Este módulo NÃO treina modelo nem altera número algum: ele só traduz o
resultado já validado (``motor_lake.machine_learning``) para a leitura de
quem não é técnico — resultado atual (o que aconteceu) ao lado do
preditivo (o que o modelo espera), tabelas lado a lado e texto descritivo
curto por tarefa. Protocolo, registros (Excel/Markdown/JSONL) e métricas
continuam exatamente os mesmos; muda a forma de contar.
"""
from __future__ import annotations

import pandas as pd

MESES = ["jan", "fev", "mar", "abr", "mai", "jun",
         "jul", "ago", "set", "out", "nov", "dez"]


def fmt_valor(valor, moeda=False, casas=0):
    """Número em português, pronto para frase: R$ 1.564.940 ou 82."""
    if valor is None or (isinstance(valor, float) and not pd.notna(valor)) \
            or (isinstance(valor, float) and valor in (float("inf"), float("-inf"))):
        return "—"
    if moeda and casas == 0 and 0 < abs(float(valor)) < 1:
        casas = 2  # MAE de R$ 0,42 não vira "R$ 0"
    texto = f"{float(valor):,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    from motor_lake import config as _cfg
    return f"{_cfg.simbolo_atual()} {texto}" if moeda else texto


def fmt_periodo(data):
    data = pd.Timestamp(data)
    if pd.isna(data):
        return "—"
    return f"{MESES[data.month - 1]}/{data.year}"


def _maiuscula(texto):
    return texto[:1].upper() + texto[1:] if texto else texto


def float_ou_none(valor):
    """Mês sem movimento é buraco (pd.NA/NaN), não zero nem erro: vira
    None (gap no gráfico/tabela). float(pd.NA) derrubava o relatório
    completo e bloqueava a publicação inteira (C-04)."""
    if valor is None:
        return None
    try:
        if pd.isna(valor):
            return None
    except (TypeError, ValueError):
        pass
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    return numero if pd.notna(numero) else None


def ultimo_real(historico):
    """(data, valor, posição) do último período COM valor — o fim da
    série pode ser mês vazio; ancorar previsão/cartão nele quebrava."""
    for pos in range(len(historico) - 1, -1, -1):
        valor = float_ou_none(historico.iloc[pos])
        if valor is not None:
            return historico.index[pos], valor, pos
    return historico.index[-1], None, len(historico) - 1


def fmt_pct(valor, casas=1):
    if valor is None or (isinstance(valor, float)
                          and (pd.isna(valor) or valor in (float("inf"), float("-inf")))):
        return "—"
    return f"{100 * float(valor):.{casas}f}%".replace(".", ",")


def _erro_relativo(real, previsto):
    return abs(previsto - real) / abs(real) if real else float("inf")


def leitura_erro(real, previsto):
    """Como classificar um erro do backtest em linguagem comum."""
    if real == 0 and previsto == 0:
        return "✅ chegou perto"  # zero contra zero é acerto, não erro infinito
    rel = _erro_relativo(real, previsto)
    if rel <= 0.05:
        return "✅ chegou perto"
    if rel <= 0.15:
        return "🟡 razoável"
    return "🔴 ficou longe"


def tabela_atual_x_previsao(serie, ultimos=6):
    """Realizado e previsão LADO A LADO, na mesma tabela.

    Últimos períodos que já aconteceram + horizonte previsto. A coluna
    "Diferença" compara cada período com o anterior (no primeiro período
    previsto, com o último que aconteceu) — é a ponte visual entre o
    atual e o preditivo.
    """
    historico = serie["historico"].tail(ultimos)
    linhas = []
    anterior = None
    # diferença do primeiro exibido precisa do período anterior a ele
    completo = serie["historico"]
    if len(completo) > len(historico):
        anterior = float_ou_none(completo.iloc[-len(historico) - 1])
    for data, valor in historico.items():
        valor = float_ou_none(valor)  # mês vazio: linha sem número, não erro
        linhas.append({
            "Período": fmt_periodo(data), "Situação": "Aconteceu",
            "Aconteceu (real)": valor, "Previsão": None,
            "Faixa provável (de)": None, "Faixa provável (até)": None,
            "Diferença p/ período anterior":
                None if anterior is None or valor is None else valor - anterior,
        })
        if valor is not None:
            anterior = valor
    for p in serie["previsoes"]:
        linhas.append({
            "Período": fmt_periodo(p["data"]), "Situação": "Previsão",
            "Aconteceu (real)": None, "Previsão": float(p["previsao"]),
            "Faixa provável (de)": float(p["min80"]),
            "Faixa provável (até)": float(p["max80"]),
            "Diferença p/ período anterior":
                None if anterior is None else float(p["previsao"]) - anterior,
        })
        anterior = float(p["previsao"])
    return pd.DataFrame(linhas)


def tabela_backtest_lado_a_lado(backtest):
    """No teste com o passado: o que aconteceu x o que o modelo previu."""
    escolhido = backtest["resultados"][backtest["escolhido"]]
    chute = backtest["resultados"][backtest["melhor_baseline"]]
    linhas = []
    for data, real, previsto, previsto_chute in zip(
            escolhido["datas"], escolhido["reais"], escolhido["previstos"],
            chute["previstos"]):
        linhas.append({
            "Período testado": fmt_periodo(data),
            "Aconteceu (real)": float(real),
            "O modelo previu": float(previsto),
            "O chute simples previu": float(previsto_chute),
            "Diferença do modelo": float(previsto) - float(real),
            "Como foi": leitura_erro(float(real), float(previsto)),
        })
    return pd.DataFrame(linhas)


def _narrativa_serie(serie, moeda, rotulo, periodo="período"):
    bt = serie["backtest"]
    escolhido = bt["resultados"][bt["escolhido"]]
    chute = bt["resultados"][bt["melhor_baseline"]]
    historico = serie["historico"]
    ultimo_data, ultimo_valor, _pos = ultimo_real(historico)
    prox = serie["previsoes"][0]
    fim = serie["previsoes"][-1]
    melhora = (1 - escolhido["mae"] / chute["mae"]) if chute["mae"] else 0.0
    direcao = ("subir" if prox["previsao"] > ultimo_valor else
               "cair" if prox["previsao"] < ultimo_valor else "ficar estável")
    paragrafos = [
        f"O que foi previsto: {rotulo} dos próximos {serie['horizonte']} períodos. "
        f"O último resultado que já aconteceu foi {fmt_valor(ultimo_valor, moeda)} "
        f"em {fmt_periodo(ultimo_data)}. Para {fmt_periodo(prox['data'])}, a previsão "
        f"é {fmt_valor(prox['previsao'], moeda)} — ou seja, a expectativa é {direcao} "
        f"em relação ao último período real. No fim do horizonte "
        f"({fmt_periodo(fim['data'])}), a previsão é {fmt_valor(fim['previsao'], moeda)}.",
        f"Quanto ele acertou no teste com o passado: fingimos estar em "
        f"{bt['janelas']} momentos anteriores, previmos o período seguinte só com o "
        f"que era conhecido até ali e comparamos com o que realmente aconteceu. "
        f"Nesse ensaio, o modelo "
        f"{traducao_erro_medio(escolhido['mae'], chute['mae'], unidade_do_rotulo(rotulo, moeda, periodo), moeda)}; "
        f"{traducao_erro_percentual(escolhido['mape'], escolhido.get('fracao_zeros', 0), escolhido.get('smape'))}. Ele venceu em {bt['vitorias_janelas']} das "
        f"{bt['janelas']} janelas do teste. Foi por isso que ele foi escolhido entre "
        f"os {len(bt['resultados'])} candidatos testados.",
    ]
    if not bt["aprovado"]:
        paragrafos.append(
            "Atenção: nenhum modelo inteligente passou no critério de aprovação "
            "desse ensaio (errar pelo menos 5% menos que o chute simples e vencer "
            "na maioria das janelas da metade de aprovação — errar menos no total "
            "não basta). O que está publicado é a referência simples, rotulada "
            "como tal — use como ponto de partida, não como previsão confiável.")
    faixa = bt["faixa"]
    cobertura = ""
    if faixa.get("cobertura80") is not None:
        cobertura = " " + _maiuscula(traducao_cobertura(faixa["cobertura80"], 0.80)) + "."
    significa = (
        f"A faixa provável de {fmt_periodo(prox['data'])} vai de "
        f"{fmt_valor(prox['min80'], moeda)} a {fmt_valor(prox['max80'], moeda)}: "
        f"planeje pelo intervalo, não pelo número do meio.{cobertura} Se o real "
        "cair fora da faixa, algo mudou no comportamento dos dados e o modelo "
        "precisa ser revalidado antes de continuar sendo usado.")
    ressalva = (
        "A previsão supõe que o padrão do passado (tendência, sazonalidade e "
        "eventos declarados) continua. Mudança de preço, campanha nova, crise ou "
        "evento não declarado podem fazer o real fugir da faixa. Quando cada "
        "período fechar, compare o que aconteceu com o que foi previsto aqui: "
        "erro crescendo por vários períodos é o sinal de retreinar.")
    return {"titulo": f"Previsão de {rotulo}: o que aconteceu e o que vem a seguir",
            "paragrafos": paragrafos, "significa": significa, "ressalva": ressalva}


def _narrativa_classificacao(clf):
    m = clf["resultados"][clf["melhor_modelo"]]
    matriz = m["matriz"]
    total = sum(matriz.values()) or 1
    acerto = (matriz["vp"] + matriz["vn"]) / total
    paragrafos = [
        f"O que foi previsto: quais casos tendem a ser \"{clf['classe_positiva']}\" "
        f"em {clf['alvo']}. O modelo escolhido foi {clf['melhor_modelo']}, testado "
        f"fora da amostra ({clf['como_testou']}).",
        f"Quanto ele acertou no teste: acertou {fmt_pct(acerto, 0)} dos casos. "
        + _maiuscula(traducao_auc(m["auc"], clf["classe_positiva"],
                       "não " + str(clf["classe_positiva"]))) + ". "
        + _maiuscula(traducao_precisao_revocacao(m["precisao"], m["revocacao"],
                                      clf["classe_positiva"])) + "; "
        + _maiuscula(traducao_f1(m["f1"])) + ".",
    ]
    if not clf["aprovado"]:
        paragrafos.append(
            "Nenhum modelo superou o chute simples com margem: não use como "
            "classificador confiável até haver sinal melhor nos dados.")
    significa = (
        f"Use a probabilidade para priorizar: acima de "
        f"{fmt_pct(clf['limiar_sugerido'], 0)} (limiar pelo custo declarado de "
        "errar para cada lado), trate como caso provável e revise primeiro. "
        "Probabilidade não é certeza sobre uma pessoa ou um caso isolado.")
    ressalva = (
        "O modelo mostra associação, não causa. Se o perfil dos casos mudar, "
        "o acerto cai: acompanhe o prometido x real na calibração e retreine "
        "quando a diferença crescer.")
    return {"titulo": f"Quem tende a ser \"{clf['classe_positiva']}\" ({clf['alvo']})",
            "paragrafos": paragrafos, "significa": significa, "ressalva": ressalva}


def _narrativa_segmentacao(seg):
    resumo = seg["resumo"]
    maior = resumo.loc[resumo["participacao"].idxmax()]
    paragrafos = [
        f"Os clientes foram separados em {seg['grupos']} grupos pelo comportamento "
        f"de compra (há quanto tempo compraram, com que frequência e quanto "
        f"gastaram). O maior grupo concentra {fmt_pct(maior['participacao'], 0)} "
        f"do valor, com {int(maior['clientes'])} clientes.",
        "A separação foi testada: "
        + _maiuscula(traducao_silhueta(seg["silhueta"], seg["estabilidade_ari"])) + ".",
    ]
    return {"titulo": "Grupos de clientes: quem é quem",
            "paragrafos": paragrafos,
            "significa": "Trate cada grupo com uma ação própria (reter quem vale "
                         "muito e sumiu, desenvolver quem compra pouco) em vez de "
                         "uma campanha única para todo mundo.",
            "ressalva": "Grupo é fotografia do comportamento passado, não rótulo "
                        "permanente: cliente muda de grupo conforme compra."}


def _narrativa_anomalias(anom):
    paragrafos = [
        f"Foram avaliados {anom['avaliados']} períodos contra o padrão sazonal "
        f"esperado; {len(anom['itens'])} ficaram fora do esperado "
        f"(taxa de alerta de {fmt_pct(anom['taxa_alerta'])}). Eventos declarados "
        f"({anom['eventos_ignorados']}) não contam como anomalia: pico em Black "
        "Friday é evento conhecido, não erro.",
    ]
    if anom["itens"]:
        pior = max(anom["itens"], key=lambda i: abs(i["z"]))
        paragrafos.append(
            f"O desvio mais forte foi em {fmt_periodo(pior['data'])}: aconteceu "
            f"{fmt_valor(pior['valor'])} contra {fmt_valor(pior['esperado'])} "
            "esperados pelo padrão da época.")
    return {"titulo": "Períodos fora do esperado",
            "paragrafos": paragrafos,
            "significa": "Anomalia é convite para investigar (erro de dado, ação "
                         "pontual ou mudança real), não conclusão automática.",
            "ressalva": "Com poucos períodos de histórico, o padrão esperado é "
                        "frágil e o alerta pode ser falso alarme."}


def _narrativa_texto(texto):
    sent = texto.get("sentimento") or {}
    total = sum(sent.values()) or 1
    leitura = ", ".join(f"{k} {fmt_pct(v / total, 0)}" for k, v in sent.items())
    vazios = texto.get("n_vazios_excluidos") or 0
    paragrafos = [
        f"Foram lidos {texto['n']} textos com conteúdo"
        + (f" ({vazios} comentários vazios ficaram fora da base, não "
           "contam como neutros)" if vazios else "")
        + f" e classificados por um dicionário de palavras declarado e "
        f"auditável (sem caixa-preta): {leitura}.",
    ]
    if texto.get("acuracia_rotulada") is not None:
        paragrafos.append(
            "Numa amostra com resposta conhecida, a classificação "
            + _maiuscula(traducao_acuracia_texto(texto["acuracia_rotulada"],
                                      texto["n_rotulados"])) + ".")
    else:
        paragrafos.append(
            "Sem amostra rotulada declarada, a acurácia não foi medida: trate os "
            "percentuais como leitura inicial, não como verdade.")
    return {"titulo": "O que os textos dizem (temas e sentimento)",
            "paragrafos": paragrafos,
            "significa": "Use os temas mais citados para priorizar correção; o "
                         "sentimento sozinho não diz o motivo.",
            "ressalva": "Ironia e contexto escapam de dicionário de palavras; "
                        "amostra rotulada maior deixa a medida mais confiável."}


def _narrativa_monitoramento(mon):
    return {"titulo": "A previsão continua acertando?",
            "paragrafos": [
                f"Comparando o que foi previsto com o que realmente aconteceu: "
                f"erro médio de {fmt_valor(mon['mae'], casas=2)} por período. "
                f"{mon['leitura']}"
                + (" " + traducao_drift(mon.get("psi"), mon.get("retreinar")) + "."
                   if mon.get("psi") is not None else "")],
            "significa": "Modelo bom no passado pode degradar: este é o termômetro "
                         "para decidir retreinar.",
            "ressalva": "Poucos períodos realizados ainda não provam degradação "
                        "nem saúde do modelo."}


def narrativa_ml(resultado, moeda=False, rotulo_valor="o valor", periodo="período"):
    """Capítulos descritivos do ML, um por tarefa executada (só apresentação)."""
    if not isinstance(resultado, dict):
        return []
    capitulos = []
    if resultado.get("serie"):
        capitulos.append(_narrativa_serie(resultado["serie"], moeda, rotulo_valor, periodo))
    if resultado.get("classificacao"):
        capitulos.append(_narrativa_classificacao(resultado["classificacao"]))
    if resultado.get("segmentacao"):
        capitulos.append(_narrativa_segmentacao(resultado["segmentacao"]))
    if resultado.get("anomalias"):
        capitulos.append(_narrativa_anomalias(resultado["anomalias"]))
    if resultado.get("texto"):
        capitulos.append(_narrativa_texto(resultado["texto"]))
    if resultado.get("monitoramento"):
        capitulos.append(_narrativa_monitoramento(resultado["monitoramento"]))
    return capitulos


def leitura_grafico_serie(serie, moeda=False):
    """Uma frase: o que o gráfico atual x preditivo está dizendo."""
    historico = serie["historico"]
    ultimo_data, ultimo_valor, _pos = ultimo_real(historico)
    prox = serie["previsoes"][0]
    fim = serie["previsoes"][-1]
    variacao = (prox["previsao"] / ultimo_valor - 1) if ultimo_valor else 0.0
    return (
        f"À esquerda da marca, o que já aconteceu (último período real: "
        f"{fmt_periodo(ultimo_data)}, {fmt_valor(ultimo_valor, moeda)}). À direita, "
        f"a previsão tracejada com a faixa provável sombreada: "
        f"{fmt_periodo(prox['data'])} em {fmt_valor(prox['previsao'], moeda)} "
        f"({fmt_pct(variacao)} vs. o último real), chegando a "
        f"{fmt_valor(fim['previsao'], moeda)} em {fmt_periodo(fim['data'])}.")


# Traduções de primeira tela: termo técnico só entre parênteses, no detalhe.
TAREFAS_LEIGAS = {
    "previsao_serie_temporal": "Previsão do próximo período",
    "classificacao": "Classificação (quem tende a…)",
    "segmentacao_rfm": "Grupos de clientes",
    "deteccao_anomalias": "Períodos fora do esperado",
    "texto_nps": "Textos e sentimento",
    "monitoramento": "Acompanhamento previsto × real",
}


# ------------------------------------------------- tradução de cada métrica
# Padrão obrigatório: número técnico nunca sozinho. Cada função devolve a
# frase humana com referência de comparação (chute / bom / ruim), para
# ficar ao lado do número, no mesmo lugar — não só no glossário.

def unidade_do_rotulo(rotulo, moeda=False, periodo="período"):
    """Unidade falada do erro: 'pessoas por mês', 'reais por mês'..."""
    if moeda:
        return f"reais por {periodo}"
    texto = str(rotulo or "").lower()
    if any(p in texto for p in ("admitid", "demitid", "pessoa", "colaborador",
                                "funcionario", "funcionário", "cliente")):
        return f"pessoas por {periodo}"
    return f"unidades por {periodo}"


def _quase(valor):
    """3,24 -> 'cerca de 3'; 6,67 -> 'quase 7' (fala de gente).

    Valor menor que 1 não vira "cerca de 0": erro de 0,11 (câmbio) ou
    0,24 p.p. (IPCA) precisa manter a casa decimal para nao apagar a
    unidade na tradução leiga.
    """
    if abs(valor) < 1:
        return fmt_valor(valor, casas=2)
    inteiro = round(valor)
    if abs(valor - inteiro) <= 0.15:
        return f"cerca de {inteiro}"
    if valor < inteiro:
        return f"quase {inteiro}"
    return f"pouco mais de {inteiro}"


def traducao_erro_medio(mae, mae_chute=None, unidade="unidades por período",
                        moeda=False):
    """MAE em frase humana, comparado ao chute simples."""
    if moeda:
        frase = f"errou em média {fmt_valor(mae, moeda=True)} por período"
        if mae_chute:
            frase += (f"; a conta simples errava {fmt_valor(mae_chute, moeda=True)}")
    else:
        frase = f"errou em média {_quase(mae)} {unidade} (erro médio {fmt_valor(mae, casas=2)})"
        if mae_chute:
            frase += (f"; a conta simples errava {_quase(mae_chute)} "
                      f"({fmt_valor(mae_chute, casas=2)})")
    if mae_chute:
        razao = mae / mae_chute if mae_chute else 1
        if razao < 0.5:
            frase += " — o modelo erra menos da metade do chute"
        elif razao < 0.95:
            frase += f" — o modelo erra {fmt_pct(1 - razao, 0)} menos que o chute"
        elif razao <= 1.05:
            frase += " — praticamente empatado com o chute, não vale a complexidade"
        else:
            frase += " — pior que o chute simples, não publicar"
    return frase


def traducao_erro_percentual(mape, fracao_zeros=0.0, smape=None):
    """MAPE/sMAPE: erro típico em % do valor, com referência.

    Com realizado zero, MAPE esconde erro: traduz pelo sMAPE e declara.
    """
    if fracao_zeros and smape is not None:
        return (f"o erro típico é {fmt_pct(smape)} pela régua que não "
                f"esconde zero (sMAPE; {fmt_pct(fracao_zeros, 0)} dos "
                "períodos reais foram zero, onde o percentual comum "
                "não enxerga o erro)")
    if mape is None:
        return ""
    if mape <= 0.05:
        leitura = "erro pequeno para planejamento"
    elif mape <= 0.15:
        leitura = "erro moderado: planeje com margem"
    elif mape <= 0.30:
        leitura = "erro grande: use só como ordem de grandeza"
    else:
        leitura = "erro muito grande: não dimensione compromisso sobre isso"
    return (f"o erro típico é {fmt_pct(mape)} do valor "
            f"(erro percentual médio) — {leitura}")


def traducao_rmse(rmse, mae, moeda=False):
    """RMSE: o que ele revela além do erro médio."""
    if not mae:
        return ""
    razao = rmse / mae
    if razao <= 1.3:
        leitura = "os erros são parecidos entre si, sem susto isolado"
    elif razao <= 2:
        leitura = "há alguns meses de erro bem maior que a média"
    else:
        leitura = "há erros raros e muito grandes puxando o resultado"
    return (f"penalizando os erros grandes, o erro sobe para "
            f"{fmt_valor(rmse, moeda=moeda)} (RMSE) — {leitura}")


def traducao_auc(auc, classe_positiva="o caso", classe_negativa="o não-caso"):
    """AUC como acerto em pares: a tradução que não deixa ninguém perdido."""
    if auc is None or auc != auc:
        return "não deu para medir a separação (uma classe só no teste)"
    em_cem = int(round(auc, 3) * 100 + 0.5)  # 0,735 -> cerca de 74
    if auc < 0.4:
        leitura = "sinal invertido: o modelo aponta o lado errado de forma consistente"
    elif auc < 0.6:
        leitura = "quase chute: separa mal"
    elif auc < 0.7:
        leitura = "separa um pouco melhor que o chute"
    elif auc < 0.8:
        leitura = "separação razoável para priorizar"
    elif auc < 0.9:
        leitura = "separação boa"
    else:
        leitura = "separação excelente — confira se não há vazamento de dado"
    return (f"pegando um caso de \"{classe_positiva}\" e um de "
            f"\"{classe_negativa}\" ao acaso, o modelo aponta quem tinha mais "
            f"risco em cerca de {em_cem} de cada 100 vezes (AUC "
            f"{fmt_valor(auc, casas=3)}); chutar acertaria 50 — {leitura}")


def traducao_precisao_revocacao(precisao, revocacao, classe_positiva="o caso"):
    return (f"quando o modelo aponta \"{classe_positiva}\", acerta "
            f"{fmt_pct(precisao, 0)} das vezes (precisão); e de cada 100 casos "
            f"reais de \"{classe_positiva}\", ele encontra "
            f"{fmt_pct(revocacao, 0)} (revocação). Apertar o limiar sobe a "
            "precisão e derruba a revocação, e vice-versa")


def traducao_f1(f1):
    if f1 < 0.4:
        leitura = "equilíbrio fraco"
    elif f1 < 0.6:
        leitura = "equilíbrio mediano"
    elif f1 < 0.8:
        leitura = "equilíbrio bom"
    else:
        leitura = "equilíbrio excelente"
    return (f"o equilíbrio entre acertar quando aponta e encontrar os casos "
            f"reais (F1) é {fmt_valor(f1, casas=2)} de 1,00 — {leitura}; "
            "compare com o F1 da conta simples na tabela: se a classe "
            "positiva é a maioria, até chutar sempre ela pontua alto")


def traducao_calibracao(calibracao):
    """Prometido x aconteceu, resumido em frase."""
    if not calibracao:
        return ""
    pares = [(abs(c["real"] - c["prometido"]), c["n"])
             for c in calibracao if c.get("n")]
    if not pares:
        return ""
    medio = sum(d * n for d, n in pares) / sum(n for _, n in pares)
    if medio <= 0.05:
        leitura = "promessa bem calibrada: dá para confiar no percentual"
    elif medio <= 0.12:
        leitura = "calibração aceitável, com folga ao planejar"
    else:
        leitura = "promessa desalinhada do real: use a ordem (quem é mais "
        "arriscado), não o percentual ao pé da letra"
    return (f"na média das faixas, o prometido ficou a {fmt_pct(medio, 0)} do "
            f"que aconteceu de verdade — {leitura}")


def traducao_cobertura(cobertura, prometido=0.80):
    if cobertura is None:
        return ""
    diferenca = cobertura - prometido
    if abs(diferenca) <= 0.1:
        leitura = "faixa honesta, perto do prometido"
    elif diferenca > 0:
        leitura = "faixa conservadora (larga): o real cai dentro mais que o prometido"
    else:
        leitura = "faixa otimista (estreita): o real escapa mais que o prometido, alargue a margem"
    return (f"a faixa que promete conter {fmt_pct(prometido, 0)} dos casos "
            f"conteve {fmt_pct(cobertura, 0)} no teste com o passado — {leitura}")


def traducao_silhueta(silhueta, estabilidade=None):
    if silhueta < 0.25:
        leitura = "grupos pouco separados: fronteira borrada entre eles"
    elif silhueta < 0.5:
        leitura = "grupos razoavelmente separados"
    elif silhueta < 0.7:
        leitura = "grupos bem separados"
    else:
        leitura = "grupos muito bem separados"
    frase = (f"a separação entre os grupos (silhueta) é "
             f"{fmt_valor(silhueta, casas=2)} de -1 a 1 — {leitura} "
             "(perto de 0 = grupos misturados; perto de 1 = grupos nítidos)")
    if estabilidade is not None:
        frase += (f"; refeita a conta em amostras diferentes, a "
                  f"concordância dos grupos além do acaso (ARI) é "
                  f"{fmt_valor(estabilidade, casas=2)} de 1,00 "
                  "(1 = mesmos grupos sempre; 0 = só o acaso)")
    return frase


def traducao_drift(psi, degradou=None):
    if psi is None:
        return ""
    if psi < 0.1:
        leitura = "o perfil dos dados quase não mudou"
    elif psi < 0.25:
        leitura = "o perfil mudou um pouco: acompanhar de perto"
    else:
        leitura = "o perfil mudou muito: o passado já não representa o presente"
    frase = (f"a mudança de perfil dos dados (drift, PSI "
             f"{fmt_valor(psi, casas=3)}) indica que {leitura} "
             "(abaixo de 0,10 é estável; acima de 0,25 pede retreino)")
    if degradou:
        frase += "; somado ao erro acima do esperado, é hora de retreinar"
    return frase


def traducao_acuracia_texto(acuracia, n=None):
    if acuracia is None:
        return ("sem amostra com resposta conhecida, a acurácia não foi medida: "
                "não confie no percentual sem essa prova")
    base = f" em {n} textos com resposta conhecida" if n else ""
    return (f"acertou {fmt_pct(acuracia, 0)} das classificações{base} — "
            "ou seja, erra cerca de "
            f"{round(100 * (1 - acuracia))} em cada 100 textos")
