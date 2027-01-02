"""Dashboards comparativos das fontes públicas reais.

Lê o JSON de evidência gerado por ``fontes_publicas_reais`` e monta um
painel HTML fora do repositório, na estrutura de entregas. Cada cartão
segue a anatomia obrigatória: título-pergunta com período, como ler,
legenda acima do gráfico com cor/forma/escala/unidade/extremos, número
com contexto, barras com rótulo e percentual visíveis, ranking maior em
cima, leitura com evidência, decisão, selo da biblioteca escolhida pelo
seletor determinístico das 32, fonte/frescor e tabela reconciliada com
os mesmos números do JSON.

Renderização desta evidência: SVG inline gerado pelo motor, para abrir
offline no celular sem servidor e imprimir igual. O selo declara a
biblioteca que o seletor escolheu para aquele visual no painel vivo e
o motivo; não fingimos que ela desenhou o SVG.
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path

from motor_lake.catalogo_bibliotecas import escolher_biblioteca
from motor_lake.entregas import Entrega, registrar_manifesto

CORES = {"real": "#2563eb", "baseline": "#f59e0b", "modelo": "#16a34a",
         "categoria": "#7c3aed", "resto": "#94a3b8"}

ALGORITMOS_POR_FRENTE = {
    "bcb_ipca": ("Acumulado de 12 meses por produto composto "
                 "∏(1+v/100)−1; baseline = média móvel dos últimos 6 meses; "
                 "backtest expansivo medindo erro médio absoluto",
                 "Python padrão (math.prod, statistics.mean); coletor urllib"),
    "banco_mundial_pib_per_capita": (
        "Variação percentual no período; baseline = média dos últimos 5 anos; "
        "backtest expansivo com erro médio absoluto",
        "Python padrão (statistics.mean); coletor urllib"),
    "ibge_estados": ("Só contagem/agrupamento por região (regra, sem modelo)",
                     "Python padrão (dict); coletor urllib"),
    "sec_apple_receita": ("Filtro XBRL ano fiscal 10-K/FY sem duplicar "
                          "reapresentação; crescimento ano a ano (regra)",
                          "Python padrão (json); coletor urllib"),
    "uci_vinho_qualidade": (
        "Classificação binária qualidade≥7; divisão determinística "
        "estratificada simples (a cada 4, um ao teste); baseline = classe "
        "mais comum; modelo HistGradientBoosting; acurácia e AUC",
        "scikit-learn (HistGradientBoostingClassifier, roc_auc_score); "
        "zipfile/csv/statistics da biblioteca padrão"),
    "nyc_311_reclamacoes": ("Agregação no servidor Socrata (group by tipo, "
                            "top 10) e participação percentual no topo (regra)",
                            "Python padrão (json); coletor urllib"),
    "chicago_alvaras": ("Agregação no servidor Socrata (group by tipo, "
                        "top 10) e participação percentual no topo (regra)",
                        "Python padrão (json); coletor urllib"),
}
BIBLIOTECAS_COMUNS = ("Coletor: urllib (limite 2 MB, User-Agent identificado); "
                      "hash/manifesto: hashlib SHA-256; testes: pytest com "
                      "transporte falso; seletor visual: catalogo_bibliotecas "
                      "(32, determinístico); painel: SVG inline do motor")


def _fmt(valor: float, casas: int = 1) -> str:
    return f"{valor:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _barras(itens: list[dict], unidade: str) -> str:
    """Barras horizontais SVG, ranking maior em cima, rótulo visível."""
    ordenados = sorted(itens, key=lambda i: i["valor"], reverse=True)
    maior = max((abs(i["valor"]) for i in ordenados), default=1) or 1
    linhas = []
    for pos, item in enumerate(ordenados):
        largura = max(2.0, 62 * abs(item["valor"]) / maior)
        y = pos * 34
        linhas.append(
            f'<text x="0" y="{y + 13}" class="rotulo">{html.escape(item["nome"])}</text>'
            f'<rect x="0" y="{y + 17}" width="{largura:.1f}%" height="12" rx="3" '
            f'fill="{CORES[item["tipo"]]}"></rect>'
            f'<text x="{largura + 1.5:.1f}%" y="{y + 27}" class="valor">'
            f'{html.escape(item["texto"])}</text>')
    altura = max(34, len(ordenados) * 34)
    return (f'<svg viewBox="0 0 100 {altura}" preserveAspectRatio="none" '
            f'role="img" aria-label="barras em {html.escape(unidade)}" '
            f'style="width:100%;height:{altura}px">{"".join(linhas)}</svg>')


def _cartao(*, titulo, como_ler, legenda, itens, unidade, leitura, decisao,
            forma, fonte, frescor, anterior=None):
    escolha = escolher_biblioteca(forma, biblioteca_anterior=anterior)
    ordenados = sorted(itens, key=lambda i: i["valor"], reverse=True)
    tabela = "".join(
        f"<tr><td>{html.escape(i['nome'])}</td><td>{html.escape(i['texto'])}</td></tr>"
        for i in ordenados)
    dados = json.dumps({"titulo": titulo, "itens": ordenados,
                        "biblioteca": escolha["biblioteca"]},
                       ensure_ascii=False)
    corpo = f"""
