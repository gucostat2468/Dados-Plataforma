import re
import unicodedata
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela, eh_coluna_lgpd
from motor.conexao import quote_ident

PALAVRAS_MOEDA = (
    "valor", "preco", "preço", "total", "receita", "custo", "salario", "salário",
    "faturamento", "desconto", "lucro", "frete", "ticket", "pago", "montante", "mrr", "bonus",
)
PALAVRAS_DATA = ("data", "dt_", "_dt", "date", "emissao", "competencia", "vencimento")


def normalizar_nome(col: str) -> str:
    norm = unicodedata.normalize("NFKD", str(col)).encode("ascii", "ignore").decode("ascii")
    norm = re.sub(r"[^a-zA-Z0-9]+", "_", norm.lower().strip()).strip("_")
    return norm or "col"


def _sql_limpar_moeda(col_q: str) -> str:
    """Converte texto monetário BR ('R$ 1.234,56') ou US ('1,234.56') para NUMERIC(18,2) com segurança no Postgres."""
    return rf"""
    CASE
        WHEN {col_q} IS NULL OR BTRIM({col_q}::text) = '' THEN NULL
        WHEN BTRIM({col_q}::text) ~ '^[+-]?[0-9]+(\.[0-9]+)?$' THEN BTRIM({col_q}::text)::numeric(18,2)
        WHEN REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g') ~ '^[+-]?[0-9]{1,3}(\.[0-9]{3})+,[0-9]+$'
            THEN REPLACE(REPLACE(REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g'), '.', ''), ',', '.')::numeric(18,2)
        WHEN REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g') ~ '^[+-]?[0-9]+,[0-9]+$'
            THEN REPLACE(REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g'), ',', '.')::numeric(18,2)
        ELSE NULL
    END
    """.strip()


def _sql_limpar_data(col_q: str) -> str:
    """Converte textos de data 'YYYY-MM-DD' ou 'DD/MM/YYYY' para DATE sem quebrar a query."""
    return f"""
    CASE
        WHEN {col_q} IS NULL OR BTRIM({col_q}::text) = '' THEN NULL
        WHEN BTRIM({col_q}::text) ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}' THEN SUBSTRING(BTRIM({col_q}::text), 1, 10)::date
        WHEN BTRIM({col_q}::text) ~ '^[0-9]{2}/[0-9]{2}/[0-9]{4}' THEN TO_DATE(SUBSTRING(BTRIM({col_q}::text), 1, 10), 'DD/MM/YYYY')
        ELSE NULL
    END
    """.strip()


def _buscar_sql_custom(pasta_sql: Path, subpasta: str, banco: str, tabela: str) -> Path | None:
    for cand in [
        pasta_sql / subpasta / banco / f"{tabela}.sql",
        pasta_sql / subpasta / f"{tabela}.sql",
    ]:
        if cand.exists():
            return cand
    return None


def construir_select_silver(info: InfoTabela, schema_origem: str) -> list[str]:
    """Gera a lista de expressões SELECT de limpeza/padronização para cada coluna da tabela."""
    expressoes: list[str] = []
    for c in info.colunas:
        cq = quote_ident(c.nome)
        alias = quote_ident(normalizar_nome(c.nome))
        low = c.nome.lower()
        tipo = c.tipo_sql.lower()

        if tipo in ("character varying", "text", "character"):
            if any(p in low for p in PALAVRAS_MOEDA) and "pct" not in low:
                expressoes.append(f"{_sql_limpar_moeda(cq)} AS {alias}")
            elif any(p in low for p in PALAVRAS_DATA):
                expressoes.append(f"{_sql_limpar_data(cq)} AS {alias}")
            elif low in ("uf", "estado"):
                expressoes.append(f"UPPER(NULLIF(BTRIM({cq}::text), '')) AS {alias}")
            elif eh_coluna_lgpd(low):
                expressoes.append(f"NULLIF(BTRIM({cq}::text), '') AS {alias}")
            else:
                expressoes.append(rf"NULLIF(REGEXP_REPLACE(BTRIM({cq}::text), '\s+', ' ', 'g'), '') AS {alias}")
        elif tipo in ("numeric", "double precision", "real", "money"):
            expressoes.append(f"ROUND({cq}::numeric, 4) AS {alias}")
        else:
            expressoes.append(f"{cq} AS {alias}")
    return expressoes


