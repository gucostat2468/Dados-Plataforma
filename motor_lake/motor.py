"""
MOTOR DO DATA LAKE: o mesmo código para qualquer negócio.

    datalake/1_bronze/<projeto>/  -> você solta as planilhas aqui (nunca são alteradas)
    datalake/2_silver/<projeto>/  -> o motor grava os dados tratados
    datalake/3_gold/<projeto>/    -> o motor monta o star schema e os relatórios
    datalake/5_controle/          -> o diário de bordo de todas as rodadas

O QUE fazer com cada coluna, quais são as dimensões, os fatos e os relatórios
vem do arquivo config/projetos.yaml. Este código nunca muda por causa de um
negócio novo: muda só o bloco do projeto no arquivo de regras.

Regras de qualidade aplicadas em toda coluna:
  * obrigatória vazia ou ilegível        -> linha vai para a QUARENTENA
  * fora da faixa (mínimo/máximo)         -> QUARENTENA (dado suspeito)
  * fora da lista de valores permitidos   -> QUARENTENA
  * opcional com valor ilegível           -> fica vazia e é CONTADA no relatório
  * chave repetida                        -> fica a cópia mais completa
"""

import errno
import hashlib
import os
import re
import uuid
import shutil
import stat
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ingestao.leitor import ArquivoIlegivel, ler_planilha
from ingestao.linhagem import gravar_linhagem, registro_de_leitura
from motor_lake.privacidade import colunas_sensiveis, mascarar_tabelas
from motor_lake import config as cfg
from motor_lake.caminhos import BRONZE, CONTROLE, GOLD, SILVER, migrar_pastas_antigas
from motor_lake.design import FORMATO_EXCEL, NAVY, configurar_pagina
from motor_lake.excel_saida import _legivel, escrever_livro_modelo, escrever_livro_relatorios
from motor_lake.guia_modelo import gerar_guia
from motor_lake.limpeza import (
    CONVERSORES,
    chave_texto,
    de_para_por_frequencia,
    ponto_e_milhar,
)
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
    regras_declaradas_projeto,
    violacoes_legadas,
)
from motor_lake.relatorio_completo import escrever_relatorio_completo
from motor_lake.relatorios_qualidade import (
    alertas_atipicos,
    escrever_arquivo_devolucao,
    escrever_relatorio_erros_unificado,
    escrever_relatorio_governanca_unificado,
)
from transformacao import eventos as ev

RAIZ_PROJETO = Path(__file__).resolve().parents[1]
LIMITE_LINHAS_EXCEL = 1_000_000
EXTENSOES = {".xlsx", ".xlsm", ".xls", ".csv", ".parquet", ".json"}
NAO_INFORMADO = "Não informado"


# =========================================================================
# BRONZE -> SILVER
# =========================================================================

def _hash(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloco)
    return h.hexdigest()


def _fora_da_esteira(caminho, pasta):
    """Arquivo dentro de uma subpasta que começa com '_' (_fora, _historico, _antigos): não entra na esteira."""
    return any(parte.startswith("_") for parte in Path(caminho).relative_to(pasta).parts[:-1])


def listar_arquivos(pasta, padrao):
    """Arquivos da pasta bronze, em ordem de chegada, sem cópias de conteúdo idêntico."""
    # um padrão com pasta curinga ('*/*.xlsx', '**/*.xlsx') também acharia _fora/ e _historico/: ficam de fora
    candidatos = [p for p in Path(pasta).glob(padrao or "*")
                  if p.is_file() and p.suffix.lower() in EXTENSOES and not p.name.startswith("~$")
                  and not _fora_da_esteira(p, pasta)]
    candidatos.sort(key=lambda p: (p.stat().st_mtime, p.name))
    vistos, validos, copias = {}, [], []
    for p in candidatos:
        h = _hash(p)
        if h in vistos:
            copias.append({"arquivo": p.name, "copia_de": vistos[h]})
        else:
            vistos[h] = p.name
            validos.append(p)
    return validos, copias


def conferir_bronze(pasta, tabelas):
    """
    Organização do bronze: cada arquivo deve ser lido por UMA tabela.
      * sem_tabela: arquivo na pasta que nenhum padrão 'arquivos' pega (planilha de
        outra análise colocada no lugar errado, ou padrão escrito errado)
      * em_duas:    arquivo pego por duas tabelas (padrões que se sobrepõem)
    Não bloqueia a publicação: avisa no terminal e no relatório de qualidade.
    """
    pasta = Path(pasta)
    # subpasta que começa com "_" (ex.: _fora, _antigos) é o lugar de deixar arquivos FORA da esteira
    todos = {p.relative_to(pasta).as_posix() for p in pasta.rglob("*")
             if p.is_file() and p.suffix.lower() in EXTENSOES and not p.name.startswith("~$")
             and not _fora_da_esteira(p, pasta)}
    leitores = {}
    for nt, t in tabelas.items():
        aba = t.get("aba")
        if aba is None:
            aba = 0
        for p in pasta.glob(padrao_da_tabela(t)):
            if p.is_file() and not _fora_da_esteira(p, pasta):
                leitores.setdefault(p.relative_to(pasta).as_posix(), []).append((nt, str(aba).casefold()))
    conflitos = []
    for arquivo, rotas in leitores.items():
        abas = {}
        for tabela, aba in rotas:
            abas.setdefault(aba, []).append(tabela)
        repetidas = [", ".join(nomes) for nomes in abas.values() if len(nomes) > 1]
        if repetidas:
            conflitos.append(f"{arquivo} ({'; '.join(repetidas)})")
    return {"sem_tabela": sorted(todos - set(leitores)), "em_duas": sorted(conflitos)}


def _origens(c, nome=None):
    # sem 'origem' declarada, a coluna procura o próprio nome no arquivo
    # (antes: KeyError cru no meio da rodada)
    origem = (c or {}).get("origem") or nome
    return origem if isinstance(origem, list) else [origem]


def padrao_da_tabela(t):
    """Quais arquivos do bronze a tabela lê: 'arquivos' ou, para fonte de sistema, a pasta da fonte."""
    if t.get("arquivos"):
        return t["arquivos"]
    if t.get("fonte"):
        return f"{t['fonte']}/*"
    return "*"


def _tem_planilha(pasta, tabelas):
    """Alguma tabela do projeto tem pelo menos um arquivo para ler na pasta do bronze?"""
    pasta = Path(pasta)
    return any(p.is_file() and p.suffix.lower() in EXTENSOES and not p.name.startswith("~$")
               and not _fora_da_esteira(p, pasta)
               for t in tabelas.values() for p in pasta.glob(padrao_da_tabela(t)))


def ler_tabela(pasta_bronze, nome_tabela, t):
    """Lê todos os arquivos da tabela e devolve os valores BRUTOS das colunas configuradas."""
    arquivos, copias = listar_arquivos(pasta_bronze, padrao_da_tabela(t))
    colunas_cfg = t["colunas"]
    blocos, avisos, ilegiveis, linhagem = [], [], [], []
    for ordem, caminho in enumerate(arquivos):
        try:
            lida = ler_planilha(caminho, aba=t.get("aba", 0),
                                cabecalho_linha=t.get("cabecalho_linha", 1),
                                remover_linha_total=bool(t.get("remover_linha_total")),
                                lista=t.get("lista"))
        except ArquivoIlegivel as erro:
            ilegiveis.append({"arquivo": caminho.name, "motivo": str(erro)})
            continue
        linhagem.append(registro_de_leitura(
            lida.metadados, tabela=nome_tabela,
            regra=f"arquivos={padrao_da_tabela(t)} aba={t.get('aba', 0)} "
                  f"cabecalho_linha={t.get('cabecalho_linha', 1)}"))
        if not lida.colunas:                      # arquivo vazio: não tem o que ler, só avisa
            avisos.append({"arquivo": caminho.name, "colunas_ausentes": "(arquivo vazio)", "colunas_ignoradas": ""})
            continue
        disponiveis = {chave_texto(c): c for c in lida.colunas}
        mapa, ausentes = {}, []
        for nome, c in colunas_cfg.items():
            achada = next((disponiveis[chave_texto(o)] for o in _origens(c, nome) if chave_texto(o) in disponiveis), None)
            if achada is None:
                ausentes.append(nome)
            mapa[nome] = achada
        usadas = {v for v in mapa.values() if v}
        extras = [c for c in lida.colunas if c not in usadas and not c.startswith("coluna_")]
        if ausentes or extras:
            avisos.append({"arquivo": caminho.name, "colunas_ausentes": ", ".join(ausentes),
                           "colunas_ignoradas": ", ".join(extras)})
        linhas = [{**{n: (l["dados"].get(o) if o else None) for n, o in mapa.items()},
                   "_arquivo": caminho.name, "_linha": l["linha_origem"], "_ordem": ordem,
                   "_ausentes": ",".join(a for a in ausentes if colunas_cfg[a].get("obrigatoria"))}
                  for l in lida.linhas]
        blocos.append(pd.DataFrame(linhas, columns=list(colunas_cfg) + ["_arquivo", "_linha", "_ordem", "_ausentes"]))
    bruto = (pd.concat(blocos, ignore_index=True) if blocos
             else pd.DataFrame(columns=list(colunas_cfg) + ["_arquivo", "_linha", "_ordem", "_ausentes"]))
    return bruto, {"arquivos": [a.name for a in arquivos], "copias": copias, "avisos": avisos,
                   "ilegiveis": ilegiveis, "linhagem": linhagem}


