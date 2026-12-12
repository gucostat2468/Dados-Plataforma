"""Lifecycle/arquivamento frio declarado (fonte nuvem e espelho).

Antes, declarar ``arquivamento`` numa fonte nuvem era ignorado em
silêncio e no espelho era campo desconhecido: objeto em Glacier/
Archive baixava com erro genérico depois de retries (ou a pessoa
achava que tinha pedido restauração e ninguém tinha pedido), e o
espelho subia na classe padrão do bucket achando que estava frio —
pagando quente, ou pior, com regra de lifecycle do bucket expirando
objeto sem ninguém declarar nada aqui.

Agora a classe é declarada, conferida objeto a objeto e a
restauração é pedida de propósito:

.. code-block:: yaml

    fontes:
      historico:
        tipo: nuvem
        endereco: s3://bucket/historico/vendas.csv
        arquivamento:
          classe: arquivo            # frequente|infrequente|fria|
                                     # arquivo|arquivo_profundo
          restauracao: {dias: 7, velocidade: padrao}
    nuvem:
      arquivamento: {classe: infrequente}   # classe do espelho

Classes em linguagem simples: ``frequente`` é o quente de todo dia;
``infrequente``/``fria`` custam menos e leem na hora;
``arquivo``/``arquivo_profundo`` (Glacier/Deep Archive no S3,
Archive no Azure) **não leem na hora**: primeiro pede-se a
restauração (horas, conforme a velocidade) e só depois baixa —
objeto arquivado sem restauração pronta reprova com erro claro
nomeando a restauração em andamento, a foto anterior continua no
Bronze e **nada é apagado** para "resolver".

Travas: arquivamento **nunca apaga** — expiração/apagar não existem
nesta declaração e reprovam na configuração (apagar versão antiga é
retenção/vacuum declarado à parte, com auditoria). No espelho, os
arquivos da foto sobem na classe declarada e são conferidos, mas o
``_manifesto.json`` fica sempre quente (``frequente``): manifesto
arquivado seria ponteiro ilegível e ninguém saberia qual é a versão
vigente. Espelho em classe de arquivo é arquivo frio de verdade:
para ler/rollback é preciso restaurar antes, e o resultado nomeia
isso. No Azure, restaurar (rehydrate) muda o tier do blob para
quente de forma permanente; no S3 a restauração é cópia temporária
pelos dias declarados e o objeto continua arquivado.
"""
CLASSES = ("frequente", "infrequente", "fria", "arquivo",
           "arquivo_profundo")
VELOCIDADES = ("expressa", "padrao", "massa")
# classe declarada -> nome no provedor
_S3 = {"frequente": "STANDARD", "infrequente": "STANDARD_IA",
       "fria": "GLACIER_IR", "arquivo": "GLACIER",
       "arquivo_profundo": "DEEP_ARCHIVE"}
_AZURE = {"frequente": "Hot", "infrequente": "Cool", "fria": "Cold",
          "arquivo": "Archive", "arquivo_profundo": "Archive"}
_DE_S3 = {v: k for k, v in _S3.items()}
_DE_AZURE = {"Hot": "frequente", "Cool": "infrequente",
             "Cold": "fria", "Archive": "arquivo"}


class ErroArquivamento(Exception):
    """Declaração de arquivamento inválida (mensagem para o usuário)."""


def arquivamento_da_fonte(fonte) -> dict | None:
    cfg = (fonte or {}).get("arquivamento")
    return cfg if isinstance(cfg, dict) and cfg else None


def arquivamento_do_espelho(projeto) -> dict | None:
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("arquivamento")
    return cfg if isinstance(cfg, dict) and cfg else None


def precisa_restauracao(classe) -> bool:
    return classe in ("arquivo", "arquivo_profundo")


def resolver(cfg, contexto: str) -> dict:
    """Declaração -> {classe, restauracao:{dias, velocidade}}."""
    cfg = cfg or {}
    classe = str(cfg.get("classe") or "").strip()
    if classe not in CLASSES:
        raise ErroArquivamento(
            f"{contexto}: classe de arquivamento precisa ser uma de "
            f"{list(CLASSES)} (veio {cfg.get('classe')!r})")
    restauracao = cfg.get("restauracao") or {}
    if not isinstance(restauracao, dict):
        raise ErroArquivamento(
            f"{contexto}: restauracao precisa ser {{dias, velocidade}}")
    dias = restauracao.get("dias", 7)
    velocidade = str(restauracao.get("velocidade") or "padrao")
    if not isinstance(dias, int) or isinstance(dias, bool) \
            or not 1 <= dias <= 365:
        raise ErroArquivamento(
            f"{contexto}: restauracao.dias inteiro de 1 a 365 "
            f"(veio {dias!r})")
    if velocidade not in VELOCIDADES:
        raise ErroArquivamento(
            f"{contexto}: restauracao.velocidade precisa ser uma de "
            f"{list(VELOCIDADES)} (veio {velocidade!r})")
    return {"classe": classe,
            "restauracao": {"dias": dias, "velocidade": velocidade}}


def nome_no_provedor(classe, provedor) -> str:
    return (_AZURE if provedor == "azure" else _S3)[classe]


def classe_do_provedor(nome, provedor):
    """Nome do provedor -> classe declarada (None se desconhecida)."""
    if not nome:
        return "frequente"  # sem classe no metadado = quente padrão
    return (_DE_AZURE if provedor == "azure" else _DE_S3).get(
        str(nome))


def confere(declarada: dict, encontrada) -> bool:
    """Classe encontrada confere com a declarada?

    Azure não tem arquivo_profundo: Archive é o fundo dele e confere
    com arquivo e arquivo_profundo declarados."""
    if not isinstance(encontrada, dict):
        return False
    classe = encontrada.get("classe")
    if classe == declarada.get("classe"):
        return True
    return declarada.get("classe") == "arquivo_profundo" \
        and classe == "arquivo"


def descrever(encontrada) -> str:
    if not isinstance(encontrada, dict) or not encontrada.get("classe"):
        return "classe desconhecida"
    texto = f"classe {encontrada['classe']}"
    if encontrada.get("restauracao_em_andamento"):
        texto += " (restauração em andamento)"
    elif encontrada.get("restaurado_ate"):
        texto += f" (restaurado até {encontrada['restaurado_ate']})"
    return texto


def registro(resolvido: dict) -> dict:
    """Registro para manifesto/linhagem (sem credencial, sem apagar)."""
    saida = {"classe": resolvido["classe"]}
    if precisa_restauracao(resolvido["classe"]):
        saida["restauracao"] = dict(resolvido["restauracao"])
    return saida
