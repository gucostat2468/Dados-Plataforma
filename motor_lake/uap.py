"""Camada aditiva Universal Analytics Platform (itens 1 a 10).

Não altera o núcleo existente: IDs, orquestrador de demandas, regras com
homologação, banco interno de histórico, confiabilidade formal,
observabilidade, casos de referência, exportações do modelo, interface
de produto offline e motores opcionais (DuckDB/Polars/Pandera).
"""
from __future__ import annotations

import contextlib
import hashlib
import html
import json
import re
import sqlite3
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------- IDs (1)
_PREFIXOS = {
    "projeto": "PRJ", "analise": "ANA", "execucao": "RUN",
    "extracao": "EXT", "processo": "PRO", "validacao": "VAL",
    "erro": "ERR", "transformacao": "TRF", "regra": "RUL",
    "insight": "INS", "relatorio": "REP", "tabela": "TAB",
    "arquivo": "FIL", "modelo": "MOD", "demanda": "DEM",
    "entregavel": "DEL", "aprovacao": "APR",
}


def _slug(texto: str) -> str:
    normal = unicodedata.normalize("NFKD", str(texto or ""))
    limpo = re.sub(r"[^A-Za-z0-9]+", "-",
                   normal.encode("ascii", "ignore").decode()).strip("-")
    return limpo.upper()[:24] or "SEM-NOME"


def gerar_id(tipo: str, nome: str = "") -> str:
    """ID único legível: PREFIXO-NOME-8hex. Tipo desconhecido reprova."""
    if tipo not in _PREFIXOS:
        raise ValueError(f"tipo de ID desconhecido: {tipo!r} "
                         f"(válidos: {', '.join(sorted(_PREFIXOS))})")
    return f"{_PREFIXOS[tipo]}-{_slug(nome)}-{uuid.uuid4().hex[:8].upper()}"


def novo_contexto(projeto: str, analise: str = "") -> dict:
    """Amarra projeto→análise→execução com IDs próprios (item 1)."""
    return {
        "project_id": gerar_id("projeto", projeto),
        "analysis_id": gerar_id("analise", analise or projeto),
        "run_id": gerar_id("execucao", projeto),
        "projeto": projeto, "analise": analise or projeto,
        "criado_em": datetime.now(timezone.utc).isoformat(),
    }


