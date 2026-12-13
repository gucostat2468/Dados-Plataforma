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
  data_observada       {mes, dia, quando_sabado, quando_domingo}
                       feriado fixo observado em dia útil: caindo no
                       sábado/domingo, vale na sexta anterior ou na
                       segunda seguinte (ou "manter" = no dia mesmo);
                       ex.: 07/09 sábado -> sexta 06/09. A data civil
                       NÃO vira feriado junto: quem para é o dia
                       observado, e é ele que sai do dia útil/DAX.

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

ARQUIVO = Path(__file__).resolve().parents[1] / "regras" / "eventos.yaml"
ARQUIVO_FERIADOS_BR = Path(__file__).resolve().parents[1] / "regras" / "feriados_br.yaml"
DIAS_SEMANA = {"segunda": 0, "terca": 1, "terça": 1, "quarta": 2, "quinta": 3,
               "sexta": 4, "sabado": 5, "sábado": 5, "domingo": 6}
TIPOS_EVENTO = {"sazonal", "promocional", "campanha", "feriado", "calendario"}
TIPOS_REGRA = {"mes_inteiro", "intervalo_anual", "data_fixa_anual",
               "dia_da_semana_do_mes", "apos", "pascoa",
               "ultimo_dia_util_mes", "datas_fixas", "data_observada"}
# Campos de cada regra: campo fora da lista é erro de digitação quase
# certo ("deslocamento_dia" sem o s fazia a Sexta Santa cair no
# domingo de Páscoa em silêncio) — reprova nomeando o campo.
CAMPOS_REGRA = {
    "mes_inteiro": {"tipo", "mes"},
    "intervalo_anual": {"tipo", "inicio", "fim"},
    "data_fixa_anual": {"tipo", "mes", "dia"},
    "dia_da_semana_do_mes": {"tipo", "mes", "dia_semana",
                             "ocorrencia", "deslocamento_dias"},
    "apos": {"tipo", "base", "dias"},
    "pascoa": {"tipo", "deslocamento_dias"},
    "ultimo_dia_util_mes": {"tipo", "mes"},
    "datas_fixas": {"tipo", "inicio", "fim"},
    "data_observada": {"tipo", "mes", "dia", "quando_sabado",
                       "quando_domingo"},
}
# (sábado, domingo) -> dias de deslocamento de cada declaração
DESLOCAMENTOS_OBSERVADO = {"sexta_anterior": (-1, -2),
                           "segunda_seguinte": (2, 1), "manter": (0, 0)}


def carregar(caminho=ARQUIVO):
    from motor_lake.yaml_seguro import carregar_yaml
    return carregar_yaml(caminho, padrao=[])


def carregar_feriados_br(caminho=ARQUIVO_FERIADOS_BR):
    """Feriados nacionais declarativos, no mesmo formato de evento."""
    return carregar(caminho)


PAISES_FERIADOS = {"BR": "feriados_br.yaml", "US": "feriados_us.yaml",
                   "ES": "feriados_es.yaml"}


def carregar_feriados_pais(pais):
    """Feriados nacionais do país declarado (BR/US/ES)."""
    arquivo = PAISES_FERIADOS.get(str(pais or "").upper())
    if not arquivo:
        raise ValueError(
            f"feriados_pais {pais!r} sem calendário nacional "
            f"(disponíveis: {sorted(PAISES_FERIADOS)}); declare os feriados "
            "como eventos do projeto")
    return carregar(ARQUIVO_FERIADOS_BR.parent / arquivo)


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
    """None quando não existe (5ª segunda de um mês com só 4): nesse ano o
    evento simplesmente não ocorre, em vez de derrubar a rodada."""
    dias = [date(ano, mes, d) for d in range(1, calendar.monthrange(ano, mes)[1] + 1)
            if date(ano, mes, d).weekday() == dia_semana]
    indice = ocorrencia if ocorrencia < 0 else ocorrencia - 1
    return dias[indice] if -len(dias) <= indice < len(dias) else None


