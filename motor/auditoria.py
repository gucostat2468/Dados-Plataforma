from decimal import Decimal
from pathlib import Path

import pyarrow.dataset as ds
from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.conexao import quote_ident


def auditar_parquet_vs_gold(
    pasta_modelo_tmp: Path,
    gold_info: dict,
    reconciliacao: dict,
) -> dict:
    """Confere se os arquivos .parquet exportados têm exatamente a mesma contagem de linhas do schema Gold."""
    checagens = list(reconciliacao["checagens"])
    for nome_tab, meta in gold_info["tabelas"].items():
        pasta_tab = pasta_modelo_tmp / nome_tab
        if pasta_tab.is_dir():  # Compatibilidade com publicacoes antigas em uma pasta por tabela.
            conjunto = ds.dataset(pasta_tab, format="parquet")
        else:
            arquivos = list(pasta_modelo_tmp.glob(f"{nome_tab}__*.parquet"))
            unico = pasta_modelo_tmp / f"{nome_tab}.parquet"
            if unico.is_file():
                arquivos.append(unico)
            if not arquivos:
                raise FileNotFoundError(
                    f"Nenhum Parquet Gold encontrado para {nome_tab!r} em {pasta_modelo_tmp}."
                )
            conjunto = ds.dataset(arquivos, format="parquet")
        n_pq = conjunto.count_rows()
        n_gold = int(meta["linhas"])
        checagens.append({
            "regra": f"Parquet == Postgres Gold ({nome_tab})",
            "esperado": n_gold,
            "encontrado": n_pq,
            "diferenca": abs(n_gold - n_pq),
            "ok": n_pq == n_gold,
        })

    aprovado = bool(checagens) and all(c["ok"] for c in checagens)
    return {
        **reconciliacao,
        "status": ("OK_COM_ALERTAS" if reconciliacao.get("avisos") else "OK") if aprovado else "DIVERGENCIA",
        "aprovado": aprovado,
        "checagens": checagens,
    }


