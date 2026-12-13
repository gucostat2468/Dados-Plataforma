"""Aggregation table / dual declarada (resumo pré-somado no Power BI).

Antes, declarar ``modelo.agregacoes`` era ignorado em silêncio: nenhuma
conferência de granularidade/medida, nenhum guia, e a pessoa montava a
tabela de agregação na mão — ou achava que o relatório já estava usando
o resumo, quando cada clique continuava varrendo o fato inteiro. Pior:
média e contagem de distintos pré-agregadas "somam" errado (média de
médias, distinto de distintos) e o número sai bonito e errado.

Agora o declarado vira instrução conferida (anti-adivinhação: fato,
granularidade e medidas só valem se declarados e existentes):

.. code-block:: yaml

    modelo:
      agregacoes:
        agg_vendas_regiao_mes:
          fato: fato_vendas
          modo: dual            # dual | directquery
          granularidade: [dim_regiao.regiao, dim_calendario.ano_mes]
          medidas: {valor: soma, id: contagem}

Só entra medida que se recompõe a partir do resumo: soma, contagem,
mínimo e máximo. Média/distintos/percentual reprovam na configuração
nomeando o porquê. A granularidade é conferida contra as dimensões
ligadas ao fato, o calendário e as colunas do próprio fato; coluna
mascarada (LGPD) não pode ser granularidade — agruparia pelo valor
mascarado, não pelo real.

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: a agregação NÃO é uma tabela nova no lake (Parquet/Excel/
painel continuam só com fato e dimensões) e as medidas DAX oficiais
não mudam — quem usa o resumo é o Power BI, automaticamente, e só
quando o visual pede exatamente a granularidade declarada (ou mais
grossa, somando o resumo). Pediu detalhe fora da granularidade, o
Power BI volta ao fato inteiro: correto, só mais lento. Não crie
medida manual sobre a tabela de agregação somando junto com a oficial:
contaria duas vezes. ``dual`` guarda cópia em cache do resumo e pode
mostrar dado de minutos atrás; ``directquery`` pergunta à origem a
cada clique.
"""
from pathlib import Path

MODOS = ("dual", "directquery")
# só o que se recompõe do resumo sem mudar o número
AGREGACOES_SEGURAS = ("soma", "contagem", "minimo", "maximo")


def agregacoes_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    agregacoes = modelo.get("agregacoes")
    return agregacoes if isinstance(agregacoes, dict) else {}


def _nome_sk(nome_dim):
    return f"sk_{nome_dim[4:] if str(nome_dim).startswith('dim_') else nome_dim}"


