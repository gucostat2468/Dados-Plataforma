"""Relatórios de erros e de governança — um só desenho, as duas esteiras.

Humanizados para leigos: a primeira tela responde em linguagem comum
("o que é isto?", "quantas linhas tinham problema?", "o que eu faço agora?"),
com títulos-pergunta e cada erro como frase humana antes do detalhe técnico.
O detalhe completo (regra, valor, origem, linha, hash) fica nas abas
seguintes — nada é escondido, só não é a porta de entrada.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from motor_lake.design import nome_exibicao
from motor_lake.excel_saida import _legivel
from motor_lake.relatorio_completo import Livro

SEVERIDADE_LEIGA = {
    "bloqueia": "● Precisa corrigir — a linha ficou fora da análise",
    "alerta": "● Vale conferir — a linha continua na análise",
}
COR_SEVERIDADE = {"bloqueia": "#FCE4E4", "alerta": "#FFF2CC"}

GLOSSARIO = [
    ("Linhagem", "De onde cada número veio: o caminho do dado, da fonte até o relatório."),
    ("Regra declarada", "Uma exigência que uma pessoa escreveu na configuração. Só ela vale."),
    ("Hipótese / regra sugerida",
     "Algo que o computador percebeu nos dados e está propondo. Não vale até alguém confirmar."),
    ("Quarentena / separadas para revisão",
     "Linhas com problema, guardadas com o motivo. Ficam fora dos cálculos até corrigir."),
    ("Chave", "O código que identifica cada linha. Não pode repetir."),
    ("Órfã", "Uma linha que aponta para um cadastro que não existe."),
    ("Hash", "Uma 'impressão digital' do arquivo/dado: se mudar um caractere, o código muda."),
    ("Mascaramento", "Esconder parte do dado pessoal (ex.: M*** S***) para proteger a pessoa."),
    ("Score / nota de qualidade", "Nota de 0 a 100 do quanto dá para confiar nos números."),
    ("Bronze / Silver / Gold",
     "O que chegou (intocado), o limpo e o pronto para análise."),
]


def frase_humana(v: dict) -> str:
    """O erro como frase de gente, antes de qualquer detalhe técnico."""
    coluna = _legivel(str(v.get("coluna") or "")).lower()
    tabela = _legivel(str(v.get("tabela") or "")).lower()
    tipo = v.get("tipo_regra")
    fora = v.get("severidade") == "bloqueia"
    destino = "então ela ficou fora da análise" if fora else \
        "mas ela continuou na análise — vale conferir"
    frases = {
        "obrigatoriedade": f"Esta linha de {tabela} está sem {coluna}, {destino}.",
        "unicidade": f"Esta linha de {tabela} repete um código que já existia, {destino}.",
        "dominio": f"O {coluna} desta linha não é um dos valores combinados, {destino}.",
        "faixa": f"O {coluna} desta linha está fora do tamanho combinado, {destino}.",
        "formato": f"O {coluna} desta linha veio escrito num formato diferente do combinado, {destino}.",
        "referencial": f"Esta linha de {tabela} aponta para um cadastro que não existe, {destino}.",
        "comparacao": f"Dois campos desta linha não combinam entre si ({coluna}), {destino}.",
        "formula": f"A conta desta linha não fecha ({coluna}), {destino}.",
        "frescor": "Os dados pararam de chegar: o registro mais novo já está velho.",
        "volume": f"Chegaram linhas de {tabela} em quantidade diferente da combinada.",
        "condicional": f"Nesta situação, o campo {coluna} precisava estar preenchido, {destino}.",
    }
    return frases.get(tipo, v.get("mensagem") or "Esta linha tem um problema.")


def _n(valor) -> str:
    try:
        return f"{int(valor):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(valor)


def _resumo_narrativo_erros(q: dict, contagens) -> str:
    violacoes = q.get("violacoes") or []
    recebidas = (contagens or {}).get("linhas_recebidas") or \
        q.get("registro", {}).get("linhas_recebidas")
    rejeitadas = q.get("resumo", {}).get("linhas_rejeitadas", 0)
    if not violacoes:
        base = f"De {_n(recebidas)} linhas recebidas, nenhuma tinha problema. " \
            if recebidas else "Nenhuma linha tinha problema nesta execução. "
        return base + "Tudo o que chegou entrou na análise."
    principal = ""
    if violacoes:
        serie = pd.Series([frase_humana(v).split(",")[0] for v in violacoes])
        principal = f" O problema mais comum foi: {serie.value_counts().index[0].lower()} " \
            f"({_n(serie.value_counts().iloc[0])} vez(es))."
    base = f"De {_n(recebidas)} linhas recebidas, " if recebidas else "Nesta execução, "
    return (f"{base}{_n(len(violacoes))} problema(s) foram encontrados e "
            f"{_n(rejeitadas)} linha(s) ficaram fora da análise até serem corrigidas."
            + principal +
            " Abaixo está o que fazer; o detalhe linha a linha está nas abas seguintes.")


def _tabela_ou_aviso(lv, ws, linha, df, aviso, tipos=None, destaques=None):
    if df is not None and len(df):
        return lv.tabela(ws, linha, df, tipos or {}, destaques=destaques)
    ws.merge_range(linha, 0, linha, 7, aviso, lv.nota)
    ws.set_row(linha, 30)
    return linha + 2


def _detalhe_df(violacoes) -> pd.DataFrame:
    return pd.DataFrame([{
        "O que aconteceu (em linguagem simples)": frase_humana(v),
        "Gravidade": SEVERIDADE_LEIGA.get(v["severidade"], v["severidade"]),
        "Tabela": v["tabela"], "De onde veio (origem)": v["origem"],
        "Linha na origem": v["linha"], "Código da linha (chave)": v["chave"],
        "Campo": v["coluna"], "Valor que chegou": v["valor"],
        "O que era esperado": v["esperado"], "Regra (nome técnico)": v["regra_id"],
        "Tipo de regra": v["tipo_regra"], "Detalhe": v.get("detalhe", ""),
        "O que fazer": v["acao"],
    } for v in violacoes])


def escrever_relatorio_erros_unificado(qualidade: dict, caminho, *,
                                       duplicadas=None, de_paras=None,
                                       atipicos=None, contagens=None,
                                       projeto=None) -> Path:
    """Relatório de erros completo (mesmo arquivo nas duas esteiras)."""
    q = qualidade
    nome = q.get("nome", "")
    violacoes = q.get("violacoes") or []
    detalhe = _detalhe_df(violacoes)
    lv = Livro(caminho)
    titulo = nome_exibicao(projeto or {}, nome)
    ws = lv.aba("1. Resumo", f"O QUE PRECISA SER CORRIGIDO? — {titulo}",
                "Este relatório mostra, linha a linha, o que veio errado da fonte, "
                "por que ficou fora da análise e o que fazer para corrigir. "
                "Quem gerou os dados corrige na origem e a gente roda de novo.",
                10, [24, 16, 24, 16, 24, 16, 24, 16, 18, 18])
    ws.merge_range(3, 0, 4, 9, _resumo_narrativo_erros(q, contagens),
                   lv.fmt("texto", bold=True, font_size=12, bg_color="#EDF2FA",
                          font_color="#1F3864", indent=1, valign="vcenter"))
    ws.set_row(3, 30)
    ws.set_row(4, 30)
    recebidas = (contagens or {}).get("linhas_recebidas") or \
        q.get("registro", {}).get("linhas_recebidas", 0)
    aproveitadas = (contagens or {}).get("linhas_aproveitadas") or \
        q.get("registro", {}).get("linhas_aproveitadas", 0)
    cobertura = (100 * aproveitadas / recebidas) if recebidas else 100.0
    cartoes = [
        ("Linhas que chegaram", recebidas),
        ("Problemas encontrados", len(violacoes)),
        ("Linhas fora da análise", q.get("resumo", {}).get("linhas_rejeitadas", 0)),
        ("Para só conferir (alerta)", q.get("resumo", {}).get("alerta", 0)),
        ("Cobertura da análise (%)", round(cobertura, 1)),
    ]
    for i, (rotulo, valor) in enumerate(cartoes):
        col = i * 2
        ws.merge_range(6, col, 6, col + 1, rotulo,
                       lv.fmt("texto", bold=True, bg_color="#D9E2F3",
                              font_color="#1F3864", align="center"))
        fmt = lv.fmt("decimal" if isinstance(valor, float) else "inteiro",
                     bold=True, font_size=20, align="center", border=0,
                     bg_color="#F7F9FC",
                     font_color="#C00000" if i in (1, 2) and valor else "#4A7029")
        ws.merge_range(7, col, 7, col + 1, "", fmt)
        ws.write_number(7, col, float(valor or 0), fmt)
    linha = 9
    lv.faixa(ws, linha, "ONDE ESTÃO OS PROBLEMAS? (AGRUPADO)", 10)
    linha += 1
    if len(detalhe):
        agrupado = (detalhe.groupby(["Tabela", "Campo", "Tipo de regra", "Gravidade"],
                                    dropna=False).size().reset_index(name="Quantas vezes")
                    .sort_values("Quantas vezes", ascending=False))
        linha = lv.tabela(ws, linha, agrupado, {"Quantas vezes": "inteiro"})
    else:
        linha = _tabela_ou_aviso(lv, ws, linha, None,
                                 "Nenhum problema: nada para agrupar. 🎉")
    lv.faixa(ws, linha, "O QUE EU FAÇO AGORA?", 10)
    passos = [
        "1. Abra a aba '2. Erros por linha' e leia a primeira coluna: ela explica cada problema em linguagem simples.",
        "2. Corrija na fonte (planilha/sistema de origem) — ou envie o arquivo de devolução para quem gerou os dados.",
        "3. Rode a esteira de novo: a linha corrigida entra na análise e a nota de qualidade sobe.",
        "Se o valor está certo e a regra é que está errada, ajuste a regra na configuração — nunca corrija só no relatório.",
    ]
    for i, passo in enumerate(passos, start=linha + 1):
        ws.merge_range(i, 0, i, 9, passo, lv.nota)
        ws.set_row(i, 28)
    linha = linha + len(passos) + 2
    lv.faixa(ws, linha, "PALAVRAS QUE APARECEM NESTE RELATÓRIO", 10)
    linha = lv.tabela(ws, linha + 1, pd.DataFrame(
        GLOSSARIO, columns=["Palavra", "O que significa, sem jargão"]))
    # larguras finais da primeira tela (agrupamento + glossário dividem colunas)
    for j, largura in enumerate([26, 46, 18, 44, 16, 16, 16, 16, 16, 16]):
        ws.set_column(j, j, largura)

    destaques = {(i, "Gravidade"): {"bg_color": COR_SEVERIDADE.get(
        v["severidade"], "#FFFFFF")} for i, v in enumerate(violacoes)}
    orfas = _detalhe_df([v for v in violacoes if v["tipo_regra"] == "referencial"])
    padrao = _detalhe_df([v for v in violacoes if v["tipo_regra"] in
                          {"formato", "dominio", "faixa", "comparacao", "formula"}])
    abas = [
        ("2. Erros por linha", "CADA PROBLEMA, LINHA A LINHA",
         "A primeira coluna explica em linguagem simples; as demais são o detalhe "
         "técnico para quem vai corrigir (origem, linha, campo, valor e regra).",
         detalhe, "Nenhum erro nesta execução."),
        ("3. Agrupamentos", "OS PROBLEMAS AGRUPADOS",
         "Por regra, por campo e por origem: é aqui que se vê se o problema é "
         "pontual ou do processo inteiro.",
         _agrupamentos(violacoes), "Nada para agrupar."),
        ("4. Duplicadas", "LINHAS REPETIDAS",
         "A mesma linha chegou mais de uma vez; uma cópia foi mantida e as "
         "outras estão aqui, contadas e rastreáveis.",
         duplicadas, "Nenhuma linha duplicada."),
        ("5. Órfãs", "LINHAS APONTANDO PARA CADASTRO QUE NÃO EXISTE",
         "Exemplo: um registro apontando para um cadastro que não existe.",
         orfas, "Nenhuma linha órfã."),
        ("6. Fora do padrão", "VALORES FORA DO COMBINADO",
         "Formato, lista de valores, faixa, comparação e conta que não fecha — "
         "inclui datas e valores impossíveis para a regra declarada.",
         padrao, "Nada fora do padrão declarado."),
        ("7. Grafias", "GRAFIAS PADRONIZADAS",
         "Variações de escrita ('SP', 'sp', 'Sp ') unificadas automaticamente. "
         "Não é erro: é só o registro do que foi arrumado.",
         de_paras, "Nenhuma grafia precisou ser padronizada."),
        ("8. Alertas", "VALORES MUITO DIFERENTES DO RESTO (SÓ CONFERIR)",
         "Sinalização estatística, não regra: um valor distante pode ser um "
         "caso real (um valor grande de verdade) e continua na análise.",
         atipicos, "Nenhum valor atípico sinalizado."),
        ("9. Devolução", "PARA DEVOLVER A QUEM GEROU OS DADOS",
         "Resumo do que precisa ser corrigido na origem. O mesmo conteúdo vai "
         "no arquivo de devolução separado, pronto para enviar.",
         _devolucao_df(violacoes), "Nada para devolver: a fonte veio limpa."),
    ]
    # Panorama dos modelos: lê o registro acumulativo (5_controle/registro_modelos.jsonl)
    try:
        from motor_lake import registro_modelos as _reg
        _caminho_reg = _reg.caminho_registro(caminho, {"nome": q.get("nome")})
        _panorama = _reg.panorama(_reg.ler_registro(_caminho_reg), q.get("nome"))
    except Exception:  # noqa: BLE001 - governança sai mesmo sem registro de ML
        _panorama, _caminho_reg = pd.DataFrame(), ""
    abas.append(("10. Panorama dos Modelos", "QUAIS MODELOS FORAM TESTADOS — E QUAIS PASSARAM?",
                 "Todos os modelos de Machine Learning testados neste projeto: aprovado, "
                 "barrado, monitorando ou degradado, erro no teste com o passado (backtest) contra a referência simples (baseline), "
                 f"quando treinou e próxima revisão. Registro completo e acumulativo em "
                 f"{_caminho_reg} (uma linha JSON por experimento; nunca sobrescreve).",
                 _panorama, "Nenhum modelo registrado ainda para este projeto. "
                             "Declare o bloco ml no YAML e rode a esteira."))
    for nome_aba, titulo_aba, contexto, dados, aviso in abas:
        colunas = max(len(dados.columns) if dados is not None else 0, 4)
        aba = lv.aba(nome_aba, titulo_aba, contexto, colunas,
                     [22] * colunas)
        if dados is not None and len(dados):
            lv.tabela(aba, 3, dados, {"Linha na origem": "inteiro",
                                      "Quantas vezes": "inteiro"},
                      destaques=destaques if nome_aba == "2. Erros por linha" else None)
            if "O que aconteceu (em linguagem simples)" in dados.columns:
                for j, largura in enumerate(
                        [52, 38, 14, 20, 15, 18, 16, 18, 30, 22, 16, 28, 44]):
                    if j < len(dados.columns):
                        aba.set_column(j, j, largura)
        else:
            aba.merge_range(3, 0, 3, 7, aviso, lv.nota)
            aba.set_row(3, 30)
    lv.wb.worksheets()[0].activate()
    lv.salvar()
    return Path(caminho)


def _agrupamentos(violacoes) -> pd.DataFrame:
    if not violacoes:
        return pd.DataFrame()
    df = pd.DataFrame(violacoes)
    partes = []
    for dimensao, rotulo in (("regra_id", "Por regra"), ("coluna", "Por campo"),
                             ("origem", "Por origem"), ("tabela", "Por tabela")):
        grupo = (df.groupby([dimensao, "severidade"], dropna=False).size()
                 .reset_index(name="Quantas vezes"))
        grupo.insert(0, "Agrupamento", rotulo)
        grupo = grupo.rename(columns={dimensao: "Item", "severidade": "Gravidade"})
        grupo["Gravidade"] = grupo["Gravidade"].map(SEVERIDADE_LEIGA)
        partes.append(grupo)
    return pd.concat(partes, ignore_index=True).sort_values(
        ["Agrupamento", "Quantas vezes"], ascending=[True, False])


def _devolucao_df(violacoes) -> pd.DataFrame:
    if not violacoes:
        return pd.DataFrame()
    df = pd.DataFrame([{
        "De onde veio": v["origem"], "Linha": v["linha"], "Tabela": v["tabela"],
        "Campo": v["coluna"], "Valor que chegou": v["valor"],
        "Problema (linguagem simples)": frase_humana(v),
        "O que era esperado": v["esperado"], "O que fazer": v["acao"],
    } for v in violacoes])
    return df.sort_values(["De onde veio", "Tabela", "Linha"], kind="stable")


def escrever_arquivo_devolucao(qualidade: dict, caminho) -> Path:
    """Arquivo enxuto para enviar a quem gerou a fonte corrigir na origem."""
    violacoes = qualidade.get("violacoes") or []
    lv = Livro(caminho)
    ws = lv.aba("Correções pedidas", "O QUE PRECISA SER CORRIGIDO NA ORIGEM",
                "Olá! Estas linhas chegaram com problema e ficaram fora da "
                "análise. Corrigindo na origem e reenviando, elas entram na "
                "próxima rodada. Obrigado!", 8, [24] * 8)
    ws.merge_range(3, 0, 4, 7, _resumo_narrativo_erros(qualidade, None),
                   lv.fmt("texto", bold=True, font_size=12, bg_color="#EDF2FA",
                          font_color="#1F3864", indent=1, valign="vcenter"))
    dados = _devolucao_df(violacoes)
    if len(dados):
        lv.tabela(ws, 6, dados, {"Linha": "inteiro"})
        ws.set_column(5, 5, 52)
    else:
        ws.merge_range(6, 0, 6, 7, "Nada para corrigir: os dados vieram limpos. 🎉",
                       lv.nota)
    lv.salvar()
    return Path(caminho)


def escrever_relatorio_governanca_unificado(qualidade: dict, caminho, *,
                                            projeto=None) -> Path:
    """Governança/rastreabilidade: de onde cada número veio, sem jargão na capa."""
    q = qualidade
    registro = q.get("registro", {})
    resumo = q.get("resumo", {})
    lv = Livro(caminho)
    titulo = nome_exibicao(projeto or {}, q.get("nome", ""))
    ws = lv.aba("1. Resumo", f"DE ONDE CADA NÚMERO VEIO? — {titulo}",
                "Este relatório é o recibo da análise: mostra de onde os dados "
                "vieram, o que foi feito com eles, quais regras foram aplicadas "
                "e o que ainda é só hipótese aguardando confirmação.",
                10, [24, 16, 24, 16, 24, 16, 24, 16, 18, 18])
    narrativa = (
        f"Rodamos a esteira {q.get('esteira', '')} em {registro.get('executado_em_utc', '')} "
        f"(quem rodou: {registro.get('quem', 'não informado')}). "
        f"Foram aplicadas {resumo.get('regras_aplicadas', 0)} regra(s) declarada(s) "
        f"— só regra escrita na configuração vale. "
        f"{resumo.get('hipoteses_pendentes', 0)} hipótese(s) foram percebidas nos dados e "
        f"estão aguardando confirmação: nenhuma foi aplicada. "
        f"{resumo.get('linhas_rejeitadas', 0)} linha(s) ficaram fora da análise por "
        f"problema na fonte (detalhe no relatório de erros).")
    ws.merge_range(3, 0, 5, 9, narrativa,
                   lv.fmt("texto", bold=True, font_size=12, bg_color="#EDF2FA",
                          font_color="#1F3864", indent=1, valign="vcenter"))
    for i in (3, 4, 5):
        ws.set_row(i, 28)
    linha = 7
    lv.faixa(ws, linha, "O CAMINHO DOS DADOS, EM RESUMO", 10)
    etapas = pd.DataFrame(q.get("linhagem_etapas") or [])
    linha = _tabela_ou_aviso(lv, ws, linha + 1, etapas,
                             "Sem etapas registradas nesta execução.",
                             {"Linhas": "inteiro"})
    lv.faixa(ws, linha, "COMO LER ESTE RELATÓRIO", 10)
    leitura = pd.DataFrame([
        {"Aba": "2. Linhagem", "Responde": "De onde veio cada tabela e quantas linhas passaram em cada etapa?"},
        {"Aba": "3. Catálogo", "Responde": "O que significa cada tabela e cada coluna (só o que foi declarado)?"},
        {"Aba": "4. Perfil das colunas", "Responde": "Como cada coluna chegou: vazios, valores distintos, faixa, formato?"},
        {"Aba": "5. Regras aplicadas", "Responde": "Quais exigências foram cobradas de verdade, e de onde elas vieram?"},
        {"Aba": "6. Hipóteses pendentes", "Responde": "O que o computador percebeu e está propondo — sem aplicar nada?"},
        {"Aba": "7. Privacidade", "Responde": "Quais dados pessoais foram escondidos (mascarados) nas entregas?"},
        {"Aba": "8. Histórico", "Responde": "Como esta execução se compara com as anteriores?"},
        {"Aba": "9. Auditoria", "Responde": "Quem rodou, quando, com qual comando e qual versão das regras?"},
        {"Aba": "10. Panorama dos Modelos", "Responde": "Quais modelos de ML foram testados, quais foram aprovados ou barrados, com que erro e quando revisar?"},
    ])
    linha = lv.tabela(ws, linha + 1, leitura)
    ws.set_column(0, 0, 30)
    ws.set_column(1, 1, 95)
    lv.faixa(ws, linha, "PALAVRAS QUE APARECEM NESTE RELATÓRIO", 10)
    linha = lv.tabela(ws, linha + 1, pd.DataFrame(
        GLOSSARIO, columns=["Palavra", "O que significa, sem jargão"]))
    for j, largura in enumerate([24, 30, 34, 12, 24, 52, 16, 16, 16, 16]):
        ws.set_column(j, j, largura)

    regras_df = pd.DataFrame([{
        "Regra": r.get("id") or "(sem id)", "Tipo": r.get("tipo"),
        "Tabela": r.get("tabela"),
        "Campo": r.get("coluna") or "+".join(map(str, r.get("colunas") or [])),
        "Gravidade": SEVERIDADE_LEIGA.get(r.get("severidade", "bloqueia")),
        "De onde veio a regra": r.get("origem_config", "regras declaradas no YAML"),
        "Versão da configuração": resumo.get("versao_config", ""),
        "Situação": "Aplicada (declarada/confirmada)",
    } for r in q.get("regras_aplicadas") or []])
    hipoteses = pd.DataFrame([{
        "Tabela": s["tabela"], "Campo": s["coluna"],
        "O que foi percebido (hipótese)": s["tipo_sugerido"],
        "Evidência nos dados": s["evidencia"],
        "Confiança (0 a 1)": s["confianca"],
        "Situação": s["status"],
        "YAML pronto para confirmar": s["yaml_para_confirmar"],
    } for s in q.get("sugestoes") or []] + [{
        "Tabela": r.get("tabela"), "Campo": r.get("coluna") or "",
        "O que foi percebido (hipótese)": f"{r.get('id') or r.get('tipo')} ({r.get('tipo')})",
        "Evidência nos dados": "Declarada como 'sugerida' na configuração.",
        "Confiança (0 a 1)": "", "Situação": "HIPÓTESE — aguardando confirmação (não aplicada)",
        "YAML pronto para confirmar": "Confirmar = tirar 'status: sugerida' da regra "
        f"{r.get('id') or ''} na configuração e rodar de novo.",
    } for r in q.get("regras_pendentes") or []])
    historico = pd.DataFrame([
        {k: v for k, v in registro_h.items()
         if isinstance(v, (str, int, float, bool)) or v is None}
        for registro_h in q.get("historico") or []])
    auditoria = pd.DataFrame([
        {"Item": "Quem rodou", "Valor": registro.get("quem", "")},
        {"Item": "Quando (UTC)", "Valor": registro.get("executado_em_utc", "")},
        {"Item": "Comando", "Valor": registro.get("comando", "")},
        {"Item": "Esteira", "Valor": q.get("esteira", "")},
        {"Item": "Versão da configuração/regras", "Valor": resumo.get("versao_config", "")},
        {"Item": "Regras aplicadas", "Valor": resumo.get("regras_aplicadas", 0)},
        {"Item": "Hipóteses pendentes (não aplicadas)",
         "Valor": resumo.get("hipoteses_pendentes", 0)},
        {"Item": "Problemas que tiraram linha da análise",
         "Valor": resumo.get("bloqueia", 0)},
        {"Item": "Alertas (linha continuou)", "Valor": resumo.get("alerta", 0)},
        {"Item": "Arquivos gerados",
         "Valor": "; ".join(f"{k}: {v}" for k, v in (q.get("arquivos") or {}).items())},
    ])
    abas = [
        ("2. Linhagem", "DE ONDE VEIO CADA TABELA?",
         "Fonte → Bronze (o que chegou) → Silver (o limpo) → Gold (o pronto) → "
         "relatório, com contagem de linhas e impressão digital (hash) de cada etapa.",
         etapas, "Sem linhagem registrada."),
        ("3. Catálogo", "O QUE SIGNIFICA CADA COLUNA?",
         "Só significado declarado por uma pessoa. Onde está '(não declarado)', "
         "ninguém escreveu ainda — o computador não inventa significado.",
         pd.DataFrame(q.get("catalogo") or []), "Catálogo vazio."),
        ("4. Perfil das colunas", "COMO CADA COLUNA CHEGOU?",
         "Vazios, valores distintos, faixa, formato e valores mais frequentes. "
         "Tipo inferido é hipótese; tipo declarado é o que vale.",
         pd.DataFrame(q.get("perfil") or []), "Sem perfil nesta execução."),
        ("5. Regras aplicadas", "QUAIS EXIGÊNCIAS FORAM COBRADAS DE VERDADE?",
         "Somente regras declaradas na configuração ou confirmadas. Hipótese não entra aqui.",
         regras_df, "Nenhuma regra declarada foi aplicada."),
        ("6. Hipóteses pendentes", "O QUE O COMPUTADOR PERCEBEU (E NÃO APLICOU)?",
         "Sugestões com evidência e confiança. Para valer, uma pessoa confirma "
         "copiando o YAML para a configuração — ver o guia em docs/.",
         hipoteses, "Nenhuma hipótese pendente."),
        ("7. Privacidade", "O QUE FOI ESCONDIDO PARA PROTEGER AS PESSOAS?",
         "Colunas de dado pessoal mascaradas nas entregas publicadas.",
         pd.DataFrame(q.get("mascaramento") or []),
         "Nenhum mascaramento declarado nesta execução."),
        ("8. Histórico", "COMO ESTA EXECUÇÃO SE COMPARA COM AS ANTERIORES?",
         "Uma linha por execução, com contagens comparáveis e a nota de qualidade.",
         historico, "Primeira execução registrada."),
        ("9. Auditoria", "QUEM RODOU, QUANDO E COM QUAL REGRA?",
         "O recibo técnico da execução. O mesmo registro vai para o arquivo "
         "de auditoria em JSONL, que só cresce (nunca é reescrito).",
         auditoria, "Sem registro de auditoria."),
    ]
    for nome_aba, titulo_aba, contexto, dados, aviso in abas:
        colunas = max(len(dados.columns) if dados is not None else 0, 4)
        aba = lv.aba(nome_aba, titulo_aba, contexto, colunas, [22] * colunas)
        if dados is not None and len(dados):
            lv.tabela(aba, 3, dados, {"Linhas": "inteiro",
                                      "Confiança (0 a 1)": "decimal2"})
        else:
            aba.merge_range(3, 0, 3, 7, aviso, lv.nota)
            aba.set_row(3, 30)
    lv.wb.worksheets()[0].activate()
    lv.salvar()
    return Path(caminho)


def alertas_atipicos(silver: dict, projeto: dict) -> pd.DataFrame:
    """Valores extremos (3×IQR): hipótese de revisão, nunca regra nem rejeição."""
    from motor_lake.relatorio_completo import _br, _colunas_numericas
    alertas = []
    for tabela, dados in (silver or {}).items():
        if dados is None or not len(dados):
            continue
        for campo in _colunas_numericas(tabela, dados, projeto):
            # bool (coluna boolean do PostgreSQL inferida como inteiro)
            # não subtrai no quantile do numpy: vira 0.0/1.0 antes
            serie = pd.to_numeric(dados[campo], errors="coerce").astype("float64")
            validos = serie.dropna()
            if len(validos) < 4:
                continue
            q1, q3 = validos.quantile(0.25), validos.quantile(0.75)
            intervalo = q3 - q1
            if intervalo <= 0:
                continue
            inferior, superior = q1 - 3 * intervalo, q3 + 3 * intervalo
            if validos.min() >= 0:
                inferior = max(inferior, 0.0)
            for indice, valor in serie[(serie < inferior) | (serie > superior)].items():
                linha = dados.loc[indice]
                alertas.append({
                    "Tabela": tabela, "Arquivo": linha.get("_arquivo", ""),
                    "Linha na origem": linha.get("_linha", ""),
                    "Campo": _legivel(campo), "Valor observado": valor,
                    "Faixa usual nesta base": f"{_br(inferior)} a {_br(superior)}",
                    "Gravidade": SEVERIDADE_LEIGA["alerta"],
                    "Leitura": "Valor muito distante do padrão da coluna. Pode ser "
                               "um caso real (valor grande de verdade) ou erro de digitação — "
                               "confira na fonte. Isto é hipótese, não regra.",
                })
    return pd.DataFrame(alertas)
