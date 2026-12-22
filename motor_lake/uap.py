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
# Padrão adaptado de interfaces modernas de gestão (estado e próxima ação
# primeiro, poucos KPIs com contexto, cor só para estado, lista densa e
# tabela que vira cartão empilhado no celular). Implementação própria em
# HTML/CSS/JS sem dependência: abre offline com dois cliques, sem copiar
# código fechado nem marca de terceiros.
_ESTADOS = {
    "VALIDATED": ("Validado", "#15803d", "#dcfce7"),
    "VALIDATED_WITH_LIMITATIONS": ("Validado com limitações", "#a16207",
                                   "#fef9c3"),
    "PENDING_APPROVAL": ("Aguardando aprovação", "#1d4ed8", "#dbeafe"),
    "BLOCKED": ("Bloqueado", "#b91c1c", "#fee2e2"),
    "FAILED": ("Falhou", "#7f1d1d", "#fecaca"),
    "ativo": ("Ativo", "#15803d", "#dcfce7"),
    "planejada": ("Planejada", "#1d4ed8", "#dbeafe"),
    "pendente_homologacao": ("Aguardando homologação", "#a16207",
                             "#fef9c3"),
    "homologada": ("Homologada", "#15803d", "#dcfce7"),
    "homologado": ("Homologado", "#15803d", "#dcfce7"),
}
_ROTULOS = {
    "project_id": "Código do projeto", "run_id": "Código da execução",
    "rule_id": "Código da regra", "approval_id": "Código da aprovação",
    "deliverable_id": "Código da entrega", "nome": "Nome",
    "status": "Situação", "criado_em": "Criado em",
    "confiabilidade": "Confiabilidade", "iniciado_em": "Início",
    "terminado_em": "Término", "versao": "Versão", "dono": "Responsável",
    "alvo": "O que foi aprovado", "decisao": "Decisão",
    "responsavel": "Responsável", "tipo": "Tipo", "caminho": "Arquivo",
}
_CAMPOS_DATA = {"criado_em", "iniciado_em", "terminado_em"}
_CAMPOS_ESTADO = {"status", "confiabilidade", "decisao"}


def _formatar_data(valor) -> str:
    """ISO do banco -> data legível em pt-BR no fuso de São Paulo."""
    if not valor:
        return "não registrado"
    texto = str(valor).strip()
    try:
        momento = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    except ValueError:
        return texto
    if momento.tzinfo is not None:
        try:
            from zoneinfo import ZoneInfo
            momento = momento.astimezone(ZoneInfo("America/Sao_Paulo"))
        except Exception:  # sem tzdata: UTC-3 fixo, declarado no rodapé
            from datetime import timedelta
            momento = momento.astimezone(timezone(timedelta(hours=-3)))
        return momento.strftime("%d/%m/%Y às %H:%M")
    if "T" in texto or " " in texto:
        return momento.strftime("%d/%m/%Y às %H:%M")
    return momento.strftime("%d/%m/%Y")


def _pilula_estado(valor) -> str:
    rotulo, cor, fundo = _ESTADOS.get(
        str(valor), (str(valor or "não registrado"), "#374151", "#e5e7eb"))
    return (f'<span class="pilula" style="color:{cor};background:{fundo}">'
            f'<span class="ponto" style="background:{cor}"></span>'
            f'{html.escape(rotulo)}</span>')


def _celula(campo, valor) -> str:
    if campo in _CAMPOS_ESTADO and valor:
        return _pilula_estado(valor)
    if campo in _CAMPOS_DATA:
        return html.escape(_formatar_data(valor))
    if valor is None or valor == "":
        return "não registrado"
    if campo.endswith("_id") or campo == "caminho":
        return f'<code>{html.escape(str(valor))}</code>'
    return html.escape(str(valor))


