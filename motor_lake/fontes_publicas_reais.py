"""Prova com dados públicos reais de empresas e fontes oficiais.

Sete frentes diferentes, todas com fonte oficial ou repositório público
reconhecido, licença/termos declarados e download limitado. O coletor não
usa chave, não gasta crédito e não grava dado pessoal: NYC/Chicago entram
só agregados por categoria, sem linha individual.

No repositório ficam código, catálogo, documentação e testes com fixture
pequena no formato da fonte (transporte falso, sem rede). O download real
gera relatório, resumo e manifesto fora do repositório, na estrutura de
entregas. Número de previsão sempre vem com baseline e backtest; métrica
técnica é traduzida em linguagem leiga junto do resultado.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import mean, median

from motor_lake.entregas import Entrega, registrar_manifesto

LIMITE_BYTES = 2_000_000
USER_AGENT = "Dados-Plataforma/1.0 (projeto local; dados publicos)"


@dataclass(frozen=True)
class FontePublica:
    chave: str
    nome: str
    empresa_ou_orgao: str
    dominio: str
    pergunta: str
    url: str
    pagina_fonte: str
    licenca: str
    atribuicao: str
    limite: str
    onde_buscar_nova: str


CATALOGO_FONTES_PUBLICAS: tuple[FontePublica, ...] = (
    FontePublica(
        "bcb_ipca", "IPCA mensal (SGS 433)", "Banco Central do Brasil",
        "macroeconomia / preços",
        "Quanto a inflação mensal acumulou em 12 meses e o que uma previsão simples erra?",
        "https://api.bcb.gov.br/dados/serie/bcdata.sgs.433/dados/ultimos/20?formato=json",
        "https://dadosabertos.bcb.gov.br/dataset/serie-historica-dos-indicadores-economicos",
        "ODbL v1.0 (dados abertos do BCB; atribuir e compartilhar derivados da base)",
        "Fonte: Banco Central do Brasil, SGS série 433 (IPCA), ODbL v1.0.",
        "Série mensal revisável; previsão é baseline estatístico, não projeção oficial.",
        "Catálogo SGS do BCB por código de série (Selic 432, dólar 1, IPCA 433)."),
    FontePublica(
        "banco_mundial_pib_per_capita", "PIB per capita do Brasil",
        "Banco Mundial (World Development Indicators)",
        "economia / desenvolvimento",
        "Como o PIB por pessoa do Brasil evoluiu e qual a tendência simples?",
        "https://api.worldbank.org/v2/country/BRA/indicator/NY.GDP.PCAP.CD?format=json&per_page=30&date=1995:2025",
        "https://datacatalog.worldbank.org/public-licenses",
        "CC BY 4.0 (com atribuição; sem implicar endosso)",
        "Fonte: The World Bank, World Development Indicators, CC BY 4.0.",
        "Valor em dólar corrente mistura crescimento, câmbio e inflação; não é renda da família.",
        "Indicadores WDI por código na API do Banco Mundial."),
    FontePublica(
        "ibge_estados", "Estados e regiões do Brasil", "IBGE",
        "geografia / território",
        "Quantos estados há por região na divisão territorial oficial?",
        "https://servicodados.ibge.gov.br/api/v1/localidades/estados",
        "https://servicodados.ibge.gov.br/api/docs/localidades",
        "Dados abertos federais (Lei 12.527/2011 e Decreto 8.777/2016; creditar o IBGE)",
        "Fonte: IBGE, API de Localidades.",
        "Divisão territorial muda raramente; não traz população nem renda.",
        "API de Localidades do IBGE (municípios, distritos, regiões)."),
    FontePublica(
        "sec_apple_receita", "Receita anual da Apple (XBRL)", "Apple Inc. via SEC EDGAR",
        "empresa aberta / finanças",
        "Quanto a Apple faturou no último ano fiscal reportado e quanto cresceu?",
        "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/RevenueFromContractWithCustomerExcludingAssessedTax.json",
        "https://www.sec.gov/search-filings/edgar-application-programming-interfaces",
        "Dados públicos da SEC; acesso justo (User-Agent identificado, até 10 req/s, sem implicar endosso)",
        "Fonte: U.S. Securities and Exchange Commission, EDGAR, Apple Inc. CIK 320193.",
        "Receita reportada em formulário; ano fiscal da Apple não é ano civil.",
        "EDGAR companyconcept por CIK e conceito XBRL de outra empresa aberta."),
    FontePublica(
        "uci_vinho_qualidade", "Qualidade de vinho verde", "UCI Machine Learning Repository",
        "indústria / qualidade de produto",
        "Dá para prever vinho bem avaliado só pelas medidas de laboratório?",
        "https://archive.ics.uci.edu/static/public/186/wine+quality.zip",
        "https://archive.ics.uci.edu/dataset/186/wine+quality",
        "CC BY 4.0 (citar Cortez et al., 2009)",
        "Fonte: Cortez et al. (2009), Wine Quality, UCI Machine Learning Repository, CC BY 4.0.",
        "Vinhos portugueses de 2009, sem marca/preço/uva; não generaliza para qualquer vinho.",
        "UCI Machine Learning Repository por DOI e licença do conjunto."),
    FontePublica(
        "nyc_311_reclamacoes", "Reclamações 311 agregadas", "Cidade de Nova York (NYC Open Data)",
        "serviço público / cidade",
        "Quais tipos de reclamação mais pesam no 311 de Nova York?",
        "https://data.cityofnewyork.us/resource/erm2-nwe9.json?$select=complaint_type,count(*)%20as%20n&$group=complaint_type&$order=n%20DESC&$limit=10",
        "https://data.cityofnewyork.us/Social-Services/311-Service-Requests-from-2010-to-Present/erm2-nwe9",
        "NYC Open Data Law: sem licença nem restrição de uso; identificar fonte/versão/modificações",
        "Fonte: NYC Open Data, 311 Service Requests (erm2-nwe9), agregado por tipo nesta prova.",
        "Contagem histórica acumulada, sem exposição por morador/bairro; agregado, sem linha pessoal.",
        "NYC Open Data via Socrata SODA, sempre agregando antes de baixar."),
    FontePublica(
        "chicago_alvaras", "Alvarás de construção agregados", "Cidade de Chicago (Data Portal)",
        "construção / cidade",
        "Quais tipos de alvará dominam o histórico de Chicago?",
        "https://data.cityofchicago.org/resource/ydr8-5enu.json?$select=permit_type,count(*)%20as%20n&$group=permit_type&$order=n%20DESC&$limit=10",
        "https://data.cityofchicago.org/Buildings/Building-Permits/ydr8-5enu",
        "Termos de dados da Cidade de Chicago (atribuir, exibir aviso de uso por conta e risco)",
        "Fonte: City of Chicago, Building Permits (ydr8-5enu), agregado por tipo nesta prova. "
        "Chicago makes no claims as to content, accuracy, timeliness or completeness; use at own risk.",
        "Contagem histórica acumulada; tipo administrativo não mede valor nem tamanho da obra.",
        "Chicago Data Portal via Socrata SODA, sempre agregando antes de baixar."),
)


def catalogo_fontes_publicas() -> list[dict]:
    """Catálogo serializável, sem segredo e sem baixar nada."""
    return [asdict(fonte) for fonte in CATALOGO_FONTES_PUBLICAS]


def _baixar(url: str, *, limite_bytes: int = LIMITE_BYTES) -> bytes:
    pedido = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(pedido, timeout=30) as resposta:
        dados = resposta.read(limite_bytes + 1)
    if len(dados) > limite_bytes:
        raise ValueError(f"download acima do limite de {limite_bytes} bytes: {url}")
    return dados


def _json(dados: bytes):
    return json.loads(dados.decode("utf-8"))


def _previsao_baseline_serie(valores: list[float], *, janela: int = 6) -> dict:
    """Prevê o próximo pela média recente e mede o erro no passado.

    Backtest: para cada ponto a partir da janela, prevê com a média dos
    anteriores e compara com o real. Erro médio absoluto traduzido.
    """
    if len(valores) <= janela:
        raise ValueError("série curta demais para baseline com backtest")
    erros = [abs(valor - mean(valores[i - janela:i]))
             for i, valor in enumerate(valores) if i >= janela]
    return {
        "previsao_proximo": round(mean(valores[-janela:]), 4),
        "erro_medio_backtest": round(mean(erros), 4),
        "janelas_backtest": len(erros),
        "leitura_leiga": "previsão simples pela média recente; o erro médio "
                         "mostra quanto ela costumou errar no passado",
    }


def analisar_bcb_ipca(dados: bytes) -> dict:
    registros = _json(dados)
    valores = [float(r["valor"]) for r in registros]
    ultimos12 = valores[-12:]
    acumulado12 = (math.prod(1 + v / 100 for v in ultimos12) - 1) * 100
    return {
        "registros": len(valores),
        "periodo": f"{registros[0]['data']} a {registros[-1]['data']}",
        "ultimo_mes_pct": valores[-1],
        "acumulado_12_meses_pct": round(acumulado12, 2),
        "media_mensal_pct": round(mean(valores), 3),
        **_previsao_baseline_serie(valores),
        "resultado_principal": f"IPCA acumulado em 12 meses: {acumulado12:.2f}%",
    }


def analisar_banco_mundial(dados: bytes) -> dict:
    _meta, linhas = _json(dados)
    pontos = sorted((int(l["date"]), float(l["value"]))
                    for l in linhas if l.get("value") is not None)
    anos = [p[0] for p in pontos]
    valores = [p[1] for p in pontos]
    crescimento = (valores[-1] / valores[0] - 1) * 100
    baseline = _previsao_baseline_serie(valores, janela=5)
    baseline["leitura_leiga"] = (
        "média dos últimos 5 anos como régua simples; em série com tendência "
        "e câmbio ela erra bastante, e o erro médio do backtest mostra isso")
    return {
        "registros": len(pontos),
        "periodo": f"{anos[0]} a {anos[-1]}",
        "ultimo_ano": anos[-1],
        "pib_per_capita_usd": round(valores[-1], 2),
        "variacao_periodo_pct": round(crescimento, 1),
        **baseline,
        "resultado_principal": f"PIB per capita {anos[-1]}: US$ {valores[-1]:,.0f}",
    }


def analisar_ibge_estados(dados: bytes) -> dict:
    estados = _json(dados)
    por_regiao: dict[str, int] = {}
    for estado in estados:
        regiao = estado["regiao"]["nome"]
        por_regiao[regiao] = por_regiao.get(regiao, 0) + 1
    maior = max(por_regiao, key=por_regiao.get)
    return {
        "registros": len(estados),
        "estados_por_regiao": dict(sorted(por_regiao.items())),
        "resultado_principal": f"{len(estados)} unidades; maior região: {maior} "
                               f"({por_regiao[maior]} estados)",
        "leitura_leiga": "contagem oficial da divisão territorial, sem população",
    }


def analisar_sec_apple(dados: bytes) -> dict:
    bruto = _json(dados)
    anuais: dict[str, float] = {}
    for item in bruto["units"]["USD"]:
        # Só ano fiscal fechado em 10-K, sem duplicar reapresentação.
        if item.get("form") == "10-K" and item.get("fp") == "FY" and item.get("frame", "").startswith("CY"):
            anuais[item["end"]] = float(item["val"])
    if not anuais:
        for item in bruto["units"]["USD"]:
            if item.get("form") == "10-K" and item.get("fp") == "FY":
                anuais[item["end"]] = float(item["val"])
    datas = sorted(anuais)
    ultima, anterior = datas[-1], datas[-2]
    crescimento = (anuais[ultima] / anuais[anterior] - 1) * 100
    return {
        "empresa": bruto.get("entityName", "Apple Inc."),
        "registros_anuais": len(datas),
        "ultimo_fim_ano_fiscal": ultima,
        "receita_usd": anuais[ultima],
        "receita_anterior_usd": anuais[anterior],
        "crescimento_pct": round(crescimento, 1),
        "resultado_principal": f"Receita Apple até {ultima}: "
                               f"US$ {anuais[ultima] / 1e9:.1f} bilhões "
                               f"({crescimento:+.1f}% no ano)",
        "leitura_leiga": "faturamento reportado à SEC, não lucro nem caixa",
    }


def _linhas_vinho(dados: bytes) -> list[dict]:
    linhas: list[dict] = []
    with zipfile.ZipFile(io.BytesIO(dados)) as pacote:
        for nome in pacote.namelist():
            if not nome.endswith(".csv"):
                continue
            cor = "tinto" if "red" in nome else "branco"
            texto = pacote.read(nome).decode("utf-8")
            for linha in csv.DictReader(io.StringIO(texto), delimiter=";"):
                registro = {k.strip('"'): float(v) for k, v in linha.items()}
                registro["cor"] = cor
                linhas.append(registro)
    return linhas


def analisar_uci_vinho(dados: bytes) -> dict:
    linhas = _linhas_vinho(dados)
    if len(linhas) < 100:
        raise ValueError("conjunto de vinho pequeno demais para prova ML")
    # Divisão determinística estratificada simples: a cada 4, um vai ao teste.
    ordenadas = sorted(linhas, key=lambda r: (r["quality"], r["alcohol"], r["density"]))
    teste = ordenadas[::4]
    treino = [r for i, r in enumerate(ordenadas) if i % 4 != 0]
    alvo = lambda r: 1 if r["quality"] >= 7 else 0  # noqa: E731
    taxa_treino = mean(alvo(r) for r in treino)
    # Baseline honesto: sempre chutar a classe mais comum do treino.
    chute = 1 if taxa_treino >= 0.5 else 0
    acuracia_baseline = mean(1.0 if alvo(r) == chute else 0.0 for r in teste)
    resultado = {
        "registros": len(linhas),
        "treino": len(treino), "teste": len(teste),
        "bem_avaliados_pct": round(100 * mean(alvo(r) for r in linhas), 1),
        "qualidade_mediana": median(r["quality"] for r in linhas),
        "baseline_acuracia_pct": round(100 * acuracia_baseline, 1),
        "modelo": "baseline (classe mais comum); scikit-learn ausente ou não usado",
    }
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.metrics import roc_auc_score
    except ImportError:
        resultado["resultado_principal"] = (
            f"{len(linhas)} vinhos; baseline acerta "
            f"{resultado['baseline_acuracia_pct']}% no teste")
        resultado["leitura_leiga"] = "sem modelo, só o chute mais comum como régua"
        return resultado
    colunas = [c for c in linhas[0] if c not in {"quality", "cor"}]
    matriz = lambda registros: [[r[c] for c in colunas]
                                + [1.0 if r["cor"] == "tinto" else 0.0]
                                for r in registros]  # noqa: E731
    modelo = HistGradientBoostingClassifier(random_state=42)
    modelo.fit(matriz(treino), [alvo(r) for r in treino])
    probabilidade = modelo.predict_proba(matriz(teste))[:, 1]
    previsao = [1 if p >= 0.5 else 0 for p in probabilidade]
    acuracia = mean(1.0 if p == alvo(r) else 0.0 for p, r in zip(previsao, teste))
    auc = float(roc_auc_score([alvo(r) for r in teste], probabilidade))
    resultado.update({
        "modelo": "scikit-learn HistGradientBoosting",
        "modelo_acuracia_pct": round(100 * acuracia, 1),
        "modelo_auc": round(auc, 3),
        "resultado_principal": f"{len(linhas)} vinhos; modelo acerta "
                               f"{100 * acuracia:.1f}% contra "
                               f"{resultado['baseline_acuracia_pct']}% do baseline",
        "leitura_leiga": "AUC perto de 1 separa bem vinho bem avaliado; "
                         "0,5 seria sorteio",
    })
    return resultado


def _analisar_agregado_socrata(dados: bytes, campo: str) -> dict:
    linhas = _json(dados)
    total_top = sum(int(float(l["n"])) for l in linhas)
    maior = linhas[0]
    participacao = 100 * int(float(maior["n"])) / total_top if total_top else 0.0
    return {
        "categorias": len(linhas),
        "total_top_categorias": total_top,
        "maior_categoria": maior[campo],
        "maior_contagem": int(float(maior["n"])),
        "maior_participacao_top_pct": round(participacao, 1),
        "resultado_principal": f"Maior categoria: {maior[campo]} "
                               f"({int(float(maior['n'])):,} registros, "
                               f"{participacao:.1f}% do topo)",
        "leitura_leiga": "participação dentro das maiores categorias, "
                         "não da cidade inteira nem por morador",
    }


ANALISADORES = {
    "bcb_ipca": analisar_bcb_ipca,
    "banco_mundial_pib_per_capita": analisar_banco_mundial,
    "ibge_estados": analisar_ibge_estados,
    "sec_apple_receita": analisar_sec_apple,
    "uci_vinho_qualidade": analisar_uci_vinho,
    "nyc_311_reclamacoes": lambda d: _analisar_agregado_socrata(d, "complaint_type"),
    "chicago_alvaras": lambda d: _analisar_agregado_socrata(d, "permit_type"),
}


def executar_prova_fontes_publicas(entrega: Entrega, *, transporte=None,
                                   acessado_em: str | None = None) -> dict:
    """Baixa (ou recebe do transporte falso), analisa e grava evidência.

    ``transporte`` é função url -> bytes; nos testes é o dublê da rede.
    Falha de uma fonte fica declarada e não derruba as demais, mas a prova
    exige mais de 5 resultados reais para ser considerada completa.
    """
    buscar = transporte or (lambda url: _baixar(url))
    quando = acessado_em or datetime.now(timezone.utc).isoformat(timespec="seconds")
    resultados: list[dict] = []
    for fonte in CATALOGO_FONTES_PUBLICAS:
        item = {**asdict(fonte), "acessado_em": quando, "status": "erro"}
        try:
            dados = buscar(fonte.url)
            if len(dados) > LIMITE_BYTES:
                raise ValueError(f"download acima do limite de {LIMITE_BYTES} bytes")
            item.update({
                "status": "ok",
                "bytes_baixados": len(dados),
                "sha256_download": hashlib.sha256(dados).hexdigest(),
                "analise": ANALISADORES[fonte.chave](dados),
            })
        except Exception as erro:  # fonte fora do ar não apaga as outras
            item["erro"] = f"{type(erro).__name__}: {erro}"
        resultados.append(item)

    ok = [r for r in resultados if r["status"] == "ok"]
    relatorio = {
        "titulo": "Prova com dados públicos reais — mais de 5 frentes",
        "acessado_em": quando,
        "fontes_ok": len(ok),
        "fontes_total": len(resultados),
        "completa_mais_de_5": len(ok) > 5,
        "resultados": resultados,
    }
    evidencias = entrega.subpastas["evidencias"]
    evidencias.mkdir(parents=True, exist_ok=True)
    (evidencias / "resultados_fontes_publicas.json").write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    linhas = [
        "# Prova com dados públicos reais", "",
        f"Acesso: {quando} · Fontes com resultado: {len(ok)}/{len(resultados)}", "",
        "| Fonte | Empresa/órgão | Pergunta | Resultado principal | Licença |",
        "|---|---|---|---|---|",
    ]
    for r in resultados:
        principal = (r.get("analise") or {}).get("resultado_principal", r.get("erro", ""))
        linhas.append(f"| {r['nome']} | {r['empresa_ou_orgao']} | {r['pergunta']} "
                      f"| {principal} | {r['licenca']} |")
    linhas += ["", "## Atribuições", ""]
    linhas += [f"- {r['atribuicao']}" for r in resultados]
    (entrega.subpastas["relatorio"] / "fontes_publicas_reais.md").write_text(
        "\n".join(linhas) + "\n", encoding="utf-8")
    registrar_manifesto(
        entrega, origem="fontes publicas reais (download limitado, sem chave)",
        detalhes={"fontes_ok": len(ok), "fontes_total": len(resultados),
                  "acessado_em": quando})
    return relatorio


if __name__ == "__main__":  # pragma: no cover - entrada manual da prova real
    from motor_lake.entregas import criar_estrutura_entrega
    entrega_real = criar_estrutura_entrega(
        "fontes-publicas-reais", "v1-prova-real", data=date.today())
    prova = executar_prova_fontes_publicas(entrega_real)
    print(f"fontes_ok={prova['fontes_ok']}/{prova['fontes_total']}")
    print(f"entrega={entrega_real.caminho}")
    for resultado in prova["resultados"]:
        analise = resultado.get("analise") or {}
        print(resultado["chave"], resultado["status"],
              analise.get("resultado_principal", resultado.get("erro", "")))
