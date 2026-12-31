"""Gerador do painel web (copia painel.html/indice.html e monta manifesto.json + paineis.json)."""
import html
import json
from datetime import datetime
from pathlib import Path

from motor_lake.caminhos import GOLD, PAINEL, copiar_atomico, escrever_texto_atomico
from motor_lake.funcionalidades import (configuracao_funcionalidades,
                                        conferir_camada_semantica)
from motor_lake.visualizacao_web import (BASE_CARTOGRAFICA, BIBLIOTECAS,
                                         BIBLIOTECAS_MAPA,
                                         conferir_visualizacao,
                                         configuracao_visualizacao,
                                         decidir_visualizacao,
                                         identidade_visual,
                                         recursos_deckgl,
                                         detectar_visuais,
                                         recursos_echarts,
                                         recursos_produto,
                                         relatorio_tem_geo,
                                         remover_scripts_inativos,
                                         selo_cartao)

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
    # forma do dado manda: fluxo origem→destino vira Sankey;
    # dia a dia longo vira calendário (detecção declarada no manifesto)
    visuais = detectar_visuais(por, rel_json.get("linhas"),
                               rel_json.get("medidas"))
    if visuais["sankey"]["aplicavel"]:
        return "sankey"
    if visuais["chord"]["aplicavel"]:
        # origem→destino com ciclo (migração que vai e volta):
        # Sankey recusaria; chord é o visual certo
        return "chord"
    if visuais["calendario"]["aplicavel"]:
        return "calendario"
    if rel_json.get("temporal"):
        return "linha"
    if len(por) == 2 and not r_cfg.get("cor_por"):
        return "heatmap" if len(rel_json.get("linhas") or []) <= 40 else "barras"
    return "barras"


def _meta_declarada(projeto: dict, r_cfg: dict, medidas_out: list):
    """Meta declarada p/ markLine — nunca inventada.

    Fontes, nesta ordem: ``meta`` do próprio relatório
    ({medida, valor, rotulo}) e ``metas`` do projeto/analise casando
    pelo nome da medida do painel. Sem declaração, None.
    """
    meta = r_cfg.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("valor"), (int, float)) \
            and not isinstance(meta.get("valor"), bool):
        return {"medida": meta.get("medida"), "valor": meta["valor"],
                "rotulo": meta.get("rotulo") or "Meta declarada"}
    nomes = {m["nome"] for m in medidas_out}
    for fonte in (projeto.get("metas"),
                  (projeto.get("analise") or {}).get("metas")):
        if isinstance(fonte, dict):
            for alvo, valor in fonte.items():
                numero = valor.get("valor") if isinstance(valor, dict) else valor
                if alvo in nomes and isinstance(numero, (int, float)) \
                        and not isinstance(numero, bool):
                    return {"medida": alvo, "valor": numero,
                            "rotulo": "Meta declarada"}
    return None


def _viz_com_recursos(projeto, relatorios_man, camadas_mapa, fluxo):
    viz = decidir_visualizacao(projeto, relatorios=relatorios_man,
                               camadas_mapa=camadas_mapa, fluxo=fluxo)
    recursos = {}
    for rel in relatorios_man:
        for nome, ativo in (rel.get("recursos") or {}).items():
            if isinstance(ativo, bool):
                recursos[nome] = bool(recursos.get(nome) or ativo)
    for camada in camadas_mapa:
        for nome, ativo in (camada.get("recursos") or {}).items():
            if isinstance(ativo, bool):
                recursos[nome] = bool(recursos.get(nome) or ativo)
    # visual avançado declarado no gráfico também é recurso do painel
    for rel in relatorios_man:
        if rel.get("grafico") in ("sankey", "calendario", "treemap",
                                  "chord", "paralelas", "arvore",
                                  "mapa_ruas", "mapa_leve", "cena3d",
                                  "especificacao", "vega", "exploracao",
                                  "animacao", "mudanca"):
            recursos[rel["grafico"]] = True
    recursos["rede_fisica"] = bool(fluxo)
    recursos.update(recursos_produto(relatorios_man, camadas_mapa,
                                     viz["bibliotecas"]))
    # itens 1–2: filtro cruzado completo (todas as dimensões), visão
    # salva e detalhe ao clicar — só declarados quando ligados no YAML
    func = configuracao_funcionalidades(projeto)
    recursos["filtro_cruzado_completo"] = bool(
        func["filtro_cruzado"] and any(
            (r.get("agrupar_por") or []) for r in relatorios_man))
    recursos["visao_salva"] = bool(func["visoes_salvas"])
    recursos["detalhe_ao_clicar"] = bool(func["detalhe_ao_clicar"])
    viz["recursos"] = recursos
    viz["identidade"] = identidade_visual(projeto)
    # inventário por relatório: o que o dado justifica e o que ficou
    # fora com motivo — ausência declarada, nunca visual inventado
    viz["visuais_por_relatorio"] = {
        rel["id"]: rel.get("visuais_avancados") or {}
        for rel in relatorios_man}
    return viz


