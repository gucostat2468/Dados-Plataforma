"""Incremental refresh / hybrid table declarado (Power BI).

Antes, declarar ``modelo.incremental`` era ignorado em silêncio: nem
referência quebrada reprovava, nenhum guia saía e a pessoa configurava a
política na mão no Power BI achando que a esteira tinha conferido a
janela — ou, pior, achava que correção em dado antigo continuaria
entrando depois de ligar o incremental.

Agora o declarado vira instrução conferida (anti-adivinhação: fato,
coluna de data e janelas só valem se declarados):

.. code-block:: yaml

    modelo:
      incremental:
        fato_vendas:
          coluna_data: data        # padrão: a data ativa do fato
          arquivar: {quantidade: 5, unidade: anos}    # anos|meses|dias
          atualizar: {quantidade: 30, unidade: dias}  # janela relida
          hibrido: false           # true: partição tempo real DirectQuery
          detectar_mudancas: atualizado_em  # opcional, coluna publicada

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: incremental refresh só existe no Power BI publicado (Service);
Parquet, Excel, HTML e painel gerados aqui continuam sendo a foto
completa. Na atualização, só a janela ``atualizar`` é relida da origem:
correção em linha mais antiga que a janela **não entra** (a partição
arquivada não é relida), e linha mais velha que ``arquivar`` **sai do
modelo** — some do relatório, não fica guardada. Linha sem data não cai
em partição nenhuma. A primeira publicação lê tudo (é a mais demorada).
Hybrid table (``hibrido: true``) soma uma partição DirectQuery de tempo
real e exige capacidade Premium/PPU no Power BI; sem isso a política não
liga. As medidas DAX oficiais não mudam: partição é armazenamento, não
regra de cálculo.
"""
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

UNIDADES = ("anos", "meses", "dias")
_DIAS_UNIDADE = {"anos": 365, "meses": 30, "dias": 1}


def dias_da_janela(janela) -> int | None:
    """Janela declarada -> dias aproximados (comparação/aviso, não corte)."""
    if not isinstance(janela, dict):
        return None
    quantidade, unidade = janela.get("quantidade"), janela.get("unidade")
    if not isinstance(quantidade, (int, float)) \
            or isinstance(quantidade, bool) or unidade not in _DIAS_UNIDADE \
            or quantidade != quantidade or quantidade in (float("inf"), float("-inf")) \
            or quantidade <= 0:
        return None
    return int(round(quantidade)) * _DIAS_UNIDADE[unidade]


