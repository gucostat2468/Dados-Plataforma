"""Gerador do painel web (copia painel.html/indice.html e monta manifesto.json + paineis.json)."""
import json
import shutil
from datetime import datetime
from pathlib import Path

from motor_lake.caminhos import GOLD, PAINEL

TEMPLATES = Path(__file__).resolve().parent / "templates"


def titulo_legivel(nome: str) -> str:
    txt = str(nome).replace("_", " ").strip()
    if not txt:
        return ""
    if txt.upper() in ("NPS", "CSAT", "UF", "CPF", "ERP", "CRM", "SAC", "LGPD"):
        return txt.upper()
    return txt[0].upper() + txt[1:]


def escolher_principal(rel_json: dict, r_cfg: dict) -> str | None:
    meds = [m["nome"] for m in (rel_json.get("medidas") or [])]
    if r_cfg.get("principal") in meds:
        return r_cfg["principal"]
    for ind in ("nps", "csat"):
        if ind in meds:
            return ind
    for m in (rel_json.get("medidas") or []):
        if m.get("formato") == "moeda":
            return m["nome"]
    return meds[0] if meds else None


def _grafico_padrao(r_cfg: dict, rel_json: dict) -> str:
    if r_cfg.get("grafico"):
        return r_cfg["grafico"]
    por = rel_json.get("agrupar_por") or []
    if rel_json.get("temporal"):
        return "linha"
    if len(por) == 2 and not r_cfg.get("cor_por"):
        return "heatmap" if len(rel_json.get("linhas") or []) <= 40 else "barras"
    return "barras"


def gerar_painel(nome: str, projeto: dict, raiz_lake: Path) -> Path:
    pasta_gold = Path(raiz_lake) / GOLD / nome
    pasta_p_gold = pasta_gold / "_painel"
    pasta_dest = Path(raiz_lake) / PAINEL / nome
    pasta_dados = pasta_dest / "dados"
    pasta_dados.mkdir(parents=True, exist_ok=True)

    shutil.copy2(TEMPLATES / "painel.html", pasta_dest / "index.html")

    star_src = pasta_gold / f"{nome}_star_schema.html"
    guia_src = pasta_gold / f"{nome}_guia_modelagem.html"
    star_rel = None
    if star_src.exists():
        shutil.copy2(star_src, pasta_dest / star_src.name)
        star_rel = star_src.name
    elif guia_src.exists():
        shutil.copy2(guia_src, pasta_dest / guia_src.name)
        star_rel = guia_src.name

    fluxo_src = pasta_p_gold / "_fluxo.json"
    fluxo_rel = None
    if fluxo_src.exists():
        shutil.copy2(fluxo_src, pasta_dados / "_fluxo.json")
        fluxo_rel = "dados/_fluxo.json"

    kpis = []
    relatorios_man = []
    camadas_mapa = []
    rels_cfg = projeto.get("relatorios") or {}

    for nr, r_cfg in rels_cfg.items():
        arq_src = pasta_p_gold / f"{nr}.json"
        if not arq_src.exists():
            continue
        shutil.copy2(arq_src, pasta_dados / f"{nr}.json")
        raw = json.loads(arq_src.read_text(encoding="utf-8"))
        por = raw.get("agrupar_por") or []

        if not por and raw.get("linhas"):
            row0 = raw["linhas"][0]
            for m in raw.get("medidas") or []:
                kpis.append({
                    "nome": m["nome"],
                    "titulo": titulo_legivel(m["nome"]),
                    "valor": row0.get(m["nome"]),
                    "formato": m.get("formato", "decimal"),
                })
            continue

        medidas_out = []
        for m in raw.get("medidas") or []:
            cm = (r_cfg.get("medidas") or {}).get(m["nome"]) or {}
            medidas_out.append({
                "nome": m["nome"],
                "rotulo": titulo_legivel(m["nome"]),
                "formato": m.get("formato", "decimal"),
                "aditiva": bool(cm.get("soma") or cm.get("contagem")),
            })
        principal = escolher_principal(raw, r_cfg)
        graf = _grafico_padrao(r_cfg, raw)

        if graf == "mapa":
            rotulos = [c for c in por if c not in ("latitude", "longitude")]
            camadas_mapa.append({
                "id": nr,
                "titulo": r_cfg.get("titulo") or titulo_legivel(nr),
                "descricao": r_cfg.get("descricao") or "",
                "arquivo": f"dados/{nr}.json",
                "cor": r_cfg.get("cor") or ("#1F6FB2" if not camadas_mapa else "#E07B39"),
                "estilo": "bolha" if not camadas_mapa else "anel",
                "lat": "latitude",
                "lon": "longitude",
                "rotulos": rotulos,
                "principal": principal,
                "medidas": medidas_out,
            })
            continue

        relatorios_man.append({
            "id": nr,
            "titulo": r_cfg.get("titulo") or titulo_legivel(nr),
            "descricao": r_cfg.get("descricao") or "",
            "arquivo": f"dados/{nr}.json",
            "grafico": graf,
            "largo": graf == "linha",
            "agrupar_por": por,
            "x": por[0] if por else None,
            "serie": por[1] if len(por) > 1 else None,
            "principal": principal,
            "medidas": medidas_out,
            "cores": r_cfg.get("cores") or {},
            "cor_por": r_cfg.get("cor_por"),
            "ordem": r_cfg.get("ordem"),
            "base_minima": r_cfg.get("base_minima"),
            "filtro": r_cfg.get("filtro"),
        })

    manifesto = {
        "projeto": nome,
        "titulo": titulo_legivel(nome),
        "descricao": projeto.get("descricao") or "",
        "gerado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "zonas": projeto.get("zonas"),
        "kpis": kpis,
        "relatorios": relatorios_man,
        "mapa": {"camadas": camadas_mapa} if camadas_mapa else None,
        "fluxo": fluxo_rel,
        "star_schema": star_rel,
        "tipo_modelagem": projeto.get("tipo_modelagem", "estrela"),
        "titulo_modelagem": projeto.get("titulo_modelagem"),
        "descricao_modelagem": projeto.get("descricao_modelagem"),
    }
    (pasta_dest / "manifesto.json").write_text(json.dumps(manifesto, ensure_ascii=False, indent=2), encoding="utf-8")
    _embutir_dados(pasta_dest, manifesto)
    return pasta_dest / "index.html"


