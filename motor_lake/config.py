"""Leitura e validação de config/projetos.yaml."""
from pathlib import Path


ARQUIVO_PADRAO = Path("config/projetos.yaml")
MEDIDAS_RELATORIO = {"soma", "media", "minimo", "maximo", "contagem", "distintos", "percentual"}

# Regional do projeto (opcional): projeto em outro país/idioma declara
#   regional: {idioma: en, moeda: USD, formato_data: MDY}
# Sem declarar, vale o padrão histórico brasileiro (pt-BR, R$, dia/mês).
# A narrativa dos relatórios continua em português; o que o regional muda
# é a LEITURA dos dados (data/número), o símbolo da moeda e o calendário.
MOEDAS = {"BRL": "R$", "USD": "US$", "EUR": "€", "GBP": "£", "JPY": "¥",
          "ARS": "$", "MXN": "$", "CLP": "$", "COP": "$", "PEN": "S/"}
IDIOMAS = {"pt-BR", "pt", "en", "es"}


def regional(projeto) -> dict:
    bloco = (projeto or {}).get("regional")
    return bloco if isinstance(bloco, dict) else {}


def simbolo_moeda(projeto) -> str:
    return MOEDAS.get(str(regional(projeto).get("moeda") or "BRL").strip().upper(), "R$")


# Símbolo vigente na rodada: as funções de formatação (relatório, painel,
# Excel) são chamadas de dezenas de lugares sem o projeto na mão. O
# ContextVar é definido no início da rodada e não vaza entre projetos
# rodando em contextos diferentes.
import contextvars as _contextvars

_SIMBOLO_ATUAL = _contextvars.ContextVar("simbolo_moeda", default="R$")


def definir_moeda_atual(projeto):
    return _SIMBOLO_ATUAL.set(simbolo_moeda(projeto))


def simbolo_atual() -> str:
    return _SIMBOLO_ATUAL.get()


def _lista(v) -> list:
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def carregar(caminho=ARQUIVO_PADRAO, validar=True) -> dict:
    """Lê projetos.yaml e valida a entrada antes de qualquer execução.

    Configuração inválida falha aqui, em segundos, apontando o campo exato
    (ver motor_lake/validacao_config.py), em vez de quebrar no meio da esteira.
    """
    p = Path(caminho)
    if not p.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {p}")
    from motor_lake.yaml_seguro import carregar_yaml
    projetos = carregar_yaml(p, padrao={})
    if validar:
        from motor_lake.validacao_config import garantir, validar_projetos
        garantir(str(p), validar_projetos(projetos))
    return projetos


def linhas_do_arquivo(caminho=ARQUIVO_PADRAO) -> tuple[dict, set]:
    p = Path(caminho)
    linhas, repetidas = {}, set()
    if not p.exists():
        return linhas, repetidas
    for idx, txt in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
        if txt and not txt.startswith((" ", "#", "-")) and ":" in txt:
            chave = txt.split(":", 1)[0].strip()
            if chave in linhas:
                repetidas.add(chave)
            linhas[chave] = idx
    return linhas, repetidas


def verificar(nome, projeto, raiz_projeto, linhas=None, repetidas=None) -> list[str]:
    problemas = []
    if repetidas and nome in repetidas:
        problemas.append(f"Projeto '{nome}' declarado mais de uma vez no YAML.")
    if not isinstance(projeto, dict) or not projeto.get("tabelas"):
        problemas.append(f"Projeto '{nome}' precisa declarar pelo menos uma tabela em 'tabelas'.")
        return problemas
    for nt, t in projeto["tabelas"].items():
        if not isinstance(t, dict) or not t.get("colunas"):
            problemas.append(f"Tabela '{nt}' sem 'colunas'.")
        if not isinstance(t, dict) or not t.get("chave"):
            problemas.append(f"Tabela '{nt}' sem 'chave'.")
    return problemas


def normalizar_medidas(medidas) -> dict:
    if not medidas:
        return {}
    if isinstance(medidas, dict):
        return dict(medidas)
    return {m: "soma" for m in _lista(medidas)}


