"""Criptografia em repouso declarada (SSE/KMS) no espelho e na fonte.

Antes, declarar criptografia era ignorado em silêncio nos dois lados:
o espelho subia com o padrão do bucket (que pode ser nenhum) achando
que estava com a chave KMS da empresa, e a fonte baixava objeto sem
conferir se ele estava criptografado como declarado. Sem permissão na
chave, o erro saía cru do provedor no meio da rodada.

Agora o declarado é aplicado e conferido objeto a objeto:

.. code-block:: yaml

    # espelho (DATALAKE_NUVEM no .env continua sendo o endereço)
    nuvem:
      criptografia:
        modo: kms                 # provedor (SSE do provedor) | kms
        chave_env: AWS_KMS_KEY_ID # NOME da variável; o id da chave
                                  # mora no .env, nunca credencial
                                  # no YAML

    fontes:
      arquivo_nuvem:
        tipo: nuvem
        endereco: s3://bucket/entrada/vendas.csv
        criptografia: {modo: kms, chave_env: AWS_KMS_KEY_ID}

No espelho, cada objeto (inclusive o manifesto) sobe pedindo a
criptografia declarada e a conferência relê os metadados: provedor
que ignorar o pedido não troca o manifesto e a versão anterior
continua valendo. Na fonte, objeto com criptografia diferente da
declarada não substitui a foto boa. ``modo: provedor`` é o SSE
gerenciado pelo provedor (AES256 no S3; no Azure, a criptografia
padrão da conta) e não pede chave; ``modo: kms`` pede a chave do
cliente (KMS no S3, encryption scope/CMK no Azure) e a credencial do
ambiente precisa de permissão nela (kms:GenerateDataKey/Encrypt para
subir, kms:Decrypt para baixar) — sem permissão, o erro nomeia a
chave e a permissão que falta, em linguagem simples.

Limite honesto: isto é criptografia em repouso no bucket. Não
substitui mascaramento LGPD nos artefatos nem controle de quem pode
ler o bucket — quem tem a chave e acesso ao objeto lê o conteúdo.
"""
import os
import re

MODOS = ("provedor", "kms")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]*$")


class ErroCriptografia(Exception):
    """Criptografia declarada não pôde ser aplicada/conferida."""


def criptografia_do_espelho(projeto) -> dict | None:
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("criptografia")
    return cfg if isinstance(cfg, dict) and cfg else None


def criptografia_da_fonte(fonte) -> dict | None:
    cfg = (fonte or {}).get("criptografia")
    return cfg if isinstance(cfg, dict) and cfg else None


def resolver(cfg, contexto: str) -> dict:
    """Declarado -> {modo, chave_id}; chave só pelo ambiente.

    ``contexto`` nomeia onde foi declarado (espelho/fonte) para o erro
    apontar o lugar certo. Id de chave ausente no ambiente é erro
    claro ANTES de subir/baixar qualquer coisa."""
    from motor_lake.nuvem import _env

    cfg = cfg or {}
    modo = cfg.get("modo") or "provedor"
    if modo not in MODOS:
        raise ErroCriptografia(
            f"{contexto}: modo de criptografia {modo!r} desconhecido "
            "(use provedor ou kms); nada foi enviado nem baixado")
    if modo == "provedor":
        return {"modo": "provedor", "chave_id": None,
                "chave_env": None}
    chave_env = str(cfg.get("chave_env") or "").strip()
    if not _ENV.match(chave_env):
        raise ErroCriptografia(
            f"{contexto}: modo kms pede chave_env com o NOME da "
            "variável no .env que guarda o id da chave (ex.: "
            "AWS_KMS_KEY_ID); credencial/id não vão no YAML")
    chave_id = _env(chave_env) or os.getenv(chave_env)
    if not chave_id:
        raise ErroCriptografia(
            f"{contexto}: a variável {chave_env} não está definida no "
            ".env/ambiente com o id da chave KMS; nada foi enviado nem "
            "baixado (defina a chave ou declare modo: provedor)")
    return {"modo": "kms", "chave_id": chave_id, "chave_env": chave_env}


def confere(declarada: dict, encontrada: dict | None) -> bool:
    """O objeto está criptografado como declarado?

    Declarado provedor aceita kms (mais forte que o pedido); declarado
    kms exige kms — e, quando o provedor informa o id da chave, exige
    a mesma chave declarada."""
    if not encontrada:
        return False
    modo_encontrado = encontrada.get("modo")
    if declarada["modo"] == "provedor":
        return modo_encontrado in ("provedor", "kms")
    if modo_encontrado != "kms":
        return False
    chave_encontrada = encontrada.get("chave_id")
    return not chave_encontrada or \
        chave_encontrada == declarada.get("chave_id")


def descrever(encontrada: dict | None) -> str:
    if not encontrada or encontrada.get("modo") in (None, "nenhuma"):
        return "sem criptografia em repouso"
    if encontrada["modo"] == "kms":
        return "criptografia KMS (chave do cliente)"
    return "criptografia do provedor (SSE gerenciado)"