def gerar_painel(nome: str, projeto: dict, raiz_lake: Path) -> Path:
    pasta_gold = Path(raiz_lake) / GOLD / nome
    pasta_p_gold = pasta_gold / "_painel"
    pasta_dest = Path(raiz_lake) / PAINEL / nome
    pasta_dados = pasta_dest / "dados"
    pasta_dados.mkdir(parents=True, exist_ok=True)

    copiar_atomico(TEMPLATES / "painel.html", pasta_dest / "index.html")

    star_src = pasta_gold / f"{nome}_star_schema.html"
    guia_src = pasta_gold / f"{nome}_guia_modelagem.html"
    star_rel = None
    if star_src.exists():
        copiar_atomico(star_src, pasta_dest / star_src.name)
        star_rel = star_src.name
    elif guia_src.exists():
        copiar_atomico(guia_src, pasta_dest / guia_src.name)
        star_rel = guia_src.name

    fluxo_src = pasta_p_gold / "_fluxo.json"
    fluxo_rel = None
    if fluxo_src.exists():
        copiar_atomico(fluxo_src, pasta_dados / "_fluxo.json")
        fluxo_rel = "dados/_fluxo.json"

    kpis = []
    relatorios_man = []
    camadas_mapa = []
    rels_cfg = projeto.get("relatorios") or {}

    problemas_garantia = []
    for nr, r_cfg in rels_cfg.items():
        arq_src = pasta_p_gold / f"{nr}.json"
        if not arq_src.exists():
            # relatório declarado sumindo do painel em silêncio era
            # entrega errada: reprova nomeando o relatório
            problemas_garantia.append(
                f"painel web: relatório declarado {nr!r} sem dados "
                f"publicados ({arq_src.name} não existe na Gold)")
            continue
        copiar_atomico(arq_src, pasta_dados / f"{nr}.json")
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
        # detecção por tipo de dado: agrupamento com latitude+longitude
        # reais vira mapa deck.gl mesmo sem 'grafico: mapa' declarado —
        # mas só se a biblioteca estiver habilitada neste projeto
        if (graf != "mapa" and not r_cfg.get("grafico")
                and configuracao_visualizacao(projeto)["deck_gl"]
                and relatorio_tem_geo(por, raw.get("linhas"))):
            graf = "mapa"

        if graf in ("mapa", "trips", "heatmap_geo", "colunas3d"):
            rotulos = [c for c in por if c not in ("latitude", "longitude")]
            camadas_mapa.append({
                "id": nr,
                "titulo": r_cfg.get("titulo") or titulo_legivel(nr),
                "descricao": r_cfg.get("descricao") or "",
                "arquivo": f"dados/{nr}.json",
                "cor": r_cfg.get("cor") or ("#1F6FB2" if not camadas_mapa else "#B85518"),
                "estilo": "bolha" if not camadas_mapa else "anel",
                "lat": "latitude",
                "lon": "longitude",
                "rotulos": rotulos,
                "principal": principal,
                "medidas": medidas_out,
                "grafico": graf,
                "recursos": recursos_deckgl(
                    sum(1 for l in (raw.get("linhas") or [])
                        if isinstance(l, dict)
                        and isinstance(l.get("latitude"), (int, float))
                        and isinstance(l.get("longitude"), (int, float))),
                    grafico=graf,
                    tem_tempo=any(c in por for c in
                                  ("horario", "hora", "timestamp",
                                   "data_hora", "momento"))),
                "visuais_avancados": detectar_visuais(
                    por, raw.get("linhas"), raw.get("medidas")),
                **selo_cartao(graf, titulo_legivel(principal or "valor")),
            })
            continue

        relatorios_man.append({
            "id": nr,
            "titulo": r_cfg.get("titulo") or titulo_legivel(nr),
            "descricao": r_cfg.get("descricao") or "",
            "arquivo": f"dados/{nr}.json",
            "grafico": graf,
            "largo": graf in ("linha", "sankey", "calendario", "treemap",
                              "chord", "paralelas", "arvore", "mapa_ruas",
                              "mapa_leve", "cena3d", "especificacao",
                              "vega", "exploracao", "animacao", "mudanca"),
            **selo_cartao(
                graf, titulo_legivel(principal or "valor"),
                titulo_legivel(por[1]) if len(por) > 1 else None),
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
            "meta": _meta_declarada(projeto, r_cfg, medidas_out),
            "recursos": recursos_echarts(
                graf,
                periodos=len({l.get(por[0]) for l in (raw.get("linhas") or [])
                              if isinstance(l, dict)}) if por else 0,
                pontos=len(raw.get("linhas") or []),
                meta_declarada=bool(_meta_declarada(projeto, r_cfg, medidas_out))),
            "visuais_avancados": detectar_visuais(
                por, raw.get("linhas"), raw.get("medidas")),
        })

    # identidade: logo só se arquivo existir E origem declarada
    ident = identidade_visual(projeto)
    if ident["logo_arquivo"] and ident["logo_origem"]:
        origem_logo = Path(raiz_lake) / ident["logo_arquivo"]
        if origem_logo.exists() and origem_logo.is_file():
            destino_logo = pasta_dest / ("logo" + origem_logo.suffix.lower())
            copiar_atomico(origem_logo, destino_logo)
            ident["logo"] = destino_logo.name
            ident["logo_motivo_ausencia"] = ""
        else:
            ident["logo_motivo_ausencia"] = (
                f"logo declarado ({ident['logo_arquivo']}) não encontrado: "
                "espaço reservado, nenhum logo inventado")
    elif ident["logo_arquivo"] and not ident["logo_origem"]:
        ident["logo_motivo_ausencia"] = (
            "logo sem origem declarada (identidade.logo_origem): "
            "não entra sem procedência da biblioteca de originais")
    # camada semântica + alertas publicados pela esteira (itens 3–4):
    # o painel lê o MESMO artefato que relatório/DAX/API leem
    def _ler_gold_json(nome_arquivo):
        caminho = pasta_p_gold / nome_arquivo
        if not caminho.exists():
            return None
        try:
            return json.loads(caminho.read_text(encoding="utf-8"))
        except ValueError:
            problemas_garantia.append(
                f"painel web: {nome_arquivo} publicado ilegível")
            return None
    metricas_sem = _ler_gold_json("_metricas_semanticas.json") or {}
    alertas_neg = _ler_gold_json("_alertas_negocio.json") or []
    manifesto = {
        "versao_formato": 1,
        "funcionalidades": configuracao_funcionalidades(projeto),
        "metricas_semanticas": [metricas_sem[n] for n in sorted(metricas_sem)],
        "alertas_negocio": alertas_neg,
        "projeto": nome,
        "titulo": projeto.get("nome_exibicao") or titulo_legivel(nome),
        "descricao": projeto.get("descricao") or "",
        "gerado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "zonas": projeto.get("zonas"),
        "kpis": kpis,
        "relatorios": relatorios_man,
        "mapa": {"camadas": camadas_mapa} if camadas_mapa else None,
        "fluxo": fluxo_rel,
        "star_schema": star_rel,
        "visualizacao_web": _viz_com_recursos(
            projeto, relatorios_man, camadas_mapa, bool(fluxo_rel)),
        "identidade": ident,
        "tipo_modelagem": projeto.get("tipo_modelagem", "estrela"),
        "titulo_modelagem": projeto.get("titulo_modelagem"),
        "descricao_modelagem": projeto.get("descricao_modelagem"),
    }
    manifesto["visualizacao_web"]["identidade"] = ident
    # offline: copia só a biblioteca ativa para vendor/ ao lado do painel
    pasta_vendor = pasta_dest / "vendor"
    for nome_lib, estado in manifesto["visualizacao_web"]["bibliotecas"].items():
        if estado.get("ativa"):
            pasta_vendor.mkdir(parents=True, exist_ok=True)
            for arquivo in (BIBLIOTECAS[nome_lib]["scripts"]
                            + BIBLIOTECAS[nome_lib].get("estilos", [])):
                copiar_atomico(TEMPLATES / arquivo, pasta_dest / arquivo)
            if nome_lib in ("cesium", "plotly"):
                base = "cesium.min.js" if nome_lib == "cesium" else "plotly.min.js"
                for parte in sorted((TEMPLATES / "vendor").glob(base + ".gz.b64.*")):
                    copiar_atomico(parte, pasta_dest / "vendor" / parte.name)
            if nome_lib == "mosaic":
                for parte in sorted((TEMPLATES / "vendor" / "mosaic").glob("duckdb-eh.wasm.gz.b64.*")):
                    copiar_atomico(parte, pasta_dest / "vendor" / "mosaic" / parte.name)
            if nome_lib == "cesium":
                import base64, io, zipfile
                partes = sorted((TEMPLATES / "vendor").glob("cesium-assets.zip.b64.*"))
                if partes:
                    dados = base64.b64decode("".join(x.read_text() for x in partes))
                    with zipfile.ZipFile(io.BytesIO(dados)) as z:
                        z.extractall(pasta_dest / "vendor" / "cesium")
            if nome_lib in ("cesium", "perspective", "mosaic"):
                import shutil
                shutil.copytree(TEMPLATES / "vendor" / nome_lib,
                                pasta_dest / "vendor" / nome_lib,
                                dirs_exist_ok=True)
    # base cartográfica offline (IBGE/Natural Earth): acompanha o
    # painel só quando alguma biblioteca de mapa está ativa — sem
    # ela, offline o mapa desenharia em fundo vazio (defeito 22/12)
    if any(manifesto["visualizacao_web"]["bibliotecas"]
           .get(n, {}).get("ativa") for n in BIBLIOTECAS_MAPA):
        pasta_vendor.mkdir(parents=True, exist_ok=True)
        copiar_atomico(TEMPLATES / BASE_CARTOGRAFICA,
                       pasta_dest / BASE_CARTOGRAFICA)
    escrever_texto_atomico(pasta_dest / "manifesto.json", json.dumps(manifesto, ensure_ascii=False, indent=2))
    # título da aba/leitor de tela diz DE QUAL projeto é o painel
    indice = pasta_dest / "index.html"
    escrever_texto_atomico(indice, indice.read_text(encoding="utf-8").replace(
        "<title>Painel</title>",
        f"<title>Painel — {html.escape(str(manifesto['titulo']))}</title>", 1))
    # só carrega a biblioteca ativa neste projeto (decisão declarada
    # no manifesto): CDN de mapa/fluxo não pesa em projeto sem geo/fluxo
    escrever_texto_atomico(indice, remover_scripts_inativos(
        indice.read_text(encoding="utf-8"), manifesto["visualizacao_web"]))
    # Relatório removido da configuração não deixa JSON órfão em dados/
    # (o painel antigo continuaria servindo número que não existe mais)
    referenciados = {Path(rel["arquivo"]).name
                     for rel in manifesto["relatorios"]}
    referenciados |= {Path(c["arquivo"]).name
                      for c in (manifesto["mapa"] or {}).get("camadas", [])}
    if fluxo_rel:
        referenciados.add("_fluxo.json")
    for orfao in pasta_dados.glob("*.json"):
        if orfao.name not in referenciados:
            orfao.unlink(missing_ok=True)
    _embutir_dados(pasta_dest, manifesto)
    # TRAVA DE GARANTIA DO PAINEL: manifesto/dados íntegros e todo
    # arquivo que o manifesto promete existindo na pasta entregue.
    from motor_lake.garantia_entregas import (ErroGarantiaEntrega,
                                              conferir_arquivo_prometido,
                                              conferir_texto_entregue)
    problemas_garantia += conferir_texto_entregue(
        pasta_dest / "manifesto.json", "painel web")
    problemas_garantia += conferir_arquivo_prometido(
        pasta_dest / "index.html", "painel web")
    if star_rel:
        problemas_garantia += conferir_arquivo_prometido(
            pasta_dest / star_rel, "painel web (star schema)")
    for rel in manifesto["relatorios"]:
        problemas_garantia += conferir_texto_entregue(
            pasta_dest / rel["arquivo"], "painel web")
    problemas_garantia += conferir_visualizacao(
        manifesto, (pasta_dest / "index.html").read_text(encoding="utf-8"))
    problemas_garantia += conferir_camada_semantica(
        projeto, metricas_sem, painel_manifesto=manifesto)
    if problemas_garantia:
        raise ErroGarantiaEntrega(problemas_garantia,
                                  f"painel do projeto {nome!r}")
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
    escrever_texto_atomico(pasta_dest / "index.html", html)


