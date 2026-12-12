"""Time travel: restauração declarada de versão anterior do lake.

Antes, ``retencao.time_travel`` era campo desconhecido: voltar para
a foto anterior do espelho era trocar o ``_manifesto.json`` na mão —
sem conferir se a versão alvo existe inteira, sem registro de quem
voltou e por quê, e com o risco de a vigente sumir da história (a
limpeza seguinte apagava a foto que estava valendo, porque ninguém
tinha anotado que ela existiu).

Agora a restauração é declarada e auditada:

.. code-block:: yaml

    retencao:
      versoes_nuvem: 5
      time_travel:
        permitido: true
        exigir_motivo: true            # padrão
        manter_vigente_como_rollback: true   # único valor aceito

    python lake.py versoes <projeto>                 # lista as fotos
    python lake.py restaurar <projeto> <versao> --motivo "carga errada"

Regras que não têm exceção: sem declaração não restaura (anti-
adivinhação); motivo é obrigatório por padrão; a versão alvo precisa
existir inteira no espelho (cada arquivo é relido e o hash
recalculado antes de trocar o ponteiro); manifesto ilegível ou alvo
igual à vigente reprovam sem tocar em nada; a troca do manifesto é
condicional (ETag) — se outra publicação trocou o ponteiro no meio,
a restauração para nomeando o conflito; **nada é apagado**: a
vigente vira ``anterior`` (rollback) no manifesto novo e continua no
espelho (versão mais nova que a vigente também nunca é apagada pelo
vacuum/limpeza). Toda tentativa que passa nas conferências é
registrada em ``5_controle/restauracoes.jsonl`` ANTES da troca
(estado ``iniciada``) e depois (``concluida``/``falhou``): nunca se
perde a vigente sem registro.

Limite honesto: restaurar troca o ponteiro do espelho na nuvem —
quem lê pelo manifesto passa a ver a foto antiga. O lake local
(silver/gold em disco) não é reescrito: rodar a esteira de novo
publica a foto local atual por cima. Restauração não apaga dado
pessoal de foto nenhuma (eliminação LGPD continua sendo republicar
sem o dado + vacuum). Manifesto antigo arquivado em classe fria de
arquivo (rodada 113): a leitura pede a restauração e para nomeando,
sem tratar como ausente/ilegível; objetos da versão alvo arquivados
idem (restauração de todos pedida de uma vez). Re-assinar o
manifesto novo confere a graça da rotação Ed25519 como publicar/
sincronizar: fora da graça não restaura assinando com par vencido;
dentro, avisa com a data limite. O manifesto novo da restauração
sobe com a criptografia/retenção legal declaradas e preserva os
registros de sincronização/vacuum do antigo (rodada 118): antes,
restaurar escrevia o ponteiro sem KMS/trava — manifesto antigo
arquivado sob legal hold, restaurado e re-assinado dentro da
graça, saía apagável e sem a referência do perdedor preservado;
manifesto que declara criptografia/retenção sem declaração no
projeto reprova antes, sem downgrade silencioso.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


class ErroTimeTravel(Exception):
    """Restauração recusada (mensagem para o usuário)."""


def time_travel_declarado(projeto) -> dict | None:
    retencao = (projeto or {}).get("retencao")
    if not isinstance(retencao, dict):
        return None
    cfg = retencao.get("time_travel")
    return cfg if isinstance(cfg, dict) and cfg else None


def resolver(cfg, contexto: str = "time_travel") -> dict:
    cfg = cfg or {}
    if cfg.get("permitido", True) is not True:
        raise ErroTimeTravel(
            f"{contexto}: restauração de versão não permitida "
            "(retencao.time_travel.permitido não é true) — nada "
            "foi trocado nem apagado")
    if cfg.get("manter_vigente_como_rollback", True) is not True:
        raise ErroTimeTravel(
            f"{contexto}: manter_vigente_como_rollback precisa "
            "ser true — restaurar nunca perde a versão vigente "
            "sem registro; ela vira o rollback")
    return {"permitido": True,
            "exigir_motivo": cfg.get("exigir_motivo", True) is True,
            "manter_vigente_como_rollback": True}


def _base(destino) -> str:
    prefixo = destino["prefixo"]
    return f"{prefixo}/" if prefixo else ""


def listar_versoes(destino, cliente=None) -> dict:
    """{vigente, anterior, versoes: [{versao, vigente, arquivos}]}."""
    from motor_lake.nuvem import (_cliente, ErroNuvem,
                                  _ler_manifesto_etag)
    cliente = cliente if cliente is not None else _cliente(destino)
    try:
        manifesto, _etag, ilegivel = _ler_manifesto_etag(
            destino, cliente)
    except ErroNuvem as erro:
        raise ErroTimeTravel(str(erro)) from erro
    if ilegivel:
        raise ErroTimeTravel(
            "time travel: o manifesto do espelho está ilegível — "
            "não dá para saber qual foto está vigente, então "
            "nenhuma restauração é feita (nada foi trocado nem "
            "apagado)")
    vigente = (manifesto or {}).get("versao")
    base = _base(destino)
    donos = {}
    for chave in cliente.listar(f"{base}versoes/"):
        resto = chave[len(base) + len("versoes/"):]
        dono, _, _relativo = resto.partition("/")
        if dono:
            donos[dono] = donos.get(dono, 0) + 1
    versoes = [{"versao": dono, "vigente": dono == vigente,
                "arquivos": donos[dono]}
               for dono in sorted(donos, reverse=True)]
    return {"vigente": vigente,
            "anterior": (manifesto or {}).get("anterior"),
            "versoes": versoes}


def _auditar(pasta_controle, registro) -> Path:
    pasta = Path(pasta_controle)
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / "restauracoes.jsonl"
    linha = json.dumps(
        {"registrado_em":
         datetime.now(timezone.utc).isoformat(), **registro},
        ensure_ascii=False)
    with caminho.open("a", encoding="utf-8") as arquivo:
        # linha truncada de queda anterior não cola na nova
        if caminho.stat().st_size:
            with caminho.open("rb") as leitura:
                leitura.seek(-1, 2)
                if leitura.read(1) != b"\n":
                    arquivo.write("\n")
        arquivo.write(linha + "\n")
    return caminho


def restaurar_versao(nome, projeto, destino, versao_alvo, motivo,
                     pasta_controle, cliente=None) -> dict:
    """Volta o ponteiro do espelho para ``versao_alvo``, auditado.

    A vigente nunca é apagada nem some da história: vira
    ``anterior`` no manifesto novo e o registro em
    ``restauracoes.jsonl`` é gravado antes da troca."""
    from motor_lake.nuvem import (_cliente, _CondicionalNaoSuportado,
                                  _ConflitoManifesto,
                                  _ler_manifesto_etag)
    cfg = time_travel_declarado(projeto)
    if cfg is None:
        raise ErroTimeTravel(
            f"projeto '{nome}': restauração de versão não "
            "declarada — declare retencao.time_travel "
            "{permitido: true, exigir_motivo: true} para voltar "
            "uma foto anterior com auditoria (nada foi trocado)")
    regra = resolver(cfg, f"projeto '{nome}' retencao.time_travel")
    motivo = str(motivo or "").strip()
    if regra["exigir_motivo"] and len(motivo) < 3:
        raise ErroTimeTravel(
            f"projeto '{nome}': restauração pede --motivo "
            "explicando por que voltar (ex.: --motivo \"carga de "
            "ontem veio errada\") — voltar foto sem registro do "
            "porquê é o que a auditoria existe para evitar")
    cliente = cliente if cliente is not None else _cliente(destino)
    from motor_lake.nuvem import ErroNuvem as _ErroNuvem
    try:
        manifesto, etag, ilegivel = _ler_manifesto_etag(
            destino, cliente)
    except _ErroNuvem as erro:
        raise ErroTimeTravel(str(erro)) from erro
    if ilegivel or manifesto is None:
        raise ErroTimeTravel(
            f"projeto '{nome}': manifesto do espelho "
            + ("ilegível" if ilegivel else "ausente")
            + " — sem saber qual foto está vigente, nenhuma "
            "restauração é feita (nada foi trocado nem apagado)")
    # assinatura declarada: vigente adulterada/sem assinatura não é
    # base de restauração, e o manifesto novo sai assinado
    atestacao = None
    aviso_graca = None
    from motor_lake.assinatura import (ErroAssinatura,
                                       assinatura_do_espelho,
                                       verificar as _verificar_ass)
    cfg_assinatura = assinatura_do_espelho(projeto)
    if cfg_assinatura:
        from motor_lake.assinatura import resolver as _resolver_ass
        try:
            atestacao = _resolver_ass(
                cfg_assinatura, f"projeto '{nome}' nuvem.assinatura")
        except ErroAssinatura as erro:
            raise ErroTimeTravel(str(erro)) from erro
        estado_ass = _verificar_ass(manifesto, atestacao)
        if estado_ass != "valida" and not (
                estado_ass == "ausente" and atestacao[
                    "aceitar_anterior_sem_assinatura"]):
            raise ErroTimeTravel(
                f"projeto '{nome}': a assinatura do manifesto "
                "vigente "
                + ("não confere (manifesto adulterado ou chave "
                   "trocada sem declarar chave_env_anterior)"
                   if estado_ass == "invalida" else
                   "está ausente")
                + " — nenhuma restauração é feita sobre manifesto "
                "não atestado (nada foi trocado nem apagado)")
        if estado_ass == "valida":
            # graça da rotação (rodada 113): restaurar re-assina o
            # manifesto novo — fora da graça assinaria com par
            # vencido, furando a trava de publicar/sincronizar
            from motor_lake.nuvem import (
                ErroNuvem as _ErroNuvem2,
                _conferir_graca_rotacao)
            try:
                aviso_graca = _conferir_graca_rotacao(
                    manifesto, atestacao,
                    f"projeto '{nome}' (restauração de versão)")
            except _ErroNuvem2 as erro:
                raise ErroTimeTravel(str(erro)) from erro
    # criptografia/retenção do manifesto novo (rodada 118):
    # restaurar escrevia o ponteiro sem KMS/trava — manifesto
    # arquivado sob legal hold, restaurado e re-assinado dentro
    # da graça, saía apagável (downgrade silencioso)
    cripto = None
    trava = None
    from motor_lake.criptografia import (
        ErroCriptografia, criptografia_do_espelho,
        resolver as _resolver_cripto)
    cfg_cripto = criptografia_do_espelho(projeto)
    if cfg_cripto:
        try:
            cripto = _resolver_cripto(
                cfg_cripto, f"projeto '{nome}' nuvem.criptografia")
        except ErroCriptografia as erro:
            raise ErroTimeTravel(str(erro)) from erro
        if not hasattr(cliente, "criptografia_objeto"):
            raise ErroTimeTravel(
                f"projeto '{nome}': criptografia declarada, mas "
                "este cliente não sabe aplicá-la/conferi-la; "
                "nenhuma restauração é feita")
    elif isinstance(manifesto.get("criptografia"), dict):
        raise ErroTimeTravel(
            f"projeto '{nome}': o manifesto vigente declara "
            f"criptografia ({manifesto['criptografia'].get('modo')}"
            "), mas o projeto não declara nuvem.criptografia — "
            "restaurar escreveria o manifesto novo com o padrão "
            "do bucket afirmando KMS sem ser; declare a "
            "criptografia do espelho antes (nada foi trocado)")
    from motor_lake.retencao_legal import (
        ErroRetencaoLegal, retencao_legal_do_espelho,
        resolver as _resolver_trava)
    cfg_trava = retencao_legal_do_espelho(projeto)
    if cfg_trava:
        try:
            trava = _resolver_trava(
                cfg_trava,
                f"projeto '{nome}' nuvem.retencao_legal")
        except ErroRetencaoLegal as erro:
            raise ErroTimeTravel(str(erro)) from erro
        if not hasattr(cliente, "retencao_objeto"):
            raise ErroTimeTravel(
                f"projeto '{nome}': retenção legal declarada, "
                "mas este cliente não sabe aplicá-la/conferi-la; "
                "nenhuma restauração é feita")
    elif isinstance(manifesto.get("retencao_legal"), dict):
        raise ErroTimeTravel(
            f"projeto '{nome}': o manifesto vigente declara "
            "retenção legal "
            f"({manifesto['retencao_legal'].get('modo')}), mas o "
            "projeto não declara nuvem.retencao_legal — "
            "restaurar escreveria o manifesto novo sem a trava, "
            "apagável; declare a retenção do espelho antes "
            "(nada foi trocado nem apagado)")
    vigente = manifesto.get("versao")
    versao_alvo = str(versao_alvo or "").strip()
    if not versao_alvo or versao_alvo == vigente:
        raise ErroTimeTravel(
            f"projeto '{nome}': a versão alvo "
            f"({versao_alvo or 'vazia'}) é a que já está vigente "
            f"({vigente}); nada a restaurar")
    base = _base(destino)
    prefixo_alvo = f"{base}versoes/{versao_alvo}/"
    chaves = sorted(cliente.listar(prefixo_alvo))
    if not chaves:
        disponiveis = [v["versao"] for v in
                       listar_versoes(destino, cliente)["versoes"]]
        raise ErroTimeTravel(
            f"projeto '{nome}': versão '{versao_alvo}' não existe "
            "no espelho (versões disponíveis: "
            + (", ".join(disponiveis) or "nenhuma")
            + "); a vigente continua apontada e nada foi apagado")
    # versão alvo arquivada: pede a restauração de todos os
    # objetos de uma vez e para nomeando — get cru do provedor
    # (InvalidObjectState) não diz o que fazer nem pede nada
    if hasattr(cliente, "classe_objeto"):
        from motor_lake.arquivamento import precisa_restauracao
        arquivados = []
        for chave in chaves:
            encontrada = cliente.classe_objeto(chave)
            if not encontrada or not precisa_restauracao(
                    encontrada.get("classe")) \
                    or encontrada.get("restaurado_ate"):
                continue
            if not encontrada.get("restauracao_em_andamento") \
                    and hasattr(cliente, "restaurar"):
                restauracao = ((manifesto.get("arquivamento")
                                or {}).get("restauracao") or {})
                try:
                    cliente.restaurar(
                        chave,
                        dias=restauracao.get("dias", 7),
                        velocidade=restauracao.get(
                            "velocidade", "padrao"))
                except Exception as erro:  # noqa: BLE001
                    raise ErroTimeTravel(
                        f"projeto '{nome}': não consegui pedir a "
                        f"restauração de '{chave}' da versão alvo "
                        f"(classe {encontrada.get('classe')}): "
                        f"{erro}; restauração cancelada sem "
                        "trocar o manifesto") from erro
            arquivados.append(
                f"'{chave}' (classe {encontrada.get('classe')})")
        if arquivados:
            raise ErroTimeTravel(
                f"projeto '{nome}': objeto(s) da versão alvo "
                f"'{versao_alvo}' arquivado(s) ainda sem "
                "restauração pronta: " + ", ".join(arquivados)
                + " — restauração pedida/em andamento; a vigente "
                "continua apontada e nada foi trocado nem "
                "apagado — rode de novo depois que restaurar")
    entradas = {}
    for chave in chaves:
        dados = cliente.get(chave)
        if dados is None:
            raise ErroTimeTravel(
                f"projeto '{nome}': arquivo da versão alvo "
                f"ilegível ({chave}) — restauração cancelada sem "
                "trocar o manifesto; a vigente continua valendo")
        relativo = chave[len(prefixo_alvo):]
        entradas[relativo] = {
            "chave": chave, "tamanho": len(dados),
            "sha256": hashlib.sha256(dados).hexdigest()}
    registro = {"projeto": nome, "versao_vigente": vigente,
                "versao_alvo": versao_alvo, "motivo": motivo[:500],
                "arquivos_alvo": len(entradas),
                **({"aviso_graca_rotacao": aviso_graca}
                   if aviso_graca else {})}
    auditoria = _auditar(pasta_controle,
                         {**registro, "estado": "iniciada"})
    novo = {"versao_formato": manifesto.get("versao_formato", 1),
            "versao": versao_alvo,
            "anterior": vigente,
            "gerado_em": datetime.now(timezone.utc).isoformat(),
            "arquivos": entradas,
            "restauracao": {"de": vigente, "motivo": motivo[:500],
                            "restaurado_em":
                            datetime.now(timezone.utc).isoformat()}}
    for campo in ("criptografia", "retencao_legal", "arquivamento",
                  "replicacao", "sincronizacao", "vacuum"):
        if campo in manifesto:
            novo[campo] = manifesto[campo]
    if cripto:
        novo["criptografia"] = {"modo": cripto["modo"],
                                "chave_env": cripto["chave_env"]}
    if trava:
        from motor_lake.retencao_legal import registro as _reg_rl
        novo["retencao_legal"] = _reg_rl(trava)
    if atestacao:
        from motor_lake.assinatura import assinar as _assinar
        novo = _assinar(novo, atestacao)
    corpo = json.dumps(novo, ensure_ascii=False,
                       indent=1).encode("utf-8")
    chave_manifesto = f"{base}_manifesto.json"
    params_put = {}
    if cripto:
        params_put["criptografia"] = cripto
    if trava:
        params_put["retencao_legal"] = trava
    try:
        if hasattr(cliente, "put_se_etag"):
            try:
                cliente.put_se_etag(chave_manifesto, corpo, etag,
                                    **params_put)
            except _CondicionalNaoSuportado:
                atual, _e, _i = _ler_manifesto_etag(destino, cliente)
                if (atual or {}).get("versao") != vigente:
                    raise _ConflitoManifesto(chave_manifesto)
                cliente.put(chave_manifesto, corpo, **params_put)
        else:
            atual, _e, _i = _ler_manifesto_etag(destino, cliente)
            if (atual or {}).get("versao") != vigente:
                raise _ConflitoManifesto(chave_manifesto)
            cliente.put(chave_manifesto, corpo, **params_put)
    except _ConflitoManifesto as erro:
        _auditar(pasta_controle, {**registro, "estado": "falhou",
                                  "erro": "outra publicação trocou "
                                          "o manifesto no meio"})
        raise ErroTimeTravel(
            f"projeto '{nome}': outra publicação trocou o "
            "manifesto enquanto a restauração conferia a versão "
            "alvo; a foto vencedora continua apontada e esta "
            "restauração NÃO sobrescreveu nada (tentativa "
            "registrada na auditoria)") from erro
    except Exception as erro:
        _auditar(pasta_controle,
                 {**registro, "estado": "falhou",
                  "erro": str(erro)[:300]})
        raise
    _auditar(pasta_controle, {**registro, "estado": "concluida"})
    return {"projeto": nome, "versao_anterior": vigente,
            "versao_restaurada": versao_alvo,
            "arquivos": len(entradas),
            "auditoria": str(auditoria),
            **({"aviso_graca_rotacao": aviso_graca}
               if aviso_graca else {}),
            **({"criptografia": novo["criptografia"]}
               if cripto else {}),
            **({"retencao_legal": novo["retencao_legal"]}
               if trava else {}),
            "aviso": ("o ponteiro do espelho voltou para a foto "
                      f"{versao_alvo}; a foto {vigente} continua "
                      "no espelho como rollback (nada foi "
                      "apagado) e o lake local não foi reescrito "
                      "— rodar a esteira publica a foto local "
                      "atual por cima")}
