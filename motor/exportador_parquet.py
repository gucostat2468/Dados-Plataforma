import csv
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy.engine import Engine

from motor.conexao import quote_ident


def _exportar_dataframe_parquet(
    df: pd.DataFrame,
    pasta_tabela: Path,
    nome_tabela: str,
    particionar_por_ano: bool = False,
    coluna_data: str | None = None,
) -> list[str]:
    """Salva uma tabela em Parquet com compressão snappy, opcionalmente particionada por ano=AAAA."""
    pasta_tabela.mkdir(parents=True, exist_ok=True)
    arquivos: list[str] = []

    if particionar_por_ano and coluna_data and coluna_data in df.columns and len(df) > 0:
        tmp = df.copy()
        dt_s = pd.to_datetime(tmp[coluna_data], errors="coerce")
        tmp["_ano_part"] = dt_s.dt.year.fillna(0).astype(int)
        for ano, grp in tmp.groupby("_ano_part"):
            sub_dir = pasta_tabela / f"ano={ano}"
            sub_dir.mkdir(parents=True, exist_ok=True)
            arq = sub_dir / "part-0.parquet"
            grp.drop(columns=["_ano_part"]).to_parquet(arq, index=False, compression="snappy")
            arquivos.append(str(arq.relative_to(pasta_tabela.parent)))
    else:
        arq = pasta_tabela / f"{nome_tabela}.parquet"
        df.to_parquet(arq, index=False, compression="snappy")
        arquivos.append(str(arq.relative_to(pasta_tabela.parent)))
    return arquivos


def exportar_silver_parquet(
    engine: Engine,
    nome_banco: str,
    schema_silver: str,
    resumos_silver: list[dict],
    root_datalake: Path = Path("datalake_sql"),
) -> Path:
    pasta_sil = root_datalake / nome_banco / "01_silver"
    pasta_tmp = root_datalake / nome_banco / "01_silver_tmp"
    if pasta_tmp.exists():
        shutil.rmtree(pasta_tmp)
    pasta_tmp.mkdir(parents=True, exist_ok=True)
    pasta_quar = pasta_tmp / "_quarentena"
    pasta_quar.mkdir(parents=True, exist_ok=True)

    for res in resumos_silver:
        t = res["tabela"]
        df_s = pd.read_sql(f"SELECT * FROM {quote_ident(schema_silver)}.{quote_ident(t)}", engine)
        _exportar_dataframe_parquet(df_s, pasta_tmp / t, t)

        if res.get("linhas_quarentena", 0) > 0:
            qt = f"quarentena_{t}"
            df_q = pd.read_sql(f"SELECT * FROM {quote_ident(schema_silver)}.{quote_ident(qt)}", engine)
            df_q.to_parquet(pasta_quar / f"{t}_quarentena.parquet", index=False, compression="snappy")

    if pasta_sil.exists():
        shutil.rmtree(pasta_sil)
    os.replace(pasta_tmp, pasta_sil)
    return pasta_sil


def exportar_gold_parquet_staging(
    engine: Engine,
    nome_banco: str,
    schema_gold_stg: str,
    gold_info: dict,
    cfg_banco: dict,
    root_datalake: Path = Path("datalake_sql"),
) -> tuple[Path, dict]:
    """Exporta todo o Star Schema para uma pasta temporária modelo_tmp/ (para validação antes da publicação atômica)."""
    pasta_gold = root_datalake / nome_banco / "02_gold"
    pasta_gold.mkdir(parents=True, exist_ok=True)
    pasta_tmp = pasta_gold / "modelo_tmp"
    if pasta_tmp.exists():
        shutil.rmtree(pasta_tmp)
    pasta_tmp.mkdir(parents=True, exist_ok=True)

    lim_part = int(cfg_banco.get("particionar_fato_acima_de", 100_000))
    mapa_arquivos: dict[str, list[str]] = {}

    for nome_tab, meta in gold_info["tabelas"].items():
        df = pd.read_sql(f"SELECT * FROM {quote_ident(schema_gold_stg)}.{quote_ident(nome_tab)}", engine)
        particionar = (meta["tipo"] == "FATO") and (len(df) >= lim_part)
        arqs = _exportar_dataframe_parquet(
            df=df,
            pasta_tabela=pasta_tmp / nome_tab,
            nome_tabela=nome_tab,
            particionar_por_ano=particionar,
            coluna_data=meta.get("coluna_data"),
        )
        mapa_arquivos[nome_tab] = arqs

    return pasta_tmp, mapa_arquivos


