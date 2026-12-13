import csv
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import eh_coluna_lgpd
from motor.conexao import quote_ident
from motor.contrato_semantico_sql import metadados_colunas_normalizados
from motor.silver_sql import normalizar_nome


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
            arquivos.append(arq.relative_to(pasta_tabela.parent).as_posix())
    else:
        arq = pasta_tabela / f"{nome_tabela}.parquet"
        df.to_parquet(arq, index=False, compression="snappy")
        arquivos.append(arq.relative_to(pasta_tabela.parent).as_posix())
    return arquivos


def exportar_silver_parquet(
    engine: Engine,
    nome_banco: str,
    schema_silver: str,
    resumos_silver: list[dict],
    root_datalake: Path = Path("datalake_sql"),
    cfg_banco: dict | None = None,
    pasta_staging: Path | None = None,
) -> Path:
    if not nome_banco or Path(str(nome_banco)).name != str(nome_banco) \
            or str(nome_banco) in (".", ".."):
        raise ValueError(f"nome de banco inválido para exportar: {nome_banco!r}")
    pasta_tmp = pasta_staging or (root_datalake / nome_banco / "01_silver_tmp")
    if pasta_tmp.exists():
        shutil.rmtree(pasta_tmp)
    pasta_tmp.mkdir(parents=True, exist_ok=True)
    pasta_quar = pasta_tmp / "_quarentena"
    pasta_quar.mkdir(parents=True, exist_ok=True)

    for res in resumos_silver:
        t = res["tabela"]
        regra = (cfg_banco or {}).get("regras_tabelas", {}).get(res.get("tabela_origem", t), {})
        declaradas = metadados_colunas_normalizados(regra)

        def coluna_restrita(nome: str, declaradas: dict = declaradas) -> bool:
            classificacao = str(declaradas.get(normalizar_nome(nome), {}).get("classificacao", "")).upper()
            return eh_coluna_lgpd(nome) or classificacao in {
                "CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL",
            }

        with engine.connect() as conn:
            cols = conn.execute(text("""
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = :schema AND table_name = :tabela ORDER BY ordinal_position
            """), {"schema": schema_silver, "tabela": t}).scalars().all()
        cols_publicas = [c for c in cols if not coluna_restrita(c)]
        if cols_publicas:
            selecao = ", ".join(quote_ident(c) for c in cols_publicas)
            consulta = f"SELECT {selecao} FROM {quote_ident(schema_silver)}.{quote_ident(t)}"
            _exportar_consulta_parquet(engine, consulta, pasta_tmp / t, batch_size=50_000)

        if res.get("linhas_quarentena_total", res.get("linhas_quarentena", 0)) > 0:
            qt = f"quarentena_{t}"
            with engine.connect() as conn:
                cols_q = conn.execute(text("""
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema = :schema AND table_name = :tabela ORDER BY ordinal_position
                """), {"schema": schema_silver, "tabela": qt}).scalars().all()
            cols_q_publicas = [c for c in cols_q if not coluna_restrita(c)]
            if cols_q_publicas:
                selecao_q = ", ".join(quote_ident(c) for c in cols_q_publicas)
                consulta_q = f"SELECT {selecao_q} FROM {quote_ident(schema_silver)}.{quote_ident(qt)}"
                _exportar_consulta_parquet(engine, consulta_q, pasta_quar / f"{t}_quarentena", batch_size=50_000)

    return pasta_tmp


def exportar_gold_parquet_staging(
    engine: Engine,
    nome_banco: str,
    schema_gold_stg: str,
    gold_info: dict,
    cfg_banco: dict,
    root_datalake: Path = Path("datalake_sql"),
    pasta_staging: Path | None = None,
) -> tuple[Path, dict]:
    """Exporta todas as tabelas Gold para modelo_tmp/ antes da validação e publicação atômica."""
    if not nome_banco or Path(str(nome_banco)).name != str(nome_banco) \
            or str(nome_banco) in (".", ".."):
        raise ValueError(f"nome de banco inválido para exportar: {nome_banco!r}")
    pasta_gold = root_datalake / nome_banco / "02_gold"
    pasta_gold.mkdir(parents=True, exist_ok=True)
    pasta_tmp = pasta_staging or (pasta_gold / "modelo_tmp")
    if pasta_tmp.exists():
        shutil.rmtree(pasta_tmp)
    pasta_tmp.mkdir(parents=True, exist_ok=True)

    lim_part = int(cfg_banco.get("particionar_fato_acima_de", 100_000))
    mapa_arquivos: dict[str, list[str]] = {}

    for nome_tab, meta in gold_info["tabelas"].items():
        particionar = (meta["tipo"] == "FATO") and (int(meta["linhas"]) >= lim_part)
        consulta = f"SELECT * FROM {quote_ident(schema_gold_stg)}.{quote_ident(nome_tab)}"
        arqs = _exportar_consulta_parquet(
            engine, consulta, pasta_tmp / nome_tab, batch_size=50_000,
            particionar_por_ano=particionar, coluna_data=meta.get("coluna_data"),
            pasta_relativa=pasta_tmp, layout_plano=True,
        )
        mapa_arquivos[nome_tab] = arqs

    return pasta_tmp, mapa_arquivos


