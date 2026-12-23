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
import json
import os
import re
import socket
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
from motor_lake.privacidade import (colunas_sensiveis, mascarar_tabelas,
                                    mascarar_valor, sensiveis_para_relatorio)
from motor_lake import config as cfg
from motor_lake.caminhos import BRONZE, CONTROLE, GOLD, SILVER, migrar_pastas_antigas
from motor_lake.design import (FORMATO_EXCEL, NAVY, configurar_pagina,
                               largura_coluna_numero, tipo_sem_milhar)
from motor_lake.excel_saida import _legivel, escrever_livro_modelo, escrever_livro_relatorios
from motor_lake.guia_modelo import gerar_guia
from motor_lake.limpeza import (
    CONVERSORES,
    chave_texto,
    de_para_por_frequencia,
    ponto_e_milhar,
    virgula_e_milhar,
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
# .ndjson/.jsonl/.tsv/.xltx/.xltm o leitor já sabia ler, mas fora desta
# lista o arquivo era ignorado em silêncio no Bronze (nem entrava, nem
# aparecia como "sem tabela" na conferência)
EXTENSOES = {".xlsx", ".xlsm", ".xls", ".xltx", ".xltm", ".csv", ".tsv",
             ".parquet", ".json", ".jsonl", ".ndjson", ".zip"}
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


def _dentro_da_pasta(caminho, pasta) -> bool:
    """O arquivo resolvido mora dentro da pasta (sem '../' nem symlink fora)?

    A validação da configuração já recusa padrão que sai da pasta; isto é a
    segunda trava, para padrão montado por código ou symlink plantado no
    Bronze apontando para fora do lake.
    """
    try:
        return Path(caminho).resolve().is_relative_to(Path(pasta).resolve())
    except (OSError, RuntimeError):
        return False


def _casa_padrao(relativo: str, padrao: str) -> bool:
    """Casa caminho relativo com o padrão glob, sem depender da caixa.

    No Windows/OneDrive o sistema de arquivos ignora maiúsculas e
    'vendas_*.csv' acha 'Vendas_2027.CSV'; no Linux, Path.glob não achava
    e o arquivo sumia da rodada em silêncio. A regra vale igual nos dois.
    """
    import fnmatch

    partes_rel = relativo.split("/")
    partes_pad = padrao.replace("\\", "/").split("/")

    def casa(i_rel, i_pad):
        if i_pad == len(partes_pad):
            return i_rel == len(partes_rel)
        if partes_pad[i_pad] == "**":
            return any(casa(j, i_pad + 1)
                       for j in range(i_rel, len(partes_rel) + 1))
        if i_rel >= len(partes_rel):
            return False
        return (fnmatch.fnmatchcase(partes_rel[i_rel].casefold(),
                                    partes_pad[i_pad].casefold())
                and casa(i_rel + 1, i_pad + 1))

    return casa(0, 0)


def _glob_sem_caixa(pasta, padrao):
    pasta = Path(pasta)
    if not pasta.is_dir():
        return []
    return [p for p in pasta.rglob("*")
            if _casa_padrao(p.relative_to(pasta).as_posix(), padrao or "*")]


def listar_arquivos(pasta, padrao):
    """Arquivos da pasta bronze, em ordem de chegada, sem cópias de conteúdo idêntico."""
    # um padrão com pasta curinga ('*/*.xlsx', '**/*.xlsx') também acharia _fora/ e _historico/: ficam de fora
    candidatos = [p for p in _glob_sem_caixa(pasta, padrao or "*")
                  if p.is_file() and p.suffix.lower() in EXTENSOES and not p.name.startswith("~$")
                  and _dentro_da_pasta(p, pasta)
                  and not _fora_da_esteira(p, pasta)]
    candidatos.sort(key=lambda p: (p.stat().st_mtime, p.name))
    vistos, validos, copias = {}, [], []
    for p in candidatos:
        # partição no caminho (ano=2024/ × ano=2025/) é dado: conteúdo
        # idêntico em partições diferentes NÃO é cópia
        relativo = p.relative_to(pasta).as_posix()
        particoes = tuple(parte for parte in relativo.split("/")[:-1]
                          if "=" in parte)
        chave_hash = (_hash(p), particoes)
        if chave_hash in vistos:
            copias.append({"arquivo": relativo,
                           "copia_de": vistos[chave_hash]})
        else:
            vistos[chave_hash] = relativo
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
        for p in _glob_sem_caixa(pasta, padrao_da_tabela(t)):
            if p.is_file() and _dentro_da_pasta(p, pasta) \
                    and not _fora_da_esteira(p, pasta):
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
        # '**': fonte nuvem com vários arquivos preserva subpastas
        # (partição ano=2026/...); com '/*' o arquivo da subpasta era
        # baixado e nunca lido — sumia da rodada em silêncio
        return f"{t['fonte']}/**"
    return "*"


def _tem_planilha(pasta, tabelas):
    """Alguma tabela do projeto tem pelo menos um arquivo para ler na pasta do bronze?"""
    pasta = Path(pasta)
    return any(p.is_file() and p.suffix.lower() in EXTENSOES and not p.name.startswith("~$")
               and _dentro_da_pasta(p, pasta) and not _fora_da_esteira(p, pasta)
               for t in tabelas.values()
               for p in _glob_sem_caixa(pasta, padrao_da_tabela(t)))


def _particoes_do_caminho(pasta_bronze, caminho) -> dict:
    """Partições Hive do caminho (``ano=2024/regiao=Sul/part.parquet``).

    Dataset particionado guarda a coluna SÓ no nome da pasta: sem isto a
    coluna chegava ausente e a linha inteira ia para a quarentena (ou o
    recorte sumia em silêncio)."""
    import urllib.parse

    particoes = {}
    try:
        relativo = Path(caminho).relative_to(pasta_bronze)
    except ValueError:
        return particoes
    for parte in relativo.parts[:-1]:
        nome, sep, valor = parte.partition("=")
        if sep and nome and not nome.startswith("_"):
            valor = urllib.parse.unquote(valor)
            particoes[nome] = None if valor == "__HIVE_DEFAULT_PARTITION__" \
                else valor
    return particoes


def _delta_ativos(pasta_bronze, arquivos):
    """Log Delta (``_delta_log``) entre os arquivos casados.

    Sem ler o log, arquivo removido pela origem (DELETE/UPDATE do Delta)
    ressuscitava na rodada: linha apagada voltava ao relatório. Devolve
    (arquivos_ativos, particoes_por_arquivo, problemas): dataset com log
    ilegível/não suportado NÃO é lido pela metade — sai nomeado."""
    import json as _json
    import urllib.parse

    pasta_bronze = Path(pasta_bronze)
    raizes = {}
    for caminho in arquivos:
        for pai in caminho.parents:
            if pai == pasta_bronze.parent:
                break
            if (pai / "_delta_log").is_dir():
                raizes.setdefault(pai, []).append(caminho)
                break
            if pai == pasta_bronze:
                break
    if not raizes:
        return arquivos, {}, []
    fora, particoes, problemas = set(), {}, []
    for raiz, do_dataset in raizes.items():
        ativos: dict[str, dict] = {}
        erro = None
        log_dir = raiz / "_delta_log"
        versoes = {}
        for item in log_dir.iterdir():
            m = re.match(r"(\d{20})(\..*)?\.json$", item.name)
            if m:
                versoes.setdefault(int(m.group(1)), []).append(("json", item))
            elif item.name.endswith(".checkpoint.parquet"):
                m = re.match(r"(\d{20})", item.name)
                if m:
                    versoes.setdefault(int(m.group(1)), []).append(
                        ("checkpoint", item))
        if not versoes:
            erro = "pasta _delta_log sem log legível"
        elif sorted(versoes) != list(range(min(versoes),
                                            max(versoes) + 1)):
            # buraco no log (v0 e v2 sem v1): o remove perdido
            # ressuscitaria linha apagada — dataset sai nomeado
            faltam = [v for v in range(min(versoes), max(versoes) + 1)
                      if v not in versoes]
            erro = (f"log Delta com buraco: faltam as versões {faltam} "
                    "(arquivo removido na origem poderia ressuscitar)")
        for versao in sorted(versoes):
            if erro:
                break
            for tipo, item in sorted(versoes[versao]):
                acoes = []
                try:
                    if tipo == "json":
                        acoes = [_json.loads(linha) for linha in
                                 item.read_text(encoding="utf-8").splitlines()
                                 if linha.strip()]
                    else:
                        import pyarrow.parquet as pq
                        tabela = pq.read_table(item).to_pylist()
                        acoes = [{k: v for k, v in linha.items() if v}
                                 for linha in tabela]
                except Exception as e:  # noqa: BLE001 - vira problema nomeado
                    erro = f"log {item.name} ilegível ({type(e).__name__})"
                    break
                for acao in acoes:
                    if not isinstance(acao, dict):
                        continue
                    if isinstance(acao.get("protocol"), dict):
                        bruto = acao["protocol"].get("minReaderVersion")
                        try:
                            versao_leitor = int(bruto or 1)
                        except (TypeError, ValueError):
                            erro = (f"protocolo Delta malformado: "
                                    f"minReaderVersion={bruto!r}")
                            break
                        if versao_leitor > 1:
                            erro = ("protocolo Delta minReaderVersion "
                                    f"{bruto} não suportado (deletion "
                                    "vectors/column mapping)")
                            break
                    add = acao.get("add")
                    if isinstance(add, dict) and add.get("path"):
                        if add.get("deletionVector"):
                            erro = "deletion vector no log Delta não suportado"
                            break
                        ativos[urllib.parse.unquote(str(add["path"]))] = \
                            add.get("partitionValues") or {}
                    remove = acao.get("remove")
                    if isinstance(remove, dict) and remove.get("path"):
                        ativos.pop(urllib.parse.unquote(str(remove["path"])),
                                   None)
        if erro:
            problemas.append({"arquivo": f"{raiz.name}/_delta_log",
                              "motivo": f"dataset Delta não lido: {erro}; "
                                        "exporte como Parquet simples ou "
                                        "atualize o leitor"})
            fora.update(do_dataset)
            continue
        for caminho in do_dataset:
            relativo = caminho.relative_to(raiz).as_posix()
            if relativo in ativos:
                particoes[caminho] = {k: v for k, v in
                                      ativos[relativo].items()}
            else:
                fora.add(caminho)  # removido no log: não ressuscita
    return [a for a in arquivos if a not in fora], particoes, problemas


def ler_tabela(pasta_bronze, nome_tabela, t):
    """Lê todos os arquivos da tabela e devolve os valores BRUTOS das colunas configuradas."""
    arquivos, copias = listar_arquivos(pasta_bronze, padrao_da_tabela(t))
    arquivos, particoes_delta, problemas_delta = _delta_ativos(
        pasta_bronze, arquivos)
    colunas_cfg = t["colunas"]
    blocos, avisos, linhagem = [], [], []
    ilegiveis = list(problemas_delta)
    # compaction declarada: muitos arquivos pequenos consolidados num
    # Parquet em _compactado/ com manifesto e origem por linha; os
    # originais nunca são apagados e os cobertos são pulados (sem
    # duplicar). Consolidado inválido (origem sumiu/mudou) é ignorado
    # inteiro e a leitura volta aos originais presentes.
    arquivos_todos = list(arquivos)
    entradas = []  # (ordem, nome, df, colunas, arquivo_linha, linha_linha, ausentes_linha)
    resumo_compaction = None
    from motor_lake.compaction import (ErroCompaction, compactar,
                                       compaction_declarada,
                                       minimo_arquivos, usar_compactado)
    if compaction_declarada(t):
        minimo = minimo_arquivos(t)
        df_comp, manifesto_comp, cobertos = usar_compactado(
            pasta_bronze, nome_tabela, arquivos)
        restantes = [a for a in arquivos if a not in cobertos]
        if len(restantes) >= minimo and len(arquivos) >= minimo:
            particoes_todos = {
                a: {**_particoes_do_caminho(pasta_bronze, a),
                    **(particoes_delta.get(a) or {})} for a in arquivos}
            try:
                manifesto_comp = compactar(
                    pasta_bronze, nome_tabela, arquivos, t,
                    particoes_por_arquivo=particoes_todos)
                df_comp, manifesto_comp, cobertos = usar_compactado(
                    pasta_bronze, nome_tabela, arquivos)
                restantes = [a for a in arquivos if a not in cobertos]
            except ErroCompaction:
                # ilegível no meio: nada consolidado; a leitura
                # normal abaixo reporta o ilegível e bloqueia
                df_comp, manifesto_comp, cobertos = None, None, set()
                restantes = list(arquivos)
        if df_comp is not None and manifesto_comp:
            colunas_comp = [c for c in df_comp.columns
                            if c not in ("_arquivo_origem",
                                         "_linha_origem")]
            # ausentes por linha: coluna obrigatória que o arquivo
            # de origem daquela linha não tinha
            ausentes_por_arquivo = {}
            for registro in manifesto_comp["arquivos"]:
                disponiveis_reg = {chave_texto(c)
                                   for c in registro.get("colunas")
                                   or []}
                ausentes_por_arquivo[registro["nome"]] = ",".join(
                    nome for nome, c in colunas_cfg.items()
                    if (c or {}).get("obrigatoria") and not any(
                        chave_texto(o) in disponiveis_reg
                        for o in _origens(c, nome)))
                linhagem.append(registro_de_leitura(
                    {"arquivo": registro["nome"],
                     "formato": "compactado",
                     "sha256": registro.get("sha256"),
                     "tamanho_bytes": registro.get("tamanho_bytes"),
                     "linhas_lidas": registro.get("linhas"),
                     "colunas": registro.get("colunas")},
                    tabela=nome_tabela,
                    regra=f"compaction minimo_arquivos={minimo} "
                          f"arquivos={padrao_da_tabela(t)}"))
            entradas.append((
                0, f"_compactado/{nome_tabela}.parquet",
                df_comp.drop(columns=["_arquivo_origem",
                                      "_linha_origem"]),
                colunas_comp, df_comp["_arquivo_origem"],
                df_comp["_linha_origem"],
                df_comp["_arquivo_origem"].map(
                    ausentes_por_arquivo).fillna("")))
            resumo_compaction = (
                f"{len(manifesto_comp['arquivos'])} arquivos "
                f"consolidados em _compactado/{nome_tabela}.parquet "
                f"({manifesto_comp['linhas_total']} linhas; "
                "originais mantidos, cobertos pulados sem duplicar)")
            arquivos = restantes
    for ordem, caminho in enumerate(arquivos, start=len(entradas)):
        try:
            lida = ler_planilha(caminho, aba=t.get("aba", 0),
                                cabecalho_linha=t.get("cabecalho_linha", 1),
                                remover_linha_total=bool(t.get("remover_linha_total")),
                                lista=t.get("lista"),
                                membro_zip=t.get("membro_zip"))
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
        # partição Hive/Delta: a coluna mora no caminho/log, não no arquivo
        particoes = {**_particoes_do_caminho(pasta_bronze, caminho),
                     **(particoes_delta.get(caminho) or {})}
        for nome_part, valor_part in particoes.items():
            if nome_part not in lida.df.columns:
                lida.df[nome_part] = valor_part
                lida.colunas.append(nome_part)
        entradas.append((ordem, caminho.name, lida.df, lida.colunas,
                         None, None, None))
    for ordem, nome_entrada, fonte, colunas_entrada, arquivo_linha, \
            linha_linha, ausentes_linha in entradas:
        disponiveis = {chave_texto(c): c for c in colunas_entrada}
        mapa, ausentes = {}, []
        for nome, c in colunas_cfg.items():
            achada = next((disponiveis[chave_texto(o)] for o in _origens(c, nome) if chave_texto(o) in disponiveis), None)
            if achada is None:
                ausentes.append(nome)
            mapa[nome] = achada
        usadas = {v for v in mapa.values() if v}
        extras = [c for c in colunas_entrada if c not in usadas and not c.startswith("coluna_")]
        if ausentes_linha is None and (ausentes or extras):
            avisos.append({"arquivo": nome_entrada, "colunas_ausentes": ", ".join(ausentes),
                           "colunas_ignoradas": ", ".join(extras)})
        # bloco direto do DataFrame lido: dict por linha em arquivo de
        # milhões estourava memória/tempo sem necessidade
        bloco = pd.DataFrame(index=fonte.index)
        for nome, origem in mapa.items():
            bloco[nome] = fonte[origem] if origem else None
        bloco["_arquivo"] = arquivo_linha.values \
            if arquivo_linha is not None else nome_entrada
        bloco["_linha"] = linha_linha.values \
            if linha_linha is not None else \
            (fonte.index + int(t.get("cabecalho_linha", 1)) + 1)
        bloco["_ordem"] = ordem
        bloco["_ausentes"] = ausentes_linha.values \
            if ausentes_linha is not None else ",".join(
                a for a in ausentes
                if (colunas_cfg[a] or {}).get("obrigatoria"))
        blocos.append(bloco)
    bruto = (pd.concat(blocos, ignore_index=True) if blocos
             else pd.DataFrame(columns=list(colunas_cfg) + ["_arquivo", "_linha", "_ordem", "_ausentes"]))
    leitura = {"arquivos": [a.name for a in arquivos_todos], "copias": copias,
               "avisos": avisos, "ilegiveis": ilegiveis,
               "linhagem": linhagem}
    if resumo_compaction:
        leitura["compaction"] = resumo_compaction
    return bruto, leitura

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


def tratar_tabela(bruto, t, regional=None):
    """Converte, padroniza, valida, remove duplicadas e separa a quarentena."""
    colunas_cfg = t["colunas"]
    chave = cfg._lista(t.get("chave"))
    colunas_limpo: dict = {}
    # motivos só para quem tem motivo: lista vazia por linha custava caro
    # em tabela de milhões (a maioria das linhas é válida)
    motivos: dict = {}
    qualidade, de_paras, erros_detalhados = [], [], []
    _linhas_origem = bruto["_linha"].to_numpy()
    _arquivos_origem = bruto["_arquivo"].to_numpy()
    _posicao = {idx: pos for pos, idx in enumerate(bruto.index)}

    def anotar(mascara, texto):
        campo = texto.split(":", 1)[0].strip()
        indices = bruto.index[mascara]
        if not len(indices):
            return
        valores = (bruto.loc[mascara, campo].tolist()
                   if campo in bruto.columns else [None] * len(indices))
        for i, valor in zip(indices, valores):
            motivos.setdefault(i, []).append(texto)
            pos = _posicao[i]
            erros_detalhados.append({
                "linha": _linhas_origem[pos],
                "arquivo": _arquivos_origem[pos],
                "campo": campo,
                "valor_recebido": valor,
                "problema": texto,
            })

    ausentes_mask = bruto["_ausentes"] != ""
    for i, quais in zip(bruto.index[ausentes_mask],
                        bruto.loc[ausentes_mask, "_ausentes"]):
        motivos.setdefault(i, []).append(
            f"coluna obrigatória ausente no arquivo: {quais}")

    for nome, c in colunas_cfg.items():
        c = c or {}
        tipo = c.get("tipo", "texto")
        obrigatoria = bool(c.get("obrigatoria")) or nome in chave
        # cache por valor único: data/categoria repetida milhões de vezes
        # converte uma vez só (1M de linhas: ~85s -> poucos segundos)
        cache: dict = {}

        def converter(v, tipo=tipo, milhar=None, virgula_milhar=False):
            # lista Parquet chega como ndarray (não-hasheável): a chave do
            # cache derrubava a rodada com TypeError cru
            try:
                hash(v)
                chave = (type(v).__name__, v)
            except TypeError:
                chave = None
            if chave is not None and chave in cache:
                return cache[chave]
            resultado = (CONVERSORES[tipo](v, milhar, virgula_milhar)
                         if tipo in ("numero", "inteiro")
                         else CONVERSORES[tipo](
                             v, c.get("fuso"),
                             c.get("formato_data")
                             or (regional or {}).get("formato_data"))
                         if tipo == "data" else CONVERSORES[tipo](v))
            # teto do cache: coluna de valor único (id, valor) enchia a
            # memória com milhões de entradas que nunca repetem
            if chave is not None and len(cache) < 100_000:
                try:
                    cache[chave] = resultado
                except TypeError:
                    pass
            return resultado

        milhar = ponto_e_milhar(bruto[nome]) if tipo in ("numero", "inteiro") else None
        virgula_milhar = virgula_e_milhar(bruto[nome]) \
            if tipo in ("numero", "inteiro") else False
        valores = invalido = None
        # via rápida: coluna só de texto converte cada valor ÚNICO uma vez e
        # mapeia de volta (tabela larga de milhões: célula a célula em
        # Python dominava o tempo). Tipo misto cai no caminho célula a célula.
        if pd.api.types.infer_dtype(bruto[nome]) in ("string", "unicode", "empty"):
            try:
                unicos = [u for u in bruto[nome].unique() if u is not None
                          and not (isinstance(u, float) and pd.isna(u))]
                if len(unicos) < max(len(bruto), 1):
                    conv = {u: converter(u, milhar=milhar, virgula_milhar=virgula_milhar) for u in unicos}
                    valores = bruto[nome].map(
                        {u: v for u, (v, _) in conv.items()}).astype(object)
                    valores = valores.where(valores.notna(), None)
                    invalido = bruto[nome].map(
                        {u: not ok for u, (_, ok) in conv.items()}
                    ).fillna(False).astype(bool)
            except TypeError:
                valores = invalido = None
        if valores is None:
            if tipo in ("numero", "inteiro"):
                convertidos = [converter(v, milhar=milhar, virgula_milhar=virgula_milhar) for v in bruto[nome]]
            else:
                convertidos = [converter(v) for v in bruto[nome]]
            valores = pd.Series([v for v, _ in convertidos],
                                index=bruto.index, dtype=object)
            invalido = pd.Series([not ok for _, ok in convertidos],
                                 index=bruto.index)
        info = {"coluna": nome, "tipo": tipo, "invalidos": int(invalido.sum())}

        if tipo == "texto":
            if c.get("mapa"):
                # de-para manual: {'Feminino': 'F'} (a comparação ignora acento, espaço e maiúscula)
                manual = {chave_texto(k): v for k, v in c["mapa"].items()}
                por_unico = {v: manual.get(chave_texto(v), v)
                             for v in valores.dropna().unique()}
                valores = valores.map(por_unico).where(valores.notna(), None)
            if c.get("padronizar"):
                mapa = de_para_por_frequencia(valores)
                antes = valores.dropna().nunique()
                # map por valor único (replace com dict grande é O(n x mapa))
                por_unico = {v: mapa.get(v, v) for v in valores.dropna().unique()}
                valores = valores.map(por_unico).where(valores.notna(), None)
                info["variacoes_unificadas"] = int(antes - valores.dropna().nunique())
                de_paras += [{"coluna": nome, "como_chegou": k, "padronizado": v}
                             for k, v in sorted(mapa.items(), key=lambda kv: (kv[1], kv[0])) if k != v]
            if c.get("maiusculas"):
                por_unico = {v: str(v).upper() for v in valores.dropna().unique()}
                valores = valores.map(por_unico).where(valores.notna(), None)
            if c.get("valores"):
                oficiais = {chave_texto(v): v for v in c["valores"]}
                por_unico = {v: oficiais.get(chave_texto(v), v)
                             for v in valores.dropna().unique()}
                fora_por_unico = {v: chave_texto(v) not in oficiais
                                  for v in por_unico}
                fora = valores.map(fora_por_unico).fillna(False).astype(bool)
                valores = valores.map(por_unico).where(valores.notna(), None)
                anotar(fora, f"{nome}: valor fora da lista permitida")
                info["fora_da_lista"] = int(fora.sum())
        elif c.get("valores"):
            # número, data, sim/não: compara depois de converter (a lista [1, 2, 3] aceita '2' e '2,0')
            permitidos = {CONVERSORES[tipo](x)[0] for x in c["valores"]}
            fora_por_unico = {v: v not in permitidos
                              for v in valores.dropna().unique()}
            fora = valores.map(fora_por_unico).fillna(False).astype(bool)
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
        colunas_limpo[nome] = valores
        info["preenchido_%"] = round(100 * (1 - vazio.mean()), 2) if len(vazio) else 0
        qualidade.append(info)

    limpo = pd.DataFrame(colunas_limpo, index=bruto.index)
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
    limpo["_motivos"] = pd.Series(
        {i: "; ".join(m) for i, m in motivos.items()},
        index=bruto.index, dtype=object).fillna("")

    # duplicadas: para cada chave, fica a melhor cópia (válida e mais completa)
    limpo["_valida"] = limpo["_motivos"] == ""
    limpo["_preenchidos"] = limpo[list(colunas_cfg)].notna().sum(axis=1)
    # desempate pela cópia MAIS RECENTE: arquivo corrigido que chega
    # depois vence a versão antiga de mesma completude
    limpo = limpo.sort_values(["_valida", "_preenchidos", "_ordem", "_linha"], ascending=[False, False, False, True])
    conflitos_grao = 0
    if chave:
        tem_chave = limpo[chave].notna().all(axis=1)
        primeira = ~limpo.duplicated(subset=chave, keep="first") | ~tem_chave
        # CONFLITO DE GRÃO: mesma chave, conteúdo diferente nas demais
        # colunas. Não é duplicada — é sinal de chave incompleta (ex.: ANS
        # sem a dimensão que separa os registros). Descartar publicava
        # total errado com nota alta; a linha FICA, é contada à parte e
        # penaliza a nota de qualidade até a chave ser corrigida.
        # Duplicada de verdade = conteúdo igual ou complementar (vazio
        # onde a cópia mantida tem valor).
        # Só divergência em coluna de dimensão (texto/data) é conflito de
        # grão: medida diferente com mesma chave é atualização/correção
        # (dedup mantém a melhor cópia, como sempre), dimensão diferente
        # é registro distinto que a chave não separa.
        outras = [c for c in colunas_cfg if c not in chave
                  and (colunas_cfg[c] or {}).get("tipo", "texto") in ("texto", "data")]
        if outras and (~primeira).any():
            referencias = {}
            for idx, linha_ref in limpo[primeira & tem_chave].iterrows():
                referencias.setdefault(tuple(linha_ref[chave]),
                                       []).append(linha_ref)
            for idx in limpo.index[~primeira]:
                linha_dup = limpo.loc[idx]
                refs = referencias.get(tuple(linha_dup[chave]))
                if not refs:
                    continue
                # duplicada se casa (igual/complementar) com ALGUMA
                # mantida; conflito só se diverge de TODAS — comparar
                # só com a primeira duplicava a cópia idêntica à segunda
                def diverge(ref):
                    return any(
                        pd.notna(linha_dup[c]) and pd.notna(ref[c])
                        and linha_dup[c] != ref[c] for c in outras)
                if all(diverge(ref) for ref in refs):
                    primeira.loc[idx] = True
                    conflitos_grao += 1
                    refs.append(linha_dup)
    else:
        primeira = pd.Series(True, index=limpo.index)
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

    # ESCALA/UNIDADE MISTURADA: coluna de unidade/escala com mais de um
    # valor (CVM: MIL × UNIDADE; ANP: R$/litro × R$/m³) faz qualquer soma
    # da coluna de valor sair errada em silêncio. Não convertemos sem
    # declaração (anti-adivinhação), mas o alerta é alto e penaliza a nota.
    alertas_escala = []
    for nome_col in colunas_cfg:
        partes = set(str(nome_col).lower().split("_"))
        if partes & {"unidade", "escala"} and nome_col in limpo:
            valores_unidade = sorted({str(v) for v in limpo[nome_col].dropna().unique()})
            if len(valores_unidade) > 1:
                alertas_escala.append(
                    f"escala/unidade misturada em '{nome_col}': "
                    f"{', '.join(valores_unidade[:6])} — somar a coluna de valor "
                    "sem converter mistura grandezas; declare a conversão no projeto")
    resumo = {"linhas_bronze": len(bruto), "duplicadas": len(duplicadas),
              "quarentena": len(quarentena), "linhas_silver": len(silver),
              "conflitos_grao": conflitos_grao,
              "alertas_escala": alertas_escala}
    return silver, quarentena, duplicadas, resumo, qualidade, de_paras, pd.DataFrame(erros_detalhados)


# =========================================================================
# SILVER -> GOLD (star schema)
# =========================================================================

def _nome_sk(dim):
    return "sk_" + (dim.removeprefix("dim_"))


def construir_dimensao(nome, d, silver):
    """Dimensão publicada: uma linha por chave (ou por versão, no
    SCD tipo 2) + membro -1 "Não informado".

    Atributo que muda para a mesma chave (cliente que mudou de
    cidade) NUNCA resolve calado:
    - scd {tipo: 2, vigencia_de: coluna}: cada versão vira linha com
      vigencia_de/vigencia_ate/vigente e sk próprio; o fato liga na
      versão vigente na data dele (histórico preservado).
    - scd {tipo: 1}: fica o valor mais recente (por vigencia_de, se
      declarada; senão a última ocorrência na fonte) e o histórico é
      reatribuído de propósito, declarado.
    - sem scd: fica o mais frequente SÓ como valor provisório e o
      conflito é devolvido contado para a validação da rodada
      reprovar a publicação até declarar tipo 1 ou tipo 2.
    Devolve (dim, info) com conflitos/tipo_scd/versoes contados.
    """
    chave = cfg._lista(d["chave"])
    # atributo igual à chave é declaração natural (dim_regiao: chave
    # regiao, atributos [regiao]): coluna duplicada derrubava o groupby
    # com ValueError cru
    atributos = [a for a in dict.fromkeys(cfg._lista(d.get("atributos")))
                 if a not in chave]
    scd = d.get("scd") if isinstance(d.get("scd"), dict) else {}
    tipo_scd = scd.get("tipo")
    if tipo_scd not in (None, 1, 2):
        raise ValueError(
            f"dimensão '{nome}': scd.tipo {tipo_scd!r} não suportado "
            "(use 1 para sobrescrever ou 2 para versões com vigência)")
    vig_de, vig_ate = scd.get("vigencia_de"), scd.get("vigencia_ate")
    extras = [c for c in (vig_de, vig_ate)
              if c and c not in chave + atributos]
    fonte = silver[d["tabela"]]
    faltando = [c for c in chave + atributos + extras
                if c not in fonte.columns]
    if faltando:
        raise ValueError(
            f"dimensão '{nome}': coluna(s) {faltando} não existe(m) "
            f"na tabela '{d['tabela']}'")
    base = fonte[chave + atributos + extras].dropna(
        subset=chave).copy()
    base["_ordem"] = np.arange(len(base))
    grupos = base.groupby(chave, dropna=False, sort=True)
    conflitos_atributo = sum(
        int((grupos[a].nunique(dropna=True) > 1).sum())
        for a in atributos)
    if tipo_scd == 2:
        if not vig_de:
            raise ValueError(
                f"dimensão '{nome}': SCD tipo 2 pede vigencia_de "
                "(coluna de data em que cada versão passou a valer)")
        base["vigencia_de"] = pd.to_datetime(
            base[vig_de], errors="coerce").dt.normalize()
        sem_data = int(base["vigencia_de"].isna().sum())
        if sem_data:
            raise ValueError(
                f"dimensão '{nome}': {sem_data} linha(s) sem "
                f"'{vig_de}' válido — versão sem data de vigência "
                "não tem como ser escolhida pelo fato; corrija a "
                "fonte ou declare scd tipo 1")
        if vig_ate:
            base["_ate_fonte"] = pd.to_datetime(
                base[vig_ate], errors="coerce").dt.normalize()
        cols_versao = chave + atributos + ["vigencia_de"] + \
            (["_ate_fonte"] if vig_ate else [])
        versoes = base[cols_versao].drop_duplicates()
        # mesma chave, mesma vigência, atributos diferentes: não há
        # regra declarada que decida — erro nomeado, nunca moda
        por_vigencia = versoes.groupby(
            chave + ["vigencia_de"], dropna=False).size()
        ambiguas = int((por_vigencia > 1).sum())
        if ambiguas:
            raise ValueError(
                f"dimensão '{nome}': {ambiguas} chave(s) com "
                "atributos diferentes valendo desde a mesma data "
                f"('{vig_de}') — corrija a fonte; o motor não "
                "escolhe versão por moda")
        versoes = versoes.sort_values(
            chave + ["vigencia_de"]).reset_index(drop=True)
        # versões consecutivas idênticas colapsam na mais antiga
        if atributos:
            anterior = versoes.groupby(chave, dropna=False)[
                atributos].shift(1)
            mudou = versoes[atributos].ne(anterior).any(axis=1)
            versoes = versoes[mudou].reset_index(drop=True)
        seguinte = versoes.groupby(chave, dropna=False)[
            "vigencia_de"].shift(-1)
        if vig_ate:
            versoes["vigencia_ate"] = versoes["_ate_fonte"]
            invalida = versoes["vigencia_ate"].notna() & (
                versoes["vigencia_ate"] < versoes["vigencia_de"])
            if bool(invalida.any()):
                raise ValueError(
                    f"dimensão '{nome}': {int(invalida.sum())} "
                    "versão(ões) com vigencia_ate antes de "
                    "vigencia_de — corrija a fonte")
            versoes["vigente"] = versoes["vigencia_ate"].isna()
            versoes = versoes.drop(columns=["_ate_fonte"])
        else:
            versoes["vigencia_ate"] = seguinte - pd.Timedelta(days=1)
            versoes["vigente"] = seguinte.isna()
        dim = versoes[chave + atributos
                      + ["vigencia_de", "vigencia_ate", "vigente"]]
        conflitos = int((dim.groupby(chave, dropna=False).size()
                         > 1).sum())
    else:
        dim = grupos.size().reset_index()[chave]
        for a in atributos:
            if tipo_scd == 1:
                # sobrescreve pelo mais recente: vigencia_de
                # declarada manda; sem ela, a última ocorrência
                ordenada = base.dropna(subset=[a]).copy()
                if vig_de:
                    ordenada["_vig"] = pd.to_datetime(
                        ordenada[vig_de], errors="coerce")
                    ordenada = ordenada.sort_values(
                        ["_vig", "_ordem"], na_position="first")
                else:
                    ordenada = ordenada.sort_values("_ordem")
                escolhida = ordenada.drop_duplicates(
                    chave, keep="last")[chave + [a]]
            else:
                # provisório até declarar SCD: mais frequente
                # (empate: o menor, reproduzível); a rodada reprova
                contagem = base.dropna(subset=[a]).groupby(
                    chave + [a]).size().reset_index(name="_n")
                moda = contagem.sort_values(
                    chave + ["_n", a],
                    ascending=[True] * len(chave) + [False, True])
                escolhida = moda.drop_duplicates(chave)[chave + [a]]
            dim = dim.merge(escolhida, on=chave, how="left")
        conflitos = conflitos_atributo
    sk = _nome_sk(nome)
    dim = dim.reset_index(drop=True)
    dim.insert(0, sk, np.arange(1, len(dim) + 1))
    # membro "Não informado": recebe as linhas do fato cuja chave veio vazia
    # texto recebe "Não informado"; número e data ficam vazios (senão a coluna mistura tipos)
    # categoria real "Não informado" é o próprio membro desconhecido:
    # duas linhas com a mesma chave natural quebram o Power BI
    mascara_ni = pd.Series(True, index=dim.index)
    for c in chave:
        if dim[c].dtype == object:
            mascara_ni &= dim[c].astype(str).str.strip().str.casefold() \
                == NAO_INFORMADO.casefold()
        else:
            mascara_ni &= False
    dim = dim[~mascara_ni]
    tipos = base.dtypes
    desconhecido = {sk: -1, **{c: (NAO_INFORMADO if tipos[c] == object else None)
                               for c in chave + atributos}}
    if tipo_scd == 2:
        # -1 vigente: filtrar vigente=true não pode apagar a órfã
        desconhecido.update({"vigencia_de": None,
                             "vigencia_ate": None, "vigente": True})
    tipos_originais = dim.dtypes
    dim = pd.concat([pd.DataFrame([desconhecido]), dim],
                    ignore_index=True)
    for coluna in chave + atributos:
        if tipos_originais[coluna] != object:
            dim[coluna] = dim[coluna].astype(tipos_originais[coluna])
    if tipo_scd == 2:
        for coluna in ("vigencia_de", "vigencia_ate"):
            dim[coluna] = pd.to_datetime(dim[coluna])
        dim["vigente"] = dim["vigente"].fillna(True).astype(bool)
    dim[sk] = dim[sk].astype("int64")
    info = {"conflitos": int(conflitos), "tipo_scd": tipo_scd,
            "versoes": int(len(dim) - 1)}
    return dim, info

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
    # chave vazia é ausência, não valor: "" não casa com ""
    for k in chaves_ref:
        ref[k] = ref[k].replace("", None)
    ref = ref.dropna(subset=chaves_ref)
    conflitos_ref = int(ref.duplicated(subset=chaves_ref, keep=False).sum())
    if conflitos_ref:
        # mesma chave, valores diferentes na referência: fica a primeira,
        # mas o conflito é contado e aparece no relatório sem par
        ref = ref.drop_duplicates(chaves_ref)
    ref = ref[chaves_ref + trazer]
    base = dim.assign(**{k: dim[c].map(chave_texto) for k, c in zip(chaves_ref, ligar)})
    for k in chaves_ref:
        base[k] = base[k].replace("", None)
    base = base.merge(ref, on=chaves_ref, how="left")
    # sem par = tem a cidade/UF preenchida, mas a referência não conhece (o membro -1 e os vazios não contam)
    preenchida = base[chaves_ref].notna().all(axis=1) & (base[dim.columns[0]] != -1)
    if conflitos_ref:
        relatorio_conflito = pd.DataFrame([{
            **{c: "(referência com chave repetida)" for c in ligar},
            "linhas_da_dimensao": conflitos_ref}])
    else:
        relatorio_conflito = None
    sem_par = preenchida & base[trazer].isna().all(axis=1)
    relatorio = (base[sem_par].groupby(list(ligar), dropna=False).size().reset_index(name="linhas_da_dimensao")
                 .sort_values("linhas_da_dimensao", ascending=False))
    if relatorio_conflito is not None:
        relatorio = pd.concat([relatorio, relatorio_conflito],
                              ignore_index=True)
    return base.drop(columns=chaves_ref), relatorio, int(preenchida.sum())


def _ligacoes_fato(nome_fato, f, dims_cfg):
    """Ligações fato→dimensão: comum + papel (role-playing).

    Devolve [(rotulo, dimensao, sk_publicada, mapa)] com mapa
    {coluna_da_chave_da_dimensao: coluna_no_fato}. Papel gera
    sk_<dimensao>_<papel> (sk_cidade_origem/sk_cidade_destino):
    a mesma dimensão entra duas vezes sem erro cru nem sk repetida.
    Duplicidade e mesma coluna em duas ligações são erro NOMEADO
    aqui também (defesa se a validação de configuração for pulada).
    """
    ligacoes = []
    declaradas = cfg._lista(f.get("dimensoes"))
    if len(declaradas) != len(set(map(str, declaradas))):
        raise ValueError(
            f"fato '{nome_fato}': dimensão repetida em dimensoes "
            f"{declaradas!r} — dois papéis da mesma dimensão se "
            "declaram em papeis_dimensao: [{dimensao, papel, coluna}]")
    for nd in declaradas:
        if nd not in dims_cfg:
            raise ValueError(
                f"fato '{nome_fato}': dimensão '{nd}' não declarada "
                "(fato ligado direto em outro fato não é suportado; "
                "M:N se declara em modelo.pontes)")
        chave = cfg._lista(dims_cfg[nd]["chave"])
        ligacoes.append((str(nd), nd, _nome_sk(nd),
                         {parte: parte for parte in chave}))
    for entrada in cfg._lista(f.get("papeis_dimensao")):
        if not isinstance(entrada, dict) \
                or not entrada.get("dimensao") \
                or not entrada.get("papel"):
            raise ValueError(
                f"fato '{nome_fato}': papeis_dimensao pede "
                "{dimensao, papel, coluna} por papel")
        nd, papel = entrada["dimensao"], entrada["papel"]
        if nd not in dims_cfg:
            raise ValueError(
                f"fato '{nome_fato}': papel '{papel}' aponta para "
                f"dimensão '{nd}' não declarada")
        chave = cfg._lista(dims_cfg[nd]["chave"])
        if isinstance(entrada.get("colunas"), dict):
            mapa = dict(entrada["colunas"])
            if set(mapa) != set(chave):
                raise ValueError(
                    f"fato '{nome_fato}': papel '{papel}' de '{nd}' "
                    f"precisa mapear toda a chave {chave!r} em "
                    "colunas")
        elif entrada.get("coluna"):
            if len(chave) != 1:
                raise ValueError(
                    f"fato '{nome_fato}': papel '{papel}' de '{nd}' "
                    f"tem chave composta {chave!r}; use colunas: "
                    "{chave_da_dimensao: coluna_do_fato}")
            mapa = {chave[0]: entrada["coluna"]}
        else:
            raise ValueError(
                f"fato '{nome_fato}': papel '{papel}' de '{nd}' "
                "precisa declarar coluna (ou colunas, chave "
                "composta) do fato")
        ligacoes.append((f"{nd} (papel {papel})", nd,
                         f"{_nome_sk(nd)}_{papel}", mapa))
    coluna_vista, sk_vista = {}, set()
    for rotulo, _nd, sk, mapa in ligacoes:
        if sk in sk_vista:
            raise ValueError(
                f"fato '{nome_fato}': coluna '{sk}' repetida entre "
                "ligações; troque o nome do papel")
        sk_vista.add(sk)
        for coluna_fato in mapa.values():
            if coluna_fato in coluna_vista:
                raise ValueError(
                    f"fato '{nome_fato}': a coluna '{coluna_fato}' "
                    f"alimenta duas ligações "
                    f"({coluna_vista[coluna_fato]} e {rotulo}) — as "
                    "duas resolveriam do mesmo valor em silêncio; "
                    "cada papel/dimensão precisa da sua coluna")
            coluna_vista[coluna_fato] = rotulo
    return ligacoes


def _ligar_dimensao(fato, nome_fato, rotulo, nd, sk_publicada, mapa,
                    dims_cfg, dims, data_col):
    """Liga uma dimensão (comum ou papel) e devolve (fato, órfãs).

    SCD tipo 2 liga na versão vigente na data do fato
    (vigencia_de <= data <= vigencia_ate); fato sem data ou data
    fora de qualquer versão cai no -1 contado como órfã — nunca na
    versão atual reatribuindo o histórico calado.
    """
    chave = cfg._lista(dims_cfg[nd]["chave"])
    sk_dim = _nome_sk(nd)
    scd = dims_cfg[nd].get("scd") \
        if isinstance(dims_cfg[nd].get("scd"), dict) else {}
    dim = dims[nd]
    ref = dim[dim[sk_dim] != -1]
    colunas_fato = [mapa[parte] for parte in chave]
    faltando = [c for c in colunas_fato if c not in fato.columns]
    if faltando:
        raise ValueError(
            f"fato '{nome_fato}': ligação {rotulo} pede coluna(s) "
            f"{faltando} que não está(ão) no fato")
    if scd.get("tipo") == 2:
        if not data_col or data_col not in fato.columns:
            raise ValueError(
                f"fato '{nome_fato}': '{nd}' é SCD tipo 2 e o fato "
                "não declara 'data' — sem a data do fato não há "
                "como escolher a versão vigente")
        ref = ref[[sk_dim] + chave
                  + ["vigencia_de", "vigencia_ate"]].rename(
                      columns={sk_dim: sk_publicada,
                               **{parte: mapa[parte]
                                  for parte in chave}})
        fato = fato.reset_index(drop=True)
        fato["_linha_fato"] = np.arange(len(fato))
        junto = fato.merge(ref, on=colunas_fato, how="left")
        vigente = junto["vigencia_de"].notna() & (
            junto["vigencia_de"] <= junto[data_col]) & (
            junto["vigencia_ate"].isna()
            | (junto[data_col] <= junto["vigencia_ate"]))
        escolhido = junto[vigente].drop_duplicates("_linha_fato")
        fato = fato.merge(
            escolhido[["_linha_fato", sk_publicada]],
            on="_linha_fato", how="left").drop(
                columns=["_linha_fato"])
    else:
        ref = ref[[sk_dim] + chave].rename(
            columns={sk_dim: sk_publicada,
                     **{parte: mapa[parte] for parte in chave}})
        fato = fato.merge(ref, on=colunas_fato, how="left")
    tem_chave = fato[colunas_fato].notna().all(axis=1).to_numpy()
    orfa = tem_chave & fato[sk_publicada].isna().to_numpy()
    fato[sk_publicada] = fato[sk_publicada].fillna(-1).astype("int64")
    # devolve as MÁSCARAS (órfã, chave nula): quem chama conta LINHA
    # distinta — somar ocorrências por dimensão/papel fazia o
    # percentual passar de 100% e chave nula caía no -1 sem contar
    return fato, orfa, ~tem_chave


def construir_ponte(nome, ponte, fatos_cfg, dims_cfg, dims, silver):
    """Ponte M:N publicada: grão do fato + sk da dimensão (+peso).

    A tabela da ponte liga cada linha do fato a vários membros da
    dimensão (pedido × categorias). Duplicidade exata colapsa;
    membro sem correspondência cai no -1 e é contado (nada some).
    Devolve (ponte_df, info) com órfãs contadas.
    """
    nf, nd = ponte.get("fato"), ponte.get("dimensao")
    if nf not in fatos_cfg:
        raise ValueError(
            f"ponte '{nome}': fato '{nf}' não declarado")
    if nd not in dims_cfg:
        raise ValueError(
            f"ponte '{nome}': dimensão '{nd}' não declarada "
            "(fato-fato direto não é suportado; a ponte liga fato "
            "a dimensão)")
    grao = cfg._lista(fatos_cfg[nf]["grao"])
    chave = cfg._lista(dims_cfg[nd]["chave"])
    if isinstance(ponte.get("colunas_dimensao"), dict):
        mapa = dict(ponte["colunas_dimensao"])
    elif ponte.get("coluna_dimensao"):
        mapa = {chave[0]: ponte["coluna_dimensao"]}
    else:
        mapa = {parte: parte for parte in chave}
    peso = ponte.get("peso")
    tabela = silver[ponte["tabela"]].copy()
    precisas = grao + [mapa[parte] for parte in chave] \
        + ([peso] if peso else [])
    faltando = [c for c in precisas if c not in tabela.columns]
    if faltando:
        raise ValueError(
            f"ponte '{nome}': coluna(s) {faltando} não existe(m) "
            f"na tabela '{ponte['tabela']}'")
    base = tabela[precisas].drop_duplicates().reset_index(drop=True)
    sk = _nome_sk(nd)
    ref = dims[nd][dims[nd][sk] != -1][[sk] + chave].rename(
        columns={parte: mapa[parte] for parte in chave})
    colunas_dim = [mapa[parte] for parte in chave]
    publicada = base.merge(ref, on=colunas_dim, how="left")
    tem_chave = publicada[colunas_dim].notna().all(axis=1)
    orfas = int((tem_chave & publicada[sk].isna()).sum())
    publicada[sk] = publicada[sk].fillna(-1).astype("int64")
    publicada = publicada.drop(
        columns=[c for c in colunas_dim if c not in grao])
    ordem = grao + [sk] + ([peso] if peso else [])
    publicada = publicada[ordem].drop_duplicates().reset_index(
        drop=True)
    return publicada, {"orfas": orfas, "linhas": int(len(publicada))}


def construir_fato(nome, f, silver, dims_cfg, dims):
    tabela = silver[f["tabela"]].copy()
    grao, medidas = cfg._lista(f["grao"]), cfg.normalizar_medidas(f.get("medidas"))
    data_col = f.get("data")
    if data_col:
        tabela[data_col] = pd.to_datetime(tabela[data_col]).dt.normalize()
    # datas de papel (entrega/pagamento): entram no fato publicadas para a
    # relação inativa com o calendário (USERELATIONSHIP no DAX); sem isto
    # a coluna nem chegava ao Gold e a análise por essa data era impossível
    papeis = [p for p in cfg._lista(f.get("datas_papel")) if p in tabela.columns]
    for papel in papeis:
        tabela[papel] = pd.to_datetime(tabela[papel], errors="coerce").dt.normalize()

    ligacoes = _ligacoes_fato(nome, f, dims_cfg)
    chaves_dim = [coluna for _r, _nd, _sk, mapa in ligacoes
                  for coluna in mapa.values()]
    atributos = list(dict.fromkeys(chaves_dim + cfg._lista(f.get("degeneradas"))
                                   + ([data_col] if data_col else []) + papeis))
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
            elif agg in ("unico", "semiaditiva"):
                # valor do grão/foto (frete do pedido, estoque do dia):
                # dentro do grão vale o valor preenchido; dois valores
                # diferentes = conflito contado, nunca soma/média
                conflitos += int((g[m].nunique(dropna=True) > 1).sum())
                serie = g[m].first().rename(m)
            elif agg == "distintos":
                serie = g[m].nunique(dropna=True).rename(m)
            elif agg == "percentual":
                raise ValueError(
                    f"medida '{m}' do fato '{nome}': percentual é medida "
                    "de relatório (expressão sobre o fato), não agregação "
                    "do fato — declare em relatorios.<nome>.medidas")
            elif agg == "soma":
                # grupo todo vazio soma vazio, não zero inventado
                serie = g[m].sum(min_count=1).rename(m)
            else:
                serie = g[m].agg({"media": "mean", "minimo": "min", "maximo": "max"}[agg]).rename(m)
            fato = fato.merge(serie.reset_index(), on=grao)
    else:
        colunas = list(dict.fromkeys(grao + atributos + [m for m, a in medidas.items()
                                                         if a not in ("contagem", "distintos")]))
        fato = tabela[colunas].copy()
        for m, agg in medidas.items():
            if agg == "contagem":
                fato[m] = 1
            elif agg == "distintos":
                fato[m] = tabela[m].notna().astype("int64").values
            elif agg == "percentual":
                raise ValueError(
                    f"medida '{m}' do fato '{nome}': percentual é medida "
                    "de relatório (expressão sobre o fato), não agregação "
                    "do fato — declare em relatorios.<nome>.medidas")

    # Órfã conta LINHA distinta do fato, não ocorrência por
    # dimensão/papel: somar por ligação fazia o percentual passar
    # de 100% (a mesma linha órfã em loja e produto contava 2x) e
    # chave NULA caía no membro -1 sem contar — sumia do
    # percentual em silêncio. chaves_orfas = linhas sem
    # correspondência em alguma ligação (órfã ou chave nula),
    # sempre <= linhas do fato; detalhe vai junto.
    linhas_orfas = np.zeros(len(fato), dtype=bool)
    linhas_nulas = np.zeros(len(fato), dtype=bool)
    ocorrencias_orfas = 0
    chaves_usadas = []
    for rotulo, nd, sk_publicada, mapa in ligacoes:
        fato, orfa, nula = _ligar_dimensao(
            fato, nome, rotulo, nd, sk_publicada, mapa,
            dims_cfg, dims, data_col)
        ocorrencias_orfas += int(orfa.sum())
        linhas_orfas |= orfa
        linhas_nulas |= nula
        chaves_usadas += list(mapa.values())
    orfas = int((linhas_orfas | linhas_nulas).sum())
    # a chave natural sai só DEPOIS de ligar todas as dimensões/papéis
    fica = set(grao) | set(cfg._lista(f.get("degeneradas"))) | set(papeis)
    fato = fato.drop(columns=[c for c in dict.fromkeys(chaves_usadas) if c not in fica])

    if data_col and data_col in grao:
        fato["data"] = fato[data_col]          # a data também faz parte do grão: copia (renomear apagaria o grão)
    elif data_col:
        fato = fato.rename(columns={data_col: "data"})
    sks = [sk for _r, _nd, sk, _mapa in ligacoes]
    ordem = list(dict.fromkeys(grao + sks + (["data"] if data_col else []) +
                               [c for c in fato.columns if c not in grao + sks + ["data"]]))
    return fato[ordem], {"conflitos_no_grao": conflitos, "chaves_orfas": orfas,
                         "linhas_orfas": int(linhas_orfas.sum()),
                         "linhas_chave_nula": int(linhas_nulas.sum()),
                         "ocorrencias_orfas": ocorrencias_orfas,
                         "agregado": agregar, "chave_tabela": chave_tabela}


NOMES_MES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto",
             "Setembro", "Outubro", "Novembro", "Dezembro"]