def _embutir_dados(pasta_dest: Path, manifesto: dict) -> None:
    """Embute manifesto + dados no index.html: o painel abre com dois cliques (file://),
    sem servidor. Os JSON continuam ao lado para quem serve via HTTP/auditoria."""
    embutido = {"manifesto": manifesto, "relatorios": {}, "mapa": {}, "fluxo": None}
    for rel in manifesto.get("relatorios") or []:
        arq = pasta_dest / rel["arquivo"]
        if arq.exists():
            embutido["relatorios"][rel["id"]] = json.loads(arq.read_text(encoding="utf-8"))
    for camada in (manifesto.get("mapa") or {}).get("camadas") or []:
        arq = pasta_dest / camada["arquivo"]
        if arq.exists():
            embutido["mapa"][camada["id"]] = json.loads(arq.read_text(encoding="utf-8"))
    if manifesto.get("fluxo"):
        arq = pasta_dest / manifesto["fluxo"]
        if arq.exists():
            embutido["fluxo"] = json.loads(arq.read_text(encoding="utf-8"))
    corpo = json.dumps(embutido, ensure_ascii=False).replace("</", "<\\/")
    html = (pasta_dest / "index.html").read_text(encoding="utf-8")
    marcador = "<!--DADOS_EMBUTIDOS-->"
    bloco = f"<script>window.__PAINEL_EMBUTIDO__ = {corpo};</script>"
    if marcador in html:
        html = html.replace(marcador, bloco)
    else:
        html = html.replace("</body>", bloco + "\n</body>")
    (pasta_dest / "index.html").write_text(html, encoding="utf-8")


def gerar_indice_paineis(raiz_lake: Path) -> Path:
    pasta_p = Path(raiz_lake) / PAINEL
    pasta_p.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TEMPLATES / "indice.html", pasta_p / "index.html")
    lista = []
    for man_p in sorted(pasta_p.glob("*/manifesto.json")):
        m = json.loads(man_p.read_text(encoding="utf-8"))
        lista.append({
            "projeto": m["projeto"],
            "titulo": m["titulo"],
            "descricao": m["descricao"],
            "graficos": len(m.get("relatorios") or []) + (1 if m.get("mapa") else 0)
                        + (1 if m.get("star_schema") else 0),
            "gerado_em": m["gerado_em"],
        })
    (pasta_p / "paineis.json").write_text(json.dumps(lista, ensure_ascii=False, indent=2), encoding="utf-8")
    return pasta_p / "index.html"