def publicar_parquet_atomico(pasta_modelo_tmp: Path) -> Path:
    pasta_modelo = pasta_modelo_tmp.parent / "modelo"
    if pasta_modelo.exists():
        shutil.rmtree(pasta_modelo)
    os.replace(pasta_modelo_tmp, pasta_modelo)
    return pasta_modelo


def salvar_controle_e_manifesto(
    nome_banco: str,
    infos_origem: list,
    resumos_silver: list[dict],
    gold_info: dict,
    reconciliacao: dict,
    mapa_arquivos: dict,
    drift_alertas: list[dict],
    duracao_s: float,
    root_datalake: Path = Path("datalake_sql"),
) -> dict[str, Path]:
    pasta_ctrl = root_datalake / nome_banco / "_controle"
    pasta_gold = root_datalake / nome_banco / "02_gold"
    pasta_ctrl.mkdir(parents=True, exist_ok=True)
    pasta_gold.mkdir(parents=True, exist_ok=True)

    agora = datetime.now().isoformat()

    # 1. reconciliacao.json
    rec_path = pasta_ctrl / "reconciliacao.json"
    rec_path.write_text(json.dumps(reconciliacao, indent=2, ensure_ascii=False), encoding="utf-8")

    # 2. _manifesto.json (inclui retrato do schema de origem para detectar Schema Drift na próxima rodada)
    manifesto = {
        "banco": nome_banco,
        "executado_em": agora,
        "duracao_segundos": round(duracao_s, 2),
        "schema_origem": {
            info.nome: {c.nome: c.tipo_sql for c in info.colunas}
            for info in infos_origem
        },
        "schema_drift": drift_alertas,
        "silver": resumos_silver,
        "gold": {
            "tabelas": gold_info["tabelas"],
            "relacionamentos": gold_info["relacionamentos"],
            "arquivos_parquet": mapa_arquivos,
        },
        "reconciliacao": {
            "status": reconciliacao["status"],
            "divergencia_max": reconciliacao["divergencia_max"],
            "total_orfaos": reconciliacao["total_orfaos"],
        },
    }
    man_path = pasta_gold / "_manifesto.json"
    man_path.write_text(json.dumps(manifesto, indent=2, ensure_ascii=False), encoding="utf-8")

    # 3. _controle/execucoes.csv
    csv_path = pasta_ctrl / "execucoes.csv"
    novo = not csv_path.exists()
    tot_orig = sum(r["linhas_origem"] for r in resumos_silver)
    tot_sil = sum(r["linhas_silver"] for r in resumos_silver)
    tot_quar = sum(r["linhas_quarentena"] for r in resumos_silver)
    with csv_path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        if novo:
            w.writerow([
                "executado_em", "banco", "tabelas_origem", "linhas_origem",
                "linhas_silver", "linhas_quarentena", "tabelas_gold",
                "orfaos", "divergencia_max", "reconciliacao", "alertas_drift", "duracao_s",
            ])
        w.writerow([
            agora, nome_banco, len(resumos_silver), tot_orig,
            tot_sil, tot_quar, len(gold_info["tabelas"]),
            reconciliacao["total_orfaos"], reconciliacao["divergencia_max"],
            reconciliacao["status"], len(drift_alertas), round(duracao_s, 2),
        ])

    return {"reconciliacao": rec_path, "manifesto": man_path, "execucoes": csv_path}
