import re
import unicodedata
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela
from motor.conexao import quote_ident


def normalizar_nome(col: str) -> str:
    norm = unicodedata.normalize("NFKD", str(col)).encode("ascii", "ignore").decode("ascii")
    norm = re.sub(r"[^a-zA-Z0-9]+", "_", norm.lower().strip()).strip("_")
    return norm or "col"


def _sql_limpar_moeda(col_q: str) -> str:
    """Converte texto monetÃ¡rio BR ('R$ 1.234,56') ou US ('1,234.56') para NUMERIC(18,2) com seguranÃ§a no Postgres."""
    return rf"""
    CASE
        WHEN {col_q} IS NULL OR BTRIM({col_q}::text) = '' THEN NULL
        WHEN BTRIM({col_q}::text) ~ '^[+-]?[0-9]+(\.[0-9]+)?$' THEN BTRIM({col_q}::text)::numeric(18,2)
        WHEN REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g') ~ '^[+-]?[0-9]{{1,3}}(\.[0-9]{{3}})+,[0-9]+$'
            THEN REPLACE(REPLACE(REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g'), '.', ''), ',', '.')::numeric(18,2)
        WHEN REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g') ~ '^[+-]?[0-9]+,[0-9]+$'
            THEN REPLACE(REGEXP_REPLACE(BTRIM({col_q}::text), '[R$\s]', '', 'g'), ',', '.')::numeric(18,2)
        ELSE NULL
    END
    """.strip()


def _sql_data_existe(ano: str, mes: str, dia: str) -> str:
    """Expressao booleana: ano/mes/dia formam uma data real do calendario.

    A regex de formato nao basta: '2026-02-30' casa com AAAA-MM-DD, mas
    30 de fevereiro nao existe e o cast direto derrubava a rodada inteira
    com DatetimeFieldOverflow. Validar os componentes (incl. ano bissexto)
    antes de converter faz a data impossivel virar NULL/quarentena, que e
    o comportamento da esteira de arquivos para sujeira conhecida.
    """
    return (
        f"({ano} BETWEEN 1 AND 9999 AND {mes} BETWEEN 1 AND 12 AND {dia} BETWEEN 1 AND "
        f"CASE WHEN {mes} = 2 THEN CASE WHEN ({ano} % 4 = 0 AND {ano} % 100 <> 0) "
        f"OR {ano} % 400 = 0 THEN 29 ELSE 28 END "
        f"WHEN {mes} IN (4, 6, 9, 11) THEN 30 ELSE 31 END)"
    )


def _sql_limpar_data(col_q: str) -> str:
    """Converte textos de data 'YYYY-MM-DD' ou 'DD/MM/YYYY' para DATE sem quebrar a query.

    Data com formato certo mas inexistente no calendario (2026-02-30,
    30/02/2026, 2026-13-01) vira NULL; quem conta/separa e a flag de
    construir_flags_data_invalida. O CASE aninhado garante que os casts
    de componente so rodam quando a regex de formato ja casou.

    Competencia 'YYYY-MM' (folha de pagamento, mensalidade) e formato
    legitimo sem dia: vira o primeiro dia do mes, como na esteira de
    arquivos. Sem isso, a flag de data invalida mandava a tabela
    inteira para a quarentena (folha_pagamento 27.262 -> 0 na rodada
    do treino_rh). Mes fora de 1-12 continua invalido e contado.
    """
    t = f"BTRIM({col_q}::text)"
    ano_iso = f"SUBSTRING({t}, 1, 4)::integer"
    mes_iso = f"SUBSTRING({t}, 6, 2)::integer"
    dia_iso = f"SUBSTRING({t}, 9, 2)::integer"
    dia_br = f"SUBSTRING({t}, 1, 2)::integer"
    mes_br = f"SUBSTRING({t}, 4, 2)::integer"
    ano_br = f"SUBSTRING({t}, 7, 4)::integer"
    return f"""
    CASE
        WHEN {col_q} IS NULL OR {t} = '' THEN NULL
        WHEN {t} ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}' THEN
            CASE WHEN {_sql_data_existe(ano_iso, mes_iso, dia_iso)}
                 THEN make_date({ano_iso}, {mes_iso}, {dia_iso}) ELSE NULL END
        WHEN {t} ~ '^[0-9]{{2}}/[0-9]{{2}}/[0-9]{{4}}' THEN
            CASE WHEN {_sql_data_existe(ano_br, mes_br, dia_br)}
                 THEN make_date({ano_br}, {mes_br}, {dia_br}) ELSE NULL END
        WHEN {t} ~ '^[0-9]{{4}}-[0-9]{{2}}$' THEN
            CASE WHEN {_sql_data_existe(ano_iso, mes_iso, "1")}
                 THEN make_date({ano_iso}, {mes_iso}, 1) ELSE NULL END
        ELSE NULL
    END
    """.strip()