NOMES_DIA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]
NOMES_MES_IDIOMA = {
    "en": ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"],
    "es": ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio",
           "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"],
}
NOMES_DIA_IDIOMA = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "es": ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"],
}


def construir_calendario(datas, eventos, idioma=None, fiscal=None,
                         regionais=None, turnos=None,
                         operacional=None, semana_trabalho=None,
                         semanas_regionais=None, equipes=None, compostas=None):
    datas = pd.to_datetime(pd.Series(datas)).dropna()
    if getattr(datas.dtype, "tz", None) is not None:
        datas = datas.dt.tz_localize(None)
    datas = datas.dt.normalize()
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
    # semestre/bimestre civis (rodada 119): sem coluna, o
    # acumulado do semestre era montado na mão somando trimestres
    # e a madrugada do turno na virada 30/06 -> 01/07 abria o
    # semestre novo sem variante operacional no dicionário
    cal["semestre"] = (cal["data"].dt.month - 1) // 6 + 1
    cal["bimestre"] = (cal["data"].dt.month - 1) // 2 + 1
    # quadrimestre/quinzena civis (rodada 124): sem coluna, o
    # acumulado do quadrimestre (jan-abr/mai-ago/set-dez, régua de
    # meta e de relatório quadrimestral) era somado na mão dos
    # meses e a quinzena (1-15/16-fim, régua de folha/pagamento)
    # era recortada na mão — a madrugada do turno na virada
    # 30/04 -> 01/05 abria o quadrimestre novo e a de 15 -> 16
    # (ou fim do mês -> 01) abria a quinzena nova, sem variante
    # operacional no dicionário
    cal["quadrimestre"] = (cal["data"].dt.month - 1) // 4 + 1
    cal["trimestre"] = cal["data"].dt.quarter
    cal["mes"] = cal["data"].dt.month
    cal["quinzena"] = (cal["data"].dt.day > 15).astype(int) + 1
    cal["ano_quinzena_numero"] = (
        cal["ano"] * 100 + (cal["mes"] - 1) * 2 + cal["quinzena"])
    # década/ano bissexto (rodada 129): sem coluna, o acumulado
    # da década era somado na mão dos anos e fevereiro bissexto
    # (29/02) distorcia comparativo sem marca no calendário — a
    # madrugada do turno na virada 31/12/2029 -> 01/01/2030
    # abria a década nova sem variante operacional
    cal["decada"] = cal["ano"] // 10 * 10
    cal["ano_bissexto"] = cal["data"].dt.is_leap_year
    meses = NOMES_MES_IDIOMA.get(str(idioma or "").lower(), NOMES_MES)
    cal["nome_mes"] = cal["mes"].map(lambda m: meses[m - 1])
    cal["ano_mes"] = cal["data"].dt.strftime("%Y-%m")
    cal["ano_mes_numero"] = cal["ano"] * 100 + cal["mes"]
    cal["dia"] = cal["data"].dt.day
    cal["dia_semana_numero"] = cal["data"].dt.day_of_week + 1
    dias_semana = NOMES_DIA_IDIOMA.get(str(idioma or "").lower(), NOMES_DIA)
    cal["nome_dia_semana"] = cal["dia_semana_numero"].map(lambda d: dias_semana[d - 1])
    cal["fim_de_semana"] = cal["dia_semana_numero"] >= 6
    # semana ISO sempre (regra ISO 8601, não declaração): na virada do
    # ano 29/12 pode ser semana 1 do ano ISO seguinte
    from motor_lake.calendario_fiscal import colunas_fiscais, colunas_iso
    for coluna, valores in colunas_iso(cal["data"]).items():
        cal[coluna] = valores.values
    # calendário fiscal 4-4-5 declarado: período de 4/5 semanas
    # inteiras ao lado do mês civil, nunca no lugar dele em silêncio
    if fiscal:
        for coluna, valores in colunas_fiscais(cal["data"], fiscal).items():
            cal[coluna] = valores.values
    # ano letivo/safra/calendário operacional declarado: período
    # próprio ao lado do mês civil, nunca no lugar dele em silêncio
    if operacional:
        from motor_lake.calendario_operacional import \
            colunas_operacionais
        for coluna, valores in colunas_operacionais(
                cal["data"], operacional).items():
            cal[coluna] = valores.values

    # Ocorrências também dos anos vizinhos: intervalo que cruza o ano
    # (recesso 20/12-05/01) e janela antes/depois começam no ano anterior
    # ou terminam no seguinte — sem isto, o janeiro do primeiro ano dos
    # dados saía "Sem evento". A ponte é filtrada para os dias do
    # calendário logo abaixo.
    anos_ocorrencias = sorted({a for ano in anos for a in (ano - 1, ano, ano + 1)})
    ocorrencias = (pd.concat([ev.tabela_de_ocorrencias(eventos, ano, ano)
                              for ano in anos_ocorrencias],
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
    # dia útil de verdade: segunda a sexta fora de feriado — antes só
    # existia fim_de_semana, e "por dia útil" contava feriado como dia
    # de trabalho (mês com feriado parecia pior sem ser). Feriado é o
    # evento tipo feriado da ponte inteira, não só o principal do dia
    # (evento promocional de prioridade maior não apaga o feriado)
    # semana de trabalho customizada declarada: dia útil é dia de
    # trabalho declarado fora de feriado (operação de 4 dias, varejo
    # de sábado); fim_de_semana continua o civil (sábado/domingo)
    from motor_lake.semana_trabalho import dias_declarados as _dias_st
    dias_trabalho = _dias_st(semana_trabalho)
    if dias_trabalho:
        cal["dia_trabalho"] = cal["dia_semana_numero"].isin(
            dias_trabalho)
    def _datas_feriado_sem_janela(eventos_lista):
        # janela de análise (dias_antes/depois) não é feriado: só o
        # dia do feriado sai do dia útil
        datas = set()
        for e in eventos_lista or []:
            if e.get("tipo") != "feriado":
                continue
            for ano in anos_ocorrencias:
                for inicio, fim in ev.calcular_ocorrencias(
                        {**e, "janela": {}}, ano, ano):
                    datas.update(pd.date_range(inicio, fim, freq="D"))
        return datas

    def _colunas_dia_util(ponte_regiao, sufixo="", dias_regua=None,
                          datas_feriado=None):
        feriados = ponte_regiao[ponte_regiao["tipo_evento"] == "feriado"] \
            if len(ponte_regiao) else ponte_regiao
        if datas_feriado is None:
            datas_feriado = set(feriados["data"]) if len(feriados) else set()
        cal[f"eh_feriado{sufixo}"] = cal["data"].isin(datas_feriado)
        if dias_regua:
            # régua própria da região: dia de trabalho dela, não o
            # global — SP de sábado com escritório seg-qui
            cal[f"dia_trabalho{sufixo}"] = \
                cal["dia_semana_numero"].isin(dias_regua)
            base_trabalho = cal[f"dia_trabalho{sufixo}"]
        else:
            base_trabalho = cal["dia_trabalho"] if dias_trabalho \
                else ~cal["fim_de_semana"]
        cal[f"dia_util{sufixo}"] = (base_trabalho
                                    & ~cal[f"eh_feriado{sufixo}"])
        if sufixo:
            nomes = (feriados.sort_values(["data", "prioridade",
                                           "evento"])
                     .drop_duplicates("data")
                     .set_index("data")["evento"]
                     if len(feriados) else {})
            cal[f"feriado{sufixo}"] = cal["data"].map(nomes) \
                .fillna("Sem feriado local")
    _colunas_dia_util(ponte,
                      datas_feriado=_datas_feriado_sem_janela(eventos))
    # calendários regionais/municipais declarados: feriado local soma
    # sobre a base e ganha coluna própria — dia útil local não é o
    # dia útil nacional quando a cidade para e o país não
    for slug, eventos_regiao in (regionais or {}).items():
        ocorrencias_r = (pd.concat(
            [ev.tabela_de_ocorrencias(eventos_regiao, ano, ano)
             for ano in anos_ocorrencias], ignore_index=True)
            if eventos_regiao and anos else pd.DataFrame())
        ponte_r = []
        for _, o in ocorrencias_r.iterrows():
            for d in pd.date_range(o["data_inicio"], o["data_fim"],
                                   freq="D"):
                ponte_r.append({"data": d, "evento": o["evento"],
                                "tipo_evento": o["tipo_evento"],
                                "prioridade": o["prioridade"]})
        ponte_r = pd.DataFrame(
            ponte_r, columns=["data", "evento", "tipo_evento",
                              "prioridade"])
        ponte_r = ponte_r[ponte_r["data"].isin(cal["data"])] \
            .drop_duplicates(["data", "evento"])
        _colunas_dia_util(
            ponte_r, sufixo=f"_{slug}",
            dias_regua=(semanas_regionais or {}).get(slug),
            datas_feriado=_datas_feriado_sem_janela(eventos_regiao))
    # semana por equipe declarada: varejo de sábado × escritório
    # seg-sex no mesmo calendário, fora do feriado nacional
    for slug_equipe, dias_equipe in (equipes or {}).items():
        if not dias_equipe:
            continue
        cal[f"dia_trabalho_equipe_{slug_equipe}"] = \
            cal["dia_semana_numero"].isin(dias_equipe)
        cal[f"dia_util_equipe_{slug_equipe}"] = (
            cal[f"dia_trabalho_equipe_{slug_equipe}"]
            & ~cal["eh_feriado"])
    # escala declarada (12x36/6x1/5x2): trabalha/folga por equipe —
    # régua declarada, não o ponto real (troca de plantão não entra)
    if turnos:
        from motor_lake.turnos import colunas_escala
        for coluna, valores in colunas_escala(cal["data"],
                                              turnos).items():
            cal[coluna] = valores.values
    # régua composta região+equipe+escala: dia de trabalho da equipe
    # (ou da região, ou o global), fora do feriado local (que já soma
    # o nacional) e só no dia de trabalho da escala de turno
    for slug_cp, componentes in (compostas or {}).items():
        equipe_cp = componentes.get("equipe")
        regiao_cp = componentes.get("regiao")
        escala_cp = componentes.get("escala")
        if equipe_cp and f"dia_trabalho_equipe_{equipe_cp}" in cal:
            base_cp = cal[f"dia_trabalho_equipe_{equipe_cp}"]
        elif regiao_cp and f"dia_trabalho_{regiao_cp}" in cal:
            base_cp = cal[f"dia_trabalho_{regiao_cp}"]
        elif dias_trabalho:
            base_cp = cal["dia_trabalho"]
        else:
            base_cp = ~cal["fim_de_semana"]
        util_cp = base_cp & ~cal[f"eh_feriado_{regiao_cp}"] \
            if regiao_cp and f"eh_feriado_{regiao_cp}" in cal \
            else base_cp & ~cal["eh_feriado"]
        if escala_cp and f"escala_{escala_cp}" in cal:
            util_cp = util_cp & cal[f"escala_{escala_cp}"]
        cal[f"dia_util_composto_{slug_cp}"] = util_cp
    return cal, ponte.drop(columns=["tipo_evento", "prioridade"]).reset_index(drop=True)


def construir_relatorio(r, fatos, dims, dims_cfg, fatos_cfg, calendario):
    fcfg = fatos_cfg[r["fato"]]
    largo = fatos[r["fato"]].copy()
    for nd in cfg._lista(fcfg.get("dimensoes")):
        sk = _nome_sk(nd)
        attrs = dims[nd].set_index(sk)  # a chave natural também é atributo (ex.: o nome da marca)
        largo = largo.merge(attrs.add_prefix(f"{nd}.").reset_index(), on=sk, how="left")
    # papel (role-playing): atributos entram prefixados pelo papel
    # (dim_cidade_origem.cidade_origem), senão origem e destino
    # colidiriam na mesma coluna e o agrupamento quebraria cru
    for entrada in cfg._lista(fcfg.get("papeis_dimensao")):
        if not isinstance(entrada, dict):
            continue
        nd, papel = entrada.get("dimensao"), entrada.get("papel")
        if nd not in dims or not papel:
            continue
        sk = f"{_nome_sk(nd)}_{papel}"
        if sk not in largo.columns:
            continue
        attrs = dims[nd].set_index(_nome_sk(nd))
        largo = largo.merge(
            attrs.add_prefix(f"{nd}_{papel}.").reset_index()
            .rename(columns={_nome_sk(nd): sk}),
            on=sk, how="left")
    if "data" in largo and len(calendario):
        largo = largo.merge(calendario.drop(columns=["data"]).add_prefix("calendario.")
                            .assign(data=calendario["data"]), on="data", how="left")
    if r.get("filtro"):
        largo = largo.query(r["filtro"], engine="python")

    # calendario.data é a própria data do fato (o merge acima não cria
    # coluna 'calendario.data'): validar aprovava e rodar quebrava com
    # KeyError cru (A4). Mapeia para 'data' e nomeia o que faltar.
    por = ["data" if str(c) == "calendario.data" else c
           for c in cfg._lista(r.get("agrupar_por"))]
    faltantes = [c for c in por if c not in largo.columns]
    if faltantes:
        raise ValueError(
            f"relatório do fato {r.get('fato')!r}: agrupar_por "
            f"{faltantes} não existe no fato/dimensões/calendário "
            f"(colunas: {', '.join(map(str, largo.columns))}). "
            "Corrija a declaração em config/projetos.yaml.")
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
    # item 2 (detalhe ao clicar): amostra das linhas por trás do
    # agregado, capturada ANTES de agrupar; o limite declarado e o
    # mascaramento LGPD são aplicados na publicação.
    colunas_detalhe = []
    for c in por:
        if c in largo.columns and c not in colunas_detalhe:
            colunas_detalhe.append(c)
    for m in (r.get("medidas") or {}).values():
        alvo = next((m[k] for k in m if k in cfg.MEDIDAS_RELATORIO
                     and isinstance(m[k], str)), None)
        if alvo and alvo in largo.columns and alvo not in colunas_detalhe:
            colunas_detalhe.append(alvo)
    if "data" in largo.columns and "data" not in colunas_detalhe:
        colunas_detalhe.append("data")
    amostra = largo[colunas_detalhe].head(1000).copy() \
        if colunas_detalhe else largo.head(0)
    def _nome_detalhe(c):
        texto = str(c)
        if "." not in texto:
            return texto
        prefixo, atributo = texto.rsplit(".", 1)
        # papel origem/destino: cidade_origem × cidade_destino, sem colidir
        for papel in ("origem", "destino"):
            if prefixo.endswith(f"_{papel}"):
                return f"{atributo}_{papel}"
        return atributo
    amostra.columns = [_nome_detalhe(c) for c in amostra.columns]
    amostra = amostra.loc[:, ~amostra.columns.duplicated()]
    resultado.attrs["detalhe"] = {
        "total_linhas": int(len(largo)),
        "colunas": list(amostra.columns),
        "linhas": json.loads(amostra.to_json(
            orient="records", force_ascii=False, date_format="iso")),
    }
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
        usados = set()
        # limite físico do Excel (1.048.576 linhas/aba): tabela maior
        # continua em aba seguinte em vez de quebrar a escrita inteira
        expandido = []
        for nome, df in abas.items():
            partes = [df.iloc[i:i + 1_048_575]
                      for i in range(0, max(len(df), 1), 1_048_575)]
            expandido += [(nome if k == 0 else f"{nome} ({k + 1})", parte)
                          for k, parte in enumerate(partes)]
        for nome, df in expandido:
            # nome de aba: sem caracteres proibidos, até 31, e SEM colisão —
            # truncar dois nomes longos iguais fazia a 2ª aba apagar a 1ª
            aba = re.sub(r"[\[\]:*?/\\]", " ", str(nome)).strip()[:31] or "dados"
            base, n = aba, 2
            while aba.lower() in usados:
                sufixo = f" ({n})"
                aba, n = base[:31 - len(sufixo)] + sufixo, n + 1
            usados.add(aba.lower())
            mostrar = df.copy()
            for col in mostrar.columns:
                if not (pd.api.types.is_numeric_dtype(mostrar[col])
                        or pd.api.types.is_datetime64_any_dtype(mostrar[col])
                        or pd.api.types.is_bool_dtype(mostrar[col])):
                    # limite da célula do Excel: corta com marcador visível
                    # em vez de truncar em silêncio (o Parquet guarda o inteiro)
                    mostrar[col] = mostrar[col].map(
                        lambda v: v[:32_748] + "…[cortado no Excel]"
                        if isinstance(v, str) and len(v) > 32_767 else v)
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
                if len(df) <= 100_000:  # zebra linha a linha não escala p/ 1M
                    for i in range(2, len(df) + 1, 2):
                        ws.set_row(i, None, zebra)
            for j, col in enumerate(df.columns):
                ws.write(0, j, _legivel(str(col)) if legivel else str(col), cabecalho)
                amostra = df[col].dropna().astype(str).head(500)
                maior = max([len(str(col)), *(len(v) for v in amostra)], default=12)
                largura = min(max(maior + 3, 13), 42)
                formato_col = tipo_sem_milhar(col, formatos.get(col))
                if formato_col in FORMATO_EXCEL:
                    # número formatado pt-BR é mais largo que o valor cru:
                    # a coluna precisa caber "R$ 13.491.645,95" inteiro
                    largura = max(largura, largura_coluna_numero(
                        df[col].dropna().head(500).tolist(), formato_col,
                        minima=13, maxima=42))
                ws.set_column(j, j, largura, estilos.get(formato_col))


def gravar_json_relatorio(df, formatos, r, caminho, detalhe=None):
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
        # detalhe ao clicar: amostra limitada/declarada ou ausência
        "detalhe": detalhe,
    }
    caminho.write_text(json.dumps(conteudo, ensure_ascii=False, indent=1), encoding="utf-8")


def gravar_parquet(df, pasta, nome, particoes=None):
    """Parquet: um arquivo por tabela — ou dataset particionado Hive
    (``nome/coluna=valor/dados.parquet``) quando a chave de partição
    é declarada em modelo.particoes, para leitura com poda."""
    if Path(str(nome)).name != str(nome) or ".." in str(nome):
        raise ValueError(f"nome de tabela inválido para arquivo: {nome!r}")
    pasta.mkdir(parents=True, exist_ok=True)
    if particoes:
        from motor_lake.particoes import gravar_particionado
        return gravar_particionado(df, pasta, nome, particoes)
    try:
        df.to_parquet(pasta / f"{nome}.parquet", index=False)
    except Exception:  # noqa: BLE001 - tipo misto vira texto, não erro cru
        # coluna object com int+texto (schema evolution da origem) fazia o
        # pyarrow derrubar a publicação com ArrowInvalid cru; a coluna
        # problemática sai como texto JSON-estável e o resto tipado
        seguro = df.copy()
        for coluna in seguro.columns:
            if seguro[coluna].dtype == object:
                seguro[coluna] = seguro[coluna].map(
                    lambda v: v if v is None or isinstance(v, str) else
                    __import__("json").dumps(v, ensure_ascii=False,
                                              default=str)
                    if isinstance(v, (dict, list, tuple, set)) else str(v))
        seguro.to_parquet(pasta / f"{nome}.parquet", index=False)


def abas_que_cabem(tabelas):
    """Excel tem limite de ~1 milhão de linhas por aba: o que não cabe fica
    só no Parquet — e a aba leia_me avisa, para a tabela não sumir em
    silêncio de quem abre o arquivo."""
    cabem = {n: df for n, df in tabelas.items() if len(df) <= LIMITE_LINHAS_EXCEL}
    fora = [n for n, df in tabelas.items() if len(df) > LIMITE_LINHAS_EXCEL]
    if fora:
        cabem = {"leia_me": pd.DataFrame({"aviso": [
            f"A tabela '{n}' tem {len(tabelas[n]):,} linhas e passa do limite "
            "do Excel: ela está completa no arquivo .parquet de mesmo nome, "
            "nesta pasta.".replace(",", ".") for n in fora]}), **cabem}
    return cabem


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
    if r.get("ordem") == "categoria":
        # ordem declarada da categoria (temporada 2003, 2004...; prazo
        # 1, 2, 3...): Excel/JSON saíam pela medida e divergiam do
        # painel, que já respeitava (C-05). Natural: número como
        # número, texto de A a Z; "Não informado" (vazio) no fim.
        colunas = [c for c in por if c in df.columns]
        if not colunas:
            return df
        def chave_categoria(valor):
            if valor is None or (not isinstance(valor, str)
                                 and pd.isna(valor)):
                return (2, 0.0, "")
            try:
                return (0, float(valor), "")
            except (TypeError, ValueError):
                return (1, 0.0, str(valor).casefold())
        ordem_linhas = sorted(
            range(len(df)),
            key=lambda i: tuple(chave_categoria(df.iloc[i][c])
                                for c in colunas))
        return df.iloc[ordem_linhas].reset_index(drop=True)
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
    # além de PermissionError (arquivo travado no Windows), rede/latência
    # devolve ESTALE/EBUSY/EAGAIN/ETIMEDOUT por instantes
    transitorios = {errno.EACCES, errno.EPERM, errno.EBUSY, errno.EAGAIN,
                    getattr(errno, "ESTALE", 116), errno.ETIMEDOUT}
    for n in range(tentativas):
        try:
            return acao()
        except OSError as erro:
            if erro.errno not in transitorios or n == tentativas - 1:
                raise
            time.sleep(espera)


def _somente_leitura_fora(funcao, caminho, _erro):
    """Arquivo marcado como 'somente leitura' (comum em pastas sincronizadas): libera e apaga."""
    os.chmod(caminho, stat.S_IWRITE)
    funcao(caminho)


def apagar_pasta(pasta):
    """Apaga uma pasta inteira com paciência (ver _tentar). Devolve False se não conseguiu."""
    if pasta is None or str(pasta).strip() in ("", ".", ".."):
        return False  # ''/'.' apagaria a pasta atual inteira (varredura 2026-12-13)
    pasta = Path(pasta)
    resolvida = pasta.resolve()
    if resolvida.parent == resolvida or resolvida == Path.home().resolve():
        return False  # raiz/home nunca são pasta descartável do lake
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
        if arquivo.is_symlink():
            continue  # renomear a pasta não toca o alvo; abrir criaria arquivo fora
        if arquivo.is_file() and arquivo.stat().st_mode & stat.S_IWRITE:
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
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
    except OSError as erro:
        raise PastaEmUso(f"não consegui criar/acessar {destino.parent} ({erro}). "
                         "Confira a permissão da pasta do lake e rode de novo.") from erro
    antigo = destino.with_name(destino.name + ".antigo")
    if antigo.exists() and not destino.exists():
        # Rodada anterior morreu no meio da troca: o .antigo é a ÚNICA cópia
        # publicada. Restaura antes de qualquer coisa — nunca apaga.
        os.replace(antigo, destino)
    if not temporaria.is_dir():
        raise PastaEmUso(f"não publiquei: a pasta nova {temporaria} não existe "
                         "(a rodada morreu antes de montar a versão). "
                         "A versão anterior continua no lugar; rode de novo.")
    if antigo.exists() and not apagar_pasta(antigo):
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
    # Temporária em outro disco/filesystem (lake em rede, temporário local):
    # shutil.move copiaria arquivo a arquivo direto para o destino e uma
    # queda no meio deixaria o destino parcial — e a rodada seguinte
    # apagaria o .antigo, a única cópia boa. Copia primeiro para uma pasta
    # irmã do destino (mesmo filesystem) e só então troca com rename.
    entrada = temporaria
    staging = None
    try:
        if temporaria.stat().st_dev != destino.parent.stat().st_dev:
            staging = destino.parent / f".tmp_publicar_{destino.name}_{uuid.uuid4().hex[:8]}"
            shutil.copytree(temporaria, staging)
            entrada = staging
        _tentar(lambda: os.replace(entrada, destino))
    except OSError as erro:
        if staging is not None and staging.exists():
            apagar_pasta(staging)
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
                      for c, t in sensiveis.items()
                      if not str(c).startswith("__")],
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
        parte = mascarar_dataframe(df.copy(), sensiveis, tabela=nt)
        parte.insert(0, "Tabela", nt)
        partes.append(parte)
    return pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()


