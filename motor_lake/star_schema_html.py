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
    então o desenho nunca discorda do relatório nem do guia;
  * relação INATIVA de data de papel é listada para criar (tracejada é o
    esperado, ativada na medida com USERELATIONSHIP), RLS/OLS, hierarquias
    e partições declarados aparecem na página com instrução (e a ausência
    é declarada), tabela particionada importa da pasta Hive/partes reais,
    numérico de dimensão ganha "Não resumir", sk de dimensão ganha
    "ocultar", dimensão desconectada ganha aviso e o membro -1 é
    explícito nas linhas;
  * trava automática na geração (validar_html_vs_publicado): tabela,
    coluna, linha ou relação ativa/inativa divergindo do publicado
    interrompe a geração com erro nomeado — HTML não diverge em silêncio.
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
    # percentual de linhas sem par nunca passa de 100%: sem_par é
    # contagem de linhas distintas da origem (órfã ou chave nula)
    pct = min(sem_par / linhas, 1.0) if linhas else 0.0
    if sem_par == 0:
        return "ok", pct
    return ("aviso" if pct < 0.05 else "erro"), pct


def _numerica(serie):
    return (serie is not None
            and pd.api.types.is_numeric_dtype(serie)
            and not pd.api.types.is_bool_dtype(serie))


def _coluna(nome, icone, papel, numerica=False, tipo_tabela=None):
    nome = str(nome)
    # sk da dimensão/calendário é chave de ligação, não campo de
    # análise: instrução é ocultar. Numérico de dimensão (preço de
    # tabela, estoque, latitude, ano...) o Power BI soma por padrão
    # ao arrastar: instrução é "Não resumir", senão total errado em
    # silêncio.
    ocultar = papel == "pessoal" or (
        tipo_tabela in ("dimensao", "calendario")
        and nome.startswith("sk_"))
    nao_resumir = bool(numerica
                       and tipo_tabela in ("dimensao", "calendario")
                       and not nome.startswith("sk_"))
    return {"nome": nome, "icone": icone, "papel": papel,
            "numerica": bool(numerica), "ocultar": bool(ocultar),
            "nao_resumir": nao_resumir}


def _info_calendario(calendario=None, meta_gold=None):
    """Calendário dá para marcar como tabela de datas? Só com prova.

    O Power BI exige datas únicas, contínuas (sem buraco) e sem
    vazio. Calendário de amplitude > 40 anos sai só com os anos que
    existem nos dados (buracos) e o da esteira SQL tem a linha -1
    com data vazia: nos dois casos mandar marcar é mandar para o
    erro — a página declara o motivo e não manda marcar.
    """
    if meta_gold is not None:
        tem_desconhecido = "status_data" in (meta_gold.get("colunas") or [])
        return {"presente": True, "dias": int(meta_gold.get("linhas") or 0),
                "continuo": None, "buracos": False,
                "tem_desconhecido": tem_desconhecido, "marcar": False,
                "motivo": ("tem a linha -1 \"Não informado\" com data "
                           "vazia (status_data): a validação do Power "
                           "BI exige datas únicas, contínuas e sem "
                           "vazio e recusaria"
                           if tem_desconhecido else
                           "continuidade não comprovada no modelo "
                           "publicado: só marque depois de conferir "
                           "datas únicas, contínuas e sem vazio")}
    if calendario is None or not len(calendario) \
            or "data" not in calendario.columns:
        return {"presente": False, "dias": 0, "continuo": False,
                "buracos": False, "tem_desconhecido": False,
                "marcar": False, "motivo": "sem calendário publicado"}
    datas = pd.to_datetime(calendario["data"], errors="coerce")
    validas = datas.dropna()
    nulos = int(datas.isna().sum())
    continuo = bool(len(validas) and not nulos
                    and validas.nunique() == len(validas)
                    and (validas.max() - validas.min()).days + 1
                    == len(validas))
    anos = ([int(validas.min().year), int(validas.max().year)]
            if len(validas) else [])
    buracos = bool(len(validas) and not continuo and not nulos)
    if continuo:
        motivo = "datas únicas e contínuas, sem vazio"
    elif nulos:
        motivo = (f"{nulos} data(s) vazia(s): a validação do Power "
                  "BI exige datas únicas, contínuas e sem vazio e "
                  "recusaria")
    else:
        motivo = (f"amplitude {anos[0]}–{anos[1]} com buracos (só os "
                  "anos que existem nos dados foram gerados): a "
                  "validação do Power BI exige continuidade e "
                  "recusaria")
    return {"presente": True, "dias": int(len(calendario)),
            "continuo": continuo, "buracos": buracos, "anos": anos,
            "tem_desconhecido": bool(nulos), "marcar": continuo,
            "motivo": motivo}


def _extras_declarados(contexto, catalogo, gold=False):
    """RLS/OLS, hierarquias/drillthrough e partições declarados.

    Antes só existiam no guia .md: replicar o modelo pela página
    perdia a segurança em silêncio. Agora o declarado entra no HTML
    com a instrução; o não declarado é declarado como ausente na
    página (com onde declarar), nunca some sem registro.

    Na esteira SQL as amostras têm teto de linhas: conferir valor
    de filtro/hierarquia contra amostra geraria aviso falso, então
    só a declaração (expressões e níveis) é montada, sem contagem
    de amostra.
    """
    from motor_lake.hierarquias import (drillthrough_declarado,
                                        hierarquias_declaradas,
                                        montar_hierarquias)
    from motor_lake.incremental_refresh import (incremental_declarado,
                                               montar_incremental)
    from motor_lake.particoes import particoes_declaradas
    from motor_lake.seguranca_modelo import (montar_seguranca,
                                             papeis_declarados)
    nome, projeto = contexto.get("nome", ""), contexto["projeto"]
    dims = {} if gold else contexto.get("dims", {})
    fatos = {} if gold else contexto.get("fatos", {})
    calendario = None if gold else contexto.get("calendario")
    seguranca = {"declarada": bool(papeis_declarados(projeto)),
                 "papeis": [], "arquivo": f"{nome}_seguranca_rls.md"}
    if seguranca["declarada"]:
        seguranca["papeis"] = montar_seguranca(
            nome, projeto, dims, fatos, calendario,
            catalogo=catalogo)["papeis"]
    hierarquias = {"declaradas": bool(hierarquias_declaradas(projeto)
                                      or drillthrough_declarado(projeto)),
                   "hierarquias": [], "paginas": [],
                   "arquivo": f"{nome}_hierarquias_drillthrough.md"}
    if hierarquias["declaradas"]:
        tabelas = {**dims, **fatos}
        if calendario is not None and len(calendario):
            tabelas["dim_calendario"] = calendario
        estrutura = montar_hierarquias(nome, projeto, tabelas=tabelas)
        hierarquias["hierarquias"] = estrutura["hierarquias"]
        hierarquias["paginas"] = estrutura["paginas"]
    particoes = particoes_declaradas(projeto)
    incremental = {"declarado": bool(incremental_declarado(projeto)),
                   "tabelas": [],
                   "arquivo": f"{nome}_incremental_refresh.md"}
    if incremental["declarado"]:
        incremental["tabelas"] = montar_incremental(
            nome, projeto, fatos)["tabelas"]
        if gold:
            tabelas_gold = (contexto.get("_gold_info") or {}).get(
                "tabelas") or {}
            for tab in incremental["tabelas"]:
                tab["avisos"].append(
                    "esteira SQL: contagens da janela não conferidas "
                    "contra amostra (amostra tem teto e mentiria); "
                    "confira no Power BI após a primeira atualização")
                colunas = (tabelas_gold.get(tab["fato"]) or {}).get(
                    "colunas") or []
                if colunas and tab["coluna_data"] not in colunas:
                    tab["avisos"].append(
                        f"coluna_data '{tab['coluna_data']}' não está "
                        f"publicada em '{tab['fato']}' "
                        f"({', '.join(colunas)}): a expressão M não "
                        "vale até declarar a coluna publicada")
    return {"seguranca": seguranca, "hierarquias": hierarquias,
            "particoes": particoes, "incremental": incremental}


