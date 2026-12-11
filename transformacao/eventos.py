"""
Motor de regras de eventos de negócio, genérico e declarativo (Fase 4).

A regra fica na configuração (regras/eventos.yaml ou lista inline do
projeto), nunca no código: projeto novo ou evento novo é configuração +
teste, sem cirurgia no motor. Tipos de regra suportados:

  mes_inteiro          {mes}                                  ex.: Black November
  intervalo_anual      {inicio: "12-15", fim: "12-25"}        pode cruzar o ano
  data_fixa_anual      {mes, dia}                             ex.: feriado 07/09
  dia_da_semana_do_mes {mes, dia_semana, ocorrencia}          ex.: Dia das Mães
                       ocorrencia -1 = última do mês; deslocamento_dias opcional
  apos                 {base: <regra>, dias: N}               ex.: Black Friday =
                       sexta após a 4ª quinta de novembro (base + 1 dia)
  pascoa               {deslocamento_dias}                    Carnaval -47, Sexta
                       Santa -2, Corpus Christi +60 (computus gregoriano)
  ultimo_dia_util_mes  {mes}                                  fechamento contábil
  datas_fixas          {inicio: "2026-06-10", fim: "..."}     ação pontual

Cada evento aceita ainda:
  janela:   {dias_antes, dias_depois}   janela de análise ao redor do evento
  vigencia: {de: 2024, ate: 2030}       anos em que a regra vale (histórico
                                        respeita a regra da época)
  excecoes: {2027: ["2027-11-26", "2027-11-26"]}  ocorrência substituída
            num ano específico; ou lista de anos para pular o ano.

Calendários por projeto/domínio: um projeto pode herdar um arquivo de
eventos e sobrescrever/remover eventos pelo nome (ver
motor_lake.config.carregar_eventos). Feriados nacionais declarativos em
regras/feriados_br.yaml, carregáveis com carregar_feriados_br().
"""

import calendar
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import yaml

ARQUIVO = Path(__file__).resolve().parents[1] / "regras" / "eventos.yaml"
ARQUIVO_FERIADOS_BR = Path(__file__).resolve().parents[1] / "regras" / "feriados_br.yaml"
DIAS_SEMANA = {"segunda": 0, "terca": 1, "terça": 1, "quarta": 2, "quinta": 3,
               "sexta": 4, "sabado": 5, "sábado": 5, "domingo": 6}
TIPOS_EVENTO = {"sazonal", "promocional", "campanha", "feriado", "calendario"}
TIPOS_REGRA = {"mes_inteiro", "intervalo_anual", "data_fixa_anual",
               "dia_da_semana_do_mes", "apos", "pascoa",
               "ultimo_dia_util_mes", "datas_fixas"}


def carregar(caminho=ARQUIVO):
    return yaml.safe_load(Path(caminho).read_text(encoding="utf-8")) or []


def carregar_feriados_br(caminho=ARQUIVO_FERIADOS_BR):
    """Feriados nacionais declarativos, no mesmo formato de evento."""
    return carregar(caminho)


def mesclar_eventos(base, sobrescritas=None, remover=None):
    """Herança de calendário: sobrescreve pelo nome, remove pelo nome.

    O conjunto global é a base; o projeto declara só o que muda. A ordem
    final é a da base (com substituições no lugar) + eventos novos no fim.
    """
    remover = set(remover or [])
    resultado = {e["evento"]: e for e in base if e.get("evento") not in remover}
    for evento in sobrescritas or []:
        if evento.get("evento") not in remover:
            resultado[evento["evento"]] = evento
    return list(resultado.values())


