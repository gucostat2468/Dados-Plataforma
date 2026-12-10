"""Motor genérico de execução de camadas SQL (PostgreSQL) com validações e registro de publicação."""
from datetime import datetime
from pathlib import Path

from sqlalchemy import text

SCHEMAS_PADRAO = {"bronze": "bronze", "silver": "silver", "gold": "gold", "controle": "controle"}


def aplicar_schemas(sql: str, schemas: dict) -> str:
    out = sql
    for k in ("bronze", "silver", "gold", "controle"):
        if k in schemas and schemas[k] != k:
            out = out.replace(f"{k}.", f"{schemas[k]}.")
    return out


def _garantir_controle(conn, schema_ctrl: str) -> None:
    conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema_ctrl}"))
    conn.execute(text(f"""
        CREATE TABLE IF NOT EXISTS {schema_ctrl}.execucoes_camada (
            id SERIAL PRIMARY KEY,
            executado_em TIMESTAMP DEFAULT NOW(),
            camada TEXT NOT NULL,
            publicado BOOLEAN NOT NULL,
            detalhes TEXT
        )
    """))


def ultima_publicacao(engine, camada: str, schemas: dict | None = None) -> bool | None:
    sc = (schemas or SCHEMAS_PADRAO).get("controle", "controle")
    with engine.connect() as conn:
        existe = conn.execute(text("SELECT to_regclass(:t)"), {"t": f"{sc}.execucoes_camada"}).scalar()
        if not existe:
            return None
        return conn.execute(
            text(f"SELECT publicado FROM {sc}.execucoes_camada WHERE camada = :c ORDER BY id DESC LIMIT 1"),
            {"c": camada},
        ).scalar()


def executar_camada(engine, camada: str, pasta_sql: Path, validacoes: list, indicadores: dict, schemas: dict | None = None, preparar=None) -> dict:
    schemas = {**SCHEMAS_PADRAO, **(schemas or {})}
    sc = schemas["controle"]
    with engine.begin() as conn:
        for s in schemas.values():
            conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {s}"))
        _garantir_controle(conn, sc)
        if preparar:
            preparar(conn, schemas)
        for arq in sorted(Path(pasta_sql).glob("*.sql")):
            conn.execute(text(aplicar_schemas(arq.read_text(encoding="utf-8"), schemas)))

        res_val = []
        for regra, desc, sql_v in validacoes:
            val = int(conn.execute(text(aplicar_schemas(sql_v, schemas))).scalar() or 0)
            res_val.append({"regra": regra, "descricao": desc, "problemas": val, "aprovada": val == 0})
        res_ind = {
            k: conn.execute(text(aplicar_schemas(q, schemas))).scalar()
            for k, q in indicadores.items()
        }
        publicado = all(v["aprovada"] for v in res_val)
        conn.execute(
            text(f"INSERT INTO {sc}.execucoes_camada (executado_em, camada, publicado, detalhes) VALUES (:dt, :c, :p, :d)"),
            {"dt": datetime.now(), "c": camada, "p": publicado, "d": f"{sum(v['aprovada'] for v in res_val)}/{len(res_val)} validações"},
        )
    return {"camada": camada, "publicado": publicado, "validacoes": res_val, "indicadores": res_ind}
