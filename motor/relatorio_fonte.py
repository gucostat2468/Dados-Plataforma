"""Adaptador fonte (SQL/Mongo) -> relatório completo + modelo publicado.

Lê as tabelas declaradas pelo conector (``motor/fontes.py``), monta o mesmo
contexto que a esteira de arquivos monta e chama o MESMO
``escrever_relatorio_completo``. Além do relatório, publica o modelo
dimensional DE VERDADE em ``<saida>/modelo/`` (um Parquet por fato/dimensão/
calendário, reaproveitando ``construir_dimensao``/``construir_fato``/
``construir_calendario`` da esteira de arquivos) com manifesto
``modelo/_manifesto.json``. O HTML de star schema, portanto, descreve
arquivos que existem — esta esteira não finge modelo.

Regras anti-adivinhação (defeito a defeito da auditoria de modelos):
- sem tabela ``papel: FATO`` declarada, erro nomeado (a maior tabela
  nunca vira fato por tamanho);
- TODOS os fatos declarados entram no modelo e no relatório; tabela
  ``TABELA``/sem papel e dimensão sem chave publicável entram como
  Parquet solto + registro com motivo no manifesto, nunca somem;
- dimensão liga por ``relacionamentos`` declarados (FK com nome
  diferente, chave composta sem truncar, papel vendedor/gerente) ou
  pela chave da DIM com o mesmo nome no fato; o que não liga fica
  registrado com motivo (manifesto + validações), sem silêncio;
- medida oficial só soma coluna do próprio fato: atributo de dimensão
  repetido por linha do fato é proibido e registrado;
- duplicidade/conflito de dimensão é contado (chaves, linhas e
  atributos divergentes) e a dimensão publica o valor mais frequente;
- membro desconhecido -1 e calendário são reais (publicados), então o
  HTML/DAX não descontam um -1 inexistente nem contam nome como chave.

Uso:
    python -m motor.relatorio_fonte --fonte minha_fonte [--saida pasta]

A fonte é declarada na seção ``fontes`` de ``config/bancos.yaml``; a
credencial fica só no ``.env`` (``conexao_env``).
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

import pandas as pd

from motor.fontes import (ErroFonte, ler_fonte, relacionamentos_declarados,
                          tabelas_declaradas, tipo_normalizado)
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


def _papel(regra: dict) -> str:
    papel = str(regra.get("papel") or "").upper()
    return papel if papel in {"FATO", "DIM", "TABELA"} else "TABELA"


def _nome_modelo(tabela: str, prefixo: str) -> str:
    return tabela if tabela.startswith(prefixo) else f"{prefixo}{tabela}"


def _nome_sk(dim_modelo: str) -> str:
    return "sk_" + dim_modelo.removeprefix("dim_")


_ID_LIKE = re.compile(r"(^id_|_id$|^sk_|^cod_|_cod$|^codigo_|_codigo$|^id$|^codigo$)")
_MEDIA_LIKE = re.compile(r"(preco|nota|taxa|percentual|margem|media|score|idade)",
                         re.IGNORECASE)
_MOEDA_LIKE = re.compile(r"(valor|preco|receita|faturamento|total|salario|custo)",
                         re.IGNORECASE)


def _medidas_fato(cfg, regra, df_fato, principal, excluir, atributos_dim,
                  nome_fato):
    """Medidas do fato: declaradas ou inferidas SÓ de colunas do fato.

    Devolve (medidas_relatorio, medidas_modelo, proibidas). Medida
    declarada sobre atributo de dimensão (preço do produto somado por
    venda) é proibida como oficial: sai da lista e fica registrada.
    """
    declaradas = None
    if principal:
        declaradas = (cfg.get("analise") or {}).get("medidas")
    if not declaradas:
        declaradas = regra.get("medidas")
    medidas, modelo, proibidas = {}, {}, []
    if isinstance(declaradas, dict) and declaradas:
        for nome, definicao in declaradas.items():
            if isinstance(definicao, dict):
                operacao = next((op for op in ("soma", "media", "contagem",
                                                "minimo", "maximo")
                                 if op in definicao), None)
                coluna = definicao.get(operacao) if operacao else None
                formato = definicao.get("formato", "decimal")
            else:  # nome: coluna = soma da coluna
                operacao, coluna, formato = "soma", definicao, "decimal"
            if operacao == "contagem":
                medidas[nome] = {"contagem": "*", "formato": formato}
                continue
            if not operacao or coluna not in df_fato.columns:
                motivo = (
                    f"medida '{nome}' soma '{coluna}', que é atributo de "
                    "dimensão: somar repetiria o valor em cada linha do "
                    "fato; declare a medida sobre uma coluna do fato ou "
                    "use média na dimensão"
                    if coluna in atributos_dim else
                    f"medida '{nome}' aponta para '{coluna}', que não é "
                    f"coluna do fato {nome_fato}")
                proibidas.append({"fato": nome_fato, "medida": nome,
                                  "coluna": coluna, "motivo": motivo})
                continue
            if coluna in excluir:
                proibidas.append({
                    "fato": nome_fato, "medida": nome, "coluna": coluna,
                    "motivo": f"medida '{nome}' soma '{coluna}', que é "
                              "chave/ligação do fato, não valor de negócio"})
                continue
            if not pd.api.types.is_numeric_dtype(df_fato[coluna]):
                proibidas.append({
                    "fato": nome_fato, "medida": nome, "coluna": coluna,
                    "motivo": f"medida '{nome}' soma '{coluna}', que não é "
                              "coluna numérica do fato"})
                continue
            medidas[nome] = {operacao: coluna, "formato": formato}
            # no modelo/DAX a medida mora na coluna do fato publicado
            modelo.setdefault(coluna, operacao)
        medidas.setdefault("registros", {"contagem": "*", "formato": "inteiro"})
        return medidas, modelo, proibidas
    for coluna in df_fato.columns:
        if coluna in excluir or _ID_LIKE.search(str(coluna)):
            continue
        if not pd.api.types.is_numeric_dtype(df_fato[coluna]):
            continue
        operacao = "media" if _MEDIA_LIKE.search(str(coluna)) else "soma"
        formato = "moeda" if _MOEDA_LIKE.search(str(coluna)) else "decimal"
        medidas[coluna] = {operacao: coluna, "formato": formato}
        modelo[coluna] = operacao
    medidas.setdefault("registros", {"contagem": "*", "formato": "inteiro"})
    return medidas, modelo, proibidas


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


def _orfas_ligacao(df_fato, coluna_origem, df_dim, chave_dim):
    """Linhas do fato com chave preenchida sem par na dimensão."""
    if not len(df_fato):
        return 0
    chaves_dim = set(map(tuple, df_dim[chave_dim].dropna().values.tolist())) \
        if len(df_dim) else set()
    valores = df_fato[coluna_origem]
    preenchida = valores.notna().all(axis=1)
    pares = list(map(tuple, valores.values.tolist()))
    return int(sum(1 for ok, par in zip(preenchida, pares)
                   if ok and par not in chaves_dim))


def construir_contexto(nome: str, cfg: dict, tabelas_brutas: dict, linhagem: list,
                       historico_anterior=None) -> dict:
    """Monta o contexto padrão do relatório + o modelo dimensional real."""
    from motor_lake.motor import (construir_calendario, construir_dimensao,
                                  construir_fato)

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

    papeis = {n: _papel(regras.get(n, {})) for n in tabelas}
    fatos_nomes = [n for n in tabelas if papeis[n] == "FATO"]
    if not fatos_nomes:
        raise ErroFonte(
            f"fonte '{nome}' sem tabela FATO declarada: declare "
            "papel: FATO na(s) tabela(s) de acontecimentos (e papel: DIM "
            "nas de contexto) em config/bancos.yaml. A maior tabela não "
            "vira fato por adivinhação de tamanho.")
    fato_principal = fatos_nomes[0]
    relacionamentos = relacionamentos_declarados(cfg)
    nao_publicados: list[dict] = []   # relacionamento/tabela com motivo
    publicados_rel: list[dict] = []
    medidas_proibidas: list[dict] = []
    conflitos_dimensao: list[dict] = []

    # ---- dimensões publicáveis (SK + membro -1 reais, via esteira de arquivos)
    dims_info: dict[str, dict] = {}
    tabelas_sem_modelo: dict[str, dict] = {}
    for n, df in tabelas.items():
        if papeis[n] != "DIM":
            continue
        chave = chaves_cfg.get(n) or []
        if not chave:
            motivo = (f"dimensão '{n}' sem chave declarada: declare "
                      f"chave: <coluna> (ou lista, se composta) para ela "
                      "entrar no modelo; publicada solta, sem ligação")
            tabelas_sem_modelo[n] = {"tabela": n, "papel": "DIM", "motivo": motivo}
            nao_publicados.append({"origem": n, "destino": None, "motivo": motivo})
            continue
        faltando = [c for c in chave if c not in df.columns]
        if faltando:
            motivo = (f"dimensão '{n}': chave declarada {faltando} não "
                      "existe na tabela lida; publicada solta, sem ligação")
            tabelas_sem_modelo[n] = {"tabela": n, "papel": "DIM", "motivo": motivo}
            nao_publicados.append({"origem": n, "destino": None, "motivo": motivo})
            continue
        atributos = [c for c in df.columns if c not in chave]
        modelo_dim = _nome_modelo(n, "dim_")
        # chave/atributo inteiro precisa aceitar o vazio do membro -1:
        # Int64 anulável (int64 puro não tem nulo e a construção quebra)
        silver_dim = df.copy()
        for c in chave + atributos:
            if pd.api.types.is_integer_dtype(silver_dim[c]) \
                    and not pd.api.types.is_bool_dtype(silver_dim[c]):
                silver_dim[c] = silver_dim[c].astype("Int64")
            elif pd.api.types.is_bool_dtype(silver_dim[c]):
                silver_dim[c] = silver_dim[c].astype("boolean")
        dim_df, info_dim = construir_dimensao(
            modelo_dim, {"tabela": n, "chave": chave, "atributos": atributos},
            {n: silver_dim})
        conflitos = info_dim["conflitos"]
        # duplicidade/conflito contado, nunca resolvido em silêncio:
        # quantas chaves repetem, quantas linhas e quais atributos
        # divergem — na tabela RECEBIDA (a regra de duplicidade já pode
        # ter separado a repetida antes do modelo)
        base = tabelas_originais[n].dropna(subset=chave)
        dup_chaves = int(base.duplicated(subset=chave).sum())
        linhas_conflito, atributos_conflito = 0, []
        if len(base) and atributos:
            nunique = base.groupby(chave, dropna=False)[atributos].nunique(dropna=True)
            divergentes = nunique[(nunique > 1).any(axis=1)]
            if len(divergentes):
                atributos_conflito = [a for a in atributos
                                      if (divergentes[a] > 1).any()]
                chaves_conflito = {
                    tuple(x) if isinstance(x, tuple) else (x,)
                    for x in divergentes.index.tolist()}
                linhas_conflito = int(sum(
                    tuple(linha) in chaves_conflito
                    for linha in base[chave].values.tolist()))
        registro_conflito = {
            "dimensao": modelo_dim, "tabela": n, "chave": chave,
            "linhas_lidas": int(len(tabelas_originais[n])),
            "membros_publicados": int(max(len(dim_df) - 1, 0)),
            "linhas_chave_repetida": dup_chaves,
            "chaves_atributo_divergente": int(conflitos),
            "linhas_em_conflito": linhas_conflito,
            "atributos_divergentes": atributos_conflito,
            "tratamento": "publica um membro por chave com o valor mais "
                          "frequente do atributo; linhas em conflito "
                          "ficam contadas aqui e no relatório de erros",
        }
        conflitos_dimensao.append(registro_conflito)
        if linhas_conflito:
            violacoes.append({
                "tabela": n, "origem": f"{tipo_normalizado(cfg)}:{n}",
                "linha": None, "chave": " + ".join(chave),
                "coluna": ", ".join(atributos_conflito), "valor": "",
                "regra_id": f"{n}.dimensao.conflito",
                "tipo_regra": "duplicidade", "esperado": "um valor por chave",
                "severidade": "alerta", "rejeitada": False,
                "mensagem": (f"Dimensão {modelo_dim}: {linhas_conflito} linha(s) "
                             f"com a mesma chave e atributo divergente "
                             f"({', '.join(atributos_conflito)}); publicado o "
                             "valor mais frequente, conflito contado."),
                "acao": "Corrigir o cadastro na fonte ou declarar SCD.",
                "detalhe": "duplicidade de dimensão com atributo conflitante",
                "_indice": None})
        dims_info[n] = {"tabela": n, "modelo": modelo_dim, "chave": chave,
                        "atributos": atributos, "df": dim_df,
                        "conflito": registro_conflito}

    # ---- snowflake dimensão -> dimensão declarado: SK publicada na origem
    rels_consumidos: set[int] = set()
    for i, rel in enumerate(relacionamentos):
        origem, destino = rel["tabela_origem"], rel["tabela_destino"]
        if papeis.get(origem) != "DIM" or papeis.get(destino) != "DIM":
            continue
        rels_consumidos.add(i)
        if origem not in dims_info or destino not in dims_info:
            nao_publicados.append({
                "origem": origem, "destino": destino,
                "motivo": "relacionamento dimensão→dimensão não publicado: "
                          "origem ou destino sem chave publicável (ver motivo "
                          "da tabela)"})
            continue
        info_o, info_d = dims_info[origem], dims_info[destino]
        if set(rel["coluna_destino"]) != set(info_d["chave"]):
            nao_publicados.append({
                "origem": origem, "destino": destino,
                "motivo": f"coluna_destino {rel['coluna_destino']} não é a "
                          f"chave da dimensão {info_d['modelo']} "
                          f"({info_d['chave']}); ligar em atributo não único "
                          "duplicaria linhas"})
            continue
        if any(c not in tabelas[origem].columns for c in rel["coluna_origem"]):
            nao_publicados.append({
                "origem": origem, "destino": destino,
                "motivo": f"coluna_origem {rel['coluna_origem']} não existe "
                          f"na tabela {origem}"})
            continue
        sk_destino = _nome_sk(info_d["modelo"])
        if sk_destino in info_o["df"].columns:
            nao_publicados.append({
                "origem": origem, "destino": destino,
                "motivo": f"{info_o['modelo']} já tem {sk_destino} "
                          "(auto-relacionamento/papel repetido não publicado)"})
            continue
        ref = info_d["df"][info_d["df"][sk_destino] != -1][[sk_destino] + info_d["chave"]]
        ref = ref.rename(columns=dict(zip(rel["coluna_destino"],
                                          rel["coluna_origem"])))
        dim_o = info_o["df"].merge(ref, on=rel["coluna_origem"], how="left")
        orfas = int((dim_o[rel["coluna_origem"]].notna().all(axis=1)
                     & dim_o[sk_destino].isna()
                     & (dim_o[_nome_sk(info_o["modelo"])] != -1)).sum())
        dim_o[sk_destino] = dim_o[sk_destino].fillna(-1).astype("int64")
        info_o["df"] = dim_o
        publicados_rel.append({
            "origem": info_o["modelo"], "coluna_origem": sk_destino,
            "destino": info_d["modelo"], "coluna_destino": sk_destino,
            "tipo": "dimensao_dimensao_snowflake", "orfas": orfas,
            "observacao": "coluna SK publicada na dimensão de origem; o "
                          "desenho HTML liga fato→dimensão, crie esta "
                          "relação manualmente no Power BI por esta coluna"})

    # ---- ligações fato -> dimensão (declaradas ou chave de mesmo nome)
    def ligacoes_do_fato(fato):
        regra = regras.get(fato, {})
        declaradas = regra.get("dimensoes")
        ligacoes = []
        candidatas = declaradas if declaradas is not None else [
            n for n in tabelas if papeis[n] == "DIM"]
        for dim in candidatas:
            rels = [(i, r) for i, r in enumerate(relacionamentos)
                    if r["tabela_origem"] == fato and r["tabela_destino"] == dim]
            if dim not in dims_info:
                for i, _r in rels:
                    rels_consumidos.add(i)
                if declaradas is not None or rels:
                    nao_publicados.append({
                        "origem": fato, "destino": dim,
                        "motivo": f"dimensão '{dim}' não publicável (sem "
                                  "chave válida); ligação não publicada"})
                continue
            info = dims_info[dim]
            if rels:
                for i, rel in rels:
                    rels_consumidos.add(i)
                    if set(rel["coluna_destino"]) != set(info["chave"]):
                        nao_publicados.append({
                            "origem": fato, "destino": dim,
                            "motivo": f"coluna_destino {rel['coluna_destino']} "
                                      f"não é a chave da dimensão "
                                      f"{info['modelo']} ({info['chave']}); "
                                      "ligar em atributo não único "
                                      "duplicaria o fato"})
                        continue
                    faltando = [c for c in rel["coluna_origem"]
                                if c not in tabelas[fato].columns]
                    if faltando:
                        nao_publicados.append({
                            "origem": fato, "destino": dim,
                            "motivo": f"coluna_origem {faltando} não existe "
                                      f"no fato {fato}"})
                        continue
                    ligacoes.append({
                        "dim_tabela": dim, "coluna_origem": rel["coluna_origem"],
                        "coluna_destino": rel["coluna_destino"],
                        "via": "relacionamento declarado"})
            elif all(c in tabelas[fato].columns for c in info["chave"]):
                ligacoes.append({
                    "dim_tabela": dim, "coluna_origem": list(info["chave"]),
                    "coluna_destino": list(info["chave"]),
                    "via": "chave da dimensão com o mesmo nome no fato"})
            else:
                nao_publicados.append({
                    "origem": fato, "destino": dim,
                    "motivo": f"dimensão {info['modelo']} desconectada do "
                              f"fato {fato}: a chave {info['chave']} não "
                              "existe no fato com esse nome e nenhum "
                              "relacionamento declarado liga os dois; "
                              "declare em relacionamentos: {tabela_origem: "
                              f"{fato}, coluna_origem: <FK no fato>, "
                              f"tabela_destino: {dim}, coluna_destino: "
                              f"{info['chave'][0] if len(info['chave']) == 1 else info['chave']}}}"})
        if declaradas is not None:
            for dim in dims_info:
                if dim not in declaradas:
                    rels = [(i, r) for i, r in enumerate(relacionamentos)
                            if r["tabela_origem"] == fato
                            and r["tabela_destino"] == dim]
                    for i, _r in rels:
                        rels_consumidos.add(i)
                    nao_publicados.append({
                        "origem": fato, "destino": dim,
                        "motivo": f"dimensão {dims_info[dim]['modelo']} não "
                                  f"declarada em dimensoes do fato {fato}; "
                                  "publicada, mas sem ligação com este fato"})
        # papel (role-playing): mesma dimensão ligada 2+ vezes no fato
        contagem = {}
        for lig in ligacoes:
            contagem[lig["dim_tabela"]] = contagem.get(lig["dim_tabela"], 0) + 1
        usados = set()
        for lig in ligacoes:
            base = dims_info[lig["dim_tabela"]]["modelo"]
            if contagem[lig["dim_tabela"]] > 1:
                papel = re.sub(r"^(id_|cod_|codigo_)", "",
                               str(lig["coluna_origem"][0]))
                papel = re.sub(r"(_id|_cod|_codigo)$", "", papel)
                modelo = f"{base}_{papel}" if papel and papel not in base else base
                sufixo = 2
                while modelo in usados:
                    modelo = f"{base}_{papel}_{sufixo}"; sufixo += 1
                lig["dim_modelo"] = modelo
            else:
                lig["dim_modelo"] = base
            usados.add(lig["dim_modelo"])
        return ligacoes

    atributos_dim = {a for info in dims_info.values() for a in info["atributos"]}
    fatos_publicados: dict[str, dict] = {}
    dims_publicadas: dict[str, pd.DataFrame] = {}
    dims_cfg_modelo: dict[str, dict] = {}
    for info in dims_info.values():
        dims_publicadas[info["modelo"]] = info["df"]
    largos: dict[str, pd.DataFrame] = {}
    medidas_por_fato: dict[str, dict] = {}
    orfas_por_ligacao: list[dict] = []

    for fato in fatos_nomes:
        regra = regras.get(fato, {})
        df_fato = tabelas[fato]
        ligacoes = ligacoes_do_fato(fato)
        fk_colunas = {c for lig in ligacoes for c in lig["coluna_origem"]}
        grao = [c for c in chaves_cfg.get(fato, []) if c in df_fato.columns]
        sem_chave = not grao
        excluir = set(grao) | fk_colunas | {regra.get("coluna_data")}
        medidas, medidas_modelo, proibidas = _medidas_fato(
            cfg, regra, df_fato, fato == fato_principal, excluir,
            atributos_dim, fato)
        medidas_proibidas.extend(proibidas)
        medidas_por_fato[fato] = medidas

        # adaptador para o motor de arquivos: FK renomeada para a chave
        # do adaptador (nome diferente/composta/papel sem truncar nada)
        silver_adapter = df_fato.copy()
        if sem_chave:
            silver_adapter["linha_fonte"] = range(1, len(silver_adapter) + 1)
            grao = ["linha_fonte"]
        dims_cfg_adapter, dims_adapter = {}, {}
        for lig in ligacoes:
            info = dims_info[lig["dim_tabela"]]
            chave_adapter = [f"__fk_{lig['dim_modelo']}_{c}"
                             for c in lig["coluna_destino"]]
            for origem_col, destino_col, adapter_col in zip(
                    lig["coluna_origem"], lig["coluna_destino"], chave_adapter):
                serie = df_fato[origem_col]
                tipo_dim = info["df"][destino_col].dtype
                if str(tipo_dim) in ("Int64", "boolean"):
                    serie = serie.astype(tipo_dim)
                silver_adapter[adapter_col] = serie.values
            sk = _nome_sk(lig["dim_modelo"])
            dim_adapter = info["df"][[_nome_sk(info["modelo"])] + info["chave"]]
            dim_adapter = dim_adapter.rename(columns={
                _nome_sk(info["modelo"]): sk,
                **dict(zip(lig["coluna_destino"], chave_adapter))})
            dims_cfg_adapter[lig["dim_modelo"]] = {
                "tabela": fato, "chave": chave_adapter}
            dims_adapter[lig["dim_modelo"]] = dim_adapter
            lig["sk"] = sk
            lig["orfas"] = _orfas_ligacao(
                df_fato, lig["coluna_origem"],
                info["df"][info["df"][_nome_sk(info["modelo"])] != -1],
                info["chave"])
            orfas_por_ligacao.append({
                "fato": fato, "dimensao": lig["dim_modelo"],
                "dim_tabela": lig["dim_tabela"], "orfas": lig["orfas"],
                "coluna_origem": lig["coluna_origem"]})
            publicados_rel.append({
                "origem": _nome_modelo(fato, "fato_"), "coluna_origem": sk,
                "destino": lig["dim_modelo"], "coluna_destino": sk,
                "tipo": "fato_dimensao", "via": lig["via"],
                "fk_origem": lig["coluna_origem"],
                "chave_dimensao": lig["coluna_destino"],
                "orfas": lig["orfas"]})
            if lig["dim_modelo"] not in dims_publicadas:
                # cópia de papel: mesma dimensão, SK própria publicada
                copia = info["df"].copy().rename(
                    columns={_nome_sk(info["modelo"]): sk})
                dims_publicadas[lig["dim_modelo"]] = copia
        coluna_data = regra.get("coluna_data")
        data_valida = coluna_data if (
            coluna_data in df_fato.columns
            and _eh_data(df_fato[coluna_data])) else None
        if coluna_data and not data_valida:
            nao_publicados.append({
                "origem": fato, "destino": "dim_calendario",
                "motivo": f"coluna_data '{coluna_data}' não é data válida "
                          f"no fato {fato}; fato publicado sem calendário"})
        degeneradas = [c for c in df_fato.columns
                       if c not in grao and c not in medidas_modelo
                       and c not in fk_colunas and c != data_valida]
        fato_modelo = _nome_modelo(fato, "fato_")
        fato_df, info_fato = construir_fato(
            fato_modelo,
            {"tabela": fato, "grao": grao, "medidas": medidas_modelo,
             "dimensoes": [lig["dim_modelo"] for lig in ligacoes],
             "degeneradas": degeneradas, "data": data_valida},
            {fato: silver_adapter}, dims_cfg_adapter, dims_adapter)
        fatos_publicados[fato] = {
            "modelo": fato_modelo, "df": fato_df, "grao": grao,
            "sem_chave": sem_chave, "medidas_modelo": medidas_modelo,
            "ligacoes": ligacoes, "data": data_valida,
            "conflitos_grao": info_fato["conflitos_no_grao"],
            "agregado": info_fato["agregado"]}
        if sem_chave:
            nao_publicados.append({
                "origem": fato, "destino": None,
                "motivo": f"fato {fato} sem chave declarada: grão "
                          "publicado é linha_fonte (uma linha lida = uma "
                          "linha do fato); declare chave: para o grão de "
                          "negócio"})
        # fato largo p/ relatório: fato + atributos das dimensões ligadas
        largo = df_fato.copy()
        for lig in ligacoes:
            info = dims_info[lig["dim_tabela"]]
            attrs = info["df"].drop(columns=[_nome_sk(info["modelo"])],
                                     errors="ignore")
            attrs = attrs[attrs[info["chave"]].notna().all(axis=1)] \
                if len(attrs) else attrs
            novos = {}
            for c in attrs.columns:
                if c in info["chave"]:
                    continue
                novos[c] = c if c not in largo.columns else f"{lig['dim_tabela']}_{c}"
            attrs = attrs.rename(columns=novos)
            largo = largo.merge(
                attrs, left_on=lig["coluna_origem"],
                right_on=lig["coluna_destino"], how="left",
                suffixes=("", "_dim"))
            largo = largo.drop(columns=[c for c in lig["coluna_destino"]
                                        if c in largo.columns
                                        and c not in df_fato.columns],
                               errors="ignore")
        if data_valida:
            largo["data"] = pd.to_datetime(largo[data_valida], errors="coerce")
            largo["ano_mes"] = largo["data"].dt.strftime("%Y-%m")
        largos[fato] = largo

    # relacionamentos restantes (fato→fato, tabela→dim, origem/destino
    # sem papel dimensional): registrados com motivo, nunca somem
    for i, rel in enumerate(relacionamentos):
        if i in rels_consumidos:
            continue
        origem, destino = rel["tabela_origem"], rel["tabela_destino"]
        if papeis.get(origem) == "FATO" and papeis.get(destino) == "FATO":
            motivo = ("relacionamento fato→fato não vira relação no star "
                      "schema: a chave fica degenerada no fato filho e ele "
                      "não herda dimensões do pai; declare as dimensões "
                      "também no filho se precisar filtrar por elas")
        elif papeis.get(origem) == "FATO" and papeis.get(destino) == "DIM":
            motivo = "ligação não publicada (ver motivo da dimensão/fato acima)"
        else:
            motivo = (f"relacionamento {origem} ({papeis.get(origem)}) → "
                      f"{destino} ({papeis.get(destino)}) não é fato→dimensão "
                      "nem dimensão→dimensão; declare papel FATO/DIM nas "
                      "tabelas para ele entrar no modelo")
        nao_publicados.append({"origem": origem, "destino": destino,
                               "motivo": motivo})

    for n in tabelas:
        if papeis[n] == "TABELA":
            motivo = (f"tabela '{n}' com papel TABELA/sem papel: publicada "
                      "solta em modelo/, sem relação no star schema; "
                      "declare papel FATO ou DIM para ela entrar no modelo")
            tabelas_sem_modelo[n] = {"tabela": n, "papel": "TABELA",
                                     "motivo": motivo}
            nao_publicados.append({"origem": n, "destino": None,
                                   "motivo": motivo})

    # calendário real a partir das datas publicadas dos fatos
    series_datas = [info["df"]["data"] for info in fatos_publicados.values()
                    if "data" in info["df"].columns]
    if series_datas:
        calendario, _ponte = construir_calendario(
            pd.concat(series_datas, ignore_index=True), [])
    else:
        calendario = pd.DataFrame()

    # ---- relatórios: principal com os nomes legados + cada outro fato
    analise_cfg = cfg.get("analise") or {}
    relatorios, regras_relatorios = {}, {}

    def dimensoes_analise(fato, largo, medidas):
        if fato == fato_principal:
            declaradas = [d for d in _lista(analise_cfg.get("dimensoes"))
                          if d in largo.columns]
            if declaradas:
                return declaradas
        regra = regras.get(fato, {})
        excluir = set(medidas) | set(chaves_cfg.get(fato, [])) | {
            c for lig in fatos_publicados[fato]["ligacoes"]
            for c in lig["coluna_origem"]}
        saida = []
        for coluna in largo.columns:
            if coluna in excluir or coluna in ("data", "ano_mes"):
                continue
            if pd.api.types.is_numeric_dtype(largo[coluna]) or _eh_data(largo[coluna]):
                continue
            if 2 <= largo[coluna].nunique(dropna=True) <= 50:
                saida.append(coluna)
        return saida[:6]

    def registrar(nome_rel, tipo, titulo, grupos, fato, largo, medidas,
                  principal):
        df_rel, formatos = _agregar(largo, grupos, medidas)
        relatorios[nome_rel] = (df_rel, formatos)
        regras_relatorios[nome_rel] = {
            "tipo_analise": tipo, "titulo": titulo,
            "fato": fatos_publicados[fato]["modelo"],
            "agrupar_por": grupos, "principal": principal,
            "medidas": medidas,
            "descricao": f"{titulo} — calculado sobre as linhas lidas da fonte."}

    principal_medida = None
    for fato in fatos_nomes:
        largo, medidas = largos[fato], medidas_por_fato[fato]
        principal = next((n for n, d in medidas.items()
                          if d.get("formato") == "moeda"),
                         next(iter(medidas), "registros"))
        if fato == fato_principal:
            principal_medida = principal
            registrar("resumo_geral", "indicadores", "Resumo geral", [],
                      fato, largo, medidas, principal)
            if "ano_mes" in largo.columns:
                registrar("evolucao_mensal", "tendencias", "Evolução mensal",
                          ["ano_mes"], fato, largo, medidas, principal)
            dimensoes = dimensoes_analise(fato, largo, medidas)
            for dimensao in dimensoes:
                registrar(f"por_{dimensao}", "segmentos",
                          f"Por {dimensao.replace('_', ' ')}", [dimensao],
                          fato, largo, medidas, principal)
            if len(dimensoes) >= 2:
                registrar("cruzamento_principal", "segmentos",
                          f"{dimensoes[0].replace('_', ' ')} × "
                          f"{dimensoes[1].replace('_', ' ')}",
                          dimensoes[:2], fato, largo, medidas, principal)
        else:
            # segundo fato (e demais) entra no relatório, não some
            registrar(f"resumo_{fato}", "indicadores",
                      f"Resumo {fato.replace('_', ' ')}", [],
                      fato, largo, medidas, principal)
            if "ano_mes" in largo.columns:
                registrar(f"evolucao_{fato}", "tendencias",
                          f"Evolução mensal {fato.replace('_', ' ')}",
                          ["ano_mes"], fato, largo, medidas, principal)
            for dimensao in dimensoes_analise(fato, largo, medidas)[:3]:
                registrar(f"por_{dimensao}_{fato}", "segmentos",
                          f"{fato.replace('_', ' ')} por "
                          f"{dimensao.replace('_', ' ')}", [dimensao],
                          fato, largo, medidas, principal)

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
            "conflitos_grao": int(fatos_publicados[nome_tabela]["conflitos_grao"])
            if nome_tabela in fatos_publicados else 0,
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
    for item in orfas_por_ligacao:
        validacoes.append((
            f"ligação {item['fato']} → {item['dim_tabela']} sem órfãs",
            item["orfas"], item["orfas"] == 0))
        if item["orfas"] and not any(
                v["tipo_regra"] == "referencial" and v["tabela"] == item["fato"]
                for v in violacoes):
            fato, dim = item["fato"], item["dim_tabela"]
            info = dims_info[dim]
            df_fato = tabelas[fato]
            chaves_dim = set(map(tuple, info["df"][
                info["df"][_nome_sk(info["modelo"])] != -1][info["chave"]]
                .dropna().values.tolist()))
            for idx, linha in df_fato[item["coluna_origem"]].iterrows():
                valores = tuple(linha.tolist())
                if all(pd.notna(v) for v in valores) and valores not in chaves_dim:
                    violacoes.append({
                        "tabela": fato, "origem": f"{tipo_normalizado(cfg)}:{fato}",
                        "linha": int(idx) + 1 if isinstance(idx, int) else idx,
                        "chave": ", ".join(f"{c}={v}" for c, v in
                                           zip(item["coluna_origem"], valores)),
                        "coluna": ", ".join(item["coluna_origem"]),
                        "valor": ", ".join(str(v) for v in valores),
                        "regra_id": f"{fato}.referencial.{dim}",
                        "tipo_regra": "referencial",
                        "esperado": f"existir em {dim} ({' + '.join(info['chave'])})",
                        "severidade": "alerta", "rejeitada": False,
                        "mensagem": "Valor sem correspondência na dimensão "
                                    "(órfã): cai no membro -1 'Não informado'.",
                        "acao": "Cadastrar na dimensão ou corrigir a FK na fonte.",
                        "detalhe": "ligação fato→dimensão declarada/chave mesmo nome",
                        "_indice": idx})
    for registro in conflitos_dimensao:
        if registro["linhas_em_conflito"]:
            validacoes.append((
                f"dimensão {registro['dimensao']}: linhas com chave repetida "
                f"e atributo divergente (publicado o mais frequente)",
                registro["linhas_em_conflito"], False))
    for item in nao_publicados:
        # tabela TABELA declarada é decisão, não falha; o resto é aviso visível
        if item["destino"] is None and papeis.get(item["origem"]) == "TABELA":
            continue
        validacoes.append((
            f"modelo: {item['origem']}"
            + (f" → {item['destino']}" if item["destino"] else "")
            + f" não publicado — {item['motivo']}", 1, False))
    for proibida in medidas_proibidas:
        validacoes.append((
            f"medida proibida como oficial: {proibida['motivo']}", 1, False))
    for fato, info in fatos_publicados.items():
        if info["conflitos_grao"]:
            validacoes.append((
                f"fato {info['modelo']}: valores diferentes dentro do "
                f"mesmo grão ({' + '.join(info['grao'])}) agregados na "
                "publicação", info["conflitos_grao"], False))
    frescor_max = (analise_cfg.get("qualidade") or {}).get("frescor_max_dias")
    largo_principal = largos[fato_principal]
    if frescor_max and "data" in largo_principal.columns \
            and largo_principal["data"].notna().any():
        idade = (pd.Timestamp.now().normalize()
                 - largo_principal["data"].max().normalize()).days
        validacoes.append((f"frescor: dado mais recente há {idade} dia(s) (limite {frescor_max})",
                           idade, idade <= int(frescor_max)))
    validacoes.append(("leitura da fonte concluída nas tabelas declaradas", len(tabelas), True))
    validacoes.append((
        f"modelo dimensional publicado em modelo/ ({len(fatos_publicados)} "
        f"fato(s), {len(dims_publicadas)} dimensão(ões)"
        + (", calendário" if len(calendario) else "")
        + f", {len(tabelas_sem_modelo)} tabela(s) solta(s) com motivo no manifesto)",
        len(fatos_publicados) + len(dims_publicadas), True))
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

    def colunas_publicadas(df, origem):
        meta_origem = tabelas_cfg.get(origem, {}).get("colunas", {})
        return {c: meta_origem.get(c, {
                    "tipo": "data" if _eh_data(df[c]) else
                    "numero" if pd.api.types.is_numeric_dtype(df[c]) else "texto",
                    "descricao": "", "classificacao": "INTERNO"})
                for c in df.columns}

    # dims_cfg do modelo: base + cópias de papel, chave natural declarada
    for modelo_dim, df_dim in dims_publicadas.items():
        origem = next((info["tabela"] for info in dims_info.values()
                       if info["modelo"] == modelo_dim), None)
        if origem is None:  # cópia de papel
            origem = next(lig["dim_tabela"]
                          for info in fatos_publicados.values()
                          for lig in info["ligacoes"]
                          if lig["dim_modelo"] == modelo_dim)
        dims_cfg_modelo[modelo_dim] = {
            "tabela": origem, "chave": dims_info[origem]["chave"],
            "colunas": colunas_publicadas(df_dim, origem)}
    privacidade = dict(cfg.get("privacidade") or {})
    privacidade.setdefault("mascarar_automatico", True)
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
            "dimensoes": dims_cfg_modelo,
            "fatos": {info["modelo"]: {
                          "tabela": fato, "grao": info["grao"],
                          "dimensoes": [lig["dim_modelo"]
                                        for lig in info["ligacoes"]],
                          "medidas": info["medidas_modelo"],
                          "data": "data" if info["data"] else None,
                          "colunas": colunas_publicadas(info["df"], fato)}
                      for fato, info in fatos_publicados.items()},
            "relacionamentos": publicados_rel,
            "relacionamentos_nao_publicados": nao_publicados,
            "tabelas_sem_modelo": list(tabelas_sem_modelo.values()),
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
    modelo_tabelas = []
    for modelo_dim, df_dim in dims_publicadas.items():
        origem = dims_cfg_modelo[modelo_dim]["tabela"]
        modelo_tabelas.append({
            "nome": modelo_dim, "tipo": "DIM", "origem": origem,
            "linhas": int(len(df_dim)), "colunas": list(df_dim.columns),
            "chave": dims_info[origem]["chave"],
            "arquivo": f"modelo/{modelo_dim}.parquet"})
        etapas.append({"Etapa": "Silver → Gold", "Tabela": modelo_dim,
                       "De onde veio": f"Silver ({origem})",
                       "Linhas": len(df_dim),
                       "Impressão digital (hash)": hash_tabela(df_dim),
                       "O que foi feito": "dimensão publicada em "
                       f"modelo/{modelo_dim}.parquet (SK + membro -1 "
                       "'Não informado')"})
    if len(calendario):
        modelo_tabelas.append({
            "nome": "dim_calendario", "tipo": "DIM", "origem": "datas dos fatos",
            "linhas": int(len(calendario)), "colunas": list(calendario.columns),
            "chave": ["data"], "arquivo": "modelo/dim_calendario.parquet"})
        etapas.append({"Etapa": "Silver → Gold", "Tabela": "dim_calendario",
                       "De onde veio": "datas dos fatos publicados",
                       "Linhas": len(calendario),
                       "Impressão digital (hash)": hash_tabela(calendario),
                       "O que foi feito": "calendário publicado em "
                       "modelo/dim_calendario.parquet"})
    for fato, info in fatos_publicados.items():
        modelo_tabelas.append({
            "nome": info["modelo"], "tipo": "FATO", "origem": fato,
            "linhas": int(len(info["df"])), "colunas": list(info["df"].columns),
            "grao": info["grao"], "medidas": info["medidas_modelo"],
            "dimensoes": [lig["dim_modelo"] for lig in info["ligacoes"]],
            "arquivo": f"modelo/{info['modelo']}.parquet"})
        etapas.append({"Etapa": "Silver → Gold", "Tabela": info["modelo"],
                       "De onde veio": f"Silver ({fato})",
                       "Linhas": len(info["df"]),
                       "Impressão digital (hash)": hash_tabela(info["df"]),
                       "O que foi feito": "fato publicado em "
                       f"modelo/{info['modelo']}.parquet (grão "
                       f"{' + '.join(info['grao'])})"})
    for n, registro in tabelas_sem_modelo.items():
        modelo_tabelas.append({
            "nome": n, "tipo": "TABELA_SEM_MODELO", "origem": n,
            "linhas": int(len(tabelas[n])), "colunas": list(tabelas[n].columns),
            "motivo": registro["motivo"], "arquivo": f"modelo/{n}.parquet"})
        etapas.append({"Etapa": "Silver → Gold", "Tabela": n,
                       "De onde veio": f"Silver ({n})",
                       "Linhas": len(tabelas[n]),
                       "Impressão digital (hash)": hash_tabela(tabelas[n]),
                       "O que foi feito": "publicada solta em "
                       f"modelo/{n}.parquet — {registro['motivo']}"})
    etapas.append({"Etapa": "Gold → Relatório", "Tabela": nome,
                   "De onde veio": "Gold (modelo/ Parquet + fato largo)",
                   "Linhas": len(largo_principal), "Impressão digital (hash)": "",
                   "O que foi feito": f"{nome}_relatorio_completo.xlsx; "
                   f"{nome}_relatorio_erros.xlsx; {nome}_governanca_rastreabilidade.xlsx; "
                   "modelo/*.parquet + modelo/_manifesto.json"})
    manifesto = {
        "fonte": nome, "esteira": f"fontes/SQL ({_ROTULO_TIPO[tipo]})",
        "modelo_publicado": True, "pasta_modelo": "modelo/",
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "tabelas_modelo": modelo_tabelas,
        "relacionamentos_publicados": publicados_rel,
        "relacionamentos_nao_publicados": nao_publicados,
        "tabelas_sem_modelo": list(tabelas_sem_modelo.values()),
        "medidas_proibidas_como_oficiais": medidas_proibidas,
        "conflitos_dimensao": conflitos_dimensao,
        "observacoes": [
            "HTML/DAX descrevem exatamente estes Parquets de modelo/.",
            "Membro -1 'Não informado' existe nas dimensões publicadas e "
            "recebe órfã/chave vazia; linhas de dimensão no HTML excluem o -1.",
            "Tabela TABELA_SEM_MODELO não tem relação no star schema: "
            "não importe como fato/dimensão sem declarar papel e chave.",
        ],
    }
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
        "dims": mascarar_tabelas(dims_publicadas, sensiveis),
        "fatos": mascarar_tabelas(
            {info["modelo"]: info["df"]
             for info in fatos_publicados.values()}, sensiveis),
        "calendario": calendario,
        "relatorios": {n: (mascarar_tabelas({"_": df}, sensiveis)["_"], f)
                       for n, (df, f) in relatorios.items()},
        "_linhagem_fonte": linhagem,
        "_modelo_fonte": manifesto,
        "_tabelas_sem_modelo": mascarar_tabelas(
            {n: tabelas[n] for n in tabelas_sem_modelo}, sensiveis),
    }
    return contexto


def _publicar_modelo(contexto: dict, pasta: Path) -> tuple[Path, Path]:
    """Publica modelo/*.parquet + _manifesto.json (limpa saída anterior)."""
    from motor_lake.motor import gravar_parquet

    pasta_modelo = pasta / "modelo"
    pasta_modelo.mkdir(parents=True, exist_ok=True)
    # saída gerada anterior não pode fingir modelo atual: remove só os
    # arquivos que o manifesto anterior desta esteira declarou publicar
    # (arquivo de outra origem na pasta não é apagado)
    manifesto_anterior = pasta_modelo / "_manifesto.json"
    if manifesto_anterior.exists():
        try:
            anterior = json.loads(manifesto_anterior.read_text(encoding="utf-8"))
            for tabela in anterior.get("tabelas_modelo") or []:
                arquivo = Path(str(tabela.get("arquivo") or "")).name
                if arquivo.endswith(".parquet"):
                    (pasta_modelo / arquivo).unlink(missing_ok=True)
        except (ValueError, OSError):
            pass
        manifesto_anterior.unlink(missing_ok=True)
    tabelas_modelo = {**contexto["dims"], **contexto["fatos"],
                      **contexto.get("_tabelas_sem_modelo", {})}
    if len(contexto.get("calendario", [])):
        tabelas_modelo["dim_calendario"] = contexto["calendario"]
    for nome_tabela, df in tabelas_modelo.items():
        gravar_parquet(df, pasta_modelo, nome_tabela)
    manifesto = pasta_modelo / "_manifesto.json"
    manifesto.write_text(
        json.dumps(contexto["_modelo_fonte"], ensure_ascii=False, indent=2,
                   default=str) + "\n", encoding="utf-8")
    return pasta_modelo, manifesto


def gerar_relatorio_fonte(nome: str, cfg: dict, pasta_saida, conector=None) -> dict:
    """Lê a fonte e gera modelo Parquet + completo + erros + governança."""
    tabelas, linhagem = ler_fonte(nome, cfg, conector=conector)
    pasta = Path(pasta_saida)
    pasta.mkdir(parents=True, exist_ok=True)
    historico = [h for h in ler_historico_jsonl(pasta / f"{nome}_auditoria.jsonl")
                 if h.get("nome") == nome]
    contexto = construir_contexto(nome, cfg, tabelas, linhagem,
                                  historico_anterior=historico)
    # modelo publicado ANTES do relatório/HTML: o passo a passo do
    # Power BI aponta para modelo/*.parquet que já existe de verdade
    pasta_modelo, manifesto = _publicar_modelo(contexto, pasta)
    contexto["_pasta_modelo"] = str(pasta_modelo.resolve())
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
    # PARIDADE 7+1 + INVENTÁRIO 80 (regra 2026-12-22): fontes entregam o
    # mesmo conjunto das demais esteiras; item do inventário sem registro
    # reprova nomeando, nunca some em silêncio por troca de esteira.
    from motor_lake.contrato_entregas import (
        conferir_conjunto, conferir_inventario, gerar_excel_paridade,
        gravar_registro_inventario, registro_do_projeto)
    relatorios_declarados = bool(contexto.get("relatorios"))
    registro_inventario = registro_do_projeto(
        "fontes", contexto.get("projeto"),
        tabelas={**(contexto.get("silver") or {}),
                 **(contexto.get("dims") or {}),
                 **(contexto.get("fatos") or {})},
        relatorios_declarados=relatorios_declarados)
    paridade = gerar_excel_paridade(contexto, pasta, nome,
                                    registro=registro_inventario)
    gravar_registro_inventario(pasta, nome, registro_inventario)
    # TRAVA DE GARANTIA DAS ENTREGAS (fontes): nenhuma entrega errada em
    # silêncio. Erros/governança que falharam (antes só "aviso"), arquivo
    # prometido faltando ou planilha quebrada reprovam a entrega.
    from motor_lake.garantia_entregas import (
        ErroGarantiaEntrega, conferir_arquivo_prometido, conferir_planilha,
        conferir_texto_entregue, escrever_manifesto_garantia)
    problemas = []
    problemas += conferir_inventario(registro_inventario)
    problemas += conferir_conjunto(
        pasta, nome, publicado=True,
        relatorios_declarados=relatorios_declarados,
        ausencias_declaradas={} if relatorios_declarados else {
            f"{nome}_relatorios.xlsx": "projeto não declara relatórios "
            "de negócio no YAML"})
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
        "paridade_7_mais_1": {
            "arquivos": [f"{nome}_dados.xlsx", f"{nome}_qualidade.xlsx",
                         f"{nome}_modelo.xlsx"]
            + ([f"{nome}_relatorios.xlsx"] if relatorios_declarados else []),
            "checagens": ["conjunto 7 base + 1 condicional igual às "
                          "demais esteiras", "inventário de 80 itens "
                          "registrado item a item"]},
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
    for caminho in (completo, erros, governanca, devolucao,
                    paridade["dados"], paridade["qualidade"],
                    paridade["modelo"], paridade["relatorios"]):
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
            "modelo": pasta_modelo, "manifesto": manifesto,
            "modelo_resumo": contexto["_modelo_fonte"],
            "paridade": paridade, "inventario_80": registro_inventario,
            "linhagem": linhagem,
            "tabelas": {n: len(df) for n, df in tabelas.items()}}


def carregar_fontes(caminho_config="config/bancos.yaml") -> dict:
    from motor_lake.yaml_seguro import carregar_yaml
    dados = carregar_yaml(caminho_config, padrao={})
    return dados.get("fontes") or {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Relatório completo + modelo Parquet (mesmo motor da "
                    "esteira de planilhas) a partir de PostgreSQL, MySQL, "
                    "SQLite, MongoDB ou Databricks.")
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
    print(f"   Modelo publicado: {resultado['modelo']} "
          f"(manifesto: {resultado['manifesto']})")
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
