"""Chave de partição declarada no lake (dataset Parquet particionado).

Antes, declarar ``modelo.particoes`` era ignorado em silêncio: a tabela
continuava num arquivo Parquet único, sem poda de leitura — quem
declarava partição por ano achando que a leitura de um ano só abriria
aquele pedaço continuava varrendo a tabela inteira, e coluna
mascarada como partição (valor pessoal no nome da pasta!) passava sem
aviso.

Agora o declarado vira dataset Hive conferido:

.. code-block:: yaml

    modelo:
      particoes:
        fato_vendas: [ano]        # ano/ano_mes/mes derivam da data
        dim_loja: [regiao]        # atributo da dimensão

A tabela sai em ``gold/modelo/fato_vendas/ano=2026/dados.parquet``
(uma pasta por valor da chave, padrão Hive que Power BI/Spark/pyarrow
leem) em vez do arquivo único ``fato_vendas.parquet``. A leitura com
poda (``ler_particionado(pasta, filtros={"ano": 2026})``) só abre as
pastas que casam com o filtro — partição fora do filtro nem é lida,
mesmo se estiver corrompida. Schema evolution entre partições
(coluna nova numa foto mais nova) é unida na leitura, com vazio onde
a partição antiga não tinha a coluna; tipo conflitante na mesma
coluna (número numa partição, texto noutra) reprova nomeando a
coluna, em vez de converter em silêncio.

Limites honestos, repetidos no guia em linguagem simples: partição
não muda número nenhum nem o Excel/painel/DAX — só a organização do
Parquet. Valor da chave vai no nome da pasta, então coluna mascarada
(LGPD) como partição reprova. Partição demais (chave quase única)
vira milhares de arquivinhos e deixa a leitura mais lenta, não mais
rápida: há teto de partições por tabela e a data crua como chave
reprova (use ano/ano_mes).
"""
import shutil
from pathlib import Path
from urllib.parse import quote, unquote

DERIVADAS_DATA = ("ano", "ano_mes", "mes")
TETO_PARTICOES = 1000
_SEM_VALOR = "__sem_valor__"


class ErroParticao(Exception):
    """Partição declarada não pôde ser gravada/lida como declarado."""


def particoes_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    particoes = modelo.get("particoes")
    if not isinstance(particoes, dict):
        return {}
    saida = {}
    for tabela, cfg in particoes.items():
        if isinstance(cfg, dict):
            colunas = cfg.get("colunas") or []
        else:
            colunas = cfg or []
        saida[str(tabela)] = [str(c) for c in colunas] \
            if isinstance(colunas, list) else []
    return saida


def _com_derivadas(df, colunas):
    """Colunas derivadas da data (ano/ano_mes/mes) materializadas."""
    import pandas as pd

    df = df.copy()
    for coluna in colunas:
        if coluna in df.columns:
            continue
        if coluna in DERIVADAS_DATA and "data" in df.columns:
            datas = pd.to_datetime(df["data"], errors="coerce")
            if coluna == "ano":
                df[coluna] = datas.dt.year.astype("Int64")
            elif coluna == "mes":
                df[coluna] = datas.dt.month.astype("Int64")
            else:
                df[coluna] = datas.dt.strftime("%Y-%m")
        else:
            raise ErroParticao(
                f"coluna de partição '{coluna}' não está na tabela "
                "publicada nem deriva da data (ano/ano_mes/mes); "
                "confira modelo.particoes")
    return df


def _segmento(valor) -> str:
    import pandas as pd

    if valor is None or (not isinstance(valor, str)
                         and pd.isna(valor)):
        return _SEM_VALOR
    # valor vai para o nome da pasta: '/'/'..' não podem sair da
    # pasta da tabela (categoria maliciosa viraria caminho)
    return quote(str(valor), safe="")


