"""
DESENHO INTERATIVO DO STAR SCHEMA: 3_gold/<projeto>/<projeto>_star_schema.html

Uma página só (abre com dois cliques, sem internet, sem biblioteca externa) com três abas:

    Desenho                  as tabelas do modelo como na "Exibição de modelo" do Power BI:
                             FATOS no centro, DIMENSÕES em volta, uma linha por relação (1 ──▶ *).
                             Clique numa tabela: acende as ligações dela. Arraste para reorganizar.
                             Com vários fatos (constelação), o seletor mostra UMA estrela por vez.
    Como montar no Power BI  o passo a passo com os cliques, já com os nomes DESTE projeto
                             (caminhos para copiar, relações para criar, medidas DAX, como conferir).
                             Cada passo tem caixinha de "feito".
    Entenda o modelo         fato x dimensão, grão, por que a estrela, e o que fazer com muitas
                             dimensões e muitos fatos.

Decisões:
  * só NOMES de colunas e contagens entram no desenho, nunca valores (LGPD);
  * colunas que parecem dado pessoal (nome, e-mail, CPF...) aparecem com 🔒: oculte no Power BI;
  * as relações e as ligações sem par vêm das MESMAS tabelas que a esteira publicou (gold/modelo),
    então o desenho nunca discorda do relatório nem do guia.
"""

import html
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from motor_lake import config as cfg
from motor_lake.caminhos import GOLD

PESSOAIS = {"nome", "email", "e_mail", "cpf", "telefone", "celular", "endereco", "rg", "whatsapp"}


def _pessoal(coluna):
    return bool(set(str(coluna).lower().split("_")) & PESSOAIS)


def _icone(serie):
    if pd.api.types.is_bool_dtype(serie):
        return "✓✗"
    if pd.api.types.is_datetime64_any_dtype(serie):
        return "📅"
    if pd.api.types.is_integer_dtype(serie):
        return "123"
    if pd.api.types.is_numeric_dtype(serie):
        return "1,2"
    return "ABC"


def _situacao(sem_par, linhas):
    pct = sem_par / linhas if linhas else 0.0
    if sem_par == 0:
        return "ok", pct
    return ("aviso" if pct < 0.05 else "erro"), pct


def _montar_modelo_gold(contexto):
    """Modelo a partir do Gold PUBLICADO (esteira SQL), nao da amostra.

    A amostra do relatorio tem teto de linhas: usar len(amostra) fazia o
    HTML anunciar 20.000 linhas para fato de 27.262 e sem_par de amostra
    (0 onde o publicado tinha 89). Quem replica no Power BI a partir do
    HTML precisa do numero publicado, do grao declarado e das relacoes
    reais, incluindo snowflake dimensao->dimensao.
    """
    gold = contexto.get("_gold_info") or {}
    tabelas_gold = gold.get("tabelas") or {}
    if not tabelas_gold:
        return None
    projeto = contexto["projeto"]
    amostras = {**contexto.get("fatos", {}), **contexto.get("dims", {})}
    tabelas = []
    for nome, meta in tabelas_gold.items():
        tipo = {"FATO": "fato", "DIM": "dimensao"}.get(meta.get("tipo"), "dimensao")
        if nome == "dim_calendario":
            tipo = "calendario"
        metadados = meta.get("metadados_colunas") or {}
        medidas_agg = {str(c): str(a) for c, a in (meta.get("medidas") or {}).items()
                       if str(c) in (meta.get("colunas") or [])}
        medidas = list(medidas_agg) or [c for c in meta.get("colunas", [])
                   if str((metadados.get(c) or {}).get("uso_analitico", "")).lower() == "medida"]
        amostra = amostras.get(nome)
        degeneradas = set(meta.get("chaves_degeneradas") or [])
        sks_papel = {d.get("sk") for d in meta.get("datas_papel") or []}
        colunas = []
        for c in meta.get("colunas", []):
            if c in degeneradas:
                papel = "degenerada"
            elif c in sks_papel:
                papel = "liga_papel"
            elif c == meta.get("pk") or c in (meta.get("chave_negocio") or []):
                papel = "chave"
            elif str(c).startswith("sk_"):
                papel = "liga"
            elif c in medidas:
                papel = "medida"
            elif _pessoal(c):
                papel = "pessoal"
            else:
                papel = "atributo"
            icone = _icone(amostra[c]) if amostra is not None and c in amostra else "ABC"
            colunas.append({"nome": str(c), "icone": icone, "papel": papel})
        linhas = int(meta.get("linhas") or 0)
        if tipo == "dimensao":
            linhas = max(linhas - 1, 0)  # sem a linha -1 "Não informado"
        grao = str(meta.get("grao") or "").strip() or " + ".join(meta.get("chave_negocio") or []) or "–"
        tabelas.append({"nome": nome, "tipo": tipo, "linhas": linhas,
                        "colunas": colunas, "grao": grao, "medidas": medidas,
                        "avisos": meta.get("avisos") or [],
                        "dimensao_so_chave": bool(meta.get("dimensao_so_chave")),
                        "medidas_dimensao": meta.get("medidas_dimensao") or [],
                        "chaves_degeneradas": sorted(degeneradas),
                        "datas_papel": meta.get("datas_papel") or [],
                        "medidas_agg": medidas_agg})
    relacoes = []
    for r in gold.get("relacionamentos") or []:
        sem_par = int(r.get("chaves_sem_correspondencia") or 0) + int(r.get("chaves_nulas") or 0)
        fato_meta = tabelas_gold.get(r.get("fato"), {})
        situacao, pct = _situacao(sem_par, int(fato_meta.get("linhas") or 0))
        relacoes.append({"fato": r["fato"], "dim": r["dim"],
                         "col_fato": r["coluna_fato"], "col_dim": r["coluna_dim"],
                         "colunas_fato": r.get("colunas_fato") or [r["coluna_fato"]],
                         "colunas_dim": r.get("colunas_dim") or [r["coluna_dim"]],
                         "cardinalidade": r.get("cardinalidade") or "muitos_para_um",
                         "direcao_filtro": r.get("direcao_filtro") or "unica_dimensao_para_fato",
                         "sem_par": sem_par, "pct": pct, "situacao": situacao,
                         "ativa": r.get("ativa", True),
                         "tipo_relacao": r.get("tipo_relacao", ""),
                         "fato_pai": r.get("fato_pai", ""),
                         "papel": r.get("papel") or r.get("coluna_origem") or r["coluna_fato"],
                         "instrucao": r.get("instrucao", "")})
    # Mesmo catálogo dos arquivos _dicionario_dax.md/_medidas.dax:
    # montar do gold_info publicado (não das amostras do relatório,
    # que não têm medidas nem calendário e divergiam dos arquivos).
    from motor_lake.dicionario_dax import montar_catalogo_sql
    catalogo = montar_catalogo_sql(contexto.get("nome", ""), gold)
    return {"tabelas": tabelas, "relacoes": relacoes, "dax": catalogo,
            "modelo_sql": True,
            "relacoes_nao_publicadas": gold.get("relacionamentos_nao_publicados") or [],
            "herancas": gold.get("herancas") or [],
            "colunas_nao_publicadas": gold.get("colunas_nao_publicadas") or [],
            "avisos_modelo": gold.get("avisos_modelo") or [],
            "calendario": gold.get("calendario") or {},
            "hierarquias": gold.get("hierarquias") or [],
            "seguranca": gold.get("seguranca") or []}


def montar_modelo(contexto):
    """Tabelas, colunas (com o papel de cada uma) e relações, a partir do gold desta esteira."""
    modelo_gold = _montar_modelo_gold(contexto)
    if modelo_gold is not None:
        return modelo_gold
    projeto = contexto["projeto"]
    modelo = projeto.get("modelo") or {}
    fatos_cfg = modelo.get("fatos") or {}
    dims_cfg = modelo.get("dimensoes") or {}
    dims, fatos, calendario = contexto["dims"], contexto["fatos"], contexto["calendario"]
    tem_calendario = calendario is not None and len(calendario) > 0
    tabelas, relacoes = [], []

    for nf, df in fatos.items():
        f = fatos_cfg.get(nf) or {}
        grao = cfg._lista(f.get("grao"))
        medidas = list(cfg.normalizar_medidas(f.get("medidas")))
        colunas = []
        for c in df.columns:
            if str(c).startswith("sk_") or (c == "data" and tem_calendario and f.get("data")):
                papel = "liga"
            elif c in grao:
                papel = "grao"
            elif c in medidas:
                papel = "medida"
            elif _pessoal(c):
                papel = "pessoal"
            else:
                papel = "atributo"
            colunas.append({"nome": str(c), "icone": _icone(df[c]), "papel": papel})
        tabelas.append({"nome": nf, "tipo": "fato", "linhas": len(df), "colunas": colunas,
                        "grao": " + ".join(grao) or "–", "medidas": medidas})

    for nd, df in dims.items():
        d = dims_cfg.get(nd) or {}
        colunas = [{"nome": str(c), "icone": _icone(df[c]),
                    "papel": "chave" if i == 0 else ("pessoal" if _pessoal(c) else "atributo")}
                   for i, c in enumerate(df.columns)]
        tabelas.append({"nome": nd, "tipo": "dimensao", "linhas": int(max(len(df) - 1, 0)), "colunas": colunas,
                        "grao": ", ".join(cfg._lista(d.get("chave"))) or "–", "medidas": []})

    if tem_calendario:
        colunas = [{"nome": str(c), "icone": _icone(calendario[c]), "papel": "chave" if c == "data" else "atributo"}
                   for c in calendario.columns]
        tabelas.append({"nome": "dim_calendario", "tipo": "calendario", "linhas": len(calendario),
                        "colunas": colunas, "grao": "1 dia", "medidas": []})

    for nf, df in fatos.items():
        f = fatos_cfg.get(nf) or {}
        for nd in cfg._lista(f.get("dimensoes")):
            if nd not in dims:
                continue
            sk = str(dims[nd].columns[0])
            if sk not in df:
                continue
            sem_par = int((df[sk] == -1).sum())
            situacao, pct = _situacao(sem_par, len(df))
            relacoes.append({"fato": nf, "dim": nd, "col_fato": sk, "col_dim": sk,
                             "sem_par": sem_par, "pct": pct, "situacao": situacao})
        if tem_calendario and f.get("data") and "data" in df:
            datas = pd.to_datetime(df["data"], errors="coerce")
            dias = set(pd.to_datetime(calendario["data"]))
            # SEM cortar a hora: no Power BI, "05/03/2025 14:30" não casa com o dia 05/03/2025 do calendário
            sem_par = int((~datas.isin(dias)).sum())
            situacao, pct = _situacao(sem_par, len(df))
            relacoes.append({"fato": nf, "dim": "dim_calendario", "col_fato": "data", "col_dim": "data",
                             "sem_par": sem_par, "pct": pct, "situacao": situacao})
    from motor_lake.dicionario_dax import montar_catalogo
    catalogo = montar_catalogo(contexto.get("nome", ""), projeto, dims, fatos,
                               calendario if tem_calendario else None,
                               silver=contexto.get("silver"))
    return {"tabelas": tabelas, "relacoes": relacoes, "dax": catalogo}


def _pasta_modelo(caminho, nome):
    """Onde os .parquet vão MORAR depois da publicação (a esteira escreve antes numa pasta temporária)."""
    caminho = Path(caminho).resolve()
    if len(caminho.parents) > 2 and caminho.parents[1].name.startswith(".tmp_"):
        return caminho.parents[2] / GOLD / nome / "modelo"
    return caminho.parent / "modelo"


