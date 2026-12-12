"""Relatorio Excel de governanca, qualidade e rastreabilidade da esteira SQL."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from datetime import UTC, datetime
from pathlib import Path

import xlsxwriter
from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela, eh_coluna_lgpd
from motor.conexao import quote_ident
from motor.contrato_semantico_sql import metadados_colunas_normalizados
from motor.silver_sql import normalizar_nome
from motor_lake.qualidade import eh_pendente
from motor_lake.relatorios_qualidade import GLOSSARIO


def _origem_segura(engine: Engine, schema: str) -> dict:
    return {"dialeto": engine.dialect.name, "host": engine.url.host, "porta": engine.url.port,
            "banco": engine.url.database, "schema": schema}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hash_regras(cfg: dict, pasta_sql: Path, banco: str, tabelas: list[str]) -> tuple[str, list[dict]]:
    regras = cfg.get("regras_tabelas") or {}
    relatorios = cfg.get("relatorios") or {}
    versao_explicita = cfg.get("versao_regras")
    base = json.dumps({"regras_tabelas": regras, "relatorios": relatorios,
                       "quarentena_fator_iqr": cfg.get("quarentena_fator_iqr"),
                       "quarentena_max_linhas_iqr": cfg.get("quarentena_max_linhas_iqr"),
                       "max_colunas_iqr_por_tabela": cfg.get("max_colunas_iqr_por_tabela")}, sort_keys=True,
                      ensure_ascii=False, default=str).encode("utf-8")
    arquivos = []
    for subpasta in ("01_silver", "02_regras_negocio"):
        for tabela in tabelas:
            for arquivo in (pasta_sql / subpasta / banco / f"{tabela}.sql", pasta_sql / subpasta / f"{tabela}.sql"):
                if arquivo.is_file() and not any(item["Arquivo de regra"] == str(arquivo) for item in arquivos):
                    arquivos.append({"Arquivo de regra": str(arquivo), "SHA-256": _sha256(arquivo)})
    digest = hashlib.sha256(base + "".join(x["SHA-256"] for x in arquivos).encode()).hexdigest()[:16]
    versao = str(versao_explicita or f"hash:{digest}")
    arquivos.insert(0, {"Arquivo de regra": "config/bancos.yaml", "SHA-256": hashlib.sha256(base).hexdigest()})
    return versao, arquivos


def _descricao_transformacao(coluna) -> str:
    nome, tipo = coluna.nome.lower(), coluna.tipo_sql.lower()
    if eh_coluna_lgpd(coluna.nome):
        return "Classificada como dado pessoal; removida da Gold e dos Parquets analíticos."
    if any(x in tipo for x in ("char", "text", "string")):
        if any(x in nome for x in ("valor", "preco", "preço", "total", "receita", "custo", "salario", "salário")):
            return "Conversão de texto monetário para número; valores sem formato aceito ficam nulos e seguem para revisão quando a regra os captura."
        if any(x in nome for x in ("data", "date", "emissao", "vencimento")):
            return "Conversão de texto para data quando o formato é reconhecido; texto é aparado e espaços são normalizados."
        if nome in {"uf", "estado"}:
            return "Texto aparado, espaços repetidos reduzidos e sigla/estado convertido para maiúsculas."
        return "Texto aparado; espaços repetidos reduzidos; vazio convertido para nulo."
    if any(x in tipo for x in ("numeric", "decimal", "float", "double", "real", "int", "serial")):
        return "Conversão para tipo numérico compatível com a origem; decimais arredondados para quatro casas na Silver."
    if "date" in tipo or "time" in tipo:
        return "Conversão para tipo de data/hora compatível com a origem."
    if any(x in tipo for x in ("bool", "bit")):
        return "Normalização de valores booleanos, inclusive representações 0/1."
    return "Coluna preservada na Silver conforme o tipo de origem."


def _ler_historico(caminho: Path, atual: dict) -> list[dict]:
    historico = []
    if caminho.exists():
        with caminho.open("r", newline="", encoding="utf-8-sig") as arquivo:
            historico = list(csv.DictReader(arquivo, delimiter=";"))[-499:]
    for item in historico:
        if not item.get("run_id"):
            item["run_id"] = "LEGADO (sem identificador)"
    historico.append(atual)
    return historico


def _quarentena(engine: Engine, schema: str, info: InfoTabela, cfg: dict,
                limite_detalhes: int) -> tuple[list[dict], list[dict]]:
    tabela = f"quarentena_{normalizar_nome(info.nome)}"
    fqn = f"{quote_ident(schema)}.{quote_ident(tabela)}"
    chave_cfg = (cfg.get("regras_tabelas") or {}).get(info.nome, {}).get("chave")
    chaves = [chave_cfg] if isinstance(chave_cfg, str) else (chave_cfg or info.pks)
    chaves_norm = [normalizar_nome(c) for c in chaves]
    grupos, detalhes = [], []
    with engine.connect() as conn:
        existe = conn.execute(text("""SELECT EXISTS (
            SELECT 1 FROM information_schema.tables WHERE table_schema=:s AND table_name=:t
        )"""), {"s": schema, "t": tabela}).scalar()
        if not existe:
            return grupos, detalhes
        grupos = [dict(r) for r in conn.execute(text(f"""
            SELECT motivo, COUNT(*) AS ocorrencias
            FROM (SELECT UNNEST(STRING_TO_ARRAY(_motivo_quarentena, '; ')) AS motivo FROM {fqn}) x
            WHERE NULLIF(BTRIM(motivo), '') IS NOT NULL
            GROUP BY motivo ORDER BY ocorrencias DESC, motivo
        """)).mappings().all()]
        colunas = [quote_ident(c) for c in chaves_norm]
        selecao = (", ".join(colunas) + ", ") if colunas else ""
        ordem = (" ORDER BY " + ", ".join(colunas)) if colunas else " ORDER BY _motivo_quarentena"
        rows = conn.execute(text(f"SELECT {selecao}_motivo_quarentena FROM {fqn}{ordem} LIMIT :limite"),
                            {"limite": limite_detalhes}).mappings().all()
        colunas_mapa = {normalizar_nome(c.nome): c for c in info.colunas}
        metadados_col = metadados_colunas_normalizados(
            (cfg.get("regras_tabelas") or {}).get(info.nome, {})
        )
        for row in rows:
            partes_chave = []
            for nome in chaves_norm:
                coluna = colunas_mapa.get(nome)
                classificacao = str(metadados_col.get(nome, {}).get("classificacao", "")).upper()
                restrita = bool(
                    (coluna and (coluna.eh_lgpd or eh_coluna_lgpd(coluna.nome)))
                    or classificacao in {"CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL"}
                )
                valor = "[oculto por classificacao]" if restrita else str(row.get(nome, ""))
                partes_chave.append(f"{nome}={valor}")
            chave = " | ".join(partes_chave)
            motivo = str(row.get("_motivo_quarentena") or "")
            duplicada = "Duplicata na chave" in motivo
            detalhes.append({"Tabela": info.nome, "Chave de rastreio": chave or "(sem chave declarada)",
                             "Ocorrência": motivo,
                             "Destino do registro": "Duplicata removida; outra linha da chave permaneceu"
                             if duplicada else "Separado para revisão; não entrou na Silver"})
    return grupos, detalhes


def gerar_relatorio_governanca(
    banco: str,
    origem: Engine,
    destino: Engine,
    schema_origem: str,
    schema_silver: str,
    schema_gold: str,
    run_id: str,
    infos: list[InfoTabela],
    snapshot: dict,
    resumos_silver: list[dict],
    gold_info: dict,
    reconciliacao: dict,
    schema_drift: list[dict],
    duracao_s: float,
    pasta: Path,
    *,
    schema_silver_staging: str | None = None,
    cfg_banco: dict | None = None,
    pasta_sql: Path = Path("sql"),
    pasta_historico: Path | None = None,
    responsavel: str | None = None,
    limite_detalhes: int = 5_000,
) -> dict[str, Path | str]:
    """Gera planilha auditável da extração até a publicação, mais JSON de integração."""
    cfg_banco = cfg_banco or {}
    pasta.mkdir(parents=True, exist_ok=True)
    gerado = datetime.now(UTC).isoformat(timespec="seconds")
    origem_id, destino_id = _origem_segura(origem, schema_origem), _origem_segura(destino, "")
    silver_by_name = {r["tabela_origem"]: r for r in resumos_silver}
    versao_regras, arquivos_regras = _hash_regras(cfg_banco, pasta_sql, banco, [i.nome for i in infos])
    schema_sil_exec = schema_silver_staging or schema_silver

    escopo, regras, linhagem, problemas, desempenho, detalhes_revisao = [], [], [], [], [], []
    total_registros_separados = sum(int(r.get("linhas_quarentena_total", 0)) for r in resumos_silver)
    for info in infos:
        r = silver_by_name[info.nome]
        recebidas = int(snapshot["linhas_por_tabela"].get(info.nome, 0))
        duplicadas = int(r.get("linhas_duplicadas", 0))
        revisao = int(r.get("linhas_quarentena", 0))
        papel_declarado = (cfg_banco.get("regras_tabelas") or {}).get(info.nome, {}).get("papel")
        escopo.append({"Tabela de origem": f"{info.schema}.{info.nome}",
                       "Tipo": papel_declarado or f"{info.papel_sugerido} (hipótese — não confirmado)",
                       "Linhas recebidas": recebidas, "Linhas válidas na Silver": int(r["linhas_silver"]),
                       "Duplicadas removidas": duplicadas, "Separadas para revisão": revisao,
                       "Destino": "Silver e/ou Gold"})

        regra_tabela = (cfg_banco.get("regras_tabelas") or {}).get(info.nome, {})
        chave = regra_tabela.get("chave") or info.pks
        regras.append({"Tabela": info.nome, "Regra": "Chave de negócio / deduplicação",
                       "Configuração": ", ".join(chave) if isinstance(chave, list) else str(chave),
                       "Efeito": "Mantém uma linha por chave; duplicatas vão para revisão.", "Versão": versao_regras})
        for nome_regra, colunas in (("Obrigatória", regra_tabela.get("obrigatorias") or []),
                                    ("Valor não negativo", regra_tabela.get("positivas") or [])):
            for coluna in colunas:
                regras.append({"Tabela": info.nome, "Regra": nome_regra, "Configuração": coluna,
                               "Efeito": "Registro separado para revisão quando a regra falha.", "Versão": versao_regras})
        for nome_relatorio, definicao in (cfg_banco.get("relatorios") or {}).items():
            fato_meta = gold_info["tabelas"].get(definicao.get("fato"), {})
            fato_origem = fato_meta.get("origem", "").split(".", 1)[-1]
            if fato_origem == normalizar_nome(info.nome):
                regras.append({"Tabela": info.nome, "Regra": f"Indicador {nome_relatorio}",
                    "Configuração": json.dumps(definicao, ensure_ascii=False, default=str),
                    "Efeito": "Agregação de negócio aplicada na Gold completa; a tabela de saída pode ter limite de exibição.",
                    "Versão": versao_regras})
        if r.get("regra_negocio"):
            regras.append({"Tabela": info.nome, "Regra": "SQL de negócio customizado", "Configuração": r["regra_negocio"],
                           "Efeito": "Consulta customizada aplicada após a limpeza Silver.", "Versão": versao_regras})
        if regra_tabela.get("grao"):
            regras.append({
                "Tabela": info.nome,
                "Regra": "Grão analítico declarado",
                "Configuração": regra_tabela["grao"],
                "Efeito": "Define o significado de uma linha do fato; a esteira nao infere esse significado.",
                "Versão": versao_regras,
            })
        for coluna in info.colunas:
            regras.append({"Tabela": info.nome, "Regra": "Transformação de coluna",
                "Configuração": f"{coluna.nome} ({coluna.tipo_sql})",
                "Efeito": _descricao_transformacao(coluna) + " Total de células alteradas não é calculado nesta execução.",
                "Versão": versao_regras})
            linhagem.append({"Tabela de origem": f"{info.schema}.{info.nome}", "Coluna de origem": coluna.nome,
                "Tipo de origem": coluna.tipo_sql, "Chave": "PK" if coluna.eh_pk else ("FK" if coluna.fk_destino else ""),
                "FK de destino": coluna.fk_destino or "", "Classificação": "Dado pessoal/sensível" if coluna.eh_lgpd else "Interno",
                "Bronze": f"00_bronze/{run_id}/{normalizar_nome(info.nome)}",
                "Silver": f"{schema_silver}.{normalizar_nome(info.nome)}",
                "Gold relacionada": ", ".join(n for n, meta in gold_info["tabelas"].items()
                    if meta.get("origem", "").split(".", 1)[-1] == normalizar_nome(info.nome)),
                "Parquet Silver": f"01_silver/{normalizar_nome(info.nome)}/",
                "Parquet Gold": "02_gold/modelo/<tabela relacionada>*.parquet",
                "Relatório Excel": f"02_gold/relatorios/{run_id}/{banco}_relatorio_executivo_analitico.xlsx; 02_gold/relatorios/{run_id}/{banco}_governanca_rastreabilidade.xlsx",
                "Transformação aplicada": _descricao_transformacao(coluna),
                "Valor bruto exportado": "Sim; Bronze sob política de acesso restrito"})

        restantes = max(0, limite_detalhes - len(detalhes_revisao))
        motivos, detalhes = _quarentena(destino, schema_sil_exec, info, cfg_banco, restantes)
        detalhes_revisao.extend(detalhes)
        for m in motivos:
            problemas.append({"Tabela": info.nome, "Tipo de ocorrência": m["motivo"],
                              "Quantidade exata": int(m["ocorrencias"]), "Evidência por registro": "Aba 5. Registros revisados"})
        desempenho.append({"Tabela": info.nome, "Linhas estimadas na origem": info.linhas_estimadas,
            "Linhas extraídas": recebidas, "Tamanho estimado (MB)": info.tamanho_mb,
            "Leitura Bronze (s)": snapshot["segundos_por_tabela"].get(info.nome, 0),
            "Linhas Silver": int(r["linhas_silver"]), "Duplicadas": duplicadas,
            "Separadas para revisão": revisao,
            "IQR": "ignorado por limite de volume" if r.get("iqr_pulado_por_volume") else "executado até o limite configurado"})
    if not detalhes_revisao and total_registros_separados == 0:
        detalhes_revisao = [{"Tabela": "-", "Chave de rastreio": "-", "Ocorrencia": "Nenhum registro separado nesta execucao.",
                             "Destino do registro": "-"}]
    elif len(detalhes_revisao) < total_registros_separados:
        detalhes_revisao.append({"Tabela": "Todas", "Chave de rastreio": "-",
            "Ocorrencia": f"Exibidos {len(detalhes_revisao):,} de {total_registros_separados:,} registros; os totais completos estao na aba 1.",
            "Destino do registro": "Detalhes limitados por limite_detalhes_governanca."})

    hipoteses = []
    regras_declaradas_sql = list(cfg_banco.get("regras") or [])
    for nt_regra, regra_tab in (cfg_banco.get("regras_tabelas") or {}).items():
        for regra in (regra_tab or {}).get("regras") or []:
            if isinstance(regra, dict):
                regras_declaradas_sql.append({**regra, "tabela": regra.get("tabela", nt_regra)})
    for regra in regras_declaradas_sql:
        linha_regra = {"Tabela": regra.get("tabela", ""), "Regra": regra.get("id") or regra.get("tipo", ""),
                       "Configuração": json.dumps(regra, ensure_ascii=False, default=str),
                       "Efeito": ("HIPÓTESE aguardando confirmação — NÃO aplicada."
                                  if eh_pendente(regra) else
                                  "Regra declarada/confirmada na configuração."),
                       "Versão": versao_regras}
        (hipoteses if eh_pendente(regra) else regras).append(linha_regra)
    for info in infos:
        if not (cfg_banco.get("regras_tabelas") or {}).get(info.nome, {}).get("papel"):
            hipoteses.append({"Tabela": info.nome, "Regra": "papel da tabela",
                              "Configuração": info.papel_sugerido,
                              "Efeito": "HIPÓTESE de papel (FATO/DIM) — só vale se declarado "
                                        "em regras_tabelas no bancos.yaml.",
                              "Versão": versao_regras})
    controles = [
        {"Validação": "Origem e destino SQL separados", "Resultado": "APROVADO", "Evidência":
         f"{origem_id['dialeto']} {origem_id['host']}:{origem_id['porta']}/{origem_id['banco']} -> {destino_id['dialeto']} {destino_id['host']}:{destino_id['porta']}/{destino_id['banco']}"},
        {"Validação": "Leitura da origem", "Resultado": "APROVADO", "Evidência": snapshot["origem_snapshot"]},
    ]
    for item in reconciliacao.get("checagens", []):
        controles.append({"Validação": item["regra"], "Resultado": "APROVADO" if item["ok"] else "REPROVADO",
            "Evidência": f"esperado={item['esperado']}; encontrado={item['encontrado']}; diferença={item['diferenca']}"})
    drift_rows = schema_drift or [{"tabela": "-", "tipo": "SEM_DRIFT", "detalhe": "Nenhuma mudança detectada contra o manifesto anterior."}]
    recon_rows = [{"Validação": c["regra"], "Esperado": c["esperado"], "Encontrado": c["encontrado"],
                   "Diferença": c["diferenca"], "Resultado": "APROVADO" if c["ok"] else "REPROVADO"}
                  for c in reconciliacao.get("checagens", [])]
    atual = {"executado_em": gerado, "run_id": run_id, "banco": banco,
             "responsavel": responsavel or "Não informado", "versao_regras": versao_regras,
             "origem": f"{origem_id['dialeto']}://{origem_id['host']}:{origem_id['porta']}/{origem_id['banco']}",
             "destino_analitico": f"{destino_id['dialeto']}://{destino_id['host']}:{destino_id['porta']}/{destino_id['banco']}",
             "tabelas_origem": len(infos), "linhas_origem": snapshot["linhas_total"],
             "linhas_silver": sum(r["linhas_silver"] for r in resumos_silver),
             "linhas_quarentena": sum(r["linhas_quarentena"] + r.get("linhas_duplicadas", 0) for r in resumos_silver),
             "tabelas_gold": len(gold_info["tabelas"]), "orfaos": reconciliacao["total_orfaos"],
             "divergencia_max": reconciliacao["divergencia_max"], "reconciliacao": reconciliacao["status"],
             "alertas_drift": len(schema_drift), "duracao_s": round(duracao_s, 2),
             "cobertura_pct": round(100 * sum(r["linhas_silver"] for r in resumos_silver)
                                    / snapshot["linhas_total"], 1)
             if snapshot["linhas_total"] else 100.0,
             "hipoteses_pendentes": len(hipoteses)}
    historico = _ler_historico((pasta_historico or pasta.parent.parent / "_controle" / "execucoes.csv"), atual)
    resumo = [
        {"Item": "Identificador da execução", "Valor": run_id}, {"Item": "Executada em (UTC)", "Valor": gerado},
        {"Item": "Responsável informado", "Valor": responsavel or "Não informado na configuração"},
        {"Item": "Banco / schema de origem", "Valor": f"{origem_id['dialeto']} · {origem_id['banco']} · {schema_origem}"},
        {"Item": "Destino analítico", "Valor": f"{destino_id['dialeto']} · {destino_id['banco']}"},
        {"Item": "Snapshot", "Valor": snapshot["origem_snapshot"]},
        {"Item": "Tabelas / linhas recebidas", "Valor": f"{len(infos)} / {snapshot['linhas_total']:,}"},
        {"Item": "Silver / Gold", "Valor": f"{schema_silver} / {schema_gold}"},
        {"Item": "Versão das regras", "Valor": versao_regras},
        {"Item": "Reconciliação", "Valor": reconciliacao["status"]},
        {"Item": "Diferença numérica máxima", "Valor": reconciliacao["divergencia_max"]},
        {"Item": "Registros órfãos", "Valor": reconciliacao["total_orfaos"]},
        {"Item": "Alertas de schema drift", "Valor": len(schema_drift)},
        {"Item": "Duração total (segundos)", "Valor": round(duracao_s, 2)},
    ]
    comece_aqui = [
        {"Pergunta": "O que é este relatório?",
         "Resposta simples": "É o recibo da análise: de onde cada número veio, o que foi "
                             "feito com os dados e quais regras foram aplicadas."},
        {"Pergunta": "Quantas linhas tinham problema?",
         "Resposta simples": f"De {snapshot['linhas_total']:,} linhas recebidas, "
                             f"{total_registros_separados:,} foram separadas para revisão "
                             "(duplicadas ou fora das regras declaradas). O detalhe está "
                             "nas abas 4 e 5.".replace(",", ".")},
        {"Pergunta": "O que é hipótese aqui?",
         "Resposta simples": "Algo que o computador percebeu e está propondo (aba 13). "
                             "Nenhuma hipótese foi aplicada: só regra declarada na "
                             "configuração vale."},
        {"Pergunta": "O que eu faço agora?",
         "Resposta simples": "Corrija os registros da aba 5 na origem e rode de novo; "
                             "confirme ou descarte as hipóteses da aba 13 no bancos.yaml."},
    ]
    sheets = [
        ("0. Comece aqui", comece_aqui),
        ("1. Resumo", resumo), ("2. Dados recebidos", escopo), ("3. Regras", regras),
        ("4. Problemas", problemas or [{"Tabela": "-", "Tipo de ocorrência": "Nenhuma ocorrência detectada.",
                                          "Quantidade exata": 0, "Evidência por registro": "-"}]),
        ("5. Registros revisados", detalhes_revisao), ("6. Validações", controles),
        ("7. Reconciliação", recon_rows), ("8. Linhagem", linhagem),
        ("9. Schema drift", drift_rows), ("10. Histórico", historico),
        ("11. Desempenho", desempenho), ("12. Versões regras", arquivos_regras),
        ("13. Hipóteses pendentes", hipoteses or [
            {"Tabela": "-", "Regra": "nenhuma hipótese pendente",
             "Configuração": "-", "Efeito": "Tudo o que foi aplicado estava declarado.",
             "Versão": versao_regras}]),
        ("14. Glossário", [{"Palavra": palavra, "O que significa, sem jargão": significado}
                           for palavra, significado in GLOSSARIO]),
    ]
    doc = {"banco": banco, "run_id": run_id, "gerado_em_utc": gerado, "responsavel": responsavel,
           "origem": origem_id, "destino_analitico": destino_id, "somente_leitura_na_origem": True,
           "versao_regras": versao_regras, "snapshot": snapshot, "resumo_silver": resumos_silver,
           "modelo_gold": gold_info, "reconciliacao": reconciliacao, "schema_drift": schema_drift,
           "abas_excel": {nome: linhas for nome, linhas in sheets}, "duracao_segundos": round(duracao_s, 2)}
    json_path = pasta / f"governanca_{run_id}.json"
    json_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    xlsx_path = pasta / f"{banco}_governanca_rastreabilidade.xlsx"
    wb = xlsxwriter.Workbook(str(xlsx_path), {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True})
    header = wb.add_format({"bold": True, "font_color": "#FFFFFF", "bg_color": "#1F3864", "text_wrap": True, "valign": "vcenter"})
    cell = wb.add_format({"text_wrap": True, "valign": "top"})
    alt = wb.add_format({"text_wrap": True, "valign": "top", "bg_color": "#F2F6FA"})
    for sheet_name, rows in sheets:
        ws = wb.add_worksheet(sheet_name[:31])
        ws.hide_gridlines(2)
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)
        ws.set_footer("&LPlataforma de Dados&CDe onde cada número veio&R Página &P de &N")
        ws.freeze_panes(1, 0)
        columns = list(dict.fromkeys(k for row in rows for k in row)) or ["Sem dados"]
        ws.autofilter(0, 0, max(1, len(rows)), len(columns) - 1)
        ws.set_row(0, 36)
        larguras = []
        for j, name in enumerate(columns):
            ws.write(0, j, name, header)
            largura = min(56, max(18, min(44, len(name) + 8)))
            larguras.append(largura)
            ws.set_column(j, j, largura)
        for i, row in enumerate(rows, start=1):
            fmt = alt if i % 2 == 0 else cell
            linhas_visuais = 1
            for j, name in enumerate(columns):
                value = row.get(name)
                if value is None:
                    ws.write_blank(i, j, None, fmt)
                elif isinstance(value, (int, float)) and not isinstance(value, bool):
                    ws.write_number(i, j, value, fmt)
                else:
                    valor_texto = str(value)[:32_000]
                    ws.write_string(i, j, valor_texto, fmt)
                    linhas_visuais = max(linhas_visuais, math.ceil(max(map(len, valor_texto.splitlines() or [""])) / max(larguras[j] - 2, 1)))
            ws.set_row(i, min(120, max(30, 15 * linhas_visuais)))
    wb.close()
    return {"json": json_path, "xlsx": xlsx_path, "versao_regras": versao_regras}