def _tipar(serie, tipo):
    if tipo == "inteiro":
        return pd.array(serie, dtype="Int64")
    if tipo == "numero":
        return pd.to_numeric(serie, errors="coerce").astype("float64")
    if tipo == "data":
        return pd.to_datetime(serie, errors="coerce")
    if tipo == "booleano":
        return pd.array(serie, dtype="boolean")
    return serie.astype(object).where(serie.notna(), None)


def tratar_tabela(bruto, t):
    """Converte, padroniza, valida, remove duplicadas e separa a quarentena."""
    colunas_cfg = t["colunas"]
    chave = cfg._lista(t.get("chave"))
    limpo = pd.DataFrame(index=bruto.index)
    motivos = pd.Series([[] for _ in range(len(bruto))], index=bruto.index, dtype=object)
    qualidade, de_paras, erros_detalhados = [], [], []

    def anotar(mascara, texto):
        campo = texto.split(":", 1)[0].strip()
        for i in bruto.index[mascara]:
            motivos[i].append(texto)
            valor = bruto.at[i, campo] if campo in bruto.columns else None
            erros_detalhados.append({
                "linha": bruto.at[i, "_linha"],
                "arquivo": bruto.at[i, "_arquivo"],
                "campo": campo,
                "valor_recebido": valor,
                "problema": texto,
            })

    for i in bruto.index[bruto["_ausentes"] != ""]:
        motivos[i].append(f"coluna obrigatória ausente no arquivo: {bruto.at[i, '_ausentes']}")

    for nome, c in colunas_cfg.items():
        c = c or {}
        tipo = c.get("tipo", "texto")
        obrigatoria = bool(c.get("obrigatoria")) or nome in chave
        # cache por valor único: data/categoria repetida milhões de vezes
        # converte uma vez só (1M de linhas: ~85s -> poucos segundos)
        cache: dict = {}

        def converter(v, tipo=tipo, milhar=None):
            chave = (type(v).__name__, v) if not isinstance(v, (list, dict)) else None
            if chave is not None and chave in cache:
                return cache[chave]
            resultado = (CONVERSORES[tipo](v, milhar) if tipo in ("numero", "inteiro")
                         else CONVERSORES[tipo](v))
            if chave is not None:
                try:
                    cache[chave] = resultado
                except TypeError:
                    pass
            return resultado

        if tipo in ("numero", "inteiro"):
            milhar = ponto_e_milhar(bruto[nome])          # '1.500' = mil e quinhentos, salvo coluna de sistema
            convertidos = [converter(v, milhar=milhar) for v in bruto[nome]]
        else:
            convertidos = [converter(v) for v in bruto[nome]]
        valores = pd.Series([v for v, _ in convertidos], index=bruto.index, dtype=object)
        invalido = pd.Series([not ok for _, ok in convertidos], index=bruto.index)
        info = {"coluna": nome, "tipo": tipo, "invalidos": int(invalido.sum())}

        if tipo == "texto":
            if c.get("mapa"):
                # de-para manual: {'Feminino': 'F'} (a comparação ignora acento, espaço e maiúscula)
                manual = {chave_texto(k): v for k, v in c["mapa"].items()}
                valores = valores.map(lambda v, manual=manual: manual.get(chave_texto(v), v) if v is not None else None)
            if c.get("padronizar"):
                mapa = de_para_por_frequencia(valores)
                antes = valores.dropna().nunique()
                valores = valores.map(lambda v, mapa=mapa: mapa.get(v, v) if v is not None else None)
                info["variacoes_unificadas"] = int(antes - valores.dropna().nunique())
                de_paras += [{"coluna": nome, "como_chegou": k, "padronizado": v}
                             for k, v in sorted(mapa.items(), key=lambda kv: (kv[1], kv[0])) if k != v]
            if c.get("maiusculas"):
                valores = valores.map(lambda v: v.upper() if v is not None else None)
            if c.get("valores"):
                oficiais = {chave_texto(v): v for v in c["valores"]}
                fora = valores.map(lambda v, oficiais=oficiais: v is not None and chave_texto(v) not in oficiais).astype(bool)
                valores = valores.map(lambda v, oficiais=oficiais: oficiais.get(chave_texto(v), v) if v is not None else None)
                anotar(fora, f"{nome}: valor fora da lista permitida")
                info["fora_da_lista"] = int(fora.sum())
        elif c.get("valores"):
            # número, data, sim/não: compara depois de converter (a lista [1, 2, 3] aceita '2' e '2,0')
            permitidos = {CONVERSORES[tipo](x)[0] for x in c["valores"]}
            fora = valores.map(lambda v, permitidos=permitidos: v is not None and v not in permitidos).astype(bool)
            anotar(fora, f"{nome}: valor fora da lista permitida")
            info["fora_da_lista"] = int(fora.sum())

        if tipo in ("numero", "inteiro"):
            num = pd.to_numeric(valores, errors="coerce")
            fora = pd.Series(False, index=bruto.index)
            if c.get("minimo") is not None:
                fora |= num < c["minimo"]
            if c.get("maximo") is not None:
                fora |= num > c["maximo"]
            anotar(fora, f"{nome}: fora da faixa permitida")
            info["fora_da_faixa"] = int(fora.sum())

        vazio = valores.isna()
        anotar(invalido, f"{nome}: valor ilegível")
        if obrigatoria:
            anotar(vazio & ~invalido, f"{nome}: obrigatória vazia")
        limpo[nome] = valores
        info["preenchido_%"] = round(100 * (1 - vazio.mean()), 2) if len(vazio) else 0
        qualidade.append(info)

    # colunas derivadas por faixas (ex.: nota 0-6 Detrator, 7-8 Neutro, 9-10 Promotor)
    for nome, d in (t.get("derivadas") or {}).items():
        base = pd.to_numeric(limpo[d["coluna"]], errors="coerce")
        faixas = sorted(d["faixas"], key=lambda f: f["ate"])

        def rotular(x, faixas=faixas):
            if pd.isna(x):
                return None
            return next((f["rotulo"] for f in faixas if x <= f["ate"]), None)
        limpo[nome] = base.map(rotular)

    limpo["_arquivo"], limpo["_linha"], limpo["_ordem"] = bruto["_arquivo"], bruto["_linha"], bruto["_ordem"]
    limpo["_motivos"] = motivos.map("; ".join)

    # duplicadas: para cada chave, fica a melhor cópia (válida e mais completa)
    limpo["_valida"] = limpo["_motivos"] == ""
    limpo["_preenchidos"] = limpo[list(colunas_cfg)].notna().sum(axis=1)
    limpo = limpo.sort_values(["_valida", "_preenchidos", "_ordem", "_linha"], ascending=[False, False, True, True])
    tem_chave = limpo[chave].notna().all(axis=1)
    primeira = ~limpo.duplicated(subset=chave, keep="first") | ~tem_chave
    duplicadas = limpo[~primeira]
    if len(duplicadas):
        originais = bruto.loc[duplicadas.index, list(colunas_cfg)].add_prefix("original_")
        duplicadas = pd.concat([duplicadas[["_arquivo", "_linha"] + chave], originais], axis=1)
        duplicadas = duplicadas.rename(columns={"_arquivo": "arquivo", "_linha": "linha"})
    escolhidas = limpo[primeira].sort_values(["_ordem", "_linha"])

    tipos = {n: (c or {}).get("tipo", "texto") for n, c in colunas_cfg.items()}
    silver = escolhidas[escolhidas["_valida"]].copy()
    for nome, tipo in tipos.items():
        silver[nome] = _tipar(silver[nome], tipo)
    silver = silver.drop(columns=["_valida", "_preenchidos", "_motivos", "_ordem"]).reset_index(drop=True)

    quarentena = escolhidas[~escolhidas["_valida"]].copy()
    if len(quarentena):
        originais = bruto.loc[quarentena.index, list(colunas_cfg)].add_prefix("original_")
        quarentena = pd.concat([quarentena[["_arquivo", "_linha", "_motivos"]], originais], axis=1)
    quarentena = quarentena.rename(columns={"_motivos": "motivos"}).reset_index(drop=True)

    resumo = {"linhas_bronze": len(bruto), "duplicadas": len(duplicadas),
              "quarentena": len(quarentena), "linhas_silver": len(silver)}
    return silver, quarentena, duplicadas, resumo, qualidade, de_paras, pd.DataFrame(erros_detalhados)


# =========================================================================
# SILVER -> GOLD (star schema)
# =========================================================================

def _nome_sk(dim):
    return "sk_" + (dim.removeprefix("dim_"))


def construir_dimensao(nome, d, silver):
    chave, atributos = cfg._lista(d["chave"]), cfg._lista(d.get("atributos"))
    base = silver[d["tabela"]][chave + atributos].dropna(subset=chave)
    grupos = base.groupby(chave, dropna=False, sort=True)
    dim = grupos.size().reset_index()[chave]
    conflitos = 0
    for a in atributos:
        # valor mais frequente do atributo para cada chave (empate: o menor, para ser reproduzível)
        contagem = base.dropna(subset=[a]).groupby(chave + [a]).size().reset_index(name="_n")
        moda = contagem.sort_values(chave + ["_n", a], ascending=[True] * len(chave) + [False, True])
        dim = dim.merge(moda.drop_duplicates(chave)[chave + [a]], on=chave, how="left")
        conflitos += int((grupos[a].nunique(dropna=True) > 1).sum())
    sk = _nome_sk(nome)
    dim.insert(0, sk, np.arange(1, len(dim) + 1))
    # membro "Não informado": recebe as linhas do fato cuja chave veio vazia
    # texto recebe "Não informado"; número e data ficam vazios (senão a coluna mistura tipos)
    tipos = base.dtypes
    desconhecido = {sk: -1, **{c: (NAO_INFORMADO if tipos[c] == object else None) for c in chave + atributos}}
    tipos_originais = dim.dtypes
    dim = pd.concat([pd.DataFrame([desconhecido]), dim], ignore_index=True)
    for coluna in chave + atributos:
        if tipos_originais[coluna] != object:
            dim[coluna] = dim[coluna].astype(tipos_originais[coluna])
    dim[sk] = dim[sk].astype("int64")
    return dim, conflitos


