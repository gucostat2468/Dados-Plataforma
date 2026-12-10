from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela, eh_coluna_lgpd
from motor.conexao import quote_ident
from motor.silver_sql import normalizar_nome


def _colunas_silver(conn, schema_silver: str, tabela: str) -> list[dict]:
    rows = conn.execute(
        text("""
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_schema = :s AND table_name = :t
            ORDER BY ordinal_position
        """),
        {"s": schema_silver, "t": tabela},
    ).mappings().all()
    return [dict(r) for r in rows]


def construir_gold_staging(
    engine: Engine,
    infos: list[InfoTabela],
    cfg_banco: dict,
) -> dict:
    """Constrói o Star Schema completo em um schema temporário (dw_gold_staging) com:
    - Dimensões com sk_* PRIMARY KEY + membro desconhecido -1 ('Não informado', padrão Kimball)
    - dim_calendario automática cobrindo o intervalo de datas dos fatos
    - Fatos com sk_id PRIMARY KEY, FOREIGN KEYs reais e índices nas chaves de junção
    - Dicionário de dados gravado no Postgres via COMMENT ON TABLE / COMMENT ON COLUMN
    """
    schema_sil = cfg_banco.get("schema_silver", "dw_silver")
    schema_gold = cfg_banco.get("schema_gold", "dw_gold")
    schema_stg = f"{schema_gold}_staging"
    regras_tab = cfg_banco.get("regras_tabelas") or {}
    agora = datetime.now().strftime("%Y-%m-%d %H:%M")

    dims_info = [i for i in infos if i.papel_sugerido == "DIM"]
    fatos_info = [i for i in infos if i.papel_sugerido == "FATO"]
    if not fatos_info and infos:
        fatos_info = [infos[0]]
        dims_info = infos[1:]

    tabelas_criadas: dict[str, dict] = {}
    relacionamentos: list[dict] = []

    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_stg)} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {quote_ident(schema_stg)}"))

        # 1. Criar Dimensões (DIM_*)
        mapa_dim_pk: dict[str, dict] = {}  # chave_negocio -> {dim_nome, sk_col, tipo_pk}
        for info in dims_info:
            t_norm = normalizar_nome(info.nome)
            dim_nome = f"dim_{t_norm}"
            sk_col = f"sk_{t_norm}"
            cols = _colunas_silver(conn, schema_sil, t_norm)
            if not cols:
                continue

            # Proteção LGPD: exclui colunas pessoais sensíveis da camada Gold analítica
            cols_gold = [c for c in cols if not eh_coluna_lgpd(c["column_name"])]
            if not cols_gold:
                cols_gold = cols[:1]

            regra = regras_tab.get(info.nome, {})
            pk_neg = normalizar_nome(regra.get("chave") or (info.pks[0] if info.pks else cols_gold[0]["column_name"]))
            pk_info = next((c for c in cols_gold if c["column_name"] == pk_neg), cols_gold[0])
            pk_neg = pk_info["column_name"]

            col_defs = ", ".join(quote_ident(c["column_name"]) for c in cols_gold)
            dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dim_nome)}"
            sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"

            conn.execute(text(f"""
                CREATE TABLE {dim_fqn} AS
                SELECT
                    ROW_NUMBER() OVER (ORDER BY {quote_ident(pk_neg)})::bigint AS {quote_ident(sk_col)},
                    {col_defs}
                FROM (
                    SELECT DISTINCT ON ({quote_ident(pk_neg)}) {col_defs}
                    FROM {sil_fqn}
                    WHERE {quote_ident(pk_neg)} IS NOT NULL
                    ORDER BY {quote_ident(pk_neg)}
                ) sub
            """))

            # Inserir membro desconhecido -1 (padrão Kimball) para garantir 0 órfãos
            vals_unknown = ["-1::bigint"]
            for c in cols_gold:
                cn, dt = c["column_name"], c["data_type"].lower()
                if cn == pk_neg:
                    if dt in ("integer", "bigint", "smallint", "numeric"):
                        vals_unknown.append("-1")
                    else:
                        vals_unknown.append("'-1'")
                elif dt in ("character varying", "text", "character"):
                    vals_unknown.append("'Não informado'")
                else:
                    vals_unknown.append("NULL")

            conn.execute(text(
                f"INSERT INTO {dim_fqn} ({quote_ident(sk_col)}, {col_defs}) VALUES ({', '.join(vals_unknown)})"
            ))
            conn.execute(text(f"ALTER TABLE {dim_fqn} ADD PRIMARY KEY ({quote_ident(sk_col)})"))
            conn.execute(text(f"CREATE INDEX {quote_ident(f'idx_{dim_nome}_{pk_neg}')} ON {dim_fqn} ({quote_ident(pk_neg)})"))

            # Dicionário de dados vivo no PostgreSQL
            conn.execute(text(
                f"COMMENT ON TABLE {dim_fqn} IS 'Dimensão {dim_nome} gerada da camada Silver ({schema_sil}.{t_norm}) em {agora}. Inclui linha -1 (Não informado) padrão Kimball.'"
            ))
            conn.execute(text(
                f"COMMENT ON COLUMN {dim_fqn}.{quote_ident(sk_col)} IS 'Chave substituta (Surrogate Key) — PK da dimensão para relacionamento 1:N no Power BI.'"
            ))
            for c in cols_gold:
                desc_c = "Chave natural de negócio vinda do sistema de origem." if c["column_name"] == pk_neg else f"Atributo descritivo da dimensão {dim_nome}."
                conn.execute(text(f"COMMENT ON COLUMN {dim_fqn}.{quote_ident(c['column_name'])} IS '{desc_c}'"))

            linhas_dim = int(conn.execute(text(f"SELECT COUNT(*) FROM {dim_fqn}")).scalar() or 0)
            mapa_dim_pk[pk_neg] = {"dim_nome": dim_nome, "sk_col": sk_col, "pk_neg": pk_neg}
            tabelas_criadas[dim_nome] = {
                "tipo": "DIM",
                "linhas": linhas_dim,
                "pk": sk_col,
                "colunas": [sk_col] + [c["column_name"] for c in cols_gold],
                "origem": f"{schema_sil}.{t_norm}",
            }

        # 2. Detectar intervalo de datas dos FATOs e criar dim_calendario
        min_data, max_data = None, None
        fato_col_data: dict[str, str | None] = {}
        for info in fatos_info:
            t_norm = normalizar_nome(info.nome)
            cols = _colunas_silver(conn, schema_sil, t_norm)
            regra = regras_tab.get(info.nome, {})
            dcol = normalizar_nome(regra["coluna_data"]) if regra.get("coluna_data") else next(
                (c["column_name"] for c in cols if "date" in c["data_type"].lower() or "timestamp" in c["data_type"].lower()),
                None,
            )
            fato_col_data[t_norm] = dcol
            if dcol:
                sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
                mm = conn.execute(
                    text(f"SELECT MIN({quote_ident(dcol)}::date) AS dmin, MAX({quote_ident(dcol)}::date) AS dmax FROM {sil_fqn} WHERE {quote_ident(dcol)} IS NOT NULL")
                ).mappings().first()
                if mm and mm["dmin"] and mm["dmax"]:
                    min_data = mm["dmin"] if (min_data is None or mm["dmin"] < min_data) else min_data
                    max_data = mm["dmax"] if (max_data is None or mm["dmax"] > max_data) else max_data

        tem_calendario = False
        if min_data and max_data:
            tem_calendario = True
            cal_fqn = f"{quote_ident(schema_stg)}.{quote_ident('dim_calendario')}"
            conn.execute(text(f"""
                CREATE TABLE {cal_fqn} AS
                SELECT
                    TO_CHAR(d, 'YYYYMMDD')::integer AS sk_tempo,
                    d::date AS data,
                    EXTRACT(YEAR FROM d)::integer AS ano,
                    EXTRACT(QUARTER FROM d)::integer AS trimestre,
                    EXTRACT(MONTH FROM d)::integer AS mes,
                    TO_CHAR(d, 'YYYY-MM') AS ano_mes,
                    EXTRACT(DAY FROM d)::integer AS dia,
                    EXTRACT(ISODOW FROM d)::integer AS dia_semana_num,
                    'Válida'::text AS status_data
                FROM GENERATE_SERIES(:dmin::date, :dmax::date, INTERVAL '1 day') AS d
                UNION ALL
                SELECT -1, NULL::date, 0, 0, 0, 'Não informado', 0, 0, 'Data não informada'
            """), {"dmin": min_data, "dmax": max_data})
            conn.execute(text(f"ALTER TABLE {cal_fqn} ADD PRIMARY KEY (sk_tempo)"))
            conn.execute(text(
                f"COMMENT ON TABLE {cal_fqn} IS 'Dimensão calendário contínua ({min_data} a {max_data}) + linha -1 (Data não informada). Marcar como Tabela de Datas no Power BI.'"
            ))
            linhas_cal = int(conn.execute(text(f"SELECT COUNT(*) FROM {cal_fqn}")).scalar() or 0)
            tabelas_criadas["dim_calendario"] = {
                "tipo": "DIM",
                "linhas": linhas_cal,
                "pk": "sk_tempo",
                "colunas": ["sk_tempo", "data", "ano", "trimestre", "mes", "ano_mes", "dia", "dia_semana_num", "status_data"],
                "origem": "gerada_automaticamente",
            }

        # 3. Criar Tabelas Fato (FATO_*) com JOIN nas dimensões -> SKs (COALESCE(..., -1)) + FOREIGN KEYs reais
        for info in fatos_info:
            t_norm = normalizar_nome(info.nome)
            fato_nome = f"fato_{t_norm}"
            cols = _colunas_silver(conn, schema_sil, t_norm)
            if not cols:
                continue

            cols_gold = [c for c in cols if not eh_coluna_lgpd(c["column_name"])]
            dcol = fato_col_data.get(t_norm)
            sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
            fato_fqn = f"{quote_ident(schema_stg)}.{quote_ident(fato_nome)}"

            select_parts = ["ROW_NUMBER() OVER ()::bigint AS sk_id"]
            joins: list[str] = []
            fks_criadas: list[tuple[str, str, str]] = []  # (col_fato, dim_nome, col_dim)

            if tem_calendario and dcol:
                select_parts.append(f"COALESCE(TO_CHAR(f.{quote_ident(dcol)}::date, 'YYYYMMDD')::integer, -1) AS sk_tempo")
                fks_criadas.append(("sk_tempo", "dim_calendario", "sk_tempo"))

            for idx_c, c in enumerate(cols_gold):
                cn = c["column_name"]
                if cn in mapa_dim_pk:
                    dmeta = mapa_dim_pk[cn]
                    alias_d = f"d{idx_c}"
                    dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dmeta['dim_nome'])}"
                    joins.append(
                        f"LEFT JOIN {dim_fqn} {alias_d} ON {alias_d}.{quote_ident(dmeta['pk_neg'])}::text = f.{quote_ident(cn)}::text"
                    )
                    select_parts.append(f"COALESCE({alias_d}.{quote_ident(dmeta['sk_col'])}, -1)::bigint AS {quote_ident(dmeta['sk_col'])}")
                    fks_criadas.append((dmeta["sk_col"], dmeta["dim_nome"], dmeta["sk_col"]))
                else:
                    select_parts.append(f"f.{quote_ident(cn)}")

            sql_fato = f"""
                CREATE TABLE {fato_fqn} AS
                SELECT {', '.join(select_parts)}
                FROM {sil_fqn} f
                {' '.join(joins)}
            """
            conn.execute(text(sql_fato))
            conn.execute(text(f"ALTER TABLE {fato_fqn} ADD PRIMARY KEY (sk_id)"))

            for col_f, dim_n, col_d in fks_criadas:
                dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dim_n)}"
                fk_name = f"fk_{fato_nome}_{col_f}"[:60]
                idx_name = f"idx_{fato_nome}_{col_f}"[:60]
                conn.execute(text(
                    f"ALTER TABLE {fato_fqn} ADD CONSTRAINT {quote_ident(fk_name)} "
                    f"FOREIGN KEY ({quote_ident(col_f)}) REFERENCES {dim_fqn} ({quote_ident(col_d)})"
                ))
                conn.execute(text(f"CREATE INDEX {quote_ident(idx_name)} ON {fato_fqn} ({quote_ident(col_f)})"))
                relacionamentos.append({
                    "fato": fato_nome,
                    "coluna_fato": col_f,
                    "dim": dim_n,
                    "coluna_dim": col_d,
                    "orfaos": 0,
                })

            conn.execute(text(
                f"COMMENT ON TABLE {fato_fqn} IS 'Tabela Fato {fato_nome} gerada de {schema_sil}.{t_norm} em {agora} com integridade referencial 100% (FKs reais + padrão Kimball).'"
            ))

            cols_f_atu = [r["column_name"] for r in _colunas_silver(conn, schema_stg, fato_nome)]
            linhas_f = int(conn.execute(text(f"SELECT COUNT(*) FROM {fato_fqn}")).scalar() or 0)
            tabelas_criadas[fato_nome] = {
                "tipo": "FATO",
                "linhas": linhas_f,
                "pk": "sk_id",
                "colunas": cols_f_atu,
                "coluna_data": dcol,
                "origem": f"{schema_sil}.{t_norm}",
            }

    return {
        "schema_staging": schema_stg,
        "schema_gold": schema_gold,
        "tabelas": tabelas_criadas,
        "relacionamentos": relacionamentos,
    }


def publicar_gold_atomico(engine: Engine, schema_gold: str) -> None:
    """Publicação atômica: troca dw_gold_staging -> dw_gold em uma única transação."""
    schema_stg = f"{schema_gold}_staging"
    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_gold)} CASCADE"))
        conn.execute(text(f"ALTER SCHEMA {quote_ident(schema_stg)} RENAME TO {quote_ident(schema_gold)}"))