def _sql_limpar_timestamp(col_q: str, com_fuso: bool = False) -> str:
    """Converte texto ISO/BR de data-hora para TIMESTAMP(TZ) sem quebrar a query.

    Mesmo cuidado de _sql_limpar_data: o cast direto derrubava a rodada
    com data inexistente (2026-02-30 10:00) ou hora impossivel (25:00).
    So converte depois de validar calendario e relogio; o resto vira NULL
    e e contado pela flag de data invalida.
    """
    t = f"BTRIM({col_q}::text)"
    tipo_alvo = "timestamptz" if com_fuso else "timestamp"
    ano_iso = f"SUBSTRING({t}, 1, 4)::integer"
    mes_iso = f"SUBSTRING({t}, 6, 2)::integer"
    dia_iso = f"SUBSTRING({t}, 9, 2)::integer"
    dia_br = f"SUBSTRING({t}, 1, 2)::integer"
    mes_br = f"SUBSTRING({t}, 4, 2)::integer"
    ano_br = f"SUBSTRING({t}, 7, 4)::integer"
    # hora/minuto ficam nas mesmas posicoes nos dois formatos (12-13, 15-16);
    # segundo e opcional, entao so le os digitos se o ':' estiver la
    hora = f"SUBSTRING({t}, 12, 2)::integer"
    minuto = f"SUBSTRING({t}, 15, 2)::integer"
    segundo = (f"CASE WHEN SUBSTRING({t}, 17, 1) = ':' "
               f"THEN SUBSTRING({t}, 18, 2)::integer ELSE 0 END")
    relogio_ok = f"({hora} <= 23 AND {minuto} <= 59 AND {segundo} <= 60)"
    # deslocamento de fuso fora de +-15:59 tambem derruba o cast
    fuso_h = f"SUBSTRING({t} FROM '[+-]([0-9]{{2}}):[0-9]{{2}}$')"
    fuso_m = f"SUBSTRING({t} FROM '[+-][0-9]{{2}}:([0-9]{{2}})$')"
    fuso_ok = (f"({fuso_h} IS NULL OR ({fuso_h}::integer <= 15 "
               f"AND {fuso_m}::integer <= 59))")
    fracao_br = (f"COALESCE(SUBSTRING({t} FROM "
                 f"'^[0-9]{{2}}/[0-9]{{2}}/[0-9]{{4}} [0-9]{{2}}:[0-9]{{2}}:[0-9]{{2}}(\\.[0-9]+)')::double precision, 0)")
    return f"""
    CASE
        WHEN {col_q} IS NULL OR {t} = '' THEN NULL
        WHEN {t} ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}[T ][0-9]{{2}}:[0-9]{{2}}(:[0-9]{{2}}(\\.[0-9]+)?)?(Z|[+-][0-9]{{2}}:[0-9]{{2}})?$' THEN
            CASE WHEN {_sql_data_existe(ano_iso, mes_iso, dia_iso)} AND {relogio_ok} AND {fuso_ok}
                 THEN {t}::{tipo_alvo} ELSE NULL END
        WHEN {t} ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}$' THEN
            CASE WHEN {_sql_data_existe(ano_iso, mes_iso, dia_iso)}
                 THEN make_date({ano_iso}, {mes_iso}, {dia_iso})::{tipo_alvo} ELSE NULL END
        WHEN {t} ~ '^[0-9]{{2}}/[0-9]{{2}}/[0-9]{{4}} [0-9]{{2}}:[0-9]{{2}}(:[0-9]{{2}}(\\.[0-9]+)?)?$' THEN
            CASE WHEN {_sql_data_existe(ano_br, mes_br, dia_br)} AND {relogio_ok}
                 THEN make_timestamp({ano_br}, {mes_br}, {dia_br}, {hora}, {minuto},
                                     {segundo} + {fracao_br})::{tipo_alvo}
                 ELSE NULL END
        WHEN {t} ~ '^[0-9]{{2}}/[0-9]{{2}}/[0-9]{{4}}$' THEN
            CASE WHEN {_sql_data_existe(ano_br, mes_br, dia_br)}
                 THEN make_date({ano_br}, {mes_br}, {dia_br})::{tipo_alvo} ELSE NULL END
        WHEN {t} ~ '^[0-9]{{4}}-[0-9]{{2}}$' THEN
            CASE WHEN {_sql_data_existe(ano_iso, mes_iso, "1")}
                 THEN make_date({ano_iso}, {mes_iso}, 1)::{tipo_alvo} ELSE NULL END
        ELSE NULL
    END
    """.strip()