def enriquecer_dimensao(dim, e, silver):
    """
    ENRIQUECIMENTO: completa a dimensão com colunas de uma tabela de referência.
    Ex.: dim_cliente (cidade, uf) + municipios (municipio, uf, latitude, longitude)
         -> cada cliente ganha a latitude e a longitude da sua cidade.

    A ligação é por TEXTO, comparado sem acento, sem espaço sobrando e sem diferença de
    maiúscula ('SAO PAULO' acha 'São Paulo'). Isso é o 'de-para' feito por regra.

    Devolve (dim enriquecida, tabela do que ficou sem par). Quem fica sem par mantém a linha
    na dimensão, só sem as colunas novas (nada some; o que não acha vira 'sem coordenada').
    """
    from motor_lake.limpeza import chave_texto
    ligar, trazer = e["ligar"], cfg._lista(e["trazer"])
    ref = silver[e["tabela"]]
    chaves_ref = [f"_k{i}" for i in range(len(ligar))]
    ref = ref.assign(**{k: ref[c].map(chave_texto) for k, c in zip(chaves_ref, ligar.values())})
    ref = ref.dropna(subset=chaves_ref).drop_duplicates(chaves_ref)[chaves_ref + trazer]
    base = dim.assign(**{k: dim[c].map(chave_texto) for k, c in zip(chaves_ref, ligar)})
    base = base.merge(ref, on=chaves_ref, how="left")
    # sem par = tem a cidade/UF preenchida, mas a referência não conhece (o membro -1 e os vazios não contam)
    preenchida = base[chaves_ref].notna().all(axis=1) & (base[dim.columns[0]] != -1)
    sem_par = preenchida & base[trazer].isna().all(axis=1)
    relatorio = (base[sem_par].groupby(list(ligar), dropna=False).size().reset_index(name="linhas_da_dimensao")
                 .sort_values("linhas_da_dimensao", ascending=False))
    return base.drop(columns=chaves_ref), relatorio, int(preenchida.sum())


def construir_fato(nome, f, silver, dims_cfg, dims):
    tabela = silver[f["tabela"]].copy()
    grao, medidas = cfg._lista(f["grao"]), cfg.normalizar_medidas(f.get("medidas"))
    data_col = f.get("data")
    if data_col:
        tabela[data_col] = pd.to_datetime(tabela[data_col]).dt.normalize()

    chaves_dim = [c for nd in cfg._lista(f.get("dimensoes")) for c in cfg._lista(dims_cfg[nd]["chave"])]
    atributos = list(dict.fromkeys(chaves_dim + cfg._lista(f.get("degeneradas")) + ([data_col] if data_col else [])))
    atributos = [a for a in atributos if a not in grao]
    conflitos = 0
    chave_tabela = None

    agregar = len(tabela) != len(tabela.drop_duplicates(subset=grao))
    if agregar:
        # o grão do fato é MAIS GROSSO que a tabela: agrega (ex.: itens -> pedido)
        g = tabela.groupby(grao, dropna=False, sort=False)
        fato = g.size().reset_index()[grao]
        primeiros = g[atributos].first()  # first() pula vazios: é a regra das "linhas irmãs"
        for a in atributos:
            # dentro do grão vale o valor preenchido; dois valores DIFERENTES = conflito
            conflitos += int((g[a].nunique(dropna=True) > 1).sum())
        fato = fato.merge(primeiros.reset_index(), on=grao)
        for m, agg in medidas.items():
            if agg == "contagem":
                serie = g.size().rename(m)
            elif agg == "unico":
                conflitos += int((g[m].nunique(dropna=True) > 1).sum())
                serie = g[m].first().rename(m)
            else:
                serie = g[m].agg({"soma": "sum", "media": "mean", "minimo": "min", "maximo": "max"}[agg]).rename(m)
            fato = fato.merge(serie.reset_index(), on=grao)
    else:
        colunas = list(dict.fromkeys(grao + atributos + [m for m, a in medidas.items() if a != "contagem"]))
        fato = tabela[colunas].copy()
        for m, agg in medidas.items():
            if agg == "contagem":
                fato[m] = 1

    orfas, chaves_usadas = 0, []
    for nd in cfg._lista(f.get("dimensoes")):
        chave = cfg._lista(dims_cfg[nd]["chave"])
        sk = _nome_sk(nd)
        ref = dims[nd][dims[nd][sk] != -1][[sk] + chave]
        fato = fato.merge(ref, on=chave, how="left")
        tem_chave = fato[chave].notna().all(axis=1)
        orfas += int((tem_chave & fato[sk].isna()).sum())
        fato[sk] = fato[sk].fillna(-1).astype("int64")
        chaves_usadas += chave
    # a chave natural sai só DEPOIS de ligar todas as dimensões: duas dimensões podem usar a mesma coluna
    fica = set(grao) | set(cfg._lista(f.get("degeneradas")))
    fato = fato.drop(columns=[c for c in dict.fromkeys(chaves_usadas) if c not in fica])

    if data_col and data_col in grao:
        fato["data"] = fato[data_col]          # a data também faz parte do grão: copia (renomear apagaria o grão)
    elif data_col:
        fato = fato.rename(columns={data_col: "data"})
    sks = [_nome_sk(nd) for nd in cfg._lista(f.get("dimensoes"))]
    ordem = list(dict.fromkeys(grao + sks + (["data"] if data_col else []) +
                               [c for c in fato.columns if c not in grao + sks + ["data"]]))
    return fato[ordem], {"conflitos_no_grao": conflitos, "chaves_orfas": orfas, "agregado": agregar,
                         "chave_tabela": chave_tabela}


NOMES_MES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto",
             "Setembro", "Outubro", "Novembro", "Dezembro"]
NOMES_DIA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]


def construir_calendario(datas, eventos):
    datas = pd.to_datetime(pd.Series(datas)).dropna()
    if datas.empty:
        return pd.DataFrame(columns=["data"]), pd.DataFrame()
    ano_ini, ano_fim = int(datas.min().year), int(datas.max().year)
    if ano_fim - ano_ini > 40:
        # Data absurda (ex.: admissão em 1800) não pode explodir o calendário:
        # gera só os anos que existem nos dados. A data estranha continua
        # ligável e visível para correção na fonte, sem 80 mil dias inúteis.
        anos = sorted(datas.dt.year.unique())
        dias = pd.DatetimeIndex(sorted({d for ano in anos
                                        for d in pd.date_range(f"{ano}-01-01", f"{ano}-12-31", freq="D")}))
        ano_ini, ano_fim = anos[0], anos[-1]
    else:
        anos = list(range(ano_ini, ano_fim + 1))
        dias = pd.date_range(f"{ano_ini}-01-01", f"{ano_fim}-12-31", freq="D")
    cal = pd.DataFrame({"data": dias})
    cal["ano"] = cal["data"].dt.year
    cal["trimestre"] = cal["data"].dt.quarter
    cal["mes"] = cal["data"].dt.month
    cal["nome_mes"] = cal["mes"].map(lambda m: NOMES_MES[m - 1])
    cal["ano_mes"] = cal["data"].dt.strftime("%Y-%m")
    cal["ano_mes_numero"] = cal["ano"] * 100 + cal["mes"]
    cal["dia"] = cal["data"].dt.day
    cal["dia_semana_numero"] = cal["data"].dt.day_of_week + 1
    cal["nome_dia_semana"] = cal["dia_semana_numero"].map(lambda d: NOMES_DIA[d - 1])
    cal["fim_de_semana"] = cal["dia_semana_numero"] >= 6

    ocorrencias = (pd.concat([ev.tabela_de_ocorrencias(eventos, ano, ano) for ano in anos],
                             ignore_index=True) if eventos and anos else pd.DataFrame())
    ponte = []
    for _, o in ocorrencias.iterrows():
        for d in pd.date_range(o["data_inicio"], o["data_fim"], freq="D"):
            ponte.append({"data": d, "evento": o["evento"], "tipo_evento": o["tipo_evento"],
                          "prioridade": o["prioridade"]})
    ponte = pd.DataFrame(ponte, columns=["data", "evento", "tipo_evento", "prioridade"])
    ponte = ponte[ponte["data"].isin(cal["data"])].drop_duplicates(["data", "evento"])
    principal = ponte.sort_values(["data", "prioridade", "evento"]).drop_duplicates("data")
    cal = cal.merge(principal[["data", "evento", "tipo_evento"]], on="data", how="left")
    cal["em_evento"] = cal["evento"].notna()
    cal["evento_principal"] = cal.pop("evento").fillna("Sem evento")
    cal["tipo_evento"] = cal["tipo_evento"].fillna("sem evento")
    return cal, ponte.drop(columns=["tipo_evento", "prioridade"]).reset_index(drop=True)