def _extras_sql(contexto, gold, catalogo=None):
    """Hierarquias/RLS do Gold SQL normalizados p/ a forma da página.

    A fonte é o PUBLICADO (gold_info), não a config relida: papel ou
    hierarquia que a esteira SQL validou e publicou não pode sumir
    do HTML porque o projeto convertido não tem o campo no mesmo
    lugar. Partições/incremental declarados seguem do projeto.
    """
    nome = contexto.get("nome", "")
    base = _extras_declarados(contexto, catalogo, gold=True)
    hierarquias = gold.get("hierarquias") or []
    if hierarquias:
        base["hierarquias"] = {
            "declaradas": True, "paginas": [],
            "arquivo": f"{nome}_hierarquias_seguranca.md",
            "hierarquias": [{
                "nome": h["nome"], "tabela": h["tabela"],
                "descricao": h.get("descricao", ""),
                "niveis": [{"coluna": c, "rotulo": r}
                           for c, r in zip(h["niveis"],
                                           h.get("rotulos")
                                           or h["niveis"])],
                "avisos": []} for h in hierarquias]}
    papeis = gold.get("seguranca") or []
    if papeis:
        normalizados = []
        for papel in papeis:
            objetos = papel.get("objetos_ocultos") or []
            normalizados.append({
                "nome": papel["nome"],
                "descricao": papel.get("descricao", ""),
                "filtros_dax": {f["tabela"]: f["expressao_dax"]
                                for f in papel.get("filtros") or []},
                "tabelas_ocultas": [o for o in objetos
                                    if "." not in o],
                "colunas_ocultas": [o for o in objetos if "." in o],
                "medidas_ocultas": papel.get("medidas_ocultas") or [],
                "dinamicos": [], "avisos": papel.get("avisos") or []})
        base["seguranca"] = {
            "declarada": True, "papeis": normalizados,
            "arquivo": f"{nome}_hierarquias_seguranca.md"}
    return base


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
            serie = amostra[c] if amostra is not None and c in amostra else None
            icone = _icone(serie) if serie is not None else "ABC"
            colunas.append(_coluna(c, icone, papel,
                                   numerica=_numerica(serie)
                                   or icone in ("123", "1,2"),
                                   tipo_tabela=tipo))
        publicadas = int(meta.get("linhas") or 0)
        # dimensão e calendário SQL publicam a linha -1 "Não
        # informado": linhas = membros reais, linhas_publicadas =
        # total que o Power BI importa (o -1 explícito, sem a
        # página anunciar uma linha a menos que o Parquet)
        membro = tipo in ("dimensao", "calendario") and publicadas > 0
        linhas = publicadas - 1 if membro else publicadas
        grao = str(meta.get("grao") or "").strip() or " + ".join(meta.get("chave_negocio") or []) or "–"
        # importação real: fato grande sai em partes
        # (fato__ano=AAAA__part-*.parquet / fato__part-*.parquet),
        # não em fato.parquet — apontar para o arquivo único seria
        # mandar importar o que não existe
        arquivos = (gold.get("arquivos_modelo") or {}).get(nome) \
            or meta.get("arquivos")
        if arquivos and list(arquivos) != [f"{nome}.parquet"]:
            importacao = {"tipo": "partes", "arquivos": list(arquivos)}
        else:
            importacao = {"tipo": "arquivo", "arquivo": f"{nome}.parquet"}
        tabelas.append({"nome": nome, "tipo": tipo, "linhas": linhas,
                        "linhas_publicadas": publicadas,
                        "membro_desconhecido": membro,
                        "importacao": importacao,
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
                         "instrucao": r.get("instrucao", ""),
                         "motivo_inativa": r.get("motivo_inativa", "")})
    # Mesmo catálogo dos arquivos _dicionario_dax.md/_medidas.dax:
    # montar do gold_info publicado (não das amostras do relatório,
    # que não têm medidas nem calendário e divergiam dos arquivos).
    from motor_lake.dicionario_dax import montar_catalogo_sql
    catalogo = montar_catalogo_sql(contexto.get("nome", ""), gold)
    meta_cal = tabelas_gold.get("dim_calendario")
    return _finalizar(
        contexto, tabelas, relacoes, catalogo,
        gold.get("relacionamentos_nao_publicados") or [],
        _info_calendario(meta_gold=meta_cal)
        if meta_cal else _info_calendario(),
        gold=True,
        extras_override=_extras_sql(contexto, gold, catalogo),
        extras_dados={
            "modelo_sql": True,
            "herancas": gold.get("herancas") or [],
            "colunas_nao_publicadas":
                gold.get("colunas_nao_publicadas") or [],
            "avisos_modelo": gold.get("avisos_modelo") or [],
            "calendario": gold.get("calendario") or {},
        })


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
    pontes = contexto.get("pontes") or {}
    pontes_cfg = modelo.get("pontes") or {}
    tem_calendario = calendario is not None and len(calendario) > 0
    from motor_lake.particoes import particoes_declaradas
    particoes = particoes_declaradas(projeto)
    tabelas, relacoes, nao_publicadas, avisos = [], [], [], []

    def importacao(nome):
        # tabela particionada sai como pasta Hive
        # (modelo/<tabela>/coluna=valor/dados.parquet): a importação
        # aponta para a pasta publicada real, nunca para um
        # <tabela>.parquet que não existe
        if particoes.get(nome):
            return {"tipo": "pasta_hive",
                    "pasta": nome,
                    "colunas_particao": list(particoes[nome])}
        return {"tipo": "arquivo", "arquivo": f"{nome}.parquet"}

    for nf, df in fatos.items():
        f = fatos_cfg.get(nf) or {}
        grao = cfg._lista(f.get("grao"))
        medidas_cfg = list(cfg.normalizar_medidas(f.get("medidas")))
        medidas = [m for m in medidas_cfg if m in df.columns]
        for m in medidas_cfg:
            if m not in df.columns:
                avisos.append(
                    f"medida declarada '{m}' do fato '{nf}' não está "
                    "na tabela publicada: ficou fora das medidas "
                    "básicas do HTML (registrado, não some em "
                    "silêncio) — confira a declaração")
        papeis = cfg._lista(f.get("datas_papel"))
        colunas = []
        for c in df.columns:
            if str(c).startswith("sk_") or (c == "data" and tem_calendario and f.get("data")) \
                    or c in papeis:
                papel = "liga"
            elif c in grao:
                papel = "grao"
            elif c in medidas:
                papel = "medida"
            elif _pessoal(c):
                papel = "pessoal"
            else:
                papel = "atributo"
            colunas.append(_coluna(c, _icone(df[c]), papel,
                                   numerica=_numerica(df[c]),
                                   tipo_tabela="fato"))
        tabelas.append({"nome": nf, "tipo": "fato", "linhas": len(df),
                        "linhas_publicadas": len(df),
                        "membro_desconhecido": False,
                        "colunas": colunas,
                        "grao": " + ".join(grao) or "–",
                        "medidas": medidas,
                        "importacao": importacao(nf)})

    for nd, df in dims.items():
        d = dims_cfg.get(nd) or {}
        colunas = [_coluna(c, _icone(df[c]),
                           "chave" if i == 0 else (
                               "pessoal" if _pessoal(c) else "atributo"),
                           numerica=_numerica(df[c]),
                           tipo_tabela="dimensao")
                   for i, c in enumerate(df.columns)]
        # membro -1 explícito: linhas = membros reais,
        # linhas_publicadas = o que o Parquet tem (com o -1)
        membro = bool(len(df) and len(df.columns)
                      and (df.iloc[:, 0] == -1).any())
        tabelas.append({"nome": nd, "tipo": "dimensao",
                        "linhas": int(len(df) - 1 if membro else len(df)),
                        "linhas_publicadas": int(len(df)),
                        "membro_desconhecido": membro,
                        "colunas": colunas,
                        "grao": ", ".join(cfg._lista(d.get("chave"))) or "–",
                        "medidas": [], "importacao": importacao(nd)})

    if tem_calendario:
        colunas = [_coluna(c, _icone(calendario[c]),
                           "chave" if c == "data" else "atributo",
                           numerica=_numerica(calendario[c]),
                           tipo_tabela="calendario")
                   for c in calendario.columns]
        tabelas.append({"nome": "dim_calendario", "tipo": "calendario",
                        "linhas": len(calendario),
                        "linhas_publicadas": len(calendario),
                        "membro_desconhecido": False,
                        "colunas": colunas, "grao": "1 dia",
                        "medidas": [],
                        "importacao": importacao("dim_calendario")})

    for np_, df in pontes.items():
        pcfg = pontes_cfg.get(np_) or {}
        nf_p, nd_p = pcfg.get("fato"), pcfg.get("dimensao")
        grao_p = cfg._lista((fatos_cfg.get(nf_p) or {}).get("grao"))
        sk_p = str(dims[nd_p].columns[0]) \
            if nd_p in dims and len(dims[nd_p].columns) else None
        peso_p = pcfg.get("peso")
        colunas = []
        for c in df.columns:
            if c in grao_p:
                papel_c = "grao"
            elif c == sk_p:
                papel_c = "liga"
            elif peso_p and c == peso_p:
                papel_c = "medida"
            elif _pessoal(c):
                papel_c = "pessoal"
            else:
                papel_c = "atributo"
            colunas.append(_coluna(c, _icone(df[c]), papel_c,
                                   numerica=_numerica(df[c]),
                                   tipo_tabela="ponte"))
        orfas_p = int((df[sk_p] == -1).sum()) \
            if sk_p and sk_p in df else 0
        tabelas.append({
            "nome": np_, "tipo": "ponte", "linhas": int(len(df)),
            "linhas_publicadas": int(len(df)),
            "membro_desconhecido": False, "colunas": colunas,
            "grao": " + ".join(grao_p + ([sk_p] if sk_p else []))
                    or "–",
            "medidas": [peso_p] if peso_p and peso_p in df else [],
            "importacao": importacao(np_),
            "ponte": {"fato": nf_p, "dimensao": nd_p,
                      "peso": peso_p if peso_p in df else None,
                      "orfas": orfas_p}})

    dias_calendario = (set(pd.to_datetime(calendario["data"]))
                       if tem_calendario else set())

    def sem_par_data(serie):
        datas = pd.to_datetime(serie, errors="coerce")
        # SEM cortar a hora: no Power BI, "05/03/2025 14:30" não casa
        # com o dia 05/03/2025 do calendário; data nula também conta
        return int((~datas.isin(dias_calendario)).sum())

    for nf, df in fatos.items():
        f = fatos_cfg.get(nf) or {}
        for nd in cfg._lista(f.get("dimensoes")):
            if nd not in dims:
                nao_publicadas.append({
                    "fato": nf, "coluna_fato": None, "dim": nd,
                    "coluna_dim": None,
                    "motivo": "dimensao_nao_publicada"})
                continue
            sk = str(dims[nd].columns[0])
            if sk not in df:
                nao_publicadas.append({
                    "fato": nf, "coluna_fato": sk, "dim": nd,
                    "coluna_dim": sk,
                    "motivo": "coluna_ligacao_ausente_no_fato"})
                continue
            # sk = -1 é órfã OU chave nula: as duas contam, uma vez
            # por linha (percentual nunca passa de 100%)
            sem_par = int((df[sk] == -1).sum())
            situacao, pct = _situacao(sem_par, len(df))
            relacoes.append({"fato": nf, "dim": nd, "col_fato": sk,
                             "col_dim": sk, "sem_par": sem_par,
                             "pct": pct, "situacao": situacao,
                             "ativa": True, "tipo_relacao": "comum",
                             "papel": "", "instrucao": ""})
        if f.get("data"):
            if tem_calendario and "data" in df:
                sem_par = sem_par_data(df["data"])
                situacao, pct = _situacao(sem_par, len(df))
                relacoes.append({"fato": nf, "dim": "dim_calendario",
                                 "col_fato": "data", "col_dim": "data",
                                 "sem_par": sem_par, "pct": pct,
                                 "situacao": situacao, "ativa": True,
                                 "tipo_relacao": "data_ativa",
                                 "papel": "", "instrucao": ""})
            else:
                nao_publicadas.append({
                    "fato": nf, "coluna_fato": "data",
                    "dim": "dim_calendario", "coluna_dim": "data",
                    "motivo": "sem_calendario_publicado"
                    if not tem_calendario else
                    "coluna_ligacao_ausente_no_fato"})
        # data de papel: relação INATIVA com o calendário, listada
        # para criar (a medida oficial USERELATIONSHIP exige ela;
        # sem listar, quem monta pelo HTML cria o modelo sem a
        # relação e a medida dá erro no Power BI)
        for papel in cfg._lista(f.get("datas_papel")):
            if tem_calendario and papel in df:
                sem_par = sem_par_data(df[papel])
                situacao, pct = _situacao(sem_par, len(df))
                relacoes.append({"fato": nf, "dim": "dim_calendario",
                                 "col_fato": papel, "col_dim": "data",
                                 "sem_par": sem_par, "pct": pct,
                                 "situacao": situacao, "ativa": False})
            else:
                nao_publicadas.append({
                    "fato": nf, "coluna_fato": papel,
                    "dim": "dim_calendario", "coluna_dim": "data",
                    "motivo": "sem_calendario_publicado"
                    if not tem_calendario else
                    "coluna_ligacao_ausente_no_fato"})
        # papel de dimensão (role-playing): sk_<dim>_<papel> é
        # relação NOMEADA com a mesma dimensão. No Power BI só UMA
        # relação entre o mesmo par fato-dimensão pode ficar ativa:
        # a primeira ligação ativa, os papéis seguintes entram
        # INATIVOS e a medida oficial ativa com USERELATIONSHIP —
        # mandar criar duas ativas seria mandar para o erro de
        # relação ambígua.
        ja_ligadas = {nd for nd in cfg._lista(f.get("dimensoes"))
                      if nd in dims}
        for entrada in cfg._lista(f.get("papeis_dimensao")):
            if not isinstance(entrada, dict):
                continue
            nd, papel = entrada.get("dimensao"), entrada.get("papel")
            if nd not in dims or not papel:
                nao_publicadas.append({
                    "fato": nf, "coluna_fato": None, "dim": nd,
                    "coluna_dim": None,
                    "motivo": "dimensao_nao_publicada"})
                continue
            sk_dim = str(dims[nd].columns[0])
            sk_papel = f"{sk_dim}_{papel}"
            if sk_papel not in df:
                nao_publicadas.append({
                    "fato": nf, "coluna_fato": sk_papel, "dim": nd,
                    "coluna_dim": sk_dim,
                    "motivo": "coluna_ligacao_ausente_no_fato"})
                continue
            ativa = nd not in ja_ligadas
            ja_ligadas.add(nd)
            sem_par = int((df[sk_papel] == -1).sum())
            situacao, pct = _situacao(sem_par, len(df))
            relacoes.append({
                "fato": nf, "dim": nd, "col_fato": sk_papel,
                "col_dim": sk_dim, "sem_par": sem_par, "pct": pct,
                "situacao": situacao, "ativa": ativa,
                "tipo_relacao": "papel_dimensao", "papel": papel,
                "instrucao": (
                    f"Papel '{papel}' de {nd}: relação nomeada "
                    f"{nf}[{sk_papel}] → {nd}[{sk_dim}]. "
                    + ("É a única ligação com esta dimensão: crie "
                       "ATIVA." if ativa else
                       "Já existe ligação ativa com esta dimensão e "
                       "o Power BI só aceita UMA ativa por par: "
                       "crie esta INATIVA (desmarque 'Tornar esta "
                       "relação ativa', linha tracejada) e use a "
                       "medida oficial com USERELATIONSHIP "
                       f"({nf}[{sk_papel}], {nd}[{sk_dim}]) da aba "
                       "Dicionário DAX."))})
    # ponte M:N: fato 1:* ponte *:1 dimensão, com peso e órfã
    # nomeados. Direção única nos dois lados (dimensão filtra a
    # ponte, fato filtra a ponte); quem recorta o fato pela
    # dimensão é a medida oficial TREATAS/ponderada do catálogo —
    # bidirecional aqui criaria caminho ambíguo com as outras
    # dimensões do fato.
    for np_, df in pontes.items():
        pcfg = pontes_cfg.get(np_) or {}
        nf_p, nd_p = pcfg.get("fato"), pcfg.get("dimensao")
        peso_p = pcfg.get("peso")
        if nf_p not in fatos or nd_p not in dims:
            nao_publicadas.append({
                "fato": nf_p, "coluna_fato": None, "dim": nd_p,
                "coluna_dim": None,
                "motivo": "dimensao_nao_publicada"})
            continue
        grao_p = [g for g in cfg._lista(
            (fatos_cfg.get(nf_p) or {}).get("grao"))
            if g in fatos[nf_p] and g in df]
        sk_p = str(dims[nd_p].columns[0])
        if grao_p:
            chaves_ponte = set(map(tuple, df[grao_p].itertuples(
                index=False, name=None)))
            sem_ponte = int(sum(
                tuple(linha) not in chaves_ponte
                for linha in fatos[nf_p][grao_p].itertuples(
                    index=False, name=None)))
            situacao, pct = _situacao(sem_ponte, len(fatos[nf_p]))
            relacoes.append({
                "fato": nf_p, "dim": np_, "col_fato": grao_p[0],
                "col_dim": grao_p[0], "colunas_fato": grao_p,
                "colunas_dim": grao_p, "sem_par": sem_ponte,
                "pct": pct, "situacao": situacao, "ativa": True,
                "tipo_relacao": "fato_ponte", "papel": np_,
                "cardinalidade": "um_para_muitos",
                "direcao_filtro": "unica_origem_para_destino",
                "instrucao": (
                    f"Ponte M:N {np_}: {nf_p} (1) → (*) {np_} pelo "
                    f"grão {' + '.join(grao_p)}, direção única. "
                    f"{sem_ponte} linha(s) do fato sem nenhuma linha "
                    "na ponte (não entram no recorte pela dimensão "
                    "da ponte; continuam no total geral). Não ligue "
                    "bidirecional: o recorte é pela medida oficial "
                    "da ponte no Dicionário DAX.")})
        if sk_p in df:
            orfas_p = int((df[sk_p] == -1).sum())
            situacao, pct = _situacao(orfas_p, len(df))
            relacoes.append({
                "fato": np_, "dim": nd_p, "col_fato": sk_p,
                "col_dim": sk_p, "sem_par": orfas_p, "pct": pct,
                "situacao": situacao, "ativa": True,
                "tipo_relacao": "ponte_dimensao", "papel": np_,
                "cardinalidade": "muitos_para_um",
                "direcao_filtro": "unica_dimensao_para_fato",
                "instrucao": (
                    f"Ponte M:N {np_}: {nd_p} (1) → (*) {np_}[{sk_p}], "
                    "direção única (a dimensão filtra a ponte). "
                    f"{orfas_p} linha(s) da ponte órfã(s) no -1 "
                    "'Não informado' (membro sem correspondência, "
                    "contado, nada some)."
                    + (f" Peso de alocação: {np_}[{peso_p}] — a "
                       "medida ponderada oficial reparte o fato "
                       "pelo peso; somar o fato direto por esta "
                       "dimensão duplicaria a linha em cada membro."
                       if peso_p and peso_p in df else
                       " Sem peso declarado: a medida oficial via "
                       "ponte conta cada linha do fato uma vez no "
                       "recorte (TREATAS); somar direto duplicaria."))})
    from motor_lake.dicionario_dax import montar_catalogo
    catalogo = montar_catalogo(contexto.get("nome", ""), projeto, dims, fatos,
                               calendario if tem_calendario else None,
                               silver=contexto.get("silver"),
                               pontes=pontes)
    return _finalizar(contexto, tabelas, relacoes, catalogo,
                      nao_publicadas, _info_calendario(calendario),
                      avisos=avisos)


