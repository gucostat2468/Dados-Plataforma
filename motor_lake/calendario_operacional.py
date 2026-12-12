"""Ano letivo/safra/calendário operacional declarado.

Antes, declarar ``analise.calendario_operacional`` era ignorado em
silêncio: safra que começa em setembro era comparada por ano/mês
civil (plantio de um ano contra colheita do outro), ano letivo que
começa em fevereiro idem, e o comparativo "mesmo mês ano anterior"
misturava fases diferentes do ciclo sem ninguém ser avisado.

Agora o período próprio declarado vira coluna de verdade no
``dim_calendario``, ao lado do mês civil (nunca no lugar dele):

.. code-block:: yaml

    analise:
      calendario_operacional:
        tipo: safra              # ano_letivo | safra | operacional
        nome: Safra              # opcional; padrão pelo tipo
        inicio: "09-01"          # MM-DD, primeiro dia do ciclo
        periodos:                # na ordem do ciclo, do início em diante
          - {nome: plantio, inicio: "09-01"}
          - {nome: desenvolvimento, inicio: "11-01"}
          - {nome: colheita, inicio: "02-01"}
          - {nome: entressafra, inicio: "06-01"}

Cada período vai do seu ``inicio`` até a véspera do próximo (o
último fecha na véspera do início do ciclo seguinte), então o ciclo
inteiro é coberto sem buraco nem sobreposição por construção.
Colunas geradas: ``ano_operacional`` (ano civil em que o ciclo
começou), ``rotulo_ano_operacional`` (``2025/26`` quando o ciclo
atravessa a virada do ano civil), ``periodo_operacional``,
``numero_periodo_operacional``, ``rotulo_periodo_operacional``
(``2025/26-colheita``), ``ano_periodo_operacional_numero`` (para
ordenar o rótulo), ``dia_no_ano_operacional`` e
``dia_no_periodo_operacional``.

Comparativo justo é o do DAX gerado: mesmo período do ciclo
anterior e ano anterior até o mesmo dia do ciclo — não o mesmo mês
civil, que pode ser outra fase. Limites honestos: período
operacional não é mês civil nem trimestre; recesso/feriado/férias
só entram se declarados em ``eventos`` (o ciclo não adivinha
calendário escolar nem clima); e ``inicio``/período em 29/02
reprova, porque precisa existir todo ano.
"""
from datetime import date

TIPOS = ("ano_letivo", "safra", "operacional")
NOMES_PADRAO = {"ano_letivo": "Ano letivo", "safra": "Safra",
                "operacional": "Ano operacional"}


def declarado(projeto) -> dict | None:
    analise = (projeto or {}).get("analise")
    if not isinstance(analise, dict):
        return None
    cfg = analise.get("calendario_operacional")
    return cfg if isinstance(cfg, dict) and cfg else None


def nome_do_ciclo(cfg) -> str:
    nome = str((cfg or {}).get("nome") or "").strip()
    if nome:
        return nome
    return NOMES_PADRAO.get(str((cfg or {}).get("tipo") or ""),
                            "Ano operacional")


def _mes_dia(texto):
    mes, dia = str(texto).strip().split("-")
    return int(mes), int(dia)


def _data_no_ciclo(ano_operacional, inicio, mes_dia):
    """Data do MM-DD dentro do ciclo que começou em ano_operacional."""
    mes, dia = mes_dia
    ano = ano_operacional if (mes, dia) >= inicio else \
        ano_operacional + 1
    return date(ano, mes, dia)


def colunas_operacionais(datas, cfg):
    """DataFrame com as colunas operacionais alinhado a ``datas``."""
    import pandas as pd

    inicio = _mes_dia(cfg.get("inicio"))
    periodos = [(str(p.get("nome")), _mes_dia(p.get("inicio")))
                for p in cfg.get("periodos") or []]
    dias = pd.to_datetime(pd.Series(list(datas))).dt.normalize()
    registros = []
    for dia in dias:
        d = dia.date()
        comeco = date(d.year, inicio[0], inicio[1])
        if d < comeco:
            comeco = date(d.year - 1, inicio[0], inicio[1])
        ano_operacional = comeco.year
        rotulo_ano = str(ano_operacional) if inicio == (1, 1) else \
            f"{ano_operacional}/{str(ano_operacional + 1)[-2:]}"
        inicios = [(nome, _data_no_ciclo(ano_operacional, inicio,
                                         mes_dia))
                   for nome, mes_dia in periodos]
        numero, (periodo, comeco_periodo) = max(
            enumerate(inicios, 1),
            key=lambda item: item[1][1] if item[1][1] <= d
            else date.min)
        registros.append({
            "ano_operacional": ano_operacional,
            "rotulo_ano_operacional": rotulo_ano,
            "periodo_operacional": periodo,
            "numero_periodo_operacional": numero,
            "rotulo_periodo_operacional":
                f"{rotulo_ano}-{periodo}",
            "ano_periodo_operacional_numero":
                ano_operacional * 100 + numero,
            "dia_no_ano_operacional": (d - comeco).days + 1,
            "dia_no_periodo_operacional":
                (d - comeco_periodo).days + 1,
        })
    return pd.DataFrame(registros, index=datas.index
                        if hasattr(datas, "index") else None)