def gerar_interface(dados: dict, destino) -> Path:
    """Painel de gestão offline: estado e próxima ação primeiro, projetos,
    frentes, execuções, aprovações, entregas e confiabilidade. Legenda
    dentro do cartão, acima do gráfico, selo da biblioteca em cada visual
    e tabela que vira cartão empilhado no celular, sem corte lateral."""
    projetos = dados.get("projetos") or []
    execucoes = dados.get("execucoes") or []
    regras = dados.get("regras") or []
    entregaveis = dados.get("entregaveis") or []
    aprovacoes = dados.get("aprovacoes") or []
    pendentes = [r for r in regras
                 if r.get("status") == "pendente_homologacao"]
    por_status: dict[str, int] = {}
    for e in execucoes:
        chave = e.get("confiabilidade") or "PENDING_APPROVAL"
        por_status[chave] = por_status.get(chave, 0) + 1
    total_exec = len(execucoes)
    bloqueadas = por_status.get("BLOCKED", 0) + por_status.get("FAILED", 0)
    aguardando = por_status.get("PENDING_APPROVAL", 0)

    # Estado geral e próxima ação: o que a pessoa precisa decidir primeiro.
    if bloqueadas:
        estado_geral, cor_geral = "Precisa de atenção", "#b91c1c"
        proxima = (f"{bloqueadas} execução(ões) bloqueada(s) ou com falha. "
                   "Abra a lista de execuções, veja qual travou e corrija a "
                   "causa antes de liberar qualquer entrega dela.")
    elif pendentes:
        estado_geral, cor_geral = "Aguardando homologação", "#a16207"
        proxima = (f"{len(pendentes)} regra(s) aguardando homologação. "
                   "Confira dono e critério de cada uma e homologue só o "
                   "que estiver certo: regra sem homologação não vale como "
                   "regra oficial do projeto.")
    elif aguardando:
        estado_geral, cor_geral = "Aguardando aprovação", "#1d4ed8"
        proxima = (f"{aguardando} execução(ões) aguardando aprovação. "
                   "Revise as evidências e aprove ou bloqueie cada uma "
                   "para o histórico fechar sem pendência escondida.")
    elif total_exec:
        estado_geral, cor_geral = "Tudo validado", "#15803d"
        proxima = ("Nenhuma pendência registrada. A próxima ação é seguir "
                   "com a demanda seguinte ou revisar as entregas já "
                   "registradas no histórico.")
    else:
        estado_geral, cor_geral = "Sem execuções ainda", "#374151"
        proxima = ("Ainda não há execução registrada. Rode a primeira "
                   "demanda para este painel passar a mostrar projetos, "
                   "confiabilidade e entregas de verdade.")

    def pct_pt(valor, total):
        return f"{(valor / total * 100 if total else 0):.1f}".replace(".", ",")

    barras = ""
    for chave, valor in sorted(por_status.items(),
                               key=lambda kv: (-kv[1], kv[0])):
        rotulo, cor, _ = _ESTADOS.get(chave, (chave, "#6b7280", "#e5e7eb"))
        largura = valor / total_exec * 100 if total_exec else 0
        barras += (
            f'<div class="linha"><span class="linha-rotulo">'
            f'{html.escape(rotulo)}</span><div class="trilho" role="img" '
            f'aria-label="{html.escape(rotulo)}: {valor} de {total_exec} '
            f'execuções, {pct_pt(valor, total_exec)} por cento">'
            f'<div class="barra" style="width:{largura:.1f}%;'
            f'background:{cor}"></div></div>'
            f'<strong>{valor} de {total_exec} ({pct_pt(valor, total_exec)}%)'
            f'</strong></div>')
    if not barras:
        barras = ('<div class="vazio"><strong>Nenhuma execução registrada '
                  'ainda.</strong><p>Quando a primeira demanda rodar, este '
                  'gráfico mostra quantas execuções estão validadas, com '
                  'limitações, aguardando aprovação, bloqueadas ou com '
                  'falha.</p></div>')

    def tabela(linhas, colunas, vazio_titulo, vazio_texto):
        if not linhas:
            return (f'<div class="vazio"><strong>{html.escape(vazio_titulo)}'
                    f'</strong><p>{html.escape(vazio_texto)}</p></div>')
        cab = "".join(f"<th>{html.escape(_ROTULOS.get(c, c))}</th>"
                      for c in colunas)
        corpo = ""
        for linha in linhas:
            celulas = "".join(
                f'<td data-rotulo="{html.escape(_ROTULOS.get(c, c))}">'
                f'{_celula(c, linha.get(c))}</td>' for c in colunas)
            corpo += f'<tr class="registro">{celulas}</tr>'
        return (f'<div class="tabela-caixa"><table><thead><tr>{cab}</tr>'
                f'</thead><tbody>{corpo}</tbody></table></div>')

    def kpi(valor, rotulo, contexto):
        return (f'<div class="kpi"><strong>{valor}</strong>'
                f'<span class="kpi-rotulo">{html.escape(rotulo)}</span>'
                f'<span class="kpi-contexto">{html.escape(contexto)}</span>'
                f'</div>')

    kpis = "".join([
        kpi(len(projetos), "projetos",
            "em acompanhamento neste histórico"),
        kpi(total_exec, "execuções",
            "registradas, com estado de confiabilidade"),
        kpi(len(pendentes), "regras aguardando homologação",
            "precisam de decisão" if pendentes else "nenhuma pendente"),
        kpi(len(entregaveis), "entregas registradas",
            "arquivos gerados e guardados no histórico"),
    ])

    pagina = _MODELO_GESTAO
    for marcador, conteudo in {
            "@@ESTADO_GERAL@@": html.escape(estado_geral),
            "@@COR_GERAL@@": cor_geral,
            "@@PROXIMA_ACAO@@": html.escape(proxima),
            "@@KPIS@@": kpis, "@@BARRAS@@": barras,
            "@@TOTAL_EXEC@@": str(total_exec),
            "@@PROJETOS@@": tabela(
                projetos, ["nome", "status", "criado_em", "project_id"],
                "Nenhum projeto registrado ainda.",
                "Quando uma demanda for registrada, o projeto aparece aqui "
                "com situação, data de criação e código de identificação."),
            "@@EXECUCOES@@": tabela(
                execucoes,
                ["confiabilidade", "iniciado_em", "terminado_em",
                 "project_id", "run_id"],
                "Nenhuma execução registrada ainda.",
                "Cada rodada do sistema entra aqui com início, término e "
                "estado de confiabilidade, para você saber o que foi "
                "validado e o que travou."),
            "@@REGRAS@@": tabela(
                regras, ["nome", "versao", "dono", "status", "rule_id"],
                "Nenhuma regra cadastrada ainda.",
                "Regra de negócio cadastrada aparece aqui com versão e "
                "responsável. Enquanto não for homologada, ela não vale "
                "como regra oficial."),
            "@@APROVACOES@@": tabela(
                aprovacoes,
                ["alvo", "decisao", "responsavel", "criado_em",
                 "approval_id"],
                "Nenhuma aprovação registrada ainda.",
                "Homologação de regra e aprovação de execução ficam "
                "guardadas aqui, com quem decidiu e quando."),
            "@@ENTREGAS@@": tabela(
                entregaveis, ["tipo", "caminho", "criado_em",
                              "deliverable_id"],
                "Nenhuma entrega registrada ainda.",
                "Relatório, painel ou arquivo gerado e registrado aparece "
                "aqui com tipo, caminho e data, para achar a entrega certa "
                "sem caçar na pasta."),
    }.items():
        pagina = pagina.replace(marcador, conteudo)
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(pagina, encoding="utf-8")
    return destino