def auditar_sql_silver_vs_gold(
    engine: Engine,
    schema_silver: str,
    schema_gold_stg: str,
    gold_info: dict,
) -> dict:
    """Compara cada linha por chave declarada e seus atributos comuns antes da publicação."""
    checagens: list[dict] = []
    avisos: list[dict] = []
    geradas_sem_silver = 0
    divergencia_max = Decimal(0)
    total_orfaos = 0

    with engine.connect() as conn:
        for nome_tab, meta in gold_info["tabelas"].items():
            if meta.get("tipo") not in {"FATO", "DIM", "TABELA"} or not meta.get("origem"):
                continue
            if "." not in str(meta["origem"]):
                # dim_calendario e afins: gerada pela esteira, sem tabela
                # Silver correspondente para reconciliar
                geradas_sem_silver += 1
                continue
            origem_tab = meta["origem"].split(".", 1)[-1]
            sil_fqn = f"{quote_ident(schema_silver)}.{quote_ident(origem_tab)}"
            gol_fqn = f"{quote_ident(schema_gold_stg)}.{quote_ident(nome_tab)}"
            c_sil = int(conn.execute(text(f"SELECT COUNT(*) FROM {sil_fqn}")).scalar() or 0)
            c_gol = int(conn.execute(text(f"SELECT COUNT(*) FROM {gol_fqn}")).scalar() or 0)
            esperado_linhas = c_sil + (1 if meta.get("tipo") == "DIM" else 0)
            checagens.append({"regra": f"Contagem Silver/Gold: {origem_tab} == {nome_tab}",
                              "esperado": esperado_linhas, "encontrado": c_gol,
                              "diferenca": abs(esperado_linhas - c_gol), "ok": esperado_linhas == c_gol})

            def colunas(schema: str, tabela: str) -> set[str]:
                return set(conn.execute(text("""
                    SELECT column_name FROM information_schema.columns
                    WHERE table_schema=:schema AND table_name=:tabela
                """), {"schema": schema, "tabela": tabela}).scalars().all())

            sil_cols = colunas(schema_silver, origem_tab)
            gold_cols = colunas(schema_gold_stg, nome_tab)
            # A chave declarada nem sempre sobrevive na Gold com o nome
            # original: fato cuja chave tambem e PK de dimensao publica
            # negocio_<chave>, e chave classificada como dado pessoal
            # (ex.: matricula_id, token 'matricula' da LGPD) e excluida da
            # Gold de proposito. Assumir o nome original derrubava a
            # rodada com UndefinedColumn (treino_educacao.fato_matriculas).
            chaves = []
            for k in (meta.get("chave_negocio") or []):
                k = str(k)
                if k not in sil_cols and k.startswith("negocio_") and k[len("negocio_"):] in sil_cols:
                    k = k[len("negocio_"):]
                chaves.append(k)
            chave_silver = []
            chave_gold = []
            chaves_ausentes = []
            for k in chaves:
                k_gold = f"negocio_{k}" if f"negocio_{k}" in gold_cols else (k if k in gold_cols else None)
                if k in sil_cols and k_gold:
                    chave_silver.append(k)
                    chave_gold.append(k_gold)
                else:
                    chaves_ausentes.append(k)
            if not chaves:
                checagens.append({"regra": f"Reconciliação exata por chave: {origem_tab} == {nome_tab}",
                                  "esperado": "chave de negócio presente nos dois lados",
                                  "encontrado": "chave não declarada",
                                  "diferenca": "n/a", "ok": False})
            elif chaves_ausentes:
                # Chave nao publicada nao e fingida como reconciliada por
                # chave: fica registrada como aviso com motivo e a
                # reconciliacao cai para contagem (acima), unicidade da
                # chave na Silver, multiset dos atributos comuns e somas
                # complementares (abaixo).
                ausentes_gold = [k for k in chaves_ausentes if k in sil_cols]
                ausentes_silver = [k for k in chaves_ausentes if k not in sil_cols]
                motivos = []
                if ausentes_gold:
                    motivos.append(
                        f"chave(s) {', '.join(ausentes_gold)} nao publicada(s) na Gold "
                        "(excluida por LGPD/classificacao ou renomeada sem negocio_)"
                    )
                if ausentes_silver:
                    motivos.append(f"chave(s) {', '.join(ausentes_silver)} ausente(s) na Silver")
                avisos.append({
                    "tipo": "CHAVE_NAO_PUBLICADA_GOLD",
                    "tabela": nome_tab,
                    "chaves": chaves_ausentes,
                    "motivo": "; ".join(motivos),
                    "tratamento": ("Reconciliacao por contagem, unicidade na Silver, "
                                   "atributos comuns e somas; sem reconciliacao exata por chave"),
                })
                if all(k in sil_cols for k in chaves):
                    cols_key = ", ".join(quote_ident(k) for k in chaves)
                    nulos = int(conn.execute(text(
                        f"SELECT COUNT(*) FROM {sil_fqn} WHERE "
                        + " OR ".join(f"{quote_ident(k)} IS NULL" for k in chaves)
                    )).scalar() or 0)
                    duplicados = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM (SELECT 1 FROM {sil_fqn} GROUP BY {cols_key} HAVING COUNT(*) > 1) d
                    """)).scalar() or 0)
                    checagens.append({"regra": f"Unicidade de chave Silver: {nome_tab}",
                                      "esperado": 0, "encontrado": nulos + duplicados,
                                      "diferenca": nulos + duplicados, "ok": nulos == 0 and duplicados == 0})
                atributos_comuns = sorted(
                    (sil_cols & gold_cols) - {c for c in gold_cols if c.startswith("sk_")}
                )
                if atributos_comuns:
                    cols_attr = ", ".join(quote_ident(c) for c in atributos_comuns)
                    filtro_gold = ""
                    if meta.get("tipo") == "DIM" and isinstance(meta.get("pk"), str) \
                            and meta["pk"] in gold_cols:
                        filtro_gold = f" WHERE {quote_ident(meta['pk'])} <> -1"
                    diferencas = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM (
                            (SELECT {cols_attr}, COUNT(*) AS _n FROM {sil_fqn}
                             GROUP BY {cols_attr}
                             EXCEPT ALL
                             SELECT {cols_attr}, COUNT(*) AS _n FROM {gol_fqn}{filtro_gold}
                             GROUP BY {cols_attr})
                            UNION ALL
                            (SELECT {cols_attr}, COUNT(*) AS _n FROM {gol_fqn}{filtro_gold}
                             GROUP BY {cols_attr}
                             EXCEPT ALL
                             SELECT {cols_attr}, COUNT(*) AS _n FROM {sil_fqn}
                             GROUP BY {cols_attr})
                        ) d
                    """)).scalar() or 0)
                else:
                    diferencas = abs(esperado_linhas - c_gol)
                checagens.append({
                    "regra": f"Reconciliação por atributos comuns (chave não publicada): {origem_tab} == {nome_tab}",
                    "esperado": 0, "encontrado": diferencas,
                    "diferenca": diferencas, "ok": diferencas == 0})
            else:
                # '=' e não 'IS NOT DISTINCT FROM': o PostgreSQL só resolve
                # o segundo com nested loop (300 mil linhas = minutos de
                # varredura quadrática na auditoria). Chave nula já reprova
                # na checagem de nulos acima e, com '=', também conta como
                # ausente dos dois lados — nada passa em silêncio.
                predicado = " AND ".join(
                    f"s.{quote_ident(k_sil)} = g.{quote_ident(k_gold)}"
                    for k_sil, k_gold in zip(chave_silver, chave_gold)
                )
                lado_chaves = [("Silver", sil_fqn, chave_silver), ("Gold", gol_fqn, chave_gold)]
                for lado, fqn, keys_lado in lado_chaves:
                    if not keys_lado:
                        continue
                    cols_key = ", ".join(quote_ident(k) for k in keys_lado)
                    nulos = int(conn.execute(text(
                        f"SELECT COUNT(*) FROM {fqn} WHERE " + " OR ".join(f"{quote_ident(k)} IS NULL" for k in keys_lado)
                    )).scalar() or 0)
                    duplicados = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM (SELECT 1 FROM {fqn} GROUP BY {cols_key} HAVING COUNT(*) > 1) d
                    """)).scalar() or 0)
                    checagens.append({"regra": f"Unicidade de chave {lado}: {nome_tab}",
                                      "esperado": 0, "encontrado": nulos + duplicados,
                                      "diferenca": nulos + duplicados, "ok": nulos == 0 and duplicados == 0})

                if meta.get("tipo") == "DIM":
                    faltantes_gold = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM {sil_fqn} s LEFT JOIN {gol_fqn} g ON {predicado}
                        WHERE g.{quote_ident(chave_gold[0])} IS NULL
                    """)).scalar() or 0)
                else:
                    faltantes_gold = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM {sil_fqn} s WHERE NOT EXISTS (
                            SELECT 1 FROM {gol_fqn} g WHERE {predicado}
                        )
                    """)).scalar() or 0)
                exclusao_membro = (
                    f" AND g.{quote_ident(meta['pk'])} <> -1"
                    if meta.get("tipo") == "DIM" and isinstance(meta.get("pk"), str) else ""
                )
                if meta.get("tipo") == "DIM":
                    faltantes_silver = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM {gol_fqn} g LEFT JOIN {sil_fqn} s ON {predicado}
                        WHERE s.{quote_ident(chave_silver[0])} IS NULL{exclusao_membro}
                    """)).scalar() or 0)
                else:
                    faltantes_silver = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM {gol_fqn} g WHERE NOT EXISTS (
                            SELECT 1 FROM {sil_fqn} s WHERE {predicado}
                        )
                    """)).scalar() or 0)
                atributos = sorted((sil_cols & gold_cols) - set(chave_silver) - set(chave_gold)
                                   - {c for c in gold_cols if c.startswith("sk_")})
                diferencas = 0
                if atributos:
                    desigualdade = " OR ".join(
                        f"s.{quote_ident(c)} IS DISTINCT FROM g.{quote_ident(c)}" for c in atributos
                    )
                    diferencas = int(conn.execute(text(f"""
                        SELECT COUNT(*) FROM {sil_fqn} s JOIN {gol_fqn} g ON {predicado}
                        WHERE {desigualdade}
                    """)).scalar() or 0)
                for regra, quantidade in (("Chaves ausentes no Gold", faltantes_gold),
                                           ("Chaves extras no Gold", faltantes_silver),
                                           ("Linhas com atributos divergentes", diferencas)):
                    checagens.append({"regra": f"{regra}: {origem_tab} == {nome_tab}",
                                      "esperado": 0, "encontrado": quantidade,
                                      "diferenca": quantidade, "ok": quantidade == 0})

            # Totais são controles complementares; Decimal evita perda antes da tolerância.
            cols_num = conn.execute(text("""
                SELECT c1.column_name FROM information_schema.columns c1
                JOIN information_schema.columns c2 ON c1.column_name=c2.column_name
                WHERE c1.table_schema=:s1 AND c1.table_name=:t1
                  AND c2.table_schema=:s2 AND c2.table_name=:t2
                  AND c1.data_type IN ('numeric','double precision','real','integer','bigint','smallint','money')
                  AND c1.column_name NOT LIKE 'sk_%'
            """), {"s1": schema_silver, "t1": origem_tab,
                  "s2": schema_gold_stg, "t2": nome_tab}).scalars().all()
            for col in ([] if meta.get("tipo") == "DIM" else cols_num):
                valor_s = conn.execute(text(f"SELECT COALESCE(SUM({quote_ident(col)}::numeric),0) FROM {sil_fqn}")).scalar() or 0
                valor_g = conn.execute(text(f"SELECT COALESCE(SUM({quote_ident(col)}::numeric),0) FROM {gol_fqn}")).scalar() or 0
                delta = abs(Decimal(str(valor_s)) - Decimal(str(valor_g)))
                divergencia_max = max(divergencia_max, delta)
                checagens.append({"regra": f"Soma complementar({col}): Silver == {nome_tab}",
                                  "esperado": float(valor_s), "encontrado": float(valor_g),
                                  "diferenca": float(delta), "ok": delta <= Decimal("0.01")})

        for rel in gold_info["relacionamentos"]:
            f_fqn = f"{quote_ident(schema_gold_stg)}.{quote_ident(rel['fato'])}"
            d_fqn = f"{quote_ident(schema_gold_stg)}.{quote_ident(rel['dim'])}"
            orfaos = int(conn.execute(text(f"""
                SELECT COUNT(*) FROM {f_fqn} f LEFT JOIN {d_fqn} d
                  ON f.{quote_ident(rel['coluna_fato'])}=d.{quote_ident(rel['coluna_dim'])}
                WHERE f.{quote_ident(rel['coluna_fato'])} IS NOT NULL
                  AND d.{quote_ident(rel['coluna_dim'])} IS NULL
            """)).scalar() or 0)
            total_orfaos += orfaos
            checagens.append({"regra": f"Integridade {rel['fato']}.{rel['coluna_fato']} -> {rel['dim']}",
                              "esperado": 0, "encontrado": orfaos,
                              "diferenca": orfaos, "ok": orfaos == 0})
            if rel.get("chaves_sem_correspondencia"):
                avisos.append({"tipo": "CHAVE_SEM_DIMENSAO", "relacionamento": rel.get("coluna_origem"),
                               "quantidade": int(rel["chaves_sem_correspondencia"]),
                               "tratamento": "Mapeada para membro desconhecido por configuração explícita"})
            if rel.get("chaves_nulas"):
                avisos.append({"tipo": "CHAVE_NULA", "relacionamento": rel.get("coluna_origem"),
                               "quantidade": int(rel["chaves_nulas"]), "tratamento": "Mapeada para membro desconhecido"})

    # sem nenhuma checagem e sem tabela gerada ignorada não é aprovação:
    # é ausência de auditoria. Só calendário gerado = nada a reconciliar.
    aprovado = (all(item["ok"] for item in checagens)
                and bool(checagens or geradas_sem_silver))
    return {"status": ("OK_COM_ALERTAS" if avisos else "OK") if aprovado else "DIVERGENCIA",
            "aprovado": aprovado, "divergencia_max": float(divergencia_max),
            "total_orfaos": total_orfaos, "checagens": checagens, "avisos": avisos}