def escrever_star_schema_html(contexto, caminho):
    if contexto.get("_modelo_analitico") == "relacional":
        return escrever_guia_modelagem_relacional(contexto, caminho)
    nome = contexto["nome"]
    dados = montar_modelo(contexto)
    dados.update({
        "projeto": nome,
        "descricao": (contexto["projeto"].get("descricao") or "").strip(),
        "pasta_modelo": str(contexto.get("_pasta_modelo") or _pasta_modelo(caminho, nome)),
    })
    corpo = json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")
    pagina = MODELO_HTML.replace("__TITULO__", html.escape(f"Star schema — {nome}")).replace("__DADOS__", corpo)
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    Path(caminho).write_text(pagina, encoding="utf-8")
    return caminho


def _secao_hierarquia_seguranca_relacional(contexto, gold):
    """Hierarquia/RLS declarados (ou ausência explícita) no guia relacional."""
    nome = html.escape(str(contexto.get("nome", "")))
    partes = [f"<p>O artefato <code>{nome}_hierarquias_seguranca.md</code>, na "
              "mesma pasta deste guia, traz as instruções replicáveis. "
              "Hierarquia e papel só existem dentro do Power BI publicado.</p>"]
    hierarquias = gold.get("hierarquias") or []
    if hierarquias:
        itens = "".join(
            f"<li><b>{html.escape(h['nome'])}</b> ({html.escape(h['tabela'])}): "
            + " → ".join(f"{html.escape(h['tabela'])}[{html.escape(n)}]"
                         for n in h["niveis"]) + "</li>"
            for h in hierarquias)
        partes.append(f"<p>Hierarquias declaradas:</p><ul>{itens}</ul>")
    else:
        partes.append("<p><b>Nenhuma hierarquia declarada neste projeto.</b></p>")
    papeis = gold.get("seguranca") or []
    if papeis:
        for papel in papeis:
            filtros = "".join(
                f"<li>{html.escape(f['tabela'])}: "
                f"<code>{html.escape(f['expressao_dax'])}</code></li>"
                for f in papel["filtros"])
            partes.append(
                f"<p><b>Papel {html.escape(papel['nome'])}</b>"
                + (f" — {html.escape(papel['descricao'])}" if papel["descricao"] else "")
                + f"</p><ul>{filtros}</ul>")
    else:
        partes.append(
            "<p><b>Nenhum papel de segurança (RLS/OLS) declarado neste "
            "projeto:</b> quem tiver acesso ao relatório publicado vê todos "
            "os dados.</p>")
    for aviso in gold.get("avisos_modelo") or []:
        partes.append(f"<p>⚠ {html.escape(str(aviso))}</p>")
    return "".join(partes)


def escrever_guia_modelagem_relacional(contexto, caminho):
    """Guia relacional fiel ao publicado: schema Gold, tipos, PK/UNIQUE,
    cardinalidade/direção/ativa/órfãs por relação e DAX do catálogo.

    Antes o guia mostrava a origem Silver, sem schema Gold, sem tipos,
    sem DAX e sem dizer cardinalidade/direção/órfã de relação nenhuma —
    julgamento manual total, com relação cortada por LGPD sumindo.
    """
    gold = contexto.get("_gold_info") or {}
    tabelas = gold.get("tabelas") or {}
    relacoes = gold.get("relacionamentos") or []
    nao_publicadas = gold.get("relacionamentos_nao_publicados") or []
    constraints_fora = gold.get("constraints_nao_publicadas") or []
    schema_gold = str(gold.get("schema_gold") or "dw_gold")
    nome = contexto["nome"]
    # DAX do mesmo catálogo dos arquivos ao lado do guia; catálogo
    # reprovado contra o publicado levanta erro (trava), não vira guia
    from motor_lake.dicionario_dax import montar_catalogo_sql
    catalogo = montar_catalogo_sql(nome, gold) if tabelas else None

    def esc(v):
        return html.escape(str(v))

    rot_card = {"muitos_para_um": "Muitos para um (*:1)",
                "um_para_um": "Um para um (1:1)",
                "um_para_muitos": "Um para muitos (1:*)",
                "muitos_para_muitos": "Muitos para muitos (*:*)"}
    rot_dir = {"unica_destino_para_origem": "Única (destino filtra origem)",
               "unica_dimensao_para_fato": "Única (dimensão filtra fato)",
               "unica_origem_para_destino": "Única (origem filtra destino)",
               "nenhuma_automatica": "Nenhuma automática (muitos para muitos)"}
    cards = []
    for tnome, meta in tabelas.items():
        pk = meta.get("pk") or []
        pk = [pk] if isinstance(pk, str) else list(pk)
        uniques = [list(u) for u in meta.get("uniques") or []]
        tipos = meta.get("tipos") or {}
        medidas = meta.get("medidas") or {}
        linhas_col = []
        for c in meta.get("colunas", []):
            selos = []
            if c in pk:
                selos.append("<b>PK</b>")
            if any(c in u for u in uniques):
                selos.append("<b>UNIQUE</b>")
            if c in medidas:
                selos.append(f"medida ({esc(medidas[c])})")
            linhas_col.append(
                f"<li><code>{esc(c)}</code> <small>{esc(tipos.get(c, 'tipo não registrado'))}</small>"
                + (" " + " ".join(selos) if selos else "") + "</li>")
        cards.append(
            f'<article class="card" data-search="{html.escape((tnome + " " + " ".join(meta.get("colunas", []))).lower(), quote=True)}">'
            f'<h2>{esc(tnome)} <small>{int(meta.get("linhas", 0)):,} linhas</small></h2>'
            f'<p>Gold: <code>{esc(schema_gold)}.{esc(tnome)}</code> · '
            f'derivada de <code>{esc(meta.get("origem", ""))}</code></p>'
            + (f'<p>Chave primária publicada: <code>{esc(", ".join(pk))}</code></p>'
               if pk else '<p><b>Sem PK publicada</b> (ver constraints não publicadas).</p>')
            + f"<ul>{''.join(linhas_col)}</ul></article>"
        )
    linhas_rel = "".join(
        "<tr>" + "".join(f"<td>{v}</td>" for v in (
            f"<code>{esc(r.get('fato'))}[{esc(', '.join(r.get('colunas_fato') or [r.get('coluna_fato') or '']))}]</code>",
            f"<code>{esc(r.get('dim'))}[{esc(', '.join(r.get('colunas_dim') or [r.get('coluna_dim') or '']))}]</code>",
            esc(rot_card.get(r.get("cardinalidade"), r.get("cardinalidade") or "—")),
            esc(rot_dir.get(r.get("direcao_filtro"), r.get("direcao_filtro") or "—")),
            ("Sim" if r.get("ativa", True) else
             f"Não — {esc(r.get('motivo_inativa') or 'inativa')}"),
            esc(r.get("papel") or ""),
            (f"{int(r.get('orfaos') or 0):,} órfã(s), "
             f"{int(r.get('chaves_nulas') or 0):,} nula(s)").replace(",", "."),
            ("FK real no banco: <code>" + esc(r.get("constraint")) + "</code>"
             if r.get("constraint_publicada")
             else "Sem FK real: " + esc(r.get("motivo_constraint") or "não criada")),
        )) + "</tr>"
        for r in relacoes
    ) or '<tr><td colspan="8">Nenhuma relação entre as tabelas selecionadas foi identificada.</td></tr>'
    secao_fora = ""
    if nao_publicadas or constraints_fora:
        itens = "".join(
            f"<li><code>{esc(r.get('fato'))}.{esc(', '.join(r.get('colunas_fato') or [r.get('coluna_fato') or '']))}</code>"
            f" → <code>{esc(r.get('dim'))}.{esc(', '.join(r.get('colunas_dim') or [r.get('coluna_dim') or '']))}</code>: "
            f"{esc(r.get('motivo'))}</li>" for r in nao_publicadas)
        itens += "".join(
            f"<li>{esc(c.get('tipo'))} de <code>{esc(c.get('tabela'))}"
            f"({esc(', '.join(c.get('colunas') or []))})</code>: {esc(c.get('motivo'))}</li>"
            for c in constraints_fora)
        secao_fora = (f"<section><h2>Não publicado (registrado, não escondido)</h2>"
                      f"<ul>{itens}</ul></section>")
    if catalogo is not None:
        avisos = "".join(f"<li>{esc(a)}</li>" for a in catalogo.get("avisos") or [])
        secao_dax = f"""<section><h2>Medidas DAX deste modelo</h2>
<p>{catalogo['oficiais']} medida(s) oficial(is) geradas só das tabelas/colunas publicadas
{f"e {catalogo['sugestoes']} sugestão(ões) a confirmar" if catalogo['sugestoes'] else ""},
nos arquivos <code>{esc(nome)}_dicionario_dax.md</code> e <code>{esc(nome)}_medidas.dax</code>,
na mesma pasta deste guia. Medida não-aditiva (média, percentual, estoque/saldo) nunca
ganha soma oficial; sem calendário publicado, nenhuma medida de tempo é oficial.</p>
{f"<ul>{avisos}</ul>" if avisos else ""}</section>"""
    else:
        secao_dax = ("<section><h2>Medidas DAX</h2><p>Sem tabelas Gold "
                     "publicadas nesta execução: nenhum DAX foi gerado.</p></section>")
    pasta_modelo = html.escape(str(contexto.get("_pasta_modelo") or "02_gold/modelo"))
    pagina = f'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Guia de modelagem — {esc(nome)}</title>
