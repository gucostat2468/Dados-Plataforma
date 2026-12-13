"""Semana de trabalho customizada declarada.

Antes, ``analise.semana_trabalho`` era ignorado em silêncio: dia útil
era sempre segunda a sexta — operação de segunda a quinta (semana de
4 dias), varejo que trabalha sábado, ou semana domingo a quinta
comparava "por dia útil" com a régua errada, sem erro nenhum.

Agora os dias de trabalho são declarados:

.. code-block:: yaml

    analise:
      semana_trabalho:
        dias_uteis: [seg, ter, qua, qui]   # ou [1, 2, 3, 4];
                                           # 1=segunda ... 7=domingo

O calendário ganha ``dia_trabalho`` (dia da semana declarado) e
``dia_util`` passa a ser dia de trabalho fora de feriado — inclusive
no dia útil local dos calendários regionais. ``fim_de_semana``
continua sendo o civil (sábado/domingo): são réguas diferentes e o
guia nomeia as duas. As medidas DAX "em dias úteis"/"por dia útil"
já leem ``dia_util``, então seguem a semana declarada, e a descrição
delas nomeia os dias declarados em vez de "segunda a sexta".

Declarar segunda a sexta reprova (é o padrão; declaração inútil
esconde que ninguém conferiu a régua), assim como dia repetido,
desconhecido ou semana sem nenhum dia de trabalho. Sete dias é
aceito (operação contínua): dia útil vira "todo dia fora de
feriado", nomeado no guia.

Semana por região/equipe (rodada 88): réguas diferentes no mesmo
projeto — ``eventos.regionais.<slug>.semana_trabalho`` (SP trabalha
sábado) vira ``dia_trabalho_<slug>`` e o ``dia_util_<slug>`` segue a
régua regional fora do feriado local; ``analise.semana_trabalho.
equipes.<slug>`` (varejo × escritório) vira
``dia_trabalho_equipe_<slug>``/``dia_util_equipe_<slug>`` fora do
feriado nacional. Régua regional/de equipe igual à global reprova
(declaração inútil esconde que ninguém conferiu a régua dela).

Semana composta (rodada 94): ``analise.semana_trabalho.compostas.
<slug>: {regiao, equipe, escala}`` combina as réguas que já existem
— dia de trabalho da equipe (ou da região, ou o global), fora do
feriado local da região (que já soma o nacional) e, com ``escala``,
só no dia de trabalho da escala de turno declarada. Vira
``dia_util_composto_<slug>``: varejo de SP em escala 12x36 não
comparava por dia útil com nenhuma coluna existente (a regional
ignorava a escala, a da equipe ignorava o feriado local e a escala
ignorava os dois).
"""
import unicodedata

NOMES = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado",
         "domingo")
_ABREVIACOES = {"seg": 1, "ter": 2, "qua": 3, "qui": 4, "sex": 5,
                "sab": 6, "dom": 7}


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto)
                   if not unicodedata.combining(c))


def numero_do_dia(valor) -> int | None:
    """'seg'/'segunda'/'segunda-feira'/1 -> 1..7 (1=segunda)."""
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor if 1 <= valor <= 7 else None
    if not isinstance(valor, str):
        return None
    texto = _sem_acento(valor.strip().casefold())
    texto = texto.removesuffix("-feira").strip()
    if texto in _ABREVIACOES:
        return _ABREVIACOES[texto]
    for numero, nome in enumerate(NOMES, start=1):
        if texto == _sem_acento(nome):
            return numero
    return None


def declarado(projeto) -> dict | None:
    analise = (projeto or {}).get("analise")
    if not isinstance(analise, dict):
        return None
    cfg = analise.get("semana_trabalho")
    return cfg if isinstance(cfg, dict) and cfg else None


def dias_declarados(cfg) -> list[int]:
    """Dias de trabalho declarados, ordenados (1=segunda..7=domingo).

    Inválido devolve [] — quem valida é o validador de configuração;
    aqui nada é adivinhado."""
    if not isinstance(cfg, dict):
        return []
    dias = cfg.get("dias_uteis")
    if not isinstance(dias, list):
        return []
    numeros = [numero_do_dia(d) for d in dias]
    if any(n is None for n in numeros) \
            or len(set(numeros)) != len(numeros):
        return []
    return sorted(numeros)


def rotulo_dias(dias) -> str:
    """[1,2,3,4] -> 'segunda, terça, quarta e quinta'."""
    nomes = [NOMES[d - 1] for d in dias
             if isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= 7]
    if not nomes:
        return ""
    if len(nomes) == 1:
        return nomes[0]
    return ", ".join(nomes[:-1]) + " e " + nomes[-1]


def equipes_declaradas(projeto) -> dict:
    """{slug: dias} das equipes declaradas (inválido fica fora)."""
    cfg = declarado(projeto) or {}
    equipes = cfg.get("equipes")
    if not isinstance(equipes, dict):
        return {}
    saida = {}
    for slug, cfg_equipe in equipes.items():
        dias = dias_declarados(cfg_equipe)
        if dias:
            saida[str(slug)] = dias
    return saida


def semanas_regionais_declaradas(projeto) -> dict:
    """{slug: dias} da semana regional declarada em eventos.regionais."""
    eventos = (projeto or {}).get("eventos")
    regionais = eventos.get("regionais") \
        if isinstance(eventos, dict) else None
    if not isinstance(regionais, dict):
        return {}
    saida = {}
    for slug, cfg_regiao in regionais.items():
        if isinstance(cfg_regiao, dict):
            dias = dias_declarados(cfg_regiao.get("semana_trabalho"))
            if dias:
                saida[str(slug)] = dias
    return saida


def compostas_declaradas(projeto) -> dict:
    """{slug: {regiao?, equipe?, escala?}} das réguas compostas."""
    cfg = declarado(projeto) or {}
    compostas = cfg.get("compostas")
    if not isinstance(compostas, dict):
        return {}
    saida = {}
    for slug, cfg_composta in compostas.items():
        if not isinstance(cfg_composta, dict):
            continue
        componentes = {campo: str(cfg_composta[campo])
                       for campo in ("regiao", "equipe", "escala")
                       if cfg_composta.get(campo)}
        if len(componentes) >= 2:
            saida[str(slug)] = componentes
    return saida
