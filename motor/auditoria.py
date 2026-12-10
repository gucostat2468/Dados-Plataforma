from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.conexao import quote_ident


def auditar_sql_silver_vs_gold(
    engine: Engine,
    schema_silver: str,
    schema_gold_stg: str,
    gold_info: dict,
) -> dict:
    """Trava Contábil SQL: confere matematicamente antes da publicação se:
    1) COUNT(silver) == COUNT(fato_gold)
    2) SUM(métricas numéricas silver) == SUM(fato_gold) com tolerância <= 0,01
    3) 0 órfãos em todas as chaves estrangeiras (FKs reais já garantem, mas auditamos explicitamente)
    """
    checagens: list[dict] = []
    divergencia_max = 0.0
    total_orfaos = 0

    with engine.connect() as conn:
        for nome_tab, meta in gold_info["tabelas"].items():
            if meta["tipo"] != "FATO":
                continue
            origem_tab = meta["origem"].split(".", 1)[-1]
            sil_fqn = f"{quote_ident(schema_silver)}.{quote_ident(origem_tab)}"
            gol_fqn = f"{quote_ident(schema_gold_stg)}.{quote_ident(nome_tab)}"

            c_sil = int(conn.execute(text(f"SELECT COUNT(*) FROM {sil_fqn}")).scalar() or 0)
            c_gol = int(conn.execute(text(f"SELECT COUNT(*) FROM {gol_fqn}")).scalar() or 0)
            checagens.append({
                "regra": f"Linhas: {schema_silver}.{origem_tab} == {nome_tab}",
                "esperado": c_sil,
                "encontrado": c_gol,
                "diferenca": abs(c_sil - c_gol),
                "ok": c_sil == c_gol,
            })

            # Colunas numéricas comuns (exceto chaves)
            cols_num = conn.execute(
                text("""
                    SELECT c1.column_name
                    FROM information_schema.columns c1
                    JOIN information_schema.columns c2
                      ON c1.column_name = c2.column_name
                    WHERE c1.table_schema = :s1 AND c1.table_name = :t1
                      AND c2.table_schema = :s2 AND c2.table_name = :t2
                      AND c1.data_type IN ('numeric', 'double precision', 'real', 'integer', 'bigint', 'smallint', 'money')
                      AND c1.column_name NOT LIKE 'id_%'
                      AND c1.column_name NOT LIKE 'sk_%'
                      AND c1.column_name NOT LIKE 'cod_%'
                """),
                {"s1": schema_silver, "t1": origem_tab, "s2": schema_gold_stg, "t2": nome_tab},
            ).scalars().all()

            for col in cols_num:
                s_sil = float(conn.execute(text(f"SELECT COALESCE(SUM({quote_ident(col)}::numeric), 0) FROM {sil_fqn}")).scalar() or 0.0)
                s_gol = float(conn.execute(text(f"SELECT COALESCE(SUM({quote_ident(col)}::numeric), 0) FROM {gol_fqn}")).scalar() or 0.0)
                diff = round(abs(s_sil - s_gol), 2)
                divergencia_max = max(divergencia_max, diff)
                checagens.append({
                    "regra": f"Soma({col}): Silver == {nome_tab}",
                    "esperado": round(s_sil, 2),
                    "encontrado": round(s_gol, 2),
                    "diferenca": diff,
                    "ok": diff <= 0.01,
                })

        # Conferir órfãos em todos os relacionamentos
        for rel in gold_info["relacionamentos"]:
            f_fqn = f"{quote_ident(schema_gold_stg)}.{quote_ident(rel['fato'])}"
            d_fqn = f"{quote_ident(schema_gold_stg)}.{quote_ident(rel['dim'])}"
            orf = int(conn.execute(text(f"""
                SELECT COUNT(*)
                FROM {f_fqn} f
                LEFT JOIN {d_fqn} d ON f.{quote_ident(rel['coluna_fato'])} = d.{quote_ident(rel['coluna_dim'])}
                WHERE d.{quote_ident(rel['coluna_dim'])} IS NULL
            """)).scalar() or 0)
            rel["orfaos"] = orf
            total_orfaos += orf
            checagens.append({
                "regra": f"Integridade {rel['fato']}.{rel['coluna_fato']} -> {rel['dim']}",
                "esperado": 0,
                "encontrado": orf,
                "diferenca": orf,
                "ok": orf == 0,
            })

    aprovado = all(c["ok"] for c in checagens)
    return {
        "status": "OK" if aprovado else "DIVERGENCIA",
        "aprovado": aprovado,
        "divergencia_max": round(divergencia_max, 2),
        "total_orfaos": total_orfaos,
        "checagens": checagens,
    }


def auditar_parquet_vs_gold(
    pasta_modelo_tmp: Path,
    gold_info: dict,
    reconciliacao: dict,
) -> dict:
    """Confere se os arquivos .parquet exportados têm exatamente a mesma contagem de linhas do schema Gold."""
    checagens = list(reconciliacao["checagens"])
    for nome_tab, meta in gold_info["tabelas"].items():
        pasta_tab = pasta_modelo_tmp / nome_tab
        df_pq = pd.read_parquet(pasta_tab)
        n_pq = len(df_pq)
        n_gold = int(meta["linhas"])
        checagens.append({
            "regra": f"Parquet == Postgres Gold ({nome_tab})",
            "esperado": n_gold,
            "encontrado": n_pq,
            "diferenca": abs(n_gold - n_pq),
            "ok": n_pq == n_gold,
        })

    aprovado = all(c["ok"] for c in checagens)
    return {
        **reconciliacao,
        "status": "OK" if aprovado else "DIVERGENCIA",
        "aprovado": aprovado,
        "checagens": checagens,
    }
