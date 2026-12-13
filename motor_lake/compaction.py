"""Compaction de arquivos pequenos do Bronze, declarado por tabela.

Antes, declarar ``compaction`` numa tabela era ignorado em silêncio:
milhares de arquivinhos (um CSV por dia/loja) eram relidos um a um a
cada rodada, e quem tentava consolidar na mão ou apagava os
originais (linhagem perdida: a linha não dizia mais de qual arquivo
veio) ou deixava o consolidado junto dos originais (cada linha
contava duas vezes).

Agora, com ``compaction: {minimo_arquivos: N}`` declarado na tabela:

.. code-block:: yaml

    tabelas:
      vendas:
        arquivos: "vendas_*.csv"
        compaction: {minimo_arquivos: 10}

- ao atingir o mínimo, os arquivos casados são consolidados num
  Parquet único em ``_compactado/<tabela>.parquet`` (pasta com ``_``
  = fora da esteira, não entra como arquivo novo), com
  ``_arquivo_origem``/``_linha_origem`` por linha — a rastreabilidade
  ``_arquivo``/``_linha`` do Silver continua apontando o arquivo e a
  linha física originais;
- o manifesto ``_compactado/<tabela>.manifesto.json`` registra cada
  arquivo de origem (caminho, SHA-256, tamanho, linhas, colunas);
- os originais NUNCA são apagados nem movidos (Bronze é foto do que
  chegou): nas rodadas seguintes a leitura usa o consolidado e pula
  os originais cobertos pelo manifesto — sem duplicar;
- arquivo novo que chega é lido normalmente ao lado do consolidado
  e, juntando o mínimo de novos, tudo é recompactado dos originais;
- se um arquivo coberto sumir ou mudar de conteúdo (hash diferente),
  o consolidado é IGNORADO inteiro e a leitura volta aos originais
  presentes — linha de arquivo removido nunca ressuscita pelo
  consolidado, e conteúdo alterado nunca é lido pela foto velha;
- arquivo ilegível não entra na consolidação em silêncio: a
  compaction não acontece e a leitura normal reporta o ilegível
  (que bloqueia a publicação, como sempre).

Limite honesto: o consolidado guarda os valores como texto estável
(a conversão de tipo continua sendo do tratamento, igual à leitura
direta); ele acelera a leitura de muitos arquivos pequenos, não
muda número nenhum — mesmo total, mesma quarentena, mesma linhagem.
"""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

VERSAO_FORMATO_COMPACTADO = 1


class ErroCompaction(Exception):
    """Compaction não pôde consolidar (mensagem para o usuário)."""


def compaction_declarada(tabela_cfg) -> dict | None:
    if not isinstance(tabela_cfg, dict):
        return None
    compaction = tabela_cfg.get("compaction")
    return compaction if isinstance(compaction, dict) else None


def minimo_arquivos(tabela_cfg) -> int:
    compaction = compaction_declarada(tabela_cfg) or {}
    minimo = compaction.get("minimo_arquivos")
    return minimo if isinstance(minimo, int) \
        and not isinstance(minimo, bool) and minimo >= 2 else 10


def caminhos_compactado(pasta_bronze, nome_tabela):
    pasta = Path(pasta_bronze) / "_compactado"
    return (pasta / f"{nome_tabela}.parquet",
            pasta / f"{nome_tabela}.manifesto.json")


def _hash(caminho) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloco)
    return h.hexdigest()