def incremental_declarado(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    incremental = modelo.get("incremental")
    return incremental if isinstance(incremental, dict) else {}


def _corte(referencia: date, janela: dict) -> date:
    """Data de corte da janela contada da referência (calendário real)."""
    quantidade, unidade = int(janela["quantidade"]), janela["unidade"]
    if unidade == "dias":
        return referencia - timedelta(days=quantidade)
    if unidade == "meses":
        ano, mes = referencia.year, referencia.month - quantidade
        ano, mes = ano + (mes - 1) // 12, (mes - 1) % 12 + 1
    else:
        ano, mes = referencia.year - quantidade, referencia.month
    # 29/02 menos 1 ano vira 28/02, não erro
    dia = min(referencia.day, [31, 29 if ano % 4 == 0 and
                               (ano % 100 != 0 or ano % 400 == 0) else 28,
                               31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mes - 1])
    return date(ano, mes, dia)


def montar_incremental(nome, projeto, fatos, referencia=None) -> dict:
    """Estrutura conferida das políticas + avisos a partir dos dados."""
    referencia = referencia or date.today()
    fatos_cfg = ((projeto or {}).get("modelo") or {}).get("fatos") or {}
    tabelas = []
    for nome_fato, cfg in incremental_declarado(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        coluna_data = cfg.get("coluna_data") or \
            (fatos_cfg.get(nome_fato) or {}).get("data") or "data"
        arquivar, atualizar = cfg.get("arquivar") or {}, \
            cfg.get("atualizar") or {}
        avisos = []
        df = (fatos or {}).get(nome_fato)
        # no fato publicado a data ativa chama-se 'data'; a coluna
        # declarada pode ser ela ou uma data de papel publicada
        data_do_fato = (fatos_cfg.get(nome_fato) or {}).get("data")
        if df is not None and coluna_data in df.columns:
            coluna_df = coluna_data
        elif df is not None and coluna_data == data_do_fato \
                and "data" in df.columns:
            coluna_df = "data"  # data ativa publicada como 'data'
        elif df is not None:
            coluna_df = None
            avisos.append(
                f"coluna_data '{coluna_data}' não está publicada no fato "
                f"'{nome_fato}' (nem é a data ativa): contagens não foram "
                "feitas sobre outra coluna em silêncio — publique a "
                "coluna como data de papel/degenerada ou corrija a "
                "declaração; a expressão M abaixo NÃO vale até lá")
        else:
            coluna_df = "data"
        linhas = fora_arquivo = fora_janela = sem_data = 0
        particoes = None
        if df is not None and coluna_df and coluna_df in df.columns and len(df):
            datas = pd.to_datetime(df[coluna_df], errors="coerce")
            linhas = int(len(df))
            sem_data = int(datas.isna().sum())
            if dias_da_janela(arquivar):
                corte_arq = _corte(referencia, arquivar)
                fora_arquivo = int((datas < pd.Timestamp(corte_arq)).sum())
                # estimativa: 1 partição por ano arquivado + 1 por mês
                # da janela de atualização (o Power BI pode agrupar
                # diferente; a ordem de grandeza é esta)
                particoes = max(1, round(dias_da_janela(arquivar) / 365)) \
                    + max(1, round((dias_da_janela(atualizar) or 0) / 30))
            if dias_da_janela(atualizar):
                corte_at = _corte(referencia, atualizar)
                fora_janela = int((datas < pd.Timestamp(corte_at)).sum())
            if fora_arquivo:
                avisos.append(
                    f"{fora_arquivo} de {linhas} linha(s) são mais "
                    f"velhas que a janela de arquivo ({arquivar.get('quantidade')} "
                    f"{arquivar.get('unidade')} contados de "
                    f"{referencia.isoformat()}): ao ligar o incremental "
                    "elas SAEM do modelo e somem do relatório")
            if fora_janela and fora_janela > fora_arquivo:
                avisos.append(
                    f"{fora_janela - fora_arquivo} linha(s) ficam na "
                    "partição arquivada: correção nelas na origem NÃO "
                    "entra nas próximas atualizações (só a janela de "
                    f"{atualizar.get('quantidade')} "
                    f"{atualizar.get('unidade')} é relida)")
            if sem_data:
                avisos.append(
                    f"{sem_data} linha(s) sem data em {coluna_data}: "
                    "não caem em partição nenhuma e podem sumir do "
                    "modelo incremental")
            if linhas and not fora_janela and not sem_data:
                avisos.append(
                    "todas as linhas estão dentro da janela de "
                    "atualização: hoje o incremental releria tudo do "
                    "mesmo jeito (o ganho aparece quando o histórico "
                    "crescer além da janela)")
        if cfg.get("hibrido"):
            avisos.append(
                "hybrid table exige capacidade Premium/PPU no Power BI "
                "e uma partição DirectQuery na origem: sem isso a "
                "política não liga; a partição de tempo real consulta "
                "a origem a cada clique (lento/fora do ar = relatório "
                "lento/erro nessa parte)")
        tabelas.append({
            "fato": str(nome_fato), "coluna_data": coluna_data,
            "arquivar": arquivar, "atualizar": atualizar,
            "hibrido": bool(cfg.get("hibrido")),
            "detectar_mudancas": cfg.get("detectar_mudancas"),
            "referencia": referencia.isoformat(), "linhas": linhas,
            "fora_arquivo": fora_arquivo, "fora_janela": fora_janela,
            "sem_data": sem_data, "particoes_estimadas": particoes,
            "avisos": avisos,
            # filtro M que o Power BI usa para montar as partições:
            # RangeStart/RangeEnd são parâmetros DateTime criados no
            # Power Query; sem eles a política não tem onde cortar
            "expressao_m": (
                f"Table.SelectRows(fonte, each [{coluna_data}] >= "
                f"RangeStart and [{coluna_data}] < RangeEnd)"),
        })
    return {"projeto": nome, "tabelas": tabelas}


def renderizar_md(incremental: dict) -> str:
    linhas = [f"# Incremental refresh / hybrid — {incremental['projeto']}",
              "",
              "Política(s) declarada(s) em `modelo.incremental`. O "
              "incremental só existe no **Power BI publicado "
              "(Service)**: Parquet, Excel, HTML e painel gerados aqui "
              "continuam sendo a foto completa, e as medidas DAX "
              "oficiais não mudam (partição é armazenamento, não regra "
              "de cálculo).", "",
              "> ⚠ Em linguagem simples: a cada atualização, só a "
              "janela de atualização é relida da origem. Correção em "
              "linha mais antiga que essa janela **não entra** — a "
              "partição arquivada não é relida. Linha mais velha que a "
              "janela de arquivo **sai do modelo** e some do "
              "relatório. A primeira publicação lê tudo e é a mais "
              "demorada. Hybrid table (tempo real) exige capacidade "
              "Premium/PPU.", ""]
    for tab in incremental["tabelas"]:
        linhas += [f"## `{tab['fato']}` — coluna de data "
                   f"`{tab['coluna_data']}`", "",
                   f"- Arquivar (histórico guardado): "
                   f"{tab['arquivar'].get('quantidade')} "
                   f"{tab['arquivar'].get('unidade')}",
                   f"- Atualizar (janela relida a cada refresh): "
                   f"{tab['atualizar'].get('quantidade')} "
                   f"{tab['atualizar'].get('unidade')}",
                   f"- Hybrid table (partição tempo real DirectQuery): "
                   f"{'sim' if tab['hibrido'] else 'não'}"]
        if tab["detectar_mudancas"]:
            linhas.append(
                f"- Detectar mudanças por `{tab['detectar_mudancas']}`: "
                "partição arquivada só é relida se o maior valor dessa "
                "coluna mudar (a coluna precisa ser data/hora da "
                "última alteração na origem)")
        if tab["particoes_estimadas"]:
            linhas.append(
                f"- Partições estimadas: ~{tab['particoes_estimadas']} "
                "(1 por ano arquivado + 1 por mês da janela; o Power "
                "BI pode agrupar um pouco diferente)")
        linhas += ["",
                   "No Power BI Desktop: crie os parâmetros "
                   "`RangeStart` e `RangeEnd` (tipo DateTime) no Power "
                   "Query, filtre a tabela com a expressão abaixo e "
                   "depois defina a política em Modelagem → Atualização "
                   "incremental com as janelas acima. Publique: a "
                   "primeira atualização no Service cria as partições.",
                   "", "```powerquery", f"= {tab['expressao_m']}", "```",
                   ""]
        for aviso in tab["avisos"]:
            linhas.append(f"- ⚠ {aviso}")
        if tab["avisos"]:
            linhas.append("")
    return "\n".join(linhas).rstrip() + "\n"


def escrever_incremental(incremental: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_incremental_refresh.md"
    caminho.write_text(renderizar_md(incremental), encoding="utf-8")
    return caminho