def _exportar_consulta_parquet(
    engine: Engine,
    consulta: str,
    pasta_tabela: Path,
    batch_size: int = 50_000,
    particionar_por_ano: bool = False,
    coluna_data: str | None = None,
    pasta_relativa: Path | None = None,
    layout_plano: bool = False,
) -> list[str]:
    """Exporta uma consulta por lotes; RAM fica limitada ao tamanho configurado do lote."""
    pasta_tabela = Path(pasta_tabela)
    if layout_plano:
        pasta_tabela.parent.mkdir(parents=True, exist_ok=True)
    else:
        pasta_tabela.mkdir(parents=True, exist_ok=True)
    arquivos, contadores, lote = [], {}, 0
    arquivo_base = pasta_tabela.name
    pasta_destino = pasta_tabela.parent if layout_plano else pasta_tabela
    pasta_raiz_relativa = pasta_relativa or pasta_tabela.parent
    with engine.connect() as conn:
        stream = conn.execution_options(yield_per=batch_size)
        consulta_text = text(consulta)
        for df in pd.read_sql_query(consulta_text, stream, chunksize=batch_size):
            if particionar_por_ano and coluna_data and coluna_data in df.columns:
                anos = pd.to_datetime(df[coluna_data], errors="coerce").dt.year.fillna(0).astype(int)
                df = df.assign(_ano_part=anos)
                grupos = df.groupby("_ano_part", sort=True)
                for ano, grupo in grupos:
                    parte = contadores.get(int(ano), 0)
                    if layout_plano:
                        caminho = pasta_destino / f"{arquivo_base}__ano={ano}__part-{parte:05d}.parquet"
                    else:
                        alvo = pasta_tabela / f"ano={ano}"
                        alvo.mkdir(parents=True, exist_ok=True)
                        caminho = alvo / f"part-{parte:05d}.parquet"
                    grupo.drop(columns="_ano_part").to_parquet(caminho, index=False, compression="snappy")
                    contadores[int(ano)] = parte + 1
                    arquivos.append(caminho.relative_to(pasta_raiz_relativa).as_posix())
            else:
                nome = f"{arquivo_base}__part-{lote:05d}.parquet" if layout_plano else f"part-{lote:05d}.parquet"
                caminho = pasta_destino / nome if layout_plano else pasta_tabela / nome
                df.to_parquet(caminho, index=False, compression="snappy")
                arquivos.append(caminho.relative_to(pasta_raiz_relativa).as_posix())
            lote += 1
        if lote == 0:
            # Materializa um arquivo com schema mesmo quando a tabela está vazia.
            consulta_vazia = text(f"SELECT * FROM ({consulta}) AS _consulta_vazia LIMIT 0")
            vazio = pd.read_sql_query(consulta_vazia, conn)
            caminho = (pasta_destino / f"{arquivo_base}.parquet" if layout_plano
                       else pasta_tabela / "part-00000.parquet")
            vazio.to_parquet(caminho, index=False, compression="snappy")
            arquivos.append(caminho.relative_to(pasta_raiz_relativa).as_posix())
    if layout_plano and not particionar_por_ano and lote == 1:
        antigo = pasta_raiz_relativa / arquivos[0]
        final = pasta_destino / f"{arquivo_base}.parquet"
        antigo.replace(final)
        arquivos[0] = final.relative_to(pasta_raiz_relativa).as_posix()
    return arquivos


def publicar_parquet_atomico(pasta_modelo_tmp: Path) -> Path:
    pasta_modelo = pasta_modelo_tmp.parent / "modelo"
    publicar_parquets_atomico([(pasta_modelo_tmp, pasta_modelo)])
    return pasta_modelo