def _finalizar(contexto, tabelas, relacoes, catalogo, nao_publicadas,
               calendario_info, gold=False, avisos=None,
               extras_override=None, extras_dados=None):
    """Extras declarados, dimensão desconectada e a trava final.

    Dimensão sem relação nenhuma não filtra fato nenhum: ganha
    aviso nomeado na página (mapa de acesso do RLS dinâmico é a
    exceção esperada e é dito como tal), nunca fica solta em
    silêncio fingindo que filtra.
    """
    extras = extras_override or _extras_declarados(
        contexto, catalogo, gold=gold)
    ligadas = {r["dim"] for r in relacoes} | {r["fato"] for r in relacoes}
    mapas_acesso = {d["tabela_acesso"]
                    for p in extras["seguranca"]["papeis"]
                    for d in p.get("dinamicos") or []}
    avisos = list(avisos or [])
    for tabela in tabelas:
        desconectada = (tabela["tipo"] in ("dimensao", "calendario",
                                           "ponte")
                        and tabela["nome"] not in ligadas)
        tabela["desconectada"] = bool(desconectada)
        tabela["desconectada_esperada"] = bool(
            desconectada and tabela["nome"] in mapas_acesso)
        if desconectada and tabela["desconectada_esperada"]:
            avisos.append(
                f"dimensão '{tabela['nome']}' desconectada de "
                "propósito: é o mapa de acesso do RLS dinâmico "
                "(fica sem relacionamento e oculta no Power BI)")
        elif desconectada:
            avisos.append(
                f"dimensão '{tabela['nome']}' DESCONECTADA: nenhuma "
                "relação com fato nenhum — ela não filtra nada no "
                "Power BI (medida de membros dela não recorta fato "
                "algum). Declare a ligação em "
                "modelo.fatos.<fato>.dimensoes ou tire a dimensão "
                "do modelo")
    if calendario_info.get("presente") \
            and not calendario_info.get("marcar"):
        avisos.append(
            "calendário NÃO deve ser marcado como tabela de datas: "
            + calendario_info.get("motivo", ""))
    dados = {"tabelas": tabelas, "relacoes": relacoes, "dax": catalogo,
             "relacoes_nao_publicadas": nao_publicadas,
             "calendario_info": calendario_info, "avisos": avisos,
             **extras, **(extras_dados or {})}
    problemas = validar_html_vs_publicado(dados, contexto)
    if problemas:
        raise ValueError(
            "HTML do star schema divergiu do modelo publicado "
            "(trava automática, geração interrompida): "
            + "; ".join(problemas))
    return dados


