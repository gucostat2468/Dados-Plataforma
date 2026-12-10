"""Leitor unificado de planilhas (Excel, CSV, Parquet, JSON) para o motor_lake."""
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd


class ArquivoIlegivel(Exception):
    """Arquivo corrompido, vazio ou em formato que não pôde ser lido."""


@dataclass
class PlanilhaLida:
    colunas: list[str]
    linhas: list[dict]


def ler_planilha(caminho, aba=0, cabecalho_linha=1) -> PlanilhaLida:
    p = Path(caminho)
    ext = p.suffix.lower()
    try:
        cabecalho_linha = int(cabecalho_linha)
        if cabecalho_linha < 1:
            raise ArquivoIlegivel("cabecalho_linha precisa ser 1 ou maior")
        if ext in (".xlsx", ".xlsm", ".xls"):
            df = pd.read_excel(p, sheet_name=aba, header=cabecalho_linha - 1, dtype=object)
        elif ext == ".csv":
            df = None
            for enc in ("utf-8-sig", "utf-8", "latin-1"):
                for sep in (";", ",", "	"):
                    try:
                        cand = pd.read_csv(p, sep=sep, encoding=enc, header=cabecalho_linha - 1, dtype=object)
                        if len(cand.columns) > 1 or sep == "	":
                            df = cand
                            break
                    except Exception:  # noqa: BLE001, S112 - tenta os demais separadores e codificações
                        continue
                if df is not None:
                    break
            if df is None:
                df = pd.read_csv(p, header=cabecalho_linha - 1, dtype=object)
        elif ext == ".parquet":
            df = pd.read_parquet(p)
        elif ext == ".json":
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw = next((v for v in raw.values() if isinstance(v, list)), [raw])
            df = pd.DataFrame(raw)
        else:
            raise ArquivoIlegivel(f"Extensão não suportada: {ext}")
    except ArquivoIlegivel:
        raise
    except Exception as erro:
        raise ArquivoIlegivel(f"{type(erro).__name__}: {erro}") from erro

    if df is None or len(df.columns) == 0:
        return PlanilhaLida(colunas=[], linhas=[])

    cols = [
        f"coluna_{i+1}" if (c is None or str(c).startswith("Unnamed:")) else str(c).strip()
        for i, c in enumerate(df.columns)
    ]
    df.columns = cols
    df = df.where(pd.notna(df), None)
    linhas = [
        {"linha_origem": idx + cabecalho_linha + 1, "dados": dict(zip(cols, row))}
        for idx, row in enumerate(df.itertuples(index=False, name=None))
    ]
    return PlanilhaLida(colunas=cols, linhas=linhas)
