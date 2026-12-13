from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela, eh_coluna_lgpd
from motor.conexao import quote_ident
from motor.contrato_semantico_sql import metadados_colunas_normalizados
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


def _coluna_excluida_da_gold(nome: str, metadados: dict[str, dict]) -> bool:
    classificacao = str(metadados.get(normalizar_nome(nome), {}).get("classificacao", "")).upper()
    return eh_coluna_lgpd(nome) or classificacao in {"CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL"}


def _metadados_tabela(regra: dict, colunas_gold: list[str]) -> dict:
    metadados = metadados_colunas_normalizados(regra)
    chave_cfg = regra.get("chave") or []
    chave_negocio = [chave_cfg] if isinstance(chave_cfg, str) else list(chave_cfg)
    return {
        "descricao": str(regra.get("descricao", "")).strip(),
        "regra_negocio": str(regra.get("regra_negocio", "")).strip(),
        "grao": str(regra.get("grao", "")).strip(),
        "chave_negocio": [normalizar_nome(x) for x in chave_negocio],
        "metadados_colunas": {
            normalizar_nome(nome): metadados[normalizar_nome(nome)]
            for nome in colunas_gold if normalizar_nome(nome) in metadados
        },
    }


def construir_gold_staging(
    engine: Engine,
    infos: list[InfoTabela],
    cfg_banco: dict,
) -> dict:
    """Constrói a Gold em schema temporário usando modelo dimensional ou relacional:
    - Dimensões com sk_* PRIMARY KEY + membro desconhecido -1 ('Não informado', padrão Kimball)
    - dim_calendario automática cobrindo o intervalo de datas dos fatos
    - Fatos com sk_id PRIMARY KEY, FOREIGN KEYs reais e índices nas chaves de junção
    - Dicionário de dados gravado no Postgres via COMMENT ON TABLE / COMMENT ON COLUMN
    """
    schema_sil = cfg_banco.get("schema_silver", "dw_silver")
    schema_gold = cfg_banco.get("schema_gold", "dw_gold")
    schema_stg = cfg_banco.get("schema_gold_staging") or f"{schema_gold}_staging"
    regras_tab = cfg_banco.get("regras_tabelas") or {}

    modelo_configurado = str(cfg_banco.get("modelo_analitico", "auto")).strip().lower()
    if modelo_configurado not in {"auto", "estrela", "relacional"}:
        raise ValueError("modelo_analitico deve ser 'auto', 'estrela' ou 'relacional'.")
    relacoes_configuradas = cfg_banco.get("relacionamentos") or []
    infos_norm = {normalizar_nome(i.nome): i for i in infos}
    papeis_selecionados = {
        str((regras_tab.get(i.nome) or {}).get("papel", "")).upper() for i in infos
    }
    papeis_completos = all(p in {"FATO", "DIM"} for p in papeis_selecionados)
    tem_fato_e_dimensao = papeis_completos and {"FATO", "DIM"}.issubset(papeis_selecionados)
    def relacao_valida(rel: dict) -> bool:
        origem = infos_norm.get(normalizar_nome(rel.get("tabela_origem", "")))
        destino = infos_norm.get(normalizar_nome(rel.get("tabela_destino", "")))
        col_origem = normalizar_nome(rel.get("coluna_origem", ""))
        col_destino = normalizar_nome(rel.get("coluna_destino", ""))
        papel_origem = str((regras_tab.get(origem.nome) or {}).get("papel", "")).upper() if origem else ""
        papel_destino = str((regras_tab.get(destino.nome) or {}).get("papel", "")).upper() if destino else ""
        return bool(origem and destino and col_origem and col_destino
                    and papel_origem == "FATO" and papel_destino == "DIM"
                    and col_origem in {normalizar_nome(c.nome) for c in origem.colunas}
                    and col_destino in {normalizar_nome(c.nome) for c in destino.colunas})
    relacoes_catalogo = [
        {"tabela_origem": i.nome, **fk} for i in infos for fk in i.fks
    ]
    tem_ligacoes = any(relacao_valida(r) for r in [*relacoes_configuradas, *relacoes_catalogo])
    modelo_analitico = modelo_configurado
    if modelo_analitico == "auto":
        modelo_analitico = "estrela" if tem_fato_e_dimensao and tem_ligacoes else "relacional"
        motivo_modelagem = (
            "Fatos e dimensoes foram declarados e ha ligacoes entre as tabelas selecionadas."
            if modelo_analitico == "estrela" else
            "A configuracao nao declarou fatos, dimensoes e ligacoes suficientes para escolher estrela automaticamente."
        )
    else:
        motivo_modelagem = f"Modelo definido explicitamente na configuracao do projeto: {modelo_analitico}."
    if modelo_analitico == "relacional":
        return _construir_gold_relacional(
            engine, infos, schema_sil, schema_gold, schema_stg, motivo_modelagem,
            relacoes_configuradas, regras_tab,
        )

    dims_info = [i for i in infos if i.papel_sugerido == "DIM"]
    fatos_info = [i for i in infos if i.papel_sugerido == "FATO"]
    if not fatos_info or not dims_info:
        raise ValueError("Modelo estrela requer ao menos uma tabela FATO e uma DIM declaradas na configuracao.")
    if not tem_ligacoes:
        raise ValueError("Modelo estrela requer ao menos uma relacao valida declarada ou uma FK entre tabelas selecionadas.")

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
            regra = regras_tab.get(info.nome, {})
            metadados_col = metadados_colunas_normalizados(regra)
            cols_gold = [c for c in cols if not _coluna_excluida_da_gold(c["column_name"], metadados_col)]
            if not cols_gold:
                raise ValueError(
                    f"Dimensao {info.nome} nao possui coluna publicavel na Gold; revise a classificacao de dados."
                )

            chave_cfg = regra.get("chave")
            if not chave_cfg:
                raise ValueError(f"Dimensao {info.nome} exige chave natural declarada em regras_tabelas.")
            pk_neg = normalizar_nome(chave_cfg)
            if pk_neg not in {c["column_name"] for c in cols_gold}:
                raise ValueError(
                    f"Chave natural {info.nome}.{chave_cfg} nao pode ser publicada ou nao existe na Silver."
                )

            # -1 e reservado para o membro desconhecido; uma chave real igual a -1
            # tornaria ambigua a FK e poderia multiplicar linhas no JOIN da fato.
            tipo_chave = next(c["data_type"].lower() for c in cols_gold if c["column_name"] == pk_neg)
            if tipo_chave in {"integer", "bigint", "smallint", "numeric"}:
                colide_sentinela = conn.execute(text(
                    f"SELECT EXISTS (SELECT 1 FROM {quote_ident(schema_sil)}.{quote_ident(t_norm)} "
                    f"WHERE {quote_ident(pk_neg)} = -1)"
                )).scalar()
            else:
                colide_sentinela = conn.execute(text(
                    f"SELECT EXISTS (SELECT 1 FROM {quote_ident(schema_sil)}.{quote_ident(t_norm)} "
                    f"WHERE {quote_ident(pk_neg)}::text = '-1')"
                )).scalar()
            if colide_sentinela:
                raise ValueError(
                    f"A chave natural {info.nome}.{pk_neg} contem o valor reservado -1 para membro desconhecido. "
                    "Escolha outro sentinel ou transforme explicitamente a chave antes da Gold."
                )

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
            desc_dim = str(regra.get("descricao", "")).strip().replace("'", "''")
            comentario_dim = f"{desc_dim} Origem Silver: {schema_sil}.{t_norm}. Inclui linha -1 (Nao informado)."
            conn.execute(text(f"COMMENT ON TABLE {dim_fqn} IS '{comentario_dim}'"))
            conn.execute(text(
                f"COMMENT ON COLUMN {dim_fqn}.{quote_ident(sk_col)} IS 'Chave substituta (Surrogate Key) — PK da dimensão para relacionamento 1:N no Power BI.'"
            ))
            for c in cols_gold:
                desc_c = str(metadados_col.get(normalizar_nome(c["column_name"]), {}).get("descricao", "")).strip()
                if not desc_c:
                    desc_c = "Chave natural de negocio vinda do sistema de origem." if c["column_name"] == pk_neg else f"Atributo descritivo da dimensao {dim_nome}."
                desc_c = desc_c.replace("'", "''")
                conn.execute(text(f"COMMENT ON COLUMN {dim_fqn}.{quote_ident(c['column_name'])} IS '{desc_c}'"))

            linhas_dim = int(conn.execute(text(f"SELECT COUNT(*) FROM {dim_fqn}")).scalar() or 0)
            mapa_dim_pk[pk_neg] = {"dim_nome": dim_nome, "sk_col": sk_col, "pk_neg": pk_neg}
            tabelas_criadas[dim_nome] = {
                "tipo": "DIM",
                "linhas": linhas_dim,
                "pk": sk_col,
                "chave_negocio": [pk_neg],
                "colunas": [sk_col] + [c["column_name"] for c in cols_gold],
                "origem": f"{schema_sil}.{t_norm}",
                **_metadados_tabela(regra, [c["column_name"] for c in cols_gold]),
            }

        # Relações declaradas no projeto completam constraints ausentes na origem e
        # permitem que chaves com nomes diferentes sejam ligadas sem inferência.
        relacoes_modelo = list(relacoes_configuradas)
        relacoes_modelo.extend(
            {"tabela_origem": i.nome, **fk} for i in infos for fk in i.fks
        )
        for rel in relacoes_modelo:
            destino = normalizar_nome(rel.get("tabela_destino", ""))
            coluna_origem = normalizar_nome(rel.get("coluna_origem", ""))
            coluna_destino = normalizar_nome(rel.get("coluna_destino", ""))
            dim_nome = f"dim_{destino}"
            if dim_nome not in tabelas_criadas or not coluna_origem or not coluna_destino:
                continue
            dim_meta = next((m for m in mapa_dim_pk.values() if m["dim_nome"] == dim_nome), None)
            if dim_meta:
                mapa_dim_pk[coluna_origem] = {
                    **dim_meta, "pk_neg": coluna_destino,
                }

        # 2. Detectar intervalo de datas dos FATOs e criar dim_calendario
        min_data, max_data = None, None
        fato_col_data: dict[str, str | None] = {}
        for info in fatos_info:
            t_norm = normalizar_nome(info.nome)
            cols = _colunas_silver(conn, schema_sil, t_norm)
            regra = regras_tab.get(info.nome, {})
            dcol = normalizar_nome(regra["coluna_data"]) if regra.get("coluna_data") else None
            fato_col_data[t_norm] = dcol
            if dcol:
                sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
                mm = conn.execute(
                    text(f"SELECT MIN({quote_ident(dcol)}::date) AS dmin, MAX({quote_ident(dcol)}::date) AS dmax FROM {sil_fqn} WHERE {quote_ident(dcol)} IS NOT NULL")
                ).mappings().first()
                if mm and mm["dmin"] and mm["dmax"]:
                    min_data = mm["dmin"] if (min_data is None or mm["dmin"] < min_data) else min_data
                    max_data = mm["dmax"] if (max_data is None or mm["dmax"] > max_data) else max_data

        tem_calendario = any(fato_col_data.values())
        if tem_calendario:
            cal_fqn = f"{quote_ident(schema_stg)}.{quote_ident('dim_calendario')}"
            if min_data and max_data:
                sql_calendario = f"""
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
                    'Valida'::text AS status_data
                FROM GENERATE_SERIES(CAST(:dmin AS date), CAST(:dmax AS date), INTERVAL '1 day') AS d
                UNION ALL
                SELECT -1, NULL::date, 0, 0, 0, 'Nao informado', 0, 0, 'Data nao informada'
                """
                params_calendario = {"dmin": min_data, "dmax": max_data}
            else:
                sql_calendario = f"""
                CREATE TABLE {cal_fqn} AS
                SELECT -1::integer AS sk_tempo, NULL::date AS data, 0::integer AS ano,
                    0::integer AS trimestre, 0::integer AS mes, 'Nao informado'::text AS ano_mes,
                    0::integer AS dia, 0::integer AS dia_semana_num, 'Data nao informada'::text AS status_data
                """
                params_calendario = {}
            conn.execute(text(sql_calendario), params_calendario)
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
                "descricao": "Calendario continuo gerado para analise temporal; a data -1 representa data nao informada.",
                "regra_negocio": "Uma linha por dia entre as datas observadas nos fatos.",
                "metadados_colunas": {},
            }

        # 3. Criar Tabelas Fato (FATO_*) com JOIN nas dimensões -> SKs (COALESCE(..., -1)) + FOREIGN KEYs reais
        for info in fatos_info:
            t_norm = normalizar_nome(info.nome)
            fato_nome = f"fato_{t_norm}"
            cols = _colunas_silver(conn, schema_sil, t_norm)
            if not cols:
                continue

            regra = regras_tab.get(info.nome, {})
            metadados_col = metadados_colunas_normalizados(regra)
            cols_gold = [c for c in cols if not _coluna_excluida_da_gold(c["column_name"], metadados_col)]
            if not cols_gold:
                raise ValueError(f"Fato {info.nome} nao possui coluna publicavel na Gold.")
            dcol = fato_col_data.get(t_norm)
            sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
            fato_fqn = f"{quote_ident(schema_stg)}.{quote_ident(fato_nome)}"

            select_parts = ["ROW_NUMBER() OVER ()::bigint AS sk_id"]
            chave_cfg = regra.get("chave") or info.pks
            chaves_negocio = [chave_cfg] if isinstance(chave_cfg, str) else list(chave_cfg or [])
            chaves_negocio = [normalizar_nome(x) for x in chaves_negocio]
            joins: list[str] = []
            fks_criadas: list[tuple[str, str, str, str | None, str | None]] = []

            if tem_calendario and dcol:
                select_parts.append(f"COALESCE(TO_CHAR(f.{quote_ident(dcol)}::date, 'YYYYMMDD')::integer, -1) AS sk_tempo")
                fks_criadas.append(("sk_tempo", "dim_calendario", "sk_tempo", None, None))

            for idx_c, c in enumerate(cols_gold):
                cn = c["column_name"]
                if cn in mapa_dim_pk:
                    if cn in chaves_negocio:
                        select_parts.append(f"f.{quote_ident(cn)} AS {quote_ident(f'negocio_{cn}')}")
                    dmeta = mapa_dim_pk[cn]
                    alias_d = f"d{idx_c}"
                    dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dmeta['dim_nome'])}"
                    joins.append(
                        f"LEFT JOIN {dim_fqn} {alias_d} ON {alias_d}.{quote_ident(dmeta['pk_neg'])}::text = f.{quote_ident(cn)}::text"
                    )
                    select_parts.append(f"COALESCE({alias_d}.{quote_ident(dmeta['sk_col'])}, -1)::bigint AS {quote_ident(dmeta['sk_col'])}")
                    fks_criadas.append((
                        dmeta["sk_col"], dmeta["dim_nome"], dmeta["sk_col"], cn, dmeta["pk_neg"],
                    ))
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

            for col_f, dim_n, col_d, coluna_origem, chave_dimensao in fks_criadas:
                dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dim_n)}"
                nao_correspondidas = 0
                nulas_origem = 0
                if coluna_origem and chave_dimensao:
                    relacao_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dim_n)}"
                    nao_correspondidas = int(conn.execute(text(f"""
                        SELECT COUNT(*)
                        FROM {sil_fqn} s
                        LEFT JOIN {relacao_fqn} d
                          ON d.{quote_ident(chave_dimensao)}::text = s.{quote_ident(coluna_origem)}::text
                        WHERE s.{quote_ident(coluna_origem)} IS NOT NULL
                          AND d.{quote_ident(chave_dimensao)} IS NULL
                    """)).scalar() or 0)
                    nulas_origem = int(conn.execute(text(
                        f"SELECT COUNT(*) FROM {sil_fqn} WHERE {quote_ident(coluna_origem)} IS NULL"
                    )).scalar() or 0)
                    if nao_correspondidas and cfg_banco.get(
                        "tratamento_chaves_sem_correspondencia", "bloquear"
                    ) == "bloquear":
                        raise ValueError(
                            f"{nao_correspondidas} chave(s) de {info.nome}.{coluna_origem} nao possuem dimensao correspondente; "
                            "revise relacionamentos ou declare explicitamente tratamento_chaves_sem_correspondencia: membro_desconhecido."
                        )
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
                    "coluna_origem": coluna_origem,
                    "chave_dimensao": chave_dimensao,
                    "chaves_sem_correspondencia": nao_correspondidas,
                    "chaves_nulas": nulas_origem,
                })

            desc_fato = str(regra.get("descricao", "")).strip().replace("'", "''")
            comentario_fato = f"{desc_fato} Origem Silver: {schema_sil}.{t_norm}. Chaves analiticas ligadas a dimensoes quando declaradas."
            conn.execute(text(f"COMMENT ON TABLE {fato_fqn} IS '{comentario_fato}'"))
            conn.execute(text(
                f"COMMENT ON COLUMN {fato_fqn}.{quote_ident('sk_id')} IS 'Chave substituta unica da linha da tabela fato.'"
            ))
            # A coluna de chave da dimensao NAO existe no fato com o nome
            # original: virou sk_* (e negocio_* quando tambem e chave do
            # fato). Comentar o nome original quebrava a esteira inteira
            # no Postgres real (UndefinedColumn).
            cols_fato = {r["column_name"] for r in _colunas_silver(conn, schema_stg, fato_nome)}
            for c in cols_gold:
                cn = c["column_name"]
                if cn in mapa_dim_pk:
                    alvo = mapa_dim_pk[cn]["sk_col"]
                else:
                    alvo = cn
                if alvo not in cols_fato:
                    continue
                desc_c = str(metadados_col.get(normalizar_nome(cn), {}).get("descricao", "")).strip()
                if cn in mapa_dim_pk:
                    desc_c = (f"Chave substituta para {mapa_dim_pk[cn]['dim_nome']} "
                              f"(origem: {cn}). {desc_c}").strip()
                if not desc_c:
                    continue
                desc_c = desc_c.replace("'", "''")
                conn.execute(text(
                    f"COMMENT ON COLUMN {fato_fqn}.{quote_ident(alvo)} IS '{desc_c}'"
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
                "chave_negocio": [f"negocio_{normalizar_nome(x)}" if normalizar_nome(x) in mapa_dim_pk else normalizar_nome(x)
                                   for x in chaves_negocio],
                **_metadados_tabela(regra, cols_f_atu),
            }

    return {
        "modelo_analitico": "estrela",
        "motivo_modelagem": motivo_modelagem,
        "schema_staging": schema_stg,
        "schema_gold": schema_gold,
        "tabelas": tabelas_criadas,
        "relacionamentos": relacionamentos,
    }


def _construir_gold_relacional(
    engine: Engine, infos: list[InfoTabela], schema_sil: str, schema_gold: str, schema_stg: str,
    motivo_modelagem: str, relacoes_configuradas: list[dict], regras_tab: dict,
) -> dict:
    """Copia as tabelas Silver limpas sem inventar fatos/dimensoes para esquemas operacionais."""
    tabelas: dict[str, dict] = {}
    relacionamentos: list[dict] = []
    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_stg)} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {quote_ident(schema_stg)}"))
        for info in infos:
            nome = normalizar_nome(info.nome)
            cols = _colunas_silver(conn, schema_sil, nome)
            regra = regras_tab.get(info.nome, {})
            metadados_col = metadados_colunas_normalizados(regra)
            cols = [c for c in cols if not _coluna_excluida_da_gold(c["column_name"], metadados_col)]
            if not cols:
                raise ValueError(
                    f"Tabela relacional {info.nome} nao possui coluna publicavel na Gold; revise a classificacao."
                )
            nome_sql = quote_ident(nome)
            colunas = ", ".join(quote_ident(c["column_name"]) for c in cols)
            conn.execute(text(
                f"CREATE TABLE {quote_ident(schema_stg)}.{nome_sql} AS "
                f"SELECT {colunas} FROM {quote_ident(schema_sil)}.{nome_sql}"
            ))
            count = int(conn.execute(text(
                f"SELECT COUNT(*) FROM {quote_ident(schema_stg)}.{nome_sql}"
            )).scalar() or 0)
            descricao = str(regra.get("descricao", "")).strip().replace("'", "''")
            if descricao:
                conn.execute(text(f"COMMENT ON TABLE {quote_ident(schema_stg)}.{nome_sql} IS '{descricao}'"))
            for coluna in cols:
                metadado = metadados_col.get(normalizar_nome(coluna["column_name"]), {})
                desc_col = str(metadado.get("descricao", "")).strip().replace("'", "''")
                if desc_col:
                    conn.execute(text(
                        f"COMMENT ON COLUMN {quote_ident(schema_stg)}.{nome_sql}.{quote_ident(coluna['column_name'])} IS '{desc_col}'"
                    ))
            tabelas[nome] = {
                "tipo": "TABELA", "linhas": count,
                "pk": [normalizar_nome(pk) for pk in info.pks],
                "chave_negocio": [normalizar_nome(x) for x in (
                    [regra.get("chave")] if isinstance(regra.get("chave"), str)
                    else regra.get("chave") or info.pks
                )],
                "colunas": [c["column_name"] for c in cols],
                "origem": f"{schema_sil}.{nome}",
                **_metadados_tabela(regra, [c["column_name"] for c in cols]),
            }
        for info in infos:
            origem = normalizar_nome(info.nome)
            if origem not in tabelas:
                continue
            for fk in info.fks:
                destino_raw = fk.get("tabela_destino")
                destino = normalizar_nome(destino_raw) if destino_raw else ""
                col_origem = normalizar_nome(fk.get("coluna_origem", ""))
                col_destino = normalizar_nome(fk.get("coluna_destino", ""))
                if (destino not in tabelas or col_origem not in tabelas[origem]["colunas"]
                        or col_destino not in tabelas[destino]["colunas"]):
                    continue
                relacionamentos.append({
                    "fato": origem, "coluna_fato": col_origem,
                    "dim": destino, "coluna_dim": col_destino, "orfaos": None,
                })
        for rel in relacoes_configuradas:
            origem = normalizar_nome(rel.get("tabela_origem", ""))
            destino = normalizar_nome(rel.get("tabela_destino", ""))
            col_origem = normalizar_nome(rel.get("coluna_origem", ""))
            col_destino = normalizar_nome(rel.get("coluna_destino", ""))
            if (origem not in tabelas or destino not in tabelas
                    or col_origem not in tabelas[origem]["colunas"]
                    or col_destino not in tabelas[destino]["colunas"]):
                raise ValueError(
                    f"Relacionamento configurado invalido ou fora das tabelas Gold: "
                    f"{origem}.{col_origem} -> {destino}.{col_destino}."
                )
            item = {"fato": origem, "coluna_fato": col_origem,
                    "dim": destino, "coluna_dim": col_destino, "orfaos": None}
            if item not in relacionamentos:
                relacionamentos.append(item)
    return {
        "modelo_analitico": "relacional", "motivo_modelagem": motivo_modelagem,
        "schema_staging": schema_stg,
        "schema_gold": schema_gold, "tabelas": tabelas,
        "relacionamentos": relacionamentos,
    }