def _sql_data_invalida(col_q: str) -> str:
    """TRUE quando ha texto preenchido que nao vira data: sujeira a contar."""
    return (f"({col_q} IS NOT NULL AND BTRIM({col_q}::text) <> '' "
            f"AND ({_sql_limpar_data(col_q)}) IS NULL)")


def _sql_timestamp_invalido(col_q: str, com_fuso: bool = False) -> str:
    """TRUE quando ha texto preenchido que nao vira data-hora: sujeira a contar."""
    return (f"({col_q} IS NOT NULL AND BTRIM({col_q}::text) <> '' "
            f"AND ({_sql_limpar_timestamp(col_q, com_fuso)}) IS NULL)")


def _buscar_sql_custom(pasta_sql: Path, subpasta: str, banco: str, tabela: str) -> Path | None:
    raiz = Path(pasta_sql).resolve()
    for cand in [
        pasta_sql / subpasta / banco / f"{tabela}.sql",
        pasta_sql / subpasta / f"{tabela}.sql",
    ]:
        resolvido = cand.resolve()
        # nome de banco/tabela com ../ não sai da pasta sql/
        if not resolvido.is_relative_to(raiz):
            continue
        if resolvido.exists():
            return resolvido
    return None


def _metadados_colunas(regra_tabela: dict | None) -> dict:
    return {
        normalizar_nome(nome): meta or {}
        for nome, meta in ((regra_tabela or {}).get("colunas") or {}).items()
    }


def _aliases_colunas(info: InfoTabela) -> list[str]:
    """Alias normalizado de cada coluna, na ordem, sem colisao."""
    aliases: list[str] = []
    usados: set[str] = set()
    for c in info.colunas:
        nome_alias = normalizar_nome(c.nome)
        base_alias, sufixo = nome_alias, 2
        while nome_alias in usados:
            nome_alias = f"{base_alias}_{sufixo}"; sufixo += 1
        usados.add(nome_alias)
        aliases.append(nome_alias)
    return aliases


def _tratamento_data(c, meta_coluna: dict) -> str | None:
    """Como a coluna e tratada como data: 'data', 'timestamp', 'timestamptz' ou None."""
    tipo = c.tipo_sql.lower()
    semantica = str(meta_coluna.get("semantica", "")).strip().lower()
    if any(tipo.startswith(prefixo) for prefixo in (
        "character varying", "varchar", "nvarchar", "nchar", "character", "char", "text", "string"
    )):
        return "data" if semantica == "data_hora" else None
    if "timestamp" in tipo or tipo.startswith(("datetime", "smalldatetime")):
        return "timestamptz" if "with time zone" in tipo or "timezone" in tipo else "timestamp"
    if tipo.startswith("date"):
        return "data"
    return None