def montar_agregacoes(nome, projeto, dims, fatos, calendario=None) -> dict:
    """Estrutura conferida + tamanho real do resumo calculado dos dados.

    O resumo é calculado aqui só para medir (quantas linhas teria e
    quanto encolhe o fato) e conferir que a soma do resumo fecha com a
    soma do fato; nenhuma tabela nova é publicada no lake.
    """
    import pandas as pd

    tabelas = []
    for nome_agg, cfg in agregacoes_declaradas(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        fato_nome = cfg.get("fato")
        fato = (fatos or {}).get(fato_nome)
        granularidade = [str(g) for g in cfg.get("granularidade") or []]
        medidas = {str(k): str(v)
                   for k, v in (cfg.get("medidas") or {}).items()} \
            if isinstance(cfg.get("medidas"), dict) else {}
        avisos = []
        linhas_fato = int(len(fato)) if fato is not None else 0
        linhas_agg = None
        reducao_pct = None
        soma_confere = None
        if fato is not None and len(fato) and granularidade:
            largo = fato.copy()
            utilizavel = True
            for item in granularidade:
                tabela, _, coluna = item.partition(".")
                destino = f"{tabela}.{coluna}"
                if tabela == fato_nome and coluna in largo.columns:
                    largo[destino] = largo[coluna]
                elif tabela == "dim_calendario" and calendario is not None \
                        and len(calendario) and coluna in calendario.columns \
                        and "data" in largo.columns:
                    mapa = calendario.set_index("data")[coluna]
                    largo[destino] = largo["data"].map(mapa)
                elif tabela in (dims or {}) and coluna in dims[tabela].columns:
                    sk = _nome_sk(tabela)
                    if sk not in largo.columns:
                        utilizavel = False
                        break
                    mapa = dims[tabela].set_index(sk)[coluna]
                    largo[destino] = largo[sk].map(mapa)
                else:
                    utilizavel = False
                    avisos.append(
                        f"'{item}' não está na tabela publicada nesta "
                        "foto (coluna fiscal pede analise."
                        "calendario_fiscal declarado): o tamanho do "
                        "resumo não pôde ser medido")
                    break
            if utilizavel:
                grupos = largo.groupby(
                    [f"{g.partition('.')[0]}.{g.partition('.')[2]}"
                     for g in granularidade], dropna=False)
                linhas_agg = int(grupos.ngroups)
                if linhas_fato:
                    reducao_pct = round(
                        100 * (1 - linhas_agg / linhas_fato), 1)
                # a soma do resumo tem que fechar com a do fato: é a
                # prova de que o resumo não perde nem inventa valor
                for coluna, agg in medidas.items():
                    if agg == "soma" and coluna in largo.columns:
                        soma_resumo = float(grupos[coluna].sum().sum())
                        soma_fato = float(
                            pd.to_numeric(largo[coluna],
                                          errors="coerce").sum())
                        confere = abs(soma_resumo - soma_fato) < 0.01
                        soma_confere = confere if soma_confere is None \
                            else bool(soma_confere and confere)
                vazios = int(largo[[f"{g.partition('.')[0]}."
                                    f"{g.partition('.')[2]}"
                                    for g in granularidade]]
                             .isna().any(axis=1).sum())
                if vazios:
                    avisos.append(
                        f"{vazios} linha(s) do fato caem em grupo vazio "
                        "(chave sem par ou data fora do calendário): no "
                        "resumo elas viram o grupo 'em branco' — confira "
                        "se é isso mesmo que o relatório deve mostrar")
        if linhas_agg is not None and linhas_fato and \
                linhas_agg >= linhas_fato:
            avisos.append(
                "o resumo tem tantas linhas quanto o fato nesta foto: a "
                "granularidade declarada não encolhe nada (provavelmente "
                "inclui coluna quase única) — a agregação não vai "
                "acelerar o relatório")
        if soma_confere is False:
            avisos.append(
                "a soma do resumo NÃO fecha com a soma do fato nesta "
                "foto: não use a agregação até entender a diferença")
        tabelas.append({
            "nome": str(nome_agg),
            "fato": fato_nome,
            "modo": cfg.get("modo") or "dual",
            "granularidade": granularidade,
            "medidas": medidas,
            "linhas_fato": linhas_fato,
            "linhas_agg": linhas_agg,
            "reducao_pct": reducao_pct,
            "soma_confere": soma_confere,
            "avisos": avisos,
        })
    return {"projeto": nome, "tabelas": tabelas}


def renderizar_md(agregacoes: dict) -> str:
    linhas = [f"# Aggregation table / dual — {agregacoes['projeto']}", "",
              "Tabela(s) de agregação declarada(s) em "
              "`modelo.agregacoes`: um resumo pré-somado do fato para o "
              "Power BI responder rápido nos recortes mais pedidos. "
              "Ela **não é uma tabela nova no lake**: Parquet, Excel, "
              "HTML e painel continuam só com fato e dimensões, e as "
              "medidas DAX oficiais não mudam.", "",
              "> ⚠ Em linguagem simples: quem usa o resumo é o Power "
              "BI, sozinho, e só quando o visual pede a granularidade "
              "declarada (ou uma mais grossa, que dá para somar do "
              "resumo). Pediu um detalhe fora dela, o Power BI volta "
              "ao fato inteiro — o número continua certo, só demora "
              "mais. **Não crie medida manual somando a tabela de "
              "agregação junto com a medida oficial: contaria duas "
              "vezes.** Média e contagem de distintos não entram no "
              "resumo (média de médias e distinto de distintos dão "
              "número errado) e por isso reprovam na configuração. "
              "No modo dual o resumo fica em cache e pode mostrar "
              "dado de minutos atrás; no directquery cada clique "
              "pergunta à origem.", ""]
    for tab in agregacoes["tabelas"]:
        linhas += [f"## `{tab['nome']}` — modo {tab['modo']}", "",
                   f"- Fato resumido: `{tab['fato']}` "
                   f"({tab['linhas_fato']:,} linhas nesta foto)"
                   .replace(",", ".")]
        if tab["linhas_agg"] is not None:
            linhas.append(
                f"- Resumo nesta foto: {tab['linhas_agg']:,} linhas"
                .replace(",", ".")
                + (f" ({tab['reducao_pct']:g}% menor que o fato)"
                   if tab["reducao_pct"] is not None else "")
                + ("; a soma do resumo fecha com a soma do fato."
                   if tab["soma_confere"] else "."))
        linhas += ["- Granularidade (um grupo por combinação): "
                   + ", ".join(f"`{g}`" for g in tab["granularidade"]),
                   "- Medidas do resumo: "
                   + ", ".join(f"`{c}` ({a})"
                               for c, a in tab["medidas"].items()),
                   f"- No Power BI: crie a tabela `{tab['nome']}` em "
                   f"modo **{tab['modo']}** a partir da mesma origem do "
                   f"`{tab['fato']}`, agrupando pela granularidade "
                   "acima e somando/contando as medidas declaradas; "
                   "depois, em Gerenciar agregações, mapeie cada "
                   "coluna do resumo para a coluna correspondente do "
                   "detalhe (dimensão/calendário/fato) e cada medida "
                   "para a coluna do fato com a mesma agregação. "
                   "Coluna fora do declarado não entra sem declarar "
                   "aqui primeiro."]
        for aviso in tab["avisos"]:
            linhas.append(f"- ⚠ {aviso}")
        linhas.append("")
    return "\n".join(linhas).rstrip() + "\n"


def escrever_agregacoes(agregacoes: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_agregacoes.md"
    caminho.write_text(renderizar_md(agregacoes), encoding="utf-8")
    return caminho
