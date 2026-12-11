"""Leitor unificado e flexível de fontes para o motor_lake (Fase 5).

Cada cliente entrega dado de um jeito; a variação é absorvida aqui, sem o
restante da esteira precisar mudar:

- CSV: separador detectado entre ``; , \\t |`` e codificação entre
  utf-8-sig/utf-8/cp1252/latin-1, escolhendo a leitura mais consistente.
- Excel (.xlsx/.xlsm/.xls): aba por nome ou índice, cabeçalho fora da
  primeira linha e remoção opcional da linha de total/subtotal.
- JSON: lista de registros, objeto com lista dentro (caminho declarável
  em ``lista``, ex.: ``dados.itens``) e NDJSON (.jsonl/.ndjson).
- Parquet: leitura direta.

Toda leitura devolve ``metadados`` (formato, separador/codificação/aba,
hash SHA-256 e tamanho do arquivo) para o registro de linhagem
(ingestao/linhagem.py): de onde veio, quando foi lido e com qual regra.
"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

CODIFICACOES = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
SEPARADORES = (";", ",", "\t", "|")
_ROTULO_TOTAL = re.compile(r"^\s*(total|subtotal|total geral|geral)\b", re.IGNORECASE)


class ArquivoIlegivel(Exception):
    """Arquivo corrompido, vazio ou em formato que não pôde ser lido."""


@dataclass
class PlanilhaLida:
    colunas: list[str]
    linhas: list[dict]
    metadados: dict = field(default_factory=dict)


def _hash_arquivo(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for bloco in iter(lambda: fh.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def _ler_csv(p: Path, cabecalho_linha: int):
    """Escolhe (codificação, separador) pela leitura mais consistente."""
    melhor = None  # (pontos, df, enc, sep)
    for enc in CODIFICACOES:
        for sep in SEPARADORES:
            try:
                cand = pd.read_csv(p, sep=sep, encoding=enc,
                                   header=cabecalho_linha - 1, dtype=object)
            except Exception:  # noqa: BLE001, S112 - tenta as demais combinações
                continue
            if len(cand.columns) == 0:
                continue
            # Mais colunas e menos células vazias = leitura mais plausível.
            pontos = len(cand.columns) * 1000 - int(cand.isna().sum().sum())
            if melhor is None or pontos > melhor[0]:
                melhor = (pontos, cand, enc, sep)
    if melhor is None:
        raise ArquivoIlegivel("CSV não pôde ser lido em nenhuma codificação/separador")
    _, df, enc, sep = melhor
    return df, {"codificacao": enc, "separador": sep}


def _extrair_lista(raw, lista):
    if lista:
        atual = raw
        for parte in str(lista).split("."):
            if not isinstance(atual, dict) or parte not in atual:
                raise ArquivoIlegivel(f"caminho '{lista}' não existe no JSON")
            atual = atual[parte]
        raw = atual
    if isinstance(raw, dict):
        raw = next((v for v in raw.values() if isinstance(v, list)), [raw])
    if not isinstance(raw, list):
        raise ArquivoIlegivel("JSON não contém uma lista de registros")
    return raw


def _ler_json(p: Path, lista):
    if p.suffix.lower() in (".jsonl", ".ndjson"):
        registros = [json.loads(linha) for linha in
                     p.read_text(encoding="utf-8-sig").splitlines() if linha.strip()]
        return pd.DataFrame(registros), {"formato_json": "ndjson"}
    raw = json.loads(p.read_text(encoding="utf-8-sig"))
    return pd.DataFrame(_extrair_lista(raw, lista)), {"formato_json": "json"}


def _remover_linhas_total(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    if df.empty or len(df.columns) == 0:
        return df, 0
    primeira = df.iloc[:, 0].astype(object)
    mascara = primeira.map(lambda v: bool(_ROTULO_TOTAL.match(str(v))) if v is not None else False)
    removidas = int(mascara.sum())
    return df[~mascara].reset_index(drop=True), removidas


def ler_planilha(caminho, aba=0, cabecalho_linha=1, remover_linha_total=False,
                 lista=None) -> PlanilhaLida:
    p = Path(caminho)
    ext = p.suffix.lower()
    metadados = {"arquivo": p.name, "formato": ext.lstrip("."),
                 "cabecalho_linha": cabecalho_linha}
    try:
        cabecalho_linha = int(cabecalho_linha)
        if cabecalho_linha < 1:
            raise ArquivoIlegivel("cabecalho_linha precisa ser 1 ou maior")
        metadados["cabecalho_linha"] = cabecalho_linha
        if ext in (".xlsx", ".xlsm", ".xls"):
            df = pd.read_excel(p, sheet_name=aba, header=cabecalho_linha - 1, dtype=object)
            metadados["aba"] = aba
        elif ext in (".csv", ".tsv"):
            df, extra = _ler_csv(p, cabecalho_linha)
            metadados.update(extra)
        elif ext == ".parquet":
            df = pd.read_parquet(p)
        elif ext in (".json", ".jsonl", ".ndjson"):
            df, extra = _ler_json(p, lista)
            metadados.update(extra)
        else:
            raise ArquivoIlegivel(f"Extensão não suportada: {ext}")
    except ArquivoIlegivel:
        raise
    except Exception as erro:
        raise ArquivoIlegivel(f"{type(erro).__name__}: {erro}") from erro

    if p.exists():
        metadados["sha256"] = _hash_arquivo(p)
        metadados["tamanho_bytes"] = p.stat().st_size
    if df is None or len(df.columns) == 0:
        return PlanilhaLida(colunas=[], linhas=[], metadados=metadados)

    cols = [
        f"coluna_{i+1}" if (c is None or str(c).startswith("Unnamed:")) else str(c).strip()
        for i, c in enumerate(df.columns)
    ]
    df.columns = cols
    removidas = 0
    if remover_linha_total:
        df, removidas = _remover_linhas_total(df)
    metadados["linhas_total_removidas"] = removidas
    df = df.where(pd.notna(df), None)
    linhas = [
        {"linha_origem": idx + cabecalho_linha + 1, "dados": dict(zip(cols, row))}
        for idx, row in enumerate(df.itertuples(index=False, name=None))
    ]
    metadados["linhas_lidas"] = len(linhas)
    metadados["colunas"] = cols
    return PlanilhaLida(colunas=cols, linhas=linhas, metadados=metadados)