# ------------------------------------------------- Banco interno (4) + regras (3)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS projetos(
  project_id TEXT PRIMARY KEY, nome TEXT, criado_em TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS analises(
  analysis_id TEXT PRIMARY KEY, project_id TEXT, titulo TEXT,
  demanda TEXT, plano_json TEXT, criado_em TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS execucoes(
  run_id TEXT PRIMARY KEY, analysis_id TEXT, project_id TEXT,
  iniciado_em TEXT, terminado_em TEXT, confiabilidade TEXT,
  detalhes_json TEXT);
CREATE TABLE IF NOT EXISTS regras(
  rule_id TEXT, versao INTEGER, nome TEXT, descricao TEXT, criterio TEXT,
  dono TEXT, escopo TEXT, status TEXT, criado_em TEXT,
  PRIMARY KEY(rule_id, versao));
CREATE TABLE IF NOT EXISTS regra_uso(
  rule_id TEXT, versao INTEGER, analysis_id TEXT, run_id TEXT);
CREATE TABLE IF NOT EXISTS eventos(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, etapa TEXT,
  iniciado_em TEXT, duracao_ms REAL, linhas INTEGER, status TEXT,
  erro TEXT, detalhes_json TEXT);
CREATE TABLE IF NOT EXISTS entregaveis(
  deliverable_id TEXT PRIMARY KEY, run_id TEXT, tipo TEXT, caminho TEXT,
  hash_sha256 TEXT, criado_em TEXT);
CREATE TABLE IF NOT EXISTS aprovacoes(
  approval_id TEXT PRIMARY KEY, alvo TEXT, decisao TEXT, responsavel TEXT,
  motivo TEXT, criado_em TEXT);
"""


def abrir_banco(caminho) -> sqlite3.Connection:
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho)
    con.row_factory = sqlite3.Row
    con.executescript(_SCHEMA)
    return con


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat()


def registrar_contexto(con, ctx: dict, demanda: str = "",
                       plano: dict | None = None) -> dict:
    con.execute("INSERT OR IGNORE INTO projetos VALUES (?,?,?,?)",
                (ctx["project_id"], ctx["projeto"], _agora(), "ativo"))
    con.execute("INSERT OR IGNORE INTO analises VALUES (?,?,?,?,?,?,?)",
                (ctx["analysis_id"], ctx["project_id"], ctx["analise"],
                 demanda, json.dumps(plano or {}, ensure_ascii=False),
                 _agora(), "planejada"))
    con.execute("INSERT OR IGNORE INTO execucoes VALUES (?,?,?,?,?,?,?)",
                (ctx["run_id"], ctx["analysis_id"], ctx["project_id"],
                 _agora(), None, "PENDING_APPROVAL", "{}"))
    con.commit()
    return ctx


def registrar_regra(con, *, nome, descricao, criterio, dono,
                    escopo="projeto", rule_id=None) -> dict:
    """Regra nasce pendente; nova versão nunca apaga a anterior (item 3)."""
    rule_id = rule_id or gerar_id("regra", nome)
    atual = con.execute("SELECT MAX(versao) v FROM regras WHERE rule_id=?",
                        (rule_id,)).fetchone()["v"]
    versao = (atual or 0) + 1
    con.execute("INSERT INTO regras VALUES (?,?,?,?,?,?,?,?,?)",
                (rule_id, versao, nome, descricao, criterio, dono, escopo,
                 "pendente_homologacao", _agora()))
    con.commit()
    return {"rule_id": rule_id, "versao": versao,
            "status": "pendente_homologacao"}


def homologar_regra(con, rule_id, versao, responsavel, motivo="") -> dict:
    linha = con.execute(
        "SELECT * FROM regras WHERE rule_id=? AND versao=?",
        (rule_id, versao)).fetchone()
    if linha is None:
        raise ValueError(f"regra não encontrada: {rule_id} v{versao}")
    con.execute("UPDATE regras SET status='homologada' "
                "WHERE rule_id=? AND versao=?", (rule_id, versao))
    approval_id = gerar_id("aprovacao", rule_id)
    con.execute("INSERT INTO aprovacoes VALUES (?,?,?,?,?,?)",
                (approval_id, f"{rule_id} v{versao}", "homologada",
                 responsavel, motivo, _agora()))
    con.commit()
    return {"rule_id": rule_id, "versao": versao, "status": "homologada",
            "approval_id": approval_id}


def detectar_conflitos_regras(con) -> list[dict]:
    """Mesmo nome+escopo com critérios diferentes = conflito nomeado."""
    linhas = con.execute(
        "SELECT nome, escopo, COUNT(DISTINCT criterio) n, "
        "GROUP_CONCAT(rule_id) ids FROM regras "
        "WHERE status='homologada' GROUP BY nome, escopo HAVING n>1").fetchall()
    return [{"nome": l["nome"], "escopo": l["escopo"],
             "criterios_distintos": l["n"],
             "rule_ids": l["ids"].split(",")} for l in linhas]


def impacto_regra(con, rule_id) -> dict:
    usos = con.execute(
        "SELECT DISTINCT analysis_id, run_id FROM regra_uso WHERE rule_id=?",
        (rule_id,)).fetchall()
    return {"rule_id": rule_id,
            "analises_afetadas": sorted({u["analysis_id"] for u in usos}),
            "execucoes_afetadas": sorted({u["run_id"] for u in usos})}


def registrar_uso_regra(con, rule_id, versao, ctx) -> None:
    con.execute("INSERT INTO regra_uso VALUES (?,?,?,?)",
                (rule_id, versao, ctx["analysis_id"], ctx["run_id"]))
    con.commit()


def registrar_entregavel(con, ctx, tipo, caminho) -> dict:
    caminho = Path(caminho)
    digest = (hashlib.sha256(caminho.read_bytes()).hexdigest()
              if caminho.is_file() else None)
    deliverable_id = gerar_id("entregavel", tipo)
    con.execute("INSERT INTO entregaveis VALUES (?,?,?,?,?,?)",
                (deliverable_id, ctx["run_id"], tipo, str(caminho),
                 digest, _agora()))
    con.commit()
    return {"deliverable_id": deliverable_id, "hash_sha256": digest,
            "caminho": str(caminho)}


def consultar_historico(con, limite=50) -> dict:
    def linhas(sql):
        return [dict(l) for l in con.execute(sql, (limite,)).fetchall()]
    return {
        "projetos": linhas("SELECT * FROM projetos ORDER BY criado_em DESC LIMIT ?"),
        "analises": linhas("SELECT * FROM analises ORDER BY criado_em DESC LIMIT ?"),
        "execucoes": linhas("SELECT * FROM execucoes ORDER BY iniciado_em DESC LIMIT ?"),
        "regras": linhas("SELECT * FROM regras ORDER BY criado_em DESC LIMIT ?"),
        "entregaveis": linhas("SELECT * FROM entregaveis ORDER BY criado_em DESC LIMIT ?"),
        "aprovacoes": linhas("SELECT * FROM aprovacoes ORDER BY criado_em DESC LIMIT ?"),
    }


# ------------------------------------------- Orquestrador de demandas (2)
_REGRAS_DEMANDA = [
    ("preditiva", ("prever", "predi", "forecast", "churn futuro"),
     ["descoberta", "qualidade", "ml", "validacao", "relatorio"]),
    ("nps", ("nps", "csat", "satisfacao", "comentario"),
     ["descoberta", "regras", "qualidade", "analytics", "relatorio"]),
    ("power_bi", ("power bi", "dashboard", "dax", "modelo"),
     ["descoberta", "qualidade", "modelagem", "dax", "guia_power_bi"]),
    ("consolidacao", ("consolidar", "juntar planilha", "unir"),
     ["descoberta", "processamento", "qualidade", "exportacao"]),
    ("qualidade", ("inconsistencia", "duplicad", "padronizar cadastro"),
     ["descoberta", "qualidade", "quarentena", "governanca"]),
    ("consulta", ("faturamento", "quanto", "total de"),
     ["descoberta", "analytics", "validacao"]),
]


def interpretar_demanda(texto: str) -> dict:
    """Classifica sem inventar: inferência vem marcada como inferência."""
    bruto = str(texto or "").strip()
    if not bruto:
        raise ValueError("demanda vazia: descreva o objetivo em texto")
    normal = unicodedata.normalize("NFKD", bruto.lower())
    normal = normal.encode("ascii", "ignore").decode()
    natureza, motores = "analise", ["descoberta", "qualidade",
                                   "analytics", "relatorio"]
    for nome, termos, lista in _REGRAS_DEMANDA:
        if any(t in normal for t in termos):
            natureza, motores = nome, lista
            break
    pendencias = []
    if not re.search(r"\b(20\d\d|janeiro|fevereiro|marco|abril|maio|junho|"
                     r"julho|agosto|setembro|outubro|novembro|dezembro|"
                     r"ultim|trimestre|semestre|ano)\b", normal):
        pendencias.append("período não informado: confirmar antes de calcular")
    if not any(t in normal for t in ("planilha", "arquivo", "banco", "sql",
                                     "api", "fonte", "base", "tabela")):
        pendencias.append("fonte não informada: confirmar onde estão os dados")
    complexidade = ("alta" if natureza in ("preditiva", "power_bi")
                    else "media" if len(motores) > 3 else "baixa")
    risco = ("alto" if pendencias and natureza == "preditiva"
             else "medio" if pendencias else "baixo")
    return {
        "demanda_id": gerar_id("demanda", natureza),
        "texto_original": bruto, "natureza": natureza,
        "complexidade": complexidade, "risco": risco,
        "motores": motores,
        "plano": [{"etapa": i + 1, "motor": m} for i, m in enumerate(motores)],
        "pendencias": pendencias,
        "inferencias_marcadas": ["natureza e motores inferidos do texto; "
                                 "objetivo, período e fonte só valem se "
                                 "confirmados"],
        "precisa_aprovacao": bool(pendencias) or risco == "alto",
    }


def replanejar(plano: dict, problema: str) -> dict:
    """Fonte/regra faltando nunca é ignorada: plano volta pendente."""
    novo = dict(plano)
    novo["pendencias"] = list(plano.get("pendencias") or []) + [problema]
    novo["precisa_aprovacao"] = True
    novo["risco"] = "alto"
    novo["replanejado"] = True
    return novo


# ------------------------------------------------ Confiabilidade (5)
def avaliar_confiabilidade(controles: list[dict]) -> dict:
    """Status formal por evidência, sem percentual genérico."""
    criticos = [c for c in controles
                if c.get("critico") and not c.get("aprovado")]
    limitacoes = [c for c in controles
                  if c.get("limitacao") and c.get("aprovado")]
    pendentes = [c for c in controles if c.get("pendente")]
    if any(c.get("falha_execucao") for c in controles):
        status = "FAILED"
    elif criticos:
        status = "BLOCKED"
    elif pendentes:
        status = "PENDING_APPROVAL"
    elif limitacoes:
        status = "VALIDATED_WITH_LIMITATIONS"
    else:
        status = "VALIDATED"
    return {"status": status,
            "controles": controles,
            "bloqueios": [c.get("nome") for c in criticos],
            "limitacoes": [c.get("nome") for c in limitacoes],
            "pendentes": [c.get("nome") for c in pendentes],
            "liberado": status in ("VALIDATED",
                                   "VALIDATED_WITH_LIMITATIONS")}


def fechar_execucao(con, ctx, confiabilidade: dict) -> None:
    con.execute("UPDATE execucoes SET terminado_em=?, confiabilidade=?, "
                "detalhes_json=? WHERE run_id=?",
                (_agora(), confiabilidade["status"],
                 json.dumps(confiabilidade, ensure_ascii=False),
                 ctx["run_id"]))
    con.commit()


# ------------------------------------------------ Observabilidade (6)
@contextlib.contextmanager
def etapa_observada(con, ctx, etapa: str, linhas: int | None = None):
    inicio = time.perf_counter()
    registro = {"etapa": etapa, "linhas": linhas}
    try:
        yield registro
    except Exception as erro:
        _gravar_evento(con, ctx, etapa, inicio, registro.get("linhas"),
                       "erro", str(erro))
        raise
    _gravar_evento(con, ctx, etapa, inicio, registro.get("linhas"),
                   "ok", None)


def _gravar_evento(con, ctx, etapa, inicio, linhas, status, erro):
    if con is None:
        return
    con.execute("INSERT INTO eventos(run_id,etapa,iniciado_em,duracao_ms,"
                "linhas,status,erro,detalhes_json) VALUES (?,?,?,?,?,?,?,?)",
                (ctx["run_id"], etapa, _agora(),
                 round((time.perf_counter() - inicio) * 1000, 2),
                 linhas, status, erro, "{}"))
    con.commit()


def resumo_observabilidade(con, run_id=None) -> dict:
    sql = ("SELECT etapa, COUNT(*) n, SUM(duracao_ms) ms, "
           "SUM(CASE WHEN status='erro' THEN 1 ELSE 0 END) erros, "
           "SUM(COALESCE(linhas,0)) linhas FROM eventos ")
    params = ()
    if run_id:
        sql += "WHERE run_id=? "
        params = (run_id,)
    linhas = [dict(l) for l in con.execute(sql + "GROUP BY etapa", params)]
    return {"etapas": linhas,
            "duracao_total_ms": round(sum(l["ms"] or 0 for l in linhas), 2),
            "erros": sum(l["erros"] for l in linhas)}


# ------------------------------------------------ Casos de referência (7)
def _nps(notas):
    promotores = sum(1 for n in notas if n >= 9)
    detratores = sum(1 for n in notas if n <= 6)
    return round((promotores - detratores) / len(notas) * 100, 2)


CASOS_REFERENCIA = [
    {"nome": "nps_conhecido", "esperado": 30.0,
     "calcular": lambda: _nps([10, 9, 9, 8, 7, 6, 5, 10, 9, 8])},
    {"nome": "faturamento_conhecido", "esperado": 1500.50,
     "calcular": lambda: round(1000.25 + 500.25, 2)},
    {"nome": "conversao_conhecida", "esperado": 2.5,
     "calcular": lambda: round(25 / 1000 * 100, 2)},
    {"nome": "deduplicacao_conhecida", "esperado": 3,
     "calcular": lambda: len({1, 2, 2, 3, 3, 3})},
    {"nome": "join_conhecido", "esperado": 2,
     "calcular": lambda: len({1, 2, 3} & {2, 3, 4})},
]


def executar_casos_referencia() -> dict:
    resultados = []
    for caso in CASOS_REFERENCIA:
        obtido = caso["calcular"]()
        resultados.append({"nome": caso["nome"], "esperado": caso["esperado"],
                           "obtido": obtido,
                           "aprovado": obtido == caso["esperado"]})
    return {"casos": resultados,
            "aprovados": sum(r["aprovado"] for r in resultados),
            "total": len(resultados),
            "todos_aprovados": all(r["aprovado"] for r in resultados)}


# ------------------------------------------- Exportações do modelo (8)
def gerar_tmdl(modelo: dict) -> str:
    """TMDL simples a partir do modelo declarado/publicado."""
    linhas = [f"model {modelo.get('nome', 'Modelo')}"]
    for tabela in modelo.get("tabelas") or []:
        linhas.append(f"\ntable {tabela['nome']}")
        for coluna in tabela.get("colunas") or []:
            linhas.append(f"\tcolumn {coluna['nome']}")
            linhas.append(f"\t\tdataType: {coluna.get('tipo', 'string')}")
        for medida in tabela.get("medidas") or []:
            linhas.append(f"\tmeasure '{medida['nome']}' = {medida['dax']}")
    for rel in modelo.get("relacionamentos") or []:
        linhas.append(f"\nrelationship {rel['de_tabela']}_{rel['para_tabela']}")
        linhas.append(f"\tfromColumn: {rel['de_tabela']}.{rel['de_coluna']}")
        linhas.append(f"\ttoColumn: {rel['para_tabela']}.{rel['para_coluna']}")
    return "\n".join(linhas) + "\n"


def gerar_svg_modelo(modelo: dict) -> str:
    tabelas = modelo.get("tabelas") or []
    largura = max(320, len(tabelas) * 240)
    partes = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{largura}" '
              f'height="260" role="img">',
              '<rect width="100%" height="100%" fill="#ffffff"/>']
    for i, tabela in enumerate(tabelas):
        x = 20 + i * 240
        partes.append(f'<rect x="{x}" y="40" width="200" height="180" '
                      'rx="10" fill="#eef4ff" stroke="#2563eb"/>')
        partes.append(f'<text x="{x + 12}" y="68" font-family="sans-serif" '
                      f'font-size="15" font-weight="bold">'
                      f'{html.escape(str(tabela["nome"]))}</text>')
        for j, coluna in enumerate((tabela.get("colunas") or [])[:7]):
            partes.append(f'<text x="{x + 12}" y="{94 + j * 18}" '
                          f'font-family="sans-serif" font-size="12">'
                          f'{html.escape(str(coluna["nome"]))}</text>')
    partes.append("</svg>")
    return "".join(partes)


def gerar_png_modelo(modelo: dict, destino) -> dict:
    """PNG via Pillow quando disponível; ausência declarada, nunca fingida."""
    try:
        import importlib
        Image = importlib.import_module("PIL.Image")
        ImageDraw = importlib.import_module("PIL.ImageDraw")
    except ImportError:
        return {"gerado": False,
                "motivo": "Pillow não instalado: instale pillow para PNG"}
    tabelas = modelo.get("tabelas") or []
    largura = max(360, len(tabelas) * 240)
    imagem = Image.new("RGB", (largura, 260), "white")
    desenho = ImageDraw.Draw(imagem)
    for i, tabela in enumerate(tabelas):
        x = 20 + i * 240
        desenho.rounded_rectangle([x, 40, x + 200, 220], radius=10,
                                  fill="#eef4ff", outline="#2563eb", width=2)
        desenho.text((x + 12, 54), str(tabela["nome"]), fill="#111827")
        for j, coluna in enumerate((tabela.get("colunas") or [])[:7]):
            desenho.text((x + 12, 82 + j * 18), str(coluna["nome"]),
                         fill="#374151")
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    imagem.save(destino)
    return {"gerado": True, "caminho": str(destino)}


def exportar_modelo(modelo: dict, pasta) -> dict:
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "modelo.tmdl").write_text(gerar_tmdl(modelo), encoding="utf-8")
    (pasta / "modelo.svg").write_text(gerar_svg_modelo(modelo),
                                      encoding="utf-8")
    png = gerar_png_modelo(modelo, pasta / "modelo.png")
    return {"tmdl": str(pasta / "modelo.tmdl"),
            "svg": str(pasta / "modelo.svg"), "png": png}


# -------------------------------------- Motores opcionais (10)
def disponibilidade_motores() -> dict:
    import importlib.util
    return {nome: bool(importlib.util.find_spec(nome))
            for nome in ("duckdb", "polars", "pandera")}


def consultar_parquet_duckdb(caminho, sql: str) -> list[dict]:
    """DuckDB só onde volume justificar; ausência nomeada."""
    try:
        import duckdb
    except ImportError as erro:
        raise RuntimeError("DuckDB não instalado: pip install duckdb") from erro
    con = duckdb.connect()
    relacao = con.execute(sql, [str(caminho)])
    colunas = [d[0] for d in relacao.description]
    return [dict(zip(colunas, linha)) for linha in relacao.fetchall()]


def ler_com_polars(caminho):
    try:
        import polars
    except ImportError as erro:
        raise RuntimeError("Polars não instalado: pip install polars") from erro
    caminho = str(caminho)
    if caminho.endswith(".parquet"):
        return polars.read_parquet(caminho)
    if caminho.endswith(".csv"):
        return polars.read_csv(caminho)
    raise ValueError("Polars nesta camada lê .parquet e .csv declarados")


def validar_contrato_pandera(df, colunas_obrigatorias: list[str]) -> dict:
    """Contrato mínimo: coluna obrigatória presente e sem nulo."""
    try:
        import pandera.pandas as pa
    except ImportError as erro:
        raise RuntimeError("Pandera não instalado: pip install pandera") from erro
    schema = pa.DataFrameSchema(
        {c: pa.Column(nullable=False) for c in colunas_obrigatorias},
        strict=False)
    try:
        schema.validate(df, lazy=True)
    except Exception as erro:  # contrato reprovado nomeado
        return {"aprovado": False, "erro": str(erro)[:500]}
    return {"aprovado": True, "colunas": colunas_obrigatorias}


# -------------------------------------- Interface de produto (9)
def _barra_html(rotulo, valor, maximo, cor):
    pct = 0 if not maximo else round(valor / maximo * 100, 1)
    return (f'<div class="linha"><span>{html.escape(str(rotulo))}</span>'
            f'<div class="trilho"><div class="barra" '
            f'style="width:{pct}%;background:{cor}"></div></div>'
            f'<strong>{valor} ({pct}%)</strong></div>')


def gerar_interface(dados: dict, destino) -> Path:
    """Painel de gestão offline: projetos, sprints, etapas, aprovações,
    entregas, confiabilidade e histórico. Legenda dentro do cartão,
    acima do gráfico, com selo da biblioteca em cada visual."""
    projetos = dados.get("projetos") or []
    execucoes = dados.get("execucoes") or []
    regras = dados.get("regras") or []
    entregaveis = dados.get("entregaveis") or []
    aprovacoes = dados.get("aprovacoes") or []
    por_status: dict[str, int] = {}
    for e in execucoes:
        por_status[e.get("confiabilidade") or "PENDING_APPROVAL"] = \
            por_status.get(e.get("confiabilidade") or "PENDING_APPROVAL", 0) + 1
    maximo = max(por_status.values(), default=0)
    cores = {"VALIDATED": "#15803d",
             "VALIDATED_WITH_LIMITATIONS": "#ca8a04",
             "PENDING_APPROVAL": "#2563eb", "BLOCKED": "#dc2626",
             "FAILED": "#7f1d1d"}
    barras = "".join(_barra_html(k, v, maximo, cores.get(k, "#6b7280"))
                     for k, v in sorted(por_status.items())) or \
        "<p>Sem execuções registradas ainda.</p>"

    def tabela(linhas, colunas):
        if not linhas:
            return "<p>Sem registros ainda.</p>"
        cab = "".join(f"<th>{html.escape(c)}</th>" for c in colunas)
        corpo = "".join(
            "<tr>" + "".join(
                f"<td>{html.escape(str(l.get(c) or '—'))}</td>"
                for c in colunas) + "</tr>" for l in linhas)
        return f"<table><thead><tr>{cab}</tr></thead><tbody>{corpo}</tbody></table>"

    pendentes = [r for r in regras
                 if r.get("status") == "pendente_homologacao"]
    pagina = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gestão dos projetos de dados</title><style>
body{{font-family:system-ui,sans-serif;margin:0;background:#f3f4f6;color:#111827}}
header{{background:#111827;color:#fff;padding:24px}}main{{max-width:1180px;margin:auto;padding:20px}}
.card{{background:#fff;border-radius:16px;padding:20px;margin:16px 0;box-shadow:0 2px 10px #0001}}
.legenda{{background:#eff6ff;border:1px solid #2563eb;border-radius:10px;padding:12px;margin:12px 0}}
.selo{{display:inline-block;background:#111827;color:#fff;border-radius:999px;padding:3px 10px;font-size:12px}}
.linha{{display:grid;grid-template-columns:220px 1fr 110px;gap:12px;align-items:center;margin:10px 0}}
.trilho{{background:#e5e7eb;height:22px;border-radius:999px;overflow:hidden}}.barra{{height:100%}}
table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{text-align:left;padding:8px;border-bottom:1px solid #e5e7eb}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}}
.kpi{{background:#fff;border-radius:14px;padding:16px}}.kpi strong{{font-size:30px;display:block}}
@media(max-width:640px){{.linha{{grid-template-columns:1fr}}table{{font-size:12px}}}}
</style></head><body><header><h1>Gestão dos projetos de dados</h1>
<p>Projetos, sprints/frentes, etapas, aprovações, entregas, confiabilidade e histórico em um só lugar, sem mexer em código.</p></header>
<main>
<section class="kpis">
<div class="kpi"><strong>{len(projetos)}</strong>projetos</div>
<div class="kpi"><strong>{len(execucoes)}</strong>execuções</div>
<div class="kpi"><strong>{len(pendentes)}</strong>regras aguardando homologação</div>
<div class="kpi"><strong>{len(entregaveis)}</strong>entregas registradas</div>
</section>
<section class="card"><span class="selo">Biblioteca: HTML/CSS (barras)</span>
<h2>Como está a confiabilidade das execuções registradas?</h2>
<div class="legenda"><strong>Legenda — o que cada cor e forma significa:</strong>
verde = validado; amarelo = validado com limitações declaradas; azul = aguardando aprovação;
vermelho = bloqueado; vermelho escuro = falhou. Comprimento da barra = quantidade de execuções
naquele estado; número e percentual ao lado são o valor exato sobre o total registrado.</div>
{barras}
<p>Leitura: estado formal por evidência de cada execução, sem percentual genérico de confiança.</p></section>
<section class="card"><h2>Projetos e frentes em andamento</h2>
{tabela(projetos, ["project_id", "nome", "status", "criado_em"])}</section>
<section class="card"><h2>Execuções, etapas e confiabilidade</h2>
{tabela(execucoes, ["run_id", "project_id", "confiabilidade", "iniciado_em", "terminado_em"])}</section>
<section class="card"><h2>Regras e aprovações pendentes</h2>
{tabela(regras, ["rule_id", "versao", "nome", "dono", "status"])}
<h3>Aprovações registradas</h3>
{tabela(aprovacoes, ["approval_id", "alvo", "decisao", "responsavel"])}</section>
<section class="card"><h2>Entregas registradas</h2>
{tabela(entregaveis, ["deliverable_id", "tipo", "caminho", "criado_em"])}</section>
</main></body></html>"""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(pagina, encoding="utf-8")
    return destino
