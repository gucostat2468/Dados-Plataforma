"""Assinatura/atestação declarada do manifesto do espelho na nuvem.

Antes, ``nuvem.assinatura`` era campo desconhecido: o ``_manifesto.json``
tinha hash de cada arquivo, mas nada provava que o próprio manifesto
não foi adulterado — quem tem escrita no bucket trocava o ponteiro
para uma versão velha/adulterada (com hashes coerentes com ela) e a
publicação seguinte confiava no manifesto anterior para rollback e
limpeza, apagando justamente as versões boas.

Agora a assinatura é declarada e a chave mora só no ambiente:

.. code-block:: yaml

    nuvem:
      assinatura:
        algoritmo: hmac_sha256
        chave_env: DATALAKE_ASSINATURA_CHAVE  # NOME da variável;
                                              # a chave mora no .env
        # rotação: verifica a anterior, assina sempre com a atual
        # chave_env_anterior: DATALAKE_ASSINATURA_CHAVE_ANTIGA
        # adoção: só na primeira publicação depois de declarar
        # aceitar_anterior_sem_assinatura: true

Cada manifesto publicado ganha ``assinatura: {algoritmo, chave_env,
valor}`` — HMAC-SHA256 sobre o manifesto inteiro (versão, arquivos e
hashes, anterior, criptografia/retenção/arquivamento/replicação),
menos o próprio campo. Antes de publicar por cima, o manifesto
anterior é verificado: assinatura ausente/inválida para a publicação
nomeando a adulteração possível, sem trocar manifesto e sem apagar
versão nenhuma. A restauração (time travel) também verifica a
vigente e assina o manifesto novo.

Assinatura assimétrica (rodada 87): ``algoritmo: ed25519`` com par
de chaves só no ambiente — a privada assina, a pública verifica:

.. code-block:: yaml

    nuvem:
      assinatura:
        algoritmo: ed25519
        chave_privada_env: DATALAKE_ASSINATURA_PRIVADA
        chave_publica_env: DATALAKE_ASSINATURA_PUBLICA
        # rotação: verifica a pública anterior, assina com o par atual
        # chave_publica_env_anterior: DATALAKE_ASSINATURA_PUBLICA_ANTIGA

Gere o par uma vez (``motor_lake.assinatura.gerar_par_chaves()``) e
guarde os dois PEM no ``.env`` (quebras de linha podem ir como
``\n`` literal). Quem só confere (auditor, outro time) recebe só a
pública: verifica sem poder assinar. O manifesto registra algoritmo,
nomes das variáveis e a impressão digital da pública — nunca a
privada. Par trocado (pública de outro par) reprova antes de subir
arquivo. Pede o pacote ``cryptography`` (requirements-fontes.txt).

Rotação automática (rodada 93, só HMAC): ``rotacao: {intervalo_dias:
90, janela_sobreposicao_dias: 14}`` — a chave de assinatura de cada
época é derivada da chave-mestra do ambiente (HMAC da mestra com o
número da época), então a rotação acontece sozinha a cada intervalo
sem trocar variável no .env. O manifesto registra época, intervalo,
janela e a próxima rotação; manifesto antigo continua **verificável**
pela época registrada (leitura/auditoria), mas como base de
publicação nova a época anterior só é aceita dentro da janela de
sobreposição — fora dela a publicação para nomeando a janela
vencida, em vez de confiar para sempre numa chave aposentada.
``chave_env_anterior`` (rotação manual) junto da automática reprova:
duas réguas de rotação ao mesmo tempo escondem qual vale.

Rotação assistida Ed25519 (rodada 98): ``rotacao`` com ed25519 não
deriva par novo de chave-mestra (isso destruiria o sentido do par:
quem deriva assina) — ela **assiste** a troca manual. O manifesto
registra época (mesma régua de calendário), intervalo, janela e a
próxima rotação, junto da impressão digital da pública que assinou.
Época vencida com o **mesmo par** sai como ``rotacao_devida`` e a
publicação avisa nomeando o passo (gerar par novo com
``gerar_par_chaves()``, guardar no ambiente e declarar a pública
antiga em ``chave_publica_env_anterior``). Manifesto antigo continua
verificável pela pública anterior declarada, qualquer que seja a
idade (leitura/auditoria); como base de publicação nova, época
anterior com par já trocado só vale dentro da janela de
sobreposição — fora dela a publicação para, como no HMAC.

Prazo de graça da rotação assistida (rodada 103):
``rotacao: {intervalo_dias: 90, janela_sobreposicao_dias: 14,
prazo_graca_dias: 30}`` — época vencida com o mesmo par avisa
``rotacao_devida_na_graca`` nomeando a data limite; passada a graça
sem trocar o par, a publicação **para** nomeando o passo (aviso
eterno vira paisagem e o mesmo par assinaria para sempre). Sem
``prazo_graca_dias`` declarado, o aviso continua sem prazo, como
antes. Manifesto antigo continua verificável em qualquer idade,
inclusive depois da graça — graça barra publicar com par vencido,
não ler/auditar. No HMAC automático não há troca manual pendente,
então declarar graça lá reprova.

Graça com legal hold no manifesto antigo (rodada 108): sincronizar
bidirecional e replicar objetos re-assinavam o manifesto novo sem
conferir a graça — fora dela, trocavam o manifesto antigo (inclusive
sob retenção legal) assinando com o par vencido. Agora toda
re-assinatura confere graça/janela antes de copiar. E manifesto
retido por anos atravessa várias rotações:
``chaves_publicas_env_anteriores: [ENV_2024, ENV_2025]`` declara as
públicas históricas SÓ para verificação (leitura/auditoria do retido
em qualquer idade); elas nunca assinam nem viram base de publicação
nova fora da janela.

Limite honesto: HMAC prova que quem escreveu o manifesto tinha a
chave — não é assinatura pública de terceiro nem prova quem foi.
Quem tem a chave e escrita no bucket assina manifesto adulterado;
proteja a chave como credencial e o bucket com política própria.
Com Ed25519, quem tem a privada + escrita assina adulteração; a
vantagem é verificar sem segredo.
"""
import base64
import hashlib
import hmac
import json
import os
import re
from datetime import date, datetime, timedelta, timezone

