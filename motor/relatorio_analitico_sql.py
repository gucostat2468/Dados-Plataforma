"""Adaptador SQL para reutilizar o relatorio completo da esteira de planilhas.

As estatisticas narrativas usam uma amostra limitada e reproduzivel; contagens
operacionais e reconciliacoes continuam sendo calculadas sobre o volume completo.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela
from motor.conexao import quote_ident
from motor.contrato_semantico_sql import metadados_colunas_normalizados
from motor.silver_sql import normalizar_nome
from motor_lake.relatorio_completo import escrever_relatorio_completo


def _amostra(engine: Engine, schema: str, tabela: str, total: int, limite: int, seed: int) -> pd.DataFrame:
    fqn = f"{quote_ident(schema)}.{quote_ident(tabela)}"
    if total <= limite:
        return pd.read_sql_query(text(f"SELECT * FROM {fqn}"), engine)
    percentual = min(100.0, max(0.1, (limite / max(total, 1)) * 150))
    consulta = text(
        f"SELECT * FROM {fqn} TABLESAMPLE SYSTEM ({percentual:.6f}) REPEATABLE ({int(seed)}) LIMIT {int(limite)}"
    )
    return pd.read_sql_query(consulta, engine)


def construir_relatorios_negocio(
    engine: Engine, cfg_banco: dict, gold_info: dict, limite_linhas: int = 10_000,
) -> tuple[dict, dict]:
    """Agrega indicadores configurados no banco; mueve al cliente solo el resultado resumido."""
    configurados = cfg_banco.get("relatorios") or {}
    saidas, definicoes = {}, {}
    if limite_linhas < 1:
        raise ValueError("max_linhas_relatorio precisa ser maior que zero.")
    tabelas = gold_info["tabelas"]
    relacionamentos = gold_info["relacionamentos"]
    funcoes = {"soma": "SUM", "media": "AVG", "contagem": "COUNT", "minimo": "MIN", "maximo": "MAX"}

    for nome_relatorio, regra in configurados.items():
        fato = regra.get("fato")
        tabela_relacional = regra.get("tabela")
        base = tabela_relacional if tabela_relacional else fato
        tipo_base = tabelas.get(base, {}).get("tipo")
        if tipo_base not in {"FATO", "TABELA"}:
            raise ValueError(f"Relatorio {nome_relatorio}: fato/tabela Gold inexistente: {base!r}.")
        if tipo_base == "TABELA" and not tabela_relacional:
            raise ValueError(f"Relatorio {nome_relatorio}: no modelo relacional use o campo 'tabela'.")
        colunas_fato = set(tabelas[base].get("colunas") or [])
        aliases_dim, joins = {}, []
        grupos_sql, grupos_df = [], []
        for item in regra.get("agrupar_por") or []:
            item = str(item)
            if "." in item:
                nome_dim, coluna = item.rsplit(".", 1)
                if tipo_base == "TABELA":
                    origem_base = tabelas[base].get("origem", "").split(".", 1)[-1]
                    if normalizar_nome(nome_dim) != normalizar_nome(origem_base):
                        raise ValueError(
                            f"Relatorio {nome_relatorio}: tabelas relacionais so agrupam por colunas da propria tabela."
                        )
                    nome_dim = ""
                if not nome_dim:
                    if coluna not in colunas_fato:
                        raise ValueError(f"Relatorio {nome_relatorio}: coluna relacional invalida: {coluna}.")
                    grupos_sql.append(f"f.{quote_ident(coluna)}")
                    grupos_df.append(coluna)
                    continue
                meta_dim = tabelas.get(nome_dim)
                if not meta_dim or meta_dim.get("tipo") != "DIM" or coluna not in set(meta_dim.get("colunas") or []):
                    raise ValueError(f"Relatorio {nome_relatorio}: dimensao/coluna invalida: {item}.")
                # Relacao ativa primeiro: data de papel/herdada inativa
                # com a mesma dimensao nao pode roubar o agrupamento.
                rel = next((x for x in relacionamentos
                            if x["fato"] == fato and x["dim"] == nome_dim
                            and x.get("ativa", True)), None) or next(
                    (x for x in relacionamentos
                     if x["fato"] == fato and x["dim"] == nome_dim), None)
                if not rel:
                    raise ValueError(f"Relatorio {nome_relatorio}: {fato} nao possui ligacao com {nome_dim}.")
                if nome_dim not in aliases_dim:
                    alias = f"d{len(aliases_dim)}"
                    aliases_dim[nome_dim] = alias
                    joins.append(
                        f"LEFT JOIN {quote_ident(gold_info['schema_staging'])}.{quote_ident(nome_dim)} {alias} "
                        f"ON f.{quote_ident(rel['coluna_fato'])} = {alias}.{quote_ident(rel['coluna_dim'])}"
                    )
                alias = aliases_dim[nome_dim]
                grupos_sql.append(f"{alias}.{quote_ident(coluna)}")
                grupos_df.append(coluna)
            else:
                if item not in colunas_fato:
                    raise ValueError(f"Relatorio {nome_relatorio}: coluna nao existe no fato {fato}: {item}.")
                grupos_sql.append(f"f.{quote_ident(item)}")
                grupos_df.append(item)

        medidas_sql, medidas_df, formatos = [], [], {}
        for nome_medida, definicao in (regra.get("medidas") or {}).items():
            operacao = next((op for op in funcoes if op in definicao), None)
            if not operacao:
                raise ValueError(f"Relatorio {nome_relatorio}, medida {nome_medida}: use soma/media/contagem/minimo/maximo.")
            coluna = definicao[operacao]
            if coluna == "*" and operacao == "contagem":
                expressao = "COUNT(*)"
            else:
                if coluna not in colunas_fato:
                    raise ValueError(f"Relatorio {nome_relatorio}: medida {coluna} nao existe no fato {fato}.")
                expressao = f"{funcoes[operacao]}(f.{quote_ident(coluna)})"
            medidas_sql.append(f"{expressao} AS {quote_ident(nome_medida)}")
            medidas_df.append(nome_medida)
            if definicao.get("formato"):
                formatos[nome_medida] = definicao["formato"]
        if not medidas_sql:
            raise ValueError(f"Relatorio {nome_relatorio}: declare ao menos uma medida.")

        campos_select = [f"{expr} AS {quote_ident(alias)}" for expr, alias in zip(grupos_sql, grupos_df)] + medidas_sql
        limite_relatorio = min(limite_linhas, int(regra.get("limite_resultados", limite_linhas)))
        if limite_relatorio < 1:
            raise ValueError(f"Relatorio {nome_relatorio}: limite_resultados precisa ser maior que zero.")
        onde, parametros = _filtro_sql(regra.get("filtro"), colunas_fato,
                                       nome_relatorio)
        query = (f"SELECT {', '.join(campos_select)} FROM {quote_ident(gold_info['schema_staging'])}.{quote_ident(base)} f "
                 + " ".join(joins) + onde
                 + (f" GROUP BY {', '.join(grupos_sql)}" if grupos_sql else "")
                 + _ordenacao_sql(regra, medidas_df, grupos_df)
                 + f" LIMIT {limite_relatorio + 1}")
        df = pd.read_sql_query(text(query), engine, params=parametros)
        truncado = len(df) > limite_relatorio
        if truncado:
            df = df.head(limite_relatorio)
        definicao_publica = dict(regra)
        definicao_publica.setdefault("descricao", "Indicadores agregados no conjunto completo da camada Gold.")
        definicao_publica["resultado_truncado"] = truncado
        definicao_publica["grupos_retornados"] = len(df)
        if truncado:
            definicao_publica["descricao"] += f" Exibindo ate {limite_relatorio:,} grupos; ha mais grupos no Gold."
        saidas[nome_relatorio] = (df, formatos)
        definicoes[nome_relatorio] = definicao_publica
    return saidas, definicoes


def _filtro_sql(filtro, colunas_fato, nome_relatorio):
    """Filtro declarado vira WHERE parametrizado (nunca ignorado).

    Formato: ``coluna operador valor`` ligado por AND; valor entre
    aspas simples ou número. Fora disso, erro nomeado.
    """
    import re

    if not filtro:
        return "", {}
    condicoes, parametros = [], {}
    for i, parte in enumerate(re.split(r"\s+AND\s+", str(filtro),
                                       flags=re.IGNORECASE)):
        m = re.fullmatch(
            r"\s*([A-Za-z_][\w]*)\s*(=|!=|<>|>=|<=|>|<)\s*"
            r"(?:'((?:[^']|'')*)'|(-?\d+(?:\.\d+)?))\s*", parte)
        if not m or m.group(1) not in colunas_fato:
            raise ValueError(
                f"Relatorio {nome_relatorio}: filtro não suportado ou "
                f"coluna inexistente: {parte!r} (use coluna operador "
                "valor, ligado por AND)")
        chave = f"filtro_{i}"
        parametros[chave] = (m.group(3).replace("''", "'")
                             if m.group(3) is not None
                             else float(m.group(4))
                             if "." in m.group(4) else int(m.group(4)))
        condicoes.append(f"f.{quote_ident(m.group(1))} {m.group(2)} :{chave}")
    return " WHERE " + " AND ".join(condicoes), parametros


def _ordenacao_sql(regra: dict, medidas: list[str], grupos: list[str]) -> str:
    """Ordenação determinística, sem interpolar identificadores arbitrários.

    Sem declaração, agrupamento temporal vem cronológico e segmento vem
    pela maior medida primeiro: LIMIT sem ORDER BY cortava grupos ao
    acaso e a prévia podia excluir justamente quem lidera.
    """
    ordenar = regra.get("ordenar_por")
    if not ordenar:
        if not grupos:
            return ""
        temporal = {"ano_mes", "ano", "mes", "data", "trimestre",
                    "temporada", "season"}
        if grupos[0] in temporal or grupos[0].endswith(("_ano", "_mes")):
            criterios = [f"{quote_ident(g)} ASC" for g in grupos]
        elif medidas:
            criterios = [f"{quote_ident(medidas[0])} DESC"] + [
                f"{quote_ident(g)} ASC" for g in grupos]
        else:
            criterios = [f"{quote_ident(g)} ASC" for g in grupos]
        return " ORDER BY " + ", ".join(criterios)
    coluna, _, direcao = str(ordenar).partition(" ")
    disponiveis = set(medidas) | set(grupos)
    if coluna not in disponiveis:
        raise ValueError(f"ordenar_por aponta para medida/agrupamento inexistente: {coluna!r}.")
    direcao = (direcao or "desc").strip().upper()
    if direcao not in {"ASC", "DESC"}:
        raise ValueError("ordenar_por aceita somente ASC ou DESC.")
    criterios = [f"{quote_ident(coluna)} {direcao}"] + [
        f"{quote_ident(g)} ASC" for g in grupos if g != coluna]
    return " ORDER BY " + ", ".join(criterios)


def gerar_relatorios_analiticos_sql(
    nome: str,
    engine_destino: Engine,
    projeto_sql: dict,
    relatorios_negocio: dict,
    definicoes_relatorios: dict,
    infos: list[InfoTabela],
    resumos_silver: list[dict],
    gold_info: dict,
    reconciliacao: dict,
    schema_snapshot: str,
    schema_silver_staging: str,
    pasta_gold: Path,
    limite_amostra: int = 20_000,
    seed: int = 42,
    run_id: str = "",
    origem: dict | None = None,
    gerado_em_utc: str = "",
) -> dict[str, Path]:
    """Gera o mesmo caderno de analise da esteira de arquivos, com aviso de amostragem."""
    # O motor de planilhas trata nomes de configuração como ASCII; aliases SQL já são normalizados.
    by_norm = {normalizar_nome(i.nome): i for i in infos}
    res_silver = {r["tabela"]: r for r in resumos_silver}
    silver, bronze, quarentenas, duplicadas, qualidade = {}, {}, {}, {}, []
    tabelas_cfg = {}
    resultado_tabelas = {}
    erros_detalhados = []
    periodos = []

    for info in infos:
        nt = normalizar_nome(info.nome)
        resumo = res_silver[nt]
        bronze[nt] = _amostra(
            engine_destino, schema_snapshot, nt, int(resumo["linhas_origem"]), limite_amostra, seed
        )
        bronze[nt].columns = [normalizar_nome(c) for c in bronze[nt].columns]
        silver[nt] = _amostra(
            engine_destino, schema_silver_staging, nt, int(resumo["linhas_silver"]), limite_amostra, seed
        )
        tabela_cfg = (projeto_sql.get("regras_tabelas") or {}).get(info.nome, {})
        coluna_data = tabela_cfg.get("coluna_data")
        if coluna_data:
            coluna_data = normalizar_nome(coluna_data)
            if coluna_data in silver[nt]:
                datas = pd.to_datetime(silver[nt][coluna_data], errors="coerce").dropna()
                if len(datas):
                    periodos.append(f"{info.nome}: {datas.min():%Y-%m-%d} a {datas.max():%Y-%m-%d} (amostra)")
        chave = [normalizar_nome(x) for x in ([tabela_cfg.get("chave")] if isinstance(tabela_cfg.get("chave"), str)
                                                else tabela_cfg.get("chave") or info.pks)]
        obrigatorias = {normalizar_nome(x) for x in tabela_cfg.get("obrigatorias", [])}
        metadados_colunas = metadados_colunas_normalizados(tabela_cfg)
        colunas = {}
        for coluna in info.colunas:
            nome_col = normalizar_nome(coluna.nome)
            declarado = metadados_colunas.get(nome_col, {})
            colunas[nome_col] = {
                "tipo": _tipo_relatorio(coluna.tipo_sql, declarado.get("semantica", ""), nome_col),
                "obrigatoria": normalizar_nome(coluna.nome) in obrigatorias or coluna.eh_pk,
                "descricao": declarado.get("descricao", ""),
                "semantica": declarado.get("semantica", ""),
                "uso_analitico": declarado.get("uso_analitico", ""),
                "classificacao": declarado.get("classificacao", ""),
            }
        tabelas_cfg[nt] = {
            "chave": chave, "colunas": colunas,
            "descricao": tabela_cfg.get("descricao", ""),
            "regra_negocio": tabela_cfg.get("regra_negocio", ""),
        }
        resultado_tabelas[nt] = {
            "linhas_bronze": int(resumo["linhas_origem"]), "linhas_silver": int(resumo["linhas_silver"]),
            "duplicadas": int(resumo.get("linhas_duplicadas", 0)),
            "quarentena": int(resumo.get("linhas_quarentena", 0)), "arquivos": [], "copias": [],
        }
        for nome_col, cfg_col in colunas.items():
            serie = bronze[nt][nome_col] if nome_col in bronze[nt] else pd.Series(dtype=object)
            preenchimento = float(serie.notna().mean() * 100) if len(serie) else None
            qualidade.append({
                "tabela": nt, "coluna": nome_col, "tipo": cfg_col["tipo"], "preenchido_%": preenchimento,
                # Nao executamos essas regras de validacao no perfil SQL amostral.
                # None impede que a falta de medicao apareca como zero erro.
                "invalidos": None, "fora_da_faixa": None, "fora_da_lista": None,
                "variacoes_unificadas": None,
            })

        qtab = f"quarentena_{nt}"
        q_total = int(resumo.get("linhas_quarentena", 0))
        amostra_q = _amostra(engine_destino, schema_silver_staging, qtab,
                             q_total + int(resumo.get("linhas_duplicadas", 0)), 5_000, seed) \
            if q_total + int(resumo.get("linhas_duplicadas", 0)) else pd.DataFrame()
        if len(amostra_q) and "_motivo_quarentena" in amostra_q:
            motivos = amostra_q["_motivo_quarentena"].fillna("").astype(str)
            mascara_dup = motivos.str.contains("Duplicata na chave", case=False, regex=False)
            duplicadas[nt] = amostra_q.loc[mascara_dup].copy()
            quarentenas[nt] = amostra_q.loc[~mascara_dup].copy()
            quarentenas[nt]["motivos"] = quarentenas[nt]["_motivo_regra"].fillna("")
            for idx, row in quarentenas[nt].iterrows():
                for problema in filter(None, str(row.get("_motivo_quarentena", "")).split("; ")):
                    if "Duplicata na chave" in problema:
                        continue
                    campo = problema.split(":", 1)[0].strip()
                    erros_detalhados.append({
                        "tabela": nt, "arquivo": f"{info.schema}.{info.nome}", "linha": "chave de negocio",
                        "campo": campo, "valor_recebido": "(não exibido por privacidade)", "problema": problema,
                    })
        else:
            quarentenas[nt] = pd.DataFrame()
            duplicadas[nt] = pd.DataFrame()

    dims, fatos, dims_cfg, fatos_cfg = {}, {}, {}, {}
    rel_por_fato = {}
    periodos_fim = {}
    for rel in gold_info["relacionamentos"]:
        rel_por_fato.setdefault(rel["fato"], []).append(rel)
    for gold_name, meta in gold_info["tabelas"].items():
        source_norm = meta["origem"].split(".", 1)[-1]
        source = by_norm.get(source_norm)
        sample = _amostra(engine_destino, gold_info["schema_staging"], gold_name, int(meta["linhas"]), limite_amostra, seed)
        declarada = (projeto_sql.get("regras_tabelas") or {}).get(source.nome, {}) if source else {}
        descricao = meta.get("descricao") or declarada.get("descricao", "")
        regra_negocio = meta.get("regra_negocio") or declarada.get("regra_negocio", "")
        colunas_descritas = {
            normalizar_nome(col): dict(info_col)
            for col, info_col in (meta.get("metadados_colunas") or {}).items()
        }
        if meta["tipo"] == "DIM":
            dims[gold_name] = sample
            dims_cfg[gold_name] = {"tabela": source.nome if source else source_norm,
                                   "chave": source.pks if source else [],
                                   "descricao": descricao, "regra_negocio": regra_negocio,
                                   "colunas": colunas_descritas}
        elif meta["tipo"] == "FATO":
            fatos[gold_name] = sample
            coluna_data = meta.get("coluna_data")
            if coluna_data and coluna_data in set(meta.get("colunas") or []):
                consulta_fim = (
                    f"SELECT MAX({quote_ident(coluna_data)}) "
                    f"FROM {quote_ident(gold_info['schema_staging'])}.{quote_ident(gold_name)}"
                )
                with engine_destino.connect() as conexao:
                    periodos_fim[gold_name] = conexao.execute(text(consulta_fim)).scalar()
            fatos_cfg[gold_name] = {
                "tabela": source.nome if source else source_norm,
                "grao": source.pks if source else [],
                "dimensoes": list(dict.fromkeys(r["dim"] for r in rel_por_fato.get(gold_name, []))),
                "medidas": {}, "data": meta.get("coluna_data"),
                "descricao": descricao, "regra_negocio": regra_negocio,
                "colunas": colunas_descritas,
            }

    modelo = {"dimensoes": dims_cfg, "fatos": fatos_cfg}
    # segurança/hierarquias/partições declaradas na configuração SQL
    # atravessam para o HTML do star schema: declarado não some em
    # silêncio só porque a esteira é a SQL (o HTML declara a
    # ausência quando nada foi declarado)
    modelo_sql = projeto_sql.get("modelo") or {}
    if isinstance(modelo_sql, dict):
        for chave in ("hierarquias", "drillthrough", "particoes",
                      "incremental"):
            if modelo_sql.get(chave):
                modelo[chave] = modelo_sql[chave]
    # Liga informacao SQL e regras de negocio opcionais ao formato compartilhado pelo relatorio.
    projeto = {
        "descricao": (projeto_sql.get("objetivo_analise") or projeto_sql.get("descricao") or nome)
        + f" · estatisticas em amostra por blocos fisicos de ate {limite_amostra:,} linhas por tabela; pode nao representar uniformemente grupos raros (semente {seed})",
        "objetivo_analise": projeto_sql.get("objetivo_analise") or projeto_sql.get("descricao") or nome,
        "perguntas_negocio": projeto_sql.get("perguntas_negocio") or [],
        "tabelas": tabelas_cfg, "modelo": modelo, "relatorios": definicoes_relatorios,
        "analise": projeto_sql.get("analise") or {},
        "seguranca": projeto_sql.get("seguranca") or {},
        "privacidade": projeto_sql.get("privacidade") or {},
        "ml": projeto_sql.get("ml"),
    }
    origem = origem or {}
    contexto_execucao = []
    if origem:
        contexto_execucao.append(
            f"Fonte SQL: {origem.get('dialeto', 'SQL')} · {origem.get('banco', '')} · schema {origem.get('schema', '')}"
        )
    if run_id:
        contexto_execucao.append(f"Execução {run_id}")
    if gerado_em_utc:
        contexto_execucao.append(f"Gerado em {gerado_em_utc} UTC")
    if periodos:
        contexto_execucao.append("Período observado nas amostras: " + "; ".join(periodos))
    projeto["descricao"] += " · " + " · ".join(contexto_execucao)
    validacoes = [(c["regra"], c["diferenca"], bool(c["ok"])) for c in reconciliacao.get("checagens", [])]
    resultado = {"tabelas": resultado_tabelas, "validacoes": validacoes,
                 "publicado": bool(reconciliacao.get("aprovado")), "bronze": {"arquivos": len(infos)}}
    regras_sql = list(projeto_sql.get("regras") or []) + [
        r for regra_tab in (projeto_sql.get("regras_tabelas") or {}).values()
        for r in (regra_tab or {}).get("regras") or []]
    from motor_lake.qualidade import eh_pendente as _eh_pendente
    contexto = {
        "_qualidade": {
            "resumo": {
                "regras_aplicadas": sum(1 for r in regras_sql if not _eh_pendente(r)),
                "hipoteses_pendentes": sum(1 for r in regras_sql if _eh_pendente(r)),
                "bloqueia": sum(r.get("quarentena", 0) for r in resultado_tabelas.values()),
                "alerta": 0, "versao_config": str(projeto_sql.get("versao_regras") or "hash da config"),
            },
            "arquivos": {"erros": f"{nome}_governanca_rastreabilidade.xlsx (abas 4 e 5)",
                         "governanca": f"{nome}_governanca_rastreabilidade.xlsx",
                         "devolucao": "aba 5 do relatório de governança"},
            "violacoes": [],
        },
        "nome": nome, "projeto": projeto, "resultado": resultado, "silver": silver,
        "quarentenas": quarentenas, "duplicadas": duplicadas, "erros_detalhados": erros_detalhados,
        "qualidade": qualidade, "de_paras": [], "dims": dims, "fatos": fatos,
        "calendario": pd.DataFrame(), "relatorios": relatorios_negocio, "_sql_governanca": True,
        "_limite_amostra": limite_amostra,
        "_modelo_analitico": gold_info.get("modelo_analitico", "estrela"),
        "_periodos_fim": periodos_fim,
        "_gold_info": gold_info,
        "_pasta_modelo": str(pasta_gold.parent / "modelo"),
    }
    # LGPD por padrão também no caminho SQL: amostras de bronze/silver/
    # quarentena/dim/fato e relatórios saem mascaradas (opt-out só
    # explícito em privacidade.mascarar_automatico: false)
    from motor_lake.privacidade import colunas_sensiveis, mascarar_tabelas
    sensiveis_sql = colunas_sensiveis(projeto)
    contexto["silver"] = mascarar_tabelas(silver, sensiveis_sql)
    contexto["quarentenas"] = mascarar_tabelas(quarentenas, sensiveis_sql)
    contexto["duplicadas"] = mascarar_tabelas(duplicadas, sensiveis_sql)
    contexto["dims"] = mascarar_tabelas(dims, sensiveis_sql)
    contexto["fatos"] = mascarar_tabelas(fatos, sensiveis_sql)
    contexto["relatorios"] = {
        n: (mascarar_tabelas({"_": df}, sensiveis_sql)["_"], f)
        for n, (df, f) in relatorios_negocio.items()}
    pasta_gold.mkdir(parents=True, exist_ok=True)
    completo = pasta_gold / f"{nome}_relatorio_executivo_analitico.xlsx"
    escrever_relatorio_completo(contexto, completo)
    # Artefato replicavel de hierarquias/RLS (ou ausencia declarada),
    # ao lado do HTML do modelo: declarar e nao gerar instrucao seria
    # o mesmo silencio de antes.
    from motor.modelo_powerbi_sql import gerar_artefato_hierarquias_seguranca
    artefato = pasta_gold / f"{nome}_hierarquias_seguranca.md"
    artefato.write_text(
        gerar_artefato_hierarquias_seguranca(nome, gold_info), encoding="utf-8")
    return {"completo": completo, "hierarquias_seguranca": artefato}


def _tipo_relatorio(tipo_sql: str, semantica: str = "",
                    nome_coluna: str = "") -> str:
    from motor_lake.lgpd import eh_coluna_pessoal
    nome = str(nome_coluna).casefold()
    if "cpf" in nome:
        return "cpf"
    if "email" in nome or "e_mail" in nome:
        return "email"
    if any(x in nome for x in ("telefone", "celular", "whatsapp")):
        return "telefone"
    if eh_coluna_pessoal(nome_coluna):
        return "texto"
    tipo = tipo_sql.casefold()
    if str(semantica).lower() in {"valor_monetario", "valor_numerico", "quantidade", "percentual"}:
        return "numero"
    if any(x in tipo for x in ("numeric", "decimal", "double", "real", "float", "money")):
        return "numero"
    if any(x in tipo for x in ("int", "serial")):
        return "inteiro"
    if any(x in tipo for x in ("date", "time")):
        return "data"
    return "texto"