def ler_manifesto(pasta_bronze, nome_tabela) -> dict | None:
    _parquet, caminho_manifesto = caminhos_compactado(
        pasta_bronze, nome_tabela)
    try:
        manifesto = json.loads(
            caminho_manifesto.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(manifesto, dict) \
            or not isinstance(manifesto.get("arquivos"), list):
        return None
    return manifesto


def _texto_estavel(valor):
    if valor is None:
        return None
    try:
        import pandas as pd
        if pd.isna(valor):
            return None
    except (TypeError, ValueError):
        pass
    return valor if isinstance(valor, str) else str(valor)


def compactar(pasta_bronze, nome_tabela, arquivos, tabela_cfg,
              particoes_por_arquivo=None):
    """Consolida os arquivos num Parquet + manifesto. Devolve o manifesto.

    Arquivo ilegível levanta ErroCompaction nomeando o arquivo e
    NADA é gravado (consolidado parcial esconderia o problema)."""
    import pandas as pd

    from ingestao.leitor import ArquivoIlegivel, ler_planilha

    pasta_bronze = Path(pasta_bronze)
    blocos, registros = [], []
    for caminho in arquivos:
        caminho = Path(caminho)
        try:
            lida = ler_planilha(
                caminho, aba=tabela_cfg.get("aba", 0),
                cabecalho_linha=tabela_cfg.get("cabecalho_linha", 1),
                remover_linha_total=bool(
                    tabela_cfg.get("remover_linha_total")),
                lista=tabela_cfg.get("lista"),
                membro_zip=tabela_cfg.get("membro_zip"))
        except ArquivoIlegivel as erro:
            raise ErroCompaction(
                f"compaction de '{nome_tabela}' não consolidou: "
                f"{caminho.name} ilegível ({erro}); nada foi "
                "gravado e a leitura segue pelos originais") from erro
        df = lida.df.copy()
        for nome_part, valor_part in (
                (particoes_por_arquivo or {}).get(caminho) or {}).items():
            if nome_part not in df.columns:
                df[nome_part] = valor_part
        colunas = list(df.columns)
        for coluna in colunas:
            df[coluna] = df[coluna].map(_texto_estavel)
        df["_arquivo_origem"] = caminho.name
        df["_linha_origem"] = (
            df.index + int(tabela_cfg.get("cabecalho_linha", 1)) + 1)
        blocos.append(df)
        registros.append({
            "arquivo": caminho.relative_to(pasta_bronze).as_posix()
            if caminho.is_relative_to(pasta_bronze) else caminho.name,
            "nome": caminho.name,
            "sha256": _hash(caminho),
            "tamanho_bytes": caminho.stat().st_size,
            "linhas": int(len(df)),
            "colunas": [str(c) for c in colunas]})
    consolidado = (pd.concat(blocos, ignore_index=True, sort=False)
                   if blocos else pd.DataFrame(
                       columns=["_arquivo_origem", "_linha_origem"]))
    manifesto = {
        "versao_formato": VERSAO_FORMATO_COMPACTADO,
        "tabela": nome_tabela,
        "gerado_em": datetime.now(timezone.utc).isoformat(
            timespec="seconds"),
        "arquivos": registros,
        "linhas_total": int(len(consolidado)),
        "colunas": [str(c) for c in consolidado.columns
                    if c not in ("_arquivo_origem", "_linha_origem")]}
    caminho_parquet, caminho_manifesto = caminhos_compactado(
        pasta_bronze, nome_tabela)
    caminho_parquet.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho_parquet.with_suffix(".parquet.tmp")
    consolidado.to_parquet(temporario, index=False)
    # hash do próprio consolidado: adulteração/corrupção com mesmo nº
    # de linhas não passa como verdade
    manifesto["sha256_consolidado"] = _hash(temporario)
    os.replace(temporario, caminho_parquet)
    temporario_json = caminho_manifesto.with_suffix(".json.tmp")
    temporario_json.write_text(
        json.dumps(manifesto, ensure_ascii=False, indent=1),
        encoding="utf-8")
    os.replace(temporario_json, caminho_manifesto)
    return manifesto


def usar_compactado(pasta_bronze, nome_tabela, arquivos_atuais):
    """(df, manifesto, cobertos) se o consolidado vale; senão (None, ...).

    Vale quando todo arquivo do manifesto continua presente com o
    mesmo hash — os cobertos são pulados na leitura (sem duplicar) e
    arquivo novo ao lado é lido normalmente. Arquivo coberto ausente
    ou alterado invalida o consolidado inteiro (nada ressuscita)."""
    import pandas as pd

    manifesto = ler_manifesto(pasta_bronze, nome_tabela)
    caminho_parquet, _ = caminhos_compactado(pasta_bronze, nome_tabela)
    if manifesto is None or not caminho_parquet.is_file():
        return None, None, set()
    if manifesto.get("sha256_consolidado") != _hash(caminho_parquet):
        return None, None, set()  # consolidado adulterado: originais
    atuais = {}
    for caminho in arquivos_atuais:
        caminho = Path(caminho)
        relativo = caminho.relative_to(pasta_bronze).as_posix() \
            if caminho.is_relative_to(Path(pasta_bronze)) \
            else caminho.name
        atuais[relativo] = (caminho, _hash(caminho))
    cobertos = set()
    for registro in manifesto["arquivos"]:
        atual = atuais.get(registro.get("arquivo"))
        if atual is None or atual[1] != registro.get("sha256"):
            return None, None, set()
        cobertos.add(atual[0])
    try:
        df = pd.read_parquet(caminho_parquet)
    except Exception:  # noqa: BLE001 - consolidado quebrado: originais
        return None, None, set()
    if "_arquivo_origem" not in df.columns \
            or "_linha_origem" not in df.columns \
            or len(df) != manifesto.get("linhas_total"):
        return None, None, set()
    return df, manifesto, cobertos


# --- Compaction do espelho em nuvem, por região (rodada 122) --------
#
# Antes, sincronizar bidirecional nunca consolidava os arquivos
# pequenos do espelho: cada região acumulava milhares de objetos
# miúdos (um por arquivo da foto) e quem consolidava na mão num
# lado criava objeto que o outro lado não conhecia — ou o manifesto
# novo herdava o campo ``compaction`` antigo afirmando regra que
# ninguém aplicava naquela região. Agora cada região declara a sua
# (``nuvem.compaction`` no primário,
# ``replicacao_bidirecional[.regioes[]].compaction`` no outro lado):
# depois de convergir, cada lado consolida os próprios arquivos
# pequenos num objeto único determinístico em ``compactado/``, com
# a chave/classe/trava DESTA região, conferido por hash na volta.
# Original nunca é apagado nem sai do manifesto (compaction não é
# vacuum: apagar é regra separada, com idade mínima e rollback);
# conflito manual não compacta nada (arquivo pequeno pode ser o
# lado do conflito); manifesto que declara compaction sem
# declaração do lado reprova antes de copiar; o manifesto novo
# registra só a regra do próprio lado. Simulação audita sem subir
# objeto nenhum.


def resolver_espelho(cfg, contexto: str = "compaction") -> dict:
    cfg = cfg or {}
    minimo = cfg.get("minimo_arquivos", 10)
    tamanho = cfg.get("tamanho_maximo_kb", 1024)
    simulacao = cfg.get("simulacao", False)
    if not isinstance(minimo, int) or isinstance(minimo, bool) \
            or minimo < 2:
        raise ErroCompaction(
            f"{contexto}: minimo_arquivos inteiro de 2 para cima "
            f"(veio {minimo!r}) — consolidar 1 arquivo não "
            "consolida nada")
    if not isinstance(tamanho, int) or isinstance(tamanho, bool) \
            or not 1 <= tamanho <= 1048576:
        raise ErroCompaction(
            f"{contexto}: tamanho_maximo_kb inteiro de 1 a "
            f"1048576 (veio {tamanho!r}) — arquivo grande não é "
            "arquivo pequeno")
    if not isinstance(simulacao, bool):
        raise ErroCompaction(
            f"{contexto}: simulacao true ou false (veio "
            f"{simulacao!r})")
    return {"minimo_arquivos": minimo,
            "tamanho_maximo_kb": tamanho,
            "simulacao": simulacao}


def compaction_espelho_declarada(projeto) -> dict | None:
    nuvem = (projeto or {}).get("nuvem")
    if not isinstance(nuvem, dict):
        return None
    cfg = nuvem.get("compaction")
    return cfg if isinstance(cfg, dict) and cfg else None


def _pacote_deterministico(pequenos: dict) -> bytes:
    """ZIP estável (ordem, data e compressão fixas) dos pequenos."""
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w",
                         zipfile.ZIP_DEFLATED) as pacote:
        for relativo in sorted(pequenos):
            info = zipfile.ZipInfo(relativo,
                                   date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            pacote.writestr(info, pequenos[relativo])
    return buffer.getvalue()


def aplicar_espelho(destino, cliente, dados_por_relativo, regra,
                    criptografia=None, arquivamento=None,
                    retencao_legal=None) -> dict:
    """Consolida os arquivos pequenos de um lado, sem apagar nada.

    ``dados_por_relativo`` é a foto convergida deste lado
    ({relativo: bytes}). Abaixo do mínimo, nada sobe e o registro
    nomeia a contagem. O objeto consolidado mora em
    ``compactado/<hash>.zip`` (fora de ``versoes/``: vacuum de
    versões antigas nunca o alcança) e sobe com a
    criptografia/classe/trava declaradas DESTA região, conferido
    por hash relendo o objeto. Devolve o registro da consolidação."""
    teto = regra["tamanho_maximo_kb"] * 1024
    pequenos = {rel: dados for rel, dados
                in sorted((dados_por_relativo or {}).items())
                if len(dados) <= teto}
    registro = {"minimo_arquivos": regra["minimo_arquivos"],
                "tamanho_maximo_kb": regra["tamanho_maximo_kb"],
                "simulacao": regra["simulacao"],
                "arquivos_pequenos": len(pequenos),
                "arquivos_compactados": 0,
                "bytes_originais": sum(len(d)
                                       for d in pequenos.values())}
    if len(pequenos) < regra["minimo_arquivos"]:
        registro["aviso"] = (
            f"{len(pequenos)} arquivo(s) pequeno(s), abaixo do "
            f"mínimo declarado de {regra['minimo_arquivos']}: "
            "nada foi consolidado nesta rodada")
        return registro
    pacote = _pacote_deterministico(pequenos)
    sha = hashlib.sha256(pacote).hexdigest()
    prefixo = destino["prefixo"]
    base = f"{prefixo}/" if prefixo else ""
    chave = f"{base}compactado/{sha[:16]}.zip"
    registro.update({"objeto": chave, "sha256": sha,
                     "bytes_compactado": len(pacote),
                     "arquivos": sorted(pequenos)})
    if regra["simulacao"]:
        registro["arquivos_que_compactaria"] = len(pequenos)
        return registro
    existente = cliente.get(chave) \
        if hasattr(cliente, "get") else None
    if existente is None or hashlib.sha256(
            existente).hexdigest() != sha:
        cliente.put(
            chave, pacote,
            **({"criptografia": criptografia}
               if criptografia else {}),
            **({"arquivamento": arquivamento}
               if arquivamento else {}),
            **({"retencao_legal": retencao_legal}
               if retencao_legal else {}))
        relido = cliente.get(chave)
        if relido is None or hashlib.sha256(
                relido).hexdigest() != sha:
            raise ErroCompaction(
                f"compaction: objeto consolidado '{chave}' não "
                "confere com o hash depois de subir; os "
                "originais continuam intactos e nada foi "
                "apagado")
    registro["arquivos_compactados"] = len(pequenos)
    return registro


def aplicar_compaction(nome, projeto, destino, pasta_controle,
                       cliente=None, agora=None) -> dict | None:
    """Consolida os pequenos do manifesto vigente, sem republicar.

    Rodada 128: antes, a compaction do espelho só consolidava ao
    publicar/sincronizar — espelho antigo cheio de arquivo
    pequeno nunca consolidava sem republicar a foto inteira (e
    republicar com o manifesto antigo fora da graça da rotação é
    recusado, então nem isso). Agora a consolidação avulsa lê o
    manifesto vigente, confere assinatura e graça antes de
    consolidar (consolidar é confiar no ponteiro: manifesto
    adulterado, assinado sem declaração no projeto ou fora do
    prazo de graça não vira base de consolidação — não consolida
    nada e audita o porquê em ``limpeza.jsonl``; dentro da graça
    consolida avisando a data limite). Objeto pequeno é relido e
    conferido por hash contra o manifesto antes de entrar no
    pacote; original nunca é apagado nem sai do manifesto, o
    manifesto não é trocado nem re-assinado (continua
    verificável para leitura em qualquer idade) e o consolidado
    mora em ``compactado/``. Devolve o registro auditado; None
    se nada foi declarado."""
    import time

    cfg = compaction_espelho_declarada(projeto)
    if not cfg:
        return None
    regra = resolver_espelho(cfg, f"projeto '{nome}' nuvem.compaction")
    agora = time.time() if agora is None else agora
    from motor_lake.nuvem import _cliente, _ler_manifesto_etag
    cliente = cliente if cliente is not None else _cliente(destino)
    manifesto, _etag, ilegivel = _ler_manifesto_etag(destino, cliente)
    registro = {
        "versao_formato": 1,
        "quando": datetime.fromtimestamp(
            agora, timezone.utc).isoformat(),
        "projeto": nome,
        "regra_declarada": {"compaction": dict(cfg)},
        "compaction": {"minimo_arquivos": regra["minimo_arquivos"],
                       "tamanho_maximo_kb":
                           regra["tamanho_maximo_kb"],
                       "simulacao": regra["simulacao"],
                       "arquivos_compactados": 0},
        "bytes_liberados": 0,
    }
    compaction = registro["compaction"]

    def _auditar_e_devolver():
        from motor_lake.retencao import _auditar as _auditar_limpeza
        _auditar_limpeza(Path(pasta_controle), registro)
        return registro

    if ilegivel or not manifesto:
        compaction["aviso"] = (
            "manifesto do espelho ausente/ilegível: compaction "
            "não consolidou nada (sem ponteiro legível não dá "
            "para saber quais arquivos são a foto vigente)")
        return _auditar_e_devolver()
    # graça/assinatura do manifesto antigo: consolidar é confiar
    # no ponteiro — mesma trava do vacuum avulso (rodada 123)
    aviso_graca = None
    if isinstance(manifesto.get("assinatura"), dict):
        nuvem_cfg = (projeto or {}).get("nuvem")
        cfg_assinatura = nuvem_cfg.get("assinatura") \
            if isinstance(nuvem_cfg, dict) else None
        if not cfg_assinatura:
            compaction["aviso"] = (
                "manifesto do espelho assinado, mas o projeto "
                "não declara nuvem.assinatura: compaction não "
                "consolidou nada sem conferir a assinatura do "
                "ponteiro (manifesto adulterado consolidaria a "
                "foto errada); declare a assinatura para "
                "consolidar")
            return _auditar_e_devolver()
        from motor_lake.assinatura import (ErroAssinatura,
                                           estado_rotacao,
                                           graca_ate, verificar)
        from motor_lake.assinatura import resolver as _resolver_ass
        try:
            atestacao = _resolver_ass(
                cfg_assinatura, f"projeto '{nome}' compaction")
        except ErroAssinatura as erro:
            compaction["aviso"] = (
                f"assinatura do manifesto não resolvida "
                f"({erro}): compaction não consolidou nada")
            return _auditar_e_devolver()
        if verificar(manifesto, atestacao) != "valida":
            compaction["aviso"] = (
                "assinatura do manifesto do espelho NÃO "
                "confere (adulterado ou chave trocada sem "
                "declarar a anterior): compaction não "
                "consolidou nada — ponteiro que não confere "
                "não vira foto consolidada")
            return _auditar_e_devolver()
        estado = estado_rotacao(manifesto, atestacao)
        if estado in ("rotacao_devida_fora_da_graca",
                      "anterior_fora_da_janela"):
            limite = graca_ate(manifesto, atestacao)
            compaction["aviso"] = (
                "rotação Ed25519 devida fora do prazo de graça"
                + (f" (graça até {limite.isoformat()})"
                   if limite else "")
                + ": compaction não consolidou nada com o "
                "manifesto antigo fora da graça — ele continua "
                "verificável para leitura, mas não vira base "
                "de consolidação; gere um par novo, declare a "
                "pública atual em chave_publica_env_anterior, "
                "publique de novo e só então consolide")
            return _auditar_e_devolver()
        if estado in ("rotacao_devida",
                      "rotacao_devida_na_graca"):
            limite = graca_ate(manifesto, atestacao)
            aviso_graca = (
                "rotação Ed25519 devida: compaction consolidou "
                "dentro do prazo de graça"
                + (f" (graça até {limite.isoformat()})"
                   if limite else "")
                + " — gere um par novo e declare a pública "
                "atual em chave_publica_env_anterior; passada "
                "a graça, a compaction para de consolidar")
    # relê os pequenos do manifesto conferindo hash: objeto que
    # não confere não entra no pacote em silêncio
    teto = regra["tamanho_maximo_kb"] * 1024
    dados = {}
    for relativo, entrada in sorted(
            (manifesto.get("arquivos") or {}).items()):
        entrada = entrada or {}
        tamanho = entrada.get("tamanho")
        if isinstance(tamanho, int) and tamanho > teto:
            continue
        chave = entrada.get("chave")
        if not chave:
            continue
        corpo = cliente.get(chave) if hasattr(cliente, "get") \
            else None
        if corpo is None:
            compaction["aviso"] = (
                f"objeto '{relativo}' do manifesto não foi "
                "encontrado no espelho: compaction não "
                "consolidou nada (foto incompleta não vira "
                "pacote)")
            return _auditar_e_devolver()
        if entrada.get("sha256") and hashlib.sha256(
                corpo).hexdigest() != entrada["sha256"]:
            compaction["aviso"] = (
                f"objeto '{relativo}' não confere com o hash "
                "do manifesto: compaction não consolidou nada "
                "(conteúdo alterado não entra na foto "
                "consolidada)")
            return _auditar_e_devolver()
        dados[relativo] = corpo
    resultado = aplicar_espelho(destino, cliente, dados, regra)
    if aviso_graca:
        resultado["aviso"] = (resultado.get("aviso") + "; "
                              if resultado.get("aviso") else "") \
            + aviso_graca
    registro["compaction"] = resultado
    return _auditar_e_devolver()
