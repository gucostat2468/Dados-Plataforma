from datetime import date, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela, eh_coluna_lgpd
from motor.conexao import quote_ident
from motor.contrato_semantico_sql import metadados_colunas_normalizados
from motor.modelo_powerbi_sql import montar_hierarquias, montar_seguranca
from motor.silver_sql import normalizar_nome


def _parse_data_cfg(valor, campo: str) -> date:
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor).strip())
    except ValueError:
        raise ValueError(
            f"calendario.{campo}: data inválida {valor!r}; use AAAA-MM-DD.") from None


def _limites_calendario(cfg_banco: dict) -> dict:
    """Teto/piso do calendário: data plantada não estica o calendário.

    Sem declaração, o teto é hoje + 366 dias: uma data de 2028 plantada
    na origem não cria ano vazio no filtro do Power BI, e a linha cai no
    membro -1 contada e registrada (nunca some em silêncio). Quem tem
    meta/previsão legítima de longo prazo declara
    ``calendario: {teto_data_futura: AAAA-MM-DD}`` ou ``sem_teto: true``
    (a escolha fica registrada no HTML). ``piso_data_passada`` é o
    simétrico opcional para data antiga plantada; sem declaração não há
    piso, porque histórico longo legítimo é comum.
    """
    cfg = cfg_banco.get("calendario") or {}
    if not isinstance(cfg, dict):
        raise ValueError("calendario: precisa ser um mapa (teto_data_futura, "
                         "max_dias_futuros, sem_teto, piso_data_passada).")
    extras = set(cfg) - {"teto_data_futura", "max_dias_futuros",
                         "sem_teto", "piso_data_passada"}
    if extras:
        raise ValueError(
            f"calendario: campo(s) desconhecido(s) {sorted(extras)}; use "
            "teto_data_futura, max_dias_futuros, sem_teto ou piso_data_passada.")
    if cfg.get("sem_teto") and (cfg.get("teto_data_futura")
                                or cfg.get("max_dias_futuros") is not None):
        raise ValueError(
            "calendario: sem_teto: true conflita com teto_data_futura/"
            "max_dias_futuros; declare só um caminho.")
    teto = None
    origem_teto = "sem teto declarado (sem_teto: true)"
    if not cfg.get("sem_teto"):
        if cfg.get("teto_data_futura"):
            teto = _parse_data_cfg(cfg["teto_data_futura"], "teto_data_futura")
            origem_teto = "teto_data_futura declarado na configuração"
        else:
            dias = cfg.get("max_dias_futuros", 366)
            if not isinstance(dias, int) or isinstance(dias, bool) or dias < 0:
                raise ValueError(
                    "calendario.max_dias_futuros: precisa ser inteiro >= 0 "
                    f"(veio {dias!r}).")
            teto = date.today() + timedelta(days=dias)
            origem_teto = f"padrão: hoje + {dias} dias (max_dias_futuros)"
    piso = (_parse_data_cfg(cfg["piso_data_passada"], "piso_data_passada")
            if cfg.get("piso_data_passada") else None)
    if teto and piso and piso > teto:
        raise ValueError(
            f"calendario: piso_data_passada {piso} depois do teto {teto}.")
    return {"teto": teto, "piso": piso, "origem_teto": origem_teto}


def _nome_papel_data(coluna: str) -> str:
    """data_entrega -> entrega; competencia -> competencia."""
    for prefixo in ("data_hora_", "data_", "dt_"):
        if coluna.startswith(prefixo) and len(coluna) > len(prefixo):
            return coluna[len(prefixo):]
    return coluna


def _expr_sk_tempo(expr_data: str, minimo, maximo) -> str:
    """sk_tempo da data, ou -1 se nula/fora do intervalo do calendário.

    Fora do teto/piso a linha não some: cai no membro -1 e a quantidade
    é contada e registrada em calendario.datas_fora_do_intervalo.
    """
    if minimo is None or maximo is None:
        return "-1"
    return (
        f"CASE WHEN {expr_data} IS NULL "
        f"OR {expr_data}::date < DATE '{minimo.isoformat()}' "
        f"OR {expr_data}::date > DATE '{maximo.isoformat()}' THEN -1 "
        f"ELSE TO_CHAR({expr_data}::date, 'YYYYMMDD')::integer END"
    )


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
    if classificacao in {"CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL"}:
        return True
    # Classificacao explicita de quem conhece o negocio vence a heuristica
    # por nome: salario_bruto declarado INTERNO e medida da folha, nao pode
    # sumir da Gold porque o nome contem "salario"; nome de produto/curso
    # declarado INTERNO idem. Sem declaracao, a heuristica LGPD protege.
    if classificacao in {"INTERNO", "PUBLICO", "PÚBLICO"}:
        return False
    return eh_coluna_lgpd(nome)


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


_AGREGACOES = {"soma", "media", "minimo", "maximo", "distintos",
               "contagem", "unico", "semi_aditiva"}
_TOKENS_MEDIA = {"nota", "nps", "csat", "satisfacao", "media", "preco",
                 "taxa", "pct", "percentual", "idade", "avaliacao",
                 "score", "rating", "price", "rate"}
_TOKENS_SNAPSHOT = {"estoque", "saldo"}


def _medidas_publicadas(regra: dict, colunas_gold: list[str]) -> dict:
    """Medidas declaradas (uso_analitico=medida) que foram publicadas,
    com a agregação que o DAX oficial deve usar.

    `agregacao` declarada na coluna vence; percentual e nome de média
    (nota/preço/taxa) viram média — nunca soma oficial; estoque/saldo
    são snapshot semi-aditivo (somar no tempo erra em silêncio).
    """
    metadados = metadados_colunas_normalizados(regra)
    medidas = {}
    for nome in colunas_gold:
        meta = metadados.get(normalizar_nome(nome), {})
        if str(meta.get("uso_analitico", "")).strip().lower() != "medida":
            continue
        agg = str(meta.get("agregacao", "")).strip().lower()
        if agg not in _AGREGACOES:
            tokens = set(normalizar_nome(nome).split("_"))
            if tokens & _TOKENS_SNAPSHOT:
                agg = "semi_aditiva"
            elif str(meta.get("semantica", "")).strip().lower() == "percentual" \
                    or tokens & _TOKENS_MEDIA:
                agg = "media"
            else:
                agg = "soma"
        medidas[nome] = agg
    return medidas