def _conferir_schema_destino(conn, schema: str, schema_staging: str) -> None:
    """Destino divergente não é apagado em silêncio.

    A troca é DROP SCHEMA ... CASCADE + rename do staging: uma tabela que
    alguém guardou no schema publicado (ou uma view de outro schema
    apontando para ele) sumiria sem aviso. Objeto que não está na versão
    nova, ou dependente externo, barra a publicação nomeando o que é —
    a pessoa move/apaga de propósito e roda de novo. Tabela retirada da
    configuração cai na mesma regra, de propósito: sumir é decisão dela.
    """
    extras = conn.execute(text("""
        SELECT c.relname FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relkind IN ('r', 'v', 'm', 'f', 'p', 'S')
          AND NOT EXISTS (SELECT 1 FROM pg_class c2
                          JOIN pg_namespace n2 ON n2.oid = c2.relnamespace
                          WHERE n2.nspname = :staging AND c2.relname = c.relname)
        ORDER BY c.relname
    """), {"schema": schema, "staging": schema_staging}).scalars().all()
    # dependente direto (FK de outro schema) e via regra de reescrita
    # (view de outro schema: o pg_depend aponta para a regra, não p/ a view)
    dependentes = conn.execute(text("""
        SELECT DISTINCT alvo FROM (
            SELECT n2.nspname || '.' || c2.relname AS alvo
            FROM pg_depend d
            JOIN pg_class c ON c.oid = d.refobjid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_class c2 ON c2.oid = d.objid
            JOIN pg_namespace n2 ON n2.oid = c2.relnamespace
            WHERE n.nspname = :schema AND n2.nspname <> :schema
              AND d.deptype IN ('n', 'a') AND c2.relkind IN ('r', 'v', 'm', 'f', 'p')
            UNION
            SELECT n2.nspname || '.' || c2.relname
            FROM pg_depend d
            JOIN pg_class c ON c.oid = d.refobjid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_rewrite r ON r.oid = d.objid
            JOIN pg_class c2 ON c2.oid = r.ev_class
            JOIN pg_namespace n2 ON n2.oid = c2.relnamespace
            WHERE n.nspname = :schema AND n2.nspname <> :schema
              AND c2.relkind IN ('v', 'm')
        ) t ORDER BY 1
    """), {"schema": schema}).scalars().all()
    if extras or dependentes:
        partes = []
        if extras:
            partes.append(f"objetos em '{schema}' que não estão na versão nova: "
                          + ", ".join(extras[:10]))
        if dependentes:
            partes.append(f"objetos de outros schemas dependendo de '{schema}': "
                          + ", ".join(dependentes[:10]))
        raise ValueError(
            "Publicação barrada para não apagar nada em silêncio — "
            + "; ".join(partes)
            + ". Mova ou apague esses objetos de propósito (ou ajuste a "
              "configuração) e rode de novo; a versão publicada anterior "
              "continua no lugar.")


