"""Vacuum de versões antigas do lake declarado (espelho em nuvem).

Antes, declarar ``retencao.vacuum`` era campo desconhecido: versão
antiga do espelho ou ficava para sempre (dado pessoal de foto velha
guardado sem prazo, custo e LGPD) ou era apagada na mão/na limpeza
imediata da publicação, sem idade mínima, sem simulação e correndo o
risco de apagar justamente o rollback — a versão anterior que é a
volta atrás quando a foto nova vem errada.

Agora a limpeza de versões antigas é declarada e auditada:

.. code-block:: yaml

    retencao:
      vacuum:
        manter_versoes: 3        # vigente + rollback + 1 (mínimo 2)
        idade_minima_dias: 30    # só apaga versão mais velha que isso
        simulacao: false         # true = só audita o que apagaria

Travas (rollback preservado, dado pessoal tratado):

- a versão **vigente** (apontada pelo manifesto) e a **anterior**
  (rollback) nunca são apagadas pelo vacuum, mesmo vencidas;
  ``manter_versoes`` menor que 2 reprova na configuração;
- versão **mais nova** que a vigente (publicação simultânea que
  ainda vai trocar o manifesto) nunca é apagada;
- versão sem idade reconhecível no id, manifesto ilegível/ausente e
  objeto sob retenção legal vigente: nada é apagado, fica nomeado
  na auditoria;
- a auditoria (``5_controle/limpeza.jsonl``) registra regra, versões
  mantidas/apagadas, contagens e bytes — **nunca** nome de arquivo
  nem conteúdo: nome de arquivo pode carregar dado pessoal;
- chave **referenciada pelo manifesto vigente** (arquivo da foto
  sincronizada, que pode morar em ``versoes/<antiga>/``, e cópia
  perdedora de conflito) nunca é apagada: o vacuum por região da
  sincronização bidirecional (rodada 117) limpa cada lado pela
  regra da região, mas a foto convergida pode apontar para versão
  antiga de um dos lados — apagar pelo nome da versão quebraria o
  manifesto vigente;
- vacuum apaga foto antiga além do declarado, mas **não** é
  apagamento de dado pessoal da foto vigente/rollback: pedido de
  eliminação (LGPD) continua pedindo republicar sem o dado e só
  então o vacuum alcança as cópias antigas;
- graça do manifesto antigo (rodada 123): publicar/sincronizar
  conferiam assinatura e graça antes de re-assinar, mas o vacuum
  avulso apagava versão antiga confiando no ponteiro sem conferir
  nada — manifesto adulterado, assinado sem declaração no projeto
  ou fora do prazo de graça da rotação virava base para apagar a
  história. Agora o vacuum confere assinatura e graça antes de
  apagar: fora da graça (ou sem conferir) não apaga nada e audita
  o porquê; dentro da graça apaga avisando a data limite. O
  manifesto antigo continua verificável para leitura em qualquer
  idade — virar base de apagamento, não.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path


class ErroVacuum(Exception):
    """Declaração de vacuum inválida (mensagem para o usuário)."""


def vacuum_declarado(projeto) -> dict | None:
    retencao = (projeto or {}).get("retencao")
    if not isinstance(retencao, dict):
        return None
    vacuum = retencao.get("vacuum")
    return vacuum if isinstance(vacuum, dict) and vacuum else None


def resolver(cfg, contexto: str = "vacuum") -> dict:
    cfg = cfg or {}
    manter = cfg.get("manter_versoes", 2)
    idade = cfg.get("idade_minima_dias", 30)
    simulacao = cfg.get("simulacao", False)
    if not isinstance(manter, int) or isinstance(manter, bool) \
            or manter < 2:
        raise ErroVacuum(
            f"{contexto}: manter_versoes inteiro de 2 para cima "
            f"(vigente + rollback; veio {manter!r}) — vacuum não "
            "apaga o rollback")
    if not isinstance(idade, int) or isinstance(idade, bool) \
            or idade < 0:
        raise ErroVacuum(
            f"{contexto}: idade_minima_dias inteiro de 0 para cima "
            f"(veio {idade!r})")
    if not isinstance(simulacao, bool):
        raise ErroVacuum(
            f"{contexto}: simulacao true ou false (veio "
            f"{simulacao!r})")
    return {"manter_versoes": manter, "idade_minima_dias": idade,
            "simulacao": simulacao}


def idade_versao_dias(versao, agora=None):
    """Idade da versão pelo carimbo do id; None se não reconhecer."""
    texto = str(versao or "")[:21]
    try:
        nascimento = datetime.strptime(
            texto, "%Y%m%dT%H%M%S%f").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    agora_dt = datetime.fromtimestamp(
        time.time() if agora is None else agora, timezone.utc)
    return (agora_dt - nascimento).total_seconds() / 86400



def chaves_referenciadas(manifesto) -> set:
    """Chaves que o manifesto vigente aponta (foto + perdedor)."""
    chaves = set()
    for entrada in ((manifesto or {}).get("arquivos")
                    or {}).values():
        if isinstance(entrada, dict) and entrada.get("chave"):
            chaves.add(str(entrada["chave"]))
    sincronizacao = (manifesto or {}).get("sincronizacao") or {}
    for item in sincronizacao.get("conflitos_resolvidos") or []:
        if isinstance(item, dict) and item.get("chave"):
            chaves.add(str(item["chave"]))
    compaction = (manifesto or {}).get("compaction") or {}
    if isinstance(compaction, dict) and compaction.get("objeto"):
        chaves.add(str(compaction["objeto"]))
    return chaves


def aplicar_regra(destino, cliente, manifesto, regra,
                  agora=None) -> dict:
    """Vacuum de um lado pela regra resolvida, sem auditar.

    Vigente, ``anterior`` declarado (rollback), versão mais nova
    que a vigente, versão sem idade reconhecível, objeto sob
    retenção legal e chave referenciada pelo manifesto vigente
    nunca são apagados. Devolve o registro da limpeza."""
    agora = time.time() if agora is None else agora
    vigente = (manifesto or {}).get("versao")
    if not vigente:
        # sem manifesto vigente não há como saber o que é rollback:
        # nada é apagado (docstring da regra)
        return {"manter_versoes": regra["manter_versoes"],
                "idade_minima_dias": regra["idade_minima_dias"],
                "simulacao": regra["simulacao"], "versao_vigente": None,
                "versao_rollback": None, "versoes_mantidas": [],
                "versoes_apagadas": [], "arquivos_apagados": 0,
                "bytes_liberados": 0,
                "aviso": "manifesto ausente/sem versão: nada foi apagado"}
    anterior = (manifesto or {}).get("anterior")
    prefixo = destino["prefixo"]
    base = f"{prefixo}/" if prefixo else ""
    referenciadas = chaves_referenciadas(manifesto)
    donos = {}
    for chave in cliente.listar(f"{base}versoes/"):
        dono = chave[len(base) + len("versoes/"):].split("/", 1)[0]
        if dono:
            donos.setdefault(dono, []).append(chave)
    anteriores = sorted((d for d in donos if vigente and d < vigente),
                        reverse=True)
    rollback = anterior if anterior in donos else (
        anteriores[0] if anteriores else None)
    manter = {d for d in (vigente, rollback) if d}
    vagas = max(0, regra["manter_versoes"] - len(manter))
    manter.update([d for d in anteriores
                   if d not in manter][:vagas])
    concorrentes = sorted(d for d in donos
                          if vigente and d > vigente)
    registro = {"manter_versoes": regra["manter_versoes"],
                "idade_minima_dias": regra["idade_minima_dias"],
                "simulacao": regra["simulacao"],
                "versao_vigente": vigente,
                "versao_rollback": rollback,
                "versoes_mantidas": [], "versoes_apagadas": [],
                "arquivos_apagados": 0, "bytes_liberados": 0}
    if concorrentes:
        registro["versoes_mantidas_concorrentes"] = concorrentes
    for dono in sorted(donos, reverse=True):
        if dono in manter or dono in concorrentes:
            registro["versoes_mantidas"].append(dono)
            continue
        idade = idade_versao_dias(dono, agora)
        if idade is None:
            registro.setdefault(
                "versoes_mantidas_idade_desconhecida",
                []).append(dono)
            registro["versoes_mantidas"].append(dono)
            continue
        if idade < regra["idade_minima_dias"]:
            registro.setdefault("versoes_mantidas_idade_minima",
                                []).append(dono)
            registro["versoes_mantidas"].append(dono)
            continue
        retidos = 0
        referidos = 0
        apagados = 0
        bytes_versao = 0
        for chave in donos[dono]:
            if chave in referenciadas:
                referidos += 1
                continue
            if hasattr(cliente, "retencao_objeto"):
                from motor_lake.retencao_legal import vigente as _vig
                if _vig(cliente.retencao_objeto(chave)):
                    retidos += 1
                    continue
            tamanho = cliente.tamanho(chave) \
                if hasattr(cliente, "tamanho") else None
            if not regra["simulacao"]:
                cliente.apagar(chave)
            apagados += 1
            bytes_versao += tamanho or 0
        if referidos:
            registro.setdefault("versoes_mantidas_referenciadas",
                                []).append(dono)
            registro["arquivos_mantidos_referenciados"] = \
                registro.get("arquivos_mantidos_referenciados",
                             0) + referidos
        if retidos:
            registro.setdefault("versoes_retidas_legalmente",
                                []).append(dono)
            registro["arquivos_retidos_legalmente"] = \
                registro.get("arquivos_retidos_legalmente",
                             0) + retidos
        if apagados and not retidos and not referidos:
            registro["versoes_apagadas"].append(dono)
        elif apagados:
            registro.setdefault("versoes_apagadas_parcialmente",
                                []).append(dono)
        if referidos or retidos:
            registro["versoes_mantidas"].append(dono)
        if regra["simulacao"]:
            registro["arquivos_que_apagaria"] = \
                registro.get("arquivos_que_apagaria", 0) + apagados
            registro["bytes_que_liberaria"] = \
                registro.get("bytes_que_liberaria", 0) + bytes_versao
        else:
            registro["arquivos_apagados"] += apagados
            registro["bytes_liberados"] += bytes_versao
    registro["versoes_mantidas"] = sorted(
        set(registro["versoes_mantidas"]))
    registro["versoes_apagadas"].sort()
    return registro


def aplicar_vacuum(nome, projeto, destino, pasta_controle,
                   cliente=None, agora=None) -> dict | None:
    """Aplica o vacuum declarado no espelho e audita.

    Devolve o registro auditado; None se nada foi declarado. Sem
    manifesto legível não apaga nada (a anterior é o rollback de
    quem lê, mesmo sem manifesto apontando)."""
    cfg = vacuum_declarado(projeto)
    if not cfg:
        return None
    regra = resolver(cfg, f"projeto '{nome}' retencao.vacuum")
    agora = time.time() if agora is None else agora
    from motor_lake.nuvem import _cliente, _ler_manifesto_etag
    cliente = cliente if cliente is not None else _cliente(destino)
    manifesto, _etag, ilegivel = _ler_manifesto_etag(destino, cliente)
    registro = {
        "versao_formato": 1,
        "quando": datetime.fromtimestamp(
            agora, timezone.utc).isoformat(),
        "projeto": nome,
        "regra_declarada": {"vacuum": dict(cfg)},
        "vacuum": {"manter_versoes": regra["manter_versoes"],
                   "idade_minima_dias": regra["idade_minima_dias"],
                   "simulacao": regra["simulacao"],
                   "versoes_mantidas": [], "versoes_apagadas": [],
                   "arquivos_apagados": 0},
        "bytes_liberados": 0,
    }
    vacuum = registro["vacuum"]
    if ilegivel or not manifesto:
        vacuum["aviso"] = (
            "manifesto do espelho ausente/ilegível: vacuum não "
            "apagou nada (sem ponteiro legível não dá para saber "
            "qual é a vigente nem o rollback)")
        _auditar(pasta_controle, registro)
        return registro
    # graça/assinatura do manifesto antigo (rodada 123): apagar
    # versão antiga é confiar no ponteiro — manifesto assinado
    # sem declaração, adulterado ou fora da graça não vira base
    # de apagamento (continua verificável para leitura)
    aviso_graca = None
    if isinstance(manifesto.get("assinatura"), dict):
        nuvem_cfg = (projeto or {}).get("nuvem")
        cfg_assinatura = nuvem_cfg.get("assinatura") \
            if isinstance(nuvem_cfg, dict) else None
        if not cfg_assinatura:
            vacuum["aviso"] = (
                "manifesto do espelho assinado, mas o projeto "
                "não declara nuvem.assinatura: vacuum não "
                "apagou nada sem conferir a assinatura do "
                "ponteiro (manifesto adulterado apagaria a "
                "história); declare a assinatura para limpar")
            _auditar(pasta_controle, registro)
            return registro
        from motor_lake.assinatura import (ErroAssinatura,
                                           estado_rotacao,
                                           graca_ate, verificar)
        from motor_lake.assinatura import resolver as _resolver_ass
        try:
            atestacao = _resolver_ass(
                cfg_assinatura, f"projeto '{nome}' vacuum")
        except ErroAssinatura as erro:
            vacuum["aviso"] = (
                f"assinatura do manifesto não resolvida "
                f"({erro}): vacuum não apagou nada")
            _auditar(pasta_controle, registro)
            return registro
        if verificar(manifesto, atestacao) != "valida":
            vacuum["aviso"] = (
                "assinatura do manifesto do espelho NÃO "
                "confere (adulterado ou chave trocada sem "
                "declarar a anterior): vacuum não apagou nada "
                "— ponteiro que não confere não apaga história")
            _auditar(pasta_controle, registro)
            return registro
        estado = estado_rotacao(manifesto, atestacao)
        if estado in ("rotacao_devida_fora_da_graca",
                      "anterior_fora_da_janela"):
            limite = graca_ate(manifesto, atestacao)
            vacuum["aviso"] = (
                "rotação Ed25519 devida fora do prazo de graça"
                + (f" (graça até {limite.isoformat()})"
                   if limite else "")
                + ": vacuum não apagou nada com o manifesto "
                "antigo fora da graça — ele continua "
                "verificável para leitura, mas não vira base "
                "de apagamento; gere um par novo, declare a "
                "pública atual em chave_publica_env_anterior, "
                "publique de novo e só então limpe")
            _auditar(pasta_controle, registro)
            return registro
        if estado in ("rotacao_devida",
                      "rotacao_devida_na_graca"):
            limite = graca_ate(manifesto, atestacao)
            aviso_graca = (
                "rotação Ed25519 devida: vacuum limpou dentro "
                "do prazo de graça"
                + (f" (graça até {limite.isoformat()})"
                   if limite else "")
                + " — gere um par novo e declare a pública "
                "atual em chave_publica_env_anterior; passada "
                "a graça, o vacuum para de apagar")
    resultado = aplicar_regra(destino, cliente, manifesto, regra,
                              agora=agora)
    if aviso_graca:
        resultado["aviso"] = aviso_graca
    registro["bytes_liberados"] = resultado.pop("bytes_liberados")
    registro["vacuum"] = resultado
    _auditar(pasta_controle, registro)
    return registro


def _auditar(pasta_controle, registro) -> Path:
    from motor_lake.retencao import _auditar as _auditar_limpeza
    return _auditar_limpeza(Path(pasta_controle), registro)