def _enriquecer_relacoes(relacionamentos: list[dict]) -> list[dict]:
    """Cardinalidade/direção/ativa por relação, para o guia do Power BI.

    No Power BI só UMA relação entre o mesmo par de tabelas fica ativa;
    role-playing (vendedor/gerente para a mesma dimensão) entra com a
    segunda em diante INATIVA, ativada na medida com USERELATIONSHIP —
    sem isso o guia mandava ativar tudo e o Power BI recusava/ambiguava.
    """
    pares_ativos: set[tuple[str, str]] = set()
    for rel in relacionamentos:
        rel.setdefault("cardinalidade", "muitos_para_um")
        rel.setdefault("direcao_filtro", "unica_dimensao_para_fato")
        par = (rel.get("fato"), rel.get("dim"))
        if "ativa" not in rel:
            rel["ativa"] = par not in pares_ativos
        if rel["ativa"]:
            pares_ativos.add(par)
        rel.setdefault("colunas_fato", [rel.get("coluna_fato")])
        rel.setdefault("colunas_dim", [rel.get("coluna_dim")])
        rel.setdefault("papel", rel.get("coluna_origem") or rel.get("coluna_fato"))
    return relacionamentos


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
            relacoes_configuradas, regras_tab, cfg_banco,
        )

    dims_info = [i for i in infos if i.papel_sugerido == "DIM"]
    fatos_info = [i for i in infos if i.papel_sugerido == "FATO"]
    if not fatos_info or not dims_info:
        raise ValueError("Modelo estrela requer ao menos uma tabela FATO e uma DIM declaradas na configuracao.")
    if not tem_ligacoes:
        raise ValueError("Modelo estrela requer ao menos uma relacao valida declarada ou uma FK entre tabelas selecionadas.")

    tabelas_criadas: dict[str, dict] = {}
    relacionamentos: list[dict] = []
    relacionamentos_nao_publicados: list[dict] = []
    herancas: list[dict] = []
    colunas_nao_publicadas: list[dict] = []
    avisos_modelo: list[str] = []
    calendario_info: dict = {}

    # Relacoes declaradas (config) + FKs reais da origem. So elas ligam
    # tabelas: nome de coluna igual, sozinho, nao prova relacionamento
    # (cliente_id em duas tabelas pode ser outra coisa) e ligar por
    # coincidencia de nome publica numero errado em silencio.
    relacoes_todas = list(relacoes_configuradas) + [
        {"tabela_origem": i.nome, **fk} for i in infos for fk in i.fks
    ]
    nomes_dim = {normalizar_nome(i.nome) for i in dims_info}
    nomes_fato = {normalizar_nome(i.nome) for i in fatos_info}

    def _rels(origem_norm: str, destinos: set[str]) -> list[dict]:
        vistas, saida = set(), []
        for rel in relacoes_todas:
            if normalizar_nome(rel.get("tabela_origem", "")) != origem_norm:
                continue
            destino = normalizar_nome(rel.get("tabela_destino", ""))
            if destino not in destinos:
                continue
            chave = (normalizar_nome(rel.get("coluna_origem", "")), destino,
                     normalizar_nome(rel.get("coluna_destino", "")))
            if chave in vistas or not chave[0] or not chave[2]:
                continue
            vistas.add(chave)
            saida.append({"coluna_origem": chave[0], "tabela_destino": destino,
                          "coluna_destino": chave[2]})
        return saida

    # Dimensao que aponta para outra dimensao (snowflake declarado, ex.:
    # funcionarios -> departamentos/cargos) precisa nascer depois da
    # dimensao destino, para a FK sk_* ser real e o Power BI filtrar
    # fato por cargo/departamento. Antes a coluna natural ficava solta
    # na dimensao e a dimensao destino nascia desconectada do modelo.
    dims_ordenadas: list = []
    pendentes = list(dims_info)
    while pendentes:
        prontas = [i for i in pendentes
                   if all(r["tabela_destino"] in {normalizar_nome(x.nome) for x in dims_ordenadas}
                          or r["tabela_destino"] == normalizar_nome(i.nome)
                          for r in _rels(normalizar_nome(i.nome), nomes_dim))]
        if not prontas:
            raise ValueError(
                "Relacionamentos entre dimensoes formam ciclo: "
                + ", ".join(i.nome for i in pendentes)
                + ". Revise os relacionamentos declarados.")
        dims_ordenadas.extend(prontas)
        pendentes = [i for i in pendentes if i not in prontas]

    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_stg)} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {quote_ident(schema_stg)}"))

        # 1. Criar Dimensões (DIM_*)
        mapa_dim_pk: dict[str, dict] = {}  # chave_negocio -> {dim_nome, sk_col, tipo_pk}
        for info in dims_ordenadas:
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

            # Snowflake declarado: coluna que aponta para outra dimensao
            # vira sk_<destino> com FK real (role-playing ganha sufixo da
            # coluna de origem para nao colidir).
            snow_rels = [r for r in _rels(t_norm, nomes_dim)
                         if r["tabela_destino"] != t_norm
                         and f"dim_{r['tabela_destino']}" in tabelas_criadas
                         and r["coluna_origem"] in {c["column_name"] for c in cols_gold}
                         and r["coluna_destino"] in tabelas_criadas[
                             f"dim_{r['tabela_destino']}"]["colunas"]]
            for r in _rels(t_norm, nomes_dim):
                if r["tabela_destino"] != t_norm \
                        and r["coluna_origem"] not in {c["column_name"] for c in cols_gold} \
                        and r["coluna_origem"] in {c["column_name"] for c in cols}:
                    relacionamentos_nao_publicados.append({
                        "fato": dim_nome, "coluna_fato": r["coluna_origem"],
                        "dim": f"dim_{r['tabela_destino']}",
                        "coluna_dim": r["coluna_destino"],
                        "motivo": "coluna de ligacao cortada da Gold por "
                                  "classificacao/LGPD; relacao nao publicada",
                    })
            contagem_destino: dict[str, int] = {}
            for r in snow_rels:
                contagem_destino[r["tabela_destino"]] = contagem_destino.get(r["tabela_destino"], 0) + 1
            snow_por_coluna: dict[str, dict] = {}
            for r in snow_rels:
                destino = r["tabela_destino"]
                sk_destino = (f"sk_{destino}" if contagem_destino[destino] == 1
                              else f"sk_{destino}_{r['coluna_origem']}")
                snow_por_coluna[r["coluna_origem"]] = {**r, "sk_destino": sk_destino,
                                                       "dim_destino": f"dim_{destino}"}
            select_dim = [f"ROW_NUMBER() OVER (ORDER BY sub.{quote_ident(pk_neg)})::bigint AS {quote_ident(sk_col)}"]
            joins_dim: list[str] = []
            cols_saida: list[str] = []
            for idx_c, c in enumerate(cols_gold):
                cn = c["column_name"]
                if cn in snow_por_coluna:
                    snow = snow_por_coluna[cn]
                    alias = f"sd{idx_c}"
                    destino_fqn = f"{quote_ident(schema_stg)}.{quote_ident(snow['dim_destino'])}"
                    joins_dim.append(
                        f"LEFT JOIN {destino_fqn} {alias} "
                        f"ON {alias}.{quote_ident(snow['coluna_destino'])}::text = sub.{quote_ident(cn)}::text")
                    select_dim.append(
                        f"COALESCE({alias}.{quote_ident(f'sk_{snow['tabela_destino']}')}, -1)::bigint "
                        f"AS {quote_ident(snow['sk_destino'])}")
                    cols_saida.append(snow["sk_destino"])
                else:
                    select_dim.append(f"sub.{quote_ident(cn)}")
                    cols_saida.append(cn)

            conn.execute(text(f"""
                CREATE TABLE {dim_fqn} AS
                SELECT {', '.join(select_dim)}
                FROM (
                    SELECT DISTINCT ON ({quote_ident(pk_neg)}) {col_defs}
                    FROM {sil_fqn}
                    WHERE {quote_ident(pk_neg)} IS NOT NULL
                    ORDER BY {quote_ident(pk_neg)}
                ) sub
                {' '.join(joins_dim)}
            """))

            # Inserir membro desconhecido -1 (padrão Kimball) para garantir 0 órfãos
            vals_unknown = ["-1::bigint"]
            for c in cols_gold:
                cn, dt = c["column_name"], c["data_type"].lower()
                if cn in snow_por_coluna:
                    vals_unknown.append("-1::bigint")
                elif cn == pk_neg:
                    if dt in ("integer", "bigint", "smallint", "numeric"):
                        vals_unknown.append("-1")
                    else:
                        vals_unknown.append("'-1'")
                elif dt in ("character varying", "text", "character"):
                    vals_unknown.append("'Não informado'")
                else:
                    vals_unknown.append("NULL")

            cols_saida_sql = ", ".join(quote_ident(c) for c in cols_saida)
            conn.execute(text(
                f"INSERT INTO {dim_fqn} ({quote_ident(sk_col)}, {cols_saida_sql}) VALUES ({', '.join(vals_unknown)})"
            ))
            conn.execute(text(f"ALTER TABLE {dim_fqn} ADD PRIMARY KEY ({quote_ident(sk_col)})"))
            conn.execute(text(f"CREATE INDEX {quote_ident(f'idx_{dim_nome}_{pk_neg}')} ON {dim_fqn} ({quote_ident(pk_neg)})"))
            for cn, snow in snow_por_coluna.items():
                destino_fqn = f"{quote_ident(schema_stg)}.{quote_ident(snow['dim_destino'])}"
                nao_correspondidas = int(conn.execute(text(f"""
                    SELECT COUNT(*) FROM {sil_fqn} s
                    LEFT JOIN {destino_fqn} d
                      ON d.{quote_ident(snow['coluna_destino'])}::text = s.{quote_ident(cn)}::text
                    WHERE s.{quote_ident(cn)} IS NOT NULL
                      AND d.{quote_ident(snow['coluna_destino'])} IS NULL
                """)).scalar() or 0)
                nulas_origem = int(conn.execute(text(
                    f"SELECT COUNT(*) FROM {sil_fqn} WHERE {quote_ident(cn)} IS NULL"
                )).scalar() or 0)
                if nao_correspondidas and cfg_banco.get(
                    "tratamento_chaves_sem_correspondencia", "bloquear"
                ) == "bloquear":
                    raise ValueError(
                        f"{nao_correspondidas} chave(s) de {info.nome}.{cn} nao possuem dimensao correspondente; "
                        "revise relacionamentos ou declare explicitamente tratamento_chaves_sem_correspondencia: membro_desconhecido."
                    )
                fk_name = f"fk_{dim_nome}_{snow['sk_destino']}"[:60]
                idx_name = f"idx_{dim_nome}_{snow['sk_destino']}"[:60]
                conn.execute(text(
                    f"ALTER TABLE {dim_fqn} ADD CONSTRAINT {quote_ident(fk_name)} "
                    f"FOREIGN KEY ({quote_ident(snow['sk_destino'])}) "
                    f"REFERENCES {destino_fqn} ({quote_ident(f'sk_{snow['tabela_destino']}')})"
                ))
                conn.execute(text(
                    f"CREATE INDEX {quote_ident(idx_name)} ON {dim_fqn} ({quote_ident(snow['sk_destino'])})"))
                relacionamentos.append({
                    "fato": dim_nome, "coluna_fato": snow["sk_destino"],
                    "dim": snow["dim_destino"],
                    "coluna_dim": f"sk_{snow['tabela_destino']}",
                    "orfaos": 0, "coluna_origem": cn,
                    "chave_dimensao": snow["coluna_destino"],
                    "chaves_sem_correspondencia": nao_correspondidas,
                    "chaves_nulas": nulas_origem, "tipo_relacao": "dimensao_dimensao",
                    "constraint": fk_name,
                })

            # Dicionário de dados vivo no PostgreSQL
            desc_dim = str(regra.get("descricao", "")).strip().replace("'", "''")
            comentario_dim = f"{desc_dim} Origem Silver: {schema_sil}.{t_norm}. Inclui linha -1 (Nao informado)."
            conn.execute(text(f"COMMENT ON TABLE {dim_fqn} IS '{comentario_dim}'"))
            conn.execute(text(
                f"COMMENT ON COLUMN {dim_fqn}.{quote_ident(sk_col)} IS 'Chave substituta (Surrogate Key) — PK da dimensão para relacionamento 1:N no Power BI.'"
            ))
            for c, cn_saida in zip(cols_gold, cols_saida):
                desc_c = str(metadados_col.get(normalizar_nome(c["column_name"]), {}).get("descricao", "")).strip()
                if c["column_name"] in snow_por_coluna:
                    desc_c = (f"Chave substituta para {snow_por_coluna[c['column_name']]['dim_destino']} "
                              f"(origem: {c['column_name']}). {desc_c}").strip()
                if str(metadados_col.get(normalizar_nome(c["column_name"]), {})
                       .get("uso_analitico", "")).lower() == "medida" \
                        and c["column_name"] not in snow_por_coluna:
                    desc_c = (desc_c + " ATENCAO: medida em dimensao; somar direto "
                              "repete por linha do fato. Nao resumir no Power BI.").strip()
                if not desc_c:
                    desc_c = "Chave natural de negocio vinda do sistema de origem." if c["column_name"] == pk_neg else f"Atributo descritivo da dimensao {dim_nome}."
                desc_c = desc_c.replace("'", "''")
                conn.execute(text(f"COMMENT ON COLUMN {dim_fqn}.{quote_ident(cn_saida)} IS '{desc_c}'"))

            linhas_dim = int(conn.execute(text(f"SELECT COUNT(*) FROM {dim_fqn}")).scalar() or 0)
            mapa_dim_pk[pk_neg] = {"dim_nome": dim_nome, "sk_col": sk_col, "pk_neg": pk_neg}
            # Dimensão só-chave (descritivos cortados por LGPD, ex.:
            # motoristas sem nome/CPF) e medida morando em dimensão
            # (preço/custo/estoque) são corretas pela declaração, mas no
            # Power BI viram armadilha silenciosa: a primeira não filtra
            # por descritivo nenhum, a segunda soma repetida por linha
            # do fato. Aviso explícito no modelo/HTML, nunca silêncio.
            descritivas = [c for c in cols_saida
                           if c != pk_neg and c not in
                           {s["sk_destino"] for s in snow_por_coluna.values()}]
            medidas_dim = [c for c in descritivas
                           if str(metadados_col.get(normalizar_nome(c), {})
                                  .get("uso_analitico", "")).lower() == "medida"]
            avisos_dim = []
            if not descritivas:
                avisos_dim.append(
                    f"{dim_nome} é dimensão só-chave: os descritivos foram "
                    "cortados pela classificação LGPD declarada, então no "
                    "Power BI ela só liga e conta membros — não filtra por "
                    "nome/categoria nenhum. Para filtrar, declare uma "
                    "coluna descritiva INTERNO na configuração.")
            for medida in medidas_dim:
                avisos_dim.append(
                    f"{dim_nome}[{medida}] é medida morando em dimensão: "
                    "somar direto no Power BI repete o valor por linha do "
                    "fato e infla o total. Marque a coluna como 'Não "
                    "resumir' e use medida DAX sobre o fato (ou média "
                    "ponderada declarada), nunca SUM da dimensão.")
            tabelas_criadas[dim_nome] = {
                **_metadados_tabela(regra, cols_saida),
                "tipo": "DIM",
                "linhas": linhas_dim,
                "pk": sk_col,
                "chave_negocio": [pk_neg],
                "colunas": [sk_col] + cols_saida,
                "tipos": {sk_col: "bigint", **{
                    saida: c["data_type"] for c, saida in zip(cols_gold, cols_saida)}},
                "medidas": _medidas_publicadas(regra, cols_saida),
                "origem": f"{schema_sil}.{t_norm}",
                "dimensao_so_chave": not descritivas,
                "medidas_dimensao": medidas_dim,
                "avisos": avisos_dim,
            }

        # 2. Datas dos FATOs (principal + papel) e dim_calendario com teto.
        # Data de papel: demais datas declaradas do fato (entrega
        # prevista, vencimento, alta...) ganham sk_tempo_<papel> com
        # relacao INATIVA nomeada para o calendario (role-playing) e
        # instrucao USERELATIONSHIP no HTML. Deriva dos metadados
        # declarados (semantica data_hora / uso temporal) ou da lista
        # explicita datas_papel da regra; nunca do nome da coluna.
        limites_cal = _limites_calendario(cfg_banco)
        fato_col_data: dict[str, str | None] = {}
        fato_datas_papel: dict[str, list[str]] = {}
        contagem_datas: dict[tuple[str, str], dict] = {}
        min_data, max_data = None, None
        datas_fora_intervalo: list[dict] = []
        for info in fatos_info:
            t_norm = normalizar_nome(info.nome)
            cols = _colunas_silver(conn, schema_sil, t_norm)
            regra = regras_tab.get(info.nome, {})
            metadados_col = metadados_colunas_normalizados(regra)
            cols_gold_nomes = {c["column_name"] for c in cols
                               if not _coluna_excluida_da_gold(c["column_name"], metadados_col)}
            tipo_por_coluna = {c["column_name"]: c["data_type"].lower() for c in cols}
            dcol = normalizar_nome(regra["coluna_data"]) if regra.get("coluna_data") else None
            fato_col_data[t_norm] = dcol
            declaradas_papel = regra.get("datas_papel")
            papel: list[str] = []
            if declaradas_papel is not None:
                if not isinstance(declaradas_papel, list):
                    raise ValueError(
                        f"{info.nome}.datas_papel: precisa ser uma lista de colunas.")
                for item in declaradas_papel:
                    cn = normalizar_nome(item)
                    if cn == dcol:
                        raise ValueError(
                            f"{info.nome}.datas_papel: {item!r} ja e a coluna_data "
                            "principal; data de papel e a OUTRA data do fato.")
                    if cn not in tipo_por_coluna:
                        raise ValueError(
                            f"{info.nome}.datas_papel: coluna {item!r} nao existe na Silver.")
                    if cn not in cols_gold_nomes:
                        relacionamentos_nao_publicados.append({
                            "fato": f"fato_{t_norm}", "coluna_fato": cn,
                            "dim": "dim_calendario", "coluna_dim": "sk_tempo",
                            "motivo": "data de papel declarada mas cortada da Gold "
                                      "pela classificacao LGPD; sem relacao com o "
                                      "calendario. Para ligar, reclassifique a coluna "
                                      "como INTERNO na configuracao."})
                        continue
                    if not any(t in tipo_por_coluna[cn]
                               for t in ("date", "timestamp")):
                        raise ValueError(
                            f"{info.nome}.datas_papel: {item!r} nao e data na Silver "
                            f"(tipo {tipo_por_coluna[cn]}); declare semantica "
                            "data_hora na coluna para a Silver converter, ou tire "
                            "da lista. Data de papel nao nasce de texto cru.")
                    if cn not in papel:
                        papel.append(cn)
            else:
                for c in cols:
                    cn = c["column_name"]
                    if cn == dcol:
                        continue
                    meta_c = metadados_col.get(normalizar_nome(cn), {})
                    temporal = (str(meta_c.get("semantica", "")).lower() == "data_hora"
                                or str(meta_c.get("uso_analitico", "")).lower() == "temporal")
                    if not temporal:
                        continue
                    if cn not in cols_gold_nomes:
                        relacionamentos_nao_publicados.append({
                            "fato": f"fato_{t_norm}", "coluna_fato": cn,
                            "dim": "dim_calendario", "coluna_dim": "sk_tempo",
                            "motivo": "data declarada temporal mas cortada da Gold "
                                      "pela classificacao LGPD; sem relacao com o "
                                      "calendario. Para ligar, reclassifique a coluna "
                                      "como INTERNO na configuracao."})
                        continue
                    if not any(t in tipo_por_coluna[cn]
                               for t in ("date", "timestamp")):
                        relacionamentos_nao_publicados.append({
                            "fato": f"fato_{t_norm}", "coluna_fato": cn,
                            "dim": "dim_calendario", "coluna_dim": "sk_tempo",
                            "motivo": f"coluna temporal declarada mas tipo "
                                      f"{tipo_por_coluna[cn]} na Silver (nao e data); "
                                      "sem relacao role-playing. Declare semantica "
                                      "data_hora para a Silver converter e ligue de novo."})
                        continue
                    papel.append(cn)
            fato_datas_papel[t_norm] = papel
            sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(t_norm)}"
            for cn in ([dcol] if dcol else []) + papel:
                if cn not in tipo_por_coluna:
                    continue
                mm = conn.execute(text(f"""
                    SELECT MIN({quote_ident(cn)}::date) FILTER (
                               WHERE (:teto IS NULL OR {quote_ident(cn)}::date <= :teto)
                                 AND (:piso IS NULL OR {quote_ident(cn)}::date >= :piso)) AS dmin,
                           MAX({quote_ident(cn)}::date) FILTER (
                               WHERE (:teto IS NULL OR {quote_ident(cn)}::date <= :teto)
                                 AND (:piso IS NULL OR {quote_ident(cn)}::date >= :piso)) AS dmax,
                           COUNT(*) FILTER (WHERE {quote_ident(cn)} IS NULL) AS nulas,
                           COUNT(*) FILTER (WHERE :teto IS NOT NULL
                                              AND {quote_ident(cn)}::date > :teto) AS fora_teto,
                           MIN({quote_ident(cn)}::date) FILTER (
                               WHERE :teto IS NOT NULL
                                 AND {quote_ident(cn)}::date > :teto) AS min_fora_teto,
                           MAX({quote_ident(cn)}::date) FILTER (
                               WHERE :teto IS NOT NULL
                                 AND {quote_ident(cn)}::date > :teto) AS max_fora_teto,
                           COUNT(*) FILTER (WHERE :piso IS NOT NULL
                                              AND {quote_ident(cn)}::date < :piso) AS fora_piso
                    FROM {sil_fqn}
                """), {"teto": limites_cal["teto"], "piso": limites_cal["piso"]}
                ).mappings().first()
                contagem_datas[(t_norm, cn)] = {
                    "nulas": int(mm["nulas"] or 0),
                    "fora_teto": int(mm["fora_teto"] or 0),
                    "fora_piso": int(mm["fora_piso"] or 0),
                }
                if mm["dmin"] and mm["dmax"]:
                    min_data = mm["dmin"] if (min_data is None or mm["dmin"] < min_data) else min_data
                    max_data = mm["dmax"] if (max_data is None or mm["dmax"] > max_data) else max_data
                if int(mm["fora_teto"] or 0) or int(mm["fora_piso"] or 0):
                    datas_fora_intervalo.append({
                        "fato": f"fato_{t_norm}", "coluna": cn,
                        "acima_do_teto": int(mm["fora_teto"] or 0),
                        "abaixo_do_piso": int(mm["fora_piso"] or 0),
                        "menor_acima_do_teto": (mm["min_fora_teto"].isoformat()
                                                if mm["min_fora_teto"] else None),
                        "maior_acima_do_teto": (mm["max_fora_teto"].isoformat()
                                                if mm["max_fora_teto"] else None),
                        "tratamento": "linhas caem no membro -1 do calendario "
                                      "(Data nao informada), contadas aqui; a data "
                                      "crua continua no fato. Se a data futura for "
                                      "legitima (meta/previsao), declare "
                                      "calendario.teto_data_futura maior ou sem_teto: true.",
                    })

        tem_calendario = any(fato_col_data.values()) or any(fato_datas_papel.values())
        if tem_calendario:
            cal_fqn = f"{quote_ident(schema_stg)}.{quote_ident('dim_calendario')}"
            if min_data and max_data:
                # Mesmas colunas de leitura do calendario da esteira de
                # arquivos (nome_mes, nome_dia_semana, semestre...), para o
                # guia do Power BI valer igual em qualquer esteira.
                sql_calendario = f"""
                CREATE TABLE {cal_fqn} AS
                SELECT
                    TO_CHAR(d, 'YYYYMMDD')::integer AS sk_tempo,
                    d::date AS data,
                    EXTRACT(YEAR FROM d)::integer AS ano,
                    ((EXTRACT(MONTH FROM d)::integer - 1) / 6 + 1) AS semestre,
                    EXTRACT(QUARTER FROM d)::integer AS trimestre,
                    EXTRACT(MONTH FROM d)::integer AS mes,
                    (ARRAY['janeiro','fevereiro','março','abril','maio','junho','julho',
                           'agosto','setembro','outubro','novembro','dezembro'])
                        [EXTRACT(MONTH FROM d)::integer] AS nome_mes,
                    TO_CHAR(d, 'YYYY-MM') AS ano_mes,
                    (EXTRACT(YEAR FROM d)::integer * 100 + EXTRACT(MONTH FROM d)::integer) AS ano_mes_numero,
                    EXTRACT(DAY FROM d)::integer AS dia,
                    EXTRACT(ISODOW FROM d)::integer AS dia_semana_num,
                    EXTRACT(ISODOW FROM d)::integer AS dia_semana_numero,
                    (ARRAY['segunda-feira','terça-feira','quarta-feira','quinta-feira',
                           'sexta-feira','sábado','domingo'])
                        [EXTRACT(ISODOW FROM d)::integer] AS nome_dia_semana,
                    (EXTRACT(ISODOW FROM d)::integer >= 6) AS fim_de_semana,
                    'Valida'::text AS status_data
                FROM GENERATE_SERIES(CAST(:dmin AS date), CAST(:dmax AS date), INTERVAL '1 day') AS d
                UNION ALL
                SELECT -1, NULL::date, 0, 0, 0, 0, 'Não informado', 'Nao informado', 0, 0, 0, 0,
                    'Não informado', FALSE, 'Data nao informada'
                """
                params_calendario = {"dmin": min_data, "dmax": max_data}
            else:
                sql_calendario = f"""
                CREATE TABLE {cal_fqn} AS
                SELECT -1::integer AS sk_tempo, NULL::date AS data, 0::integer AS ano,
                    0::integer AS semestre, 0::integer AS trimestre, 0::integer AS mes,
                    'Não informado'::text AS nome_mes, 'Nao informado'::text AS ano_mes,
                    0::integer AS ano_mes_numero, 0::integer AS dia,
                    0::integer AS dia_semana_num, 0::integer AS dia_semana_numero,
                    'Não informado'::text AS nome_dia_semana, FALSE AS fim_de_semana,
                    'Data nao informada'::text AS status_data
                """
                params_calendario = {}
                avisos_modelo.append(
                    "dim_calendario nasceu só com a linha -1: nenhuma data dos "
                    "fatos ficou dentro do teto/piso do calendário. Confira "
                    "calendario.teto_data_futura e as datas da origem.")
            conn.execute(text(sql_calendario), params_calendario)
            conn.execute(text(f"ALTER TABLE {cal_fqn} ADD PRIMARY KEY (sk_tempo)"))
            conn.execute(text(
                f"COMMENT ON TABLE {cal_fqn} IS 'Dimensão calendário contínua ({min_data} a {max_data}) + linha -1 (Data não informada, data NULL). Nao marcar como Tabela de Datas no Power BI enquanto a linha -1 existir: a validacao exige datas unicas, continuas e sem nulo. Filtre status_data = Valida nas analises temporais.'"
            ))
            linhas_cal = int(conn.execute(text(f"SELECT COUNT(*) FROM {cal_fqn}")).scalar() or 0)
            calendario_info = {
                "inicio": min_data.isoformat() if min_data else None,
                "fim": max_data.isoformat() if max_data else None,
                "teto_data_futura": (limites_cal["teto"].isoformat()
                                     if limites_cal["teto"] else None),
                "origem_teto": limites_cal["origem_teto"],
                "piso_data_passada": (limites_cal["piso"].isoformat()
                                      if limites_cal["piso"] else None),
                "datas_fora_do_intervalo": datas_fora_intervalo,
            }
            tabelas_criadas["dim_calendario"] = {
                "tipo": "DIM",
                "linhas": linhas_cal,
                "pk": "sk_tempo",
                "colunas": ["sk_tempo", "data", "ano", "semestre", "trimestre", "mes", "nome_mes",
                            "ano_mes", "ano_mes_numero", "dia", "dia_semana_num",
                            "dia_semana_numero", "nome_dia_semana", "fim_de_semana", "status_data"],
                "origem": "gerada_automaticamente",
                "descricao": "Calendario continuo gerado para analise temporal; a data -1 representa data nao informada.",
                "regra_negocio": "Uma linha por dia entre as datas observadas nos fatos, "
                                 "respeitando o teto de data futura do calendario.",
                "metadados_colunas": {},
                "avisos": [],
                "tipos": {"sk_tempo": "integer", "data": "date", "ano": "integer",
                          "semestre": "integer", "trimestre": "integer",
                          "mes": "integer", "nome_mes": "text",
                          "ano_mes": "text", "ano_mes_numero": "integer",
                          "dia": "integer", "dia_semana_num": "integer",
                          "dia_semana_numero": "integer",
                          "nome_dia_semana": "text", "fim_de_semana": "boolean",
                          "status_data": "text"},
                "medidas": {},
            }

        # 3. Criar Tabelas Fato (FATO_*) com JOIN nas dimensões -> SKs
        # (COALESCE(..., -1)) + FOREIGN KEYs reais.
        #
        # Fato filho (itens/pagamentos via pedidos, procedimentos via
        # atendimentos, notas via matriculas) HERDA as dimensoes
        # conformadas ativas do fato pai pela relacao fato->fato
        # declarada: sem isso o filho nao tinha tempo nem cliente e
        # analisar item por mes/cliente exigia julgamento manual no
        # Power BI. A chave do pai continua degenerada no filho (nunca
        # ligar fato em fato no Power BI). Heranca impossivel (chave do
        # pai duplicada multiplicaria o filho, heranca desligada na
        # declaracao) fica registrada com motivo e instrucao manual.
        pais_por_fato: dict[str, list[dict]] = {}
        for info in fatos_info:
            t_norm = normalizar_nome(info.nome)
            pais_por_fato[t_norm] = [
                r for r in _rels(t_norm, nomes_fato)
                if r["tabela_destino"] != t_norm]
            for r in _rels(t_norm, nomes_fato):
                if r["tabela_destino"] == t_norm:
                    relacionamentos_nao_publicados.append({
                        "fato": f"fato_{t_norm}",
                        "coluna_fato": r["coluna_origem"],
                        "dim": f"fato_{t_norm}",
                        "coluna_dim": r["coluna_destino"],
                        "motivo": "auto-relacionamento fato->fato: chave "
                                  "degenerada no proprio fato; nao ligar fato "
                                  "em fato no Power BI. Para hierarquia do "
                                  "proprio fato, declare dimensao separada."})
        fatos_ordenados: list = []
        pendentes_f = list(fatos_info)
        while pendentes_f:
            prontos = [i for i in pendentes_f
                       if all(r["tabela_destino"] in
                              {normalizar_nome(x.nome) for x in fatos_ordenados}
                              for r in pais_por_fato[normalizar_nome(i.nome)])]
            if not prontos:
                raise ValueError(
                    "Relacionamentos fato->fato formam ciclo: "
                    + ", ".join(i.nome for i in pendentes_f)
                    + ". Revise os relacionamentos declarados.")
            fatos_ordenados.extend(prontos)
            pendentes_f = [i for i in pendentes_f if i not in prontos]
        # Dimensoes ativas de cada fato ja construido, para o filho herdar:
        # {dim, coluna_origem (chave natural no fato pai) ou coluna_data}
        dims_ativas_por_fato: dict[str, list[dict]] = {}

        for info in fatos_ordenados:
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
            tipo_por_coluna = {c["column_name"]: c["data_type"].lower() for c in cols}

            # Coluna duplicada "<x>_texto" com os MESMOS valores de <x>
            # (valor_total_texto = valor_total): publicar as duas faz o
            # Power BI somar o mesmo dinheiro duas vezes. Prova por
            # igualdade linha a linha, nao pelo nome: divergiu, fica e
            # o registro avisa; relatorio declarado usando a coluna,
            # fica e o registro avisa.
            nomes_gold = {c["column_name"] for c in cols_gold}
            numericos = {"integer", "bigint", "smallint", "numeric",
                         "double precision", "real", "money"}
            for c in list(cols_gold):
                cn = c["column_name"]
                if not cn.endswith("_texto"):
                    continue
                base = cn[:-len("_texto")]
                if base not in nomes_gold:
                    continue
                if tipo_por_coluna.get(cn) not in numericos \
                        or tipo_por_coluna.get(base) not in numericos:
                    colunas_nao_publicadas.append({
                        "tabela": fato_nome, "coluna": cn, "publicada": True,
                        "motivo": f"parece duplicata de {base}, mas o tipo na "
                                  f"Silver ({tipo_por_coluna.get(cn)}) nao permite "
                                  "provar igualdade numerica; mantida e registrada "
                                  "para revisao manual antes de somar as duas."})
                    continue
                divergencias = int(conn.execute(text(f"""
                    SELECT COUNT(*) FROM {sil_fqn}
                    WHERE {quote_ident(cn)}::numeric IS DISTINCT FROM
                          {quote_ident(base)}::numeric
                """)).scalar() or 0)
                com_valor = int(conn.execute(text(
                    f"SELECT COUNT(*) FROM {sil_fqn} "
                    f"WHERE {quote_ident(cn)} IS NOT NULL")).scalar() or 0)
                usada_em_relatorio = any(
                    cn in str(definicao)
                    for definicao in (cfg_banco.get("relatorios") or {}).values())
                if divergencias == 0 and com_valor and not usada_em_relatorio:
                    cols_gold = [x for x in cols_gold if x["column_name"] != cn]
                    nomes_gold.discard(cn)
                    colunas_nao_publicadas.append({
                        "tabela": fato_nome, "coluna": cn, "publicada": False,
                        "motivo": f"duplicata provada de {base} (mesmos valores em "
                                  f"{com_valor} linhas, 0 divergencias): fora da Gold "
                                  "para o Power BI nao somar o mesmo valor duas "
                                  f"vezes. Use {base}."})
                else:
                    motivo = (f"parece duplicata de {base}, mas diverge em "
                              f"{divergencias} linha(s); mantida e registrada — "
                              "nao some as duas sem decidir qual vale."
                              if divergencias else
                              f"duplicata de {base}, mantida porque relatorio "
                              "declarado a referencia; nao some as duas.")
                    colunas_nao_publicadas.append({
                        "tabela": fato_nome, "coluna": cn, "publicada": True,
                        "motivo": motivo})

            select_parts = ["ROW_NUMBER() OVER ()::bigint AS sk_id"]
            chave_cfg = regra.get("chave") or info.pks
            chaves_negocio = [chave_cfg] if isinstance(chave_cfg, str) else list(chave_cfg or [])
            chaves_negocio = [normalizar_nome(x) for x in chaves_negocio]
            joins: list[str] = []
            # Cada item: relacao completa p/ FK + registro no modelo/HTML
            rels_fato: list[dict] = []
            nomes_usados = {"sk_id"} | {c["column_name"] for c in cols_gold}

            def _nome_livre(base_nome: str) -> str:
                nome, sufixo = base_nome, 2
                while nome in nomes_usados:
                    nome = f"{base_nome}_{sufixo}"
                    sufixo += 1
                nomes_usados.add(nome)
                return nome

            # Ligacao fato->dimensao so por relacionamento declarado ou FK
            # real da origem. Coluna com nome igual a chave de uma dimensao,
            # sem relacao declarada, fica como chave degenerada no fato e
            # entra em relacionamentos_nao_publicados para revisao humana.
            fato_rels = [r for r in _rels(t_norm, nomes_dim)
                         if f"dim_{r['tabela_destino']}" in tabelas_criadas
                         and r["coluna_origem"] in nomes_gold
                         and r["coluna_destino"] in tabelas_criadas[
                             f"dim_{r['tabela_destino']}"]["colunas"]]
            contagem_destino_f: dict[str, int] = {}
            for r in fato_rels:
                contagem_destino_f[r["tabela_destino"]] = contagem_destino_f.get(r["tabela_destino"], 0) + 1
            rel_por_coluna: dict[str, dict] = {}
            for r in fato_rels:
                destino = r["tabela_destino"]
                sk_destino = (f"sk_{destino}" if contagem_destino_f[destino] == 1
                              else f"sk_{destino}_{r['coluna_origem']}")
                rel_por_coluna[r["coluna_origem"]] = {
                    **r, "sk_destino": sk_destino, "dim_destino": f"dim_{destino}"}
            # sk_* gerado nao pode colidir com coluna crua do fato
            for rel_f in rel_por_coluna.values():
                if rel_f["sk_destino"] in nomes_gold:
                    rel_f["sk_destino"] = _nome_livre(rel_f["sk_destino"] + "_dim")
                else:
                    nomes_usados.add(rel_f["sk_destino"])

            dims_ativas: list[dict] = []
            if tem_calendario and dcol:
                cont = contagem_datas.get((t_norm, dcol), {})
                sk_tempo_nome = _nome_livre("sk_tempo")
                select_parts.append(
                    f"{_expr_sk_tempo(f'f.{quote_ident(dcol)}', min_data, max_data)} "
                    f"AS {quote_ident(sk_tempo_nome)}")
                rels_fato.append({
                    "coluna_fato": sk_tempo_nome, "dim": "dim_calendario",
                    "coluna_dim": "sk_tempo", "coluna_origem": dcol,
                    "chave_dimensao": None, "ativa": True,
                    "tipo_relacao": "calendario",
                    "chaves_sem_correspondencia": cont.get("fora_teto", 0)
                    + cont.get("fora_piso", 0),
                    "chaves_nulas": cont.get("nulas", 0),
                })
                dims_ativas.append({"dim": "dim_calendario", "coluna_data": dcol,
                                    "caminho": [], "fato_dono": t_norm})

            for idx_c, c in enumerate(cols_gold):
                cn = c["column_name"]
                if cn in rel_por_coluna:
                    if cn in chaves_negocio:
                        select_parts.append(f"f.{quote_ident(cn)} AS {quote_ident(f'negocio_{cn}')}")
                    rel_f = rel_por_coluna[cn]
                    alias_d = f"d{idx_c}"
                    dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(rel_f['dim_destino'])}"
                    joins.append(
                        f"LEFT JOIN {dim_fqn} {alias_d} ON {alias_d}.{quote_ident(rel_f['coluna_destino'])}::text = f.{quote_ident(cn)}::text"
                    )
                    select_parts.append(
                        f"COALESCE({alias_d}.{quote_ident(f'sk_{rel_f['tabela_destino']}')}, -1)::bigint "
                        f"AS {quote_ident(rel_f['sk_destino'])}")
                    rels_fato.append({
                        "coluna_fato": rel_f["sk_destino"],
                        "dim": rel_f["dim_destino"],
                        "coluna_dim": f"sk_{rel_f['tabela_destino']}",
                        "coluna_origem": cn,
                        "chave_dimensao": rel_f["coluna_destino"],
                        "ativa": True, "tipo_relacao": "fato_dimensao",
                    })
                    dims_ativas.append({
                        "dim": rel_f["dim_destino"], "coluna_origem": cn,
                        "chave_dimensao": rel_f["coluna_destino"],
                        "sk_dim": f"sk_{rel_f['tabela_destino']}",
                        "caminho": []})
                else:
                    select_parts.append(f"f.{quote_ident(cn)}")

            # Datas de papel: relacao INATIVA nomeada com o calendario.
            # No Power BI so uma relacao com o calendario pode estar
            # ativa; as demais entram inativas e a medida usa
            # USERELATIONSHIP (instrucao no HTML). A data crua continua
            # no fato, documentada, para conferir.
            datas_papel_meta = []
            if tem_calendario:
                for cn in fato_datas_papel.get(t_norm, []):
                    if cn not in nomes_gold:
                        continue
                    papel = _nome_papel_data(cn)
                    sk_papel = _nome_livre(f"sk_tempo_{papel}")
                    cont = contagem_datas.get((t_norm, cn), {})
                    select_parts.append(
                        f"{_expr_sk_tempo(f'f.{quote_ident(cn)}', min_data, max_data)} "
                        f"AS {quote_ident(sk_papel)}")
                    rels_fato.append({
                        "coluna_fato": sk_papel, "dim": "dim_calendario",
                        "coluna_dim": "sk_tempo", "coluna_origem": cn,
                        "chave_dimensao": None, "ativa": False,
                        "tipo_relacao": "calendario_papel", "papel": papel,
                        "chaves_sem_correspondencia": cont.get("fora_teto", 0)
                        + cont.get("fora_piso", 0),
                        "chaves_nulas": cont.get("nulas", 0),
                        "instrucao": (
                            f"Crie a relacao {fato_nome}[{sk_papel}] -> "
                            "dim_calendario[sk_tempo] INATIVA (desmarque 'Tornar "
                            "esta relacao ativa') e use USERELATIONSHIP na medida: "
                            f"CALCULATE([Sua medida], USERELATIONSHIP("
                            f"{fato_nome}[{sk_papel}], dim_calendario[sk_tempo]))."),
                    })
                    datas_papel_meta.append({"coluna": cn, "sk": sk_papel,
                                             "papel": papel})

            # Heranca das dimensoes conformadas do fato pai.
            chaves_degeneradas = []
            herancas_fato = []
            # Caminho de joins ate onde mora a chave herdada: filho ->
            # pai -> avo... A chave natural da dimensao mora na tabela
            # do avo, nao necessariamente na Silver do pai; join so no
            # pai quebraria (ou ligaria coluna errada) no neto.
            _cache_caminho: dict[tuple, str] = {}

            def _alias_caminho(caminho: list) -> str:
                chave_c = tuple(caminho)
                if chave_c in _cache_caminho:
                    return _cache_caminho[chave_c]
                alias_anterior = "f"
                for hop_idx, (tab_hop, col_filho_hop, col_pai_hop) in enumerate(caminho):
                    prefixo_c = caminho[:hop_idx + 1]
                    if tuple(prefixo_c) in _cache_caminho:
                        alias_anterior = _cache_caminho[tuple(prefixo_c)]
                        continue
                    alias_hop = f"cam{len(_cache_caminho)}"
                    joins.append(
                        f"LEFT JOIN {quote_ident(schema_sil)}.{quote_ident(tab_hop)} "
                        f"{alias_hop} ON {alias_hop}.{quote_ident(col_pai_hop)}::text = "
                        f"{alias_anterior}.{quote_ident(col_filho_hop)}::text")
                    _cache_caminho[tuple(prefixo_c)] = alias_hop
                    alias_anterior = alias_hop
                return alias_anterior
            for idx_pai, rel_pai in enumerate(pais_por_fato[t_norm]):
                pai_norm = rel_pai["tabela_destino"]
                pai_nome = f"fato_{pai_norm}"
                coluna_filho = rel_pai["coluna_origem"]
                coluna_pai = rel_pai["coluna_destino"]
                if coluna_filho in nomes_gold:
                    chaves_degeneradas.append(coluna_filho)
                registro = {
                    "fato_filho": fato_nome, "fato_pai": pai_nome,
                    "coluna_filho": coluna_filho, "coluna_pai": coluna_pai,
                    "dimensoes_herdadas": [], "nao_herdadas": [],
                }
                if regra.get("herdar_dimensoes") is False:
                    registro["motivo"] = (
                        "heranca desligada na declaracao "
                        "(herdar_dimensoes: false na regra da tabela).")
                    registro["instrucao_manual"] = (
                        f"Para analisar {fato_nome} pelas dimensoes de "
                        f"{pai_nome}, declare os relacionamentos fato->dimensao "
                        "direto no filho ou ligue herdar_dimensoes; nao ligue "
                        "fato em fato no Power BI.")
                    herancas.append(registro)
                    herancas_fato.append(registro)
                    continue
                pai_sil_fqn = f"{quote_ident(schema_sil)}.{quote_ident(pai_norm)}"
                duplicadas_pai = int(conn.execute(text(f"""
                    SELECT COUNT(*) FROM (
                        SELECT 1 FROM {pai_sil_fqn}
                        WHERE {quote_ident(coluna_pai)} IS NOT NULL
                        GROUP BY {quote_ident(coluna_pai)} HAVING COUNT(*) > 1
                    ) d
                """)).scalar() or 0)
                if duplicadas_pai:
                    registro["motivo"] = (
                        f"chave do pai {pai_norm}.{coluna_pai} duplicada em "
                        f"{duplicadas_pai} valor(es) na Silver: herdar por JOIN "
                        "multiplicaria as linhas do filho e inflaria toda medida.")
                    registro["instrucao_manual"] = (
                        f"Declare a chave unica do pai ({pai_norm}) e trate os "
                        "duplicados na origem/quarentena; depois rode de novo. "
                        "Enquanto isso, analise o filho so pelas dimensoes "
                        "proprias e pela chave degenerada "
                        f"{coluna_filho} (DISTINCTCOUNT), sem ligar fato em fato.")
                    herancas.append(registro)
                    herancas_fato.append(registro)
                    continue
                # Chave duplicada em qualquer salto do caminho (avo etc.)
                # tambem multiplicaria o filho: heranca impossivel.
                saltos = {(pai_norm, coluna_pai)}
                for spec_pai in dims_ativas_por_fato.get(pai_norm, []):
                    for tab_hop, _cf, col_p_hop in spec_pai.get("caminho") or []:
                        saltos.add((tab_hop, col_p_hop))
                salto_duplicado = None
                for tab_salto, col_salto in sorted(saltos - {(pai_norm, coluna_pai)}):
                    dup_salto = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM (
                            SELECT 1 FROM {quote_ident(schema_sil)}.{quote_ident(tab_salto)}
                            WHERE {quote_ident(col_salto)} IS NOT NULL
                            GROUP BY {quote_ident(col_salto)} HAVING COUNT(*) > 1
                        ) d
                    """)).scalar() or 0)
                    if dup_salto:
                        salto_duplicado = (tab_salto, col_salto, dup_salto)
                        break
                if salto_duplicado:
                    registro["motivo"] = (
                        f"chave {salto_duplicado[0]}.{salto_duplicado[1]} duplicada "
                        f"em {salto_duplicado[2]} valor(es) no caminho de heranca: "
                        "herdar por JOIN multiplicaria as linhas do filho.")
                    registro["instrucao_manual"] = (
                        "Declare a chave unica da tabela do caminho e trate os "
                        "duplicados na origem/quarentena; depois rode de novo. "
                        "Enquanto isso, analise o filho pelas dimensoes proprias "
                        f"e pela chave degenerada {coluna_filho}.")
                    herancas.append(registro)
                    herancas_fato.append(registro)
                    continue
                alias_pai = f"pai{idx_pai}"
                joins.append(
                    f"LEFT JOIN {pai_sil_fqn} {alias_pai} "
                    f"ON {alias_pai}.{quote_ident(coluna_pai)}::text = "
                    f"f.{quote_ident(coluna_filho)}::text")
                sem_pai = int(conn.execute(text(f"""
                    SELECT COUNT(*) FROM {sil_fqn} f
                    LEFT JOIN {pai_sil_fqn} p
                      ON p.{quote_ident(coluna_pai)}::text =
                         f.{quote_ident(coluna_filho)}::text
                    WHERE f.{quote_ident(coluna_filho)} IS NOT NULL
                      AND p.{quote_ident(coluna_pai)} IS NULL
                """)).scalar() or 0)
                chave_nula = int(conn.execute(text(
                    f"SELECT COUNT(*) FROM {sil_fqn} "
                    f"WHERE {quote_ident(coluna_filho)} IS NULL")).scalar() or 0)
                registro["linhas_sem_pai"] = sem_pai
                registro["linhas_chave_nula"] = chave_nula
                specs_pai = dims_ativas_por_fato.get(pai_norm, [])
                if not specs_pai:
                    registro["motivo"] = (
                        f"{pai_nome} nao tem dimensao conformada ativa para "
                        "herdar (sem relacionamento fato->dimensao nem "
                        "coluna_data declarados no pai).")
                    registro["instrucao_manual"] = (
                        f"Declare dimensoes/coluna_data em {pai_norm} ou os "
                        f"relacionamentos direto em {t_norm}; a chave "
                        f"degenerada {coluna_filho} continua no filho para "
                        "DISTINCTCOUNT, sem ligar fato em fato.")
                for idx_spec, spec in enumerate(specs_pai):
                    dim_nome = spec["dim"]
                    if dim_nome == "dim_calendario":
                        ja_tem_tempo_ativo = any(
                            r["dim"] == "dim_calendario" and r.get("ativa", True)
                            for r in rels_fato)
                        if dcol or ja_tem_tempo_ativo:
                            # Filho ja tem tempo ativo (proprio ou herdado
                            # de outro pai): o tempo deste pai vira papel
                            # inativo nomeado, nao some nem duplica ativo.
                            sk_herdada = _nome_livre(f"sk_tempo_{pai_norm}")
                            ativa = False
                        else:
                            sk_herdada = _nome_livre("sk_tempo")
                            ativa = True
                        tipo_rel = "calendario_herdado"
                        caminho_spec = [(pai_norm, coluna_filho, coluna_pai)] \
                            + list(spec.get("caminho") or [])
                        alias_final = _alias_caminho(caminho_spec)
                        select_parts.append(
                            f"{_expr_sk_tempo(f'{alias_final}.{quote_ident(spec['coluna_data'])}', min_data, max_data)} "
                            f"AS {quote_ident(sk_herdada)}")
                        # Sem par de verdade no filho: sem pai, data do
                        # pai nula ou fora do intervalo do calendario.
                        joins_cont_t = []
                        alias_cont_t = "f"
                        for hop_idx, (tab_hop, col_f_hop, col_p_hop) in \
                                enumerate(caminho_spec):
                            alias_hop_t = f"pt{hop_idx}"
                            joins_cont_t.append(
                                f"LEFT JOIN {quote_ident(schema_sil)}.{quote_ident(tab_hop)} "
                                f"{alias_hop_t} ON {alias_hop_t}.{quote_ident(col_p_hop)}::text = "
                                f"{alias_cont_t}.{quote_ident(col_f_hop)}::text")
                            alias_cont_t = alias_hop_t
                        fora_intervalo = ""
                        if min_data and max_data:
                            fora_intervalo = (
                                f" OR {alias_cont_t}.{quote_ident(spec['coluna_data'])}::date "
                                f"< DATE '{min_data.isoformat()}'"
                                f" OR {alias_cont_t}.{quote_ident(spec['coluna_data'])}::date "
                                f"> DATE '{max_data.isoformat()}'")
                        sem_par_tempo = int(conn.execute(text(f"""
                            SELECT COUNT(*) FROM {sil_fqn} f
                            {' '.join(joins_cont_t)}
                            WHERE f.{quote_ident(coluna_filho)} IS NOT NULL
                              AND ({alias_cont_t}.{quote_ident(spec['coluna_data'])} IS NULL
                                   {fora_intervalo})
                        """)).scalar() or 0)
                        rels_fato.append({
                            "coluna_fato": sk_herdada, "dim": dim_nome,
                            "coluna_dim": "sk_tempo",
                            "coluna_origem": spec["coluna_data"],
                            "chave_dimensao": None, "ativa": ativa,
                            "tipo_relacao": tipo_rel, "fato_pai": pai_nome,
                            "chaves_sem_correspondencia": sem_par_tempo,
                            "chaves_nulas": chave_nula,
                            **({} if ativa else {"instrucao": (
                                f"Crie a relacao {fato_nome}[{sk_herdada}] -> "
                                "dim_calendario[sk_tempo] INATIVA (o tempo ativo "
                                f"do filho e a data propria) e use "
                                f"USERELATIONSHIP({fato_nome}[{sk_herdada}], "
                                "dim_calendario[sk_tempo]) na medida por data "
                                f"do pai ({pai_nome}).")}),
                        })
                        registro["dimensoes_herdadas"].append({
                            "dim": dim_nome, "coluna_filho": sk_herdada,
                            "ativa": ativa,
                            "origem": f"{pai_nome}.{spec['coluna_data']}"})
                        if ativa:
                            dims_ativas.append({**spec, "caminho": caminho_spec})
                        continue
                    # Dimensao ja ligada direto no filho pela MESMA chave
                    # natural: mesmo papel, nao duplicar (ex.: internacoes
                    # ja tem paciente; o pai atendimentos tambem).
                    ja_direta = any(
                        d.get("dim") == dim_nome
                        and d.get("coluna_origem") == spec.get("coluna_origem")
                        for d in dims_ativas)
                    if ja_direta:
                        registro["nao_herdadas"].append({
                            "dim": dim_nome,
                            "motivo": "ja ligada direto no filho pela mesma "
                                      f"chave ({spec.get('coluna_origem')}); "
                                      "herdar duplicaria a relacao."})
                        continue
                    base_sk = "sk_" + dim_nome.removeprefix("dim_")
                    if any(r["coluna_fato"] == base_sk for r in rels_fato):
                        base_sk = f"{base_sk}_{pai_norm}"
                    sk_herdada = _nome_livre(base_sk)
                    alias_h = f"h{idx_pai}_{idx_spec}"
                    dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dim_nome)}"
                    caminho_spec = [(pai_norm, coluna_filho, coluna_pai)] \
                        + list(spec.get("caminho") or [])
                    alias_final = _alias_caminho(caminho_spec)
                    joins.append(
                        f"LEFT JOIN {dim_fqn} {alias_h} "
                        f"ON {alias_h}.{quote_ident(spec['chave_dimensao'])}::text = "
                        f"{alias_final}.{quote_ident(spec['coluna_origem'])}::text")
                    select_parts.append(
                        f"COALESCE({alias_h}.{quote_ident(spec['sk_dim'])}, -1)::bigint "
                        f"AS {quote_ident(sk_herdada)}")
                    joins_contagem = []
                    alias_cont = "f"
                    for hop_idx, (tab_hop, col_f_hop, col_p_hop) in enumerate(caminho_spec):
                        alias_hop_c = f"pc{hop_idx}"
                        joins_contagem.append(
                            f"JOIN {quote_ident(schema_sil)}.{quote_ident(tab_hop)} "
                            f"{alias_hop_c} ON {alias_hop_c}.{quote_ident(col_p_hop)}::text = "
                            f"{alias_cont}.{quote_ident(col_f_hop)}::text")
                        alias_cont = alias_hop_c
                    sem_dim = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM {sil_fqn} f
                        {' '.join(joins_contagem)}
                        LEFT JOIN {dim_fqn} d
                          ON d.{quote_ident(spec['chave_dimensao'])}::text =
                             {alias_cont}.{quote_ident(spec['coluna_origem'])}::text
                        WHERE {alias_cont}.{quote_ident(spec['coluna_origem'])} IS NOT NULL
                          AND d.{quote_ident(spec['chave_dimensao'])} IS NULL
                    """)).scalar() or 0)
                    rels_fato.append({
                        "coluna_fato": sk_herdada, "dim": dim_nome,
                        "coluna_dim": spec["sk_dim"],
                        "coluna_origem": spec["coluna_origem"],
                        "chave_dimensao": spec["chave_dimensao"],
                        "ativa": True, "tipo_relacao": "herdada_fato_pai",
                        "fato_pai": pai_nome,
                        "chaves_sem_correspondencia": sem_pai + sem_dim,
                        "chaves_nulas": chave_nula,
                        "contagem_pronta": True,
                    })
                    registro["dimensoes_herdadas"].append({
                        "dim": dim_nome, "coluna_filho": sk_herdada,
                        "ativa": True,
                        "origem": f"{pai_nome}.{spec['coluna_origem']}"})
                    dims_ativas.append({**spec, "caminho": caminho_spec})
                herancas.append(registro)
                herancas_fato.append(registro)
            dims_ativas_por_fato[t_norm] = dims_ativas

            sql_fato = f"""
                CREATE TABLE {fato_fqn} AS
                SELECT {', '.join(select_parts)}
                FROM {sil_fqn} f
                {' '.join(joins)}
            """
            conn.execute(text(sql_fato))
            conn.execute(text(f"ALTER TABLE {fato_fqn} ADD PRIMARY KEY (sk_id)"))

            for rel in rels_fato:
                col_f, dim_n, col_d = rel["coluna_fato"], rel["dim"], rel["coluna_dim"]
                coluna_origem = rel.get("coluna_origem")
                chave_dimensao = rel.get("chave_dimensao")
                dim_fqn = f"{quote_ident(schema_stg)}.{quote_ident(dim_n)}"
                nao_correspondidas = int(rel.get("chaves_sem_correspondencia") or 0)
                nulas_origem = int(rel.get("chaves_nulas") or 0)
                if coluna_origem and chave_dimensao and not rel.get("contagem_pronta"):
                    nao_correspondidas = int(conn.execute(text(f"""
                        SELECT COUNT(*)
                        FROM {sil_fqn} s
                        LEFT JOIN {dim_fqn} d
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
                    "ativa": rel.get("ativa", True),
                    "constraint": fk_name,
                    "tipo_relacao": rel.get("tipo_relacao", "fato_dimensao"),
                    **({"fato_pai": rel["fato_pai"]} if rel.get("fato_pai") else {}),
                    **({"papel": rel["papel"]} if rel.get("papel") else {}),
                    **({"instrucao": rel["instrucao"]} if rel.get("instrucao") else {}),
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
            comentarios_sk = {}
            for rel in rels_fato:
                if rel["tipo_relacao"] in {"herdada_fato_pai", "calendario_herdado"}:
                    comentarios_sk[rel["coluna_fato"]] = (
                        f"Dimensao conformada herdada do fato pai "
                        f"{rel.get('fato_pai')} (origem: {rel.get('coluna_origem')}). "
                        + ("Relacao inativa no Power BI: use USERELATIONSHIP."
                           if not rel.get("ativa", True) else
                           "Relacao ativa no Power BI."))
                elif rel["tipo_relacao"] == "calendario_papel":
                    comentarios_sk[rel["coluna_fato"]] = (
                        f"Data de papel ({rel.get('coluna_origem')}): relacao "
                        "INATIVA com dim_calendario; use USERELATIONSHIP na medida.")
            for coluna_sk, comentario in comentarios_sk.items():
                if coluna_sk in cols_fato:
                    conn.execute(text(
                        f"COMMENT ON COLUMN {fato_fqn}.{quote_ident(coluna_sk)} "
                        f"IS '{comentario.replace(chr(39), chr(39) * 2)}'"))
            for cn_degenerada in chaves_degeneradas:
                if cn_degenerada in cols_fato:
                    conn.execute(text(
                        f"COMMENT ON COLUMN {fato_fqn}.{quote_ident(cn_degenerada)} IS "
                        "'Chave degenerada: identifica o registro do fato pai sem "
                        "ligar fato em fato no Power BI. Use DISTINCTCOUNT para "
                        "contar pais distintos; filtre pelas dimensoes herdadas.'"))
            for c in cols_gold:
                cn = c["column_name"]
                if cn in rel_por_coluna:
                    alvo = rel_por_coluna[cn]["sk_destino"]
                else:
                    alvo = cn
                if alvo not in cols_fato or alvo in comentarios_sk \
                        or alvo in chaves_degeneradas:
                    continue
                desc_c = str(metadados_col.get(normalizar_nome(cn), {}).get("descricao", "")).strip()
                if cn in rel_por_coluna:
                    desc_c = (f"Chave substituta para {rel_por_coluna[cn]['dim_destino']} "
                              f"(origem: {cn}). {desc_c}").strip()
                if not desc_c:
                    continue
                desc_c = desc_c.replace("'", "''")
                conn.execute(text(
                    f"COMMENT ON COLUMN {fato_fqn}.{quote_ident(alvo)} IS '{desc_c}'"
                ))

            _cols_f_dict = _colunas_silver(conn, schema_stg, fato_nome)
            cols_f_atu = [r["column_name"] for r in _cols_f_dict]
            linhas_f = int(conn.execute(text(f"SELECT COUNT(*) FROM {fato_fqn}")).scalar() or 0)
            tabelas_criadas[fato_nome] = {
                **_metadados_tabela(regra, cols_f_atu),
                "tipo": "FATO",
                "linhas": linhas_f,
                "pk": "sk_id",
                "colunas": cols_f_atu,
                "coluna_data": dcol,
                "tipos": {r["column_name"]: r["data_type"] for r in _cols_f_dict},
                "medidas": _medidas_publicadas(regra, cols_f_atu),
                "origem": f"{schema_sil}.{t_norm}",
                # Nome publicado da chave: negocio_* quando a coluna virou
                # sk_*; o unpack de metadados nao pode sobrescrever isto
                # (a auditoria procurava a chave com o nome da origem).
                "chave_negocio": [f"negocio_{normalizar_nome(x)}" if normalizar_nome(x) in rel_por_coluna else normalizar_nome(x)
                                   for x in chaves_negocio],
                "chaves_degeneradas": chaves_degeneradas,
                "datas_papel": datas_papel_meta,
                "herancas": herancas_fato,
                "avisos": [],
            }
            # Fato->fato declarado nao vira relacao no Power BI (ligar fato
            # em fato gera total ambiguo): a chave fica degenerada no fato
            # filho, as dimensoes conformadas do pai sao herdadas (acima)
            # e a relacao fica registrada com o que foi herdado ou o
            # motivo de nao herdar.
            for registro in herancas_fato:
                herdadas = ", ".join(
                    f"{h['dim']} via {h['coluna_filho']}"
                    + ("" if h["ativa"] else " (inativa)")
                    for h in registro["dimensoes_herdadas"])
                motivo = ("fato_fato: chave degenerada no fato filho; nao ligar "
                          "fato em fato no Power BI. ")
                motivo += (f"Dimensoes conformadas herdadas do pai: {herdadas}."
                           if herdadas else
                           "Nenhuma dimensao herdada: "
                           + registro.get("motivo", "motivo nao registrado."))
                relacionamentos_nao_publicados.append({
                    "fato": fato_nome, "coluna_fato": registro["coluna_filho"],
                    "dim": registro["fato_pai"],
                    "coluna_dim": registro["coluna_pai"],
                    "motivo": motivo,
                    **({"instrucao_manual": registro["instrucao_manual"]}
                       if registro.get("instrucao_manual") else {}),
                })
            # relação declarada cuja coluna foi cortada da Gold (LGPD)
            # não some em silêncio: fica registrada com o motivo
            for r in _rels(t_norm, nomes_dim):
                destino_cortado = (
                    f"dim_{r['tabela_destino']}" in tabelas_criadas
                    and r["coluna_destino"] not in tabelas_criadas[
                        f"dim_{r['tabela_destino']}"]["colunas"])
                if (r["coluna_origem"] not in {c["column_name"] for c in cols_gold}
                        and r["coluna_origem"] in {c["column_name"] for c in cols}) \
                        or destino_cortado:
                    relacionamentos_nao_publicados.append({
                        "fato": fato_nome, "coluna_fato": r["coluna_origem"],
                        "dim": f"dim_{r['tabela_destino']}",
                        "coluna_dim": r["coluna_destino"],
                        "motivo": "coluna de ligacao cortada da Gold por "
                                  "classificacao/LGPD; relacao nao publicada",
                    })
            for c in cols_gold:
                cn = c["column_name"]
                if cn not in rel_por_coluna and cn in mapa_dim_pk:
                    relacionamentos_nao_publicados.append({
                        "fato": fato_nome, "coluna_fato": cn,
                        "dim": mapa_dim_pk[cn]["dim_nome"], "coluna_dim": cn,
                        "motivo": "nome igual a chave de dimensao sem relacionamento declarado; nao ligado por coincidencia de nome",
                    })

    # Dimensao/fato publicado sem nenhuma relacao nao fica desconectado
    # em silencio (ex.: dim_segmentos do NPS, segmento como texto no
    # fato sem chave declarada): registro com motivo e o caminho manual.
    ligadas = {r["fato"] for r in relacionamentos} | \
        {r["dim"] for r in relacionamentos}
    for nome_tab, meta_tab in tabelas_criadas.items():
        if nome_tab in ligadas:
            continue
        if meta_tab.get("tipo") == "DIM":
            avisos_modelo.append(
                f"{nome_tab} está publicada mas desconectada: nenhuma "
                "relação declarada liga essa dimensão a fato ou a outra "
                "dimensão, então ela não filtra nada no Power BI. Para "
                "ligar, declare o relacionamento com a chave natural "
                "(relacionamentos: no banco) ou aceite a dimensão isolada "
                "de propósito.")
            relacionamentos_nao_publicados.append({
                "fato": nome_tab, "coluna_fato": meta_tab.get("pk") or "",
                "dim": "(nenhuma)", "coluna_dim": "",
                "motivo": "dimensão publicada sem relacionamento declarado; "
                          "desconectada no modelo. Declare a relação com a "
                          "chave natural ou remova a dimensão do escopo."})
        elif meta_tab.get("tipo") == "FATO":
            avisos_modelo.append(
                f"{nome_tab} está publicado sem nenhuma relação com "
                "dimensão/calendário: só medidas totais, sem filtro. "
                "Declare relacionamentos/coluna_data ou aceite assim.")
    hierarquias = montar_hierarquias(cfg_banco.get("hierarquias"), tabelas_criadas)
    seguranca = montar_seguranca(cfg_banco.get("seguranca"), tabelas_criadas)
    if not hierarquias:
        avisos_modelo.append(
            "Nenhuma hierarquia de navegação declarada neste projeto: quem "
            "montar o Power BI decide a navegação do zero. Para declarar, "
            "use hierarquias: no banco em config/bancos.yaml.")
    if not seguranca:
        avisos_modelo.append(
            "Nenhum papel de segurança (RLS/OLS) declarado neste projeto: "
            "quem tiver acesso ao relatório publicado vê todos os dados do "
            "modelo. Para declarar, use seguranca.papeis no banco em "
            "config/bancos.yaml.")
    return {
        "modelo_analitico": "estrela",
        "motivo_modelagem": motivo_modelagem,
        "schema_staging": schema_stg,
        "schema_gold": schema_gold,
        "tabelas": tabelas_criadas,
        "relacionamentos": _enriquecer_relacoes(relacionamentos),
        "relacionamentos_nao_publicados": relacionamentos_nao_publicados,
        "herancas": herancas,
        "colunas_nao_publicadas": colunas_nao_publicadas,
        "avisos_modelo": avisos_modelo,
        "calendario": calendario_info,
        "hierarquias": hierarquias,
        "seguranca": seguranca,
    }


def _nome_constraint(prefixo: str, tabela: str, colunas: list[str]) -> str:
    import hashlib

    base = f"{prefixo}_{tabela}_{'_'.join(colunas)}"
    if len(base) <= 63:
        return base
    return base[:54] + "_" + hashlib.sha1(base.encode()).hexdigest()[:8]


def _violacoes_unicidade(conn, schema: str, tabela: str,
                         colunas: list[str]) -> tuple[int, int]:
    """(linhas com nulo na chave, linhas duplicadas além da primeira)."""
    fqn = f"{quote_ident(schema)}.{quote_ident(tabela)}"
    cols_sql = ", ".join(quote_ident(c) for c in colunas)
    nulos = int(conn.execute(text(
        f"SELECT COUNT(*) FROM {fqn} WHERE "
        + " OR ".join(f"{quote_ident(c)} IS NULL" for c in colunas)
    )).scalar() or 0)
    duplicadas = int(conn.execute(text(
        f"SELECT COALESCE(SUM(n - 1), 0) FROM ("
        f"SELECT COUNT(*) AS n FROM {fqn} "
        f"WHERE " + " AND ".join(f"{quote_ident(c)} IS NOT NULL" for c in colunas)
        + f" GROUP BY {cols_sql} HAVING COUNT(*) > 1) d"
    )).scalar() or 0)
    return nulos, duplicadas


def _construir_gold_relacional(
    engine: Engine, infos: list[InfoTabela], schema_sil: str, schema_gold: str, schema_stg: str,
    motivo_modelagem: str, relacoes_configuradas: list[dict], regras_tab: dict,
    cfg_banco: dict | None = None,
) -> dict:
    """Gold relacional com PK/FK/UNIQUE/índice REAIS, sem inventar fato/dim.

    Antes era CREATE TABLE AS SELECT puro: conectar o Power BI não
    trazia relação nenhuma, FK composta achatava em relações de coluna
    única e relação cortada por LGPD sumia em silêncio. Agora:
    - PK/UNIQUE da origem são recriadas quando as colunas foram
      publicadas e os dados respeitam (senão ficam registradas com o
      motivo e a contagem, nunca somem nem derrubam a rodada);
    - FK (inclusive composta, role-playing e auto-relacionamento) vira
      constraint real quando o lado destino é único e não há órfã;
      órfã/destino não único ficam contados e nomeados no guia;
    - cardinalidade, direção de filtro, ativa/inativa e órfãs são
      calculados por relação a partir dos dados publicados.
    """
    tabelas: dict[str, dict] = {}
    relacionamentos: list[dict] = []
    nao_publicados: list[dict] = []
    constraints_nao_publicadas: list[dict] = []
    colunas_silver: dict[str, list[str]] = {}
    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {quote_ident(schema_stg)} CASCADE"))
        conn.execute(text(f"CREATE SCHEMA {quote_ident(schema_stg)}"))
        for info in infos:
            nome = normalizar_nome(info.nome)
            cols_todas = _colunas_silver(conn, schema_sil, nome)
            colunas_silver[nome] = [c["column_name"] for c in cols_todas]
            regra = regras_tab.get(info.nome, {})
            metadados_col = metadados_colunas_normalizados(regra)
            cols = [c for c in cols_todas
                    if not _coluna_excluida_da_gold(c["column_name"], metadados_col)]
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
            publicadas = [c["column_name"] for c in cols]
            tabelas[nome] = {
                "tipo": "TABELA", "linhas": count,
                "pk": [], "pk_origem": [normalizar_nome(pk) for pk in info.pks],
                "uniques": [],
                "chave_negocio": [c for c in (
                    [normalizar_nome(regra.get("chave"))]
                    if isinstance(regra.get("chave"), str)
                    else [normalizar_nome(x) for x in (regra.get("chave") or info.pks)]
                ) if c in publicadas],
                "colunas": publicadas,
                "tipos": {c["column_name"]: c["data_type"] for c in cols},
                "medidas": _medidas_publicadas(regra, publicadas),
                "origem": f"{schema_sil}.{nome}",
                **_metadados_tabela(regra, publicadas),
            }
            # _metadados_tabela traz chave_negocio sem filtrar publicação
            tabelas[nome]["chave_negocio"] = [
                c for c in tabelas[nome]["chave_negocio"] if c in publicadas]

        def registrar_constraint(tabela, tipo, colunas, motivo):
            item = {"tabela": tabela, "tipo": tipo, "colunas": list(colunas),
                    "motivo": motivo}
            constraints_nao_publicadas.append(item)
            tabelas[tabela].setdefault(
                "constraints_nao_publicadas", []).append(item)

        # PK e UNIQUE reais (quando publicadas e respeitadas pelos dados)
        for info in infos:
            nome = normalizar_nome(info.nome)
            if nome not in tabelas:
                continue
            publicadas = tabelas[nome]["colunas"]
            fqn = f"{quote_ident(schema_stg)}.{quote_ident(nome)}"
            pk = [normalizar_nome(c) for c in info.pks]
            if pk:
                if not all(c in publicadas for c in pk):
                    registrar_constraint(
                        nome, "PRIMARY KEY", pk,
                        "coluna da PK cortada da Gold por classificacao/LGPD")
                else:
                    nulos, duplicadas = _violacoes_unicidade(
                        conn, schema_stg, nome, pk)
                    if nulos or duplicadas:
                        registrar_constraint(
                            nome, "PRIMARY KEY", pk,
                            f"dados publicados violam a PK: {nulos} linha(s) "
                            f"com nulo e {duplicadas} duplicada(s)")
                    else:
                        conn.execute(text(
                            f"ALTER TABLE {fqn} ADD CONSTRAINT "
                            f"{quote_ident(_nome_constraint('pk', nome, pk))} "
                            f"PRIMARY KEY ({', '.join(quote_ident(c) for c in pk)})"))
                        tabelas[nome]["pk"] = pk
            for unique in info.uniques or []:
                ucols = [normalizar_nome(c) for c in unique]
                if not ucols or ucols == tabelas[nome]["pk"]:
                    continue
                if not all(c in publicadas for c in ucols):
                    registrar_constraint(
                        nome, "UNIQUE", ucols,
                        "coluna do UNIQUE cortada da Gold por classificacao/LGPD")
                    continue
                nulos, duplicadas = _violacoes_unicidade(
                    conn, schema_stg, nome, ucols)
                if duplicadas:
                    registrar_constraint(
                        nome, "UNIQUE", ucols,
                        f"dados publicados violam o UNIQUE: {duplicadas} "
                        "linha(s) duplicada(s)")
                    continue
                conn.execute(text(
                    f"ALTER TABLE {fqn} ADD CONSTRAINT "
                    f"{quote_ident(_nome_constraint('uq', nome, ucols))} "
                    f"UNIQUE ({', '.join(quote_ident(c) for c in ucols)})"))
                tabelas[nome]["uniques"].append(ucols)

        # Relações: FKs reais da origem (agrupadas pela constraint, sem
        # achatar composta) + relacionamentos declarados na config
        # (coluna única ou colunas_origem/colunas_destino para composta)
        relacoes_brutas: list[dict] = []
        for info in infos:
            origem = normalizar_nome(info.nome)
            grupos: dict[tuple, dict] = {}
            for fk in sorted(info.fks, key=lambda f: f.get("posicao", 0)):
                destino = normalizar_nome(fk.get("tabela_destino") or "")
                chave = (fk.get("constraint") or
                         f"{origem}->{destino}:{fk.get('coluna_origem')}")
                grupo = grupos.setdefault(chave, {
                    "origem": origem, "destino": destino,
                    "colunas_origem": [], "colunas_destino": [],
                    "constraint_origem": fk.get("constraint") or "",
                    "declarada": False})
                grupo["colunas_origem"].append(
                    normalizar_nome(fk.get("coluna_origem", "")))
                grupo["colunas_destino"].append(
                    normalizar_nome(fk.get("coluna_destino", "")))
            relacoes_brutas.extend(grupos.values())
        for rel in relacoes_configuradas or []:
            cols_o = rel.get("colunas_origem") or [rel.get("coluna_origem", "")]
            cols_d = rel.get("colunas_destino") or [rel.get("coluna_destino", "")]
            relacoes_brutas.append({
                "origem": normalizar_nome(rel.get("tabela_origem", "")),
                "destino": normalizar_nome(rel.get("tabela_destino", "")),
                "colunas_origem": [normalizar_nome(c) for c in cols_o],
                "colunas_destino": [normalizar_nome(c) for c in cols_d],
                "constraint_origem": str(rel.get("nome") or ""),
                "papel": str(rel.get("papel") or ""),
                "declarada": True})

        vistas: set[tuple] = set()
        for rel in relacoes_brutas:
            origem, destino = rel["origem"], rel["destino"]
            cols_o, cols_d = rel["colunas_origem"], rel["colunas_destino"]
            chave_vista = (origem, tuple(cols_o), destino, tuple(cols_d))
            if chave_vista in vistas:
                continue
            vistas.add(chave_vista)
            base = {"fato": origem, "coluna_fato": cols_o[0] if cols_o else "",
                    "colunas_fato": cols_o, "dim": destino,
                    "coluna_dim": cols_d[0] if cols_d else "",
                    "colunas_dim": cols_d,
                    "papel": rel.get("papel") or "_".join(cols_o),
                    "constraint_origem": rel.get("constraint_origem") or "",
                    "tipo_relacao": "relacional"}
            if origem not in tabelas or destino not in tabelas:
                if rel["declarada"]:
                    raise ValueError(
                        "Relacionamento configurado fora das tabelas "
                        f"selecionadas: {origem} -> {destino}.")
                nao_publicados.append({**base, "motivo":
                    "tabela destino fora do escopo selecionado; "
                    "relacao nao publicada"})
                continue
            cortadas = ([c for c in cols_o
                         if c not in tabelas[origem]["colunas"]]
                        + [c for c in cols_d
                           if c not in tabelas[destino]["colunas"]])
            if cortadas or len(cols_o) != len(cols_d) or not cols_o:
                inexistentes = (
                    [c for c in cols_o if c not in colunas_silver.get(origem, [])]
                    + [c for c in cols_d
                       if c not in colunas_silver.get(destino, [])])
                if rel["declarada"] and (inexistentes
                                         or len(cols_o) != len(cols_d)
                                         or not cols_o):
                    raise ValueError(
                        "Relacionamento configurado invalido: "
                        f"{origem}.{cols_o} -> {destino}.{cols_d}.")
                nao_publicados.append({**base, "motivo":
                    "coluna de ligacao cortada da Gold por "
                    "classificacao/LGPD (" + ", ".join(cortadas)
                    + "); relacao nao publicada"})
                continue

            fqn_o = f"{quote_ident(schema_stg)}.{quote_ident(origem)}"
            fqn_d = f"{quote_ident(schema_stg)}.{quote_ident(destino)}"
            # órfãs e nulas contadas nos dados publicados
            juncao = " AND ".join(
                f"d.{quote_ident(cd)}::text = o.{quote_ident(co)}::text"
                for co, cd in zip(cols_o, cols_d))
            orfaos = int(conn.execute(text(
                f"SELECT COUNT(*) FROM {fqn_o} o WHERE "
                + " AND ".join(f"o.{quote_ident(c)} IS NOT NULL" for c in cols_o)
                + f" AND NOT EXISTS (SELECT 1 FROM {fqn_d} d WHERE {juncao})"
            )).scalar() or 0)
            nulas = int(conn.execute(text(
                f"SELECT COUNT(*) FROM {fqn_o} WHERE "
                + " OR ".join(f"{quote_ident(c)} IS NULL" for c in cols_o)
            )).scalar() or 0)

            def lado_unico(tabela, colunas):
                # cardinalidade é estrutural (PK/UNIQUE declarado):
                # valor distinto por coincidência na amostra de hoje
                # não faz a relação virar um-para-um no Power BI
                meta = tabelas[tabela]
                return colunas == meta["pk"] or colunas in meta["uniques"]

            destino_unico = lado_unico(destino, cols_d)
            origem_unico = lado_unico(origem, cols_o)
            if not destino_unico:
                # FK real ainda é viável se os dados provam unicidade:
                # cria-se o UNIQUE no destino e ele passa a ser o lado 1
                nulos_u, dup_u = _violacoes_unicidade(
                    conn, schema_stg, destino, cols_d)
                destino_unico = not nulos_u and not dup_u
            if destino_unico and origem_unico:
                cardinalidade = "um_para_um"
                direcao = "unica_destino_para_origem"
            elif destino_unico:
                cardinalidade = "muitos_para_um"
                direcao = "unica_destino_para_origem"
            elif origem_unico:
                cardinalidade = "um_para_muitos"
                direcao = "unica_origem_para_destino"
            else:
                cardinalidade = "muitos_para_muitos"
                direcao = "nenhuma_automatica"

            # FK real: destino único (cria UNIQUE se os dados provam e
            # ainda não há constraint) e nenhuma órfã
            constraint = _nome_constraint("fk", origem, cols_o)
            publicada = False
            motivo_constraint = ""
            if destino_unico and not orfaos:
                if cols_d != tabelas[destino]["pk"] \
                        and cols_d not in tabelas[destino]["uniques"]:
                    conn.execute(text(
                        f"ALTER TABLE {fqn_d} ADD CONSTRAINT "
                        f"{quote_ident(_nome_constraint('uq', destino, cols_d))} "
                        f"UNIQUE ({', '.join(quote_ident(c) for c in cols_d)})"))
                    tabelas[destino]["uniques"].append(cols_d)
                conn.execute(text(
                    f"ALTER TABLE {fqn_o} ADD CONSTRAINT {quote_ident(constraint)} "
                    f"FOREIGN KEY ({', '.join(quote_ident(c) for c in cols_o)}) "
                    f"REFERENCES {fqn_d} "
                    f"({', '.join(quote_ident(c) for c in cols_d)})"))
                publicada = True
            elif orfaos:
                motivo_constraint = (
                    f"{orfaos} linha(s) orfa(s) sem par em {destino}: "
                    "FK real nao criada ate corrigir a origem")
            else:
                motivo_constraint = (
                    f"lado destino {destino}({', '.join(cols_d)}) nao e "
                    "unico nos dados publicados: FK real exige chave "
                    "unica no destino")
            conn.execute(text(
                f"CREATE INDEX IF NOT EXISTS "
                f"{quote_ident(_nome_constraint('idx', origem, cols_o))} "
                f"ON {fqn_o} ({', '.join(quote_ident(c) for c in cols_o)})"))
            relacionamentos.append({
                **base, "orfaos": orfaos, "chaves_sem_correspondencia": orfaos,
                "chaves_nulas": nulas, "cardinalidade": cardinalidade,
                "direcao_filtro": direcao, "constraint": constraint,
                "constraint_publicada": publicada,
                "motivo_constraint": motivo_constraint,
                "auto_relacionamento": origem == destino,
            })
        # ativa/inativa: uma ativa por par; auto-relacionamento não é
        # relação direta no Power BI (exige tabela duplicada/ponte)
        pares_ativos: set[tuple[str, str]] = set()
        for rel in relacionamentos:
            par = (rel["fato"], rel["dim"])
            if rel["auto_relacionamento"]:
                rel["ativa"] = False
                rel["motivo_inativa"] = (
                    "auto-relacionamento: no Power BI exige tabela "
                    "duplicada ou ponte; a FK real fica no banco")
            elif par in pares_ativos:
                rel["ativa"] = False
                rel["motivo_inativa"] = (
                    "role-playing: ja existe relacao ativa entre as "
                    "tabelas; ative esta na medida com USERELATIONSHIP")
            else:
                rel["ativa"] = True
                rel["motivo_inativa"] = ""
                pares_ativos.add(par)
    # Hierarquia/RLS declarados nao somem no relacional: validam contra
    # o publicado (tipo TABELA vira DIM so para a validacao de
    # hierarquia, que no Power BI mora em tabela de dimensao) e vao
    # para o guia/artefato. Calendario com teto nao tem efeito aqui
    # (nao ha dim_calendario gerada): registrado, nao silencioso.
    cfg_banco = cfg_banco or {}
    tabelas_validacao = {
        nome: {**meta, "tipo": "DIM" if meta.get("tipo") == "TABELA" else meta.get("tipo")}
        for nome, meta in tabelas.items()
    }
    hierarquias = montar_hierarquias(cfg_banco.get("hierarquias"), tabelas_validacao)
    seguranca = montar_seguranca(cfg_banco.get("seguranca"), tabelas_validacao)
    avisos_modelo = []
    if cfg_banco.get("calendario"):
        avisos_modelo.append(
            "calendario: declarado, mas o modelo relacional não gera "
            "dim_calendario; o teto de data futura não teve efeito nesta "
            "execução. Para calendário com teto e datas de papel, use o "
            "modelo estrela.")
    if not hierarquias:
        avisos_modelo.append(
            "Nenhuma hierarquia de navegação declarada neste projeto.")
    if not seguranca:
        avisos_modelo.append(
            "Nenhum papel de segurança (RLS/OLS) declarado neste projeto: "
            "quem tiver acesso ao relatório publicado vê todos os dados.")
    return {
        "modelo_analitico": "relacional", "motivo_modelagem": motivo_modelagem,
        "schema_staging": schema_stg,
        "schema_gold": schema_gold, "tabelas": tabelas,
        "relacionamentos": relacionamentos,
        "relacionamentos_nao_publicados": nao_publicados,
        "constraints_nao_publicadas": constraints_nao_publicadas,
        "herancas": [], "colunas_nao_publicadas": [],
        "avisos_modelo": avisos_modelo, "calendario": {},
        "hierarquias": hierarquias, "seguranca": seguranca,
    }

def conferir_modelo_publicado(engine: Engine, gold_info: dict) -> list[str]:
    """Trava HTML = publicado = DAX = FKs reais, conferida no banco.

    Compara o schema staging de verdade (tabelas, colunas, PK, FK,
    UNIQUE, índice) com o gold_info que alimenta HTML/manifesto e
    valida o catálogo DAX contra as colunas publicadas. Divergência
    vira lista de problemas nomeados — quem chama barra a publicação
    em vez de entregar guia que mente sobre o modelo.
    """
    schema = gold_info["schema_staging"]
    tabelas = gold_info.get("tabelas") or {}
    problemas: list[str] = []
    with engine.connect() as conn:
        reais = {}
        for r in conn.execute(text("""
                SELECT table_name, column_name FROM information_schema.columns
                WHERE table_schema = :s ORDER BY table_name, ordinal_position
                """), {"s": schema}).mappings():
            reais.setdefault(r["table_name"], []).append(r["column_name"])
        for nome, meta in tabelas.items():
            if nome not in reais:
                problemas.append(f"tabela {nome} no gold_info nao existe no banco")
            elif reais[nome] != list(meta.get("colunas") or []):
                problemas.append(
                    f"colunas de {nome} divergem: banco {reais[nome]} "
                    f"!= gold_info {list(meta.get('colunas') or [])}")
        for nome in reais:
            if nome not in tabelas:
                problemas.append(f"tabela {nome} no banco fora do gold_info")
        constraints = {}
        for r in conn.execute(text("""
                SELECT c.conname AS nome, c.contype AS tipo,
                       rel.relname AS tabela, ref.relname AS destino,
                       (SELECT array_agg(a.attname ORDER BY k.ord)
                          FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, ord)
                          JOIN pg_attribute a ON a.attrelid = c.conrelid
                           AND a.attnum = k.attnum) AS colunas,
                       (SELECT array_agg(a.attname ORDER BY k.ord)
                          FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, ord)
                          JOIN pg_attribute a ON a.attrelid = c.confrelid
                           AND a.attnum = k.attnum) AS colunas_destino
                FROM pg_constraint c
                JOIN pg_class rel ON rel.oid = c.conrelid
                JOIN pg_namespace n ON n.oid = rel.relnamespace
                LEFT JOIN pg_class ref ON ref.oid = c.confrelid
                WHERE n.nspname = :s AND c.contype IN ('p', 'f', 'u')
                """), {"s": schema}).mappings():
            constraints[r["nome"]] = dict(r)
        indices = {r[0] for r in conn.execute(text("""
                SELECT indexname FROM pg_indexes WHERE schemaname = :s
                """), {"s": schema})}
    # PK/UNIQUE anunciadas existem de verdade
    for nome, meta in tabelas.items():
        pk = meta.get("pk")
        pk_cols = [pk] if isinstance(pk, str) else list(pk or [])
        if pk_cols and not any(
                c["tipo"] == "p" and c["tabela"] == nome
                and list(c["colunas"] or []) == pk_cols
                for c in constraints.values()):
            problemas.append(f"PK anunciada de {nome} {pk_cols} nao existe no banco")
        for unique in meta.get("uniques") or []:
            if not any(c["tipo"] in ("u", "p") and c["tabela"] == nome
                       and list(c["colunas"] or []) == list(unique)
                       for c in constraints.values()):
                problemas.append(
                    f"UNIQUE anunciado de {nome} {list(unique)} nao existe no banco")
    # toda relação anunciada como FK real existe; toda FK real está anunciada
    fks_reais = {nome: c for nome, c in constraints.items() if c["tipo"] == "f"}
    anunciadas = set()
    for rel in gold_info.get("relacionamentos") or []:
        if rel.get("constraint_publicada") is False:
            continue  # relacional sem FK real: motivo registrado no guia
        nome_fk = rel.get("constraint")
        if not nome_fk:
            problemas.append(
                f"relacao {rel.get('fato')}->{rel.get('dim')} sem nome de FK")
            continue
        anunciadas.add(nome_fk)
        real = fks_reais.get(nome_fk)
        if real is None:
            problemas.append(f"FK anunciada {nome_fk} nao existe no banco")
            continue
        cols_o = rel.get("colunas_fato") or [rel.get("coluna_fato")]
        cols_d = rel.get("colunas_dim") or [rel.get("coluna_dim")]
        if (real["tabela"] != rel.get("fato") or real["destino"] != rel.get("dim")
                or list(real["colunas"] or []) != list(cols_o)
                or list(real["colunas_destino"] or []) != list(cols_d)):
            problemas.append(f"FK {nome_fk} diverge do anunciado: {dict(real)}")
        idx = _nome_constraint("idx", rel["fato"], list(cols_o))
        if idx not in indices and idx[:60] not in indices and not any(
                c["tabela"] == rel["fato"]
                and list(c["colunas"] or [])[:len(cols_o)] == list(cols_o)
                for c in constraints.values() if c["tipo"] in ("p", "u")):
            problemas.append(f"indice da FK {nome_fk} ({idx}) nao existe no banco")
    for nome_fk in fks_reais:
        if nome_fk not in anunciadas:
            problemas.append(f"FK real {nome_fk} fora das relacoes anunciadas")
    # DAX só referencia o publicado (montar_catalogo_sql já trava;
    # aqui a trava roda de novo sobre o mesmo gold_info da publicação)
    from motor_lake.dicionario_dax import montar_catalogo_sql, validar_catalogo

    try:
        catalogo = montar_catalogo_sql("conferencia", gold_info)
        problemas.extend(validar_catalogo(
            catalogo, {t: list(m.get("colunas") or [])
                       for t, m in tabelas.items()}))
    except ValueError as erro:
        problemas.append(str(erro))
    return problemas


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