def _garantia_entregas_arquivos(nome, projeto, resultado, tmp, dims_pub,
                                fatos_pub, calendario, relatorios_pub,
                                qualidade_ctx, pontes_pub=None):
    """Trava transversal da esteira de arquivos, antes de publicar.

    Nenhuma entrega sai errada em silêncio: falha de relatório completo,
    erros/governança, guia ou star schema (antes só "aviso", com os
    dados publicados mesmo assim) reprova a publicação, assim como
    arquivo prometido faltando, planilha com aba vazia/gráfico sem
    rótulo, DAX divergindo do modelo publicado, painel/Parquet com
    número diferente do publicado e governança sem reconciliar.
    Devolve a lista de problemas (vazia = pode publicar) e, aprovada,
    grava o manifesto de garantia com as lacunas declaradas.
    """
    import json as _json

    from motor_lake.dicionario_dax import montar_catalogo as _catalogo_dax
    from motor_lake.garantia_entregas import (
        auditar_catalogo_dax, conferir_arquivo_prometido,
        conferir_ponte_papeis,
        conferir_contagens, conferir_planilha, conferir_promessa_dax_no_html,
        conferir_promessas_no_texto, conferir_texto_entregue,
        escrever_manifesto_garantia)

    problemas, entregas = [], {}
    gold, silver_dir = tmp / "gold", tmp / "silver"
    # PARIDADE 7+1 + INVENTÁRIO 80 (regra 2026-12-22), também em arquivos
    from motor_lake.contrato_entregas import (
        conjunto_esperado, conferir_inventario, gravar_registro_inventario,
        registro_do_projeto)
    _registro_inv = registro_do_projeto(
        "arquivos", projeto, tabelas={**dims_pub, **fatos_pub},
        relatorios_declarados=bool(relatorios_pub))
    problemas += conferir_inventario(_registro_inv)
    # aba do inventário no _qualidade publicado: prometida, então trava
    _qualidade_xlsx = silver_dir / f"{nome}_qualidade.xlsx"
    if _qualidade_xlsx.is_file():
        try:
            import openpyxl as _openpyxl
            _livro = _openpyxl.load_workbook(
                _qualidade_xlsx, read_only=True)
            _abas = _livro.sheetnames
            _livro.close()
        except Exception:  # noqa: BLE001 - conferir_planilha nomeia
            _abas = []
        if "checklist_inventario_80" not in _abas:
            problemas.append(
                f"paridade de relatórios: {nome}_qualidade.xlsx "
                "publicado sem a aba checklist_inventario_80 "
                "(inventário de 80 itens entra sempre, publicado ou não)")
    for _arquivo in conjunto_esperado(
            nome, publicado=True,
            relatorios_declarados=bool(relatorios_pub)):
        if not (gold / _arquivo).is_file() and not (silver_dir / _arquivo).is_file():
            problemas.append(
                f"paridade de relatórios: {_arquivo} faltando sem "
                "ausência declarada (conjunto 7 base + 1 condicional)")
    gravar_registro_inventario(gold, nome, _registro_inv)
    for chave, entrega in (("aviso_relatorio_completo", "relatório completo"),
                           ("aviso_relatorio_erros", "erros/governança"),
                           ("aviso_guia_power_bi", "guia Power BI/DAX"),
                           ("aviso_star_schema", "star schema HTML")):
        if resultado.get(chave):
            problemas.append(f"{entrega}: geração falhou e antes saía "
                             f"como aviso com publicação mesmo assim: "
                             f"{resultado[chave]}")
    prometidos = {
        "relatorio_completo": [f"{nome}_relatorio_completo.xlsx",
                               f"{nome}_star_schema.html"],
        "erros": [f"{nome}_relatorio_erros.xlsx",
                  f"{nome}_devolucao_erros.xlsx",
                  f"{nome}_regras_sugeridas.yaml",
                  f"{nome}_auditoria.jsonl"],
        "governanca": [f"{nome}_governanca_rastreabilidade.xlsx"],
        "guia_power_bi": [f"{nome}_guia_power_bi.md"],
        "dicionario_dax": [f"{nome}_dicionario_dax.md",
                           f"{nome}_medidas.dax"],
        "dashboard": [f"{nome}_modelo.xlsx"]
        + ([f"{nome}_relatorios.xlsx"] if relatorios_pub else []),
    }
    for entrega, arquivos in prometidos.items():
        entregas[entrega] = {"arquivos": arquivos,
                             "checagens": ["arquivo prometido existe",
                                           "integridade do artefato"]}
        for arquivo in arquivos:
            problemas += conferir_arquivo_prometido(gold / arquivo, entrega)
    for arquivo in (f"{nome}_dados.xlsx", f"{nome}_qualidade.xlsx"):
        problemas += conferir_arquivo_prometido(silver_dir / arquivo,
                                                "silver")
    # planilhas: abrem, sem aba vazia, gráfico com título e rótulo
    for caminho in sorted(gold.glob("*.xlsx")) + sorted(
            silver_dir.glob("*.xlsx")):
        problemas += conferir_planilha(caminho, caminho.name)
    # textos entregues íntegros e promessa de arquivo cumprida
    for arquivo, entrega in ((f"{nome}_guia_power_bi.md", "guia Power BI"),
                             (f"{nome}_dicionario_dax.md", "dicionário DAX"),
                             (f"{nome}_star_schema.html", "star schema HTML")):
        caminho = gold / arquivo
        if caminho.is_file():
            problemas += conferir_texto_entregue(caminho, entrega)
            texto = caminho.read_text(encoding="utf-8", errors="replace")
            problemas += conferir_promessas_no_texto(texto, gold, entrega)
            problemas += conferir_promessa_dax_no_html(
                texto, gold, nome, entrega)
    # dicionário DAX auditado contra o modelo publicado desta esteira
    pontes_pub = pontes_pub or {}
    modelo_publicado = {nm: [str(c) for c in df.columns]
                        for nm, df in {**dims_pub, **fatos_pub,
                                       **pontes_pub}.items()}
    if len(calendario):
        modelo_publicado["dim_calendario"] = [str(c) for c in
                                              calendario.columns]
    fatos_cfg = (projeto.get("modelo") or {}).get("fatos") or {}
    relacoes, relacoes_colunas, agregacoes = [], [], {}
    for nf, fcfg in fatos_cfg.items():
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd in dims_pub:
                relacoes.append((nf, nd))
                sk = str(dims_pub[nd].columns[0])
                relacoes_colunas.append(((nd, sk), (nf, sk)))
        if len(calendario) and fcfg.get("data"):
            relacoes.append((nf, "dim_calendario"))
            relacoes_colunas.append((("dim_calendario", "data"),
                                     (nf, "data")))
            for papel in cfg._lista(fcfg.get("datas_papel")):
                relacoes_colunas.append((("dim_calendario", "data"),
                                         (nf, papel)))
        for medida, agg in cfg.normalizar_medidas(
                fcfg.get("medidas")).items():
            agregacoes[(nf, medida)] = agg
        for entrada in cfg._lista(fcfg.get("papeis_dimensao")):
            if not isinstance(entrada, dict):
                continue
            nd, papel = entrada.get("dimensao"), entrada.get("papel")
            if nd in dims_pub and papel:
                relacoes.append((nf, nd))
                sk = str(dims_pub[nd].columns[0])
                relacoes_colunas.append(((nd, sk),
                                         (nf, f"{sk}_{papel}")))
    pontes_cfg = (projeto.get("modelo") or {}).get("pontes") or {}
    for np_, pcfg in pontes_cfg.items():
        pcfg = pcfg if isinstance(pcfg, dict) else {}
        nf_p, nd_p = pcfg.get("fato"), pcfg.get("dimensao")
        if np_ in pontes_pub and nf_p in fatos_pub \
                and nd_p in dims_pub:
            relacoes += [(nf_p, np_), (np_, nd_p)]
            grao_p = cfg._lista(
                (fatos_cfg.get(nf_p) or {}).get("grao"))
            for g in grao_p:
                relacoes_colunas.append(((nf_p, g), (np_, g)))
            sk_p = str(dims_pub[nd_p].columns[0])
            relacoes_colunas.append(((nd_p, sk_p), (np_, sk_p)))
    try:
        catalogo = _catalogo_dax(nome, projeto, dims_pub, fatos_pub,
                                 calendario, pontes=pontes_pub)
        problemas += auditar_catalogo_dax(
            catalogo, modelo_publicado, relacoes=relacoes,
            agregacoes_declaradas=agregacoes,
            relacoes_colunas=relacoes_colunas)
        problemas += conferir_ponte_papeis(catalogo, projeto,
                                           modelo_publicado)
        entregas["dicionario_dax"]["checagens"] += [
            "toda medida oficial referencia tabela/coluna publicada",
            "agregação oficial respeita a declarada",
            "time intelligence só com calendário ligado ao fato",
            "oficial × sugestão rotulado e contagens batendo",
            "ponte M:N/papel de dimensão declarado tem medida "
            "oficial (peso/USERELATIONSHIP) no catálogo"]
    except Exception as erro:  # noqa: BLE001 - auditoria que quebra reprova
        problemas.append(f"dicionário DAX: auditoria não rodou "
                         f"({type(erro).__name__}: {erro})")
    # Parquet publicado com as linhas do modelo em memória
    try:
        import pyarrow.parquet as _pq
        for nm, df in {**dims_pub, **fatos_pub, **pontes_pub,
                       **({"dim_calendario": calendario}
                          if len(calendario) else {})}.items():
            arquivo = gold / "modelo" / f"{nm}.parquet"
            pasta = gold / "modelo" / nm
            if arquivo.is_file():
                linhas = _pq.ParquetFile(arquivo).metadata.num_rows
            elif pasta.is_dir():
                linhas = _pq.ParquetDataset(pasta).count_rows()
            else:
                problemas.append(f"modelo publicado: Parquet de {nm!r} "
                                 "não existe")
                continue
            problemas += conferir_contagens(
                "modelo publicado", {nm: len(df)}, {nm: linhas})
    except Exception as erro:  # noqa: BLE001
        problemas.append(f"modelo publicado: conferência do Parquet não "
                         f"rodou ({type(erro).__name__}: {erro})")
    # painel web: JSON íntegro e linhas iguais às do relatório publicado
    painel = gold / "_painel"
    problemas += conferir_texto_entregue(painel / "_fluxo.json",
                                         "painel web")
    for nr, (df, formatos) in relatorios_pub.items():
        caminho = painel / f"{nr}.json"
        problemas += conferir_texto_entregue(caminho, "painel web")
        if caminho.is_file():
            try:
                conteudo = _json.loads(caminho.read_text(encoding="utf-8"))
                problemas += conferir_contagens(
                    "painel web", {f"{nr}.linhas": len(df)},
                    {f"{nr}.linhas": len(conteudo.get("linhas") or [])})
                medidas_json = {m.get("nome")
                                for m in conteudo.get("medidas") or []}
                if medidas_json != set(formatos):
                    problemas.append(
                        f"painel web: medidas de {nr!r} divergem do "
                        f"relatório publicado ({sorted(medidas_json)} × "
                        f"{sorted(formatos)})")
            except ValueError:
                pass  # JSON inválido já nomeado acima
    entregas["painel_web"] = {"arquivos": ["_painel/_fluxo.json"]
                              + [f"_painel/{nr}.json"
                                 for nr in relatorios_pub],
                              "checagens": ["JSON íntegro",
                                            "linhas/medidas iguais às "
                                            "do relatório publicado"]}
    entregas["star_schema_html"] = {
        "arquivos": [f"{nome}_star_schema.html"],
        "checagens": ["HTML íntegro", "promessas de arquivo cumpridas"]}
    # governança reconcilia com as contagens da rodada
    registro = (qualidade_ctx or {}).get("registro") or {}
    problemas += conferir_contagens("governança", {
        "linhas_recebidas": sum(r["linhas_bronze"]
                                for r in resultado["tabelas"].values()),
        "linhas_aproveitadas": sum(r["linhas_silver"]
                                   for r in resultado["tabelas"].values()),
    }, registro)
    # ML declarado: aba existe com baseline e backtest/teste declarados
    if projeto.get("ml") and os.environ.get("LAKE_ML", "1") != "0":
        entregas["machine_learning"] = {
            "arquivos": [f"{nome}_relatorio_completo.xlsx"],
            "checagens": ["aba de ML presente",
                          "baseline e backtest/teste declarados"]}
        completo = gold / f"{nome}_relatorio_completo.xlsx"
        if completo.is_file():
            from openpyxl import load_workbook
            livro = load_workbook(completo, data_only=True, read_only=True)
            aba_ml = next((a for a in livro.sheetnames
                           if "Preditiva" in a), None)
            if aba_ml is None:
                problemas.append("machine learning: ML declarado mas a "
                                 "aba de inteligência preditiva não existe "
                                 "no relatório completo")
            else:
                texto_ml = " ".join(
                    str(celula.value) for linha in livro[aba_ml].iter_rows()
                    for celula in linha if celula.value).lower()
                declarado_sem_ml = any(marca in texto_ml for marca in (
                    "insuficiente", "não foi possível", "nao foi possivel",
                    "falta instalar"))
                if not declarado_sem_ml:
                    if "baseline" not in texto_ml and "chute" not in texto_ml:
                        problemas.append(
                            "machine learning: aba de ML sem baseline "
                            "declarado — previsão sem referência não "
                            "publica")
                    if "backtest" not in texto_ml and "teste" not in texto_ml:
                        problemas.append(
                            "machine learning: aba de ML sem backtest/"
                            "teste declarado — previsão sem prova não "
                            "publica")
            livro.close()
    if not problemas:
        escrever_manifesto_garantia(gold, nome, "arquivos (motor_lake)",
                                    entregas)
        # lacuna declarada no próprio guia entregue, não só no manifesto
        from motor_lake.garantia_entregas import LACUNAS_DECLARADAS
        guia = gold / f"{nome}_guia_power_bi.md"
        if guia.is_file():
            with open(guia, "a", encoding="utf-8") as arquivo:
                arquivo.write(
                    "\n## Garantia das entregas e lacunas declaradas\n\n"
                    "Antes de publicar, a trava de garantia conferiu "
                    "arquivos prometidos, planilhas, gráficos com rótulo, "
                    "dicionário DAX contra o modelo publicado, painel e "
                    "contagens de governança; divergência reprova a "
                    "publicação. Manifesto completo em "
                    "`_garantia_entregas.json`. O que ela não prova: "
                    + LACUNAS_DECLARADAS["guia_power_bi"] + " "
                    + LACUNAS_DECLARADAS["dicionario_dax"] + "\n")
    return problemas