def _pascoa(ano):
    """Domingo de Páscoa pelo computus gregoriano (algoritmo de Meeus)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(ano, mes, dia)


def _enesimo_dia_semana(ano, mes, dia_semana, ocorrencia):
    dias = [date(ano, mes, d) for d in range(1, calendar.monthrange(ano, mes)[1] + 1)
            if date(ano, mes, d).weekday() == dia_semana]
    return dias[ocorrencia if ocorrencia < 0 else ocorrencia - 1]


def _data(valor):
    return valor if isinstance(valor, date) else date.fromisoformat(str(valor))


def _ocorrencia_no_ano(regra, ano):
    """(inicio, fim) da regra naquele ano, sem janela/vigência/exceção."""
    tipo = regra["tipo"]
    if tipo == "mes_inteiro":
        mes = int(regra["mes"])
        return date(ano, mes, 1), date(ano, mes, calendar.monthrange(ano, mes)[1])
    if tipo == "intervalo_anual":
        mi, di = map(int, str(regra["inicio"]).split("-"))
        mf, df = map(int, str(regra["fim"]).split("-"))
        inicio = date(ano, mi, di)
        fim = date(ano + (1 if (mf, df) < (mi, di) else 0), mf, df)  # cruza o ano
        return inicio, fim
    if tipo == "data_fixa_anual":
        dia = date(ano, int(regra["mes"]), int(regra["dia"]))
        return dia, dia
    if tipo == "dia_da_semana_do_mes":
        dia = _enesimo_dia_semana(ano, int(regra["mes"]),
                                  DIAS_SEMANA[str(regra["dia_semana"]).lower()],
                                  int(regra["ocorrencia"]))
        dia += timedelta(days=int(regra.get("deslocamento_dias", 0)))
        return dia, dia
    if tipo == "apos":
        inicio, fim = _ocorrencia_no_ano(regra["base"], ano)
        desloc = timedelta(days=int(regra.get("dias", 0)))
        return inicio + desloc, fim + desloc
    if tipo == "pascoa":
        dia = _pascoa(ano) + timedelta(days=int(regra.get("deslocamento_dias", 0)))
        return dia, dia
    if tipo == "ultimo_dia_util_mes":
        mes = int(regra["mes"])
        dia = date(ano, mes, calendar.monthrange(ano, mes)[1])
        while dia.weekday() >= 5:
            dia -= timedelta(days=1)
        return dia, dia
    if tipo == "datas_fixas":
        return _data(regra["inicio"]), _data(regra["fim"])
    raise ValueError(f"tipo de regra desconhecido: {tipo!r}")


def _vigente(evento, ano):
    vigencia = evento.get("vigencia") or {}
    de, ate = vigencia.get("de"), vigencia.get("ate")
    return (de is None or ano >= int(de)) and (ate is None or ano <= int(ate))


def calcular_ocorrencias(evento, ano_inicio, ano_fim):
    """Lista de (inicio, fim) do evento em cada ano, já com a janela aplicada."""
    regra, janela = evento["regra"], evento.get("janela") or {}
    antes = timedelta(days=int(janela.get("dias_antes", 0)))
    depois = timedelta(days=int(janela.get("dias_depois", 0)))
    excecoes = evento.get("excecoes") or {}
    if isinstance(excecoes, list):  # lista de anos = pular esses anos
        excecoes = {int(a): None for a in excecoes}
    else:
        excecoes = {int(a): v for a, v in excecoes.items()}

    ocorrencias = []
    for ano in range(ano_inicio, ano_fim + 1):
        if not _vigente(evento, ano):
            continue
        if regra["tipo"] == "datas_fixas" and _data(regra["inicio"]).year != ano:
            continue
        if ano in excecoes:
            substituta = excecoes[ano]
            if substituta is None:
                continue
            inicio, fim = _data(substituta[0]), _data(substituta[1])
        else:
            inicio, fim = _ocorrencia_no_ano(regra, ano)
        ocorrencias.append((inicio - antes, fim + depois))
    return ocorrencias


def _validar_regra(nome, regra, problemas, caminho="regra"):
    if not isinstance(regra, dict):
        problemas.append(f"{nome}: {caminho} precisa ser um mapa")
        return
    tipo = regra.get("tipo")
    if tipo not in TIPOS_REGRA:
        problemas.append(f"{nome}: tipo de regra '{tipo}' inválido (use {sorted(TIPOS_REGRA)})")
        return
    if tipo == "apos":
        if "base" not in regra:
            problemas.append(f"{nome}: regra 'apos' precisa declarar 'base'")
        else:
            _validar_regra(nome, regra["base"], problemas, f"{caminho}.base")
        return
    try:
        # Anos de prova incluem bissexto e não bissexto: pega 29/02 e afins.
        for ano in (2023, 2024):
            inicio, fim = _ocorrencia_no_ano(regra, ano)
            if fim < inicio:
                problemas.append(f"{nome}: a data final vem antes da inicial")
                break
    except (KeyError, ValueError, TypeError, IndexError) as erro:
        problemas.append(f"{nome}: regra incompleta ou impossível ({erro})")


def verificar(eventos):
    """Devolve a lista de problemas da configuração (vazia = tudo certo)."""
    problemas, nomes = [], []
    if not isinstance(eventos, list):
        return ["eventos precisa ser uma lista"]
    for e in eventos:
        if not isinstance(e, dict):
            problemas.append("evento precisa ser um mapa de configurações")
            continue
        nome = e.get("evento", "?")
        nomes.append(nome)
        for campo in ["evento", "tipo", "prioridade", "regra"]:
            if e.get(campo) in (None, ""):
                problemas.append(f"{nome}: campo '{campo}' vazio")
        if e.get("tipo") and e["tipo"] not in TIPOS_EVENTO:
            problemas.append(f"{nome}: tipo '{e['tipo']}' inválido (use {sorted(TIPOS_EVENTO)})")
        if e.get("prioridade") is not None and not isinstance(e["prioridade"], int):
            problemas.append(f"{nome}: prioridade precisa ser um número inteiro")
        janela = e.get("janela") or {}
        for campo in ("dias_antes", "dias_depois"):
            valor = janela.get(campo, 0)
            if not isinstance(valor, int) or isinstance(valor, bool) or valor < 0:
                problemas.append(f"{nome}: janela.{campo} precisa ser inteiro >= 0")
        vigencia = e.get("vigencia") or {}
        de, ate = vigencia.get("de"), vigencia.get("ate")
        if de is not None and ate is not None and int(de) > int(ate):
            problemas.append(f"{nome}: vigencia.de maior que vigencia.ate")
        if e.get("regra"):
            _validar_regra(nome, e["regra"], problemas)
    for repetido in {n for n in nomes if nomes.count(n) > 1}:
        problemas.append(f"evento repetido: {repetido}")
    return problemas


def tabela_de_ocorrencias(eventos, ano_inicio, ano_fim):
    linhas = []
    for e in eventos:
        for inicio, fim in calcular_ocorrencias(e, ano_inicio, ano_fim):
            linhas.append({"evento": e["evento"], "tipo_evento": e["tipo"],
                           "prioridade": int(e["prioridade"]),
                           "ano": inicio.year, "data_inicio": inicio, "data_fim": fim})
    return pd.DataFrame(linhas, columns=["evento", "tipo_evento", "prioridade",
                                         "ano", "data_inicio", "data_fim"])


def eh_feriado(dia, feriados):
    """True se a data cai em algum feriado declarado (com janela zerada)."""
    return any(inicio <= dia <= fim
               for f in feriados
               for inicio, fim in calcular_ocorrencias(f, dia.year, dia.year))