def gravar_particionado(df, pasta, nome, colunas) -> dict:
    """Grava o dataset particionado; devolve o resumo da gravação.

    Valida teto e colisões de segmento ANTES de tocar no dataset
    anterior e grava em temporário irmão: falha não destrói a versão
    boa, e valores distintos que viram a mesma pasta (1 × "1",
    None × "__sem_valor__", Sul × sul) reprovam nomeando a colisão
    em vez de sobrescrever partição em silêncio.
    """
    import os
    import uuid

    if not str(nome).strip() or Path(str(nome)).name != str(nome) \
            or ".." in str(nome) or str(nome) in (".", ".."):
        raise ErroParticao(f"nome de tabela inválido: {nome!r}")
    colunas = [str(c) for c in colunas]
    df = _com_derivadas(df, colunas)
    destino = Path(pasta) / str(nome)
    grupos = df.groupby(colunas, dropna=False, sort=True) \
        if len(df) else []
    total_grupos = int(grupos.ngroups) if len(df) else 0
    if total_grupos > TETO_PARTICOES:
        raise ErroParticao(
            f"partição de '{nome}' por {colunas} geraria "
            f"{total_grupos} pastas (teto {TETO_PARTICOES}): chave "
            "quase única vira milhares de arquivinhos e a leitura "
            "fica mais lenta, não mais rápida — escolha chave com "
            "poucos valores (ano, ano_mes, região...)")
    chaves = []
    if len(df):
        for chave, grupo in grupos:
            chave = chave if isinstance(chave, tuple) else (chave,)
            chaves.append((chave, grupo))
    caminhos = {}
    for chave, _grupo in chaves:
        relativo = "/".join(f"{coluna}={_segmento(valor)}"
                            for coluna, valor in zip(colunas, chave))
        if relativo.casefold() in caminhos:
            raise ErroParticao(
                f"partição de '{nome}': valores distintos "
                f"{caminhos[relativo.casefold()]!r} e {chave!r} viram a "
                f"mesma pasta '{relativo}' — uma sobrescreveria a outra; "
                "padronize o tipo/caixa da chave antes de particionar")
        caminhos[relativo.casefold()] = chave
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.parent / f".tmp_{nome}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    arquivos, valores = [], []
    try:
        temporario.mkdir(parents=True)
        if len(df):
            for chave, grupo in chaves:
                caminho = temporario
                registro = {}
                for coluna, valor in zip(colunas, chave):
                    caminho = caminho / f"{coluna}={_segmento(valor)}"
                    registro[coluna] = None if _segmento(valor) == \
                        _SEM_VALOR else str(valor)
                caminho.mkdir(parents=True, exist_ok=True)
                arquivo = caminho / "dados.parquet"
                grupo.drop(columns=colunas).to_parquet(arquivo,
                                                       index=False)
                arquivos.append(arquivo.relative_to(temporario).as_posix())
                valores.append(registro)
        else:
            # tabela vazia: schema completo (com as colunas de partição),
            # sem inventar pasta de valor
            df.to_parquet(temporario / "dados.parquet", index=False)
            arquivos.append("dados.parquet")
        # troca atômica-ish: anterior só sai depois do novo pronto
        anterior = destino.parent / f".tmp_ant_{nome}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
        if destino.exists():
            destino.rename(anterior)
        try:
            temporario.rename(destino)
        except Exception:
            if anterior.exists() and not destino.exists():
                anterior.rename(destino)
            raise
        if anterior.exists():
            shutil.rmtree(anterior)
        unico = Path(pasta) / f"{nome}.parquet"
        if unico.exists():
            unico.unlink()
    finally:
        if temporario.exists():
            shutil.rmtree(temporario, ignore_errors=True)
    return {"tabela": str(nome), "colunas": colunas,
            "particoes": valores, "arquivos": arquivos,
            "linhas": int(len(df))}


def _valor_filtro(valor):
    return _segmento(valor)


def ler_particionado(caminho, filtros=None):
    """Lê dataset particionado com poda; arquivo único lê direto.

    ``filtros``: {coluna: valor} ou {coluna: [valores]} — só as
    pastas que casam são abertas. Schema evolution: colunas unidas
    entre partições (vazio onde a antiga não tinha); tipo conflitante
    na mesma coluna reprova nomeando a coluna."""
    import pandas as pd

    caminho = Path(caminho)
    if caminho.is_file():
        return pd.read_parquet(caminho)
    if not caminho.is_dir():
        raise ErroParticao(f"dataset particionado não encontrado: "
                           f"{caminho}")
    filtros = {str(k): (v if isinstance(v, (list, tuple, set))
                         else [v])
               for k, v in (filtros or {}).items()}
    colunas_particao = set()
    for arquivo in caminho.rglob("*.parquet"):
        for parte in arquivo.relative_to(caminho).parts[:-1]:
            if "=" in parte:
                colunas_particao.add(parte.partition("=")[0])
    desconhecidos = sorted(set(filtros) - colunas_particao)
    if desconhecidos and colunas_particao:
        raise ErroParticao(
            f"filtro de partição desconhecido: {desconhecidos} — "
            f"colunas de partição são {sorted(colunas_particao)}; "
            "typo no filtro devolveria tudo sem avisar")
    selecionados = []
    for arquivo in sorted(caminho.rglob("*.parquet")):
        relativo = arquivo.relative_to(caminho)
        particao, segmentos = {}, {}
        for parte in relativo.parts[:-1]:
            if "=" in parte:
                coluna, _, valor = parte.partition("=")
                segmentos[coluna] = valor
                particao[coluna] = unquote(valor)
        if any(coluna in segmentos
               and segmentos[coluna] not in
               {_segmento(v) for v in valores}
               for coluna, valores in filtros.items()):
            continue  # poda: pasta fora do filtro nem é aberta
        selecionados.append((arquivo, particao))
    if not selecionados:
        return pd.DataFrame()
    quadros = []
    tipos = {}
    for arquivo, particao in selecionados:
        quadro = pd.read_parquet(arquivo)
        for coluna, valor in particao.items():
            quadro[coluna] = None if valor == _SEM_VALOR else \
                _converter_valor(valor)
        for coluna in quadro.columns:
            if coluna in particao:
                continue
            tipo = str(quadro[coluna].dtype)
            familia = ("numero" if tipo.startswith(
                ("int", "float", "Int", "Float")) else
                "data" if tipo.startswith("datetime") else "texto")
            if coluna in tipos and tipos[coluna] != familia:
                raise ErroParticao(
                    f"coluna '{coluna}' tem tipo conflitante entre "
                    f"partições ({tipos[coluna]} numa, {familia} "
                    "noutra): schema evolution de tipo não é "
                    "convertida em silêncio — corrija a origem ou "
                    "republique a tabela inteira")
            tipos[coluna] = familia
        quadros.append(quadro)
    # união de colunas na ordem em que aparecem (schema evolution)
    colunas = []
    for quadro in quadros:
        for coluna in quadro.columns:
            if coluna not in colunas:
                colunas.append(coluna)
    return pd.concat([q.reindex(columns=colunas) for q in quadros],
                     ignore_index=True)


def _converter_valor(valor: str):
    try:
        return int(valor)
    except ValueError:
        return valor