ALGORITMOS = ("hmac_sha256", "ed25519")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]*$")
TAMANHO_MINIMO_CHAVE = 32


class ErroAssinatura(Exception):
    """Assinatura declarada não pôde ser aplicada/conferida."""


def assinatura_do_espelho(projeto) -> dict | None:
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("assinatura")
    return cfg if isinstance(cfg, dict) and cfg else None


def _chave_do_ambiente(chave_env: str, contexto: str) -> bytes:
    from motor_lake.nuvem import _env
    valor = _env(chave_env) or os.getenv(chave_env)
    if not valor:
        raise ErroAssinatura(
            f"{contexto}: a variável {chave_env} não está definida no "
            ".env/ambiente com a chave de assinatura do manifesto; "
            "nada foi publicado nem apagado (a chave mora só no "
            "ambiente, nunca no YAML)")
    if len(valor) < TAMANHO_MINIMO_CHAVE:
        raise ErroAssinatura(
            f"{contexto}: a chave em {chave_env} é curta demais "
            f"(mínimo {TAMANHO_MINIMO_CHAVE} caracteres) para assinar "
            "o manifesto; gere uma chave longa e aleatória — nada "
            "foi publicado nem apagado")
    return valor.encode("utf-8")


def _texto_do_ambiente(chave_env: str, contexto: str) -> str:
    from motor_lake.nuvem import _env
    valor = _env(chave_env) or os.getenv(chave_env)
    if not valor:
        raise ErroAssinatura(
            f"{contexto}: a variável {chave_env} não está definida no "
            ".env/ambiente com a chave de assinatura do manifesto; "
            "nada foi publicado nem apagado (a chave mora só no "
            "ambiente, nunca no YAML)")
    # PEM guardado no .env com \n literal volta a ser PEM de verdade
    return valor.replace("\\n", "\n").strip()


