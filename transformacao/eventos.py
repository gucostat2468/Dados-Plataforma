"""
Calcula as datas dos eventos de negócio (regras/eventos.yaml) para cada ano.

A regra fica no arquivo de configuração, e não no código: para criar ou mudar
um evento, ninguém precisa programar. Este módulo:
  1. confere se a configuração está correta (campos, tipos, datas possíveis);
  2. calcula as datas de cada evento em cada ano do período;
  3. devolve uma tabela de ocorrências (evento, ano, início, fim).
"""

import calendar
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

ARQUIVO = Path(__file__).resolve().parents[1] / "regras" / "eventos.yaml"
DIAS_SEMANA = {"segunda": 0, "terca": 1, "terça": 1, "quarta": 2, "quinta": 3,
               "sexta": 4, "sabado": 5, "sábado": 5, "domingo": 6}
TIPOS_EVENTO = {"sazonal", "promocional", "campanha"}
TIPOS_REGRA = {"mes_inteiro", "intervalo_anual", "dia_da_semana_do_mes", "datas_fixas"}


def carregar(caminho=ARQUIVO):
    return yaml.safe_load(Path(caminho).read_text(encoding="utf-8")) or []


def verificar(eventos):
    """Devolve a lista de problemas da configuração (vazia = tudo certo)."""
    problemas, nomes = [], []
    for e in eventos:
        nome = e.get("evento", "?")
        nomes.append(nome)
        for campo in ["evento", "tipo", "prioridade", "regra"]:
            if e.get(campo) in (None, ""):
                problemas.append(f"{nome}: campo '{campo}' vazio")
        if e.get("tipo") and e["tipo"] not in TIPOS_EVENTO:
            problemas.append(f"{nome}: tipo '{e['tipo']}' inválido (use {sorted(TIPOS_EVENTO)})")
        regra = e.get("regra") or {}
        tipo = regra.get("tipo")
        if tipo not in TIPOS_REGRA:
            problemas.append(f"{nome}: tipo de regra '{tipo}' inválido (use {sorted(TIPOS_REGRA)})")
            continue
        try:
            for ocorrencia in calcular_ocorrencias(e, 2024, 2024) if tipo != "datas_fixas" else [_datas_fixas(regra)]:
                if ocorrencia[1] < ocorrencia[0]:
                    problemas.append(f"{nome}: a data final vem antes da inicial")
        except (KeyError, ValueError, TypeError) as erro:
            problemas.append(f"{nome}: regra incompleta ou impossível ({erro})")
    for repetido in {n for n in nomes if nomes.count(n) > 1}:
        problemas.append(f"evento repetido: {repetido}")
    return problemas


def _enesimo_dia_semana(ano, mes, dia_semana, ocorrencia):
    """Ex.: 4ª sexta de novembro. ocorrencia = -1 devolve a última do mês."""
    dias = [date(ano, mes, d) for d in range(1, calendar.monthrange(ano, mes)[1] + 1)
            if date(ano, mes, d).weekday() == dia_semana]
    return dias[ocorrencia if ocorrencia < 0 else ocorrencia - 1]


def _datas_fixas(regra):
    inicio, fim = regra["inicio"], regra["fim"]
    inicio = inicio if isinstance(inicio, date) else date.fromisoformat(str(inicio))
    fim = fim if isinstance(fim, date) else date.fromisoformat(str(fim))
    return inicio, fim


def calcular_ocorrencias(evento, ano_inicio, ano_fim):
    """Lista de (inicio, fim) do evento em cada ano do intervalo."""
    regra, janela = evento["regra"], evento.get("janela") or {}
    antes, depois = timedelta(days=janela.get("dias_antes", 0)), timedelta(days=janela.get("dias_depois", 0))
    tipo = regra["tipo"]

    if tipo == "datas_fixas":
        inicio, fim = _datas_fixas(regra)
        return [(inicio - antes, fim + depois)] if ano_inicio <= inicio.year <= ano_fim else []

    ocorrencias = []
    for ano in range(ano_inicio, ano_fim + 1):
        if tipo == "mes_inteiro":
            mes = int(regra["mes"])
            inicio, fim = date(ano, mes, 1), date(ano, mes, calendar.monthrange(ano, mes)[1])
        elif tipo == "intervalo_anual":
            mi, di = map(int, str(regra["inicio"]).split("-"))
            mf, df = map(int, str(regra["fim"]).split("-"))
            inicio, fim = date(ano, mi, di), date(ano, mf, df)
        else:  # dia_da_semana_do_mes
            dia = _enesimo_dia_semana(ano, int(regra["mes"]), DIAS_SEMANA[str(regra["dia_semana"]).lower()],
                                      int(regra["ocorrencia"]))
            inicio = fim = dia + timedelta(days=int(regra.get("deslocamento_dias", 0)))
        ocorrencias.append((inicio - antes, fim + depois))
    return ocorrencias


def tabela_de_ocorrencias(eventos, ano_inicio, ano_fim):
    linhas = []
    for e in eventos:
        for inicio, fim in calcular_ocorrencias(e, ano_inicio, ano_fim):
            linhas.append({"evento": e["evento"], "tipo_evento": e["tipo"], "prioridade": int(e["prioridade"]),
                           "ano": inicio.year, "data_inicio": inicio, "data_fim": fim})
    return pd.DataFrame(linhas, columns=["evento", "tipo_evento", "prioridade", "ano", "data_inicio", "data_fim"])