def construir_flags_data_invalida(
    info: InfoTabela, regra_tabela: dict | None = None
) -> list[tuple[str, str, str]]:
    """Flags booleanas _data_invalida_<coluna> para a tabela temporaria da Silver.

    Sem a flag, data impossivel virando NULL ficava indistinguivel de
    nulo de origem e a sujeira sumia em silencio. Com ela, a linha vai
    para a quarentena com motivo 'Data invalida em <coluna>' e entra na
    contagem linhas_data_invalida. A flag so existe na temporaria e na
    quarentena (evidencia); a Silver publicada nao a carrega.
    Retorna (alias da coluna, alias da flag, expressao SELECT da flag).
    """
    metadados_colunas = _metadados_colunas(regra_tabela)
    aliases = _aliases_colunas(info)
    usados = set(aliases)
    flags: list[tuple[str, str, str]] = []
    for c, nome_alias in zip(info.colunas, aliases):
        meta_coluna = metadados_colunas.get(normalizar_nome(c.nome), {})
        tratamento = _tratamento_data(c, meta_coluna)
        if tratamento is None:
            continue
        cq = '"' + c.nome.replace('"', '""') + '"'
        flag = f"_data_invalida_{nome_alias}"
        base_flag, sufixo = flag, 2
        while flag in usados:
            flag = f"{base_flag}_{sufixo}"; sufixo += 1
        usados.add(flag)
        invalida = (_sql_data_invalida(cq) if tratamento == "data"
                    else _sql_timestamp_invalido(cq, tratamento == "timestamptz"))
        flags.append((nome_alias, flag, f"{invalida} AS {quote_ident(flag)}"))
    return flags