def _ed25519():
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey, Ed25519PublicKey)
    except ImportError as erro:
        raise ErroAssinatura(
            "assinatura ed25519 pede o pacote cryptography: "
            "pip install cryptography (está no "
            "requirements-fontes.txt); nada foi publicado") from erro
    return Ed25519PrivateKey, Ed25519PublicKey


def gerar_par_chaves() -> tuple[str, str]:
    """Par Ed25519 novo (privada_pem, publica_pem) para o .env."""
    from cryptography.hazmat.primitives import serialization
    privada_cls, _ = _ed25519()
    privada = privada_cls.generate()
    pem_privada = privada.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()).decode("utf-8")
    pem_publica = privada.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo).decode("utf-8")
    return pem_privada, pem_publica


def _carregar_privada(texto: str, chave_env: str, contexto: str):
    privada_cls, _ = _ed25519()
    try:
        if "PRIVATE KEY" in texto:
            from cryptography.hazmat.primitives import serialization
            chave = serialization.load_pem_private_key(
                texto.encode("utf-8"), password=None)
            if not isinstance(chave, privada_cls):
                raise ValueError("não é Ed25519")
            return chave
        bruto = base64.b64decode(texto, validate=True)
        return privada_cls.from_private_bytes(bruto)
    except Exception as erro:
        raise ErroAssinatura(
            f"{contexto}: a chave privada em {chave_env} não é uma "
            "chave Ed25519 válida (PEM PKCS8 ou base64 dos 32 bytes); "
            "nada foi publicado nem apagado") from erro


def _carregar_publica(texto: str, chave_env: str, contexto: str):
    _, publica_cls = _ed25519()
    try:
        if "PUBLIC KEY" in texto:
            from cryptography.hazmat.primitives import serialization
            chave = serialization.load_pem_public_key(
                texto.encode("utf-8"))
            if not isinstance(chave, publica_cls):
                raise ValueError("não é Ed25519")
            return chave
        bruto = base64.b64decode(texto, validate=True)
        return publica_cls.from_public_bytes(bruto)
    except Exception as erro:
        raise ErroAssinatura(
            f"{contexto}: a chave pública em {chave_env} não é uma "
            "chave Ed25519 válida (PEM ou base64 dos 32 bytes); "
            "nada foi publicado nem apagado") from erro


def _impressao_digital(publica) -> str:
    from cryptography.hazmat.primitives import serialization
    bruto = publica.public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(bruto).hexdigest()[:16]


def _nome_env(cfg, campo, contexto, obrigatorio=True):
    nome = str(cfg.get(campo) or "").strip()
    if not nome and not obrigatorio:
        return None
    if not _ENV.match(nome):
        raise ErroAssinatura(
            f"{contexto}: assinatura pede {campo} com o NOME da "
            "variável no .env que guarda a chave (ex.: "
            "DATALAKE_ASSINATURA_PRIVADA); a chave não vai no YAML")
    return nome


def _epoca_de(quando: date, intervalo_dias: int) -> int:
    return (quando - date(1970, 1, 1)).days // intervalo_dias


def _inicio_epoca(epoca: int, intervalo_dias: int) -> date:
    return date(1970, 1, 1) + timedelta(days=epoca * intervalo_dias)


def _chave_da_epoca(mestra: bytes, epoca: int) -> bytes:
    return hmac.new(mestra,
                    f"rotacao-automatica:{epoca}".encode("utf-8"),
                    hashlib.sha256).digest()


