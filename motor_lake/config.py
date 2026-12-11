"""Leitura e validação de config/projetos.yaml."""
from pathlib import Path

import yaml

ARQUIVO_PADRAO = Path("config/projetos.yaml")
MEDIDAS_RELATORIO = {"soma", "media", "minimo", "maximo", "contagem", "distintos", "percentual"}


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
    projetos = yaml.safe_load(p.read_text(encoding="utf-8-sig")) or {}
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
        if not t.get("chave"):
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
    from transformacao.eventos import carregar_feriados_br, mesclar_eventos

    def _ler(caminho):
        p = Path(caminho)
        if not p.is_absolute():
            p = Path(raiz_projeto) / p
        if not p.exists():
            return []
        return yaml.safe_load(p.read_text(encoding="utf-8")) or []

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
        return mesclar_eventos(base, ev_cfg.get("eventos") or [],
                               remover=ev_cfg.get("remover") or [])
    return []


def zona_de(valor, zonas) -> str:
    if valor is None or not zonas:
        return ""
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return ""
    faixas = zonas.get("faixas") or []
    for f in faixas:
        if v <= float(f["ate"]):
            return str(f["rotulo"])
    return str(faixas[-1]["rotulo"]) if faixas else ""