def construir_relatorio(r, fatos, dims, dims_cfg, fatos_cfg, calendario):
    fcfg = fatos_cfg[r["fato"]]
    largo = fatos[r["fato"]].copy()
    for nd in cfg._lista(fcfg.get("dimensoes")):
        sk = _nome_sk(nd)
        attrs = dims[nd].set_index(sk)  # a chave natural também é atributo (ex.: o nome da marca)
        largo = largo.merge(attrs.add_prefix(f"{nd}.").reset_index(), on=sk, how="left")
    if "data" in largo and len(calendario):
        largo = largo.merge(calendario.drop(columns=["data"]).add_prefix("calendario.")
                            .assign(data=calendario["data"]), on="data", how="left")
    if r.get("filtro"):
        largo = largo.query(r["filtro"], engine="python")

    por = cfg._lista(r.get("agrupar_por"))
    grupos = largo.groupby(por, dropna=False, sort=True) if por else None
    resultado = pd.DataFrame(index=grupos.size().index) if por else pd.DataFrame(index=[0])
    formatos = {}
    for nome, m in (r.get("medidas") or {}).items():
        # o tipo é a opção PREENCHIDA ('contagem: false' escrito antes de 'soma: x' não conta)
        tipo = next(k for k in m if k in cfg.MEDIDAS_RELATORIO and m[k] not in (None, False))
        alvo = m[tipo]
        if tipo == "contagem":
            valor = grupos.size() if por else len(largo)
        elif tipo == "distintos":
            valor = grupos[alvo].nunique() if por else largo[alvo].nunique()
        elif tipo == "percentual":
            marca = largo.eval(alvo).astype(float)
            valor = marca.groupby([largo[c] for c in por], dropna=False).mean() if por else marca.mean()
        else:
            funcao = {"soma": "sum", "media": "mean", "minimo": "min", "maximo": "max"}[tipo]
            valor = grupos[alvo].agg(funcao) if por else largo[alvo].agg(funcao)
        resultado[nome] = valor
        formatos[nome] = m.get("formato", "decimal")
    resultado = resultado.reset_index() if por else resultado
    for nome, c in (r.get("calculadas") or {}).items():
        resultado[nome] = resultado.eval(c["expressao"])
        formatos[nome] = c.get("formato", "decimal")
    resultado.columns = [str(c).split(".")[-1] if str(c).startswith(("dim_", "calendario.")) else c
                         for c in resultado.columns]
    return resultado, formatos


# =========================================================================
# Gravação
# =========================================================================

def escrever_excel(abas, caminho, formatos=None, legivel=False):
    """abas = {nome_da_aba: DataFrame}. Design system único, impressão e formatos BR.

    legivel=True traduz cabeçalhos para leitura humana (relatório de qualidade);
    o padrão mantém o nome técnico da coluna (dados Silver conferíveis)."""
    formatos = formatos or {}
    with pd.ExcelWriter(caminho, engine="xlsxwriter", datetime_format="dd/mm/yyyy hh:mm",
                        date_format="dd/mm/yyyy",
                        engine_kwargs={"options": {"strings_to_formulas": False,
                                                   "strings_to_urls": False,
                                                   "nan_inf_to_errors": True}}) as w:
        livro = w.book
        cabecalho = livro.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": NAVY,
                                      "align": "center", "valign": "vcenter", "text_wrap": True})
        estilos = {nome: livro.add_format({"num_format": f}) for nome, f in FORMATO_EXCEL.items()}
        zebra = livro.add_format({"bg_color": "#F2F2F2"})
        for nome, df in abas.items():
            aba = nome[:31]
            mostrar = df.copy()
            if legivel:
                for col in mostrar.columns:
                    if mostrar[col].dtype == bool:
                        mostrar[col] = mostrar[col].map({True: "Sim", False: "Não"})
                mostrar.columns = [_legivel(str(c)) for c in mostrar.columns]
            mostrar.to_excel(w, sheet_name=aba, index=False)
            ws = w.sheets[aba]
            configurar_pagina(ws, aba, repetir_linhas=(0, 0))
            ws.set_tab_color(NAVY)
            ws.set_row(0, 30)
            ws.freeze_panes(1, 0)
            if len(df):
                ws.autofilter(0, 0, len(df), max(len(df.columns) - 1, 0))
                for i in range(2, len(df) + 1, 2):
                    ws.set_row(i, None, zebra)
            for j, col in enumerate(df.columns):
                ws.write(0, j, _legivel(str(col)) if legivel else str(col), cabecalho)
                amostra = df[col].dropna().astype(str).head(500)
                maior = max([len(str(col)), *(len(v) for v in amostra)], default=12)
                largura = min(max(maior + 3, 13), 42)
                ws.set_column(j, j, largura, estilos.get(formatos.get(col)))


def gravar_json_relatorio(df, formatos, r, caminho):
    """JSON do relatório: os dados e o que é preciso para desenhá-lo (lido pelo painel web)."""
    import json
    agrupamentos = [str(c).split(".")[-1] for c in cfg._lista(r.get("agrupar_por"))]
    conteudo = {
        "agrupar_por": agrupamentos,
        "temporal": [c for c in cfg._lista(r.get("agrupar_por"))
                     if str(c).startswith("calendario.") and str(c).split(".")[-1] in ("ano_mes", "data", "ano")],
        "medidas": [{"nome": m, "formato": f} for m, f in formatos.items()],
        "filtro": r.get("filtro"),
        "linhas": json.loads(df.to_json(orient="records", force_ascii=False, date_format="iso")),
    }
    caminho.write_text(json.dumps(conteudo, ensure_ascii=False, indent=1), encoding="utf-8")


def gravar_parquet(df, pasta, nome):
    """Parquet: um arquivo por tabela (rápido, tipado, é o que o Power BI e o PySpark leem)."""
    pasta.mkdir(parents=True, exist_ok=True)
    df.to_parquet(pasta / f"{nome}.parquet", index=False)


def abas_que_cabem(tabelas):
    """Excel tem limite de ~1 milhão de linhas por aba: o que não cabe fica só no Parquet."""
    return {n: df for n, df in tabelas.items() if len(df) <= LIMITE_LINHAS_EXCEL}


def ordenar_relatorio(df, r, formatos):
    """
    Ordem de leitura do relatório no Excel (a mesma do painel):
      * por tempo            -> ordem cronológica (como saiu do cálculo)
      * por categoria(s)     -> da MAIOR para a MENOR pela medida principal
      * "Não informado" (vazio no agrupamento) sempre no fim
    """
    from motor_lake.painel import escolher_principal  # a mesma regra do painel web
    por = [str(c).split(".")[-1] for c in cfg._lista(r.get("agrupar_por"))]
    primeiro = str(cfg._lista(r.get("agrupar_por"))[0]) if por else ""
    if not por or (primeiro.startswith("calendario.") and por[0] in ("ano_mes", "data", "ano")):
        return df
    medidas = [{"nome": c, "formato": formatos.get(c, "decimal")} for c in df.columns if c not in por]
    principal = escolher_principal({"medidas": medidas}, r)
    if principal not in df.columns:
        return df
    vazio = df[[c for c in por if c in df.columns]].isna().any(axis=1)
    return (df.assign(_vazio=vazio).sort_values(["_vazio", principal], ascending=[True, False],
                                                 na_position="last", kind="stable")
              .drop(columns="_vazio").reset_index(drop=True))


def gravar_fluxo(projeto, resultado, quarentenas, dims, fatos, dims_cfg, fatos_cfg, caminho):
    """
    O CAMINHO DE CADA LINHA, para o diagrama de fluxo (D3) do painel:
    fonte -> (duplicadas | quarentena, com os motivos | silver) -> o que ela alimenta no gold.
    Linhas que chegam = duplicadas + quarentena + silver (a conta sempre fecha).
    """
    import json
    from collections import Counter
    tabelas = []
    for nt, r in resultado["tabelas"].items():
        t = projeto["tabelas"][nt]
        motivos = Counter()
        q = quarentenas.get(nt)
        if q is not None and len(q) and "motivos" in q:
            # o 1º motivo de cada linha (uma linha pode ter vários): assim a soma fecha com a quarentena
            for texto in q["motivos"].fillna(""):
                motivos[str(texto).split("; ")[0] or "sem motivo registrado"] += 1
        alimenta = [nf for nf, f in fatos_cfg.items() if f.get("tabela") == nt] + \
                   [nd for nd, d in dims_cfg.items() if d.get("tabela") == nt] + \
                   [f"{nd} (enriquecimento)" for nd, d in dims_cfg.items()
                    if (d.get("enriquecer") or {}).get("tabela") == nt]
        tabelas.append({
            "tabela": nt,
            "origem": "sistema" if t.get("fonte") else "planilhas",
            "fonte": t.get("fonte") or nt,
            "tipo_fonte": (projeto.get("fontes") or {}).get(t.get("fonte"), {}).get("tipo") if t.get("fonte") else None,
            "arquivos": len(r.get("arquivos", [])),
            "copias_ignoradas": len(r.get("copias", [])),
            "linhas_bronze": int(r["linhas_bronze"]),
            "duplicadas": int(r["duplicadas"]),
            "quarentena": int(r["quarentena"]),
            "linhas_silver": int(r["linhas_silver"]),
            "motivos_quarentena": dict(motivos.most_common()),
            "alimenta": alimenta,
        })
    conteudo = {"tabelas": tabelas,
                "gold": {**{nd: len(df) - 1 for nd, df in dims.items()}, **{nf: len(df) for nf, df in fatos.items()}}}
    caminho.write_text(json.dumps(conteudo, ensure_ascii=False, indent=1), encoding="utf-8")