def _rotacao_declarada(cfg, contexto: str,
                       algoritmo: str = "hmac_sha256") -> dict | None:
    rotacao = (cfg or {}).get("rotacao")
    if rotacao is None:
        return None
    if not isinstance(rotacao, dict) or not rotacao:
        raise ErroAssinatura(
            f"{contexto}: rotacao pede {{intervalo_dias: 90, "
            "janela_sobreposicao_dias: 14, prazo_graca_dias: 30}; "
            "nada foi publicado")
    for chave in rotacao:
        if chave not in ("intervalo_dias",
                         "janela_sobreposicao_dias",
                         "prazo_graca_dias"):
            raise ErroAssinatura(
                f"{contexto}: rotacao.{chave} campo desconhecido "
                "(use intervalo_dias, janela_sobreposicao_dias, "
                "prazo_graca_dias); nada foi publicado")
    intervalo = rotacao.get("intervalo_dias")
    janela = rotacao.get("janela_sobreposicao_dias", 0)
    if not isinstance(intervalo, int) or isinstance(intervalo, bool) \
            or not 1 <= intervalo <= 3650:
        raise ErroAssinatura(
            f"{contexto}: rotacao.intervalo_dias inteiro de 1 a "
            f"3650 (veio {intervalo!r}); nada foi publicado")
    if not isinstance(janela, int) or isinstance(janela, bool) \
            or not 0 <= janela <= intervalo:
        raise ErroAssinatura(
            f"{contexto}: rotacao.janela_sobreposicao_dias inteiro "
            f"de 0 até o intervalo ({intervalo}; veio {janela!r}) "
            "— janela maior que o intervalo aceitaria chave "
            "aposentada para sempre; nada foi publicado")
    graca = rotacao.get("prazo_graca_dias")
    if graca is not None:
        if algoritmo != "ed25519":
            raise ErroAssinatura(
                f"{contexto}: rotacao.prazo_graca_dias é da rotação "
                "assistida Ed25519 (troca manual do par com prazo); "
                "no HMAC a rotação é automática e não há troca "
                "pendente para dar graça — nada foi publicado")
        if not isinstance(graca, int) or isinstance(graca, bool) \
                or not 0 <= graca <= intervalo:
            raise ErroAssinatura(
                f"{contexto}: rotacao.prazo_graca_dias inteiro de "
                f"0 até o intervalo ({intervalo}; veio {graca!r}) "
                "— graça maior que o intervalo empurraria a troca "
                "para a época seguinte e o mesmo par assinaria "
                "duas épocas; nada foi publicado")
    return {"intervalo_dias": intervalo,
            "janela_sobreposicao_dias": janela,
            "prazo_graca_dias": graca}