def validar_html_vs_publicado(dados, contexto):
    """Trava HTML × modelo publicado, no caminho de geração.

    Confere tabelas, colunas, linhas publicadas e relações
    ativas/inativas do que vai para a página contra a fonte
    publicada (Gold SQL ou tabelas da esteira de arquivos), a
    importação contra o layout real (pasta Hive/partes nunca
    viram .parquet inexistente) e que RLS/hierarquia/partição
    declarados estão na página. Devolve a lista de divergências
    (vazia = fiel); quem gera levanta erro nomeado se houver.
    """
    problemas = []
    projeto = contexto["projeto"]
    tabelas_html = {}
    for tabela in dados.get("tabelas") or []:
        if tabela["nome"] in tabelas_html:
            problemas.append(f"tabela '{tabela['nome']}' duplicada "
                             "no HTML")
        tabelas_html[tabela["nome"]] = tabela

    gold = contexto.get("_gold_info") or {}
    tabelas_gold = gold.get("tabelas") or {}
    if tabelas_gold:
        esperado = {nome: (list(meta.get("colunas") or []),
                           int(meta.get("linhas") or 0))
                    for nome, meta in tabelas_gold.items()}
        rel_esperadas = {}
        for r in gold.get("relacionamentos") or []:
            sem_par = int(r.get("chaves_sem_correspondencia") or 0) \
                + int(r.get("chaves_nulas") or 0)
            rel_esperadas[(r["fato"], r["coluna_fato"], r["dim"],
                           r["coluna_dim"],
                           bool(r.get("ativa", True)))] = sem_par
        arquivos_modelo = gold.get("arquivos_modelo") or {}
        for nome, arquivos in arquivos_modelo.items():
            imp = (tabelas_html.get(nome) or {}).get("importacao") or {}
            if list(arquivos) == [f"{nome}.parquet"]:
                if imp.get("tipo") != "arquivo":
                    problemas.append(
                        f"importação de '{nome}' não aponta para o "
                        f"arquivo publicado {nome}.parquet")
            elif imp.get("tipo") != "partes" \
                    or list(imp.get("arquivos") or []) != list(arquivos):
                problemas.append(
                    f"importação de '{nome}' não lista as partes "
                    f"publicadas {list(arquivos)} (apontaria para "
                    "arquivo inexistente)")
    else:
        dims, fatos = contexto.get("dims", {}), contexto.get("fatos", {})
        pontes = contexto.get("pontes") or {}
        calendario = contexto.get("calendario")
        esperado = {}
        for nome, df in {**fatos, **dims, **pontes}.items():
            esperado[nome] = ([str(c) for c in df.columns], len(df))
        if calendario is not None and len(calendario):
            esperado["dim_calendario"] = (
                [str(c) for c in calendario.columns], len(calendario))
        modelo = projeto.get("modelo") or {}
        fatos_cfg = modelo.get("fatos") or {}
        rel_esperadas = {}
        dias = (set(pd.to_datetime(calendario["data"]))
                if calendario is not None and len(calendario)
                else set())
        for nf, df in fatos.items():
            f = fatos_cfg.get(nf) or {}
            for nd in cfg._lista(f.get("dimensoes")):
                if nd in dims:
                    sk = str(dims[nd].columns[0])
                    if sk in df:
                        rel_esperadas[(nf, sk, nd, sk, True)] = int(
                            (df[sk] == -1).sum())
            if f.get("data") and dias and "data" in df:
                rel_esperadas[(nf, "data", "dim_calendario", "data",
                               True)] = int(
                    (~pd.to_datetime(df["data"], errors="coerce")
                     .isin(dias)).sum())
            for papel in cfg._lista(f.get("datas_papel")):
                if dias and papel in df:
                    rel_esperadas[(nf, papel, "dim_calendario",
                                   "data", False)] = int(
                        (~pd.to_datetime(df[papel], errors="coerce")
                         .isin(dias)).sum())
            ja_ligadas = {nd for nd in cfg._lista(f.get("dimensoes"))
                          if nd in dims}
            for entrada in cfg._lista(f.get("papeis_dimensao")):
                if not isinstance(entrada, dict):
                    continue
                nd, papel = (entrada.get("dimensao"),
                             entrada.get("papel"))
                if nd not in dims or not papel:
                    continue
                sk_dim = str(dims[nd].columns[0])
                sk_papel = f"{sk_dim}_{papel}"
                if sk_papel not in df:
                    continue
                ativa = nd not in ja_ligadas
                ja_ligadas.add(nd)
                rel_esperadas[(nf, sk_papel, nd, sk_dim,
                               ativa)] = int((df[sk_papel] == -1).sum())
        pontes_cfg = modelo.get("pontes") or {}
        for np_, df in pontes.items():
            pcfg = pontes_cfg.get(np_) or {}
            nf_p, nd_p = pcfg.get("fato"), pcfg.get("dimensao")
            if nf_p not in fatos or nd_p not in dims:
                continue
            grao_p = [g for g in cfg._lista(
                (fatos_cfg.get(nf_p) or {}).get("grao"))
                if g in fatos[nf_p] and g in df]
            if grao_p:
                chaves = set(map(tuple, df[grao_p].itertuples(
                    index=False, name=None)))
                rel_esperadas[(nf_p, grao_p[0], np_, grao_p[0],
                               True)] = int(sum(
                    tuple(linha) not in chaves
                    for linha in fatos[nf_p][grao_p].itertuples(
                        index=False, name=None)))
            sk_p = str(dims[nd_p].columns[0])
            if sk_p in df:
                rel_esperadas[(np_, sk_p, nd_p, sk_p, True)] = int(
                    (df[sk_p] == -1).sum())
        from motor_lake.particoes import particoes_declaradas
        for nome, colunas in particoes_declaradas(projeto).items():
            if not colunas or nome not in tabelas_html:
                continue
            imp = tabelas_html[nome].get("importacao") or {}
            if imp.get("tipo") != "pasta_hive" \
                    or list(imp.get("colunas_particao") or []) \
                    != list(colunas):
                problemas.append(
                    f"tabela particionada '{nome}' não aponta para "
                    f"a pasta Hive publicada (partição {colunas})")

    if set(tabelas_html) != set(esperado):
        problemas.append(
            f"tabelas do HTML {sorted(tabelas_html)} != publicadas "
            f"{sorted(esperado)}")
    for nome, (colunas, linhas) in esperado.items():
        tabela = tabelas_html.get(nome)
        if tabela is None:
            continue
        if [c["nome"] for c in tabela["colunas"]] != colunas:
            problemas.append(f"colunas de '{nome}' no HTML divergem "
                             "das publicadas")
        if tabela.get("linhas_publicadas") != linhas:
            problemas.append(
                f"linhas publicadas de '{nome}' no HTML "
                f"({tabela.get('linhas_publicadas')}) != publicado "
                f"({linhas})")
        esperado_linhas = linhas - 1 if tabela.get(
            "membro_desconhecido") else linhas
        if tabela.get("linhas") != esperado_linhas:
            problemas.append(
                f"linhas de '{nome}' no HTML ({tabela.get('linhas')})"
                f" != membros reais ({esperado_linhas}; membro -1 "
                "precisa estar explícito)")

    rel_html = {}
    for r in dados.get("relacoes") or []:
        chave = (r["fato"], r["col_fato"], r["dim"], r["col_dim"],
                 bool(r.get("ativa", True)))
        if chave in rel_html:
            problemas.append(f"relação {chave} duplicada no HTML")
        rel_html[chave] = r
        if r.get("pct", 0) > 1:
            problemas.append(f"relação {chave} com percentual sem "
                             "par acima de 100%")
        origem = esperado.get(r["fato"], (None, 0))[1]
        if origem and r.get("sem_par", 0) > origem:
            problemas.append(
                f"relação {chave} anuncia {r['sem_par']} sem par "
                f"para origem de {origem} linhas")
    if set(rel_html) != set(rel_esperadas):
        problemas.append(
            "relações do HTML (ativas/inativas) divergem das "
            f"publicadas: só no HTML {sorted(set(rel_html) - set(rel_esperadas))}, "
            f"só no publicado {sorted(set(rel_esperadas) - set(rel_html))}")
    else:
        for chave, sem_par in rel_esperadas.items():
            if rel_html[chave].get("sem_par") != sem_par:
                problemas.append(
                    f"sem par da relação {chave} no HTML "
                    f"({rel_html[chave].get('sem_par')}) != publicado "
                    f"({sem_par})")

    ligadas = {r["dim"] for r in dados.get("relacoes") or []} \
        | {r["fato"] for r in dados.get("relacoes") or []}
    for tabela in dados.get("tabelas") or []:
        if tabela["tipo"] in ("dimensao", "calendario", "ponte") \
                and tabela["nome"] not in ligadas \
                and not tabela.get("desconectada"):
            problemas.append(
                f"dimensão '{tabela['nome']}' desconectada sem "
                "aviso no HTML")

    modelo_cfg = projeto.get("modelo") or {}
    pontes_html = {t["nome"] for t in dados.get("tabelas") or []
                   if t.get("tipo") == "ponte"}
    if pontes_html != set(modelo_cfg.get("pontes") or {}):
        problemas.append(
            "pontes M:N declaradas não estão todas no HTML: "
            f"declaradas {sorted(modelo_cfg.get('pontes') or {})}, "
            f"na página {sorted(pontes_html)}")
    papeis_decl = {(nf, e.get("dimensao"), e.get("papel"))
                   for nf, f in (modelo_cfg.get("fatos")
                                 or {}).items()
                   for e in cfg._lista((f or {}).get(
                       "papeis_dimensao"))
                   if isinstance(e, dict)}
    papeis_html = {(r["fato"], r["dim"], r.get("papel"))
                   for r in dados.get("relacoes") or []
                   if r.get("tipo_relacao") == "papel_dimensao"}
    if papeis_html != papeis_decl:
        problemas.append(
            "papéis de dimensão declarados não estão todos no "
            f"HTML como relação nomeada: declarados "
            f"{sorted(map(str, papeis_decl))}, na página "
            f"{sorted(map(str, papeis_html))}")
    # Gold SQL: hierarquia/RLS publicados têm de estar na página
    if tabelas_gold:
        hier_gold = {h["nome"] for h in gold.get("hierarquias")
                     or []}
        hier_pagina = {h["nome"] for h in
                       (dados.get("hierarquias") or {}).get(
                           "hierarquias") or []}
        if hier_pagina != hier_gold:
            problemas.append(
                "hierarquias publicadas na Gold SQL não estão "
                f"todas no HTML: publicadas {sorted(hier_gold)}, "
                f"na página {sorted(hier_pagina)}")
        papeis_gold = {p_["nome"] for p_ in gold.get("seguranca")
                       or []}
        papeis_pagina = {p_["nome"] for p_ in
                         (dados.get("seguranca") or {}).get(
                             "papeis") or []}
        if papeis_pagina != papeis_gold:
            problemas.append(
                "papéis RLS/OLS publicados na Gold SQL não estão "
                f"todos no HTML: publicados {sorted(papeis_gold)}, "
                f"na página {sorted(papeis_pagina)}")

    from motor_lake.hierarquias import hierarquias_declaradas
    from motor_lake.incremental_refresh import incremental_declarado
    from motor_lake.particoes import particoes_declaradas
    from motor_lake.seguranca_modelo import papeis_declarados
    # Esperado = declarado no projeto UNIDO ao publicado na Gold
    # SQL: no caminho SQL o projeto convertido pode vir sem as
    # declarações (modelo {}), e hierarquia/papel legítimos da
    # Gold não são divergência. Declarado que some da página
    # continua reprovando nomeado.
    papeis_esperados = set(papeis_declarados(projeto)) | {
        p_["nome"] for p_ in gold.get("seguranca") or []}
    papeis_html = {p["nome"] for p in
                   (dados.get("seguranca") or {}).get("papeis") or []}
    if papeis_html != papeis_esperados:
        problemas.append(
            "papéis RLS/OLS declarados/publicados não estão todos "
            f"no HTML: esperados {sorted(papeis_esperados)}, "
            f"na página {sorted(papeis_html)}")
    hier_esperadas = set(hierarquias_declaradas(projeto)) | {
        h["nome"] for h in gold.get("hierarquias") or []}
    hier_html = {h["nome"] for h in
                 (dados.get("hierarquias") or {}).get("hierarquias")
                 or []}
    if hier_html != hier_esperadas:
        problemas.append(
            "hierarquias declaradas/publicadas não estão todas "
            f"no HTML: esperadas {sorted(hier_esperadas)}, "
            f"na página {sorted(hier_html)}")
    if set((dados.get("particoes") or {}).keys()) != set(
            particoes_declaradas(projeto)):
        problemas.append("partições declaradas não estão todas "
                         "no HTML")
    inc_html = {t["fato"] for t in
                (dados.get("incremental") or {}).get("tabelas") or []}
    if inc_html != set(incremental_declarado(projeto)):
        problemas.append("incremental/partições do Power BI "
                         "declarados não estão todos no HTML")

    info_cal = dados.get("calendario_info") or {}
    if info_cal.get("marcar") and info_cal.get("continuo") is not True:
        problemas.append(
            "HTML manda marcar calendário como tabela de datas sem "
            "continuidade comprovada")
    return problemas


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


