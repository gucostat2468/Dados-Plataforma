"""Calendário fiscal 4-4-5 e semanas ISO declarados.

Antes, declarar ``analise.calendario_fiscal`` era ignorado em
silêncio: o calendário saía só com mês civil, o comparativo "mesmo
mês ano anterior" comparava meses de tamanhos e dias da semana
diferentes (fevereiro contra fevereiro, mas um com 4 fins de semana
e outro com 5) e ninguém era avisado. Semana ISO também não existia:
"semana 1" na virada do ano caía no ano errado.

Agora o declarado vira coluna de verdade no ``dim_calendario``:

.. code-block:: yaml

    analise:
      calendario_fiscal:
        tipo: 4-4-5          # 4-4-5 | 4-5-4 | 5-4-4 (semanas por
                             # período, 13 por trimestre)
        inicio: "2026-02-02" # primeiro dia do ano fiscal 2026

Cada período fiscal tem 4 ou 5 semanas inteiras (28 ou 35 dias),
sempre começando no mesmo dia da semana do ``inicio``. O ano fiscal
tem 52 semanas (364 dias) e, quando o aniversário do início pede,
53 (371 dias) para o ano não andar para trás no calendário civil —
a semana extra cai no último período. Colunas geradas:
``ano_fiscal``, ``trimestre_fiscal``, ``periodo_fiscal`` (1-12),
``semana_fiscal`` (1-53), ``semana_no_periodo``,
``rotulo_periodo_fiscal`` (``AF2026-P01``),
``ano_periodo_fiscal_numero`` (para ordenar o rótulo) e
``semanas_ano_fiscal`` (52 ou 53).

Semana ISO entra sempre (não depende de declaração): ``ano_iso``,
``semana_iso`` (1-53, semana começa na segunda e a semana 1 é a que
tem a primeira quinta do ano) e ``ano_semana_iso`` (``2026-W01``).
Na virada, 29/12 pode ser semana 1 do ano ISO seguinte — é a regra
ISO, não erro.

Limite honesto, repetido no guia: período fiscal NÃO é mês civil
(tem 28/35 dias e atravessa dois meses); comparar período fiscal com
mês civil mistura réguas. Ano fiscal de 53 semanas contra ano de 52
infla o comparativo em ~2%: use a medida de "mesmas semanas fiscais"
para o comparativo justo. Declarar 4-4-5 junto com ``ano_fiscal_fim``
(ano fiscal de mês civil) é contradição e reprova na configuração.
"""
from datetime import date, timedelta

TIPOS = ("4-4-5", "4-5-4", "5-4-4")


def declarado(projeto) -> dict | None:
    analise = (projeto or {}).get("analise")
    if not isinstance(analise, dict):
        return None
    cfg = analise.get("calendario_fiscal")
    return cfg if isinstance(cfg, dict) and cfg else None


def _inicio(cfg) -> date:
    bruto = str((cfg or {}).get("inicio") or "").strip()
    ano, mes, dia = (int(p) for p in bruto.split("-"))
    return date(ano, mes, dia)


def _padrao(cfg) -> list[int]:
    tipo = str((cfg or {}).get("tipo") or "4-4-5")
    return [int(p) for p in tipo.split("-")] * 4  # 12 períodos


def _aniversario(inicio: date, ano: int) -> date:
    try:
        return date(ano, inicio.month, inicio.day)
    except ValueError:  # 29/02 em ano não bissexto
        return date(ano, inicio.month, 28)


def inicios_anos_fiscais(cfg, ano_min: int, ano_max: int) -> dict:
    """{ano_fiscal: data do primeiro dia} cobrindo [ano_min, ano_max].

    Âncora é o ``inicio`` declarado (ano fiscal = ano civil dele).
    Cada ano seguinte começa 364 dias depois, ou 371 quando a semana
    extra deixa o início mais perto do aniversário — é o que mantém
    o ano fiscal alinhado ao civil sem andar para trás."""
    inicio = _inicio(cfg)
    inicios = {inicio.year: inicio}
    ano = inicio.year
    while ano < ano_max + 1:
        candidato = inicios[ano] + timedelta(days=364)
        aniversario = _aniversario(inicio, ano + 1)
        if abs((candidato + timedelta(days=7)) - aniversario) < \
                abs(candidato - aniversario):
            candidato += timedelta(days=7)
        inicios[ano + 1] = candidato
        ano += 1
    ano = inicio.year
    while ano > ano_min - 1:
        candidato = inicios[ano] - timedelta(days=364)
        aniversario = _aniversario(inicio, ano - 1)
        if abs((candidato - timedelta(days=7)) - aniversario) < \
                abs(candidato - aniversario):
            candidato -= timedelta(days=7)
        inicios[ano - 1] = candidato
        ano -= 1
    return inicios


def colunas_fiscais(datas, cfg):
    """DataFrame com as colunas fiscais alinhado a ``datas`` (Series)."""
    import pandas as pd

    padrao = _padrao(cfg)
    # semana fiscal (1-based) -> (período, semana no período); a
    # semana 53 cai no período 12 como semana extra
    mapa_semana = {}
    semana = 1
    for periodo, semanas in enumerate(padrao, start=1):
        for no_periodo in range(1, semanas + 1):
            mapa_semana[semana] = (periodo, no_periodo)
            semana += 1
    mapa_semana[53] = (12, padrao[-1] + 1)

    dias = pd.to_datetime(pd.Series(list(datas))).dt.normalize()
    inicios = inicios_anos_fiscais(
        cfg, int(dias.min().year) - 1, int(dias.max().year) + 1)
    ordenados = sorted(inicios.items())  # (ano_fiscal, início)

    registros = []
    for dia in dias:
        d = dia.date()
        ano_fiscal, inicio_ano = max(
            (item for item in ordenados if item[1] <= d),
            key=lambda item: item[1])
        proximo = inicios.get(ano_fiscal + 1)
        semanas_ano = ((proximo - inicio_ano).days // 7
                       if proximo else 52)
        semana_fiscal = (d - inicio_ano).days // 7 + 1
        periodo, no_periodo = mapa_semana[semana_fiscal]
        registros.append({
            "ano_fiscal": ano_fiscal,
            "trimestre_fiscal": (periodo - 1) // 3 + 1,
            "periodo_fiscal": periodo,
            "semana_fiscal": semana_fiscal,
            "semana_no_periodo": no_periodo,
            "rotulo_periodo_fiscal": f"AF{ano_fiscal}-P{periodo:02d}",
            "ano_periodo_fiscal_numero": ano_fiscal * 100 + periodo,
            "semanas_ano_fiscal": semanas_ano,
        })
    return pd.DataFrame(registros, index=datas.index
                        if hasattr(datas, "index") else None)


def colunas_iso(datas):
    """Semana ISO 8601: segunda a domingo, semana 1 tem a 1ª quinta."""
    import pandas as pd

    dias = pd.to_datetime(pd.Series(list(datas))).dt.normalize()
    iso = dias.dt.isocalendar()
    ano_iso = iso["year"].astype(int)
    semana_iso = iso["week"].astype(int)
    return pd.DataFrame({
        "ano_iso": ano_iso.values,
        "semana_iso": semana_iso.values,
        "ano_semana_iso": [f"{a}-W{s:02d}" for a, s
                           in zip(ano_iso, semana_iso)],
    }, index=datas.index if hasattr(datas, "index") else None)