_MODELO_GESTAO = """<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gestão dos projetos de dados</title><style>
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;
background:#f7f7f8;color:#171717;line-height:1.45}
a{color:#1d4ed8}
:focus-visible{outline:3px solid #2563eb;outline-offset:2px;border-radius:6px}
.topo{position:sticky;top:0;z-index:10;background:rgba(255,255,255,.92);
backdrop-filter:blur(8px);border-bottom:1px solid #e5e5e5}
.topo-interno{max-width:1120px;margin:auto;padding:12px 20px;display:flex;
flex-wrap:wrap;gap:10px 18px;align-items:center;justify-content:space-between}
.marca{font-weight:700;letter-spacing:-.02em}
nav{display:flex;flex-wrap:wrap;gap:4px}
nav a{color:#404040;text-decoration:none;font-size:14px;padding:6px 10px;
border-radius:8px}
nav a:hover{background:#f0f0f0;color:#171717}
main{max-width:1120px;margin:auto;padding:28px 20px 48px}
h1{font-size:30px;letter-spacing:-.03em;margin:0 0 6px}
.subtitulo{color:#525252;margin:0 0 20px;max-width:720px}
.estado-card{background:#fff;border:1px solid #e5e5e5;border-left:6px solid
@@COR_GERAL@@;border-radius:14px;padding:18px 20px;margin:0 0 16px}
.estado-rotulo{font-size:12px;font-weight:700;letter-spacing:.08em;
text-transform:uppercase;color:#737373;margin:0 0 4px}
.estado-valor{font-size:22px;font-weight:750;letter-spacing:-.02em;margin:0}
.proxima{margin:8px 0 0;color:#262626}
.proxima strong{color:#171717}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;
margin:0 0 16px}
.kpi{background:#fff;border:1px solid #e5e5e5;border-radius:14px;
padding:16px;min-width:0}
.kpi strong{font-size:32px;line-height:1;display:block;letter-spacing:-.03em}
.kpi-rotulo{display:block;font-weight:650;margin-top:8px}
.kpi-contexto{display:block;color:#737373;font-size:13px;margin-top:2px}
.card{background:#fff;border:1px solid #e5e5e5;border-radius:14px;
padding:20px;margin:16px 0;scroll-margin-top:76px}
.card h2{font-size:19px;letter-spacing:-.02em;margin:8px 0 6px}
.card h3{font-size:16px;margin:22px 0 6px}
.leitura{color:#525252;margin:10px 0 0}
.selo{display:inline-block;background:#171717;color:#fff;border-radius:999px;
padding:3px 10px;font-size:12px;font-weight:600}
.legenda{background:#eff6ff;border:1px solid #93c5fd;border-radius:10px;
padding:12px 14px;margin:12px 0;font-size:14px}
.linha{display:grid;grid-template-columns:minmax(0,230px) minmax(0,1fr) auto;
gap:12px;align-items:center;margin:12px 0}
.trilho{background:#e5e5e5;height:20px;border-radius:999px;overflow:hidden;
min-width:0}
.barra{height:100%;border-radius:999px;min-width:4px}
.pilula{display:inline-flex;align-items:center;gap:6px;border-radius:999px;
padding:3px 10px;font-size:13px;font-weight:650;white-space:nowrap}
.ponto{width:8px;height:8px;border-radius:50%;flex:none}
.busca{width:100%;max-width:420px;padding:10px 12px;border:1px solid #d4d4d4;
border-radius:10px;font:inherit;margin:8px 0 4px;background:#fff;color:#171717}
.tabela-caixa{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;color:#737373;font-size:12px;letter-spacing:.05em;
text-transform:uppercase;padding:10px;border-bottom:1px solid #e5e5e5}
td{padding:11px 10px;border-bottom:1px solid #f0f0f0;vertical-align:top;
overflow-wrap:anywhere}
tbody tr:hover{background:#fafafa}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;
color:#404040;overflow-wrap:anywhere}
.vazio{border:1px dashed #d4d4d4;border-radius:12px;padding:18px;
background:#fafafa;margin-top:12px}
.vazio p{color:#525252;margin:6px 0 0}
.rodape{color:#737373;font-size:13px;margin-top:24px}
.oculto{display:none}
@media(max-width:760px){
 main{padding:20px 14px 40px}
 h1{font-size:25px}
 .kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
 .kpi{padding:14px}.kpi strong{font-size:27px}
 .card{padding:16px}
 .linha{grid-template-columns:minmax(0,1fr) auto}
 .linha-rotulo{grid-column:1/-1;font-weight:650}
 .trilho{grid-column:1}
 .tabela-caixa{overflow:visible}
 table,thead,tbody,tr,td{display:block;width:100%}
 thead{position:absolute;width:1px;height:1px;overflow:hidden;
 clip:rect(0 0 0 0);white-space:nowrap}
 tr.registro{border:1px solid #e5e5e5;border-radius:12px;padding:8px 12px;
 margin:12px 0;background:#fff}
 td{display:flex;justify-content:space-between;align-items:flex-start;
 gap:16px;padding:8px 0;border-bottom:1px solid #f0f0f0;text-align:right}
 td:last-child{border-bottom:0}
 td::before{content:attr(data-rotulo);font-weight:650;color:#525252;
 text-align:left;flex:none;max-width:42%}
 td>*{min-width:0}
 .pilula{white-space:normal;text-align:left}
}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
</style></head><body>
<header class="topo"><div class="topo-interno">
<span class="marca">Gestão dos projetos de dados</span>
<nav aria-label="Seções do painel">
<a href="#confiabilidade">Confiabilidade</a><a href="#projetos">Projetos</a>
<a href="#execucoes">Execuções</a><a href="#regras">Regras e aprovações</a>
<a href="#entregas">Entregas</a></nav></div></header>
<main>
<h1>Como estão os projetos agora?</h1>
<p class="subtitulo">Projetos, frentes, execuções, aprovações, entregas e
confiabilidade em um só lugar, sem mexer em código. Este painel abre offline,
com dois cliques, a partir do histórico registrado no seu computador.</p>

<section class="estado-card" aria-label="Estado geral e próxima ação">
<p class="estado-rotulo">Estado geral</p>
<p class="estado-valor">@@ESTADO_GERAL@@</p>
<p class="proxima"><strong>Próxima ação:</strong> @@PROXIMA_ACAO@@</p>
</section>

<section class="kpis" aria-label="Números principais">@@KPIS@@</section>

<section class="card" id="confiabilidade">
<span class="selo">Biblioteca: HTML/CSS (barras)</span>
<h2>Como está a confiabilidade das @@TOTAL_EXEC@@ execuções registradas?</h2>
<div class="legenda"><strong>Legenda — o que cada cor e forma significa:</strong>
verde = validado; amarelo = validado com limitações declaradas;
azul = aguardando aprovação; vermelho = bloqueado; vermelho escuro = falhou.
O comprimento da barra é a parte daquele estado no total de execuções
registradas (barra cheia = 100% do total); o número ao lado é a quantidade
exata e o percentual sobre esse mesmo total. Maior quantidade aparece primeiro.</div>
@@BARRAS@@
<p class="leitura">Leitura: estado formal por evidência de cada execução,
sem percentual genérico de confiança. Validado com limitações só libera com a
limitação declarada; bloqueado e falhou não liberam entrega.</p></section>

<section class="card" id="projetos">
<span class="selo">Biblioteca: HTML/CSS (lista de gestão)</span>
<h2>Quais projetos e frentes estão em andamento?</h2>
<label for="busca-projetos">Buscar nesta lista</label><br>
<input class="busca" id="busca-projetos" type="search"
placeholder="Digite nome, situação ou código" data-filtra="projetos">
@@PROJETOS@@
<p class="leitura">Leitura: cada linha é um projeto registrado no histórico.
O código identifica o projeto nas execuções e entregas abaixo.</p></section>

<section class="card" id="execucoes">
<span class="selo">Biblioteca: HTML/CSS (lista de gestão)</span>
<h2>Quais execuções rodaram e qual é a confiabilidade de cada uma?</h2>
<label for="busca-execucoes">Buscar nesta lista</label><br>
<input class="busca" id="busca-execucoes" type="search"
placeholder="Digite estado, data ou código" data-filtra="execucoes">
@@EXECUCOES@@
<p class="leitura">Leitura: execução sem término registrado aparece como
“não registrado”, nunca com data inventada. Datas no fuso de São Paulo.</p>
</section>

<section class="card" id="regras">
<span class="selo">Biblioteca: HTML/CSS (lista de gestão)</span>
<h2>Quais regras valem e o que ainda aguarda homologação?</h2>
@@REGRAS@@
<h3>Quais aprovações já foram registradas?</h3>
@@APROVACOES@@
<p class="leitura">Leitura: versão nova de regra nunca apaga a anterior.
Regra aguardando homologação ainda não é regra oficial do projeto.</p>
</section>

<section class="card" id="entregas">
<span class="selo">Biblioteca: HTML/CSS (lista de gestão)</span>
<h2>Quais entregas foram geradas e onde elas estão?</h2>
@@ENTREGAS@@
<p class="leitura">Leitura: o caminho é o arquivo registrado no histórico.
Se o arquivo for movido na pasta, o registro continua mostrando onde ele
foi gerado.</p></section>

<p class="rodape">Painel gerado a partir do banco interno de histórico do
Dados-Plataforma. Nenhum número aqui é estimado: contagem, percentual e data
vêm do registro. Sem internet, o painel continua abrindo.</p>
</main>
<script>
document.querySelectorAll("[data-filtra]").forEach(function(campo){
  campo.addEventListener("input",function(){
    var termo=campo.value.toLowerCase();
    var secao=document.getElementById(campo.dataset.filtra);
    secao.querySelectorAll("tr.registro").forEach(function(linha){
      linha.classList.toggle("oculto",
        linha.textContent.toLowerCase().indexOf(termo)===-1);
    });
  });
});
</script></body></html>"""