def executar_silver_tabela(
    engine: Engine,
    nome_banco: str,
    info: InfoTabela,
    cfg_banco: dict,
    pasta_sql: Path,
    incremental: bool = False,
) -> dict:
    """Executa a camada Silver inteiramente dentro do PostgreSQL (limpeza, deduplicação, quarentena e regras de negócio)."""
    schema_orig = cfg_banco.get("schema_origem", "public")
    schema_sil = cfg_banco.get("schema_silver", "dw_silver")
    regra_tab = (cfg_banco.get("regras_tabelas") or {}).get(info.nome, {})
    fator_iqr = float(cfg_banco.get("quarentena_fator_iqr", 10.0))

    t_norm = normalizar_nome(info.nome)
    orig_fqn = f"{quote_ident(schema_orig)}.{quote_ident(info.nome)}"
    sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
    quar_fqn = f"{quote_ident(schema_sil)}.{quote_ident(f'quarentena_{t_norm}')}"
    raw_tmp_fqn = f"{quote_ident(schema_sil)}.{quote_ident(f'_tmp_base_{t_norm}')}"

    cols_map = {normalizar_nome(c.nome): c for c in info.colunas}
    chave = regra_tab.get("chave") or (normalizar_nome(info.pks[0]) if info.pks else None)
    obrigatorias = [normalizar_nome(x) for x in (regra_tab.get("obrigatorias") or []) if normalizar_nome(x) in cols_map]
    positivas = [normalizar_nome(x) for x in (regra_tab.get("positivas") or []) if normalizar_nome(x) in cols_map]
    col_inc = normalizar_nome(regra_tab["coluna_incremental"]) if regra_tab.get("coluna_incremental") else None

    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {quote_ident(schema_sil)}"))

        # Contagem na origem
        linhas_origem = int(conn.execute(text(f"SELECT COUNT(*) FROM {orig_fqn}")).scalar() or 0)

        # Se houver SQL customizado na pasta sql/01_silver/, usa ele diretamente
        sql_custom_sil = _buscar_sql_custom(pasta_sql, "01_silver", nome_banco, info.nome)
        if sql_custom_sil:
            query_base = sql_custom_sil.read_text(encoding="utf-8").format(
                schema_origem=quote_ident(schema_orig),
                schema_silver=quote_ident(schema_sil),
                tabela=quote_ident(info.nome),
            ).rstrip().rstrip(";")
            conn.execute(text(f"DROP TABLE IF EXISTS {raw_tmp_fqn}"))
            conn.execute(text(f"CREATE TABLE {raw_tmp_fqn} AS {query_base}"))
        else:
            expressoes = construir_select_silver(info, schema_orig)
            where_inc = ""
            if incremental and col_inc and col_inc in cols_map:
                existe_sil = conn.execute(
                    text("SELECT to_regclass(:fqn)"),
                    {"fqn": f"{schema_sil}.{t_norm}"},
                ).scalar()
                if existe_sil:
                    max_wm = conn.execute(text(f"SELECT MAX({quote_ident(col_inc)}) FROM {sil_fqn}")).scalar()
                    if max_wm is not None:
                        where_inc = f" WHERE {quote_ident(cols_map[col_inc].nome)} > '{max_wm}'"

            conn.execute(text(f"DROP TABLE IF EXISTS {raw_tmp_fqn}"))
            conn.execute(
                text(f"CREATE TABLE {raw_tmp_fqn} AS SELECT {', '.join(expressoes)} FROM {orig_fqn}{where_inc}")
            )

        # Construir condições de Quarentena (nulos obrigatórios, negativos, anomalias extremas IQR)
        motivos_sql: list[str] = []
        for col_ob in obrigatorias:
            motivos_sql.append(f"CASE WHEN {quote_ident(col_ob)} IS NULL THEN 'Nulo obrigatório em {col_ob}' END")
        for col_pos in positivas:
            motivos_sql.append(f"CASE WHEN {quote_ident(col_pos)} < 0 THEN 'Valor negativo em {col_pos}' END")

        # Detecção de anomalia extrema (ex: > Q3 + 10*IQR) via PERCENTILE_CONT nativo do PostgreSQL
        for col_n, cinfo in cols_map.items():
            if cinfo.tipo_sql.lower() in ("numeric", "double precision", "real", "money") or (
                any(p in col_n for p in PALAVRAS_MOEDA) and "pct" not in col_n
            ):
                stats = conn.execute(
                    text(f"""
                        SELECT
                            COUNT({quote_ident(col_n)}) AS n,
                            PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY {quote_ident(col_n)}::double precision) AS q1,
                            PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY {quote_ident(col_n)}::double precision) AS q3
                        FROM {raw_tmp_fqn}
                        WHERE {quote_ident(col_n)} IS NOT NULL
                    """)
                ).mappings().first()
                if stats and stats["n"] and stats["n"] >= 20 and stats["q1"] is not None and stats["q3"] is not None:
                    iqr = float(stats["q3"]) - float(stats["q1"])
                    if iqr > 0:
                        lim_sup = float(stats["q3"]) + fator_iqr * iqr
                        lim_inf = float(stats["q1"]) - fator_iqr * iqr
                        n_ext = int(conn.execute(
                            text(f"SELECT COUNT(*) FROM {raw_tmp_fqn} WHERE {quote_ident(col_n)}::double precision > :sup OR {quote_ident(col_n)}::double precision < :inf"),
                            {"sup": lim_sup, "inf": lim_inf},
                        ).scalar() or 0)
                        if 0 < n_ext <= max(5, min(20, int(stats["n"] * 0.02))):
                            motivos_sql.append(
                                f"CASE WHEN {quote_ident(col_n)}::double precision > {lim_sup:.4f} OR {quote_ident(col_n)}::double precision < {lim_inf:.4f} "
                                f"THEN 'Anomalia extrema em {col_n}' END"
                            )

        expr_motivo = f"NULLIF(CONCAT_WS('; ', {', '.join(motivos_sql)}), '')" if motivos_sql else "NULL::text"

        # Deduplicação via ROW_NUMBER() OVER (PARTITION BY chave)
        if chave and chave in cols_map:
            order_col = f"{quote_ident(col_inc)} DESC NULLS LAST" if (col_inc and col_inc in cols_map) else "ctid DESC"
            dedup_expr = f"ROW_NUMBER() OVER (PARTITION BY {quote_ident(chave)} ORDER BY {order_col})"
        else:
            dedup_expr = "1"

        conn.execute(text(f"DROP TABLE IF EXISTS {quar_fqn}"))
        conn.execute(text(f"""
            CREATE TABLE {quar_fqn} AS
            WITH avaliada AS (
                SELECT
                    t.*,
                    {expr_motivo} AS _motivo_regra,
                    {dedup_expr} AS _rn
                FROM {raw_tmp_fqn} t
            )
            SELECT
                *,
                CONCAT_WS('; ', _motivo_regra, CASE WHEN _rn > 1 THEN 'Duplicata na chave {chave}' END) AS _motivo_quarentena
            FROM avaliada
            WHERE _motivo_regra IS NOT NULL OR _rn > 1
        """))

        # Tabela Silver limpa (apenas registros válidos e sem duplicatas)
        if incremental and col_inc and conn.execute(text("SELECT to_regclass(:fqn)"), {"fqn": f"{schema_sil}.{t_norm}"}).scalar() and chave:
            # Merge incremental seguro: remove chaves que chegaram atualizadas e insere a versão nova
            conn.execute(text(f"""
                WITH validos AS (
                    SELECT t.*, {expr_motivo} AS _motivo_regra, {dedup_expr} AS _rn
                    FROM {raw_tmp_fqn} t
                )
                DELETE FROM {sil_fqn}
                WHERE {quote_ident(chave)} IN (SELECT {quote_ident(chave)} FROM validos WHERE _motivo_regra IS NULL AND _rn = 1)
            """))
            cols_insert = ", ".join(quote_ident(c) for c in cols_map)
            conn.execute(text(f"""
                WITH validos AS (
                    SELECT t.*, {expr_motivo} AS _motivo_regra, {dedup_expr} AS _rn
                    FROM {raw_tmp_fqn} t
                )
                INSERT INTO {sil_fqn} ({cols_insert})
                SELECT {cols_insert} FROM validos WHERE _motivo_regra IS NULL AND _rn = 1
            """))
        else:
            conn.execute(text(f"DROP TABLE IF EXISTS {sil_fqn} CASCADE"))
            cols_sel = ", ".join(quote_ident(c) for c in cols_map)
            conn.execute(text(f"""
                CREATE TABLE {sil_fqn} AS
                WITH validos AS (
                    SELECT t.*, {expr_motivo} AS _motivo_regra, {dedup_expr} AS _rn
                    FROM {raw_tmp_fqn} t
                )
                SELECT {cols_sel}
                FROM validos
                WHERE _motivo_regra IS NULL AND _rn = 1
            """))

        conn.execute(text(f"DROP TABLE IF EXISTS {raw_tmp_fqn}"))

        # Aplicar regra de negócio customizada (sql/02_regras_negocio/<tabela>.sql), se existir
        regra_neg_aplicada = None
        sql_regra = _buscar_sql_custom(pasta_sql, "02_regras_negocio", nome_banco, info.nome)
        if sql_regra:
            regra_neg_aplicada = str(sql_regra.name)
            query_regra = sql_regra.read_text(encoding="utf-8").format(
                schema_silver=quote_ident(schema_sil),
                tabela=quote_ident(t_norm),
            ).rstrip().rstrip(";")
            regra_tmp = f"{quote_ident(schema_sil)}.{quote_ident(f'_tmp_regra_{t_norm}')}"
            conn.execute(text(f"DROP TABLE IF EXISTS {regra_tmp}"))
            conn.execute(text(f"CREATE TABLE {regra_tmp} AS {query_regra}"))
            conn.execute(text(f"DROP TABLE IF EXISTS {sil_fqn} CASCADE"))
            conn.execute(text(f"ALTER TABLE {regra_tmp} RENAME TO {quote_ident(t_norm)}"))

        linhas_silver = int(conn.execute(text(f"SELECT COUNT(*) FROM {sil_fqn}")).scalar() or 0)
        linhas_quar = int(conn.execute(text(f"SELECT COUNT(*) FROM {quar_fqn}")).scalar() or 0)

        # Documentação viva no PostgreSQL
        regra_lbl = regra_neg_aplicada or "padrao_automatico"
        conn.execute(text(
            f"COMMENT ON TABLE {sil_fqn} IS 'Camada Silver limpa a partir de {schema_orig}.{info.nome}. Regra de negócio: {regra_lbl}.'"
        ))

    return {
        "tabela": t_norm,
        "tabela_origem": info.nome,
        "linhas_origem": linhas_origem,
        "linhas_silver": linhas_silver,
        "linhas_quarentena": linhas_quar,
        "regra_negocio": regra_neg_aplicada,
    }