def gerar_indice_paineis(raiz_lake: Path, projetos_conhecidos=None) -> Path:
    pasta_p = Path(raiz_lake) / PAINEL
    pasta_p.mkdir(parents=True, exist_ok=True)
    copiar_atomico(TEMPLATES / "indice.html", pasta_p / "index.html")
    lista = []
    for man_p in sorted(pasta_p.glob("*/manifesto.json")):
        try:
            m = json.loads(man_p.read_text(encoding="utf-8"))
            if not isinstance(m, dict):
                raise ValueError("manifesto não é um mapa")
        except Exception:  # manifesto ilegível não derruba o índice de todos
            lista.append({"projeto": man_p.parent.name, "titulo": man_p.parent.name,
                          "descricao": "⚠️ manifesto do painel ilegível — rode o projeto de novo",
                          "graficos": 0, "gerado_em": ""})
            continue
        # manifesto de formato antigo (sem titulo/descricao/gerado_em):
        # completa com o nome da pasta em vez de marcar ilegível um
        # painel que só é velho — upgrade não perde o painel do índice
        m = {"projeto": man_p.parent.name, "titulo": man_p.parent.name,
             "descricao": "", "gerado_em": "", **m}
        descricao = m["descricao"]
        if (projetos_conhecidos is not None
                and man_p.parent.name not in projetos_conhecidos):
            # projeto saiu da configuração: painel antigo continua no
            # disco (não apagamos dado do usuário), mas marcado como tal
            descricao = ("⚠️ projeto não está mais na configuração — "
                         "painel antigo, números podem estar velhos")
        lista.append({
            "projeto": m["projeto"],
            "titulo": m["titulo"],
            "descricao": descricao,
            "graficos": len(m.get("relatorios") or []) + (1 if m.get("mapa") else 0)
                        + (1 if m.get("star_schema") else 0),
            "gerado_em": m["gerado_em"],
        })
    escrever_texto_atomico(pasta_p / "paineis.json", json.dumps(lista, ensure_ascii=False, indent=2))
    return pasta_p / "index.html"