<style>body{{font:16px system-ui;background:#f3f6fa;color:#182536;margin:0}}header{{background:#193b63;color:white;padding:28px max(5vw,20px)}}main{{max-width:1200px;margin:24px auto;padding:0 20px}}section,.card{{background:white;border:1px solid #d9e2ec;border-radius:12px;padding:20px;margin:16px 0}}.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px}}.card{{margin:0}}h1,h2{{margin-top:0}}small{{color:#53657a}}code{{background:#edf2f7;padding:2px 5px;border-radius:4px}}li{{margin:6px 0}}table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;padding:10px;border-bottom:1px solid #e1e7ef;vertical-align:top}}input{{padding:10px;width:min(100%,420px);border:1px solid #aab8c8;border-radius:8px}}.passos{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}}.passos div{{background:#edf4fb;padding:14px;border-radius:8px}}</style></head>
<body><header><h1>Guia de modelagem de dados</h1><p>{esc(nome)} · modelo relacional · schema Gold <code>{esc(schema_gold)}</code></p></header><main>
<section><h2>Como interpretar</h2><p>Este projeto mantém as entidades e relações do banco, com PK/FK/UNIQUE/índices reais no schema Gold quando os dados permitem. Critério desta execução: {esc(gold.get('motivo_modelagem') or 'modelo relacional selecionado na configuração')} Use este guia para decidir a modelagem necessária para cada análise.</p></section>
<section><h2>Tabelas Gold (schema {esc(schema_gold)})</h2><label for="filtro">Filtrar tabela ou coluna:</label><br><input id="filtro" type="search" placeholder="Ex.: categoria, unidade, data"></section>
<div class="grid">{''.join(cards)}</div>
<section><h2>Relações publicadas</h2><p>Cardinalidade, direção, ativa/inativa e órfãs foram calculados dos dados publicados. FK composta é uma relação só, com todas as colunas; role-playing (duas ligações para a mesma tabela) e auto-relacionamento aparecem distinguíveis pelo papel.</p><table><caption>Relações entre as tabelas</caption><thead><tr><th scope="col">Origem (lado muitos)</th><th scope="col">Destino (lado um)</th><th scope="col">Cardinalidade</th><th scope="col">Direção do filtro</th><th scope="col">Ativa</th><th scope="col">Papel</th><th scope="col">Órfãs/nulas</th><th scope="col">Constraint no banco</th></tr></thead><tbody>{linhas_rel}</tbody></table></section>
{secao_fora}
{secao_dax}
<section><h2>Como levar os dados ao Power BI</h2><p><b>Local dos Parquets publicados:</b> <code id="caminho-modelo">{pasta_modelo}</code> <button id="copiar-caminho" type="button">Copiar caminho</button></p><ol><li>No Power BI Desktop, escolha <b>Obter dados</b> e conecte ao PostgreSQL analítico, schema <code>{esc(schema_gold)}</code> — as FK reais trazem as relações; se usar Parquet, importe os arquivos da pasta correspondente a cada tabela acima e crie as relações da tabela de relações.</li><li>Confira cada relação com a cardinalidade, direção e ativa/inativa da tabela acima. Relação inativa (role-playing) é ativada na medida com <b>USERELATIONSHIP</b>; auto-relacionamento exige tabela duplicada ou ponte.</li><li>Não force muitos-para-um onde o guia diz muitos-para-muitos, nem filtro bidirecional sem regra explícita: total ambíguo nasce aí.</li><li>Crie as medidas do arquivo <code>{esc(nome)}_medidas.dax</code>, confira os totais com a planilha executiva e publique depois das validações.</li></ol></section>
<section><h2>Quando criar uma camada dimensional</h2><p>Para relatórios recorrentes com eventos mensuráveis (acontecimentos com números) e atributos de contexto estáveis (categoria, unidade, calendário), modele fatos e dimensões explicitamente e documente o grão. Para exploração operacional ou entidades com relações específicas, mantenha o modelo relacional. A decisão depende das perguntas e das regras de negócio; este guia não transforma tabelas em fatos ou dimensões por nome.</p></section>
<section><h2>Hierarquias e segurança (RLS/OLS)</h2>{_secao_hierarquia_seguranca_relacional(contexto, gold)}</section>
<section><h2>Origem e rastreabilidade</h2><p>As tabelas foram derivadas da Silver analítica. A conexão de origem continua somente leitura. Consulte a planilha de governança desta execução para regras, validações e reconciliação.</p></section>
</main><script>const q=document.querySelector('#filtro');q.addEventListener('input',()=>{{const termo=q.value.toLocaleLowerCase('pt-BR');document.querySelectorAll('.card').forEach(c=>c.hidden=!c.dataset.search.includes(termo));}});document.querySelector('#copiar-caminho').addEventListener('click',async()=>{{const b=document.querySelector('#copiar-caminho');try{{await navigator.clipboard.writeText(document.querySelector('#caminho-modelo').textContent);b.textContent='Copiado';}}catch{{b.textContent='Selecione e copie o caminho';}}}});</script></body></html>'''
    Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    Path(caminho).write_text(pagina, encoding="utf-8")
    return caminho

MODELO_HTML = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITULO__</title>
<style>
  :root {
    --navy: #1F3864; --azul: #4472C4; --azul-claro: #D9E1F2; --teal: #2E7D7A;
    --verde: #2E7D32; --ambar: #8A5A00; --vermelho: #C00000;
    --fundo: #F5F7FA; --cartao: #FFFFFF; --texto: #1F2937; --suave: #5F6B7A; --borda: #D9DEE5;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: "Segoe UI", system-ui, -apple-system, Roboto, Arial, sans-serif;
         background: var(--fundo); color: var(--texto); font-size: 14px; }
  header { background: var(--navy); color: #fff; padding: 14px 20px; }
  header h1 { margin: 0; font-size: 20px; }
  header p { margin: 4px 0 0; opacity: .85; font-size: 13px; }
  nav { display: flex; gap: 4px; padding: 0 16px; background: #fff; border-bottom: 1px solid var(--borda);
        overflow-x: auto; }
  nav button { border: 0; background: none; padding: 12px 14px; font: inherit; color: var(--suave);
               border-bottom: 3px solid transparent; cursor: pointer; white-space: nowrap; }
  nav button[aria-selected="true"] { color: var(--navy); border-bottom-color: var(--azul); font-weight: 600; }
  main { padding: 16px; }
  .aba { display: none; } .aba.ativa { display: block; }
  .barra { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
  .barra label { color: var(--suave); font-size: 13px; }
  select, .barra button, .barra input, .copiar { font: inherit; font-size: 13px; padding: 6px 10px; border: 1px solid var(--borda);
                                   border-radius: 6px; background: #fff; cursor: pointer; color: var(--texto); }
  select:hover, .barra button:hover, .copiar:hover { border-color: var(--azul); }
  .legenda { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--suave); margin: 0 0 8px; }
  .legenda i { display: inline-block; width: 12px; height: 12px; border-radius: 3px; vertical-align: -2px; margin-right: 4px; }
  .palco { display: grid; grid-template-columns: minmax(0, 1fr) 320px; gap: 12px; }
  @media (max-width: 900px) { .palco { grid-template-columns: 1fr; } }
  .tela { position: relative; height: 640px; background: #fff; border: 1px solid var(--borda); border-radius: 10px;
          overflow: hidden; touch-action: none; cursor: grab;
          background-image: radial-gradient(#E6E9EE 1px, transparent 1px); background-size: 18px 18px; }
  .tela.arrastando { cursor: grabbing; }
  svg { width: 100%; height: 100%; display: block; user-select: none; }
  .card { cursor: pointer; }
  .card .corpo { fill: #fff; stroke: #B8C0CC; }
  .card.sel .corpo { stroke: var(--azul); stroke-width: 2.5; }
  .card text { font-size: 12px; fill: var(--texto); pointer-events: none; }
  .card .tit { font-weight: 600; fill: #fff; font-size: 13px; }
  .card .sub { fill: #fff; opacity: .9; font-size: 11px; }
  .card .ico { fill: var(--suave); font-size: 10px; }
  .card .forte { font-weight: 600; }
  .apagado { opacity: .18; }
  .rel path.linha { fill: none; stroke-width: 2.2; }
  .rel path.toque { fill: none; stroke: transparent; stroke-width: 14; cursor: pointer; }
  .rel text { font-size: 13px; font-weight: 700; }
  .rel.sel path.linha { stroke-width: 4; }
  .lado { background: #fff; border: 1px solid var(--borda); border-radius: 10px; padding: 14px; height: 640px; overflow: auto; }
  .lado h2 { font-size: 15px; margin: 0 0 6px; color: var(--navy); }
  .lado h3 { font-size: 13px; margin: 14px 0 6px; color: var(--navy); }
  .lado p, .lado li { font-size: 13px; line-height: 1.45; }
  .lado ul { padding-left: 18px; margin: 4px 0; }
  .selo { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 10px; color: #fff; font-weight: 600; }
  .ok { background: var(--verde); } .aviso { background: var(--ambar); } .erro { background: var(--vermelho); }
  .guia { max-width: 980px; }
  .passo { background: #fff; border: 1px solid var(--borda); border-radius: 10px; padding: 14px 16px; margin-bottom: 12px; }
  .passo h2 { font-size: 16px; margin: 0 0 8px; color: var(--navy); display: flex; gap: 10px; align-items: center; }
  .passo h2 input { width: 18px; height: 18px; }
  .passo.feito { border-left: 5px solid var(--verde); }
  .passo.feito h2 { color: var(--verde); }
  .cliques { margin: 6px 0; padding-left: 20px; } .cliques li { margin: 3px 0; line-height: 1.5; }
  kbd, .botao-pbi { background: #EEF2F8; border: 1px solid #C9D3E3; border-radius: 4px; padding: 1px 6px; font-size: 12.5px;
                    font-family: inherit; font-weight: 600; color: var(--navy); white-space: nowrap; }
  code, pre { font-family: Consolas, "Cascadia Mono", monospace; font-size: 12.5px; }
  pre { background: #F3F5F9; border: 1px solid var(--borda); border-radius: 6px; padding: 10px; overflow-x: auto; margin: 6px 0; }
  table { border-collapse: collapse; width: 100%; font-size: 13px; margin: 6px 0; }
  th { background: var(--navy); color: #fff; text-align: left; padding: 6px 8px; font-weight: 600; }
  td { border-bottom: 1px solid var(--borda); padding: 6px 8px; vertical-align: top; }
  tr:nth-child(even) td { background: #F7F9FC; }
  .nota { color: var(--suave); font-size: 12.5px; }
  .dica { background: #FFF8E6; border-left: 4px solid #F0B429; padding: 8px 12px; border-radius: 4px; margin: 8px 0; font-size: 13px; }
  .linha-copiar { display: flex; gap: 6px; align-items: center; margin: 3px 0; }
  .linha-copiar code { background: #F3F5F9; padding: 4px 8px; border-radius: 4px; flex: 1; overflow-x: auto; white-space: nowrap; }
  .conceito { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }
  .conceito .passo h2 { font-size: 15px; }
  .mini { width: 100%; max-width: 380px; height: auto; display: block; margin: 4px auto 8px; }
  .mini.larga { max-width: 560px; }
  .dax-grade { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 12px; }
  .dax-card { background: #fff; border: 1px solid var(--borda); border-radius: 10px; padding: 14px 16px; }
  .dax-card h3 { margin: 0 0 4px; color: var(--navy); font-size: 15px; }
  .dax-card .familia { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .04em; color: var(--teal); }
  .dax-card.sugestao { border-left: 5px solid #F0B429; }
  .rel:hover path.linha { stroke-width: 4.5; }
  .card:focus { outline: none; } .card:focus .corpo { stroke: var(--azul); stroke-width: 2.5; }
  .rel:focus { outline: none; } .rel:focus .linha { stroke-width: 3.5; }
  button:focus-visible, select:focus-visible, input:focus-visible, a:focus-visible { outline: 2px solid var(--azul); outline-offset: 1px; }
  .pular { position: absolute; left: -9999px; top: 0; background: var(--navy); color: #fff; padding: 10px 16px; z-index: 10; }
  .pular:focus { left: 0; }
  caption { text-align: left; font-weight: 600; padding: 6px 0; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  @media print {
    nav, .barra { display: none !important; }
    .aba { display: block !important; page-break-before: always; }
    .aba:first-of-type { page-break-before: avoid; }
    .tela, .lado { height: auto; min-height: 480px; }
    body { background: #fff; }
  }
</style>
</head>
<body>
<a class="pular" href="#conteudo">Pular para o conteúdo</a>
<header>
  <h1 id="titulo"></h1>
  <p id="subtitulo"></p>
</header>
<nav role="tablist" aria-label="Seções do modelo">
  <button role="tab" id="tab-desenho" aria-controls="desenho" aria-selected="true" data-aba="desenho">Desenho</button>
  <button role="tab" id="tab-pbi" aria-controls="pbi" aria-selected="false" tabindex="-1" data-aba="pbi">Como montar no Power BI</button>
  <button role="tab" id="tab-dax" aria-controls="dax" aria-selected="false" tabindex="-1" data-aba="dax">Dicionário DAX</button>
  <button role="tab" id="tab-entenda" aria-controls="entenda" aria-selected="false" tabindex="-1" data-aba="entenda">Entenda o modelo</button>
</nav>
<main id="conteudo" tabindex="-1">
  <section class="aba ativa" id="desenho" role="tabpanel" aria-labelledby="tab-desenho" tabindex="0">
    <div class="barra">
      <label for="estrela">Mostrar:</label>
      <select id="estrela"></select>
      <button type="button" id="organizar">Organizar de novo</button>
      <button type="button" id="ajustar">Caber na tela</button>
      <button type="button" id="zoom-menos" aria-label="Diminuir zoom">−</button>
      <button type="button" id="zoom-mais" aria-label="Aumentar zoom">+</button>
      <label for="busca">Buscar:</label>
      <input id="busca" type="search" placeholder="tabela ou coluna, ex.: categoria" aria-label="Buscar tabela ou coluna">
      <span class="nota" id="busca-resultado" role="status"></span>
      <span class="nota">Arraste as tabelas · roda do mouse = zoom · arraste o fundo = mover · clique numa tabela ou linha</span>
    </div>
    <div class="legenda">
      <span><i style="background:var(--navy)"></i>Fato (o que se mede)</span>
      <span><i style="background:var(--azul)"></i>Dimensão (o que descreve)</span>
      <span><i style="background:var(--teal)"></i>Calendário</span>
      <span>🔑 chave · 🔗 liga na dimensão · Σ medida · 🔒 dado pessoal · ◇ chave degenerada (identifica o pai, sem ligar fato em fato)</span>
      <span><b style="color:var(--suave)">┄┄</b> relação inativa (data de papel/herdada: usar USERELATIONSHIP)</span>
      <span><b style="color:var(--verde)">━</b> todas ligadas <b style="color:var(--ambar)">━</b> menos de 5% sem par <b style="color:var(--vermelho)">━</b> 5% ou mais sem par</span>
    </div>
    <div class="palco">
      <div class="tela" id="tela"><svg id="svg" role="img" aria-label="Desenho do star schema. Use Tab para percorrer tabelas e relações; Enter destaca as ligações."><g id="mundo"><g id="linhas"></g><g id="cartoes"></g></g></svg></div>
      <aside class="lado" id="lado" aria-live="polite" aria-label="Detalhe da seleção"></aside>
    </div>
  </section>
  <section class="aba guia" id="pbi" role="tabpanel" aria-labelledby="tab-pbi" tabindex="0"></section>
  <section class="aba guia" id="dax" role="tabpanel" aria-labelledby="tab-dax" tabindex="0"></section>
  <section class="aba guia" id="entenda" role="tabpanel" aria-labelledby="tab-entenda" tabindex="0"></section>
</main>
<script>
const D = __DADOS__;
const fmt = n => Number(n).toLocaleString("pt-BR");
const pct = p => (p * 100).toLocaleString("pt-BR", {maximumFractionDigits: 1}) + "%";
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const COR = {fato: "#1F3864", dimensao: "#4472C4", calendario: "#2E7D7A"};
const COR_REL = {ok: "#2E7D32", aviso: "#8A5A00", erro: "#C00000"};
const TIPO = {fato: "Fato", dimensao: "Dimensão", calendario: "Calendário"};
const LARG = 250, CAB = 40, LIN = 21, MAX_COL = 12;
const fatos = D.tabelas.filter(t => t.tipo === "fato");
const porNome = Object.fromEntries(D.tabelas.map(t => [t.nome, t]));

document.getElementById("titulo").textContent = `Star schema — ${D.projeto}`;
document.getElementById("subtitulo").textContent =
  `${fatos.length} fato(s) e ${D.tabelas.length - fatos.length} dimensão(ões) · ${D.relacoes.length} relação(ões)` +
  (D.descricao ? ` · ${D.descricao}` : "");

// ------------------------------------------------------------------ abas
const abasNav = [...document.querySelectorAll('nav [role="tab"]')];
function ativarAba(b, focar) {
  abasNav.forEach(x => { x.setAttribute("aria-selected", String(x === b)); x.tabIndex = x === b ? 0 : -1; });
  document.querySelectorAll(".aba").forEach(a => a.classList.toggle("ativa", a.id === b.dataset.aba));
  if (b.dataset.aba === "desenho") caber();
  if (focar) b.focus();
}
abasNav.forEach((b, i) => {
  b.addEventListener("click", () => ativarAba(b, false));
  b.addEventListener("keydown", e => {
    const destino = {ArrowRight: (i + 1) % abasNav.length,
                     ArrowLeft: (i - 1 + abasNav.length) % abasNav.length,
                     Home: 0, End: abasNav.length - 1}[e.key];
    if (destino === undefined) return;
    e.preventDefault();
    ativarAba(abasNav[destino], true);
  });
});

// ------------------------------------------------------------------ desenho
const icone = c => ({chave: "🔑", grao: "🔑", liga: "🔗", liga_papel: "🔗", degenerada: "◇", medida: "Σ", pessoal: "🔒"}[c.papel] || "");
const altura = t => CAB + Math.min(t.colunas.length, MAX_COL) * LIN + (t.colunas.length > MAX_COL ? LIN : 0) + 6;
let pos = {}, vista = {x: 0, y: 0, k: 1}, selecionada = null, relSel = null, visiveis = [];

const sel = document.getElementById("estrela");
sel.innerHTML = (fatos.length > 1 ? `<option value="">Todas as estrelas (constelação: ${fatos.length} fatos)</option>` : "") +
  fatos.map(f => `<option value="${esc(f.nome)}">★ ${esc(f.nome)} e as suas dimensões</option>`).join("") +
  (fatos.length ? "" : `<option value="">Todas as tabelas</option>`);

function organizar() {
  const escolhido = sel.value;
  const fs = escolhido ? fatos.filter(f => f.nome === escolhido) : fatos;
  // Snowflake: dimensao ligada em outra dimensao (ex.: departamentos ->
  // funcionarios -> fato) entra na estrela pelo fechamento das relacoes.
  let rels = D.relacoes.filter(r => fs.some(f => f.nome === r.fato));
  let dimsUsadas = [...new Set(rels.map(r => r.dim))];
  for (let mudou = true; mudou;) {
    const novas = D.relacoes.filter(r => dimsUsadas.includes(r.fato) && !rels.includes(r));
    mudou = novas.length > 0;
    rels = [...rels, ...novas];
    dimsUsadas = [...new Set(rels.map(r => r.dim))];
  }
  const soltas = escolhido ? [] : D.tabelas.filter(t => t.tipo !== "fato" && !dimsUsadas.includes(t.nome)).map(t => t.nome);
  visiveis = [...fs.map(f => f.nome), ...dimsUsadas, ...soltas];
  pos = {};
  // 1) fatos no centro, um embaixo do outro
  const GAP_F = 70, GAP_D = 26, XC = 0, XE = -LARG - 190, XD = LARG + 190;
  let y = 0;
  fs.forEach(f => { pos[f.nome] = {x: XC, y}; y += altura(f) + GAP_F; });
  // 2) cada dimensão perto da altura média dos fatos que ela filtra (menos cruzamento de linhas)
  const alvo = d => {
    const ys = rels.filter(r => r.dim === d && pos[r.fato]).map(r => pos[r.fato].y + altura(porNome[r.fato]) / 2);
    return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : y;
  };
  const ordem = [...dimsUsadas, ...soltas].map(n => ({n, alvo: alvo(n), h: altura(porNome[n])})).sort((a, b) => a.alvo - b.alvo);
  const fundo = {e: -Infinity, d: -Infinity}, carga = {e: 0, d: 0};
  ordem.forEach((o, i) => {
    const lado = fs.length <= 1 ? (i % 2 ? "d" : "e") : (carga.e <= carga.d ? "e" : "d");
    const yy = Math.max(o.alvo - o.h / 2, fundo[lado] + GAP_D);
    pos[o.n] = {x: lado === "e" ? XE : XD, y: yy};
    fundo[lado] = yy + o.h; carga[lado] += o.h;
  });
  // 3) centraliza os fatos na altura das colunas de dimensões
  const altDims = Math.max(...["e", "d"].map(l => fundo[l]).filter(Number.isFinite), 0);
  const altFatos = y - GAP_F;
  if (altDims > altFatos) fs.forEach(f => pos[f.nome].y += (altDims - altFatos) / 2);
  desenhar();
  caber();
}

function pontoColuna(t, coluna, lado) {
  const p = pos[t.nome];
  let i = t.colunas.findIndex(c => c.nome === coluna);
  if (i < 0 || i >= MAX_COL) i = Math.min(Math.max(i, 0), MAX_COL - 1);
  return {x: p.x + (lado === "d" ? LARG : 0), y: p.y + CAB + i * LIN + LIN / 2};
}

function desenhar() {
  const gL = document.getElementById("linhas"), gC = document.getElementById("cartoes");
  const foco = document.activeElement;
  const focoTabela = foco && foco.dataset ? foco.dataset.tabela : null;
  const focoRel = foco && foco.dataset ? foco.dataset.rel : null;
  const destaque = selecionada ? new Set([selecionada, ...D.relacoes.filter(r => r.fato === selecionada || r.dim === selecionada)
    .flatMap(r => [r.fato, r.dim])]) : null;
  gL.innerHTML = D.relacoes.filter(r => visiveis.includes(r.fato) && visiveis.includes(r.dim)).map((r, i) => {
    const f = porNome[r.fato], d = porNome[r.dim];
    const dimEsq = pos[d.nome].x < pos[f.nome].x;
    const a = pontoColuna(d, r.col_dim, dimEsq ? "d" : "e");
    const b = pontoColuna(f, r.col_fato, dimEsq ? "e" : "d");
    const dx = (b.x - a.x) / 2;
    const caminho = `M${a.x},${a.y} C${a.x + dx},${a.y} ${b.x - dx},${b.y} ${b.x},${b.y}`;
    const cor = COR_REL[r.situacao];
    const apagada = (destaque && !(r.fato === selecionada || r.dim === selecionada)) || (relSel !== null && relSel !== D.relacoes.indexOf(r));
    const s1 = dimEsq ? 8 : -16, s2 = dimEsq ? -16 : 8;
    const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2, seta = dimEsq ? "▶" : "◀";
    return `<g class="rel${relSel === D.relacoes.indexOf(r) ? " sel" : ""}${apagada ? " apagado" : ""}" data-rel="${D.relacoes.indexOf(r)}" tabindex="0" role="button" aria-label="Relação ${r.ativa === false ? "inativa " : ""}${esc(r.dim)}[${esc(r.col_dim)}] um para muitos ${esc(r.fato)}[${esc(r.col_fato)}]. Enter para ver o detalhe.">
      <path class="linha" d="${caminho}" stroke="${cor}"${r.ativa === false ? ' stroke-dasharray="7 5"' : ""}/><path class="toque" d="${caminho}"/>
      <text x="${a.x + s1}" y="${a.y - 6}" fill="${cor}">1</text>
      <text x="${b.x + s2}" y="${b.y - 6}" fill="${cor}">*</text>
      <text x="${mx - 6}" y="${my + 5}" fill="${cor}" style="font-size:12px">${seta}</text></g>`;
  }).join("");
  gC.innerHTML = visiveis.map(n => {
    const t = porNome[n], p = pos[n], h = altura(t);
    const linhas = t.colunas.slice(0, MAX_COL).map((c, i) => {
      const yy = p.y + CAB + i * LIN;
      const forte = ["chave", "grao", "liga"].includes(c.papel) ? " forte" : "";
      return `<rect x="${p.x + 1}" y="${yy}" width="${LARG - 2}" height="${LIN}" fill="${i % 2 ? "#F7F9FC" : "#fff"}"/>
        <text class="ico" x="${p.x + 8}" y="${yy + 15}">${c.icone}</text>
        <text class="${forte}" x="${p.x + 40}" y="${yy + 15}">${esc(c.nome)}</text>
        <text x="${p.x + LARG - 10}" y="${yy + 15}" text-anchor="end">${icone(c)}</text>`;
    }).join("");
    const mais = t.colunas.length > MAX_COL ? `<text class="ico" x="${p.x + 10}" y="${p.y + CAB + MAX_COL * LIN + 15}">+ ${t.colunas.length - MAX_COL} colunas (veja ao lado)</text>` : "";
    const sub = t.tipo === "fato" ? `${fmt(t.linhas)} linhas` : (t.tipo === "calendario" ? `${fmt(t.linhas)} dias` : `${fmt(t.linhas)} + "Não informado"`);
    return `<g class="card${selecionada === n ? " sel" : ""}${destaque && !destaque.has(n) ? " apagado" : ""}" data-tabela="${esc(n)}" tabindex="0" role="button" aria-label="Tabela ${esc(n)}, ${TIPO[t.tipo]}, ${esc(sub)}. Enter para destacar as ligações.">
      <rect class="corpo" x="${p.x}" y="${p.y}" width="${LARG}" height="${h}" rx="8"/>
      <path d="M${p.x},${p.y + 8} Q${p.x},${p.y} ${p.x + 8},${p.y} H${p.x + LARG - 8} Q${p.x + LARG},${p.y} ${p.x + LARG},${p.y + 8} V${p.y + CAB} H${p.x} Z" fill="${COR[t.tipo]}"/>
      <text class="tit" x="${p.x + 10}" y="${p.y + 17}">${t.tipo === "fato" ? "★ " : ""}${esc(n)}</text>
      <text class="sub" x="${p.x + 10}" y="${p.y + 33}">${TIPO[t.tipo]} · ${sub}</text>
      ${linhas}${mais}</g>`;
  }).join("");
  aplicarVista();
  painelLateral();
  if (focoTabela) { const el = gC.querySelector(`[data-tabela="${CSS.escape(focoTabela)}"]`); if (el) el.focus(); }
  else if (focoRel !== null && focoRel !== undefined) { const el = gL.querySelector(`[data-rel="${focoRel}"]`); if (el) el.focus(); }
}

function painelLateral() {
  const lado = document.getElementById("lado");
  if (relSel !== null) {
    const r = D.relacoes[relSel];
    lado.innerHTML = `<h2>Relação${r.ativa === false ? " inativa" : ""}</h2>
      <p><b>${esc(r.dim)}[${esc((r.colunas_dim || [r.col_dim]).join(", "))}]</b> 1 ──▶ * <b>${esc(r.fato)}[${esc((r.colunas_fato || [r.col_fato]).join(", "))}]</b></p>
      <ul><li><b>Cardinalidade:</b> ${{muitos_para_um: "Muitos para um (*:1): cada linha do fato aponta para UMA linha da dimensão.", um_para_um: "Um para um (1:1).", um_para_muitos: "Um para muitos (1:*).", muitos_para_muitos: "Muitos para muitos (*:*): exige ponte ou regra explícita."}[r.cardinalidade] || "Muitos para um (*:1)."}</li>
      <li><b>Direção do filtro:</b> ${r.direcao_filtro === "nenhuma_automatica" ? "Nenhuma automática (muitos para muitos): não ligue filtro bidirecional sem regra declarada." : "Única (a dimensão filtra o fato, a seta)."}</li>
      <li><b>Ativa no Power BI:</b> ${r.ativa === false ? "não — crie a relação e desmarque \"Tornar esta relação ativa\"; a medida usa USERELATIONSHIP (passo das relações)." : "sim."}</li>
      ${r.fato_pai ? `<li><b>Origem:</b> dimensão conformada herdada do fato pai <b>${esc(r.fato_pai)}</b> pela chave degenerada do filho.</li>` : ""}
      ${r.papel ? `<li><b>Papel da ligação:</b> ${esc(r.papel)}</li>` : ""}
      <li><b>Linhas do fato sem par:</b> ${fmt(r.sem_par)} (${pct(r.pct)}) <span class="selo ${r.situacao}">${{ok: "todas ligadas", aviso: "poucas sem par", erro: "revisar a fonte"}[r.situacao]}</span></li></ul>
      ${r.instrucao ? `<div class="dica">${esc(r.instrucao)}</div>` : ""}
      <p class="nota">${r.col_dim === "data" ? "Linha sem par aqui = data fora do calendário." : "Linha sem par vai para a linha −1 \"Não informado\" da dimensão: continua no total, nada some."}</p>`;
    return;
  }
  if (!selecionada) {
    lado.innerHTML = `<h2>Como ler o desenho</h2>
      <ul><li><b>No centro</b>, os fatos (★): cada linha é um acontecimento com números (um acontecimento registrado).</li>
      <li><b>Em volta</b>, as dimensões: quem, o quê, onde, quando. Elas <b>filtram</b> o fato.</li>
      <li>Cada linha liga a <b>chave 🔑</b> da dimensão (lado <b>1</b>) à coluna <b>🔗</b> do fato (lado <b>*</b>). A seta mostra para onde o filtro anda.</li>
      <li>${fatos.length > 1 ? `Este projeto tem <b>${fatos.length} fatos</b>: é uma <b>constelação</b>, várias estrelas que dividem dimensões. Use <b>Mostrar</b> para ver uma estrela por vez.` : "Uma estrela: um fato e as suas dimensões."}</li></ul>
      <p class="nota">Clique numa tabela para acender só as ligações dela. Clique de novo no fundo para limpar.</p>
      <h3>Tabelas</h3>
      <table><caption>Tabelas do modelo</caption><tr><th scope="col">Tabela</th><th scope="col">Papel</th><th scope="col">Linhas</th></tr>${D.tabelas.map(t =>
        `<tr><td>${esc(t.nome)}</td><td>${TIPO[t.tipo]}</td><td>${fmt(t.linhas)}</td></tr>`).join("")}</table>`;
    return;
  }
  const t = porNome[selecionada];
  const rels = D.relacoes.filter(r => r.fato === t.nome || r.dim === t.nome);
  const pessoais = t.colunas.filter(c => c.papel === "pessoal").map(c => c.nome);
  lado.innerHTML = `<h2>${t.tipo === "fato" ? "★ " : ""}${esc(t.nome)}</h2>
    <p><span class="selo" style="background:${COR[t.tipo]}">${TIPO[t.tipo]}</span> ${fmt(t.linhas)} ${t.tipo === "calendario" ? "dias" : "linhas"}</p>
    <p><b>${t.tipo === "fato" ? "Uma linha é" : "Uma linha por"}:</b> ${esc(t.grao)}</p>
    ${t.medidas.length ? `<p><b>Medidas (Σ):</b> ${t.medidas.map(esc).join(", ")}</p>` : ""}
    <h3>${t.tipo === "fato" ? "Filtrado por" : "Filtra"}</h3>
    <ul>${rels.map(r => `<li>${esc(t.tipo === "fato" ? r.dim : r.fato)} <span class="selo ${r.situacao}">${r.sem_par ? fmt(r.sem_par) + " sem par" : "ok"}</span></li>`).join("") || "<li>nenhuma relação</li>"}</ul>
    ${pessoais.length ? `<div class="dica">🔒 <b>${pessoais.map(esc).join(", ")}</b> parece dado pessoal. No Power BI: botão direito → <span class="botao-pbi">Ocultar na exibição de relatório</span>.</div>` : ""}
    ${(t.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")}
    ${(t.chaves_degeneradas || []).length ? `<div class="dica">◇ <b>${t.chaves_degeneradas.map(esc).join(", ")}</b> é chave degenerada: identifica o registro do fato pai sem ligar fato em fato. Oculte a coluna e conte pais distintos com <code>DISTINCTCOUNT(${esc(t.nome)}[${esc(t.chaves_degeneradas[0])}])</code>; filtre pelas dimensões herdadas do pai.</div>` : ""}
    <h3>Colunas (${t.colunas.length})</h3>
    <table><caption>Colunas da tabela selecionada</caption><tr><th scope="col"><span class="sr">Ícone</span></th><th scope="col">Coluna</th><th scope="col">Papel</th></tr>${t.colunas.map(c => `<tr><td>${c.icone}</td><td>${esc(c.nome)}</td><td>${
      {chave: "🔑 chave", grao: "🔑 grão", liga: "🔗 liga", liga_papel: "🔗 data de papel (inativa)", degenerada: "◇ degenerada", medida: "Σ medida", pessoal: "🔒 pessoal", atributo: "descreve"}[c.papel]}</td></tr>`).join("")}</table>`;
}

// ------------------------------------------------------------------ zoom, arrastar, clicar
const svg = document.getElementById("svg"), tela = document.getElementById("tela");
function aplicarVista() { document.getElementById("mundo").setAttribute("transform", `translate(${vista.x},${vista.y}) scale(${vista.k})`); }
function caber() {
  const nomes = visiveis.filter(n => pos[n]);
  if (!nomes.length || !tela.clientWidth) return;
  const x0 = Math.min(...nomes.map(n => pos[n].x)) - 30, x1 = Math.max(...nomes.map(n => pos[n].x + LARG)) + 30;
  const y0 = Math.min(...nomes.map(n => pos[n].y)) - 30, y1 = Math.max(...nomes.map(n => pos[n].y + altura(porNome[n]))) + 30;
  const k = Math.min(tela.clientWidth / (x1 - x0), tela.clientHeight / (y1 - y0), 1.4);
  vista = {k, x: (tela.clientWidth - (x1 - x0) * k) / 2 - x0 * k, y: (tela.clientHeight - (y1 - y0) * k) / 2 - y0 * k};
  aplicarVista();
}
const noMundo = e => { const r = svg.getBoundingClientRect(); return {x: (e.clientX - r.left - vista.x) / vista.k, y: (e.clientY - r.top - vista.y) / vista.k}; };
let acao = null;
svg.addEventListener("pointerdown", e => {
  const card = e.target.closest(".card"), rel = e.target.closest(".rel");
  const m = noMundo(e);
  if (card) acao = {tipo: "card", nome: card.dataset.tabela, dx: m.x - pos[card.dataset.tabela].x, dy: m.y - pos[card.dataset.tabela].y, moveu: false};
  else if (rel) acao = {tipo: "rel", indice: Number(rel.dataset.rel)};
  else acao = {tipo: "fundo", x0: e.clientX - vista.x, y0: e.clientY - vista.y, moveu: false};
  svg.setPointerCapture(e.pointerId);
  tela.classList.add("arrastando");
});
svg.addEventListener("pointermove", e => {
  if (!acao) return;
  if (acao.tipo === "card") {
    const m = noMundo(e);
    pos[acao.nome] = {x: m.x - acao.dx, y: m.y - acao.dy}; acao.moveu = true; desenhar();
  } else if (acao.tipo === "fundo") {
    vista.x = e.clientX - acao.x0; vista.y = e.clientY - acao.y0; acao.moveu = true; aplicarVista();
  }
});
svg.addEventListener("pointerup", () => {
  if (acao && acao.tipo === "card" && !acao.moveu) { selecionada = selecionada === acao.nome ? null : acao.nome; relSel = null; desenhar(); }
  if (acao && acao.tipo === "rel") { relSel = relSel === acao.indice ? null : acao.indice; selecionada = null; desenhar(); }
  if (acao && acao.tipo === "fundo" && !acao.moveu) { selecionada = null; relSel = null; desenhar(); }
  acao = null; tela.classList.remove("arrastando");
});
svg.addEventListener("keydown", e => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const card = e.target.closest(".card"), rel = e.target.closest(".rel");
  if (!card && !rel) return;
  e.preventDefault();
  if (card) { selecionada = selecionada === card.dataset.tabela ? null : card.dataset.tabela; relSel = null; }
  else { const i = Number(rel.dataset.rel); relSel = relSel === i ? null : i; selecionada = null; }
  desenhar();
});
svg.addEventListener("wheel", e => {
  e.preventDefault();
  const r = svg.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
  const k = Math.min(Math.max(vista.k * (e.deltaY < 0 ? 1.12 : 1 / 1.12), 0.2), 3);
  vista = {k, x: px - (px - vista.x) * k / vista.k, y: py - (py - vista.y) * k / vista.k};
  aplicarVista();
}, {passive: false});
sel.addEventListener("change", () => { selecionada = null; relSel = null; organizar(); });
document.getElementById("organizar").addEventListener("click", organizar);
const zoomBotao = f => { const r = svg.getBoundingClientRect(), px = r.width / 2, py = r.height / 2;
  const k = Math.min(Math.max(vista.k * f, 0.2), 3);
  vista = {k, x: px - (px - vista.x) * k / vista.k, y: py - (py - vista.y) * k / vista.k}; aplicarVista(); };
document.getElementById("zoom-mais").addEventListener("click", () => zoomBotao(1.25));
document.getElementById("zoom-menos").addEventListener("click", () => zoomBotao(1 / 1.25));
document.getElementById("busca").addEventListener("input", e => {
  const termo = e.target.value.trim().toLocaleLowerCase("pt-BR");
  const saida = document.getElementById("busca-resultado");
  if (!termo) { selecionada = null; relSel = null; saida.textContent = ""; desenhar(); return; }
  const achada = D.tabelas.find(t => visiveis.includes(t.nome) &&
    (t.nome.toLocaleLowerCase("pt-BR").includes(termo) || t.colunas.some(c => c.nome.toLocaleLowerCase("pt-BR").includes(termo))));
  if (achada) { selecionada = achada.nome; relSel = null; saida.textContent = "→ " + achada.nome; }
  else { saida.textContent = "nada encontrado com esse nome"; }
  desenhar();
});
document.getElementById("ajustar").addEventListener("click", caber);
window.addEventListener("resize", caber);

// ------------------------------------------------------------------ como montar no Power BI
function pastaModelo() {
  // aberto com dois cliques (file://): a pasta 'modelo' fica ao lado deste arquivo
  if (location.protocol === "file:") {
    let p = decodeURIComponent(location.pathname).replace(/\/[^/]*$/, "/modelo");
    if (/^\/[A-Za-z]:/.test(p)) p = p.slice(1).replace(/\//g, "\\");
    return p;
  }
  return D.pasta_modelo;
}
const barra = pastaModelo().includes("\\") ? "\\" : "/";
const arquivos = [...fatos, ...D.tabelas.filter(t => t.tipo !== "fato")].map(t => pastaModelo() + barra + t.nome + ".parquet");
const guardar = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
const ler = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };
// Medidas básicas vêm do catálogo DAX (D.dax.basicas): mesma agregação
// oficial da aba Dicionário DAX — nota/preço/taxa/distintos/estoque
// nunca somam aqui divergindo do catálogo. Sem catálogo, nenhuma básica
// é inventada por heurística de nome.
const dax = (D.dax && D.dax.basicas) || [];const calendario = D.tabelas.some(t => t.tipo === "calendario");
const calCols = (D.tabelas.find(t => t.tipo === "calendario") || {colunas: []}).colunas.map(c => c.nome);
const calTemDesconhecido = calCols.includes("status_data");
const pessoais = D.tabelas.flatMap(t => t.colunas.filter(c => c.papel === "pessoal").map(c => `${t.nome}[${c.nome}]`));
const calInfo = D.calendario || {};
const calTetoHtml = D.modelo_sql && calendario ? `<div class="dica"><b>Intervalo do calendário:</b> ${esc(calInfo.inicio || "–")} a ${esc(calInfo.fim || "–")}. <b>Teto de data futura:</b> ${calInfo.teto_data_futura ? esc(calInfo.teto_data_futura) + " (" + esc(calInfo.origem_teto || "") + ")" : "sem teto (declarado)"}${calInfo.piso_data_passada ? " · <b>piso:</b> " + esc(calInfo.piso_data_passada) : ""}. Data fora do intervalo não estica o calendário nem some: a linha cai no membro <b>-1</b> e fica contada abaixo.</div>` +
  (calInfo.datas_fora_do_intervalo || []).map(x => `<div class="dica">⚠ <b>${esc(x.fato)}.${esc(x.coluna)}</b>: ${fmt(x.acima_do_teto)} linha(s) acima do teto${x.menor_acima_do_teto ? " (" + esc(x.menor_acima_do_teto) + " a " + esc(x.maior_acima_do_teto) + ")" : ""}${x.abaixo_do_piso ? " e " + fmt(x.abaixo_do_piso) + " abaixo do piso" : ""} caíram no -1. ${esc(x.tratamento)}</div>`).join("") : "";
const naoResumir = D.tabelas.flatMap(t => (t.medidas_dimensao || []).map(m => `${t.nome}[${m}]`));
const degeneradasHtml = D.tabelas.flatMap(t => (t.chaves_degeneradas || []).map(c => `${t.nome}[${c}]`));
const datasPapelCruas = D.tabelas.flatMap(t => (t.datas_papel || []).map(d => `${t.nome}[${d.coluna}] (use ${d.sk} inativa)`));

const passos = [
  ["Importar as tabelas (" + D.tabelas.length + " arquivos .parquet)", `
    <ol class="cliques">
      <li>Abra o <b>Power BI Desktop</b> → <span class="botao-pbi">Relatório em branco</span>.</li>
      <li>Aba <span class="botao-pbi">Página Inicial</span> → <span class="botao-pbi">Obter dados</span> → <span class="botao-pbi">Mais...</span></li>
      <li>Na caixa de busca, digite <b>Parquet</b> → selecione <span class="botao-pbi">Parquet</span> → <span class="botao-pbi">Conectar</span>.</li>
      <li>No campo <b>URL</b>, cole o caminho do primeiro arquivo (botão <b>Copiar</b> abaixo) → <span class="botao-pbi">OK</span> → <span class="botao-pbi">Carregar</span>.</li>
      <li>Repita para cada arquivo. <b>O que esperar:</b> cada tabela aparece no painel <b>Dados</b>, à direita.</li>
    </ol>
    ${arquivos.map(a => `<div class="linha-copiar"><code>${esc(a)}</code><button class="copiar" type="button" data-texto="${esc(a)}">Copiar</button></div>`).join("")}
    <div class="dica"><b>Se o Parquet recusar o caminho:</b> <span class="botao-pbi">Obter dados</span> → <span class="botao-pbi">Consulta Nula</span> → <span class="botao-pbi">Editor Avançado</span> → cole <code>let Fonte = Parquet.Document(File.Contents("CAMINHO")) in Fonte</code> trocando CAMINHO pelo arquivo → <span class="botao-pbi">Concluído</span>. Renomeie a consulta com o nome da tabela (ex.: o nome do fato deste projeto).</div>
    <div class="dica"><b>Erro comum:</b> "o arquivo não foi encontrado" = a esteira rodou de novo e trocou a pasta enquanto o Power BI lia. Feche o Power BI, rode a esteira, abra de novo. Para atualizar depois: <span class="botao-pbi">Página Inicial</span> → <span class="botao-pbi">Atualizar</span>.</div>`],
  ["Desligar a detecção automática de relações", `
    <p>O Power BI tenta adivinhar relações pelo nome da coluna e às vezes erra (liga fato com fato). Melhor criar você mesmo:</p>
    <ol class="cliques"><li><span class="botao-pbi">Arquivo</span> → <span class="botao-pbi">Opções e configurações</span> → <span class="botao-pbi">Opções</span> → <span class="botao-pbi">Carregamento de dados</span> (em ARQUIVO ATUAL).</li>
    <li>Desmarque <b>Detectar automaticamente novas relações após o carregamento dos dados</b> → <span class="botao-pbi">OK</span>.</li>
    <li>Se já carregou: <span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Gerenciar relações</span> → apague as que não estão na lista do passo 3.</li></ol>`],
  ["Criar as " + D.relacoes.length + " relações (Exibição de modelo)", `
    <ol class="cliques"><li>Barra da esquerda → terceiro ícone, <span class="botao-pbi">Exibição de modelo</span>.</li>
    <li>Arraste a <b>coluna da dimensão</b> (lado 1) e solte em cima da <b>coluna do fato</b> (lado *).</li>
    <li>Na janela que abre, confira: <b>Cardinalidade</b> = <span class="botao-pbi">Muitos para um (*:1)</span> · <b>Direção do filtro cruzado</b> = <span class="botao-pbi">Única</span> · <b>Tornar esta relação ativa</b> marcado → <span class="botao-pbi">OK</span>.</li></ol>
    <table><caption>Relacionamentos para criar no Power BI</caption><tr><th scope="col">Arraste daqui (dimensão, lado 1)</th><th scope="col">para cá (fato, lado *)</th><th scope="col">Cardinalidade</th><th scope="col">Direção</th><th scope="col">Ativa</th><th scope="col">Situação no gold</th></tr>
    ${D.relacoes.map(r => `<tr><td>${esc(r.dim)}[${esc((r.colunas_dim || [r.col_dim]).join(", "))}]</td><td>${esc(r.fato)}[${esc((r.colunas_fato || [r.col_fato]).join(", "))}]</td><td>${{muitos_para_um: "Muitos para um (*:1)", um_para_um: "Um para um (1:1)", um_para_muitos: "Um para muitos (1:*)", muitos_para_muitos: "Muitos para muitos (*:*)"}[r.cardinalidade] || "Muitos para um (*:1)"}</td><td>${r.direcao_filtro === "nenhuma_automatica" ? "Nenhuma automática" : "Única"}</td><td>${r.ativa === false ? "<b>Inativa</b> (desmarque \"Tornar esta relação ativa\")" : "Ativa"}</td><td><span class="selo ${r.situacao}">${r.sem_par ? fmt(r.sem_par) + " sem par" : "todas ligadas"}</span></td></tr>`).join("")}</table>
    ${D.relacoes.filter(r => r.ativa === false).map(r => `<div class="dica"><b>Relação inativa ${esc(r.fato)}[${esc(r.col_fato)}]:</b> ${esc(r.instrucao || "crie inativa e use USERELATIONSHIP na medida.")}</div>`).join("")}
    <div class="dica"><b>Nunca</b> ligue um fato a outro fato: fato filho filtra pelas dimensões herdadas do pai e pela chave degenerada (◇), não por relação fato→fato. Linha <b>tracejada</b> é relação inativa de propósito quando está na tabela acima como inativa (data de papel/herdada/role-playing); tracejada fora da tabela, ou aviso de <b>relação ambígua</b>, é ligação errada: confira com a tabela.</div>`],
  ["Organizar o desenho como uma estrela", `
    <ol class="cliques"><li>Na <span class="botao-pbi">Exibição de modelo</span>, arraste ${fatos.length > 1 ? "os fatos" : "o fato"} para o <b>centro</b> e as dimensões em volta (como na aba <b>Desenho</b>).</li>
    ${fatos.length > 1 ? `<li><b>Com ${fatos.length} fatos, crie uma página de layout por estrela:</b> embaixo da tela, clique no <span class="botao-pbi">+</span> (ao lado de "Todas as tabelas") → arraste o fato para a página nova → botão direito no fato → <span class="botao-pbi">Adicionar tabelas relacionadas</span>. Renomeie a página com o nome do fato.</li>` : ""}
    <li><b>O que esperar:</b> ${fatos.length > 1 ? "uma página por fato, cada uma com uma estrela limpa; a página \"Todas as tabelas\" continua com a constelação inteira." : "o fato no meio, as linhas saindo como raios."}</li></ol>`],
  ...(calendario ? [[calTemDesconhecido ? "Calendário: ordenar os meses (não marcar como tabela de datas)" : "Marcar o calendário como tabela de datas", `
    ${calTemDesconhecido ? `<div class="dica"><b>Não</b> marque esta dim_calendario como tabela de datas: ela tem a linha <b>-1 "Não informado"</b> com <b>data vazia</b>, e a validação do Power BI exige datas únicas, contínuas e sem vazio — vai recusar. A relação por <b>sk_tempo</b> já filtra o fato; nas análises temporais, filtre <b>status_data = Valida</b> para a linha -1 não entrar.</div>` : `<ol class="cliques"><li>No painel <b>Dados</b>, clique em <b>dim_calendario</b> → aba <span class="botao-pbi">Ferramentas de tabela</span> → <span class="botao-pbi">Marcar como tabela de datas</span> → escolha a coluna <b>data</b> → <span class="botao-pbi">OK</span>.</li></ol>`}
    <ol class="cliques">
    ${calCols.includes("nome_mes") ? `<li>Clique na coluna <b>nome_mes</b> → <span class="botao-pbi">Ferramentas de coluna</span> → <span class="botao-pbi">Classificar por coluna</span> → <b>mes</b>.${calCols.includes("nome_dia_semana") ? ` Faça o mesmo com <b>nome_dia_semana</b> → <b>${calCols.includes("dia_semana_numero") ? "dia_semana_numero" : "dia_semana_num"}</b>.` : ""}</li>` : ""}
    <li><b>Por quê:</b> sem isso, os meses aparecem em ordem alfabética (abril, agosto, dezembro...)${calTemDesconhecido ? "." : " e as funções de tempo do DAX (acumulado no ano, mês anterior) não funcionam."}</li></ol>
    ${calTetoHtml}`]] : []),
  ["Esconder o que o leitor não precisa ver", `
    <ol class="cliques"><li>Em cada fato, botão direito nas colunas <b>sk_...</b>${calendario ? " e <b>data</b>" : ""} → <span class="botao-pbi">Ocultar na exibição de relatório</span>. Quem monta o gráfico usa as colunas da <b>dimensão</b> (ex.: o nome da categoria), nunca o número da chave.</li>
    ${pessoais.length ? `<li>🔒 Dados pessoais, oculte também: <b>${pessoais.map(esc).join(", ")}</b>.</li>` : ""}
    ${naoResumir.length ? `<li>⚠ <b>Medida morando em dimensão</b> — clique na coluna → <span class="botao-pbi">Ferramentas de coluna</span> → <b>Resumir por</b> → <span class="botao-pbi">Não resumir</span>: <b>${naoResumir.map(esc).join(", ")}</b>. Somar direto repete o valor por linha do fato e infla o total.</li>` : ""}
    ${degeneradasHtml.length ? `<li>◇ <b>Chave degenerada</b> (identifica o fato pai): oculte <b>${degeneradasHtml.map(esc).join(", ")}</b> e conte pais distintos com medida <code>DISTINCTCOUNT</code>. Nunca ligue fato em fato.</li>` : ""}
    ${datasPapelCruas.length ? `<li>📅 <b>Data crua de papel</b>: oculte <b>${datasPapelCruas.map(esc).join(", ")}</b>; quem filtra é o <b>sk_tempo_...</b> inativo via USERELATIONSHIP.</li>` : ""}
    <li>As colunas numéricas dos fatos: <b>não</b> arraste direto para os gráficos. Use as medidas do passo seguinte.</li></ol>`],
  ["Criar as medidas DAX básicas", `
    <ol class="cliques"><li>No painel <b>Dados</b>, clique no fato → aba <span class="botao-pbi">Ferramentas de tabela</span> → <span class="botao-pbi">Nova medida</span> → cole uma linha → <kbd>Enter</kbd>.</li></ol>
    <pre>${dax.map(esc).join("\n")}</pre>
    <p class="nota"><b>Por que nem tudo soma?</b> Some o que faz sentido somar (dinheiro, quantidade). Nota, NPS, preço e taxa usam <b>média</b> (somar 3 notas 5 dá 15, que não é nota de nada); estoque/saldo usa o <b>último valor</b> no tempo; distintos/percentual sem base não viram medida oficial — a linha de sugestão explica o que declarar. Estas básicas são as mesmas do catálogo DAX ao lado.</p>
    <button class="copiar" type="button" data-texto="${esc(dax.join("\n"))}">Copiar todas</button>
    <p class="nota">O catálogo completo de medidas deste projeto está na aba <b>Dicionário DAX</b> desta página (busca, filtro por família e copiar com um clique) e nos arquivos <b>${esc(D.projeto)}_dicionario_dax.md</b> e <b>${esc(D.projeto)}_medidas.dax</b>, na mesma pasta deste desenho.</p>`],
  ...(D.modelo_sql ? [["Hierarquias e segurança (RLS/OLS)", `
    <p class="nota">O mesmo conteúdo está no artefato <b>${esc(D.projeto)}_hierarquias_seguranca.md</b>, na mesma pasta deste desenho. Hierarquia e papel só existem dentro do Power BI publicado: Excel, HTML e Parquet desta execução contêm <b>todos</b> os dados.</p>
    <h3>Hierarquias de navegação</h3>
    ${(D.hierarquias || []).length ? `<ol class="cliques"><li><span class="botao-pbi">Exibição de modelo</span> → botão direito na tabela → <span class="botao-pbi">Nova hierarquia</span> → renomeie → arraste as colunas na ordem (do geral ao detalhe).</li></ol>
    <table><caption>Hierarquias declaradas</caption><tr><th scope="col">Hierarquia</th><th scope="col">Tabela</th><th scope="col">Níveis</th></tr>
    ${D.hierarquias.map(h => `<tr><td>${esc(h.nome)}${h.descricao ? " — " + esc(h.descricao) : ""}</td><td>${esc(h.tabela)}</td><td>${h.niveis.map(n => esc(h.tabela) + "[" + esc(n) + "]").join(" → ")}</td></tr>`).join("")}</table>`
    : `<div class="dica"><b>Nenhuma hierarquia declarada neste projeto.</b> Quem montar o Power BI decide a navegação do zero; nada foi gerado em silêncio. Para declarar: <code>hierarquias:</code> no banco em <code>config/bancos.yaml</code> (exemplo no artefato .md).</div>`}
    <h3>Segurança de linha/coluna (RLS/OLS)</h3>
    ${(D.seguranca || []).length ? `<ol class="cliques"><li><span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Gerenciar funções</span> → <span class="botao-pbi">Criar</span> → nome do papel → selecione a tabela do filtro → cole a expressão DAX.</li>
    <li>Confira com <span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Exibir como</span> antes de publicar; atribua pessoas/grupos ao papel no serviço do Power BI.</li></ol>
    ${D.seguranca.map(p => `<p><b>Papel ${esc(p.nome)}</b>${p.descricao ? " — " + esc(p.descricao) : ""}</p>` +
      p.filtros.map(f => `<p class="nota">Filtro em ${esc(f.tabela)} (${esc(f.descricao)}):</p><pre>${esc(f.expressao_dax)}</pre>`).join("") +
      (p.objetos_ocultos.length ? `<div class="dica">Objetos ocultos (OLS): <b>${p.objetos_ocultos.map(esc).join(", ")}</b>. OLS não tem botão no Desktop: aplique com Tabular Editor/TMSL (detalhe no artefato .md).</div>` : "") +
      (p.medidas_ocultas.length ? `<div class="dica">Medidas ocultas: <b>${p.medidas_ocultas.map(esc).join(", ")}</b> (Tabular Editor/TMSL; confira o nome exato no dicionário DAX).</div>` : "") +
      (p.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")).join("")}`
    : `<div class="dica"><b>Nenhum papel de segurança (RLS/OLS) declarado neste projeto:</b> quem tiver acesso ao relatório publicado vê todos os dados do modelo. Para declarar: <code>seguranca.papeis</code> no banco em <code>config/bancos.yaml</code> (exemplo no artefato .md).</div>`}`]] : []),
  ["Conferir se o modelo está certo", `
    <ol class="cliques"><li>Crie uma página de relatório → visual <span class="botao-pbi">Cartão</span> → arraste a medida <b>Linhas ...</b> de cada fato. Os números têm que ser:</li></ol>
    <table><caption>Conferência de linhas por fato</caption><tr><th scope="col">Medida</th><th scope="col">Tem que dar</th></tr>${fatos.map(f => `<tr><td>Linhas ${esc(f.nome.replace(/^fato_/, ""))}</td><td><b>${fmt(f.linhas)}</b></td></tr>`).join("")}</table>
    <ol class="cliques" start="2"><li>Coloque uma <span class="botao-pbi">Tabela</span> com uma coluna de dimensão (ex.: uma categoria) + a medida de total. A soma das linhas tem que ser igual ao cartão. Se der <b>maior</b>, alguma relação está ao contrário ou um fato foi ligado em outro fato.</li>
    <li>Linha <b>"Não informado"</b> aparecendo na tabela é normal: são as linhas sem par (coluna Situação do passo 3). Elas existem para o total bater.</li></ol>`],
  ...(D.modelo_sql ? [["Registros: o que não foi ligado/publicado e por quê", `
    <p class="nota">Nada some sem registro: relação não publicada, coluna fora da Gold, herança impossível e aviso de modelo aparecem aqui com o motivo.</p>
    ${(D.herancas || []).length ? `<h3>Herança de dimensões do fato pai</h3><table><caption>Heranças fato filho</caption><tr><th scope="col">Filho → pai</th><th scope="col">Herdado</th><th scope="col">Sem pai / chave nula</th></tr>
    ${D.herancas.map(h => `<tr><td>${esc(h.fato_filho)}.${esc(h.coluna_filho)} → ${esc(h.fato_pai)}</td><td>${h.dimensoes_herdadas.length ? h.dimensoes_herdadas.map(x => esc(x.dim) + " via " + esc(x.coluna_filho) + (x.ativa ? "" : " (inativa)")).join("; ") : "nada — " + esc(h.motivo || "") + (h.instrucao_manual ? " " + esc(h.instrucao_manual) : "")}${(h.nao_herdadas || []).map(x => "<br>Não herdado: " + esc(x.dim) + " — " + esc(x.motivo)).join("")}</td><td>${fmt(h.linhas_sem_pai || 0)} / ${fmt(h.linhas_chave_nula || 0)}</td></tr>`).join("")}</table>` : ""}
    ${(D.relacoes_nao_publicadas || []).length ? `<h3>Relações não publicadas</h3><table><caption>Relações não publicadas</caption><tr><th scope="col">De</th><th scope="col">Para</th><th scope="col">Motivo</th></tr>
    ${D.relacoes_nao_publicadas.map(r => `<tr><td>${esc(r.fato)}.${esc(r.coluna_fato)}</td><td>${esc(r.dim)}.${esc(r.coluna_dim)}</td><td>${esc(r.motivo)}${r.instrucao_manual ? " " + esc(r.instrucao_manual) : ""}</td></tr>`).join("")}</table>` : `<p>Nenhuma relação ficou de fora.</p>`}
    ${(D.colunas_nao_publicadas || []).length ? `<h3>Colunas duplicadas tratadas</h3><table><caption>Colunas duplicadas</caption><tr><th scope="col">Coluna</th><th scope="col">Publicada?</th><th scope="col">Motivo</th></tr>
    ${D.colunas_nao_publicadas.map(c => `<tr><td>${esc(c.tabela)}.${esc(c.coluna)}</td><td>${c.publicada ? "sim, registrada" : "não"}</td><td>${esc(c.motivo)}</td></tr>`).join("")}</table>` : ""}
    ${(D.avisos_modelo || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")}
    ${D.tabelas.flatMap(t => (t.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`)).join("")}`]] : []),
];
document.getElementById("pbi").innerHTML = `<p class="nota">Passo a passo com os nomes <b>deste</b> projeto. Marque cada passo quando terminar: fica salvo neste navegador.</p>` +
  passos.map(([titulo, corpo], i) => {
    const chave = `star_${D.projeto}_${i}`, feito = ler(chave) === "1";
    return `<div class="passo${feito ? " feito" : ""}"><h2><input type="checkbox" data-chave="${chave}" ${feito ? "checked" : ""} aria-label="Feito">${i + 1}. ${titulo}</h2>${corpo}</div>`;
  }).join("");
document.getElementById("pbi").addEventListener("change", e => {
  if (e.target.dataset.chave) { guardar(e.target.dataset.chave, e.target.checked ? "1" : "0"); e.target.closest(".passo").classList.toggle("feito", e.target.checked); }
});
document.addEventListener("click", e => {
  const b = e.target.closest(".copiar"); if (!b) return;
  const fim = ok => { b.textContent = ok ? "Copiado ✓" : "Selecione e Ctrl+C"; setTimeout(() => b.textContent = b.dataset.texto.includes("\n") ? "Copiar todas" : "Copiar", 1600); };
  (navigator.clipboard ? navigator.clipboard.writeText(b.dataset.texto) : Promise.reject()).then(() => fim(true), () => fim(false));
});

// ------------------------------------------------------------------ dicionário DAX
const catalogoDax = D.dax || {medidas: [], oficiais: 0, sugestoes: 0, contagem_por_familia: {}};
const familiasDax = [...new Set(catalogoDax.medidas.map(m => m.familia))];
document.getElementById("dax").innerHTML = `
  <p class="nota"><b>${catalogoDax.oficiais} medidas oficiais</b> geradas do modelo publicado${catalogoDax.sugestoes ? ` e <b>${catalogoDax.sugestoes} sugestão(ões) a confirmar</b> (marcadas, não usar sem declarar a regra)` : ""}.
  No Power BI: <span class="botao-pbi">Ferramentas de tabela</span> → <span class="botao-pbi">Nova medida</span> → cole o DAX e ajuste o formato sugerido.</p>
  <div class="barra">
    <label for="dax-busca">Buscar:</label>
    <input id="dax-busca" type="search" placeholder="ex.: participação, ano anterior, ranking" aria-label="Buscar medida DAX">
    <label for="dax-familia">Família:</label>
    <select id="dax-familia"><option value="">Todas</option>${familiasDax.map(f => `<option>${esc(f)}</option>`).join("")}</select>
    <span class="nota" id="dax-contagem" role="status"></span>
  </div>
  <div class="dax-grade" id="dax-grade"></div>`;
function desenharDax() {
  const termo = document.getElementById("dax-busca").value.trim().toLocaleLowerCase("pt-BR");
  const familia = document.getElementById("dax-familia").value;
  const itens = catalogoDax.medidas.filter(m =>
    (!familia || m.familia === familia) &&
    (!termo || (m.nome + " " + m.responde + " " + m.dax).toLocaleLowerCase("pt-BR").includes(termo)));
  document.getElementById("dax-contagem").textContent = `${itens.length} medida(s)`;
  document.getElementById("dax-grade").innerHTML = itens.map(m => `
    <article class="dax-card${m.status !== "oficial" ? " sugestao" : ""}">
      <div class="familia">${esc(m.familia)}${m.status !== "oficial" ? " · ⚠️ sugestão a confirmar" : ""}</div>
      <h3>${esc(m.nome)}</h3>
      <p><b>Responde:</b> ${esc(m.responde)}</p>
      <pre>${esc(m.dax)}</pre>
      <button class="copiar" type="button" data-texto="${esc(m.dax)}">Copiar DAX</button>
      <p class="nota"><b>Formato:</b> ${esc(m.formato)} · <b>Depende de:</b> ${esc(m.dependencias)} · <b>Quem pede:</b> ${esc(m.persona || "Diretoria")}</p>
      <p class="nota"><b>Exemplo:</b> ${esc(m.exemplo)}</p>
      <p class="nota"><b>Cuidado:</b> ${esc(m.armadilha)}</p>
    </article>`).join("") || `<p class="nota">Nenhuma medida com esse nome. Tente outra palavra.</p>`;
}
document.getElementById("dax-busca").addEventListener("input", desenharDax);
document.getElementById("dax-familia").addEventListener("change", desenharDax);
desenharDax();

// ------------------------------------------------------------------ entenda o modelo
const estrelaSvg = (raios, titulo) => {
  const pts = raios.map((r, i) => { const a = -Math.PI / 2 + i * 2 * Math.PI / raios.length; return [130 + 92 * Math.cos(a), 95 + 68 * Math.sin(a), r]; });
  return `<svg class="mini" viewBox="0 0 260 190" role="img" aria-label="${titulo}">${pts.map(([x, y]) => `<line x1="130" y1="95" x2="${x}" y2="${y}" stroke="#2E7D32" stroke-width="2"/>`).join("")}
    ${pts.map(([x, y, r]) => `<rect x="${x - 38}" y="${y - 12}" width="76" height="24" rx="5" fill="#4472C4"/><text x="${x}" y="${y + 4}" fill="#fff" font-size="10" text-anchor="middle">${r}</text>`).join("")}
    <rect x="88" y="80" width="84" height="30" rx="6" fill="#1F3864"/><text x="130" y="99" fill="#fff" font-size="11" text-anchor="middle" font-weight="600">★ fato</text></svg>`;
};
document.getElementById("entenda").innerHTML = `
  <div class="conceito">
    <div class="passo"><h2>Fato = o que aconteceu</h2><p>Cada linha é um <b>acontecimento</b> com números: um acontecimento com números, do tipo que este projeto registra. É a tabela grande, que cresce todo dia. <b>Fica no centro.</b></p></div>
    <div class="passo"><h2>Dimensão = quem, o quê, onde, quando</h2><p>Descreve o fato: quem, o quê, onde e quando, nas palavras deste projeto. Tabela pequena, com uma linha por item. <b>Fica em volta</b> e <b>filtra</b> o fato.</p></div>
    <div class="passo"><h2>Grão = o que é UMA linha</h2><p>"Um item do acontecimento" é diferente de "o acontecimento inteiro". Somar no grão errado duplica número. Por isso cada fato tem o seu grão escrito no desenho.</p></div>
  </div>
  <div class="passo"><h2>A estrela: fato no centro, dimensões em volta</h2>
    ${estrelaSvg(["quem", "o quê", "onde", "calendário"], "Uma estrela")}
    <p>É <b>ao contrário</b> do que parece à primeira vista: não são os fatos que ficam em volta. O fato fica no centro porque é ele que todas as dimensões filtram. Cada raio é uma relação <b>1 ──▶ *</b>: uma categoria aparece em muitos acontecimentos.</p></div>
  <div class="passo"><h2>Muitas dimensões? Tudo bem</h2>
    ${estrelaSvg(["quem", "o quê", "onde", "calendário", "canal", "grupo", "responsável"], "Uma estrela com muitas dimensões")}
    <p>Uma estrela aguenta 10, 15 dimensões sem problema: o fato continua no centro e os raios aumentam. O que <b>não</b> se faz é ligar dimensão em dimensão em cadeia (categoria → subcategoria → grupo): isso é o <b>floco de neve (snowflake)</b>, que deixa o Power BI mais lento e confuso. Aqui a esteira já "achata" tudo: categoria e subcategoria são colunas da própria dimensão.</p></div>
  <div class="passo"><h2>Mais de um fato: a constelação</h2>
    <svg class="mini larga" viewBox="0 0 520 200" role="img" aria-label="Constelação com dois fatos">
      ${[[90, 40, 170, 100], [90, 160, 170, 100], [260, 20, 170, 100], [260, 180, 170, 100], [260, 20, 350, 100], [260, 180, 350, 100], [430, 40, 350, 100]].map(([a, b, c, d]) =>
        `<line x1="${a}" y1="${b}" x2="${c}" y2="${d}" stroke="#2E7D32" stroke-width="2"/>`).join("")}
      ${[[90, 40, "categoria"], [90, 160, "unidade"], [430, 40, "motivo"], [260, 20, "calendário"], [260, 180, "quem"]].map(([x, y, n]) =>
        `<rect x="${x - 42}" y="${y - 12}" width="84" height="24" rx="5" fill="${n === "calendário" ? "#2E7D7A" : "#4472C4"}"/><text x="${x}" y="${y + 4}" fill="#fff" font-size="10" text-anchor="middle">${n}</text>`).join("")}
      <rect x="125" y="85" width="90" height="30" rx="6" fill="#1F3864"/><text x="170" y="104" fill="#fff" font-size="11" text-anchor="middle">★ fato A</text>
      <rect x="305" y="85" width="90" height="30" rx="6" fill="#1F3864"/><text x="350" y="104" fill="#fff" font-size="11" text-anchor="middle">★ fato B</text>
    </svg>
    <ul><li>Cada fato é o centro da <b>sua</b> estrela. As dimensões em comum (quem, calendário) ficam <b>entre</b> as estrelas e filtram as duas: são as <b>dimensões conformadas</b>.</li>
    <li><b>Fato nunca se liga a fato.</b> Quem conecta os dois fatos são as dimensões em comum e o calendário. Assim, um gráfico "por mês" com os dois fatos funciona sozinho.</li>
    <li>No Power BI, crie <b>uma página de layout por estrela</b> (passo 4 do guia) para ler cada uma sem a bagunça das outras.</li>
    ${fatos.length > 1 ? `<li>Neste projeto: ${fatos.map(f => `<b>${esc(f.nome)}</b>`).join(", ")} dividem ${[...new Set(D.relacoes.map(r => r.dim))].filter(d => new Set(D.relacoes.filter(r => r.dim === d).map(r => r.fato)).size > 1).map(d => `<b>${esc(d)}</b>`).join(", ") || "nenhuma dimensão"}.</li>` : ""}</ul></div>
  <div class="passo"><h2>Por que a direção do filtro é "Única"</h2>
    <p>A dimensão filtra o fato (escolho uma categoria, vejo os acontecimentos dela). Filtro nos <b>dois sentidos</b> faz um fato filtrar outro pelo caminho da dimensão e cria número errado e lento, difícil de achar. Só use "Ambas" com um motivo muito específico.</p></div>`;

organizar();
</script>
</body>
</html>
"""