def _inicio_do_processo(pid):
    """Instante de nascimento do processo (Linux /proc), p/ distinguir o
    dono da trava de um pid reciclado por outro programa qualquer."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        return stat.rsplit(")", 1)[1].split()[19]  # campo 22: starttime
    except (OSError, IndexError):
        return None


def _trava_abandonada(trava):
    """Trava de rodada morta: mesmo computador e pid que não existe mais
    (ou pid reciclado: o processo vivo nasceu depois da trava), ou
    esquecida há mais de 6h (outro computador/rede: só o tempo decide)."""
    try:
        conteudo = trava.read_text(encoding="utf-8", errors="replace")
        idade_h = (time.time() - trava.stat().st_mtime) / 3600
    except OSError:
        return True
    if not conteudo.strip():
        return True  # arquivo de trava livre (rodada anterior terminou)
    campos = dict(parte.split("=", 1) for parte in conteudo.split() if "=" in parte)
    if campos.get("host") == socket.gethostname() and campos.get("pid", "").isdigit():
        pid = int(campos["pid"])
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True   # processo morreu (kill/queda): não esperar 6h
        except PermissionError:
            return False  # existe, é de outro usuário
        except OSError:
            pass
        else:
            # pid vivo, mas é OUTRO processo (reciclado): a trava é órfã
            gravado = campos.get("inicio_proc")
            atual = _inicio_do_processo(pid)
            if gravado and atual and gravado != atual:
                return True
            return idade_h >= 6
    return idade_h >= 6


def _travar_fd(fd) -> bool:
    """Trava exclusiva não-bloqueante do sistema operacional (flock no
    Linux/macOS, msvcrt no Windows). O kernel solta sozinho quando o
    processo morre — sem corrida de recuperação nem espera de 6h.
    Sem mecanismo disponível: devolve True e vale a checagem de conteúdo."""
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except ImportError:
        pass
    except OSError:
        return False
    try:
        import msvcrt
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return True
    except ImportError:
        return True
    except OSError:
        return False


def _destravar_fd(fd):
    try:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    except (ImportError, OSError):
        pass
    try:
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except (ImportError, OSError):
        pass


def processar(nome, raiz_lake="datalake", arquivo_config=cfg.ARQUIVO_PADRAO, raiz_projeto=RAIZ_PROJETO):
    """Rodada com trava por projeto: duas rodadas do mesmo projeto ao mesmo
    tempo se atropelariam (temporário, publicação, diário). A segunda para
    com mensagem clara; projetos diferentes rodam em paralelo sem problema.
    Trava de processo morto (mesmo computador) é recuperada na hora; trava
    esquecida há mais de 6h também."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", str(nome)) or ".." in str(nome):
        raise ValueError(f"nome de projeto inválido: {nome!r} (sem '/' nem '..')")
    raiz = Path(raiz_lake)
    # Migra o lake antigo ANTES de criar 5_controle para a trava: criar a
    # pasta nova primeiro fazia _controle (com o diário antigo) ficar
    # órfão e o histórico sumir no upgrade.
    migrar_pastas_antigas(raiz)
    pasta_controle = raiz / CONTROLE
    pasta_controle.mkdir(parents=True, exist_ok=True)
    trava = pasta_controle / f".trava_{nome}.lock"
    token = uuid.uuid4().hex
    # A trava é do sistema operacional (flock), segurada o tempo todo: quem
    # morre solta sozinho e não há corrida de recuperação (a recuperação
    # antiga por renomeação podia mover a trava NOVA de outra rodada e
    # deixar duas rodadas do mesmo projeto ao mesmo tempo). O arquivo fica
    # no lugar entre rodadas — apagá-lo reabriria a corrida do inode.
    fd = os.open(trava, os.O_CREAT | os.O_RDWR)
    if not _travar_fd(fd):
        os.close(fd)
        raise PastaEmUso(
            f"já existe uma rodada de '{nome}' em andamento (trava em {trava}). "
            "Espere terminar e rode de novo; nada foi mexido.")
    try:
        if not _trava_abandonada(trava):
            # trava legada (versão antiga, sem flock) de processo vivo
            raise PastaEmUso(
                f"já existe uma rodada de '{nome}' em andamento (trava em {trava}). "
                "Espere terminar e rode de novo; nada foi mexido.")
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, f"pid={os.getpid()} host={socket.gethostname()} token={token} "
                     f"inicio_proc={_inicio_do_processo(os.getpid()) or ''} "
                     f"inicio={datetime.now().isoformat()}".encode())
        # temporários de rodadas mortas do MESMO projeto (sob a trava, seguro)
        padrao_tmp = re.compile(
            rf"^\.tmp_{re.escape(nome)}_\d+_[0-9a-z]+$")
        for resto in raiz.glob(f".tmp_{nome}_*"):
            # projeto 'a' não apaga temporário do projeto 'a_b'
            if padrao_tmp.match(resto.name) and resto.is_dir() \
                    and not resto.is_symlink():
                apagar_pasta(resto)
        try:
            return _processar_sem_trava(nome, raiz_lake, arquivo_config,
                                        raiz_projeto)
        except Exception as erro:
            # rodada que falha (garantia, config, erro inesperado) também
            # entra no diário 5_controle/execucoes.csv com o motivo —
            # antes só rodada que terminava registrava (A4)
            try:
                _registrar_execucao(raiz, {
                    "projeto": nome, "publicado": False, "tabelas": {},
                    "validacoes": [], "segundos": 0,
                    "erros_de_execucao": [
                        f"{type(erro).__name__}: {erro}"]})
            except Exception:  # noqa: BLE001 - diário não mascara o erro
                pass
            raise
    except OSError as erro:
        if erro.errno == errno.ENOSPC:
            raise PastaEmUso(
                "o disco encheu no meio da rodada. Libere espaço e rode de novo: "
                "a versão publicada anterior continua no lugar.") from erro
        raise
    finally:
        # limpa o conteúdo ainda sob a trava (arquivo vazio = livre) e solta;
        # só a própria: se o conteúdo não é o nosso token, não mexe
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            if f"token={token}".encode() in os.read(fd, 4096):
                os.ftruncate(fd, 0)
        except OSError:
            pass
        _destravar_fd(fd)
        os.close(fd)
        for velha in pasta_controle.glob(f".trava_{nome}.*.velha"):
            velha.unlink(missing_ok=True)