def resolver(cfg, contexto: str, exigir_privada: bool = True,
             agora=None) -> dict:
    """Declarado -> chaves resolvidas do ambiente.

    A chave em si nunca volta para manifesto, resultado ou log: só o
    nome da variável (e, no Ed25519, a impressão digital da pública)
    é registrado. ``exigir_privada=False`` é a verificação só com a
    pública (auditor sem segredo)."""
    cfg = cfg or {}
    algoritmo = cfg.get("algoritmo") or "hmac_sha256"
    if algoritmo not in ALGORITMOS:
        raise ErroAssinatura(
            f"{contexto}: algoritmo de assinatura {algoritmo!r} "
            "desconhecido (use hmac_sha256 ou ed25519); nada foi "
            "publicado")
    base = {"algoritmo": algoritmo,
            "aceitar_anterior_sem_assinatura":
                cfg.get("aceitar_anterior_sem_assinatura") is True,
            "chave_env": None, "chave": None,
            "chave_env_anterior": None, "chave_anterior": None,
            "chave_privada_env": None, "privada": None,
            "chave_publica_env": None, "publica": None,
            "chave_publica_env_anterior": None,
            "publica_anterior": None,
            "chaves_publicas_env_anteriores": [],
            "publicas_historicas": [], "rotacao": None,
            "agora": agora or datetime.now(timezone.utc).date()}
    if algoritmo == "ed25519":
        # rotação assistida: mesma declaração, sem derivar par novo
        base["rotacao"] = _rotacao_declarada(cfg, contexto,
                                            "ed25519")
        if cfg.get("chave_env"):
            raise ErroAssinatura(
                f"{contexto}: chave_env é do hmac_sha256; com "
                "ed25519 declare chave_privada_env e "
                "chave_publica_env — nada foi publicado")
        privada_env = _nome_env(cfg, "chave_privada_env", contexto,
                                obrigatorio=exigir_privada)
        publica_env = _nome_env(cfg, "chave_publica_env", contexto)
        if privada_env and privada_env == publica_env:
            raise ErroAssinatura(
                f"{contexto}: chave_privada_env e chave_publica_env "
                "precisam ser variáveis diferentes; nada foi "
                "publicado")
        publica = _carregar_publica(
            _texto_do_ambiente(publica_env, contexto), publica_env,
            contexto)
        base.update(chave_privada_env=privada_env,
                    chave_publica_env=publica_env, publica=publica,
                    impressao_digital=_impressao_digital(publica))
        if privada_env and exigir_privada:
            privada = _carregar_privada(
                _texto_do_ambiente(privada_env, contexto), privada_env,
                contexto)
            if _impressao_digital(privada.public_key()) != \
                    base["impressao_digital"]:
                raise ErroAssinatura(
                    f"{contexto}: a chave pública em {publica_env} "
                    f"não é o par da privada em {privada_env} — "
                    "par trocado assinaria manifesto que ninguém "
                    "verifica; nada foi publicado nem apagado")
            base["privada"] = privada
        anterior_env = _nome_env(cfg, "chave_publica_env_anterior",
                                 contexto, obrigatorio=False)
        if anterior_env:
            if anterior_env in (privada_env, publica_env):
                raise ErroAssinatura(
                    f"{contexto}: chave_publica_env_anterior precisa "
                    "ser outra variável (a pública antiga da "
                    "rotação); nada foi publicado")
            base["chave_publica_env_anterior"] = anterior_env
            base["publica_anterior"] = _carregar_publica(
                _texto_do_ambiente(anterior_env, contexto),
                anterior_env, contexto)
        historicas = cfg.get("chaves_publicas_env_anteriores")
        if historicas is not None:
            if not isinstance(historicas, list) \
                    or not 1 <= len(historicas) <= 20:
                raise ErroAssinatura(
                    f"{contexto}: chaves_publicas_env_anteriores é "
                    "lista de 1 a 20 nomes de variável com as "
                    "públicas históricas (verificação do manifesto "
                    "retido antigo); nada foi publicado")
            vistas = {privada_env, publica_env,
                      base["chave_publica_env_anterior"]}
            for nome_env in historicas:
                nome_env = str(nome_env or "").strip()
                if not _ENV.match(nome_env) or nome_env in vistas:
                    raise ErroAssinatura(
                        f"{contexto}: "
                        "chaves_publicas_env_anteriores pede nomes "
                        "de variável novos, diferentes da privada, "
                        "da pública atual e da anterior (veio "
                        f"{nome_env!r}); nada foi publicado")
                vistas.add(nome_env)
                base["chaves_publicas_env_anteriores"].append(nome_env)
                base["publicas_historicas"].append(_carregar_publica(
                    _texto_do_ambiente(nome_env, contexto),
                    nome_env, contexto))
        return base
    if cfg.get("chaves_publicas_env_anteriores"):
        raise ErroAssinatura(
            f"{contexto}: chaves_publicas_env_anteriores é do "
            "ed25519 (públicas históricas de verificação); no "
            "hmac_sha256 a época registrada já verifica o antigo — "
            "nada foi publicado")
    chave_env = _nome_env(cfg, "chave_env", contexto)
    base.update(chave_env=chave_env,
                chave=_chave_do_ambiente(chave_env, contexto),
                rotacao=_rotacao_declarada(cfg, contexto))
    anterior_env = str(cfg.get("chave_env_anterior") or "").strip()
    if anterior_env and base["rotacao"]:
        raise ErroAssinatura(
            f"{contexto}: chave_env_anterior (rotação manual) junto "
            "de rotacao automática — declare uma régua só, senão "
            "ninguém sabe qual chave aposenta quando; nada foi "
            "publicado")
    if anterior_env:
        if not _ENV.match(anterior_env) or anterior_env == chave_env:
            raise ErroAssinatura(
                f"{contexto}: chave_env_anterior precisa ser outra "
                "variável de ambiente (a chave antiga da rotação), "
                "diferente de chave_env; nada foi publicado")
        base["chave_env_anterior"] = anterior_env
        base["chave_anterior"] = _chave_do_ambiente(
            anterior_env, contexto)
    return base