def publicar_parquets_atomico(publicacoes: list[tuple[Path, Path]], apos_publicar=None) -> list[Path]:
    """Troca diretorios Parquet e executa o commit PostgreSQL antes de remover backups."""
    import uuid

    run = uuid.uuid4().hex[:10]
    movidos: list[tuple[Path, Path | None]] = []
    try:
        for temporaria, destino in publicacoes:
            destino.parent.mkdir(parents=True, exist_ok=True)
            backup = destino.with_name(f".{destino.name}.backup_{run}") if destino.exists() else None
            if backup is not None:
                os.replace(destino, backup)
            try:
                os.replace(temporaria, destino)
            except Exception:
                if backup is not None and backup.exists():
                    os.replace(backup, destino)
                raise
            movidos.append((destino, backup))
        if apos_publicar is not None:
            apos_publicar()
    except Exception:
        for destino, backup in reversed(movidos):
            if destino.exists():
                shutil.rmtree(destino)
            if backup is not None and backup.exists():
                os.replace(backup, destino)
        raise
    for _, backup in movidos:
        if backup is not None and backup.exists():
            try:
                shutil.rmtree(backup)
            except OSError:
                # O commit ja terminou; o backup pode ser removido depois.
                pass
    return [destino for _, destino in publicacoes]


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
    metadados_execucao: dict | None = None,
) -> dict[str, Path]:
    pasta_ctrl = root_datalake / nome_banco / "_controle"
    pasta_gold = root_datalake / nome_banco / "02_gold"
    pasta_ctrl.mkdir(parents=True, exist_ok=True)
    pasta_gold.mkdir(parents=True, exist_ok=True)

    agora = datetime.now().isoformat()
    metadados_execucao = metadados_execucao or {}

    # 1. reconciliacao.json
    rec_path = pasta_ctrl / "reconciliacao.json"
    rec_path.write_text(json.dumps(reconciliacao, indent=2, ensure_ascii=False), encoding="utf-8")

    # 2. _manifesto.json (inclui retrato do schema de origem para detectar Schema Drift na próxima rodada)
    manifesto = {
        "banco": nome_banco,
        "run_id": metadados_execucao.get("run_id"),
        "responsavel": metadados_execucao.get("responsavel"),
        "versao_regras": metadados_execucao.get("versao_regras"),
        "origem": metadados_execucao.get("origem"),
        "destino_analitico": metadados_execucao.get("destino_analitico"),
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
            "relacionamentos_nao_publicados":
                gold_info.get("relacionamentos_nao_publicados") or [],
            "herancas": gold_info.get("herancas") or [],
            "colunas_nao_publicadas": gold_info.get("colunas_nao_publicadas") or [],
            "avisos_modelo": gold_info.get("avisos_modelo") or [],
            "calendario": gold_info.get("calendario") or {},
            "hierarquias": gold_info.get("hierarquias") or [],
            "seguranca": gold_info.get("seguranca") or [],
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
    tot_orig = sum(r["linhas_origem"] for r in resumos_silver)
    tot_sil = sum(r["linhas_silver"] for r in resumos_silver)
    tot_quar = sum(r["linhas_quarentena"] for r in resumos_silver)
    colunas = ["executado_em", "run_id", "banco", "responsavel", "versao_regras", "origem", "destino_analitico",
               "tabelas_origem", "linhas_origem", "linhas_silver", "linhas_quarentena", "tabelas_gold",
               "orfaos", "divergencia_max", "reconciliacao", "alertas_drift", "duracao_s"]
    antigos = []
    if csv_path.exists():
        with csv_path.open("r", newline="", encoding="utf-8-sig") as f:
            leitor = csv.DictReader(f, delimiter=";")
            antigos = list(leitor)
            colunas = list(dict.fromkeys((leitor.fieldnames or []) + colunas))
    nova_linha = {
        "executado_em": agora, "run_id": metadados_execucao.get("run_id", ""), "banco": nome_banco,
        "responsavel": metadados_execucao.get("responsavel", ""),
        "versao_regras": metadados_execucao.get("versao_regras", ""),
        "origem": metadados_execucao.get("origem", ""),
        "destino_analitico": metadados_execucao.get("destino_analitico", ""),
        "tabelas_origem": len(resumos_silver), "linhas_origem": tot_orig, "linhas_silver": tot_sil,
        "linhas_quarentena": tot_quar, "tabelas_gold": len(gold_info["tabelas"]),
        "orfaos": reconciliacao["total_orfaos"], "divergencia_max": reconciliacao["divergencia_max"],
        "reconciliacao": reconciliacao["status"], "alertas_drift": len(drift_alertas),
        "duracao_s": round(duracao_s, 2),
    }
    temporario_csv = csv_path.with_name(csv_path.name + ".tmp")
    with temporario_csv.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=colunas, delimiter=";", extrasaction="ignore")
        def _sem_formula(linha):
            # célula começando com =/+/-/@ vira fórmula no Excel
            return {k: ("'" + v if isinstance(v, str)
                        and v[:1] in ("=", "+", "-", "@", "\t") else v)
                    for k, v in linha.items()}
        w.writeheader()
        w.writerows(_sem_formula(linha) for linha in antigos)
        w.writerow(_sem_formula(nova_linha))
    os.replace(temporario_csv, csv_path)

    return {"reconciliacao": rec_path, "manifesto": man_path, "execucoes": csv_path}
