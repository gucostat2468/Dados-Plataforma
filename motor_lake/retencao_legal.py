"""Object Lock/legal hold declarado na fonte e no espelho em nuvem.

Antes, declarar retenção legal era ignorado em silêncio nos dois lados:
a fonte baixava objeto achando que ele estava sob legal hold (podendo
ser apagado na origem no dia seguinte, sem a foto ter proteção nenhuma
declarada de verdade) e o espelho subia sem trava — a limpeza de
versões antigas podia apagar justamente a versão que a retenção legal
mandava guardar, sem auditoria do motivo.

Agora o declarado é aplicado/conferido objeto a objeto:

.. code-block:: yaml

    # espelho (DATALAKE_NUVEM no .env continua sendo o endereço)
    nuvem:
      retencao_legal: {modo: conformidade, dias: 365}
      # ou {modo: legal_hold} | {modo: governanca, ate: 2030-01-01}

    fontes:
      arquivo_nuvem:
        tipo: nuvem
        endereco: s3://bucket/entrada/vendas.csv
        retencao_legal: {modo: legal_hold}

Modos, em linguagem simples: ``legal_hold`` é a trava jurídica sem
prazo (só sai quando alguém com permissão tira a trava de propósito);
``governanca`` guarda até a data/prazo, mas quem tem permissão
especial consegue apagar antes; ``conformidade`` guarda até a
data/prazo e ninguém apaga antes — nem a conta dona do bucket.
Object Lock precisa estar ligado na criação do bucket (S3) / política
de imutabilidade no container (Azure): bucket sem trava reprova com
erro claro, sem trocar manifesto nem foto boa. A limpeza do espelho
nunca apaga objeto sob retenção legal vigente: ele fica, nomeado na
auditoria da limpeza. E a retenção local do Bronze acumulado também
não apaga foto de fonte com retenção legal declarada.

Limite honesto: a trava vale no bucket. A cópia local no Bronze/
Silver/Gold continua apagável por quem tem acesso ao disco — retenção
legal de verdade pede também controle de acesso local.
"""
from datetime import datetime, timedelta, timezone

MODOS = ("legal_hold", "governanca", "conformidade")
_MODO_PROVEDOR = {"governanca": "GOVERNANCE", "conformidade": "COMPLIANCE"}


class ErroRetencaoLegal(Exception):
    """Retenção legal declarada não pôde ser aplicada/conferida."""


def retencao_legal_do_espelho(projeto) -> dict | None:
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("retencao_legal")
    return cfg if isinstance(cfg, dict) and cfg else None


def retencao_legal_da_fonte(fonte) -> dict | None:
    cfg = (fonte or {}).get("retencao_legal")
    return cfg if isinstance(cfg, dict) and cfg else None


def resolver(cfg, contexto: str, agora=None) -> dict:
    """Declarado -> {modo, ate (datetime|None), dias}.

    ``dias`` vira data a partir de agora (cada publicação renova o
    prazo daquela versão); ``ate`` é data fixa declarada."""
    cfg = cfg or {}
    modo = cfg.get("modo") or "legal_hold"
    if modo not in MODOS:
        raise ErroRetencaoLegal(
            f"{contexto}: modo de retenção legal {modo!r} desconhecido "
            "(use legal_hold, governanca ou conformidade); nada foi "
            "enviado nem baixado")
    agora = agora or datetime.now(timezone.utc)
    if modo == "legal_hold":
        return {"modo": modo, "ate": None, "dias": None}
    ate_bruto = cfg.get("ate")
    dias = cfg.get("dias")
    if ate_bruto:
        try:
            ate = datetime.fromisoformat(str(ate_bruto))
        except ValueError as erro:
            raise ErroRetencaoLegal(
                f"{contexto}: retencao_legal.ate precisa ser data "
                f"AAAA-MM-DD (veio {ate_bruto!r})") from erro
        if ate.tzinfo is None:
            ate = ate.replace(tzinfo=timezone.utc)
        return {"modo": modo, "ate": ate, "dias": dias}
    if not isinstance(dias, int) or isinstance(dias, bool) or dias <= 0:
        raise ErroRetencaoLegal(
            f"{contexto}: modo {modo} pede dias (inteiro positivo) ou "
            "ate (data AAAA-MM-DD) — retenção sem prazo declarado não "
            "trava nada")
    return {"modo": modo, "ate": agora + timedelta(days=dias),
            "dias": dias}


def confere(declarada: dict, encontrada: dict | None) -> bool:
    """O objeto está sob a retenção legal declarada?

    ``encontrada``: {legal_hold: bool, modo: GOVERNANCE|COMPLIANCE|None,
    ate: datetime|None}. Conformidade declarada exige conformidade no
    objeto (governança é mais fraca: permissão especial apaga);
    governança declarada aceita conformidade (mais forte). Prazo do
    objeto precisa alcançar o declarado."""
    if not encontrada:
        return False
    if declarada["modo"] == "legal_hold":
        return bool(encontrada.get("legal_hold"))
    modo_encontrado = str(encontrada.get("modo") or "").upper()
    if declarada["modo"] == "conformidade" \
            and modo_encontrado != "COMPLIANCE":
        return False
    if declarada["modo"] == "governanca" \
            and modo_encontrado not in ("GOVERNANCE", "COMPLIANCE"):
        return False
    ate_encontrado = encontrada.get("ate")
    if ate_encontrado is None:
        return False
    if ate_encontrado.tzinfo is None:
        ate_encontrado = ate_encontrado.replace(tzinfo=timezone.utc)
    # tolerância de 1 dia: 'dias' é resolvido na publicação e relido
    # depois; o que importa é o prazo não ficar curto de verdade
    return ate_encontrado >= declarada["ate"] - timedelta(days=1)


def vigente(encontrada: dict | None, agora=None) -> bool:
    """Objeto sob retenção legal agora (limpeza nunca apaga)."""
    if not encontrada:
        return False
    if encontrada.get("legal_hold"):
        return True
    ate = encontrada.get("ate")
    if ate is None or not encontrada.get("modo"):
        return False
    if ate.tzinfo is None:
        ate = ate.replace(tzinfo=timezone.utc)
    return ate > (agora or datetime.now(timezone.utc))


def descrever(encontrada: dict | None) -> str:
    if not encontrada or (not encontrada.get("legal_hold")
                          and not encontrada.get("modo")):
        return "sem retenção legal (Object Lock desligado no objeto)"
    partes = []
    if encontrada.get("legal_hold"):
        partes.append("legal hold ligado")
    if encontrada.get("modo"):
        ate = encontrada.get("ate")
        partes.append(
            f"Object Lock {str(encontrada['modo']).lower()}"
            + (f" até {ate.date().isoformat()}" if ate else ""))
    return " e ".join(partes)


def registro(declarada: dict) -> dict:
    """Registro para manifesto/linhagem (sem credencial nenhuma)."""
    return {"modo": declarada["modo"],
            "ate": declarada["ate"].date().isoformat()
            if declarada.get("ate") else None,
            "dias": declarada.get("dias")}