def publicar_gold_atomico(engine: Engine, schema_gold: str, schema_staging: str | None = None) -> None:
    """Publica o Gold no banco analítico em transação; nunca recebe a conexão de origem."""
    schema_stg = schema_staging or f"{schema_gold}_staging"
    with engine.begin() as conn:
        _conferir_schema_destino(conn, schema_gold, schema_stg)
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_gold)} CASCADE"))
        conn.execute(text(f"ALTER SCHEMA {quote_ident(schema_stg)} RENAME TO {quote_ident(schema_gold)}"))


def publicar_silver_gold_atomico(
    engine: Engine,
    schema_silver: str,
    schema_silver_staging: str,
    schema_gold: str,
    schema_gold_staging: str,
) -> None:
    """Troca Silver e Gold juntos no banco analítico, ou reverte ambos se falhar."""
    with engine.begin() as conn:
        _conferir_schema_destino(conn, schema_silver, schema_silver_staging)
        _conferir_schema_destino(conn, schema_gold, schema_gold_staging)
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_silver)} CASCADE"))
        conn.execute(text(f"ALTER SCHEMA {quote_ident(schema_silver_staging)} RENAME TO {quote_ident(schema_silver)}"))
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_gold)} CASCADE"))
        conn.execute(text(f"ALTER SCHEMA {quote_ident(schema_gold_staging)} RENAME TO {quote_ident(schema_gold)}"))
