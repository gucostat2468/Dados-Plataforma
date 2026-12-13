"""Adaptador fonte (SQL/Mongo) -> relatório completo da esteira de planilhas.

Lê as tabelas declaradas pelo conector (``motor/fontes.py``), monta o mesmo
contexto que a esteira de arquivos monta e chama o MESMO
``escrever_relatorio_completo``: Visão Executiva com score e melhor caminho,
Dashboard colorido, Indicadores, Tendências, Segmentos/Rankings,
Cruzamentos/Distribuição, Análise Descritiva, Descobertas e Soluções,
Tomada de Decisão, Qualidade e Confiança, Glossário e Preditiva quando
declarada. Nada de motor duplicado: melhoria no relatório vale para
planilha e para qualquer fonte ao mesmo tempo.

Uso:
    python -m motor.relatorio_fonte --fonte minha_fonte [--saida pasta]

A fonte é declarada na seção ``fontes`` de ``config/bancos.yaml``; a
credencial fica só no ``.env`` (``conexao_env``).
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path

import pandas as pd

from motor.fontes import ErroFonte, ler_fonte, tabelas_declaradas, tipo_normalizado
from motor_lake.privacidade import colunas_sensiveis, mascarar_tabelas
from motor_lake.qualidade import (
    avaliar_regras,
    escrever_regras_sugeridas_yaml,
    gravar_auditoria_jsonl,
    hash_tabela,
    indices_rejeitados,
    ler_historico_jsonl,
    montar_catalogo,
    montar_qualidade,
    perfilar_tabelas,
    regras_declaradas_fonte,
)
from motor_lake.relatorio_completo import escrever_relatorio_completo
from motor_lake.relatorios_qualidade import (
    alertas_atipicos,
    escrever_arquivo_devolucao,
    escrever_relatorio_erros_unificado,
    escrever_relatorio_governanca_unificado,
)

_ROTULO_TIPO = {"postgresql": "PostgreSQL", "mysql": "MySQL", "sqlite": "SQLite",
                "mongodb": "MongoDB", "databricks": "Databricks"}
# nome de PRODUTO/categoria não é dado pessoal: só nome de pessoa mascara
# (regra única em motor_lake.lgpd, igual em todos os módulos)
from motor_lake.lgpd import eh_coluna_pessoal as _eh_pessoal


def _lista(valor) -> list:
    if valor is None:
        return []
    return list(valor) if isinstance(valor, (list, tuple)) else [valor]


def _eh_data(serie: pd.Series) -> bool:
    return pd.api.types.is_datetime64_any_dtype(serie)


def _converter_datas(df: pd.DataFrame, regra: dict) -> pd.DataFrame:
    df = df.copy()
    candidatas = _lista(regra.get("coluna_data")) + _lista((regra.get("analise") or {}).get("datas"))
    fluxo = (regra.get("analise") or {}).get("fluxo") or {}
    candidatas += [fluxo.get("entrada"), fluxo.get("saida")]
    candidatas += [c for c in df.columns
                   if re.search(r"(data|admissao|desligamento|contratacao|demissao)", c, re.IGNORECASE)]
    for coluna in dict.fromkeys(c for c in candidatas if c):
        if coluna in df and not _eh_data(df[coluna]):
            convertida = pd.to_datetime(df[coluna], errors="coerce",
                                        dayfirst=True, format="mixed")
            # coluna que só tem "data" no nome (data_status=ativo) não
            # vira NaT: só converte se a maioria dos valores é data
            preenchidos = df[coluna].notna().sum()
            if preenchidos and convertida.notna().sum() >= 0.5 * preenchidos:
                df[coluna] = convertida
    return df


def _papel(nome: str, regra: dict, tabelas: dict) -> str:
    papel = str(regra.get("papel") or "").upper()
    if papel in {"FATO", "DIM", "TABELA"}:
        return papel
    return "TABELA"


def _medidas_declaradas(cfg: dict, regra_fato: dict, df: pd.DataFrame) -> dict:
    """Medidas do relatório: declaradas ou inferidas das colunas numéricas."""
    declaradas = (cfg.get("analise") or {}).get("medidas") or regra_fato.get("medidas")
    medidas = {}
    if isinstance(declaradas, dict) and declaradas:
        for nome, definicao in declaradas.items():
            if isinstance(definicao, dict):
                medidas[nome] = dict(definicao)
            else:  # nome: coluna
                medidas[nome] = {"soma": definicao, "formato": "decimal"}
        return {n: d for n, d in medidas.items()
                if (d.get("soma") or d.get("media") or d.get("contagem")
                    or d.get("minimo") or d.get("maximo")) in df.columns
                or d.get("contagem") == "*"}
    for coluna in df.columns:
        if pd.api.types.is_numeric_dtype(df[coluna]) and not re.search(r"(^id_|_id$|^sk_)", coluna):
            formato = "moeda" if re.search(r"(valor|preco|receita|faturamento|total|salario|custo)",
                                           coluna, re.IGNORECASE) else "decimal"
            medidas[coluna] = {"soma": coluna, "formato": formato}
    medidas.setdefault("registros", {"contagem": "*", "formato": "inteiro"})
    return medidas


def _agregar(largo: pd.DataFrame, grupos: list[str], medidas: dict):
    formatos, resultado = {}, pd.DataFrame()
    agrupado = largo.groupby(grupos, dropna=False, sort=True) if grupos else None
    resultado = pd.DataFrame(index=agrupado.size().index) if grupos else pd.DataFrame(index=[0])
    for nome, definicao in medidas.items():
        operacao = next((op for op in ("soma", "media", "contagem", "minimo", "maximo")
                         if definicao.get(op) not in (None, False)), None)
        if not operacao:
            continue
        alvo = definicao[operacao]
        if operacao == "contagem":
            valor = agrupado.size() if grupos else len(largo)
        else:
            funcao = {"soma": "sum", "media": "mean", "minimo": "min", "maximo": "max"}[operacao]
            valor = agrupado[alvo].agg(funcao) if grupos else largo[alvo].agg(funcao)
        resultado[nome] = valor
        formatos[nome] = definicao.get("formato", "decimal")
    if grupos:
        resultado = resultado.reset_index()
        temporal = {"ano_mes", "ano", "mes", "data", "trimestre",
                    "temporada", "season"}
        if grupos[0] in temporal or grupos[0].endswith(("_ano", "_mes")):
            resultado = resultado.sort_values(grupos, kind="stable")
        elif formatos:
            principal = next(iter(formatos))
            resultado = resultado.sort_values(
                [principal] + grupos, ascending=[False] + [True] * len(grupos),
                kind="stable", na_position="last")
        resultado = resultado.reset_index(drop=True)
    return resultado, formatos


def construir_contexto(nome: str, cfg: dict, tabelas_brutas: dict, linhagem: list,
                       historico_anterior=None) -> dict:
    """Monta o contexto padrão do relatório a partir das tabelas da fonte."""
    regras = tabelas_declaradas(cfg)
    tabelas = {}
    for n, df in tabelas_brutas.items():
        regra_n = dict(regras.get(n, {}))
        if (cfg.get("analise") or {}).get("fluxo"):
            regra_n["analise"] = {**(regra_n.get("analise") or {}),
                                  "fluxo": cfg["analise"]["fluxo"]}
        tabelas[n] = _converter_datas(df, regra_n)
    # ANTI-ADIVINHAÇÃO: só regra declarada/confirmada é avaliada e rejeita;
    # hipótese do perfilamento é sugestão e nunca altera a análise.
    tabelas_originais = {n: df.copy() for n, df in tabelas.items()}
    regras_aplicadas, regras_pendentes = regras_declaradas_fonte(cfg, regras)
    chaves_cfg = {n: _lista(r.get("chave")) for n, r in regras.items()}
    sensiveis_prev = {c: None for c in _lista((cfg.get("privacidade") or {}).get("mascarar"))}
    for df_prev in tabelas.values():
        for coluna in df_prev.columns:
            if _eh_pessoal(coluna):
                sensiveis_prev.setdefault(coluna, None)
    declaradas_cfg = {n: {"descricao": r.get("descricao", ""), "papel": r.get("papel", ""),
                          "chave": chaves_cfg.get(n, []),
                          "colunas": r.get("colunas") or {}}
                      for n, r in regras.items()}
    perfil, sugestoes = perfilar_tabelas(tabelas, declaradas_cfg, sensiveis_prev,
                                         chaves_cfg)
    violacoes = avaliar_regras(
        tabelas, regras_aplicadas, sensiveis_prev, chaves_cfg,
        origens={n: f"{tipo_normalizado(cfg)}:{n}" for n in tabelas})
    rejeitadas_por_tabela = {}
    for nt in list(tabelas):
        rejeitados = {i for i in indices_rejeitados(violacoes, nt)
                      if i in tabelas[nt].index}
        rejeitadas_por_tabela[nt] = tabelas[nt].loc[sorted(rejeitados, key=str)] \
            if rejeitados else tabelas[nt].iloc[0:0]
        if rejeitados:
            tabelas[nt] = tabelas[nt].drop(index=list(rejeitados)).reset_index(drop=True)
    papeis = {n: _papel(n, regras.get(n, {}), tabelas) for n in tabelas}
    if "FATO" not in papeis.values():  # maior tabela vira o fato da análise
        fato_nome = max(tabelas, key=lambda n: len(tabelas[n]))
        papeis[fato_nome] = "FATO"
    fato_nome = next(n for n, p in papeis.items() if p == "FATO")
    regra_fato = regras.get(fato_nome, {})
    dims = {n: df for n, df in tabelas.items() if papeis[n] == "DIM"}
    fatos = {f"fato_{fato_nome}": tabelas[fato_nome]}

    # fato largo: fato + atributos das dimensões ligadas pela chave declarada
    largo = tabelas[fato_nome].copy()
    orfas, ligacoes = {}, []
    for nome_dim, df_dim in dims.items():
        chave = regras.get(nome_dim, {}).get("chave")
        chave = chave[0] if isinstance(chave, list) and chave else chave
        if not chave or chave not in largo.columns or chave not in df_dim.columns:
            continue
        orfas[nome_dim] = int((~largo[chave].isin(df_dim[chave]) & largo[chave].notna()).sum())
        atributos = df_dim.drop_duplicates(subset=[chave]).set_index(chave)
        novos = [c for c in atributos.columns if c not in largo.columns]
        largo = largo.merge(atributos[novos], left_on=chave, right_index=True, how="left")
        ligacoes.append(nome_dim)

    coluna_data = regra_fato.get("coluna_data")
    if coluna_data and coluna_data in largo.columns:
        largo["data"] = pd.to_datetime(largo[coluna_data], errors="coerce")
        largo["ano_mes"] = largo["data"].dt.strftime("%Y-%m")
    medidas = _medidas_declaradas(cfg, regra_fato, largo)
    principal = next((n for n, d in medidas.items() if d.get("formato") == "moeda"),
                     next(iter(medidas), "registros"))

    analise_cfg = cfg.get("analise") or {}
    dimensoes = [d for d in _lista(analise_cfg.get("dimensoes") or regra_fato.get("dimensoes"))
                 if d in largo.columns]
    if not dimensoes:  # categóricas com cardinalidade legível
        for coluna in largo.columns:
            if coluna in medidas or coluna in ("data", "ano_mes"):
                continue
            if pd.api.types.is_numeric_dtype(largo[coluna]) or _eh_data(largo[coluna]):
                continue
            if 2 <= largo[coluna].nunique(dropna=True) <= 50:
                dimensoes.append(coluna)
        dimensoes = dimensoes[:6]

    relatorios, regras_relatorios = {}, {}

    def registrar(nome_rel, tipo, titulo, grupos):
        df_rel, formatos = _agregar(largo, grupos, medidas)
        relatorios[nome_rel] = (df_rel, formatos)
        regras_relatorios[nome_rel] = {
            "tipo_analise": tipo, "titulo": titulo, "fato": f"fato_{fato_nome}",
            "agrupar_por": grupos, "principal": principal, "medidas": medidas,
            "descricao": f"{titulo} — calculado sobre as linhas lidas da fonte.",
        }

    registrar("resumo_geral", "indicadores", "Resumo geral", [])
    if "ano_mes" in largo.columns:
        registrar("evolucao_mensal", "tendencias", "Evolução mensal", ["ano_mes"])
    for dimensao in dimensoes:
        registrar(f"por_{dimensao}", "segmentos", f"Por {dimensao.replace('_', ' ')}", [dimensao])
    if len(dimensoes) >= 2:
        registrar("cruzamento_principal", "segmentos",
                  f"{dimensoes[0].replace('_', ' ')} × {dimensoes[1].replace('_', ' ')}",
                  dimensoes[:2])

    # qualidade real da leitura: duplicidade, obrigatórias, referencial, frescor
    resultado_tabelas, qualidade, validacoes, duplicadas, quarentenas = {}, [], [], {}, {}
    for nome_tabela, df in tabelas.items():
        regra = regras.get(nome_tabela, {})
        chave = _lista(regra.get("chave"))
        original = tabelas_originais[nome_tabela]
        dup = int(original.duplicated(subset=chave).sum()) \
            if chave and all(c in original for c in chave) else 0
        rejeitadas = rejeitadas_por_tabela.get(nome_tabela, original.iloc[0:0])
        resultado_tabelas[nome_tabela] = {
            "linhas_bronze": int(len(original)), "linhas_silver": int(len(df)),
            "duplicadas": dup,
            "quarentena": int(max(len(rejeitadas) - dup, 0)),
            "arquivos": [], "copias": [],
        }
        duplicadas[nome_tabela] = (original[original.duplicated(subset=chave, keep=False)]
                                   if dup else pd.DataFrame())
        quarentenas[nome_tabela] = rejeitadas
        if chave:
            validacoes.append((f"{nome_tabela}: chave sem duplicidade", dup, dup == 0))
        for coluna in df.columns:
            preenchido = float(df[coluna].notna().mean() * 100) if len(df) else None
            qualidade.append({"tabela": nome_tabela, "coluna": coluna,
                              "tipo": "data" if _eh_data(df[coluna]) else
                              "numero" if pd.api.types.is_numeric_dtype(df[coluna]) else "texto",
                              "preenchido_pct": preenchido, "preenchido_%": preenchido,
                              "invalidos": None, "fora_da_faixa": None, "fora_da_lista": None,
                              "variacoes_unificadas": None})
    for nome_dim, total_orfas in orfas.items():
        validacoes.append((f"ligação {fato_nome} → {nome_dim} sem órfãs", total_orfas, total_orfas == 0))
        if total_orfas and not any(v["tipo_regra"] == "referencial"
                                   and v["tabela"] == fato_nome for v in violacoes):
            chave_dim = _lista(regras.get(nome_dim, {}).get("chave"))
            chave_dim = chave_dim[0] if chave_dim else ""
            df_fato, df_dim = tabelas[fato_nome], tabelas[nome_dim]
            if chave_dim in df_fato.columns and chave_dim in df_dim.columns:
                for idx, valor in df_fato[chave_dim].items():
                    if pd.notna(valor) and valor not in set(df_dim[chave_dim].dropna()):
                        violacoes.append({
                            "tabela": fato_nome, "origem": f"{tipo_normalizado(cfg)}:{fato_nome}",
                            "linha": int(idx) + 1 if isinstance(idx, int) else idx,
                            "chave": f"{chave_dim}={valor}", "coluna": chave_dim,
                            "valor": str(valor), "regra_id": f"{fato_nome}.{chave_dim}.referencial",
                            "tipo_regra": "referencial",
                            "esperado": f"existir em {nome_dim}.{chave_dim}",
                            "severidade": "alerta", "rejeitada": False,
                            "mensagem": "Valor sem correspondência na tabela de referência (órfã).",
                            "acao": "Cadastrar na referência ou declarar regra referencial bloqueia.",
                            "detalhe": "ligação declarada pela chave da dimensão",
                            "_indice": idx})
    frescor_max = (analise_cfg.get("qualidade") or {}).get("frescor_max_dias")
    if frescor_max and "data" in largo.columns and largo["data"].notna().any():
        idade = (pd.Timestamp.now().normalize() - largo["data"].max().normalize()).days
        validacoes.append((f"frescor: dado mais recente há {idade} dia(s) (limite {frescor_max})",
                           idade, idade <= int(frescor_max)))
    validacoes.append(("leitura da fonte concluída nas tabelas declaradas", len(tabelas), True))
    truncadas = [item for item in linhagem if item.get("truncado")]
    for item in truncadas:
        validacoes.append((
            f"AMOSTRA TRUNCADA: tabela {item['tabela']} cortada no limite "
            f"declarado ({item['linhas_lidas']} linhas lidas) — números "
            "deste relatório são da amostra, não do total da fonte",
            item["linhas_lidas"], False))

    tipo = tipo_normalizado(cfg)
    origem_txt = "; ".join(
        f"{_ROTULO_TIPO[tipo]}"
        + (f" banco {item['banco']}" if item.get("banco") else "")
        + (f" schema {item['schema']}" if item.get("schema") else "")
        + f" tabela {item['tabela']} ({item['linhas_lidas']:,} linhas)".replace(",", ".")
        for item in linhagem
    )
    tabelas_cfg = {}
    for nome_tabela, df in tabelas.items():
        regra = regras.get(nome_tabela, {})
        colunas_cfg = {}
        for coluna in df.columns:
            declarada = (regra.get("colunas") or {}).get(coluna) or {}
            colunas_cfg[coluna] = {
                "tipo": declarada.get("tipo") or ("data" if _eh_data(df[coluna]) else
                        "numero" if pd.api.types.is_numeric_dtype(df[coluna]) else "texto"),
                "descricao": declarada.get("descricao", ""),
                "classificacao": declarada.get("classificacao") or
                ("DADO_PESSOAL" if _eh_pessoal(coluna) else "INTERNO"),
            }
        tabelas_cfg[nome_tabela] = {"chave": _lista(regra.get("chave")), "colunas": colunas_cfg,
                                    "descricao": regra.get("descricao", "")}
    privacidade = dict(cfg.get("privacidade") or {})
    privacidade.setdefault("mascarar_automatico", True)
    # colunas classificadas como dado pessoal entram no mascaramento
    pessoais = [c for t in tabelas_cfg.values() for c, meta in t["colunas"].items()
                if meta["classificacao"] == "DADO_PESSOAL"]
    privacidade["mascarar"] = sorted(set(_lista(privacidade.get("mascarar"))) | set(pessoais))

    projeto = {
        "descricao": (cfg.get("descricao") or cfg.get("objetivo_analise") or nome)
        + f" · Fonte: {origem_txt} · gerado em {datetime.now():%d/%m/%Y %H:%M}",
        "objetivo_analise": (cfg.get("objetivo_analise") or cfg.get("descricao") or nome)
        + f" · Fonte: {origem_txt}",
        "perguntas_negocio": cfg.get("perguntas_negocio") or [],
        "tabelas": tabelas_cfg,
        "modelo": {
            "dimensoes": {n: {"tabela": n, "chave": _lista(regras.get(n, {}).get("chave")),
                              "colunas": tabelas_cfg[n]["colunas"]} for n in dims},
            "fatos": {f"fato_{fato_nome}": {"tabela": fato_nome, "dimensoes": ligacoes,
                                            "medidas": {}, "data": coluna_data,
                                            "colunas": tabelas_cfg[fato_nome]["colunas"]}},
        },
        "relatorios": regras_relatorios,
        "analise": analise_cfg,
        "privacidade": privacidade,
        "ml": cfg.get("ml"),
    }
    sensiveis = colunas_sensiveis(projeto)
    etapas = []
    for item in linhagem:
        etapas.append({"Etapa": "Fonte → Bronze", "Tabela": item["tabela"],
                       "De onde veio": f"{_ROTULO_TIPO[tipo]}"
                       + (f" banco {item['banco']}" if item.get("banco") else "")
                       + (f" schema {item['schema']}" if item.get("schema") else ""),
                       "Linhas": item["linhas_lidas"],
                       "Impressão digital (hash)": hash_tabela(
                           tabelas_originais.get(item["tabela"])),
                       "O que foi feito": "leitura somente das tabelas declaradas"
                       + (" (consulta declarada)" if item.get("consulta_declarada") else "")
                       + ("; AMOSTRA TRUNCADA no limite declarado — não é o total"
                          if item.get("truncado") else "")})
    for nt, r in resultado_tabelas.items():
        etapas.append({"Etapa": "Bronze → Silver", "Tabela": nt,
                       "De onde veio": f"{_ROTULO_TIPO[tipo]}:{nt}",
                       "Linhas": r["linhas_silver"],
                       "Impressão digital (hash)": hash_tabela(tabelas.get(nt)),
                       "O que foi feito": f"{r['linhas_bronze']} recebidas; "
                       f"{r['duplicadas']} duplicadas; {r['quarentena']} separadas "
                       "para revisão (regras declaradas)"})
    for nm, df in {**dims, **fatos}.items():
        etapas.append({"Etapa": "Silver → Gold", "Tabela": nm,
                       "De onde veio": "Silver (tabelas da fonte)",
                       "Linhas": len(df), "Impressão digital (hash)": hash_tabela(df),
                       "O que foi feito": "papel/chave declarados na fonte"})
    etapas.append({"Etapa": "Gold → Relatório", "Tabela": nome,
                   "De onde veio": "Gold (fato largo + relatórios)",
                   "Linhas": len(largo), "Impressão digital (hash)": "",
                   "O que foi feito": f"{nome}_relatorio_completo.xlsx; "
                   f"{nome}_relatorio_erros.xlsx; {nome}_governanca_rastreabilidade.xlsx"})
    recebidas = sum(r["linhas_bronze"] for r in resultado_tabelas.values())
    aproveitadas = sum(r["linhas_silver"] for r in resultado_tabelas.values())
    qualidade_ctx = montar_qualidade(
        nome=nome, esteira=f"fontes/SQL ({_ROTULO_TIPO[tipo]})", tabelas=tabelas,
        regras_aplicadas=regras_aplicadas, regras_pendentes=regras_pendentes,
        violacoes=violacoes, perfil=perfil, sugestoes=sugestoes,
        linhagem_etapas=etapas, catalogo=montar_catalogo(declaradas_cfg, tabelas),
        mascaramento=[{"Coluna": c, "Tipo": t or "dado pessoal/declarada",
                       "Como aparece nas entregas": "mascarada (só o mínimo p/ conferir)"}
                      for c, t in sensiveis.items() if not c.startswith("__")],
        config=cfg, responsavel=cfg.get("responsavel"),
        contagens={"linhas_recebidas": recebidas,
                   "linhas_aproveitadas": aproveitadas,
                   "linhas_rejeitadas": sum(len(df) for df in
                                            rejeitadas_por_tabela.values()),
                   "cobertura_pct": round(100 * aproveitadas / recebidas, 1)
                   if recebidas else 100.0},
        arquivos={"erros": f"{nome}_relatorio_erros.xlsx",
                  "governanca": f"{nome}_governanca_rastreabilidade.xlsx",
                  "devolucao": f"{nome}_devolucao_erros.xlsx",
                  "regras_sugeridas": f"{nome}_regras_sugeridas.yaml",
                  "auditoria": f"{nome}_auditoria.jsonl"},
        historico_anterior=historico_anterior)
    contexto = {
        "_qualidade": qualidade_ctx,
        "nome": nome, "projeto": projeto,
        "resultado": {"tabelas": resultado_tabelas, "validacoes": validacoes,
                      "publicado": True, "bronze": {"arquivos": len(tabelas)}},
        "silver": mascarar_tabelas(tabelas, sensiveis),
        "quarentenas": mascarar_tabelas(quarentenas, sensiveis),
        "duplicadas": mascarar_tabelas(duplicadas, sensiveis),
        "erros_detalhados": [], "qualidade": qualidade, "de_paras": [],
        "dims": mascarar_tabelas(dims, sensiveis),
        "fatos": mascarar_tabelas(fatos, sensiveis),
        "calendario": pd.DataFrame(),
        "relatorios": {n: (mascarar_tabelas({"_": df}, sensiveis)["_"], f)
                       for n, (df, f) in relatorios.items()},
        "_linhagem_fonte": linhagem,
    }
    return contexto


def gerar_relatorio_fonte(nome: str, cfg: dict, pasta_saida, conector=None) -> dict:
    """Lê a fonte e gera completo + erros + governança + devolução + hipóteses."""
    tabelas, linhagem = ler_fonte(nome, cfg, conector=conector)
    pasta = Path(pasta_saida)
    pasta.mkdir(parents=True, exist_ok=True)
    historico = [h for h in ler_historico_jsonl(pasta / f"{nome}_auditoria.jsonl")
                 if h.get("nome") == nome]
    contexto = construir_contexto(nome, cfg, tabelas, linhagem,
                                  historico_anterior=historico)
    qualidade_ctx = contexto["_qualidade"]
    aviso_qualidade = None
    completo = pasta / f"{nome}_relatorio_completo.xlsx"
    escrever_relatorio_completo(contexto, completo)
    erros = pasta / f"{nome}_relatorio_erros.xlsx"
    governanca = pasta / f"{nome}_governanca_rastreabilidade.xlsx"
    devolucao = pasta / f"{nome}_devolucao_erros.xlsx"
    sugeridas = pasta / f"{nome}_regras_sugeridas.yaml"
    auditoria = pasta / f"{nome}_auditoria.jsonl"
    try:
        from motor_lake.motor import _duplicadas_df
        escrever_relatorio_erros_unificado(
            qualidade_ctx, erros,
            duplicadas=_duplicadas_df(contexto["duplicadas"], contexto["projeto"],
                                      colunas_sensiveis(contexto["projeto"])),
            atipicos=alertas_atipicos(contexto["silver"], contexto["projeto"]),
            contagens={"linhas_recebidas":
                       qualidade_ctx["registro"]["linhas_recebidas"],
                       "linhas_aproveitadas":
                       qualidade_ctx["registro"]["linhas_aproveitadas"]},
            projeto=contexto["projeto"])
        escrever_relatorio_governanca_unificado(
            qualidade_ctx, governanca, projeto=contexto["projeto"])
        escrever_arquivo_devolucao(qualidade_ctx, devolucao)
        escrever_regras_sugeridas_yaml(sugeridas, qualidade_ctx["sugestoes"],
                                       qualidade_ctx["regras_pendentes"])
        gravar_auditoria_jsonl(auditoria, qualidade_ctx)
    except Exception as erro_qualidade:  # complementar ao completo, mas visível
        aviso_qualidade = f"{type(erro_qualidade).__name__}: {erro_qualidade}"
        erros = governanca = devolucao = sugeridas = auditoria = None
    # TRAVA DE GARANTIA DAS ENTREGAS (fontes): nenhuma entrega errada em
    # silêncio. Erros/governança que falharam (antes só "aviso"), arquivo
    # prometido faltando ou planilha quebrada reprovam a entrega.
    from motor_lake.garantia_entregas import (
        ErroGarantiaEntrega, conferir_arquivo_prometido, conferir_planilha,
        conferir_texto_entregue, escrever_manifesto_garantia)
    problemas = []
    if aviso_qualidade:
        problemas.append(f"erros/governança: geração falhou e antes saía "
                         f"como aviso com entrega mesmo assim: "
                         f"{aviso_qualidade}")
    if contexto["resultado"].get("aviso_star_schema"):
        problemas.append("star schema HTML: geração falhou: "
                         f"{contexto['resultado']['aviso_star_schema']}")
    entregas = {
        "relatorio_completo": {"arquivos": [completo.name],
                               "checagens": ["arquivo prometido existe",
                                             "planilha íntegra, gráfico "
                                             "com título e rótulo"]},
        "erros": {"arquivos": [f"{nome}_relatorio_erros.xlsx",
                               f"{nome}_devolucao_erros.xlsx",
                               f"{nome}_regras_sugeridas.yaml",
                               f"{nome}_auditoria.jsonl"],
                  "checagens": ["arquivo prometido existe",
                                "planilha íntegra"]},
        "governanca": {"arquivos": [f"{nome}_governanca_rastreabilidade.xlsx"],
                       "checagens": ["arquivo prometido existe",
                                     "planilha íntegra"]},
        "star_schema_html": {
            "arquivos": [f"{nome}_star_schema.html"],
            "checagens": ["HTML íntegro"],
            "lacuna_declarada": (
                "A esteira de fontes ainda não publica modelo Gold nem "
                "dicionário DAX (frente própria): o HTML não é "
                "replicável no Power BI até ela publicar de verdade ou "
                "parar de prometer star schema. Declarado, não fingido.")},
    }
    for entrega, info in entregas.items():
        for arquivo in info["arquivos"]:
            problemas += conferir_arquivo_prometido(pasta / arquivo,
                                                    entrega)
    for caminho in (completo, erros, governanca, devolucao):
        if caminho is not None and Path(caminho).is_file():
            problemas += conferir_planilha(caminho, Path(caminho).name)
    problemas += conferir_texto_entregue(
        pasta / f"{nome}_star_schema.html", "star schema HTML")
    if problemas:
        raise ErroGarantiaEntrega(problemas, f"fonte {nome!r} (fontes)")
    escrever_manifesto_garantia(pasta, nome, "fontes (relatorio_fonte)",
                                entregas)
    return {"completo": completo, "erros": erros, "governanca": governanca,
            "devolucao": devolucao, "regras_sugeridas": sugeridas,
            "auditoria": auditoria, "qualidade_resumo": qualidade_ctx["resumo"],
            "aviso_qualidade": aviso_qualidade,
            "linhagem": linhagem,
            "tabelas": {n: len(df) for n, df in tabelas.items()}}


def carregar_fontes(caminho_config="config/bancos.yaml") -> dict:
    from motor_lake.yaml_seguro import carregar_yaml
    dados = carregar_yaml(caminho_config, padrao={})
    return dados.get("fontes") or {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Relatório completo (mesmo da esteira de planilhas) a partir de "
                    "PostgreSQL, MySQL, SQLite, MongoDB ou Databricks.")
    parser.add_argument("--fonte", required=True, help="Nome da fonte em config/bancos.yaml (seção fontes)")
    parser.add_argument("--config", default="config/bancos.yaml")
    parser.add_argument("--saida", default=None, help="Pasta de saída (padrão: datalake_sql/<fonte>/relatorios)")
    args = parser.parse_args(argv)
    fontes = carregar_fontes(args.config)
    if args.fonte not in fontes:
        raise SystemExit(f"Fonte '{args.fonte}' não encontrada em {args.config}. "
                         f"Disponíveis: {sorted(fontes) or 'nenhuma — declare na seção fontes'}")
    saida = args.saida or Path("datalake_sql") / args.fonte / "relatorios"
    try:
        resultado = gerar_relatorio_fonte(args.fonte, fontes[args.fonte], saida)
    except ErroFonte as erro:
        raise SystemExit(f"❌ {erro}") from erro
    print(f"✅ Relatório completo: {resultado['completo']}")
    if resultado["erros"]:
        print(f"   Relatório de erros: {resultado['erros']}")
        print(f"   Governança/rastreabilidade: {resultado['governanca']}")
        print(f"   Devolução p/ a fonte: {resultado['devolucao']}")
        print(f"   Regras sugeridas (hipóteses): {resultado['regras_sugeridas']}")
    for item in resultado["linhagem"]:
        print(f"   {item['tipo']} · {item['tabela']}: {item['linhas_lidas']:,} linhas".replace(",", "."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
