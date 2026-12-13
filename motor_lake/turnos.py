"""Turnos e escala declarados (turno noturno, 12x36, data operacional).

Antes, declarar ``analise.turnos`` era ignorado em silêncio: registro
das 02:00 caía no dia civil seguinte, partindo o turno da noite em
dois dias — o dia operacional (o dia em que o turno COMEÇOU) não
existia, a escala 12x36 de cada equipe era a mesma régua para todo
mundo e "valor por turno" saía sem medida.

Agora o declarado vira coluna e medida conferidas:

.. code-block:: yaml

    analise:
      turnos:
        coluna_hora: hora_registro   # degenerada do fato, "HH:MM"
        turnos:
          manha: {inicio: "06:00", fim: "14:00"}
          tarde: {inicio: "14:00", fim: "22:00"}
          noite: {inicio: "22:00", fim: "06:00"}  # cruza a meia-noite
        escala:
          tipo: 12x36
          ancora: "2026-01-01"       # primeiro dia de trabalho
          equipes:
            equipe_a: {deslocamento_dias: 0}
            equipe_b: {deslocamento_dias: 1}

- o fato ganha ``turno`` e ``data_operacional``: 02:00 do dia 10 no
  turno da noite (22:00–06:00) pertence ao dia operacional 09, o dia
  em que o turno começou — sem isso a madrugada infla o dia seguinte
  e esvazia o dia do turno;
- o calendário ganha ``escala_<equipe>`` (trabalha/folga) pela régua
  declarada: 12x36 alterna dia sim/dia não a partir da âncora (cada
  equipe com seu deslocamento), 5x2 é segunda a sexta e 6x1 folga
  um dia a cada sete;
- o dicionário DAX ganha medida por turno declarado.

Limites honestos: turno é régua declarada do projeto — horário fora
de qualquer turno declarado sai como "Fora de turno", nunca é
chutado para o turno mais perto; escala é o padrão declarado, não o
ponto real (troca de plantão/falta não está aqui); e a data
operacional não muda a data civil do fato, ela mora ao lado dela.
"""
import re
from datetime import date, timedelta

ESCALAS = {"12x36": 2, "6x1": 7, "5x2": 7}
_HORA = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def turnos_declarados(projeto) -> dict | None:
    analise = (projeto or {}).get("analise")
    if not isinstance(analise, dict):
        return None
    turnos = analise.get("turnos")
    return turnos if isinstance(turnos, dict) else None


def _minutos(hora) -> int | None:
    casamento = _HORA.match(str(hora or "").strip())
    if not casamento:
        return None
    return int(casamento.group(1)) * 60 + int(casamento.group(2))


def intervalos(cfg) -> list:
    """[(nome, inicio_min, fim_min, cruza_meia_noite)] declarados."""
    saida = []
    turnos = cfg.get("turnos") if isinstance(cfg, dict) else None
    if not isinstance(turnos, dict):
        return saida
    for nome, turno in turnos.items():
        turno = turno if isinstance(turno, dict) else {}
        inicio, fim = _minutos(turno.get("inicio")), \
            _minutos(turno.get("fim"))
        if inicio is None or fim is None or inicio == fim:
            continue
        saida.append((str(nome), inicio, fim, fim < inicio))
    return saida


def classificar(hora, cfg):
    """(turno, deslocamento_dias_da_data_operacional).

    Hora fora de turno declarado: ("Fora de turno", 0) — nunca o
    turno mais perto por adivinhação. Madrugada de turno que cruza a
    meia-noite desloca -1: pertence ao dia em que o turno começou."""
    minutos = _minutos(hora)
    if minutos is None:
        # aceita "2026-01-10 02:30:00" / "02:30:00" pegando o HH:MM
        casamento = re.search(r"(?<![0-9])([01]\d|2[0-3]):([0-5]\d)(?![0-9])",
                              str(hora or ""))
        if not casamento:
            return "Fora de turno", 0
        minutos = int(casamento.group(1)) * 60 + int(casamento.group(2))
    for nome, inicio, fim, cruza in intervalos(cfg):
        if cruza:
            if minutos >= inicio:
                return nome, 0
            if minutos < fim:
                return nome, -1
        elif inicio <= minutos < fim:
            return nome, 0
    return "Fora de turno", 0


def aplicar_no_fato(fato, cfg):
    """Acrescenta turno/data_operacional ao fato (cópia devolvida)."""
    import pandas as pd

    coluna_hora = (cfg or {}).get("coluna_hora")
    if not coluna_hora or coluna_hora not in fato.columns \
            or "data" not in fato.columns:
        return fato
    fato = fato.copy()
    classificados = [classificar(hora, cfg)
                     for hora in fato[coluna_hora]]
    fato["turno"] = [nome for nome, _ in classificados]
    datas = pd.to_datetime(fato["data"], errors="coerce")
    fato["data_operacional"] = [
        (data + timedelta(days=deslocamento))
        if pd.notna(data) else data
        for data, (_, deslocamento) in zip(datas, classificados)]
    return fato


def colunas_escala(datas, cfg) -> dict:
    """{escala_<equipe>: Series bool trabalha} pela régua declarada."""
    import pandas as pd

    escala = (cfg or {}).get("escala")
    if not isinstance(escala, dict):
        return {}
    tipo = str(escala.get("tipo") or "")
    equipes = escala.get("equipes")
    if tipo not in ESCALAS or not isinstance(equipes, dict):
        return {}
    try:
        ancora = date.fromisoformat(str(escala.get("ancora")))
    except ValueError:
        return {}
    dias = pd.to_datetime(pd.Series(list(datas))).dt.normalize()
    saida = {}
    for equipe, cfg_equipe in equipes.items():
        deslocamento = (cfg_equipe or {}).get("deslocamento_dias", 0) \
            if isinstance(cfg_equipe, dict) else 0
        if not isinstance(deslocamento, int) \
                or isinstance(deslocamento, bool):
            deslocamento = 0
        if tipo == "12x36":
            trabalha = [((dia.date() - ancora).days
                         + deslocamento) % 2 == 0 for dia in dias]
        elif tipo == "6x1":
            trabalha = [((dia.date() - ancora).days
                         + deslocamento) % 7 != 6 for dia in dias]
        else:  # 5x2: segunda a sexta, deslocamento gira a semana
            trabalha = [((dia.day_of_week + deslocamento) % 7) < 5
                        for dia in dias]
        saida[f"escala_{equipe}"] = pd.Series(
            trabalha, index=dias.index, dtype=bool)
    return saida