class PastaEmUso(PermissionError):
    """Um arquivo do lake está aberto (Excel) ou preso por outro programa (OneDrive, antivírus)."""


def _tentar(acao, tentativas=6, espera=0.5):
    """
    No Windows, o OneDrive, o antivírus e o próprio Explorador seguram arquivos por instantes.
    Em vez de falhar na 1ª tentativa, espera um pouco e tenta de novo (até ~3 segundos).
    """
    for n in range(tentativas):
        try:
            return acao()
        except PermissionError:
            if n == tentativas - 1:
                raise
            time.sleep(espera)


def _somente_leitura_fora(funcao, caminho, _erro):
    """Arquivo marcado como 'somente leitura' (comum em pastas sincronizadas): libera e apaga."""
    os.chmod(caminho, stat.S_IWRITE)
    funcao(caminho)


def apagar_pasta(pasta):
    """Apaga uma pasta inteira com paciência (ver _tentar). Devolve False se não conseguiu."""
    pasta = Path(pasta)
    if not pasta.exists():
        return True
    try:
        _tentar(lambda: shutil.rmtree(pasta, onexc=_somente_leitura_fora) if sys.version_info >= (3, 12)
                else shutil.rmtree(pasta, onerror=_somente_leitura_fora))
        return True
    except PermissionError:
        return False


def _arquivos_abertos(pasta):
    """Arquivos que outro programa está usando (ex.: o Excel com o relatório aberto)."""
    abertos = []
    for arquivo in Path(pasta).rglob("*"):
        if arquivo.is_file():
            try:
                with open(arquivo, "a"):
                    pass
            except PermissionError:
                abertos.append(arquivo)
    return abertos


def publicar(temporaria, destino):
    """
    Troca a versão publicada pela nova de uma vez (quem abre a pasta nunca vê meio-termo).

    1. ANTES de mexer em qualquer coisa, confere se algum arquivo está aberto (Excel). Se estiver,
       para aqui e a versão anterior fica inteira.
    2. Renomeia a pasta atual para <pasta>.antigo e coloca a nova no lugar (troca instantânea).
    3. Se o Windows não deixar renomear a pasta (OneDrive/Explorador segurando a pasta, não os
       arquivos), troca o CONTEÚDO por dentro, arquivo por arquivo.
    4. Apaga o <pasta>.antigo; se algo ainda o segurar, ele fica e é apagado na próxima vez.
    """
    temporaria, destino = Path(temporaria), Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    antigo = destino.with_name(destino.name + ".antigo")
    if antigo.exists() and not destino.exists():
        # Rodada anterior morreu no meio da troca: o .antigo é a ÚNICA cópia
        # publicada. Restaura antes de qualquer coisa — nunca apaga.
        os.replace(antigo, destino)
    elif antigo.exists() and not apagar_pasta(antigo):
        raise PastaEmUso(f"não consegui limpar a versão antiga {antigo}; feche o que estiver usando a pasta e rode de novo.")
    if destino.exists():
        abertos = _arquivos_abertos(destino)
        if abertos:
            nomes = ", ".join(a.name for a in abertos[:3]) + (" ..." if len(abertos) > 3 else "")
            raise PastaEmUso(f"não publiquei: o arquivo {nomes} está aberto (Excel?) em {destino}. "
                             "Feche e rode de novo. A versão anterior continua intacta.")
        try:
            _tentar(lambda: os.replace(destino, antigo))
        except PermissionError:
            _trocar_conteudo(temporaria, destino)
            return
    try:
        _tentar(lambda: shutil.move(str(temporaria), str(destino)))
    except OSError as erro:
        # a nova não entrou: a anterior volta para o lugar (nunca fica sem nenhuma versão publicada)
        if antigo.exists() and not destino.exists():
            os.replace(antigo, destino)
        raise PastaEmUso(f"não consegui publicar em {destino} ({erro}). A versão anterior continua no lugar. "
                         "Feche o que estiver usando a pasta e rode de novo.") from erro
    apagar_pasta(antigo)


def _trocar_conteudo(temporaria, destino):
    """Plano B do publicar: guarda os arquivos atuais para poder restaurá-los se a troca falhar."""
    temporaria, destino = Path(temporaria), Path(destino)
    backup = destino.with_name(destino.name + ".antigo")
    if backup.exists() and destino.exists() and not any(destino.iterdir()):
        # morreu no meio da troca por conteudo: devolve o que estava no backup
        for item in list(backup.iterdir()):
            shutil.move(str(item), str(destino / item.name))
    if backup.exists() and not apagar_pasta(backup):
        raise PastaEmUso(f"não consegui limpar a versão antiga {backup}; feche o que estiver usando a pasta.")
    backup.mkdir()
    novos_movidos = []

    def mover(origem, alvo):
        try:
            _tentar(lambda: shutil.move(str(origem), str(alvo)))
        except OSError:
            if alvo.exists() and not origem.exists():
                novos_movidos.append(alvo)
            raise

    try:
        for item in list(destino.iterdir()):
            mover(item, backup / item.name)
        for item in list(temporaria.iterdir()):
            alvo = destino / item.name
            mover(item, alvo)
            novos_movidos.append(alvo)
    except OSError as erro:
        try:
            for item in reversed(novos_movidos):
                if item.is_dir():
                    if not apagar_pasta(item):
                        raise PermissionError(f"não consegui remover a nova pasta {item}")
                elif item.exists():
                    _tentar(item.unlink)
            for item in list(backup.iterdir()):
                _tentar(lambda item=item: shutil.move(str(item), str(destino / item.name)))
        except OSError as erro_retorno:
            raise PastaEmUso(f"não consegui publicar em {destino} ({erro}) nem restaurar completamente "
                             f"a versão anterior ({erro_retorno}). A cópia preservada está em {backup}.") \
                from erro_retorno
        apagar_pasta(backup)
        raise PastaEmUso(f"não consegui substituir o conteúdo de {destino} ({erro}). "
                         "A versão anterior foi restaurada.") from erro

    apagar_pasta(backup)
    apagar_pasta(temporaria)


# =========================================================================
# Projeto inteiro
# =========================================================================

def _qualidade_planilha(nome, projeto, resultado, silver, dims, fatos, violacoes,
                        perfil, sugestoes, regras_aplicadas, regras_pendentes,
                        sensiveis, raiz):
    """Pacote de qualidade/governança da esteira de planilhas."""
    etapas = []
    for nt, r in resultado["tabelas"].items():
        for reg in r.get("linhagem") or []:
            origem = reg.get("origem") or {}
            etapas.append({"Etapa": "Fonte → Bronze", "Tabela": nt,
                           "De onde veio": origem.get("arquivo", ""),
                           "Linhas": reg.get("linhas_lidas", ""),
                           "Impressão digital (hash)": str(origem.get("sha256", ""))[:16],
                           "O que foi feito": reg.get("regra", "")})
        etapas.append({"Etapa": "Bronze → Silver", "Tabela": nt,
                       "De onde veio": ", ".join(r.get("arquivos") or []),
                       "Linhas": len(silver.get(nt, [])),
                       "Impressão digital (hash)": hash_tabela(silver.get(nt)),
                       "O que foi feito": f"{r['linhas_bronze']} recebidas; "
                       f"{r['duplicadas']} duplicadas; {r['quarentena']} separadas "
                       "para revisão (regras declaradas)"})
    for nm, df in {**dims, **fatos}.items():
        etapas.append({"Etapa": "Silver → Gold", "Tabela": nm,
                       "De onde veio": "Silver (tabelas tratadas)",
                       "Linhas": len(df), "Impressão digital (hash)": hash_tabela(df),
                       "O que foi feito": "modelo declarado no YAML (dimensão/fato)"})
    etapas.append({"Etapa": "Gold → Relatório", "Tabela": nome,
                   "De onde veio": "Gold (modelo + relatórios declarados)",
                   "Linhas": sum(len(df) for df in fatos.values()),
                   "Impressão digital (hash)": "",
                   "O que foi feito": f"{nome}_relatorio_completo.xlsx; "
                   f"{nome}_relatorio_erros.xlsx; {nome}_governanca_rastreabilidade.xlsx"})
    declaradas = {nt: {"descricao": t.get("descricao", ""),
                       "chave": cfg._lista(t.get("chave")),
                       "colunas": t.get("colunas") or {}}
                  for nt, t in projeto["tabelas"].items()}
    recebidas = sum(r["linhas_bronze"] for r in resultado["tabelas"].values())
    aproveitadas = sum(r["linhas_silver"] for r in resultado["tabelas"].values())
    historico = [h for h in ler_historico_jsonl(
        Path(raiz) / CONTROLE / "auditoria_qualidade.jsonl")
        if h.get("nome") == nome]
    return montar_qualidade(
        nome=nome, esteira="planilhas (motor_lake)", tabelas=silver,
        regras_aplicadas=regras_aplicadas, regras_pendentes=regras_pendentes,
        violacoes=violacoes, perfil=perfil, sugestoes=sugestoes,
        linhagem_etapas=etapas, catalogo=montar_catalogo(declaradas, silver),
        mascaramento=[{"Coluna": c, "Tipo": t or "declarada em privacidade.mascarar",
                       "Como aparece nas entregas": "mascarada (só o mínimo p/ conferir)"}
                      for c, t in sensiveis.items()],
        config=projeto, responsavel=projeto.get("responsavel"),
        contagens={"linhas_recebidas": recebidas,
                   "linhas_aproveitadas": aproveitadas,
                   "linhas_rejeitadas": sum(r["quarentena"] + r["duplicadas"]
                                            for r in resultado["tabelas"].values()),
                   "cobertura_pct": round(100 * aproveitadas / recebidas, 1)
                   if recebidas else 100.0},
        arquivos={"erros": f"{nome}_relatorio_erros.xlsx",
                  "governanca": f"{nome}_governanca_rastreabilidade.xlsx",
                  "devolucao": f"{nome}_devolucao_erros.xlsx",
                  "regras_sugeridas": f"{nome}_regras_sugeridas.yaml",
                  "auditoria": f"{nome}_auditoria.jsonl"},
        historico_anterior=historico)