def construir_select_silver(info: InfoTabela, schema_origem: str, regra_tabela: dict | None = None) -> list[str]:
    """Gera a lista de expressÃµes SELECT de limpeza/padronizaÃ§Ã£o para cada coluna da tabela."""
    expressoes: list[str] = []
    metadados_colunas = _metadados_colunas(regra_tabela)
    for c, nome_alias in zip(info.colunas, _aliases_colunas(info)):
        # Colunas da origem podem conter espaÃ§os/acentos; os nomes vÃªm do catÃ¡logo,
        # enquanto aliases Gold sÃ£o normalizados e validados.
        cq = '"' + c.nome.replace('"', '""') + '"'
        alias = quote_ident(nome_alias)
        meta_coluna = metadados_colunas.get(normalizar_nome(c.nome), {})
        semantica = str(meta_coluna.get("semantica", "")).strip().lower()
        normalizacao = str(meta_coluna.get("normalizacao", "")).strip().lower()
        tipo = c.tipo_sql.lower()

        if any(tipo.startswith(prefixo) for prefixo in (
            "character varying", "varchar", "nvarchar", "nchar", "character", "char", "text", "string"
        )):
            if semantica == "valor_monetario":
                expressoes.append(f"{_sql_limpar_moeda(cq)} AS {alias}")
            elif semantica == "data_hora":
                expressoes.append(f"{_sql_limpar_data(cq)} AS {alias}")
            elif semantica in {"valor_numerico", "quantidade", "percentual"}:
                expressoes.append(f"NULLIF(BTRIM({cq}::text), '')::numeric AS {alias}")
            elif normalizacao == "maiusculas":
                expressoes.append(f"UPPER(NULLIF(BTRIM({cq}::text), '')) AS {alias}")
            elif normalizacao == "minusculas":
                expressoes.append(f"LOWER(NULLIF(BTRIM({cq}::text), '')) AS {alias}")
            else:
                expressoes.append(rf"NULLIF(REGEXP_REPLACE(BTRIM({cq}::text), '\s+', ' ', 'g'), '') AS {alias}")
        elif any(tipo.startswith(prefixo) for prefixo in ("numeric", "decimal", "double", "real", "money", "float")):
            valor_num = _sql_limpar_moeda(cq) if tipo.startswith("money") else f"NULLIF(BTRIM({cq}::text), '')::numeric"
            expressoes.append(f"ROUND(({valor_num})::numeric, 4) AS {alias}")
        elif tipo.startswith(("smallint", "integer", "bigint", "serial", "tinyint")) \
                or tipo == "int" or tipo.startswith("int "):
            expressoes.append(f"NULLIF(BTRIM({cq}::text), '')::bigint AS {alias}")
        elif "timestamp" in tipo or tipo.startswith(("datetime", "smalldatetime")):
            com_fuso = "with time zone" in tipo or "timezone" in tipo
            expressoes.append(f"{_sql_limpar_timestamp(cq, com_fuso)} AS {alias}")
        elif tipo.startswith("date"):
            expressoes.append(f"{_sql_limpar_data(cq)} AS {alias}")
        elif tipo.startswith(("boolean", "bool", "bit")):
            # SQL Server BIT e alguns drivers retornam 0/1; PostgreSQL aceita true/false,
            # mas não a representação numérica em todos os contextos.
            expressoes.append(
                f"CASE WHEN LOWER(BTRIM({cq}::text)) IN ('1', 'true', 't', 'yes', 'y') THEN TRUE "
                f"WHEN LOWER(BTRIM({cq}::text)) IN ('0', 'false', 'f', 'no', 'n') THEN FALSE "
                f"ELSE NULL END AS {alias}"
            )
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
    """Executa a camada Silver inteiramente dentro do PostgreSQL (limpeza, deduplicaÃ§Ã£o, quarentena e regras de negÃ³cio)."""
    schema_orig = cfg_banco.get("schema_origem", "public")
    schema_sil = cfg_banco.get("schema_silver", "dw_silver")
    regra_tab = (cfg_banco.get("regras_tabelas") or {}).get(info.nome, {})
    fator_iqr = float(cfg_banco.get("quarentena_fator_iqr", 10.0))

    t_norm = normalizar_nome(info.nome)
    orig_fqn = f"{quote_ident(schema_orig)}.{quote_ident(t_norm)}"
    sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
    quar_fqn = f"{quote_ident(schema_sil)}.{quote_ident(f'quarentena_{t_norm}')}"
    raw_tmp_fqn = f"{quote_ident(schema_sil)}.{quote_ident(f'_tmp_base_{t_norm}')}"

    cols_map = {normalizar_nome(c.nome): c for c in info.colunas}
    chave_cfg = regra_tab.get("chave") or info.pks
    chaves_cfg = [chave_cfg] if isinstance(chave_cfg, str) else list(chave_cfg or [])
    chaves = [normalizar_nome(valor) for valor in chaves_cfg]
    chaves_ausentes = [valor for valor in chaves if valor not in cols_map]
    if chaves_ausentes:
        raise ValueError(f"Chave(s) nao encontrada(s) em {info.nome}: {chaves_ausentes}")
    if incremental and len(chaves) > 1:
        raise ValueError("Carga incremental com chave composta nao e suportada.")
    chave = chaves[0] if len(chaves) == 1 else None
    obrigatorias = [normalizar_nome(x) for x in (regra_tab.get("obrigatorias") or []) if normalizar_nome(x) in cols_map]
    positivas = [normalizar_nome(x) for x in (regra_tab.get("positivas") or []) if normalizar_nome(x) in cols_map]
    col_inc = normalizar_nome(regra_tab["coluna_incremental"]) if regra_tab.get("coluna_incremental") else None

    with engine.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {quote_ident(schema_sil)}"))

        # O extrator conta as linhas durante o streaming; evitar outra leitura integral.
        linhas_origem = int((cfg_banco.get("_linhas_snapshot") or {}).get(info.nome, 0))

        # Flags de data invalida so no caminho padrao; SQL customizado
        # assume a propria limpeza e nao ganha coluna extra na temporaria.
        flags_data: list[tuple[str, str, str]] = []

        # Se houver SQL customizado na pasta sql/01_silver/, usa ele diretamente
        sql_custom_sil = _buscar_sql_custom(pasta_sql, "01_silver", nome_banco, info.nome)
        if sql_custom_sil:
            query_base = sql_custom_sil.read_text(encoding="utf-8").format(
                schema_origem=quote_ident(schema_orig),
                schema_silver=quote_ident(schema_sil),
                tabela=quote_ident(t_norm),
            ).rstrip().rstrip(";")
            from motor.fontes import problema_consulta
            motivo = problema_consulta(query_base)
            if motivo:
                raise ValueError(
                    f"SQL customizado {sql_custom_sil.name} recusado: "
                    f"{motivo}")
            conn.execute(text(f"DROP TABLE IF EXISTS {raw_tmp_fqn}"))
            conn.execute(text(f"CREATE TABLE {raw_tmp_fqn} AS {query_base}"))
        else:
            expressoes = construir_select_silver(info, schema_orig, regra_tab)
            flags_data = construir_flags_data_invalida(info, regra_tab)
            expressoes = expressoes + [expr_flag for _, _, expr_flag in flags_data]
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

        # Construir condiÃ§Ãµes de Quarentena (nulos obrigatÃ³rios, negativos, anomalias extremas IQR)
        motivos_sql: list[str] = []
        if chaves:
            condicao_chave_nula = " OR ".join(f"{quote_ident(col)} IS NULL" for col in chaves)
            rotulo_chave = ", ".join(chaves)
            motivos_sql.append(
                f"CASE WHEN {condicao_chave_nula} THEN 'Chave nula em {rotulo_chave}' END"
            )
        for col_ob in obrigatorias:
            motivos_sql.append(f"CASE WHEN {quote_ident(col_ob)} IS NULL THEN 'Nulo obrigatÃ³rio em {col_ob}' END")
        for col_pos in positivas:
            motivos_sql.append(f"CASE WHEN {quote_ident(col_pos)} < 0 THEN 'Valor negativo em {col_pos}' END")
        for alias_data, flag_data, _ in flags_data:
            motivos_sql.append(
                f"CASE WHEN {quote_ident(flag_data)} THEN 'Data invalida em {alias_data}' END"
            )

        # IQR exige ordenacao por coluna. Limites evitam N varreduras completas em fatos grandes.
        limite_iqr_linhas = int(cfg_banco.get("quarentena_max_linhas_iqr", 200_000))
        max_colunas_iqr = int(cfg_banco.get("max_colunas_iqr_por_tabela", 8))
        candidatos_iqr = []
        for col_n, cinfo in cols_map.items():
            tipo_c = cinfo.tipo_sql.lower()
            semantica = str(
                next((meta.get("semantica", "") for nome, meta in (regra_tab.get("colunas") or {}).items()
                      if normalizar_nome(nome) == col_n), "")
            ).lower()
            if tipo_c.startswith(("numeric", "decimal", "double", "real", "money", "float")) or (
                semantica in {"valor_monetario", "valor_numerico", "quantidade", "percentual"}
            ):
                candidatos_iqr.append(col_n)
        prioridade_iqr = [normalizar_nome(x) for x in (cfg_banco.get("colunas_atipicos") or [])]
        prioridade_ordem = {nome: idx for idx, nome in enumerate(prioridade_iqr)}
        candidatos_iqr.sort(key=lambda nome: (prioridade_ordem.get(nome, len(prioridade_iqr)), nome))
        executa_iqr = linhas_origem <= limite_iqr_linhas
        for col_n in candidatos_iqr[:max_colunas_iqr] if executa_iqr else []:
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
        rotulo_duplicata = f"Duplicata na chave {', '.join(chaves)}".replace("'", "''")

        # DeduplicaÃ§Ã£o via ROW_NUMBER() OVER (PARTITION BY chave)
        if chaves:
            coluna_desempate_cfg = regra_tab.get("coluna_desempate") or regra_tab.get("coluna_incremental")
            coluna_desempate = normalizar_nome(coluna_desempate_cfg) if coluna_desempate_cfg else None
            ordem = []
            if coluna_desempate and coluna_desempate in cols_map:
                ordem.append(f"{quote_ident(coluna_desempate)} DESC NULLS LAST")
            # O serializador da linha desempata empates sem depender do ctid,
            # cuja ordem pode mudar entre snapshots e reorganizacoes fisicas.
            ordem.append("to_jsonb(t)::text ASC")
            particao_chave = ", ".join(quote_ident(col) for col in chaves)
            dedup_expr = f"ROW_NUMBER() OVER (PARTITION BY {particao_chave} ORDER BY {', '.join(ordem)})"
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
                CONCAT_WS('; ', _motivo_regra, CASE WHEN _rn > 1 THEN '{rotulo_duplicata}' END) AS _motivo_quarentena
            FROM avaliada
            WHERE _motivo_regra IS NOT NULL OR _rn > 1
        """))

        # Tabela Silver limpa (apenas registros vÃ¡lidos e sem duplicatas)
        if incremental and col_inc and conn.execute(text("SELECT to_regclass(:fqn)"), {"fqn": f"{schema_sil}.{t_norm}"}).scalar() and chave:
            # Merge incremental seguro: remove chaves que chegaram atualizadas e insere a versÃ£o nova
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

        # Aplicar regra de negÃ³cio customizada (sql/02_regras_negocio/<tabela>.sql), se existir
        regra_neg_aplicada = None
        sql_regra = _buscar_sql_custom(pasta_sql, "02_regras_negocio", nome_banco, info.nome)
        if sql_regra:
            regra_neg_aplicada = str(sql_regra.name)
            query_regra = sql_regra.read_text(encoding="utf-8").format(
                schema_silver=quote_ident(schema_sil),
                tabela=quote_ident(t_norm),
            ).rstrip().rstrip(";")
            from motor.fontes import problema_consulta
            motivo = problema_consulta(query_regra)
            if motivo:
                raise ValueError(
                    f"SQL customizado {sql_regra.name} recusado: {motivo}")
            regra_tmp = f"{quote_ident(schema_sil)}.{quote_ident(f'_tmp_regra_{t_norm}')}"
            conn.execute(text(f"DROP TABLE IF EXISTS {regra_tmp}"))
            conn.execute(text(f"CREATE TABLE {regra_tmp} AS {query_regra}"))
            conn.execute(text(f"DROP TABLE IF EXISTS {sil_fqn} CASCADE"))
            conn.execute(text(f"ALTER TABLE {regra_tmp} RENAME TO {quote_ident(t_norm)}"))

        linhas_silver = int(conn.execute(text(f"SELECT COUNT(*) FROM {sil_fqn}")).scalar() or 0)
        stats_quar = conn.execute(text(f"""
            SELECT COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE _motivo_quarentena ILIKE '%Duplicata na chave%') AS duplicadas,
                   COUNT(*) FILTER (WHERE _motivo_quarentena ILIKE '%Data invalida em%') AS data_invalida
            FROM {quar_fqn}
        """)).mappings().one()
        linhas_quar_total = int(stats_quar["total"] or 0)
        linhas_duplicadas = int(stats_quar["duplicadas"] or 0)
        linhas_data_invalida = int(stats_quar["data_invalida"] or 0)
        linhas_quar = linhas_quar_total - linhas_duplicadas

        # DocumentaÃ§Ã£o viva no PostgreSQL
        regra_lbl = regra_neg_aplicada or "padrao_automatico"
        conn.execute(text(
            f"COMMENT ON TABLE {sil_fqn} IS 'Camada Silver limpa a partir de {schema_orig}.{info.nome}. Regra de negÃ³cio: {regra_lbl}.'"
        ))

    return {
        "tabela": t_norm,
        "tabela_origem": info.nome,
        "linhas_origem": linhas_origem,
        "linhas_silver": linhas_silver,
        "linhas_quarentena": linhas_quar,
        "linhas_quarentena_total": linhas_quar_total,
        "linhas_duplicadas": linhas_duplicadas,
        "linhas_data_invalida": linhas_data_invalida,
        "iqr_pulado_por_volume": bool(linhas_origem > limite_iqr_linhas),
        "regra_negocio": regra_neg_aplicada,
    }