<article class="cartao">
<h2>{html.escape(titulo)}</h2>
<p class="como-ler"><strong>Como ler:</strong> {html.escape(como_ler)}</p>
<p class="legenda"><strong>Legenda:</strong> {html.escape(legenda)}</p>
{_barras(itens, unidade)}
<p class="leitura"><strong>Leitura:</strong> {html.escape(leitura)}</p>
<p class="decisao"><strong>Decisão:</strong> {html.escape(decisao)}</p>
<p class="selo">Biblioteca escolhida pelo seletor das 32: {html.escape(escolha['rotulo'])}
 — {html.escape(escolha['motivo'])}. Renderização desta evidência: SVG inline
 offline do motor, para abrir no celular sem servidor.</p>
<p class="fonte">Fonte: {html.escape(fonte)} · Frescor: {html.escape(frescor)}</p>
<table><thead><tr><th>Item</th><th>Valor</th></tr></thead><tbody>{tabela}</tbody></table>
<script type="application/json" class="dados-cartao">{html.escape(dados)}</script>
</article>"""
    return corpo, escolha["biblioteca"]


def montar_cartoes(relatorio: dict) -> list[str]:
    por_chave = {r["chave"]: r for r in relatorio["resultados"]
                 if r.get("status") == "ok"}
    frescor = relatorio.get("acessado_em", "")
    cartoes, anterior = [], None

    def add(**kw):
        nonlocal anterior
        corpo, anterior = _cartao(anterior=anterior, frescor=frescor, **kw)
        cartoes.append(corpo)

    registros = []
    for chave, r in por_chave.items():
        a = r["analise"]
        n = a.get("registros") or a.get("total_top_categorias") or a.get("registros_anuais", 0)
        registros.append({"nome": r["empresa_ou_orgao"], "valor": math.log10(max(n, 1)),
                          "texto": f"{n:,} registros".replace(",", "."),
                          "tipo": "categoria"})
    add(titulo="Qual frente analisou mais registros? (prova de 2027-01-02)",
        como_ler="barra maior = mais registros; escala logarítmica para caber "
                 "cidade e série mensal no mesmo cartão",
        legenda="roxo = registros analisados; escala log10 (cada passo = 10×); "
                f"extremos {_fmt(min(i['valor'] for i in registros), 1)} a "
                f"{_fmt(max(i['valor'] for i in registros), 1)} em log10",
        itens=registros, unidade="log10 de registros",
        leitura="Agregado de cidade domina volume; série macro é pequena e "
                "precisa de outra leitura, não de mais linha.",
        decisao="Comparar dentro de cada frente; volume não é importância.",
        forma="categoria", fonte="7 fontes públicas reais do JSON de evidência")

    a = por_chave["bcb_ipca"]["analise"]
    add(titulo=f"Inflação: real contra previsão simples? ({a['periodo']})",
        como_ler="azul é o que aconteceu; laranja é a média recente usada "
                 "como previsão; barra maior = percentual maior",
        legenda="azul = real, laranja = baseline; unidade % ao mês, exceto "
                "acumulado em % em 12 meses; escala linear do zero",
        itens=[{"nome": "Acumulado 12 meses", "valor": a["acumulado_12_meses_pct"],
                "texto": f"{_fmt(a['acumulado_12_meses_pct'], 2)}%", "tipo": "real"},
               {"nome": "Último mês", "valor": a["ultimo_mes_pct"],
                "texto": f"{_fmt(a['ultimo_mes_pct'], 2)}%", "tipo": "real"},
               {"nome": "Previsão próximo mês", "valor": a["previsao_proximo"],
                "texto": f"{_fmt(a['previsao_proximo'], 2)}%", "tipo": "baseline"},
               {"nome": "Erro médio no passado", "valor": a["erro_medio_backtest"],
                "texto": f"{_fmt(a['erro_medio_backtest'], 2)} p.p.", "tipo": "baseline"}],
        unidade="%", leitura=a["leitura_leiga"],
        decisao="Baseline serve de régua; não usar como projeção oficial.",
        forma="serie_temporal", fonte=por_chave["bcb_ipca"]["atribuicao"])

    a = por_chave["banco_mundial_pib_per_capita"]["analise"]
    add(titulo=f"PIB por pessoa: real contra régua simples? ({a['periodo']})",
        como_ler="azul é o último ano real; laranja é a média de 5 anos",
        legenda="azul = real, laranja = baseline; unidade US$ por pessoa; "
                "escala linear do zero",
        itens=[{"nome": f"Real {a['ultimo_ano']}", "valor": a["pib_per_capita_usd"],
                "texto": f"US$ {_fmt(a['pib_per_capita_usd'], 0)}", "tipo": "real"},
               {"nome": "Previsão média 5 anos", "valor": a["previsao_proximo"],
                "texto": f"US$ {_fmt(a['previsao_proximo'], 0)}", "tipo": "baseline"},
               {"nome": "Erro médio no passado", "valor": a["erro_medio_backtest"],
                "texto": f"US$ {_fmt(a['erro_medio_backtest'], 0)}", "tipo": "baseline"}],
        unidade="US$", leitura=a["leitura_leiga"],
        decisao="Não projetar PIB com média simples; exige modelo com câmbio/tendência.",
        forma="serie_temporal",
        fonte=por_chave["banco_mundial_pib_per_capita"]["atribuicao"])

    a = por_chave["ibge_estados"]["analise"]
    total = a["registros"]
    add(titulo="Quantos estados há em cada região? (divisão oficial IBGE)",
        como_ler="ranking maior em cima; percentual é fatia das 27 unidades",
        legenda="roxo = estados por região; unidade contagem e % de 27; "
                "escala linear do zero",
        itens=[{"nome": regiao, "valor": n,
                "texto": f"{n} ({_fmt(100 * n / total)}%)", "tipo": "categoria"}
               for regiao, n in a["estados_por_regiao"].items()],
        unidade="estados", leitura=a["leitura_leiga"],
        decisao="Usar como dimensão geográfica oficial; população é outra fonte.",
        forma="composicao", fonte=por_chave["ibge_estados"]["atribuicao"])

    a = por_chave["sec_apple_receita"]["analise"]
    add(titulo=f"Apple faturou quanto contra o ano anterior? (até {a['ultimo_fim_ano_fiscal']})",
        como_ler="azul escuro é o ano atual; cinza é o anterior",
        legenda="azul = ano fiscal atual, cinza = anterior; unidade US$ bilhões; "
                "escala linear do zero",
        itens=[{"nome": "Receita atual", "valor": a["receita_usd"] / 1e9,
                "texto": f"US$ {_fmt(a['receita_usd'] / 1e9)} bi", "tipo": "real"},
               {"nome": "Receita anterior", "valor": a["receita_anterior_usd"] / 1e9,
                "texto": f"US$ {_fmt(a['receita_anterior_usd'] / 1e9)} bi", "tipo": "resto"}],
        unidade="US$ bilhões",
        leitura=f"Crescimento de {_fmt(a['crescimento_pct'])}% no ano. {a['leitura_leiga']}.",
        decisao="Comparar com lucro/caixa antes de concluir saúde da empresa.",
        forma="categoria", fonte=por_chave["sec_apple_receita"]["atribuicao"])

    a = por_chave["uci_vinho_qualidade"]["analise"]
    itens = [{"nome": "Baseline (chute comum)", "valor": a["baseline_acuracia_pct"],
              "texto": f"{_fmt(a['baseline_acuracia_pct'])}%", "tipo": "baseline"}]
    if "modelo_acuracia_pct" in a:
        itens.append({"nome": "Modelo HistGradientBoosting",
                      "valor": a["modelo_acuracia_pct"],
                      "texto": f"{_fmt(a['modelo_acuracia_pct'])}%", "tipo": "modelo"})
    add(titulo="Modelo prevê vinho bem avaliado melhor que o chute? (UCI, 2009)",
        como_ler="verde é o modelo; laranja é sempre chutar a classe comum; "
                 "maior = acerta mais no teste",
        legenda="verde = modelo, laranja = baseline; unidade % de acerto no "
                "teste; escala linear do zero a 100%",
        itens=itens, unidade="%",
        leitura=f"{a['leitura_leiga']}. AUC {_fmt(a.get('modelo_auc', 0), 3)}; "
                f"bem avaliados são {_fmt(a['bem_avaliados_pct'])}% da base.",
        decisao="Modelo vence a régua nesta base; validar em safra nova antes de usar.",
        forma="cientifico", fonte=por_chave["uci_vinho_qualidade"]["atribuicao"])

    for chave, pergunta in (("nyc_311_reclamacoes", "Qual reclamação domina o 311 de Nova York?"),
                            ("chicago_alvaras", "Qual alvará domina Chicago?")):
        r, a = por_chave[chave], por_chave[chave]["analise"]
        resto = 100 - a["maior_participacao_top_pct"]
        add(titulo=f"{pergunta} (top 10 histórico agregado)",
            como_ler="roxo é a maior categoria; cinza é o resto do top 10 somado",
            legenda="roxo = maior categoria, cinza = demais do top 10; unidade "
                    "% do top 10; escala linear do zero a 100%",
            itens=[{"nome": a["maior_categoria"], "valor": a["maior_participacao_top_pct"],
                    "texto": f"{_fmt(a['maior_participacao_top_pct'])}% "
                             f"({a['maior_contagem']:,})".replace(",", "."),
                    "tipo": "categoria"},
                   {"nome": "Demais do top 10", "valor": resto,
                    "texto": f"{_fmt(resto)}%", "tipo": "resto"}],
            unidade="%", leitura=a["leitura_leiga"],
            decisao="Priorizar a maior categoria, normalizando por exposição "
                    "antes de comparar bairro/período.",
            forma="composicao", fonte=r["atribuicao"])
    return cartoes


def gerar_dashboard_fontes_publicas(relatorio: dict, entrega: Entrega) -> Path:
    cartoes = montar_cartoes(relatorio)
    algoritmos = "".join(
        f"<tr><td>{html.escape(chave)}</td><td>{html.escape(alg)}</td>"
        f"<td>{html.escape(bib)}</td></tr>"
        for chave, (alg, bib) in ALGORITMOS_POR_FRENTE.items())
    pagina = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Dashboards comparativos — fontes públicas reais</title>
<style>
body{{font-family:system-ui,sans-serif;margin:0;padding:12px;background:#f8fafc;color:#0f172a}}
.cartao{{background:#fff;border:1px solid #cbd5e1;border-radius:14px;padding:16px;
margin:0 auto 16px;max-width:860px;box-sizing:border-box}}
h1,h2{{line-height:1.25}} .legenda{{background:#eff6ff;border-radius:8px;padding:8px}}
.rotulo{{font-size:3.4px;fill:#0f172a}} .valor{{font-size:3.4px;font-weight:700;fill:#0f172a}}
table{{width:100%;border-collapse:collapse;font-size:14px}}
td,th{{border-top:1px solid #e2e8f0;padding:6px;text-align:left;word-break:break-word}}
.selo,.fonte{{font-size:13px;color:#475569}}
</style></head><body>
<h1>Dashboards comparativos — 7 fontes públicas reais</h1>
<p>Real contra baseline/modelo quando aplicável; contagem/regra declarada
quando não há modelo. Números reconciliados com o JSON de evidência.</p>
{''.join(cartoes)}
<article class="cartao"><h2>Quais algoritmos e bibliotecas geraram cada resultado?</h2>
<p class="legenda"><strong>Legenda:</strong> regra/contagem não é modelo;
baseline é a régua simples que todo modelo precisa vencer.</p>
<table><thead><tr><th>Frente</th><th>Algoritmo</th><th>Biblioteca</th></tr></thead>
<tbody>{algoritmos}</tbody></table>
<p class="fonte">{html.escape(BIBLIOTECAS_COMUNS)}</p></article>
</body></html>
"""
    destino = entrega.subpastas["painel"] / "dashboards_fontes_publicas.html"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(pagina, encoding="utf-8")
    registrar_manifesto(entrega, origem="dashboards comparativos fontes publicas reais",
                        detalhes={"cartoes": len(cartoes),
                                  "fontes_ok": relatorio.get("fontes_ok")})
    return destino