def _duplicadas_df(duplicadas, projeto, sensiveis):
    """Duplicadas das tabelas num quadro só, com dado pessoal mascarado."""
    from motor_lake.privacidade import mascarar_dataframe
    partes = []
    for nt, df in (duplicadas or {}).items():
        if df is None or not len(df):
            continue
        parte = mascarar_dataframe(df.copy(), sensiveis)
        parte.insert(0, "Tabela", nt)
        partes.append(parte)
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()


def processar(nome, raiz_lake="datalake", arquivo_config=cfg.ARQUIVO_PADRAO, raiz_projeto=RAIZ_PROJETO):
    """Rodada com trava por projeto: duas rodadas do mesmo projeto ao mesmo
    tempo se atropelariam (temporário, publicação, diário). A segunda para
    com mensagem clara; projetos diferentes rodam em paralelo sem problema.
    Trava esquecida por rodada morta há mais de 6h é considerada abandonada."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", str(nome)) or ".." in str(nome):
        raise ValueError(f"nome de projeto inválido: {nome!r} (sem '/' nem '..')")
    raiz = Path(raiz_lake)
    pasta_controle = raiz / CONTROLE
    pasta_controle.mkdir(parents=True, exist_ok=True)
    trava = pasta_controle / f".trava_{nome}.lock"
    try:
        fd = os.open(trava, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        idade_h = (time.time() - trava.stat().st_mtime) / 3600
        if idade_h < 6:
            raise PastaEmUso(
                f"já existe uma rodada de '{nome}' em andamento (trava em {trava}). "
                "Espere terminar e rode de novo; nada foi mexido.") from None
        trava.unlink(missing_ok=True)  # rodada morta há muito tempo: destrava
        fd = os.open(trava, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    try:
        os.write(fd, f"pid={os.getpid()} inicio={datetime.now().isoformat()}".encode())
        os.close(fd)
        return _processar_sem_trava(nome, raiz_lake, arquivo_config, raiz_projeto)
    except OSError as erro:
        if erro.errno == errno.ENOSPC:
            raise PastaEmUso(
                "o disco encheu no meio da rodada. Libere espaço e rode de novo: "
                "a versão publicada anterior continua no lugar.") from erro
        raise
    finally:
        trava.unlink(missing_ok=True)


def _processar_sem_trava(nome, raiz_lake="datalake", arquivo_config=cfg.ARQUIVO_PADRAO, raiz_projeto=RAIZ_PROJETO):
    inicio = time.time()
    raiz = Path(raiz_lake)
    # lake de antes da numeração: bronze -> 1_bronze... Se não deu para renomear, PARA: gravar agora
    # espalharia a mesma camada em duas pastas (ex.: gold antigo e 3_gold novo)
    erros_migracao = [m for m in migrar_pastas_antigas(raiz) if m.startswith("[ERRO]")]
    if erros_migracao:
        raise PastaEmUso(erros_migracao[0])
    projetos = cfg.carregar(arquivo_config)
    if nome not in projetos:
        raise KeyError(f"Projeto '{nome}' não existe em {arquivo_config}. Projetos: {', '.join(projetos)}")
    projeto = projetos[nome]
    linhas, repetidas = cfg.linhas_do_arquivo(arquivo_config)     # para cada erro dizer a linha do YAML
    problemas = cfg.verificar(nome, projeto, raiz_projeto, linhas, repetidas)
    if problemas:
        return _registrar_execucao(raiz, {"projeto": nome, "publicado": False, "erros_de_configuracao": problemas,
                                          "segundos": round(time.time() - inicio, 1)})

    pasta_bronze = raiz / BRONZE / nome
    # pasta que não existe OU que existe sem nenhuma planilha que as tabelas leiam (ex.: recém-criada
    # pelo 'criar'): é "ainda não chegou nada", não um erro de validação
    if not pasta_bronze.exists() or not _tem_planilha(pasta_bronze, projeto["tabelas"]):
        pasta_bronze.mkdir(parents=True, exist_ok=True)
        return _registrar_execucao(raiz, {"projeto": nome, "publicado": False, "sem_planilhas": str(pasta_bronze),
                                          "segundos": round(time.time() - inicio, 1)})

    resultado = {"projeto": nome, "tabelas": {}, "validacoes": [],
                 "bronze": conferir_bronze(pasta_bronze, projeto["tabelas"])}
    silver, quarentenas, duplicadas, qualidade, de_paras, erros_detalhados = {}, {}, {}, [], [], []
    for nt, t in projeto["tabelas"].items():
        bruto, leitura = ler_tabela(pasta_bronze, nt, t)
        s, q, dup, resumo, qual, dp, erros = tratar_tabela(bruto, t)
        silver[nt], quarentenas[nt], duplicadas[nt] = s, q, dup
        qualidade += [{"tabela": nt, **x} for x in qual]
        de_paras += [{"tabela": nt, **x} for x in dp]
        erros_detalhados += [{"tabela": nt, **x} for x in erros.to_dict("records")]
        resultado["tabelas"][nt] = {**resumo, **leitura}
        if leitura.get("linhagem"):
            for registro in leitura["linhagem"]:
                registro["projeto"] = nome
            gravar_linhagem(raiz / CONTROLE, leitura["linhagem"])
        limite = projeto.get("limite_quarentena_pct", 5)
        pct = 100 * resumo["quarentena"] / max(resumo["linhas_bronze"] - resumo["duplicadas"], 1)
        resultado["validacoes"].append((f"silver: {nt} com quarentena acima de {limite}%", round(pct, 2),
                                        pct <= limite))
        resultado["validacoes"].append((f"silver: {nt} sem nenhuma linha válida", len(s), len(s) > 0))
        # arquivo que não deu para ler BLOQUEIA: publicar sem ele faria os números caírem em silêncio
        for il in leitura["ilegiveis"]:
            resultado["validacoes"].append((f"bronze: {il['arquivo']} não pôde ser lido ({il['motivo']})", 1, False))

    # ANTI-ADIVINHAÇÃO: só regra declarada/confirmada é avaliada; hipótese do
    # perfilamento sai como sugestão e nunca rejeita nem altera linha.
    sensiveis = colunas_sensiveis(projeto)
    regras_aplicadas, regras_pendentes = regras_declaradas_projeto(projeto)
    chaves_cfg = {nt: cfg._lista(t.get("chave"))
                  for nt, t in projeto["tabelas"].items()}
    declaradas_cfg = {nt: {"descricao": t.get("descricao", ""),
                           "chave": chaves_cfg[nt],
                           "colunas": t.get("colunas") or {}}
                      for nt, t in projeto["tabelas"].items()}
    perfil, sugestoes = perfilar_tabelas(silver, declaradas_cfg, sensiveis, chaves_cfg)
    violacoes = violacoes_legadas(erros_detalhados, duplicadas, sensiveis)
    violacoes += avaliar_regras(silver, regras_aplicadas, sensiveis, chaves_cfg)
    for nt in list(silver):
        rejeitados = indices_rejeitados(violacoes, nt)
        rejeitados = {i for i in rejeitados if i in silver[nt].index}
        if not rejeitados:
            continue
        motivos_por_linha = {}
        for v in violacoes:
            if v["tabela"] == nt and v["_indice"] in rejeitados:
                motivos_por_linha.setdefault(v["_indice"], []).append(
                    f"{v['coluna']}: {v['mensagem']} (regra {v['regra_id']})")
        novas_q = []
        for idx in sorted(rejeitados, key=str):
            linha_s = silver[nt].loc[idx]
            registro = {"_arquivo": linha_s.get("_arquivo"), "_linha": linha_s.get("_linha"),
                        "motivos": "; ".join(motivos_por_linha.get(idx, []))}
            for coluna in projeto["tabelas"][nt]["colunas"]:
                registro[f"original_{coluna}"] = linha_s.get(coluna)
            novas_q.append(registro)
        quarentenas[nt] = pd.concat([quarentenas[nt], pd.DataFrame(novas_q)],
                                    ignore_index=True)
        silver[nt] = silver[nt].drop(index=list(rejeitados)).reset_index(drop=True)
        resultado["tabelas"][nt]["quarentena"] += len(rejeitados)
        resultado["tabelas"][nt]["linhas_silver"] = len(silver[nt])
        limite = projeto.get("limite_quarentena_pct", 5)
        pct = 100 * resultado["tabelas"][nt]["quarentena"] / max(
            resultado["tabelas"][nt]["linhas_bronze"]
            - resultado["tabelas"][nt]["duplicadas"], 1)
        resultado["validacoes"] = [
            (nome_v, round(pct, 2), pct <= limite)
            if nome_v.startswith(f"silver: {nt} com quarentena") else
            (nome_v, len(silver[nt]), len(silver[nt]) > 0)
            if nome_v == f"silver: {nt} sem nenhuma linha válida" else
            (nome_v, valor_v, ok_v)
            for nome_v, valor_v, ok_v in resultado["validacoes"]]

    modelo = projeto.get("modelo") or {}
    dims_cfg, fatos_cfg = modelo.get("dimensoes") or {}, modelo.get("fatos") or {}
    dims, fatos, sem_par = {}, {}, {}
    for nd, d in dims_cfg.items():
        dims[nd], conflitos = construir_dimensao(nd, d, silver)
        resultado["validacoes"].append((
            (f"gold: {nd} com atributo divergente para a mesma chave "
             f"(fica o mais frequente)"), conflitos, True))
        if d.get("enriquecer"):
            e = d["enriquecer"]
            dims[nd], sem_par[nd], preenchidas = enriquecer_dimensao(dims[nd], e, silver)
            faltam = int(sem_par[nd]["linhas_da_dimensao"].sum())
            pct = round(100 * faltam / preenchidas, 2) if preenchidas else 0.0
            limite = float(e.get("limite_sem_par_pct", 0))
            resultado["validacoes"].append(
                ((f"gold: {nd} sem par em '{e['tabela']}' (ligando {' + '.join(e['ligar'])}; "
                  f"limite {limite:g}%; achado {pct:g}%)"), faltam, pct <= limite))
    for nf, f in fatos_cfg.items():
        fatos[nf], info = construir_fato(nf, f, silver, dims_cfg, dims)
        grao = cfg._lista(f["grao"])
        repetidos = int(fatos[nf].duplicated(subset=grao).sum())
        resultado["validacoes"] += [
            (f"gold: {nf} com grão repetido", repetidos, repetidos == 0),
            (f"gold: {nf} com valores diferentes dentro do mesmo grão", info["conflitos_no_grao"],
             info["conflitos_no_grao"] == 0),
        ]
        # chave sem correspondência na dimensão (ex.: cliente do SAC que não está no cadastro):
        # por padrão, nenhuma é aceita; 'limite_orfas_pct' no fato aceita uma pequena margem,
        # e essas linhas ficam ligadas ao membro -1 "Não informado" (nada some do total)
        limite_orfas = float(f.get("limite_orfas_pct", 0))
        pct_orfas = round(100 * info["chaves_orfas"] / len(fatos[nf]), 2) if len(fatos[nf]) else 0.0
        resultado["validacoes"].append(
            (f"gold: {nf} com chave sem correspondência na dimensão"
             + (f" (limite {limite_orfas:g}%; achado {pct_orfas:g}%)" if limite_orfas else ""),
             info["chaves_orfas"], pct_orfas <= limite_orfas if limite_orfas else info["chaves_orfas"] == 0))
        if f.get("data"):
            sem_data = int(fatos[nf]["data"].isna().sum())
            resultado["validacoes"].append((f"gold: {nf} com data vazia", sem_data, sem_data == 0))
        for m, agg in cfg.normalizar_medidas(f.get("medidas")).items():
            if agg == "soma":
                diferenca = abs(float(fatos[nf][m].sum()) - float(silver[f["tabela"]][m].sum()))
                resultado["validacoes"].append((f"gold: soma de {nf}.{m} igual à do silver", round(diferenca, 2),
                                                diferenca < 0.01))

    series_de_datas = [fatos[nf]["data"] for nf in fatos if "data" in fatos[nf]]
    datas = pd.concat(series_de_datas, ignore_index=True) if series_de_datas else []  # projeto sem data: sem calendário
    calendario, _ponte = construir_calendario(datas, cfg.carregar_eventos(projeto, raiz_projeto))

    relatorios = {}
    for nr, r in (projeto.get("relatorios") or {}).items():
        relatorios[nr] = construir_relatorio(r, fatos, dims, dims_cfg, fatos_cfg, calendario)

    resultado["publicado"] = all(ok for _, _, ok in resultado["validacoes"])
    resultado["dimensoes"] = {nd: len(df) - 1 for nd, df in dims.items()}
    resultado["fatos"] = {nf: len(df) for nf, df in fatos.items()}
    resultado["relatorios"] = list(relatorios)

    tmp = raiz / f".tmp_{nome}_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    if tmp.exists() and not apagar_pasta(tmp):
        raise PastaEmUso(f"não consegui limpar a pasta temporária {tmp}: outro programa está usando. "
                         "Feche e rode de novo.")
    validacoes_df = pd.DataFrame(resultado["validacoes"], columns=["validacao", "valor", "aprovada"])
    if resultado["publicado"]:
        # LGPD: mascaramento opcional declarado no projeto, só nas cópias
        # publicadas (fatos/relatórios já foram calculados com o dado íntegro).
        sensiveis = colunas_sensiveis(projeto)
        silver_pub = mascarar_tabelas(silver, sensiveis)
        quarentenas_pub = mascarar_tabelas(quarentenas, sensiveis)
        dims_pub = mascarar_tabelas(dims, sensiveis)
        # LGPD em TODOS os entregáveis: fato, duplicadas e relatórios agregados
        # também carregam coluna pessoal (degenerada/agrupamento) e precisam
        # sair mascarados — era o vazamento silencioso do Gold.
        fatos_pub = mascarar_tabelas(fatos, sensiveis)
        duplicadas_pub = mascarar_tabelas(duplicadas, sensiveis)
        # SILVER: Parquet por tabela + UM Excel com uma aba por tabela
        for nt, s in silver_pub.items():
            gravar_parquet(s, tmp / "silver", nt)
        escrever_excel(abas_que_cabem(silver_pub), tmp / "silver" / f"{nome}_dados.xlsx")
        abas_quarentena = {f"quarentena_{nt}": q for nt, q in quarentenas_pub.items() if len(q)}
        resumo_df = pd.DataFrame([{"tabela": nt, **{k: v for k, v in r.items() if not isinstance(v, list)}}
                                  for nt, r in resultado["tabelas"].items()])
        avisos = pd.DataFrame([{"tabela": nt, **a} for nt, r in resultado["tabelas"].items() for a in r["avisos"]])
        copias = pd.DataFrame([{"tabela": nt, **c} for nt, r in resultado["tabelas"].items() for c in r["copias"]])
        escrever_excel({"resumo": resumo_df, "colunas": pd.DataFrame(qualidade),
                        "de_para": pd.DataFrame(de_paras, columns=["tabela", "coluna", "como_chegou", "padronizado"]),
                        "avisos_de_colunas": avisos if len(avisos) else pd.DataFrame({"aviso": ["nenhum"]}),
                        "arquivos_copiados": copias if len(copias) else pd.DataFrame({"aviso": ["nenhum"]}),
                        "arquivos_fora_das_regras": pd.DataFrame(
                            [{"arquivo": a, "situacao": "nenhuma tabela lê este arquivo"} for a in resultado["bronze"]["sem_tabela"]]
                            + [{"arquivo": a, "situacao": "lido por duas tabelas"} for a in resultado["bronze"]["em_duas"]]
                            or [{"arquivo": "nenhum", "situacao": "todo arquivo do bronze é lido por uma tabela"}]),
                        "validacoes": validacoes_df,
                        **{f"sem_par_{nd}"[:31]: (df if len(df) else pd.DataFrame(
                            {"aviso": [f"todas as linhas de {nd} acharam par em '{dims_cfg[nd]['enriquecer']['tabela']}'"]}))
                           for nd, df in sem_par.items()},
                        **abas_quarentena},
                       tmp / "silver" / f"{nome}_qualidade.xlsx", legivel=True)
        # GOLD: star schema em Parquet (uma tabela por arquivo) + UM Excel com uma aba por tabela
        (tmp / "gold").mkdir(parents=True, exist_ok=True)   # projeto só com tabelas (sem modelo) também tem gold
        modelo = {**dims_pub, **({"dim_calendario": calendario} if len(calendario) else {}), **fatos_pub}
        for nm, df in modelo.items():
            gravar_parquet(df, tmp / "gold" / "modelo", nm)
        escrever_livro_modelo(dims_pub, fatos_pub, calendario, projeto, tmp / "gold" / f"{nome}_modelo.xlsx")
        # relatórios: UM Excel (índice + uma aba cada) e os JSON que o painel web lê
        relatorios = {nr: (ordenar_relatorio(df, projeto["relatorios"][nr], f), f) for nr, (df, f) in relatorios.items()}
        relatorios_pub = {nr: (mascarar_tabelas({"_": df}, sensiveis)["_"], f)
                          for nr, (df, f) in relatorios.items()}
        if relatorios:
            escrever_livro_relatorios(relatorios_pub, projeto, tmp / "gold" / f"{nome}_relatorios.xlsx", nome)
        # o RELATÓRIO COMPLETO de negócio (visão executiva, indicadores, tendências, segmentos,
        # descobertas e previsão). Erros, qualidade e modelagem ficam em entregáveis próprios.
        # Se ele falhar, os dados (já validados)
        # continuam publicados e o erro aparece na tela.
        qualidade_ctx = _qualidade_planilha(
            nome, projeto, resultado, silver, dims, fatos, violacoes, perfil,
            sugestoes, regras_aplicadas, regras_pendentes, sensiveis, raiz)
        resultado["qualidade_resumo"] = qualidade_ctx["resumo"]
        try:
            escrever_relatorio_completo({
                # registro de modelos mora no 5_controle do lake, não na pasta
                # temporária de publicação (que não tem 3_gold no caminho)
                "registro_modelos": str(raiz / "5_controle" / "registro_modelos.jsonl"),
                "_qualidade": qualidade_ctx,
                "nome": nome, "projeto": projeto, "resultado": resultado, "silver": silver_pub,
                "quarentenas": quarentenas_pub, "duplicadas": duplicadas_pub, "erros_detalhados": erros_detalhados,
                "qualidade": qualidade, "de_paras": de_paras, "dims": dims_pub,
                "fatos": fatos_pub, "calendario": calendario, "relatorios": relatorios_pub},
                tmp / "gold" / f"{nome}_relatorio_completo.xlsx")
        except Exception as erro:  # noqa: BLE001 - o relat?rio nunca derruba a publica??o dos dados
            resultado["aviso_relatorio_completo"] = f"{type(erro).__name__}: {erro}"
        try:
            contagens_q = {"linhas_recebidas": qualidade_ctx["registro"]["linhas_recebidas"],
                           "linhas_aproveitadas": qualidade_ctx["registro"]["linhas_aproveitadas"]}
            escrever_relatorio_erros_unificado(
                qualidade_ctx, tmp / "gold" / f"{nome}_relatorio_erros.xlsx",
                duplicadas=_duplicadas_df(duplicadas_pub, projeto, sensiveis),
                de_paras=pd.DataFrame(de_paras).rename(columns={
                    "tabela": "Tabela", "coluna": "Campo",
                    "como_chegou": "Grafia recebida", "padronizado": "Grafia adotada"})
                if de_paras else pd.DataFrame(),
                atipicos=alertas_atipicos(silver_pub, projeto),
                contagens=contagens_q, projeto=projeto)
            escrever_relatorio_governanca_unificado(
                qualidade_ctx, tmp / "gold" / f"{nome}_governanca_rastreabilidade.xlsx",
                projeto=projeto)
            escrever_arquivo_devolucao(
                qualidade_ctx, tmp / "gold" / f"{nome}_devolucao_erros.xlsx")
            escrever_regras_sugeridas_yaml(
                tmp / "gold" / f"{nome}_regras_sugeridas.yaml",
                sugestoes, regras_pendentes)
            gravar_auditoria_jsonl(tmp / "gold" / f"{nome}_auditoria.jsonl",
                                   qualidade_ctx)
        except Exception as erro:  # noqa: BLE001 - erros/governança não bloqueiam os dados
            resultado["aviso_relatorio_erros"] = f"{type(erro).__name__}: {erro}"
        # o guia do star schema e do Power BI deste projeto (medidas DAX, ligações, números para validar).
        # Como o relatório completo, é um extra: se falhar, os dados (já validados) são publicados assim mesmo
        try:
            gerar_guia(nome, projeto, dims_pub, fatos_pub, calendario, relatorios_pub, raiz / GOLD / nome,
                       tmp / "gold" / f"{nome}_guia_power_bi.md")
        except Exception as erro:   # noqa: BLE001 - o guia nunca derruba a publicação dos dados
            resultado["aviso_guia_power_bi"] = f"{type(erro).__name__}: {erro}"
        (tmp / "gold" / "_painel").mkdir(parents=True, exist_ok=True)
        gravar_fluxo(projeto, resultado, quarentenas_pub, dims_pub, fatos_pub, dims_cfg, fatos_cfg, tmp / "gold" / "_painel" / "_fluxo.json")
        for nr, (df, formatos) in relatorios_pub.items():
            gravar_json_relatorio(df, formatos, projeto["relatorios"][nr], tmp / "gold" / "_painel" / f"{nr}.json")
        # confere as DUAS pastas antes de trocar qualquer uma: com o relatório do gold aberto no Excel,
        # publicar só o silver deixaria silver novo e gold velho (números que não batem entre si)
        abertos = _arquivos_abertos(raiz / SILVER / nome) + _arquivos_abertos(raiz / GOLD / nome)
        if abertos:
            apagar_pasta(tmp)
            nomes = ", ".join(a.name for a in abertos[:3]) + (" ..." if len(abertos) > 3 else "")
            raise PastaEmUso(f"não publiquei: {nomes} está aberto (Excel?). Feche e rode de novo. "
                             "O silver e o gold anteriores continuam intactos e iguais entre si.")
        publicar(tmp / "silver", raiz / SILVER / nome)
        publicar(tmp / "gold", raiz / GOLD / nome)
        apagar_pasta(tmp)
        try:
            gravar_auditoria_jsonl(raiz / CONTROLE / "auditoria_qualidade.jsonl",
                                   qualidade_ctx)
        except OSError as erro_auditoria:
            resultado["aviso_auditoria"] = str(erro_auditoria)
    else:
        # Não publicou: erros e governança vão para a pasta de controle, para a
        # linha rejeitada continuar contada e rastreável mesmo sem publicação.
        try:
            qualidade_ctx = _qualidade_planilha(
                nome, projeto, resultado, silver, dims, fatos, violacoes, perfil,
                sugestoes, regras_aplicadas, regras_pendentes, sensiveis, raiz)
            resultado["qualidade_resumo"] = qualidade_ctx["resumo"]
            pasta_controle = raiz / CONTROLE
            pasta_controle.mkdir(parents=True, exist_ok=True)
            escrever_relatorio_erros_unificado(
                qualidade_ctx, pasta_controle / f"{nome}_relatorio_erros.xlsx",
                duplicadas=_duplicadas_df(duplicadas, projeto, sensiveis),
                atipicos=alertas_atipicos(
                    mascarar_tabelas(silver, sensiveis), projeto),
                contagens={"linhas_recebidas":
                           qualidade_ctx["registro"]["linhas_recebidas"],
                           "linhas_aproveitadas":
                           qualidade_ctx["registro"]["linhas_aproveitadas"]},
                projeto=projeto)
            escrever_relatorio_governanca_unificado(
                qualidade_ctx,
                pasta_controle / f"{nome}_governanca_rastreabilidade.xlsx",
                projeto=projeto)
            gravar_auditoria_jsonl(pasta_controle / "auditoria_qualidade.jsonl",
                                   qualidade_ctx)
        except Exception as erro:  # noqa: BLE001
            resultado["aviso_relatorio_erros"] = f"{type(erro).__name__}: {erro}"

    resultado["segundos"] = round(time.time() - inicio, 1)
    _registrar_execucao(raiz, resultado)
    return resultado


COLUNAS_CONTROLE = ["quando", "projeto", "publicado", "motivo", "linhas_bronze", "duplicadas", "quarentena",
                    "linhas_silver", "validacoes_reprovadas", "segundos"]


def motivo_de_nao_publicar(r):
    """Uma frase curta com o porquê de um projeto não ter publicado (vazio quando publicou)."""
    if r.get("publicado"):
        return ""
    for chave in ("erros_de_execucao", "erros_de_configuracao"):
        if r.get(chave):
            return str(r[chave][0])[:300]
    if r.get("sem_planilhas"):
        return "sem planilhas na pasta do projeto"
    reprovadas = [nome for nome, _, ok in r.get("validacoes", []) if not ok]
    return ("validação reprovada: " + reprovadas[0])[:300] if reprovadas else "não publicado"


def _registrar_execucao(raiz, r):
    """
    O DIÁRIO DE BORDO (5_controle/execucoes.csv): UMA linha por projeto a cada rodada, publicada
    ou não, com o motivo. É um arquivo só para todos os projetos (a coluna 'projeto' separa).
    Rodada que falhou antes de começar (fonte de sistema fora do ar, regra errada) também entra.
    """
    if r.get("_registrado"):
        return r
    pasta = Path(raiz) / CONTROLE
    pasta.mkdir(parents=True, exist_ok=True)
    tabelas = (r.get("tabelas") or {}).values()
    linha = pd.DataFrame([{
        "quando": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "projeto": r["projeto"],
        "publicado": bool(r.get("publicado")),
        "motivo": motivo_de_nao_publicar(r),
        "linhas_bronze": sum(t["linhas_bronze"] for t in tabelas),
        "duplicadas": sum(t["duplicadas"] for t in tabelas),
        "quarentena": sum(t["quarentena"] for t in tabelas),
        "linhas_silver": sum(t["linhas_silver"] for t in tabelas),
        "validacoes_reprovadas": sum(1 for v in r.get("validacoes", []) if not v[2]),
        "segundos": r.get("segundos", 0),
    }], columns=COLUNAS_CONTROLE)
    arquivo = pasta / "execucoes.csv"

    def gravar():
        if arquivo.exists():
            with open(arquivo, encoding="utf-8-sig") as f:
                cabecalho = f.readline().strip().split(";")
            if cabecalho != COLUNAS_CONTROLE:      # diário do formato antigo (sem 'motivo'): guarda e começa outro
                arquivo.rename(pasta / f"execucoes_ate_{datetime.now():%Y%m%d_%H%M%S}.csv")
        linha.to_csv(arquivo, mode="a", header=not arquivo.exists(), index=False, sep=";", encoding="utf-8-sig")

    try:
        _tentar(gravar)
    except PermissionError:
        # o diário aberto no Excel não pode desfazer nem esconder uma publicação que já aconteceu: só avisa
        r["aviso_controle"] = (f"o diário {arquivo} está aberto em outro programa (Excel?): esta rodada não "
                               "foi anotada nele. Feche o arquivo; as próximas rodadas são anotadas normalmente.")
    r["_registrado"] = True
    return r