def _carga(manifesto: dict) -> bytes:
    corpo = {k: v for k, v in manifesto.items() if k != "assinatura"}
    return json.dumps(corpo, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _valor(manifesto: dict, chave: bytes) -> str:
    return hmac.new(chave, _carga(manifesto),
                    hashlib.sha256).hexdigest()


def assinar(manifesto: dict, resolvida: dict) -> dict:
    """Manifesto assinado (cópia); cobre todos os outros campos."""
    assinado = {k: v for k, v in manifesto.items()
                if k != "assinatura"}
    if resolvida["algoritmo"] == "ed25519":
        if resolvida.get("privada") is None:
            raise ErroAssinatura(
                "assinatura ed25519 sem a chave privada no ambiente "
                "não assina manifesto novo; nada foi publicado")
        valor = base64.b64encode(
            resolvida["privada"].sign(_carga(assinado))).decode("ascii")
        assinado["assinatura"] = {
            "algoritmo": "ed25519",
            "chave_privada_env": resolvida["chave_privada_env"],
            "chave_publica_env": resolvida["chave_publica_env"],
            "impressao_digital": resolvida["impressao_digital"],
            "valor": valor,
        }
        rotacao_ed = resolvida.get("rotacao")
        if rotacao_ed:
            epoca_ed = _epoca_de(resolvida["agora"],
                                 rotacao_ed["intervalo_dias"])
            assinado["assinatura"]["rotacao"] = {
                "modo": "assistida",
                "intervalo_dias": rotacao_ed["intervalo_dias"],
                "janela_sobreposicao_dias":
                    rotacao_ed["janela_sobreposicao_dias"],
                "prazo_graca_dias":
                    rotacao_ed.get("prazo_graca_dias"),
                "epoca": epoca_ed,
                "proxima_rotacao_em": _inicio_epoca(
                    epoca_ed + 1,
                    rotacao_ed["intervalo_dias"]).isoformat(),
                **({"graca_ate": (_inicio_epoca(
                    epoca_ed + 1, rotacao_ed["intervalo_dias"])
                    + timedelta(days=rotacao_ed[
                        "prazo_graca_dias"])).isoformat()}
                   if rotacao_ed.get("prazo_graca_dias")
                   is not None else {})}
        return assinado
    rotacao = resolvida.get("rotacao")
    if rotacao:
        epoca = _epoca_de(resolvida["agora"],
                          rotacao["intervalo_dias"])
        assinado["assinatura"] = {
            "algoritmo": resolvida["algoritmo"],
            "chave_env": resolvida["chave_env"],
            "rotacao": {
                "intervalo_dias": rotacao["intervalo_dias"],
                "janela_sobreposicao_dias":
                    rotacao["janela_sobreposicao_dias"],
                "epoca": epoca,
                "proxima_rotacao_em": _inicio_epoca(
                    epoca + 1,
                    rotacao["intervalo_dias"]).isoformat()},
            "valor": _valor(assinado, _chave_da_epoca(
                resolvida["chave"], epoca)),
        }
        return assinado
    assinado["assinatura"] = {
        "algoritmo": resolvida["algoritmo"],
        "chave_env": resolvida["chave_env"],
        "valor": _valor(assinado, resolvida["chave"]),
    }
    return assinado


def verificar(manifesto, resolvida: dict) -> str:
    """'valida' | 'ausente' | 'invalida' — nunca levanta por conteúdo.

    Na rotação, manifesto assinado com a chave anterior declarada
    continua válido (a publicação nova assina com a atual)."""
    if not isinstance(manifesto, dict):
        return "ausente"
    assinatura = manifesto.get("assinatura")
    if not isinstance(assinatura, dict) or not assinatura.get("valor"):
        return "ausente"
    if assinatura.get("algoritmo") != resolvida["algoritmo"]:
        return "invalida"
    valor = str(assinatura["valor"])
    if resolvida["algoritmo"] == "ed25519":
        try:
            bruto = base64.b64decode(valor, validate=True)
        except Exception:  # noqa: BLE001 - conteúdo inválido
            return "invalida"
        for publica in (resolvida.get("publica"),
                        resolvida.get("publica_anterior"),
                        *(resolvida.get("publicas_historicas")
                          or [])):
            if publica is None:
                continue
            if assinatura.get("impressao_digital") not in (
                    None, _impressao_digital(publica)):
                continue
            try:
                publica.verify(bruto, _carga(manifesto))
                return "valida"
            except Exception:  # noqa: BLE001 - assinatura não confere
                continue
        return "invalida"
    rotacao = resolvida.get("rotacao")
    if rotacao:
        registro_rot = assinatura.get("rotacao")
        epoca_reg = registro_rot.get("epoca") \
            if isinstance(registro_rot, dict) else None
        if isinstance(epoca_reg, int) \
                and not isinstance(epoca_reg, bool):
            # manifesto antigo verificável pela época registrada,
            # qualquer que seja a idade (leitura/auditoria)
            if hmac.compare_digest(valor, _valor(
                    manifesto, _chave_da_epoca(
                        resolvida["chave"], epoca_reg))):
                return "valida"
            return "invalida"
        # manifesto de antes da rotação, assinado com a mestra:
        # transição aceita na verificação; a janela de publicação
        # é conferida em estado_rotacao
    if hmac.compare_digest(valor, _valor(manifesto,
                                         resolvida["chave"])):
        return "valida"
    if resolvida.get("chave_anterior") and hmac.compare_digest(
            valor, _valor(manifesto, resolvida["chave_anterior"])):
        return "valida"
    return "invalida"


def estado_rotacao(manifesto, resolvida: dict) -> str:
    """'sem_rotacao' | 'atual' | 'anterior_na_janela' |
    'anterior_fora_da_janela' | 'sem_registro' | 'rotacao_devida' |
    'rotacao_devida_na_graca' | 'rotacao_devida_fora_da_graca'
    (Ed25519 assistida: época vencida com o mesmo par; com
    prazo_graca_dias declarado, dentro da graça avisa com data
    limite e fora dela a publicação para).

    Verificar (leitura) aceita época antiga qualquer; publicar por
    cima só aceita a época anterior dentro da janela de
    sobreposição declarada."""
    rotacao = resolvida.get("rotacao")
    if not rotacao:
        return "sem_rotacao"
    assinatura = (manifesto or {}).get("assinatura") \
        if isinstance(manifesto, dict) else None
    registro_rot = assinatura.get("rotacao") \
        if isinstance(assinatura, dict) else None
    epoca_reg = registro_rot.get("epoca") \
        if isinstance(registro_rot, dict) else None
    if not isinstance(epoca_reg, int) \
            or isinstance(epoca_reg, bool):
        return "sem_registro"
    intervalo = rotacao["intervalo_dias"]
    epoca_atual = _epoca_de(resolvida["agora"], intervalo)
    if epoca_reg >= epoca_atual:
        return "atual"
    if resolvida.get("algoritmo") == "ed25519" and isinstance(
            assinatura, dict) and assinatura.get(
            "impressao_digital") == resolvida.get(
            "impressao_digital"):
        # época venceu e o par é o mesmo: a rotação assistida está
        # devida (gerar par novo + declarar a pública anterior);
        # não é janela vencida de chave aposentada, é troca pendente
        graca = rotacao.get("prazo_graca_dias")
        if graca is None:
            return "rotacao_devida"
        fim_epoca_ed = _inicio_epoca(epoca_reg + 1, intervalo)
        if (resolvida["agora"] - fim_epoca_ed).days <= graca:
            return "rotacao_devida_na_graca"
        return "rotacao_devida_fora_da_graca"
    fim_epoca = _inicio_epoca(epoca_reg + 1, intervalo)
    if (resolvida["agora"] - fim_epoca).days <= \
            rotacao["janela_sobreposicao_dias"]:
        return "anterior_na_janela"
    return "anterior_fora_da_janela"


def graca_ate(manifesto, resolvida: dict):
    """Data limite da graça da rotação devida (ou None sem graça)."""
    rotacao = resolvida.get("rotacao") or {}
    graca = rotacao.get("prazo_graca_dias")
    assinatura = (manifesto or {}).get("assinatura") \
        if isinstance(manifesto, dict) else None
    registro_rot = assinatura.get("rotacao") \
        if isinstance(assinatura, dict) else None
    epoca_reg = registro_rot.get("epoca") \
        if isinstance(registro_rot, dict) else None
    if graca is None or not isinstance(epoca_reg, int) \
            or isinstance(epoca_reg, bool):
        return None
    return _inicio_epoca(epoca_reg + 1,
                         rotacao["intervalo_dias"]) + timedelta(
                             days=graca)


def registro(resolvida: dict) -> dict:
    """Registro para resultado/auditoria: algoritmo + nome da variável,
    nunca a chave nem o valor da assinatura."""
    if resolvida["algoritmo"] == "ed25519":
        registro_ed = {"algoritmo": "ed25519",
                       "chave_privada_env":
                           resolvida["chave_privada_env"],
                       "chave_publica_env":
                           resolvida["chave_publica_env"],
                       "impressao_digital":
                           resolvida["impressao_digital"]}
        if resolvida.get("rotacao"):
            rotacao_ed = resolvida["rotacao"]
            epoca_ed = _epoca_de(resolvida["agora"],
                                 rotacao_ed["intervalo_dias"])
            registro_ed["rotacao"] = {
                "modo": "assistida",
                "intervalo_dias": rotacao_ed["intervalo_dias"],
                "janela_sobreposicao_dias":
                    rotacao_ed["janela_sobreposicao_dias"],
                "prazo_graca_dias":
                    rotacao_ed.get("prazo_graca_dias"),
                "epoca": epoca_ed,
                "proxima_rotacao_em": _inicio_epoca(
                    epoca_ed + 1,
                    rotacao_ed["intervalo_dias"]).isoformat(),
                **({"graca_ate": (_inicio_epoca(
                    epoca_ed + 1, rotacao_ed["intervalo_dias"])
                    + timedelta(days=rotacao_ed[
                        "prazo_graca_dias"])).isoformat()}
                   if rotacao_ed.get("prazo_graca_dias")
                   is not None else {})}
        return registro_ed
    registro_saida = {"algoritmo": resolvida["algoritmo"],
                      "chave_env": resolvida["chave_env"]}
    if resolvida.get("rotacao"):
        rotacao = resolvida["rotacao"]
        epoca = _epoca_de(resolvida["agora"],
                          rotacao["intervalo_dias"])
        registro_saida["rotacao"] = {
            "intervalo_dias": rotacao["intervalo_dias"],
            "janela_sobreposicao_dias":
                rotacao["janela_sobreposicao_dias"],
            "epoca": epoca,
            "proxima_rotacao_em": _inicio_epoca(
                epoca + 1, rotacao["intervalo_dias"]).isoformat()}
    return registro_saida