def _importacao_relacional(gold, nome, meta):
    """Importação Parquet real no guia relacional (partes ≠ arquivo).

    Fato grande sai em partes (nome__part-*.parquet): apontar para
    nome.parquet seria mandar importar o que não existe.
    """
    arquivos = (gold.get("arquivos_modelo") or {}).get(nome) \
        or meta.get("arquivos") or [f"{nome}.parquet"]
    if list(arquivos) == [f"{nome}.parquet"]:
        return (f"<p>Importação Parquet: arquivo "
                f"<code>{html.escape(arquivos[0])}</code></p>")
    lista = ", ".join(f"<code>{html.escape(a)}</code>"
                      for a in arquivos[:3])
    return (f"<p>Importação Parquet: {len(arquivos)} parte(s) na "
            f"pasta do modelo ({lista}"
            f"{', ...' if len(arquivos) > 3 else ''}) — não existe "
            f"<code>{html.escape(nome)}.parquet</code>; importe "
            "juntando as partes (Obter dados → Pasta, filtrando o "
            f"prefixo {html.escape(nome)}__) e renomeie a consulta "
            f"para {html.escape(nome)}</p>")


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
            + _importacao_relacional(gold, tnome, meta)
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
      <span><i style="background:#7A4E2D"></i>Ponte M:N (liga fato a dimensão muitos-para-muitos)</span>
      <span>🔑 chave · 🔗 liga na dimensão · Σ medida · 🔒 dado pessoal · ◇ chave degenerada (identifica o pai, sem ligar fato em fato)</span>
      <span><b style="color:var(--suave)">┄┄</b> relação inativa (data de papel/papel de dimensão/herdada: usar USERELATIONSHIP)</span>
      <span><b style="color:var(--verde)">━</b> todas ligadas <b style="color:var(--ambar)">━</b> menos de 5% sem par <b style="color:var(--vermelho)">━</b> 5% ou mais sem par</span>
      <span><b>┄</b> relação <b>inativa</b> de data/papel de dimensão (tracejada é o esperado: ativada na medida com USERELATIONSHIP)</span>
      <span>⚠ dimensão desconectada (não filtra fato nenhum)</span>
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
const COR = {fato: "#1F3864", dimensao: "#4472C4", calendario: "#2E7D7A", ponte: "#7A4E2D"};
const COR_REL = {ok: "#2E7D32", aviso: "#8A5A00", erro: "#C00000"};
const TIPO = {fato: "Fato", dimensao: "Dimensão", calendario: "Calendário", ponte: "Ponte M:N"};
const LARG = 250, CAB = 40, LIN = 21, MAX_COL = 12;
const fatos = D.tabelas.filter(t => t.tipo === "fato");
const porNome = Object.fromEntries(D.tabelas.map(t => [t.nome, t]));