def _dia_no_ano(ano, mes, dia):
    """29/02 em ano comum: None (só ocorre em ano bissexto)."""
    if mes == 2 and dia == 29 and not calendar.isleap(ano):
        return None
    return date(ano, mes, dia)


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
        # ponta em 29/02 ajusta para 28/02 no ano comum: o intervalo não some
        inicio = _dia_no_ano(ano, mi, di) or date(ano, 2, 28)
        ano_fim = ano + (1 if (mf, df) < (mi, di) else 0)  # cruza o ano
        fim = _dia_no_ano(ano_fim, mf, df) or date(ano_fim, 2, 28)
        return inicio, fim
    if tipo == "data_fixa_anual":
        dia = _dia_no_ano(ano, int(regra["mes"]), int(regra["dia"]))
        return (dia, dia) if dia else None
    if tipo == "dia_da_semana_do_mes":
        dia = _enesimo_dia_semana(ano, int(regra["mes"]),
                                  DIAS_SEMANA[str(regra["dia_semana"]).lower()],
                                  int(regra["ocorrencia"]))
        if dia is None:
            return None
        dia += timedelta(days=int(regra.get("deslocamento_dias", 0)))
        return dia, dia
    if tipo == "apos":
        base = _ocorrencia_no_ano(regra["base"], ano)
        if base is None:
            return None
        inicio, fim = base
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
    if tipo == "data_observada":
        dia = _dia_no_ano(ano, int(regra["mes"]), int(regra["dia"]))
        if dia is None:  # 29/02 em ano comum
            return None
        # sábado=5, domingo=6: o observado pode cruzar o ano
        # (01/01 sábado -> sexta 31/12 do ano anterior); quem chama
        # já olha os anos vizinhos, então a data não some
        if dia.weekday() >= 5:
            campo = ("quando_sabado" if dia.weekday() == 5
                     else "quando_domingo")
            dia += timedelta(days=DESLOCAMENTOS_OBSERVADO[
                str(regra.get(campo) or "manter")][dia.weekday() - 5])
        return dia, dia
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
            ocorrencia = _ocorrencia_no_ano(regra, ano)
            if ocorrencia is None:  # 29/02 em ano comum, 5ª ocorrência ausente
                continue
            inicio, fim = ocorrencia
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
    for campo in regra:
        if campo not in CAMPOS_REGRA[tipo]:
            problemas.append(
                f"{nome}: {caminho}.{campo} é campo desconhecido "
                f"na regra '{tipo}' (use "
                f"{sorted(CAMPOS_REGRA[tipo] - {'tipo'})}); como "
                "está, ele seria ignorado e a data sairia errada "
                "em silêncio")
    if tipo == "data_observada":
        sabado = regra.get("quando_sabado")
        domingo = regra.get("quando_domingo")
        for campo, valor in (("quando_sabado", sabado),
                             ("quando_domingo", domingo)):
            if valor is not None and valor not in \
                    DESLOCAMENTOS_OBSERVADO:
                problemas.append(
                    f"{nome}: {caminho}.{campo} precisa ser "
                    "sexta_anterior, segunda_seguinte ou manter "
                    f"(veio {valor!r})")
                return
        if sabado is None and domingo is None:
            problemas.append(
                f"{nome}: regra 'data_observada' sem "
                "quando_sabado/quando_domingo é só uma data fixa "
                "— declare o deslocamento do fim de semana ou "
                "use data_fixa_anual")
            return
        if sabado == "manter" and domingo == "manter":
            problemas.append(
                f"{nome}: data_observada com manter nos dois dias "
                "não observa nada — use data_fixa_anual ou "
                "declare sexta_anterior/segunda_seguinte")
            return
    if tipo == "apos":
        if "base" not in regra:
            problemas.append(f"{nome}: regra 'apos' precisa declarar 'base'")
        else:
            _validar_regra(nome, regra["base"], problemas, f"{caminho}.base")
        dias = regra.get("dias", 0)
        if not isinstance(dias, int) or isinstance(dias, bool) or abs(dias) > 366:
            problemas.append(f"{nome}: {caminho}.dias precisa ser inteiro "
                             "entre -366 e 366")
        return
    if tipo == "dia_da_semana_do_mes":
        ocorrencia = regra.get("ocorrencia")
        if ocorrencia not in (1, 2, 3, 4, 5, -1) or isinstance(ocorrencia, bool):
            problemas.append(
                f"{nome}: ocorrencia precisa ser 1-5 ou -1 (última); veio "
                f"{ocorrencia!r} (0 e -2 eram aceitos em silêncio com outro "
                "significado)")
            return
    deslocamento = regra.get("deslocamento_dias", 0)
    if not isinstance(deslocamento, int) or isinstance(deslocamento, bool) \
            or abs(deslocamento) > 366:
        problemas.append(f"{nome}: deslocamento_dias precisa ser inteiro "
                         "entre -366 e 366")
        return
    try:
        # Anos de prova: bissexto e comum. 29/02 e 5ª ocorrência podem não
        # existir num deles (ocorrência None) sem a regra ser impossível.
        # faixa larga: 5ª segunda de fevereiro só existe em ano bissexto
        # começando na segunda (2016, 2044...) — provar em 3 anos reprovaria
        # regra legítima, só rara
        ocorrencias = [_ocorrencia_no_ano(regra, ano)
                       for ano in range(2016, 2045)]
        if all(o is None for o in ocorrencias):
            problemas.append(f"{nome}: a regra nunca ocorre nos anos de prova")
        elif any(o is not None and o[1] < o[0] for o in ocorrencias):
            problemas.append(f"{nome}: a data final vem antes da inicial")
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
        for campo in e:
            if campo not in ("evento", "tipo", "prioridade", "regra",
                             "janela", "vigencia", "excecoes",
                             "descricao"):
                problemas.append(
                    f"{nome}: campo '{campo}' desconhecido no "
                    "evento (use evento, tipo, prioridade, regra, "
                    "janela, vigencia, excecoes, descricao); como "
                    "está, ele seria ignorado em silêncio")
        for campo in ["evento", "tipo", "prioridade", "regra"]:
            if e.get(campo) in (None, ""):
                problemas.append(f"{nome}: campo '{campo}' vazio")
        if e.get("tipo") and e["tipo"] not in TIPOS_EVENTO:
            problemas.append(f"{nome}: tipo '{e['tipo']}' inválido (use {sorted(TIPOS_EVENTO)})")
        if e.get("prioridade") is not None and (
                not isinstance(e["prioridade"], int)
                or isinstance(e["prioridade"], bool)):
            problemas.append(f"{nome}: prioridade precisa ser um número inteiro")
        janela = e.get("janela") or {}
        if not isinstance(janela, dict):
            problemas.append(f"{nome}: janela precisa ser um mapa "
                             "{dias_antes, dias_depois}")
            janela = {}
        for campo in ("dias_antes", "dias_depois"):
            valor = janela.get(campo, 0)
            if not isinstance(valor, int) or isinstance(valor, bool) \
                    or not 0 <= valor <= 366:
                problemas.append(f"{nome}: janela.{campo} precisa ser inteiro "
                                 "entre 0 e 366")
        vigencia = e.get("vigencia") or {}
        if not isinstance(vigencia, dict):
            problemas.append(f"{nome}: vigencia precisa ser um mapa {{de, ate}}")
            vigencia = {}
        de, ate = vigencia.get("de"), vigencia.get("ate")
        for campo, valor in (("de", de), ("ate", ate)):
            if valor is not None and (not isinstance(valor, int)
                                      or isinstance(valor, bool)
                                      or not 1900 <= valor <= 2200):
                problemas.append(f"{nome}: vigencia.{campo} precisa ser um "
                                 f"ano (inteiro), veio {valor!r}")
        if isinstance(de, int) and isinstance(ate, int) and de > ate:
            problemas.append(f"{nome}: vigencia.de maior que vigencia.ate")
        excecoes = e.get("excecoes") or {}
        if isinstance(excecoes, list):
            if not all(isinstance(a, int) and not isinstance(a, bool)
                       for a in excecoes):
                problemas.append(f"{nome}: excecoes como lista precisa ser "
                                 "de anos (inteiros)")
        elif isinstance(excecoes, dict):
            for ano, substituta in excecoes.items():
                try:
                    int(ano)
                except (TypeError, ValueError):
                    problemas.append(f"{nome}: excecoes tem ano inválido {ano!r}")
                    continue
                if substituta is None:
                    continue
                try:
                    inicio, fim = _data(substituta[0]), _data(substituta[1])
                    if fim < inicio:
                        problemas.append(f"{nome}: exceção de {ano} termina "
                                         "antes de começar")
                except (TypeError, ValueError, IndexError, KeyError):
                    problemas.append(
                        f"{nome}: exceção de {ano} precisa ser "
                        "[data_inicio, data_fim] (ex.: [\"2027-11-26\", "
                        f"\"2027-11-26\"]), veio {substituta!r}")
        else:
            problemas.append(f"{nome}: excecoes precisa ser mapa ano -> "
                             "[inicio, fim] ou lista de anos")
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
    """True se a data cai em algum feriado declarado (com janela zerada).

    Olha também o ano anterior e o seguinte: feriado/intervalo que cruza
    o ano (24/12 a 02/01) começa no ano anterior — só olhar o ano do dia
    dizia que 01/01 não era feriado.
    """
    return any(inicio <= dia <= fim
               for f in feriados
               for inicio, fim in calcular_ocorrencias(
                   {**f, "janela": {}}, dia.year - 1, dia.year + 1))