def carregar_eventos(projeto, raiz_projeto) -> list:
    """Eventos do projeto, com herança de calendário (Fase 4).

    Formatos aceitos em 'eventos' no projetos.yaml:
      eventos: regras/eventos.yaml            -> arquivo de eventos
      eventos: [ {...}, {...} ]               -> lista inline
      eventos:                                -> herda e sobrescreve
        herdar: regras/eventos.yaml           # conjunto global/domínio
        feriados_br: true                     # soma feriados nacionais
        remover: [Black November]             # tira eventos herdados
        eventos: [ {...} ]                    # sobrescreve pelo nome / adiciona
    """
    from transformacao.eventos import (carregar_feriados_br,
                                       carregar_feriados_pais, mesclar_eventos)

    def _ler(caminho):
        p = Path(caminho)
        if not p.is_absolute():
            p = Path(raiz_projeto) / p
        if not p.exists():
            # caminho digitado errado NÃO pode virar "sem eventos" em silêncio:
            # o calendário sairia sem feriado/evento e ninguém perceberia
            raise FileNotFoundError(
                f"Arquivo de eventos não encontrado: {p} "
                "(confira o caminho em 'eventos'/'herdar' no projetos.yaml)")
        from motor_lake.yaml_seguro import carregar_yaml
        return carregar_yaml(p, padrao=[])

    ev_cfg = projeto.get("eventos")
    if not ev_cfg:
        return []
    if isinstance(ev_cfg, list):
        return ev_cfg
    if isinstance(ev_cfg, str):
        return _ler(ev_cfg)
    if isinstance(ev_cfg, dict):
        base = _ler(ev_cfg["herdar"]) if ev_cfg.get("herdar") else []
        if ev_cfg.get("feriados_br"):
            base = mesclar_eventos(base, carregar_feriados_br())
        if ev_cfg.get("feriados_pais"):
            base = mesclar_eventos(
                base, carregar_feriados_pais(ev_cfg["feriados_pais"]))
        return mesclar_eventos(base, ev_cfg.get("eventos") or [],
                               remover=ev_cfg.get("remover") or [])
    return []



def regionais_declarados(projeto) -> dict:
    eventos = (projeto or {}).get("eventos")
    if not isinstance(eventos, dict):
        return {}
    regionais = eventos.get("regionais")
    return regionais if isinstance(regionais, dict) else {}


def carregar_eventos_regionais(projeto, raiz_projeto) -> dict:
    """Calendário por região: {slug: eventos completos da região}.

    Antes, feriado municipal/estadual só entrava misturado no
    calendário único do projeto: dia útil de São Paulo e do Rio eram
    a mesma coluna, e o comparativo por dia útil local saía errado
    para quem tinha feriado local. Agora cada região declarada em
    ``eventos.regionais`` soma os feriados locais sobre a base do
    projeto (herança + feriados nacionais) e ganha colunas próprias
    no calendário (``feriado_<slug>``, ``dia_util_<slug>``)."""
    regionais = regionais_declarados(projeto)
    if not regionais:
        return {}
    from transformacao.eventos import mesclar_eventos

    base = carregar_eventos(projeto, raiz_projeto)
    saida = {}
    for slug, cfg in regionais.items():
        cfg = cfg if isinstance(cfg, dict) else {}
        locais = []
        for feriado in cfg.get("feriados") or []:
            if isinstance(feriado, dict):
                # feriado local declarado sem tipo/prioridade: é
                # feriado por definição do bloco
                locais.append({"tipo": "feriado", "prioridade": 5,
                               **feriado})
        saida[str(slug)] = mesclar_eventos(
            base, locais, remover=cfg.get("remover") or [])
    return saida

def zona_de(valor, zonas) -> str:
    if valor is None or not zonas:
        return ""
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return ""
    if v != v or v in (float("inf"), float("-inf")):
        return ""
    faixas = zonas.get("faixas") or []
    for f in faixas:
        if v <= float(f["ate"]):
            return str(f["rotulo"])
    return str(faixas[-1]["rotulo"]) if faixas else ""