document.getElementById("titulo").textContent = `Star schema — ${D.projeto}`;
const relAtivas = D.relacoes.filter(r => r.ativa !== false);
const relInativas = D.relacoes.filter(r => r.ativa === false);
document.getElementById("subtitulo").textContent =
  `${fatos.length} fato(s) e ${D.tabelas.length - fatos.length} dimensão(ões) · ${relAtivas.length} relação(ões) ativa(s)` +
  (relInativas.length ? ` e ${relInativas.length} inativa(s) (data/papel de dimensão)` : "") +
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
    const inativa = r.ativa === false;
    return `<g class="rel${relSel === D.relacoes.indexOf(r) ? " sel" : ""}${apagada ? " apagado" : ""}" data-rel="${D.relacoes.indexOf(r)}" tabindex="0" role="button" aria-label="Relação ${inativa ? "inativa " : ""}${esc(r.dim)}[${esc(r.col_dim)}] um para muitos ${esc(r.fato)}[${esc(r.col_fato)}]. Enter para ver o detalhe.">
      <path class="linha" d="${caminho}" stroke="${cor}"${inativa ? ' stroke-dasharray="7 5"' : ""}/><path class="toque" d="${caminho}"/>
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
    const sub = (t.tipo === "fato" || t.tipo === "ponte" ? `${fmt(t.linhas_publicadas)} linhas`
      : t.tipo === "calendario"
        ? `${fmt(t.linhas)} dias${t.membro_desconhecido ? ` + linha -1 = ${fmt(t.linhas_publicadas)} publicadas` : ""}`
        : `${fmt(t.linhas)} membros${t.membro_desconhecido ? ` + linha -1 "Não informado" = ${fmt(t.linhas_publicadas)} publicadas` : ""}`)
      + (t.desconectada ? " · ⚠ desconectada" : "");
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
      <li><b>Ativa no Power BI:</b> ${r.ativa === false ? "não — crie a relação e <b>desmarque</b> \"Tornar esta relação ativa\": ela fica <b>tracejada</b> na Exibição de modelo, e isso é o esperado, não é ligação errada. Só filtra na medida que a ativa com <code>USERELATIONSHIP(" + esc(r.fato) + "[" + esc(r.col_fato) + "], " + esc(r.dim) + "[" + esc(r.col_dim) + "])</code> (medidas oficiais na aba Dicionário DAX); sem criar esta relação, a medida dá erro no Power BI." : "sim (linha contínua)."}</li>
      ${r.tipo_relacao === "papel_dimensao" ? `<li><b>Papel de dimensão:</b> ${esc(r.papel)} — a mesma dimensão entra com outro significado pela coluna <b>${esc(r.col_fato)}</b>; só uma relação por par fato-dimensão pode ficar ativa.</li>` : ""}
      ${r.tipo_relacao === "fato_ponte" || r.tipo_relacao === "ponte_dimensao" ? `<li><b>Ponte M:N:</b> fato → ponte → dimensão, direção única nos dois lados; o recorte do fato pela dimensão é pela medida oficial da ponte (TREATAS/ponderada pelo peso, aba Dicionário DAX), nunca bidirecional.</li>` : ""}
      ${r.fato_pai ? `<li><b>Origem:</b> dimensão conformada herdada do fato pai <b>${esc(r.fato_pai)}</b> pela chave degenerada do filho.</li>` : ""}
      ${r.papel ? `<li><b>Papel da ligação:</b> ${esc(r.papel)}</li>` : ""}
      <li><b>Linhas do fato sem par:</b> ${fmt(r.sem_par)} (${pct(r.pct)}) <span class="selo ${r.situacao}">${{ok: "todas ligadas", aviso: "poucas sem par", erro: "revisar a fonte"}[r.situacao]}</span></li></ul>
      ${r.instrucao ? `<div class="dica">${esc(r.instrucao)}</div>` : ""}
      <p class="nota">${r.col_dim === "data" ? "Linha sem par aqui = data vazia ou fora do calendário (contada, não some)." : r.tipo_relacao === "fato_ponte" ? "Linha sem par aqui = linha do fato sem nenhuma linha na ponte: fora do recorte pela dimensão da ponte, dentro do total geral." : "Linha sem par (órfã ou chave nula) vai para a linha −1 \"Não informado\" da dimensão: continua no total, nada some."}</p>`;
    return;
  }
  if (!selecionada) {
    lado.innerHTML = `<h2>Como ler o desenho</h2>
      <ul><li><b>No centro</b>, os fatos (★): cada linha é um acontecimento com números (um acontecimento registrado).</li>
      <li><b>Em volta</b>, as dimensões: quem, o quê, onde, quando. Elas <b>filtram</b> o fato.</li>
      <li>Cada linha liga a <b>chave 🔑</b> da dimensão (lado <b>1</b>) à coluna <b>🔗</b> do fato (lado <b>*</b>). A seta mostra para onde o filtro anda.</li>
      <li>${fatos.length > 1 ? `Este projeto tem <b>${fatos.length} fatos</b>: é uma <b>constelação</b>, várias estrelas que dividem dimensões. Use <b>Mostrar</b> para ver uma estrela por vez.` : "Uma estrela: um fato e as suas dimensões."}</li></ul>
      <p class="nota">Clique numa tabela para acender só as ligações dela. Clique de novo no fundo para limpar. Linha <b>tracejada</b> = relação inativa de data/papel de dimensão (criar inativa; a medida ativa com USERELATIONSHIP). Tabela <b>ponte M:N</b> fica entre o fato e a dimensão muitos-para-muitos.</p>
      ${(D.avisos || []).length ? `<h3>⚠ Avisos do modelo</h3><ul>${D.avisos.map(a => `<li>${esc(a)}</li>`).join("")}</ul>` : ""}
      <h3>Tabelas</h3>
      <table><caption>Tabelas do modelo</caption><tr><th scope="col">Tabela</th><th scope="col">Papel</th><th scope="col">Linhas publicadas</th></tr>${D.tabelas.map(t =>
        `<tr><td>${esc(t.nome)}${t.desconectada ? " ⚠ desconectada" : ""}</td><td>${TIPO[t.tipo]}</td><td>${fmt(t.linhas_publicadas)}${t.membro_desconhecido ? ` (${fmt(t.linhas)} + linha -1)` : ""}</td></tr>`).join("")}</table>`;
    return;
  }
  const t = porNome[selecionada];
  const rels = D.relacoes.filter(r => r.fato === t.nome || r.dim === t.nome);
  const pessoais = t.colunas.filter(c => c.papel === "pessoal").map(c => c.nome);
  const naoResumir = t.colunas.filter(c => c.nao_resumir).map(c => c.nome);
  const ocultar = t.colunas.filter(c => c.ocultar && c.papel !== "pessoal").map(c => c.nome);
  lado.innerHTML = `<h2>${t.tipo === "fato" ? "★ " : ""}${esc(t.nome)}</h2>
    <p><span class="selo" style="background:${COR[t.tipo]}">${TIPO[t.tipo]}</span> ${fmt(t.linhas_publicadas)} linhas publicadas${t.membro_desconhecido ? ` (${fmt(t.linhas)} ${t.tipo === "calendario" ? "dias" : "membros"} + linha -1 "Não informado")` : ""}</p>
    <p><b>${t.tipo === "fato" ? "Uma linha é" : "Uma linha por"}:</b> ${esc(t.grao)}</p>
    ${t.desconectada ? `<div class="dica">⚠ <b>Dimensão desconectada:</b> nenhuma relação com fato nenhum — ela <b>não filtra nada</b> no Power BI${t.desconectada_esperada ? " (esperado: é o mapa de acesso do RLS dinâmico; deixe sem relacionamento e oculta)" : ". Declare a ligação em modelo.fatos.&lt;fato&gt;.dimensoes ou tire a dimensão do modelo"}.</div>` : ""}
    ${t.medidas.length ? `<p><b>Medidas (Σ):</b> ${t.medidas.map(esc).join(", ")}</p>` : ""}
    ${t.ponte ? `<div class="dica"><b>Ponte M:N:</b> liga <b>${esc(t.ponte.fato)}</b> a <b>${esc(t.ponte.dimensao)}</b> (cada linha do fato pode ter vários membros da dimensão). ${t.ponte.peso ? "Peso de alocação <b>" + esc(t.ponte.peso) + "</b>: a medida ponderada oficial reparte o fato pelo peso — somar o fato direto por esta dimensão duplicaria." : "Sem peso: a medida oficial via ponte (TREATAS) conta cada linha do fato uma vez no recorte."} Órfãs na ponte (membro -1): <b>${fmt(t.ponte.orfas)}</b>.</div>` : ""}
    <h3>${t.tipo === "fato" ? "Filtrado por" : "Filtra"}</h3>
    <ul>${rels.map(r => `<li>${esc(t.tipo === "fato" ? r.dim : r.fato)}${r.ativa === false ? " (inativa, " + esc(r.col_fato) + (r.papel ? ", papel " + esc(r.papel) : "") + ")" : ""} <span class="selo ${r.situacao}">${r.sem_par ? fmt(r.sem_par) + " sem par" : "ok"}</span></li>`).join("") || "<li>nenhuma relação</li>"}</ul>
    ${ocultar.length ? `<div class="dica">Ocultar na exibição de relatório: <b>${ocultar.map(esc).join(", ")}</b> (chave de ligação, não campo de análise).</div>` : ""}
    ${naoResumir.length ? `<div class="dica">Numérico de ${t.tipo === "calendario" ? "calendário" : "dimensão"}: <b>${naoResumir.map(esc).join(", ")}</b> → <span class="botao-pbi">Ferramentas de coluna</span> → <span class="botao-pbi">Resumo padrão</span> → <b>Não resumir</b> (senão arrastar soma e gera total errado em silêncio).</div>` : ""}
    ${pessoais.length ? `<div class="dica">🔒 <b>${pessoais.map(esc).join(", ")}</b> parece dado pessoal. No Power BI: botão direito → <span class="botao-pbi">Ocultar na exibição de relatório</span>.</div>` : ""}
    ${(t.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")}
    ${(t.chaves_degeneradas || []).length ? `<div class="dica">◇ <b>${t.chaves_degeneradas.map(esc).join(", ")}</b> é chave degenerada: identifica o registro do fato pai sem ligar fato em fato. Oculte a coluna e conte pais distintos com <code>DISTINCTCOUNT(${esc(t.nome)}[${esc(t.chaves_degeneradas[0])}])</code>; filtre pelas dimensões herdadas do pai.</div>` : ""}
    <h3>Colunas (${t.colunas.length})</h3>
    <table><caption>Colunas da tabela selecionada</caption><tr><th scope="col"><span class="sr">Ícone</span></th><th scope="col">Coluna</th><th scope="col">Papel</th></tr>${t.colunas.map(c => `<tr><td>${c.icone}</td><td>${esc(c.nome)}</td><td>${
      {chave: "🔑 chave", grao: "🔑 grão", liga: "🔗 liga", liga_papel: "🔗 data de papel (inativa)", degenerada: "◇ degenerada", medida: "Σ medida", pessoal: "🔒 pessoal", atributo: "descreve"}[c.papel]}${c.ocultar ? " · ocultar" : ""}${c.nao_resumir ? " · Não resumir" : ""}</td></tr>`).join("")}</table>`;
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
const tabelasOrdem = [...fatos, ...D.tabelas.filter(t => t.tipo !== "fato")];
// Importação pelo layout REAL publicado: arquivo único, pasta Hive
// particionada (modelo/<tabela>/coluna=valor/dados.parquet) ou
// partes (fato__ano=AAAA__part-*.parquet). Nunca apontar tabela
// particionada para um <tabela>.parquet que não existe.
const caminhoTabela = t => {
  const imp = t.importacao || {tipo: "arquivo", arquivo: t.nome + ".parquet"};
  if (imp.tipo === "pasta_hive") return pastaModelo() + barra + imp.pasta;
  if (imp.tipo === "partes") return pastaModelo();
  return pastaModelo() + barra + imp.arquivo;
};
const mPastaHive = t => {
  const imp = t.importacao, caminho = caminhoTabela(t).replace(/"/g, '""');
  const extras = imp.colunas_particao.map(c =>
    `    Com_${c} = Table.AddColumn(${c === imp.colunas_particao[0] ? "ComDados" : "Com_" + imp.colunas_particao[imp.colunas_particao.indexOf(c) - 1]}, "${c}", each try Text.BetweenDelimiters([Folder Path], "${c}=", "${barra === "\\" ? "\\" : "/"}") otherwise null),`).join("\n");
  const ultima = "Com_" + imp.colunas_particao[imp.colunas_particao.length - 1];
  return `let\n    Arquivos = Folder.Files("${caminho}"),\n    Parquets = Table.SelectRows(Arquivos, each Text.EndsWith(Text.Lower([Name]), ".parquet")),\n    ComDados = Table.AddColumn(Parquets, "Dados", each Parquet.Document([Content])),\n${extras}\n    Expandido = Table.ExpandTableColumn(${ultima}, "Dados", Table.ColumnNames(${ultima}{0}[Dados])),\n    Resultado = Table.RemoveColumns(Expandido, {"Content", "Name", "Extension", "Date accessed", "Date modified", "Date created", "Attributes", "Folder Path"})\nin\n    Resultado`;
};
const mPartes = t => {
  const caminho = pastaModelo().replace(/"/g, '""');
  return `let\n    Arquivos = Folder.Files("${caminho}"),\n    Partes = Table.SelectRows(Arquivos, each Text.StartsWith([Name], "${t.nome}__") and Text.EndsWith(Text.Lower([Name]), ".parquet")),\n    ComDados = Table.AddColumn(Partes, "Dados", each Parquet.Document([Content])),\n    Resultado = Table.Combine(ComDados[Dados])\nin\n    Resultado`;
};
const importacaoHtml = t => {
  const imp = t.importacao || {tipo: "arquivo"};
  const caminho = caminhoTabela(t);
  if (imp.tipo === "pasta_hive") return `<div class="dica"><b>${esc(t.nome)}</b> é <b>particionada</b> por ${imp.colunas_particao.map(c => `<b>${esc(c)}</b>`).join(", ")}: o publicado é a <b>pasta Hive</b> abaixo (subpastas <code>${imp.colunas_particao.map(c => esc(c) + "=&lt;valor&gt;").join(barra)}</code> com <code>dados.parquet</code> dentro), <b>não</b> existe <code>${esc(t.nome)}.parquet</code>. Importe pela pasta: <span class="botao-pbi">Obter dados</span> → <span class="botao-pbi">Consulta Nula</span> → <span class="botao-pbi">Editor Avançado</span> → cole a expressão M (botão Copiar) → <span class="botao-pbi">Concluído</span> e renomeie a consulta para <b>${esc(t.nome)}</b>. A coluna de partição volta como texto extraído do nome da pasta: confira o tipo (ex.: ano → Número inteiro) em <span class="botao-pbi">Transformar dados</span>.</div>
    <div class="linha-copiar"><code>${esc(caminho)}</code><button class="copiar" type="button" data-texto="${esc(caminho)}">Copiar pasta</button></div>
    <pre>${esc(mPastaHive(t))}</pre><button class="copiar" type="button" data-texto="${esc(mPastaHive(t))}">Copiar expressão M de ${esc(t.nome)}</button>`;
  if (imp.tipo === "partes") return `<div class="dica"><b>${esc(t.nome)}</b> foi publicado em <b>${imp.arquivos.length} parte(s)</b> (${imp.arquivos.slice(0, 3).map(a => `<code>${esc(a)}</code>`).join(", ")}${imp.arquivos.length > 3 ? ", ..." : ""}) na pasta do modelo — <b>não</b> existe <code>${esc(t.nome)}.parquet</code>. Importe juntando as partes: <span class="botao-pbi">Obter dados</span> → <span class="botao-pbi">Consulta Nula</span> → <span class="botao-pbi">Editor Avançado</span> → cole a expressão M (botão Copiar) → <span class="botao-pbi">Concluído</span> e renomeie a consulta para <b>${esc(t.nome)}</b>.</div>
    <div class="linha-copiar"><code>${esc(caminho)}</code><button class="copiar" type="button" data-texto="${esc(caminho)}">Copiar pasta</button></div>
    <pre>${esc(mPartes(t))}</pre><button class="copiar" type="button" data-texto="${esc(mPartes(t))}">Copiar expressão M de ${esc(t.nome)}</button>`;
  return `<div class="linha-copiar"><code>${esc(caminho)}</code><button class="copiar" type="button" data-texto="${esc(caminho)}">Copiar</button></div>`;
};
const guardar = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
const ler = k => { try { return localStorage.getItem(k); } catch (e) { return null; } };
// Medidas básicas vêm do catálogo DAX (D.dax.basicas): mesma agregação
// oficial da aba Dicionário DAX — nota/preço/taxa/distintos/estoque
// nunca somam aqui divergindo do catálogo. Sem catálogo, nenhuma básica
// é inventada por heurística de nome.
const dax = (D.dax && D.dax.basicas) || [];const calendario = D.tabelas.some(t => t.tipo === "calendario");
const calCols = (D.tabelas.find(t => t.tipo === "calendario") || {colunas: []}).colunas.map(c => c.nome);
const calInfo = D.calendario_info || {marcar: false, motivo: "continuidade não comprovada"};
const calTemDesconhecido = calCols.includes("status_data");
const pessoais = D.tabelas.flatMap(t => t.colunas.filter(c => c.papel === "pessoal").map(c => `${t.nome}[${c.nome}]`));
const calSql = D.calendario || {};
const calTetoHtml = D.modelo_sql && calendario ? `<div class="dica"><b>Intervalo do calendário:</b> ${esc(calSql.inicio || "–")} a ${esc(calSql.fim || "–")}. <b>Teto de data futura:</b> ${calSql.teto_data_futura ? esc(calSql.teto_data_futura) + " (" + esc(calSql.origem_teto || "") + ")" : "sem teto (declarado)"}${calSql.piso_data_passada ? " · <b>piso:</b> " + esc(calSql.piso_data_passada) : ""}. Data fora do intervalo não estica o calendário nem some: a linha cai no membro <b>-1</b> e fica contada abaixo.</div>` +
  (calSql.datas_fora_do_intervalo || []).map(x => `<div class="dica">⚠ <b>${esc(x.fato)}.${esc(x.coluna)}</b>: ${fmt(x.acima_do_teto)} linha(s) acima do teto${x.menor_acima_do_teto ? " (" + esc(x.menor_acima_do_teto) + " a " + esc(x.maior_acima_do_teto) + ")" : ""}${x.abaixo_do_piso ? " e " + fmt(x.abaixo_do_piso) + " abaixo do piso" : ""} caíram no -1. ${esc(x.tratamento)}</div>`).join("") : "";
const medidasDimensao = D.tabelas.flatMap(t => (t.medidas_dimensao || []).map(m => `${t.nome}[${m}]`));
const degeneradasHtml = D.tabelas.flatMap(t => (t.chaves_degeneradas || []).map(c => `${t.nome}[${c}]`));
const datasPapelCruas = D.tabelas.flatMap(t => (t.datas_papel || []).map(d => `${t.nome}[${d.coluna}] (use ${d.sk} inativa)`));
const naoResumir = [...new Set([...medidasDimensao, ...D.tabelas.filter(t => t.tipo !== "fato")
  .flatMap(t => t.colunas.filter(c => c.nao_resumir).map(c => `${t.nome}[${c.nome}]`))])];
const ocultarDims = D.tabelas.filter(t => t.tipo !== "fato")
  .flatMap(t => t.colunas.filter(c => c.ocultar && c.papel !== "pessoal").map(c => `${t.nome}[${c.nome}]`));
const desconectadas = D.tabelas.filter(t => t.desconectada);
const seguranca = D.seguranca || {declarada: false, papeis: []};
const hierarquias = D.hierarquias || {declaradas: false, hierarquias: [], paginas: []};
const particoesDecl = D.particoes || {};
const incremental = D.incremental || {declarado: false, tabelas: []};
const MOTIVO_NAO_PUBLICADA = {
  fato_fato: "fato ligado a fato não vira relação no star schema (a chave fica degenerada no fato filho; ele não herda as dimensões do pai — declare as dimensões no filho se precisar filtrar por elas)",
  dimensao_nao_publicada: "dimensão declarada não foi publicada nesta rodada",
  coluna_ligacao_ausente_no_fato: "coluna de ligação não está na tabela publicada",
  sem_calendario_publicado: "sem calendário publicado nesta rodada",
};

const passos = [
  ["Importar as tabelas (" + D.tabelas.length + " tabelas publicadas)", `
    <ol class="cliques">
      <li>Abra o <b>Power BI Desktop</b> → <span class="botao-pbi">Relatório em branco</span>.</li>
      <li>Para cada <b>arquivo .parquet</b> da lista abaixo: aba <span class="botao-pbi">Página Inicial</span> → <span class="botao-pbi">Obter dados</span> → <span class="botao-pbi">Mais...</span> → busque <b>Parquet</b> → <span class="botao-pbi">Conectar</span> → no campo <b>URL</b>, cole o caminho (botão <b>Copiar</b>) → <span class="botao-pbi">OK</span> → <span class="botao-pbi">Carregar</span>.</li>
      <li>Tabela <b>particionada</b> (pasta Hive ou partes) não tem arquivo único: siga a instrução própria dela abaixo (expressão M pronta para copiar) e renomeie a consulta com o nome da tabela.</li>
      <li><b>O que esperar:</b> cada tabela aparece no painel <b>Dados</b>, à direita, com o nome exato desta página.</li>
    </ol>
    ${tabelasOrdem.map(importacaoHtml).join("")}
    <div class="dica"><b>Se o Parquet recusar o caminho:</b> <span class="botao-pbi">Obter dados</span> → <span class="botao-pbi">Consulta Nula</span> → <span class="botao-pbi">Editor Avançado</span> → cole <code>let Fonte = Parquet.Document(File.Contents("CAMINHO")) in Fonte</code> trocando CAMINHO pelo arquivo → <span class="botao-pbi">Concluído</span>. Renomeie a consulta com o nome da tabela (ex.: o nome do fato deste projeto).</div>
    <div class="dica"><b>Erro comum:</b> "o arquivo não foi encontrado" = a esteira rodou de novo e trocou a pasta enquanto o Power BI lia. Feche o Power BI, rode a esteira, abra de novo. Para atualizar depois: <span class="botao-pbi">Página Inicial</span> → <span class="botao-pbi">Atualizar</span>.</div>`],
  ["Desligar a detecção automática de relações", `
    <p>O Power BI tenta adivinhar relações pelo nome da coluna e às vezes erra (liga fato com fato). Melhor criar você mesmo:</p>
    <ol class="cliques"><li><span class="botao-pbi">Arquivo</span> → <span class="botao-pbi">Opções e configurações</span> → <span class="botao-pbi">Opções</span> → <span class="botao-pbi">Carregamento de dados</span> (em ARQUIVO ATUAL).</li>
    <li>Desmarque <b>Detectar automaticamente novas relações após o carregamento dos dados</b> → <span class="botao-pbi">OK</span>.</li>
    <li>Se já carregou: <span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Gerenciar relações</span> → apague as que não estão na lista do passo 3.</li></ol>`],
  ["Criar as " + D.relacoes.length + " relações (" + relAtivas.length + " ativa(s)" + (relInativas.length ? " + " + relInativas.length + " inativa(s) de data/papel de dimensão" : "") + ")", `
    <ol class="cliques"><li>Barra da esquerda → terceiro ícone, <span class="botao-pbi">Exibição de modelo</span>.</li>
    <li>Arraste a <b>coluna da dimensão</b> (lado 1) e solte em cima da <b>coluna do fato</b> (lado *).</li>
    <li>Na janela que abre, confira a <b>Cardinalidade</b> e a <b>Direção do filtro cruzado</b> da tabela abaixo (em geral Muitos para um e Única; ponte M:N tem o lado dela nomeado) · <b>Tornar esta relação ativa</b> conforme a coluna <b>Ativa</b> → <span class="botao-pbi">OK</span>.</li></ol>
    <table><caption>Relacionamentos para criar no Power BI</caption><tr><th scope="col">Arraste daqui (dimensão, lado 1)</th><th scope="col">para cá (fato, lado *)</th><th scope="col">Cardinalidade</th><th scope="col">Direção</th><th scope="col">Ativa</th><th scope="col">Situação no gold</th></tr>
    ${D.relacoes.map(r => `<tr><td>${esc(r.dim)}[${esc((r.colunas_dim || [r.col_dim]).join(", "))}]</td><td>${esc(r.fato)}[${esc((r.colunas_fato || [r.col_fato]).join(", "))}]</td><td>${{muitos_para_um: "Muitos para um (*:1)", um_para_um: "Um para um (1:1)", um_para_muitos: "Um para muitos (1:*)", muitos_para_muitos: "Muitos para muitos (*:*)"}[r.cardinalidade] || "Muitos para um (*:1)"}</td><td>${r.direcao_filtro === "nenhuma_automatica" ? "Nenhuma automática" : "Única"}</td><td>${r.ativa === false ? "<b>Inativa</b> (desmarque \"Tornar esta relação ativa\")" : "Ativa"}</td><td><span class="selo ${r.situacao}">${r.sem_par ? fmt(r.sem_par) + " sem par (" + pct(r.pct) + ")" : "todas ligadas"}</span></td></tr>`).join("")}</table>
    ${D.relacoes.filter(r => r.ativa === false || r.tipo_relacao === "papel_dimensao" || r.tipo_relacao === "fato_ponte" || r.tipo_relacao === "ponte_dimensao").map(r => `<div class="dica"><b>${r.ativa === false ? "Relação inativa" : r.tipo_relacao === "papel_dimensao" ? "Papel de dimensão" : "Ponte M:N"} ${esc(r.fato)}[${esc(r.col_fato)}] → ${esc(r.dim)}[${esc(r.col_dim)}]:</b> ${esc(r.instrucao || "crie inativa e use USERELATIONSHIP na medida.")}</div>`).join("")}
    ${desconectadas.length ? `<div class="dica">⚠ <b>Dimensão desconectada:</b> ${desconectadas.map(t => `<b>${esc(t.nome)}</b>${t.desconectada_esperada ? " (mapa de acesso do RLS dinâmico: desconectada de propósito, deixe sem relacionamento e oculta)" : " — nenhuma relação com fato nenhum, <b>não filtra nada</b>; declare a ligação ou tire do modelo"}`).join("; ")}.</div>` : ""}
    ${(D.relacoes_nao_publicadas || []).length && !D.modelo_sql ? `<p><b>Relações declaradas que NÃO foram publicadas</b> (registradas com motivo, nada some em silêncio — não crie estas no Power BI):</p><ul>${D.relacoes_nao_publicadas.map(r => `<li><b>${esc(r.fato)}${r.coluna_fato ? "[" + esc(r.coluna_fato) + "]" : ""}</b> → <b>${esc(r.dim)}${r.coluna_dim ? "[" + esc(r.coluna_dim) + "]" : ""}</b>: ${esc(MOTIVO_NAO_PUBLICADA[r.motivo] || r.motivo || "motivo não registrado")}</li>`).join("")}</ul>` : ""}
    <div class="dica"><b>Nunca</b> ligue um fato a outro fato: fato filho filtra pelas dimensões herdadas do pai e pela chave degenerada (◇), não por relação fato→fato. Linha <b>tracejada</b> é relação inativa de propósito quando está na tabela acima como inativa (data de papel/papel de dimensão/herdada); tracejada fora da tabela, ou aviso de <b>relação ambígua</b>, é ligação errada: confira com a tabela.</div>`],
  ["Organizar o desenho como uma estrela", `
    <ol class="cliques"><li>Na <span class="botao-pbi">Exibição de modelo</span>, arraste ${fatos.length > 1 ? "os fatos" : "o fato"} para o <b>centro</b> e as dimensões em volta (como na aba <b>Desenho</b>).</li>
    ${fatos.length > 1 ? `<li><b>Com ${fatos.length} fatos, crie uma página de layout por estrela:</b> embaixo da tela, clique no <span class="botao-pbi">+</span> (ao lado de "Todas as tabelas") → arraste o fato para a página nova → botão direito no fato → <span class="botao-pbi">Adicionar tabelas relacionadas</span>. Renomeie a página com o nome do fato.</li>` : ""}
    <li><b>O que esperar:</b> ${fatos.length > 1 ? "uma página por fato, cada uma com uma estrela limpa; a página \"Todas as tabelas\" continua com a constelação inteira." : "o fato no meio, as linhas saindo como raios."}</li></ol>`],
  ...(calendario ? [[calInfo.marcar ? "Marcar o calendário como tabela de datas" : "Calendário: ordenar os meses (não marcar como tabela de datas)", `
    ${calInfo.marcar ? `<ol class="cliques"><li>No painel <b>Dados</b>, clique em <b>dim_calendario</b> → aba <span class="botao-pbi">Ferramentas de tabela</span> → <span class="botao-pbi">Marcar como tabela de datas</span> → escolha a coluna <b>data</b> → <span class="botao-pbi">OK</span>. (Conferido na geração: ${esc(calInfo.motivo)}.)</li></ol>`
      : `<div class="dica"><b>Não</b> marque esta dim_calendario como tabela de datas: ${esc(calInfo.motivo)}. A relação com o calendário continua filtrando o fato normalmente${calTemDesconhecido ? "; nas análises temporais, filtre <b>status_data = Valida</b> para a linha -1 não entrar" : ""}. Função de tempo que exigir tabela de datas marcada só entra depois de corrigir a origem/calendário e republicar contínuo — não force a marcação.</div>`}
    <ol class="cliques">
    ${calCols.includes("nome_mes") ? `<li>Clique na coluna <b>nome_mes</b> → <span class="botao-pbi">Ferramentas de coluna</span> → <span class="botao-pbi">Classificar por coluna</span> → <b>mes</b>.${calCols.includes("nome_dia_semana") ? ` Faça o mesmo com <b>nome_dia_semana</b> → <b>${calCols.includes("dia_semana_numero") ? "dia_semana_numero" : "dia_semana_num"}</b>.` : ""}</li>` : ""}
    <li><b>Por quê:</b> sem isso, os meses aparecem em ordem alfabética (abril, agosto, dezembro...)${calInfo.marcar ? " e as funções de tempo do DAX (acumulado no ano, mês anterior) não funcionam." : "."}</li></ol>${calTetoHtml}`]] : []),
  ["Esconder chaves e pôr \"Não resumir\" no numérico de dimensão", `
    <ol class="cliques"><li>Em cada fato, botão direito nas colunas <b>sk_...</b>${calendario ? " e <b>data</b>" : ""} → <span class="botao-pbi">Ocultar na exibição de relatório</span>. Quem monta o gráfico usa as colunas da <b>dimensão</b> (ex.: o nome da categoria), nunca o número da chave.</li>
    ${ocultarDims.length ? `<li>Ocultar também o <b>sk da dimensão/calendário</b> (chave de ligação, não campo de análise): <b>${ocultarDims.map(esc).join(", ")}</b> → botão direito → <span class="botao-pbi">Ocultar na exibição de relatório</span>.</li>` : ""}
    ${naoResumir.length ? `<li><b>Numérico de dimensão/calendário</b> (preço de tabela, estoque, latitude, ano...): <b>${naoResumir.map(esc).join(", ")}</b> → clique na coluna → <span class="botao-pbi">Ferramentas de coluna</span> → <span class="botao-pbi">Resumo padrão</span> → <b>Não resumir</b>. Sem isso, arrastar a coluna <b>soma</b> por padrão e gera total errado em silêncio (o mesmo preço repetido por linha do fato).</li>` : ""}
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
  ["Hierarquias e segurança (RLS/OLS) e partições", `
    ${seguranca.declarada ? `<h3>🔒 Segurança de linha/coluna (RLS/OLS) — ${seguranca.papeis.length} papel(is) declarado(s)</h3>
    <div class="dica"><b>Não pule este passo:</b> replicar o modelo sem os papéis publica <b>todos os dados para todo mundo</b>. Os papéis só valem dentro do Power BI publicado; esta página, o Excel e o Parquet contêm <b>todos os dados, sem filtro de papel</b> — não distribua esses arquivos para quem um papel restringe. Passo a passo completo também em <b>${esc(seguranca.arquivo)}</b>, na mesma pasta.</div>
    <ol class="cliques"><li><span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Gerenciar funções</span> → <span class="botao-pbi">Criar</span>: um papel por nome abaixo.</li>
    <li>Em cada papel, selecione a tabela e cole a expressão DAX dela.</li>
    <li>Objeto oculto (OLS) não tem botão no Power BI Desktop: aplique com <b>Tabular Editor</b> ou TMSL (detalhe no arquivo .md ao lado); ocultar na exibição de relatório <b>não</b> é segurança, é só esconder do painel.</li>
    <li>Publique, atribua pessoas/grupos aos papéis no serviço e teste com <span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Exibir como</span> antes de liberar.</li></ol>
    ${seguranca.papeis.map(p => `<p><b>Papel ${esc(p.nome)}</b>${p.descricao ? " — " + esc(p.descricao) : ""}</p>
      ${Object.entries(p.filtros_dax || {}).map(([tab, expr]) => `<p class="nota">Filtro RLS na tabela <b>${esc(tab)}</b>:</p><pre>${esc(expr)}</pre><button class="copiar" type="button" data-texto="${esc(expr)}">Copiar expressão de ${esc(tab)}</button>`).join("")}
      ${(p.tabelas_ocultas || []).length ? `<p class="nota">Tabelas ocultas para este papel (OLS): <b>${p.tabelas_ocultas.map(esc).join(", ")}</b></p>` : ""}
      ${(p.colunas_ocultas || []).length ? `<p class="nota">Colunas ocultas para este papel (OLS): <b>${p.colunas_ocultas.map(esc).join(", ")}</b></p>` : ""}
      ${(p.medidas_ocultas || []).length ? `<p class="nota">Medidas ocultas para este papel: <b>${p.medidas_ocultas.map(esc).join(", ")}</b></p>` : ""}
      ${(p.dinamicos || []).map(d => `<p class="nota">RLS <b>dinâmico</b>: o mapa <b>${esc(d.tabela_acesso)}</b> (${esc(d.coluna_identidade)} → ${esc(d.coluna_valor)}) decide o que cada ${d.identidade === "grupo" ? "grupo" : "usuário"} vê; deixe o mapa <b>sem relacionamento e oculto</b> — quem não está no mapa não vê nenhuma linha.</p>`).join("")}
      ${(p.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")}`).join("")}`
      : `<h3>🔒 Segurança de linha/coluna (RLS/OLS)</h3><p><b>Nenhum papel de segurança declarado neste projeto</b> (declarado aqui para não perder segurança em silêncio): quem tiver acesso ao modelo publicado vê <b>todas as linhas e colunas</b>. Se precisar restringir (ex.: gerente só vê a região dele), declare em <code>seguranca.papeis</code> na configuração e rode a esteira de novo — os papéis passam a sair nesta página e em <b>${esc(D.projeto)}_seguranca_rls.md</b>. Esta página, o Excel e o Parquet sempre contêm todos os dados, sem filtro de papel.</p>`}
    ${hierarquias.declaradas ? `<h3>Hierarquias e drillthrough declarados</h3>
    <ol class="cliques"><li>Hierarquia: <span class="botao-pbi">Modelagem</span> → <span class="botao-pbi">Nova hierarquia</span> na tabela indicada, arraste os campos <b>nesta ordem</b> (do geral para o detalhe) e renomeie com o nome declarado.</li>
    <li>Drillthrough: crie a página de detalhe e arraste os campos para a área <span class="botao-pbi">Drill-through</span> do painel de visualizações da página.</li></ol>
    ${hierarquias.hierarquias.map(h => `<p><b>Hierarquia ${esc(h.nome)}</b> (tabela <b>${esc(h.tabela)}</b>)${h.descricao ? " — " + esc(h.descricao) : ""}: ${h.niveis.map((n, i) => `${i + 1}. <b>${esc(n.coluna)}</b>${n.rotulo !== n.coluna ? " (rótulo " + esc(n.rotulo) + ")" : ""}`).join(" → ")}</p>${(h.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")}`).join("")}
    ${hierarquias.paginas.map(p => `<p><b>Página de detalhe ${esc(p.nome)}</b>: drillthrough por ${p.campos.map(c => `<b>${esc(c.tabela)}[${esc(c.coluna)}]</b>`).join(", ")}; manter todos os filtros do clique: <b>${p.manter_filtros ? "sim" : "não"}</b>.</p>`).join("")}
    <p class="nota">Hierarquia é ordem de navegação (descer de região para cidade não muda total) e drillthrough <b>não fura segurança</b>: papel RLS/OLS continua valendo na página de detalhe. Passo a passo também em <b>${esc(hierarquias.arquivo)}</b>, na mesma pasta.</p>`
      : `<h3>Hierarquias e drillthrough</h3><p><b>Nenhuma hierarquia/drillthrough declarado neste projeto</b>: a navegação região → cidade / ano → mês → dia fica por montar na mão no Power BI, se quiser. Para sair declarado e conferido nesta página, declare em <code>modelo.hierarquias</code> / <code>modelo.drillthrough</code> e rode a esteira de novo.</p>`}
    ${Object.keys(particoesDecl).length || incremental.declarado ? `<h3>Partições declaradas</h3>
    ${Object.entries(particoesDecl).map(([tab, cols]) => `<p><b>${esc(tab)}</b> particionada por ${cols.map(c => `<b>${esc(c)}</b>`).join(", ")} no Parquet publicado (pasta Hive <code>modelo/${esc(tab)}/${cols.map(c => esc(c) + "=&lt;valor&gt;").join("/")}/dados.parquet</code>): a importação dela está no passo 1, pela pasta — não existe <code>${esc(tab)}.parquet</code>. Partição só organiza o arquivo; número e medida não mudam.</p>`).join("")}
    ${incremental.tabelas.map(t => `<p><b>Incremental refresh de ${esc(t.fato)}</b> (coluna <b>${esc(t.coluna_data)}</b>): arquivar ${esc(t.arquivar.quantidade)} ${esc(t.arquivar.unidade)}, atualizar ${esc(t.atualizar.quantidade)} ${esc(t.atualizar.unidade)}${t.hibrido ? ", hybrid (tempo real DirectQuery, exige Premium/PPU)" : ""}${t.particoes_estimadas ? `, ~${t.particoes_estimadas} partições estimadas no Power BI` : ""}. No Power Query, crie os parâmetros <b>RangeStart</b>/<b>RangeEnd</b> (DateTime) e filtre a consulta com a expressão M abaixo; depois <span class="botao-pbi">Atualização incremental</span> na tabela, com as janelas acima. Correção em linha mais antiga que a janela de atualização <b>não entra</b> e linha mais velha que a janela de arquivo <b>sai do modelo</b>. Passo a passo também em <b>${esc(incremental.arquivo)}</b>.</p><pre>${esc(t.expressao_m)}</pre><button class="copiar" type="button" data-texto="${esc(t.expressao_m)}">Copiar expressão M</button>${(t.avisos || []).map(a => `<div class="dica">⚠ ${esc(a)}</div>`).join("")}`).join("")}`
      : `<h3>Partições</h3><p><b>Nenhuma partição declarada neste projeto</b> (nem chave de partição do Parquet em <code>modelo.particoes</code>, nem incremental refresh em <code>modelo.incremental</code>): cada tabela importa como no passo 1 e a atualização relê tudo. Para declarar, configure e rode a esteira de novo — a instrução passa a sair aqui.</p>`}`],
  ["Conferir se o modelo está certo", `
    <ol class="cliques"><li>Crie uma página de relatório → visual <span class="botao-pbi">Cartão</span> → arraste a medida <b>Linhas ...</b> de cada fato. Os números têm que ser:</li></ol>
    <table><caption>Conferência de linhas por fato</caption><tr><th scope="col">Medida</th><th scope="col">Tem que dar</th></tr>${fatos.map(f => `<tr><td>Linhas ${esc(f.nome.replace(/^fato_/, ""))}</td><td><b>${fmt(f.linhas_publicadas)}</b></td></tr>`).join("")}</table>
    <p class="nota">Dimensões importadas têm que ter: ${D.tabelas.filter(t => t.tipo !== "fato").map(t => `<b>${esc(t.nome)}</b> ${fmt(t.linhas_publicadas)} linhas${t.membro_desconhecido ? ` (${fmt(t.linhas)} + linha -1 "Não informado")` : ""}`).join(" · ")}.</p>
    ${(D.avisos || []).length ? `<div class="dica"><b>Avisos do modelo (não ignore):</b><ul>${D.avisos.map(a => `<li>${esc(a)}</li>`).join("")}</ul></div>` : ""}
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
    <div class="passo"><h2>Data de papel = relação inativa (tracejada)</h2><p>Um fato pode ter mais de uma data (pedido, entrega, pagamento) e um calendário só. A data principal liga <b>ativa</b> (linha contínua); as outras ligam <b>inativas</b> (linha <b>tracejada</b> no desenho e no Power BI — é o esperado, não erro). A medida que analisa pela data de papel ativa a relação com <code>USERELATIONSHIP</code>. Sem criar a relação inativa, essa medida dá erro.</p></div>
  </div>
  <div class="passo"><h2>A estrela: fato no centro, dimensões em volta</h2>
    ${estrelaSvg(["quem", "o quê", "onde", "calendário"], "Uma estrela")}
    <p>É <b>ao contrário</b> do que parece à primeira vista: não são os fatos que ficam em volta. O fato fica no centro porque é ele que todas as dimensões filtram. Cada raio é uma relação <b>1 ──▶ *</b>: uma categoria aparece em muitos acontecimentos.</p></div>
  <div class="passo"><h2>Muitas dimensões? Tudo bem</h2>
    ${estrelaSvg(["quem", "o quê", "onde", "calendário", "canal", "grupo", "responsável"], "Uma estrela com muitas dimensões")}
    <p>Uma estrela aguenta 10, 15 dimensões sem problema: o fato continua no centro e os raios aumentam. Ligar dimensão em dimensão em cadeia (categoria → subcategoria → grupo) é o <b>floco de neve (snowflake)</b>: só entra quando foi <b>declarado</b> (ex.: funcionário → departamento/cargo) e aparece no desenho como relação ativa dimensão → dimensão, para filtrar o fato pelo caminho. Dimensão que aparece <b>sem linha nenhuma</b> está desconectada (⚠ no desenho): ela não filtra nada — não é snowflake, é ligação faltando.</p></div>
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