def _processar_sem_trava(nome, raiz_lake="datalake", arquivo_config=cfg.ARQUIVO_PADRAO, raiz_projeto=RAIZ_PROJETO):
    inicio = time.time()
    raiz = Path(raiz_lake)
    # lake de antes da numeração: bronze -> 1_bronze... Se não deu para renomear, PARA: gravar agora
    # espalharia a mesma camada em duas pastas (ex.: gold antigo e 3_gold novo)
    mensagens_migracao = migrar_pastas_antigas(raiz)
    erros_migracao = [m for m in mensagens_migracao if m.startswith("[ERRO]")]
    if erros_migracao:
        raise PastaEmUso(erros_migracao[0])
    avisos_migracao = [m for m in mensagens_migracao if m.startswith("[AVISO]")]
    projetos = cfg.carregar(arquivo_config)
    if nome not in projetos:
        raise KeyError(f"Projeto '{nome}' não existe em {arquivo_config}. Projetos: {', '.join(projetos)}")
    projeto = projetos[nome]
    cfg.definir_moeda_atual(projeto)  # regional.moeda vale para toda a rodada
    linhas, repetidas = cfg.linhas_do_arquivo(arquivo_config)     # para cada erro dizer a linha do YAML
    problemas = cfg.verificar(nome, projeto, raiz_projeto, linhas, repetidas)
    if problemas:
        return _registrar_execucao(raiz, {"projeto": nome, "publicado": False, "erros_de_configuracao": problemas,
                                          "avisos_migracao": avisos_migracao,
                                          "segundos": round(time.time() - inicio, 1)})

    pasta_bronze = raiz / BRONZE / nome
    pasta_bronze.mkdir(parents=True, exist_ok=True)
    # Fontes de sistema (API/banco): a esteira busca sozinha e grava a foto
    # no Bronze antes de ler. Sem isto, projeto só de fonte caía em "sem
    # planilhas" e projeto misto lia foto velha em silêncio. Fonte fora do
    # ar NÃO publica com dado velho: para aqui, nomeando a fonte, e a foto
    # anterior continua no Bronze para a próxima rodada.
    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes
    try:
        registros_fontes = extrair_fontes(projeto, pasta_bronze, raiz_projeto)
    except ErroFonteSistema as erro:
        return _registrar_execucao(raiz, {"projeto": nome, "publicado": False,
                                          "erros_de_execucao": [str(erro)],
                                          "avisos_migracao": avisos_migracao,
                                          "segundos": round(time.time() - inicio, 1)})
    # pasta que não existe OU que existe sem nenhuma planilha que as tabelas leiam (ex.: recém-criada
    # pelo 'criar'): é "ainda não chegou nada", não um erro de validação
    if not _tem_planilha(pasta_bronze, projeto["tabelas"]):
        return _registrar_execucao(raiz, {"projeto": nome, "publicado": False, "sem_planilhas": str(pasta_bronze),
                                          "avisos_migracao": avisos_migracao,
                                          "segundos": round(time.time() - inicio, 1)})

    resultado = {"projeto": nome, "tabelas": {}, "validacoes": [],
                 "avisos_migracao": avisos_migracao, "fontes": registros_fontes,
                 "bronze": conferir_bronze(pasta_bronze, projeto["tabelas"])}
    silver, quarentenas, duplicadas, qualidade, de_paras, erros_detalhados = {}, {}, {}, [], [], []
    for nt, t in projeto["tabelas"].items():
        bruto, leitura = ler_tabela(pasta_bronze, nt, t)
        s, q, dup, resumo, qual, dp, erros = tratar_tabela(bruto, t, cfg.regional(projeto))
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
        if resumo.get("conflitos_grao"):
            resultado["validacoes"].append((
                f"silver: {nt} com {resumo['conflitos_grao']} conflito(s) de grão "
                "(mesma chave, conteúdo diferente — chave provavelmente incompleta; "
                "linhas mantidas, não descartadas)", resumo["conflitos_grao"], False))
        for alerta in resumo.get("alertas_escala") or []:
            resultado["validacoes"].append((f"silver: {nt} — {alerta}", 1, False))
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
    resultado["conflitos_dimensao"] = {}
    for nd, d in dims_cfg.items():
        dims[nd], info_dim = construir_dimensao(nd, d, silver)
        conflitos = info_dim["conflitos"]
        resultado["conflitos_dimensao"][nd] = info_dim
        if info_dim["tipo_scd"] == 2:
            rotulo_dim = (
                f"gold: {nd} SCD tipo 2 com {info_dim['versoes']} "
                "versão(ões) com vigência (fato liga na versão da "
                "data dele; histórico preservado)")
            aprovada_dim = True
        elif info_dim["tipo_scd"] == 1:
            rotulo_dim = (
                f"gold: {nd} SCD tipo 1 declarado com atributo "
                "divergente para a mesma chave (fica o mais "
                "recente e o histórico é reatribuído de propósito)")
            aprovada_dim = True
        else:
            # sem SCD declarado, atributo que muda NÃO resolve por
            # moda em silêncio: a publicação reprova até declarar
            # tipo 1 (reatribui) ou tipo 2 (preserva o histórico)
            rotulo_dim = (
                f"gold: {nd} com atributo divergente para a mesma "
                "chave sem SCD declarado (declare scd {tipo: 1} "
                "para sobrescrever pelo mais recente ou {tipo: 2, "
                "vigencia_de: <data>} para guardar cada versão; "
                "sem declarar, o histórico seria reatribuído ao "
                "valor mais frequente em silêncio)")
            aprovada_dim = conflitos == 0
        resultado["validacoes"].append(
            (rotulo_dim, conflitos, aprovada_dim))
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
        # turnos declarados: turno + data operacional (madrugada do
        # turno da noite pertence ao dia em que o turno começou)
        from motor_lake.turnos import aplicar_no_fato, turnos_declarados
        cfg_turnos = turnos_declarados(projeto)
        if cfg_turnos:
            fatos[nf] = aplicar_no_fato(fatos[nf], cfg_turnos)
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
            (f"gold: {nf} com linha sem correspondência na dimensão "
             f"(órfã ou chave nula; {info.get('linhas_orfas', 0)} órfã(s), "
             f"{info.get('linhas_chave_nula', 0)} com chave nula)"
             + (f" (limite {limite_orfas:g}%; achado {pct_orfas:g}% das linhas)" if limite_orfas else ""),
             info["chaves_orfas"], pct_orfas <= limite_orfas if limite_orfas else info["chaves_orfas"] == 0))
        if f.get("data"):
            sem_data = int(fatos[nf]["data"].isna().sum())
            resultado["validacoes"].append((f"gold: {nf} com data vazia", sem_data, sem_data == 0))
        for m, agg in cfg.normalizar_medidas(f.get("medidas")).items():
            if agg == "soma":
                diferenca = abs(float(fatos[nf][m].sum()) - float(silver[f["tabela"]][m].sum()))
                resultado["validacoes"].append((f"gold: soma de {nf}.{m} igual à do silver", round(diferenca, 2),
                                                diferenca < 0.01))

    # calendário cobre também as datas de papel: entrega em janeiro do ano
    # seguinte com pedidos até dezembro cairia no membro vazio do calendário
    series_de_datas = [fatos[nf]["data"] for nf in fatos if "data" in fatos[nf]]
    for nf, f in fatos_cfg.items():
        for papel in cfg._lista(f.get("datas_papel")):
            if nf in fatos and papel in fatos[nf]:
                series_de_datas.append(fatos[nf][papel])
    datas = pd.concat(series_de_datas, ignore_index=True) if series_de_datas else []  # projeto sem data: sem calendário
    from motor_lake.calendario_fiscal import declarado as _fiscal_declarado
    from motor_lake.calendario_operacional import \
        declarado as _operacional_declarado
    from motor_lake.turnos import turnos_declarados as _turnos_decl
    from motor_lake.semana_trabalho import (
        compostas_declaradas as _compostas_decl,
        declarado as _semana_decl,
        equipes_declaradas as _equipes_decl,
        semanas_regionais_declaradas as _semanas_reg_decl)
    calendario, _ponte = construir_calendario(
        datas, cfg.carregar_eventos(projeto, raiz_projeto),
        cfg.regional(projeto).get("idioma"),
        fiscal=_fiscal_declarado(projeto),
        regionais=cfg.carregar_eventos_regionais(projeto,
                                                 raiz_projeto),
        turnos=_turnos_decl(projeto),
        operacional=_operacional_declarado(projeto),
        semana_trabalho=_semana_decl(projeto),
        semanas_regionais=_semanas_reg_decl(projeto),
        equipes=_equipes_decl(projeto),
        compostas=_compostas_decl(projeto))

    # pontes M:N declaradas (modelo.pontes): publicadas no Gold com
    # grão do fato + sk da dimensão; órfã cai no -1 contada
    pontes = {}
    for np_, ponte_cfg in (modelo.get("pontes") or {}).items():
        pontes[np_], info_ponte = construir_ponte(
            np_, ponte_cfg, fatos_cfg, dims_cfg, dims, silver)
        resultado["validacoes"].append((
            f"gold: ponte {np_} ({ponte_cfg.get('fato')} × "
            f"{ponte_cfg.get('dimensao')}) com membro sem "
            "correspondência na dimensão (cai no -1)",
            info_ponte["orfas"], info_ponte["orfas"] == 0))

    relatorios = {}
    for nr, r in (projeto.get("relatorios") or {}).items():
        relatorios[nr] = construir_relatorio(r, fatos, dims, dims_cfg, fatos_cfg, calendario)

    resultado["publicado"] = all(ok for _, _, ok in resultado["validacoes"])
    resultado["dimensoes"] = {nd: len(df) - 1 for nd, df in dims.items()}
    resultado["fatos"] = {nf: len(df) for nf, df in fatos.items()}
    resultado["pontes"] = {np_: len(df) for np_, df in pontes.items()}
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
        # de-para de padronização de coluna sensível mostraria o nome inteiro
        de_paras = [{**x,
                     "como_chegou": mascarar_valor(x["como_chegou"], sensiveis.get(x["coluna"])),
                     "padronizado": mascarar_valor(x["padronizado"], sensiveis.get(x["coluna"]))}
                    if x.get("coluna") in sensiveis else x for x in de_paras]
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
        from motor_lake.contrato_entregas import (
            checklist_df as _checklist_df, registro_do_projeto as _registro_proj)
        escrever_excel({"resumo": resumo_df, "colunas": pd.DataFrame(qualidade),
                        # inventário de 80 itens SEMPRE no _qualidade,
                        # publicado ou não (antes só no não-publicou)
                        "checklist_inventario_80": _checklist_df(_registro_proj(
                            "arquivos", projeto,
                            tabelas={**dims_pub, **fatos_pub},
                            relatorios_declarados=bool(
                                projeto.get("relatorios")))),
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
        pontes_pub = mascarar_tabelas(pontes, sensiveis)
        modelo = {**dims_pub, **({"dim_calendario": calendario} if len(calendario) else {}),
                  **fatos_pub, **pontes_pub}
        from motor_lake.particoes import particoes_declaradas
        particoes_modelo = particoes_declaradas(projeto)
        info_particoes = {}
        for nm, df in modelo.items():
            info = gravar_parquet(df, tmp / "gold" / "modelo", nm,
                                  particoes=particoes_modelo.get(nm))
            if info:
                info_particoes[nm] = info
        if info_particoes:
            resultado["particoes"] = info_particoes
        escrever_livro_modelo(dims_pub, fatos_pub, calendario, projeto, tmp / "gold" / f"{nome}_modelo.xlsx", pontes=pontes_pub)
        # relatórios: UM Excel (índice + uma aba cada) e os JSON que o painel web lê
        detalhes_relatorios = {nr: df.attrs.get("detalhe")
                               for nr, (df, _f) in relatorios.items()}
        relatorios = {nr: (ordenar_relatorio(df, projeto["relatorios"][nr], f), f) for nr, (df, f) in relatorios.items()}
        relatorios_pub = {
            nr: (mascarar_tabelas(
                {"_": df},
                sensiveis_para_relatorio(
                    sensiveis,
                    (projeto["relatorios"][nr] or {}).get("agrupar_por")))["_"], f)
            for nr, (df, f) in relatorios.items()}
        # detalhe ao clicar: mesmo mascaramento LGPD, limite declarado
        from motor_lake.funcionalidades import configuracao_funcionalidades
        _func = configuracao_funcionalidades(projeto)
        for nr, detalhe in detalhes_relatorios.items():
            if not detalhe or not _func["detalhe_ao_clicar"]:
                detalhes_relatorios[nr] = None
                continue
            limite = _func["limite_detalhe"]
            linhas_det = pd.DataFrame(detalhe["linhas"]).head(limite)
            if len(linhas_det):
                linhas_det = mascarar_tabelas(
                    {"_": linhas_det},
                    sensiveis_para_relatorio(
                        sensiveis,
                        (projeto["relatorios"][nr] or {}).get("agrupar_por")))["_"]
            detalhes_relatorios[nr] = {
                "total_linhas": detalhe["total_linhas"],
                "limite": limite,
                "colunas": detalhe["colunas"],
                "linhas": json.loads(linhas_det.to_json(
                    orient="records", force_ascii=False, date_format="iso")),
                "mascarado": True,
            }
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
                "fatos": fatos_pub, "pontes": pontes_pub,
                "calendario": calendario, "relatorios": relatorios_pub},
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
                       tmp / "gold" / f"{nome}_guia_power_bi.md", pontes=pontes_pub)
        except Exception as erro:   # noqa: BLE001 - o guia nunca derruba a publicação dos dados
            resultado["aviso_guia_power_bi"] = f"{type(erro).__name__}: {erro}"
        (tmp / "gold" / "_painel").mkdir(parents=True, exist_ok=True)
        gravar_fluxo(projeto, resultado, quarentenas_pub, dims_pub, fatos_pub, dims_cfg, fatos_cfg, tmp / "gold" / "_painel" / "_fluxo.json")
        for nr, (df, formatos) in relatorios_pub.items():
            gravar_json_relatorio(df, formatos, projeto["relatorios"][nr], tmp / "gold" / "_painel" / f"{nr}.json",
                                  detalhe=detalhes_relatorios.get(nr))
        # itens 3–6: camada semântica, alertas, agendamento e API gold
        # leem os MESMOS números publicados; divergência reprova abaixo
        from motor_lake.funcionalidades import (
            agora_iso, avaliar_alertas_negocio, calcular_metricas_semanticas,
            conferir_camada_semantica, documentacao_api_gold,
            instrucao_agendamento)
        _relatorios_json = {
            nr: {"medidas": [{"nome": m} for m in formatos],
                 "agrupar_por": cfg._lista(
                     projeto["relatorios"][nr].get("agrupar_por")),
                 "linhas": json.loads(df.to_json(
                     orient="records", force_ascii=False, date_format="iso"))}
            for nr, (df, formatos) in relatorios_pub.items()}
        _fatos_json = {
            nf: json.loads(df.to_json(orient="records", force_ascii=False,
                                      date_format="iso"))
            for nf, df in fatos_pub.items()}
        metricas_semanticas = calcular_metricas_semanticas(
            projeto, _relatorios_json, _fatos_json)
        alertas_negocio = avaliar_alertas_negocio(
            projeto, metricas_semanticas, projeto_nome=nome)
        (tmp / "gold" / "_painel" / "_metricas_semanticas.json").write_text(
            json.dumps(metricas_semanticas, ensure_ascii=False, indent=1),
            encoding="utf-8")
        (tmp / "gold" / "_painel" / "_alertas_negocio.json").write_text(
            json.dumps(alertas_negocio, ensure_ascii=False, indent=1),
            encoding="utf-8")
        (tmp / "gold" / f"{nome}_api_gold.md").write_text(
            documentacao_api_gold(projeto, nome), encoding="utf-8")
        (tmp / "gold" / f"{nome}_agendamento.json").write_text(
            json.dumps(instrucao_agendamento(projeto, nome),
                       ensure_ascii=False, indent=1), encoding="utf-8")
        resultado["metricas_semanticas"] = metricas_semanticas
        resultado["alertas_negocio"] = alertas_negocio
        resultado["agendamento"] = instrucao_agendamento(projeto, nome)
        _guia = tmp / "gold" / f"{nome}_guia_power_bi.md"
        if metricas_semanticas and _guia.exists():
            with open(_guia, "a", encoding="utf-8") as _arquivo:
                _arquivo.write("\n## Camada semântica (mesma definição do "
                               "painel, do relatório e da API)\n\n")
                for _m in metricas_semanticas.values():
                    _arquivo.write(
                        f"- **{_m['rotulo']}** (dono: {_m['dono'] or '—'}; "
                        f"unidade: {_m['unidade'] or '—'}): "
                        f"`{_m['dax'] or 'sem DAX: ' + _m['motivo_ausencia']}`\n")
        _problemas_semantica = conferir_camada_semantica(
            projeto, metricas_semanticas,
            dax_texto=_guia.read_text(encoding="utf-8") if _guia.exists() else "")
        if _problemas_semantica:
            apagar_pasta(tmp)
            from motor_lake.garantia_entregas import ErroGarantiaEntrega
            raise ErroGarantiaEntrega(_problemas_semantica,
                                      f"projeto {nome!r} (camada semântica)")
        # TRAVA DE GARANTIA DAS ENTREGAS: nenhuma entrega errada em
        # silêncio, em nenhum projeto. Divergiu, reprova a publicação
        # antes da troca e a entrega anterior fica intacta.
        problemas_garantia = _garantia_entregas_arquivos(
            nome, projeto, resultado, tmp, dims_pub, fatos_pub, calendario,
            relatorios_pub, qualidade_ctx, pontes_pub=pontes_pub)
        if problemas_garantia:
            apagar_pasta(tmp)
            from motor_lake.garantia_entregas import ErroGarantiaEntrega
            raise ErroGarantiaEntrega(problemas_garantia,
                                      f"projeto {nome!r} (arquivos)")
        resultado["garantia_entregas"] = "aprovada"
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
            from motor_lake.funcionalidades import registrar_historico
            resultado["historico_rodada"] = registrar_historico(
                raiz / CONTROLE / f"historico_rodadas_{nome}.jsonl",
                {"projeto": nome, "registrado_em": agora_iso(),
                 "metricas": resultado.get("metricas_semanticas") or {},
                 "limiar_percentual": resultado["agendamento"]["limiar_percentual"]})
        except OSError as erro_historico:
            resultado["aviso_historico"] = str(erro_historico)
        try:
            gravar_auditoria_jsonl(raiz / CONTROLE / "auditoria_qualidade.jsonl",
                                   qualidade_ctx)
        except OSError as erro_auditoria:
            resultado["aviso_auditoria"] = str(erro_auditoria)
        # espelho na nuvem declarado (DATALAKE_NUVEM): sobe silver+gold
        # publicados como versão nova; falha não desfaz a publicação local,
        # mas aparece nomeada (nunca "achei que estava na nuvem")
        try:
            from motor_lake.nuvem import (destino_do_projeto, destino_nuvem,
                                          destino_replica,
                                          destinos_regioes,
                                          publicar_com_regioes,
                                          publicar_com_replica,
                                          publicar_com_replicacao_objetos,
                                          destino_replicacao_objetos,
                                          replicacao_objetos_declarada,
                                          publicar_com_bidirecional,
                                          publicar_com_bidirecional_regioes,
                                          destinos_bidirecional_regioes,
                                          destino_replicacao_bidirecional,
                                          replicacao_bidirecional_declarada,
                                          publicar_na_nuvem,
                                          regiao_primaria,
                                          regioes_declaradas,
                                          replicacao_declarada)
            destino = destino_nuvem()
            from motor_lake.criptografia import criptografia_do_espelho
            cripto_espelho = criptografia_do_espelho(projeto)
            from motor_lake.retencao_legal import \
                retencao_legal_do_espelho
            trava_espelho = retencao_legal_do_espelho(projeto)
            from motor_lake.arquivamento import \
                arquivamento_do_espelho
            frio_espelho = arquivamento_do_espelho(projeto)
            from motor_lake.assinatura import assinatura_do_espelho
            assinatura_espelho = assinatura_do_espelho(projeto)
            if destino is None and assinatura_espelho:
                resultado["aviso_nuvem"] = (
                    "assinatura do manifesto declarada, mas "
                    "DATALAKE_NUVEM não está definido no .env: nada "
                    "foi espelhado nem assinado na nuvem nesta "
                    "rodada")
            if destino is None and trava_espelho:
                resultado["aviso_nuvem"] = (
                    "retenção legal do espelho declarada "
                    f"({trava_espelho.get('modo') or 'legal_hold'}), "
                    "mas DATALAKE_NUVEM não está definido no .env: "
                    "nada foi espelhado nem travado na nuvem nesta "
                    "rodada")
            if destino is None and cripto_espelho:
                # declarado mas espelho desligado: não finge que protege
                resultado["aviso_nuvem"] = (
                    "criptografia do espelho declarada "
                    f"({cripto_espelho.get('modo')}), mas DATALAKE_NUVEM "
                    "não está definido no .env: nada foi espelhado nem "
                    "criptografado na nuvem nesta rodada")
            if destino is None and frio_espelho:
                resultado["aviso_nuvem"] = (
                    "arquivamento do espelho declarado (classe "
                    f"{frio_espelho.get('classe')}), mas "
                    "DATALAKE_NUVEM não está definido no .env: nada "
                    "foi espelhado nem arquivado na nuvem nesta "
                    "rodada")
            from motor_lake.compaction import \
                compaction_espelho_declarada as _comp_esp
            if destino is None and _comp_esp(projeto):
                resultado["aviso_nuvem"] = (
                    "compaction do espelho declarada, mas "
                    "DATALAKE_NUVEM não está definido no .env: "
                    "nenhum arquivo pequeno foi consolidado "
                    "nesta rodada")
            from motor_lake.vacuum import vacuum_declarado as _vac
            if destino is None and _vac(projeto):
                resultado["aviso_nuvem"] = (
                    "vacuum de versões antigas declarado, mas "
                    "DATALAKE_NUVEM não está definido no .env: "
                    "nenhuma versão antiga foi limpa nesta rodada")
            replicacao = replicacao_declarada(projeto)
            regioes = regioes_declaradas(projeto)
            replicacao_obj = replicacao_objetos_declarada(projeto)
            replicacao_bi = replicacao_bidirecional_declarada(projeto)
            if destino is None and replicacao_obj:
                resultado["aviso_nuvem"] = (
                    "replicação de objetos entre buckets declarada, "
                    "mas DATALAKE_NUVEM não está definido no .env: "
                    "sem espelho primário não há objetos para copiar "
                    "nesta rodada")
            if destino is None and replicacao_bi:
                resultado["aviso_nuvem"] = (
                    "replicação bidirecional declarada, mas "
                    "DATALAKE_NUVEM não está definido no .env: "
                    "sem espelho primário não há lado para "
                    "sincronizar nesta rodada")
            if destino is None and regioes:
                resultado["aviso_nuvem"] = (
                    "replicação entre regiões declarada, mas "
                    "DATALAKE_NUVEM não está definido no .env: "
                    "sem espelho primário não há foto para "
                    "replicar nesta rodada")
            if destino is None and replicacao:
                resultado["aviso_nuvem"] = (
                    "replicação entre buckets declarada, mas "
                    "DATALAKE_NUVEM não está definido no .env: "
                    "sem espelho primário não há foto para "
                    "replicar nesta rodada")
            if destino is not None:
                # subprefixo por projeto: dois projetos no mesmo
                # DATALAKE_NUVEM dividiam manifesto e um apagava o
                # espelho do outro na limpeza
                destino = destino_do_projeto(destino, nome)
                if regiao_primaria(projeto):
                    destino["regiao"] = regiao_primaria(projeto)
                from motor_lake.retencao import retencao_declarada
                from motor_lake.compaction import \
                    compaction_espelho_declarada
                from motor_lake.vacuum import vacuum_declarado
                vacuum_espelho = vacuum_declarado(projeto)
                opcoes_nuvem = dict(
                    manter_versoes=max(
                        retencao_declarada(projeto).get(
                            "versoes_nuvem", 2),
                        (vacuum_espelho or {}).get(
                            "manter_versoes", 2)),
                    vacuum=vacuum_espelho,
                    compaction=compaction_espelho_declarada(
                        projeto),
                    criptografia=cripto_espelho,
                    retencao_legal=trava_espelho,
                    arquivamento=frio_espelho,
                    assinatura=assinatura_espelho)
                if regioes:
                    # regiões declaradas: mesma foto em cada uma,
                    # falha parcial e atraso nomeados por região,
                    # origem nunca apagada para compensar
                    resultado["nuvem"] = publicar_com_regioes(
                        {SILVER: raiz / SILVER / nome,
                         GOLD: raiz / GOLD / nome},
                        destino,
                        destinos_regioes(projeto, nome),
                        **opcoes_nuvem)
                elif replicacao_obj:
                    # cópia objeto a objeto para o outro bucket,
                    # preservando retenção legal; falha parcial
                    # nomeada, origem nunca apagada
                    destino_obj = destino_replicacao_objetos(
                        projeto, nome)
                    resultado["nuvem"] = \
                        publicar_com_replicacao_objetos(
                            {SILVER: raiz / SILVER / nome,
                             GOLD: raiz / GOLD / nome},
                            destino, destino_obj, **opcoes_nuvem)
                    if destino_obj is None:
                        variavel = replicacao_obj.get(
                            "destino_env") or "DATALAKE_NUVEM_OBJETOS"
                        resultado["nuvem"]["replicacao_objetos"] = {
                            "estado": "nao_configurada",
                            "aviso": (
                                "replicação de objetos declarada, "
                                f"mas a variável {variavel} não está "
                                "no .env: a foto subiu só no espelho "
                                "primário, sem cópia no bucket de "
                                "destino")}
                elif replicacao_bi and replicacao_bi.get("regioes"):
                    # bidirecional entre regiões: publica no
                    # primário e sincroniza com cada região pela
                    # resolução declarada, com conflito/atraso/
                    # falha nomeados por região
                    resultado["nuvem"] = \
                        publicar_com_bidirecional_regioes(
                            {SILVER: raiz / SILVER / nome,
                             GOLD: raiz / GOLD / nome},
                            destino,
                            destinos_bidirecional_regioes(
                                projeto, nome),
                            resolucao=replicacao_bi.get("resolucao")
                            or "manual", **opcoes_nuvem)
                elif replicacao_bi:
                    # sincroniza os dois lados com a resolução de
                    # conflito declarada; perdedor preservado,
                    # nada apagado de nenhum lado
                    outro_bi = destino_replicacao_bidirecional(
                        projeto, nome)
                    resultado["nuvem"] = publicar_com_bidirecional(
                        {SILVER: raiz / SILVER / nome,
                         GOLD: raiz / GOLD / nome},
                        destino, outro_bi,
                        resolucao=replicacao_bi.get("resolucao")
                        or "manual",
                        criptografia_outro=replicacao_bi.get(
                            "criptografia"),
                        arquivamento_outro=replicacao_bi.get(
                            "arquivamento"),
                        vacuum_outro=replicacao_bi.get(
                            "vacuum"),
                        compaction_outro=replicacao_bi.get(
                            "compaction"),
                        assinatura_outro=replicacao_bi.get(
                            "assinatura"), **opcoes_nuvem)
                    if outro_bi is None:
                        variavel = replicacao_bi.get(
                            "destino_env") \
                            or "DATALAKE_NUVEM_BIDIRECIONAL"
                        resultado["nuvem"][
                            "replicacao_bidirecional"] = {
                            "estado": "nao_configurada",
                            "aviso": (
                                "replicação bidirecional "
                                "declarada, mas a variável "
                                f"{variavel} não está no .env: a "
                                "foto subiu só no espelho "
                                "primário, sem sincronizar o "
                                "outro lado")}
                elif replicacao:
                    # destino secundário declarado: mesma foto nos
                    # dois buckets, falha parcial nomeada, origem
                    # nunca apagada para compensar a réplica
                    secundaria = destino_replica(projeto, nome)
                    resultado["nuvem"] = publicar_com_replica(
                        {SILVER: raiz / SILVER / nome,
                         GOLD: raiz / GOLD / nome},
                        destino, secundaria, **opcoes_nuvem)
                    if secundaria is None:
                        variavel = replicacao.get("destino_env") or \
                            "DATALAKE_NUVEM_REPLICA"
                        resultado["nuvem"]["replicacao"] = {
                            "estado": "nao_configurada",
                            "aviso": (
                                "replicação declarada, mas a "
                                f"variável {variavel} não está no "
                                ".env: a foto subiu só no espelho "
                                "primário, sem cópia no bucket "
                                "secundário")}
                else:
                    resultado["nuvem"] = publicar_na_nuvem(
                        {SILVER: raiz / SILVER / nome,
                         GOLD: raiz / GOLD / nome},
                        destino, **opcoes_nuvem)
        except Exception as erro_nuvem:  # noqa: BLE001 - vira aviso nomeado
            resultado["aviso_nuvem"] = str(erro_nuvem)
        # retenção/limpeza declarada: só apaga o declarado (foto
        # acumulada vencida, versão do espelho além da retenção),
        # nunca o rollback, e audita em 5_controle/limpeza.jsonl
        try:
            from motor_lake.retencao import aplicar_retencao
            registro_retencao = aplicar_retencao(
                nome, projeto, pasta_bronze, raiz / CONTROLE,
                resultado_nuvem=resultado.get("nuvem"))
            if registro_retencao:
                resultado["retencao"] = registro_retencao
        except Exception as erro_retencao:  # noqa: BLE001 - aviso nomeado
            resultado["aviso_retencao"] = str(erro_retencao)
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
            # não publicou: 3 Excel de controle em qualquer esteira
            # (qualidade entra junto de erros e governança)
            from motor_lake.contrato_entregas import (
                checklist_df, registro_do_projeto)
            escrever_excel(
                {"resumo": pd.DataFrame([qualidade_ctx["resumo"]]),
                 "checklist_inventario_80": checklist_df(
                     registro_do_projeto(
                         "arquivos", projeto,
                         tabelas={**silver, **dims, **fatos},
                         relatorios_declarados=bool(
                             projeto.get("relatorios"))))},
                pasta_controle / f"{nome}_qualidade.xlsx", legivel=True)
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
        prefixo = ""
        if arquivo.exists() and arquivo.stat().st_size:
            with open(arquivo, "rb") as f:
                f.seek(-1, 2)
                prefixo = "" if f.read() == b"\n" else "\n"  # não cola na linha truncada
        with open(arquivo, "a", encoding="utf-8-sig", newline="") as f:
            if prefixo:
                f.write(prefixo)
            linha.to_csv(f, header=not arquivo.exists() or arquivo.stat().st_size == 0,
                         index=False, sep=";")

    try:
        _tentar(gravar)
    except OSError:  # aberto no Excel, disco cheio...: avisa, não desfaz a publicação
        # o diário aberto no Excel não pode desfazer nem esconder uma publicação que já aconteceu: só avisa
        r["aviso_controle"] = (f"o diário {arquivo} está aberto em outro programa (Excel?): esta rodada não "
                               "foi anotada nele. Feche o arquivo; as próximas rodadas são anotadas normalmente.")
    r["_registrado"] = True
    return r
