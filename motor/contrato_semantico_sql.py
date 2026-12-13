"""Valida regras e metadados SQL antes da captura dos dados."""

from __future__ import annotations

from motor.catalogo import InfoTabela
from motor.silver_sql import normalizar_nome

SEMANTICAS = {
    "identificador", "valor_monetario", "valor_numerico", "quantidade", "percentual",
    "data_hora", "categoria", "status", "texto", "booleano", "geografico", "pessoa", "outro",
}
USOS = {"medida", "dimensao", "chave", "temporal", "filtro", "auditoria", "sensivel", "tecnica", "nao_usar"}
CLASSIFICACOES = {"PUBLICO", "INTERNO", "CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL"}
NORMALIZACOES = {"", "maiusculas", "minusculas"}
MODELOS = {"auto", "estrela", "relacional"}


def _tipo_chave(tipo: str) -> str:
    tipo = str(tipo).casefold()
    if any(x in tipo for x in ("int", "serial", "number")):
        return "inteiro"
    if any(x in tipo for x in ("numeric", "decimal", "float", "double", "real")):
        return "numero"
    if any(x in tipo for x in ("char", "text", "string", "uuid")):
        return "texto"
    if "date" in tipo or "time" in tipo:
        return "data_hora"
    return tipo


def _colunas(info: InfoTabela) -> dict[str, object]:
    return {normalizar_nome(c.nome): c for c in info.colunas}


def _regra_coluna(regra: dict, nome: str) -> dict:
    mapa = metadados_colunas_normalizados(regra)
    return mapa.get(normalizar_nome(nome), {})


def validar_contrato_semantico(infos: list[InfoTabela], cfg_banco: dict) -> list[str]:
    """Retorna todas as lacunas de preflight; nunca infere significado pelo nome da tabela."""
    lacunas: list[str] = []
    exigir_semantica = cfg_banco.get("exigir_metadados_semanticos", True)
    modelo = str(cfg_banco.get("modelo_analitico", "auto")).strip().lower()
    if modelo not in MODELOS:
        return [f"projeto: modelo_analitico invalido ({modelo!r}); opcoes: auto, estrela, relacional"]
    estrategia_chaves = cfg_banco.get("tratamento_chaves_sem_correspondencia", "bloquear")
    if estrategia_chaves not in {"bloquear", "membro_desconhecido"}:
        lacunas.append(
            "projeto: tratamento_chaves_sem_correspondencia deve ser 'bloquear' ou 'membro_desconhecido'"
        )

    # Calendario (teto), hierarquias e seguranca declarados: forma
    # conferida no preflight para declaracao quebrada nao ser ignorada
    # em silencio nem derrubar a rodada depois da captura. A conferencia
    # contra o publicado (tabela/coluna existe na Gold) roda na Gold.
    calendario_cfg = cfg_banco.get("calendario")
    if calendario_cfg is not None:
        if not isinstance(calendario_cfg, dict):
            lacunas.append("projeto: calendario precisa ser um mapa "
                           "(teto_data_futura, max_dias_futuros, sem_teto, "
                           "piso_data_passada)")
        else:
            extras = set(calendario_cfg) - {"teto_data_futura", "max_dias_futuros",
                                            "sem_teto", "piso_data_passada"}
            if extras:
                lacunas.append(f"projeto: calendario com campo(s) desconhecido(s) "
                               f"{sorted(extras)}")
            for campo in ("teto_data_futura", "piso_data_passada"):
                valor = calendario_cfg.get(campo)
                if valor:
                    from datetime import date as _date
                    try:
                        _date.fromisoformat(str(valor).strip())
                    except ValueError:
                        lacunas.append(f"projeto: calendario.{campo} invalida "
                                       f"{valor!r}; use AAAA-MM-DD")
            dias = calendario_cfg.get("max_dias_futuros")
            if dias is not None and (not isinstance(dias, int)
                                     or isinstance(dias, bool) or dias < 0):
                lacunas.append("projeto: calendario.max_dias_futuros precisa "
                               "ser inteiro >= 0")
            if calendario_cfg.get("sem_teto") and (
                    calendario_cfg.get("teto_data_futura") or dias is not None):
                lacunas.append("projeto: calendario.sem_teto conflita com "
                               "teto_data_futura/max_dias_futuros")
    hierarquias_cfg = cfg_banco.get("hierarquias")
    if hierarquias_cfg is not None:
        if not isinstance(hierarquias_cfg, dict) or not hierarquias_cfg:
            lacunas.append("projeto: hierarquias precisa ser um mapa "
                           "nome -> {tabela, niveis}")
        else:
            for nome_h, cfg_h in hierarquias_cfg.items():
                if not isinstance(cfg_h, dict) or not cfg_h.get("tabela") \
                        or not isinstance(cfg_h.get("niveis"), list) \
                        or len(cfg_h.get("niveis") or []) < 2:
                    lacunas.append(f"hierarquia {nome_h}: declare tabela e ao "
                                   "menos 2 niveis (do geral ao detalhe)")
    seguranca_cfg = cfg_banco.get("seguranca")
    if seguranca_cfg is not None:
        papeis_cfg = seguranca_cfg.get("papeis") if isinstance(seguranca_cfg, dict) else None
        if not isinstance(papeis_cfg, dict) or not papeis_cfg:
            lacunas.append("projeto: seguranca.papeis precisa declarar ao "
                           "menos um papel nomeado")
        else:
            for nome_p, cfg_p in papeis_cfg.items():
                if not isinstance(cfg_p, dict) or not (
                        cfg_p.get("filtros") or cfg_p.get("objetos_ocultos")
                        or cfg_p.get("colunas_ocultas")
                        or cfg_p.get("medidas_ocultas")):
                    lacunas.append(f"papel {nome_p}: declare filtros, "
                                   "objetos_ocultos ou medidas_ocultas; papel "
                                   "vazio nao restringe nada")

    regras = cfg_banco.get("regras_tabelas") or {}
    infos_por_nome = {normalizar_nome(info.nome): info for info in infos}
    regras_por_nome = {normalizar_nome(nome): regra for nome, regra in regras.items()}
    papeis: dict[str, str] = {}
    campos: dict[str, dict] = {}

    if exigir_semantica:
        if not str(cfg_banco.get("objetivo_analise", "")).strip():
            lacunas.append("projeto: informe objetivo_analise em linguagem de negocio")
        perguntas = cfg_banco.get("perguntas_negocio") or []
        if not perguntas or not any(str(p).strip() for p in perguntas):
            lacunas.append("projeto: informe ao menos uma pergunta em perguntas_negocio")

    if len(infos_por_nome) != len(infos):
        lacunas.append("escopo: tabelas distintas colidem depois da normalizacao de nomes")

    for info in infos:
        nome = normalizar_nome(info.nome)
        regra = regras_por_nome.get(nome) or {}
        cols = _colunas(info)
        campos[nome] = cols
        papel = str(regra.get("papel", "")).strip().upper()
        papeis[nome] = papel
        if papel and papel not in {"FATO", "DIM", "TABELA"}:
            lacunas.append(f"tabela {info.nome}: papel invalido {papel!r}")
        if modelo == "estrela" and papel not in {"FATO", "DIM"}:
            lacunas.append(f"tabela {info.nome}: modelo estrela exige papel FATO ou DIM declarado")
        if modelo != "relacional" and papel == "TABELA":
            lacunas.append(f"tabela {info.nome}: papel TABELA so pode ser usado no modelo relacional")

        if exigir_semantica:
            if not str(regra.get("descricao", "")).strip():
                lacunas.append(f"tabela {info.nome}: informe descricao")
            if not str(regra.get("regra_negocio", "")).strip():
                lacunas.append(f"tabela {info.nome}: informe regra_negocio ou declare 'sem regra adicional'")
            declaradas = metadados_colunas_normalizados(regra)
            for c in info.colunas:
                meta = declaradas.get(normalizar_nome(c.nome), {})
                prefixo = f"tabela {info.nome}, coluna {c.nome}"
                if not str(meta.get("descricao", "")).strip():
                    lacunas.append(f"{prefixo}: informe descricao")
                if str(meta.get("semantica", "")).strip().lower() not in SEMANTICAS:
                    lacunas.append(f"{prefixo}: semantica ausente/invalida")
                if str(meta.get("uso_analitico", "")).strip().lower() not in USOS:
                    lacunas.append(f"{prefixo}: uso_analitico ausente/invalido")
                if str(meta.get("classificacao", "")).strip().upper() not in CLASSIFICACOES:
                    lacunas.append(f"{prefixo}: classificacao ausente/invalida")
                if str(meta.get("normalizacao", "")).strip().lower() not in NORMALIZACOES:
                    lacunas.append(f"{prefixo}: normalizacao invalida; opcoes: maiusculas ou minusculas")
                agregacao = str(meta.get("agregacao", "")).strip().lower()
                if agregacao and agregacao not in {
                        "soma", "media", "minimo", "maximo", "distintos",
                        "contagem", "unico", "semi_aditiva"}:
                    lacunas.append(
                        f"{prefixo}: agregacao invalida ({agregacao!r}); opcoes: "
                        "soma, media, minimo, maximo, distintos, contagem, "
                        "unico, semi_aditiva")
            extras = set(declaradas) - set(cols)
            if extras:
                lacunas.append(f"tabela {info.nome}: colunas configuradas inexistentes: {', '.join(sorted(extras))}")

        refs = []
        chave_cfg = regra.get("chave") or info.pks
        chaves = [chave_cfg] if isinstance(chave_cfg, str) else list(chave_cfg or [])
        if not chaves:
            lacunas.append(f"tabela {info.nome}: declare chave de rastreabilidade em regras_tabelas ou PK na origem")
        refs.extend(("chave", valor) for valor in chaves)
        for campo, lista in (("obrigatorias", regra.get("obrigatorias") or []),
                             ("positivas", regra.get("positivas") or [])):
            refs.extend((campo, valor) for valor in lista)
        for campo in ("coluna_data", "coluna_incremental", "coluna_desempate"):
            if regra.get(campo):
                refs.append((campo, regra[campo]))
        datas_papel = regra.get("datas_papel")
        if datas_papel is not None:
            if not isinstance(datas_papel, list):
                lacunas.append(f"tabela {info.nome}: datas_papel precisa ser "
                               "uma lista de colunas de data")
            else:
                for valor in datas_papel:
                    refs.append(("datas_papel", valor))
                    if regra.get("coluna_data") and \
                            normalizar_nome(valor) == normalizar_nome(regra["coluna_data"]):
                        lacunas.append(
                            f"tabela {info.nome}: datas_papel contem a "
                            "coluna_data principal; data de papel e a outra data")
        if "herdar_dimensoes" in regra and not isinstance(regra["herdar_dimensoes"], bool):
            lacunas.append(f"tabela {info.nome}: herdar_dimensoes precisa ser "
                           "true ou false")
        for nome_ref, valor in refs:
            ref = normalizar_nome(valor)
            if ref not in cols:
                lacunas.append(f"tabela {info.nome}: {nome_ref} aponta para coluna inexistente {valor!r}")

        chave_normalizadas = [normalizar_nome(x) for x in chaves]
        if papel == "DIM" and modelo in {"estrela", "auto"} and not chaves:
            lacunas.append(f"tabela {info.nome}: declare chave natural para a dimensao")
        if papel == "DIM" and modelo in {"estrela", "auto"} and len(chaves) != 1:
            lacunas.append(f"tabela {info.nome}: a dimensao estrela requer uma chave natural de coluna unica")
        if papel == "FATO" and modelo == "estrela" and not chaves:
            lacunas.append(f"tabela {info.nome}: declare chave de linha/grao para o fato")
        if papel == "FATO" and exigir_semantica and not str(regra.get("grao", "")).strip():
            lacunas.append(f"tabela {info.nome}: declare grao em linguagem de negocio")
        if papel == "DIM" and chaves and exigir_semantica:
            meta_chave = _regra_coluna(regra, chaves[0])
            if str(meta_chave.get("classificacao", "")).upper() in {
                "CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL",
            }:
                lacunas.append(f"tabela {info.nome}: chave natural restrita nao pode ser publicada na dimensao Gold")
        if papel in {"FATO", "DIM"} and chaves and exigir_semantica:
            declaradas = metadados_colunas_normalizados(regra)
            for chave in chaves:
                if normalizar_nome(chave) not in declaradas:
                    lacunas.append(f"tabela {info.nome}: a coluna chave {chave} precisa de metadados semanticos")

        pks_normalizadas = {normalizar_nome(pk) for pk in info.pks}
        if chaves and set(chave_normalizadas) != pks_normalizadas:
            desempate = regra.get("coluna_desempate") or regra.get("coluna_incremental")
            if not desempate:
                lacunas.append(f"tabela {info.nome}: chave de negocio sem unicidade garantida exige coluna_desempate")

    # Relacoes nativas e declaradas passam pelo mesmo preflight estrutural.
    relacoes = [
        {"tabela_origem": info.nome, **fk}
        for info in infos for fk in info.fks
    ] + list(cfg_banco.get("relacionamentos") or [])
    relacoes_validas = []
    for rel in relacoes:
        origem_nome = normalizar_nome(rel.get("tabela_origem", ""))
        destino_nome = normalizar_nome(rel.get("tabela_destino", ""))
        origem = infos_por_nome.get(origem_nome)
        destino = infos_por_nome.get(destino_nome)
        coluna_origem = normalizar_nome(rel.get("coluna_origem", ""))
        coluna_destino = normalizar_nome(rel.get("coluna_destino", ""))
        rotulo = f"{rel.get('tabela_origem')}.{rel.get('coluna_origem')} -> {rel.get('tabela_destino')}.{rel.get('coluna_destino')}"
        if not origem or coluna_origem not in campos.get(origem_nome, {}):
            lacunas.append(f"relacionamento: origem/coluna invalida: {rotulo}")
            continue
        if not destino or coluna_destino not in campos.get(destino_nome, {}):
            lacunas.append(f"relacionamento: destino/coluna invalida: {rotulo}")
            continue
        tipo_o = _tipo_chave(campos[origem_nome][coluna_origem].tipo_sql)
        tipo_d = _tipo_chave(campos[destino_nome][coluna_destino].tipo_sql)
        if tipo_o != tipo_d:
            lacunas.append(f"relacionamento: tipos incompatíveis em {rotulo} ({tipo_o} -> {tipo_d})")
            continue
        relacoes_validas.append((origem_nome, coluna_origem, destino_nome, coluna_destino))

    papeis_completos = all(papeis.get(n) in {"FATO", "DIM"} for n in infos_por_nome)
    tem_fato_dim = {"FATO", "DIM"}.issubset(set(papeis.values()))
    relacoes_estrela = []
    for origem, col_o, destino, col_d in relacoes_validas:
        if papeis.get(origem) != "FATO" or papeis.get(destino) != "DIM":
            continue
        chave_dim = regras_por_nome.get(destino, {}).get("chave")
        if chave_dim and normalizar_nome(chave_dim) != col_d:
            lacunas.append(f"relacionamento: {destino}.{col_d} deve apontar para a chave declarada {chave_dim}")
            continue
        relacoes_estrela.append((origem, col_o, destino, col_d))

    relatorios = cfg_banco.get("relatorios") or {}
    requer_estrela = modelo == "estrela" or bool(relatorios)
    if modelo == "estrela" and (not tem_fato_dim or not papeis_completos):
        lacunas.append("modelo estrela: declare todas as tabelas como FATO/DIM e inclua ao menos uma de cada")
    if requer_estrela and modelo != "relacional" and not relacoes_estrela:
        lacunas.append("modelo estrela/relatorios: declare ao menos uma relacao valida de FATO para DIM")

    for nome_relatorio, relatorio in relatorios.items():
        prefixo = f"relatorio {nome_relatorio}"
        if exigir_semantica:
            for campo in ("titulo", "descricao", "interpretacao"):
                if not str(relatorio.get(campo, "")).strip():
                    lacunas.append(f"{prefixo}: informe {campo}")
        if modelo == "relacional":
            tabela_base = normalizar_nome(relatorio.get("tabela", ""))
            if not tabela_base or tabela_base not in campos:
                lacunas.append(f"{prefixo}: informe tabela com nome de uma tabela selecionada no modelo relacional")
                continue
            nome_tabela_base = next(info.nome for info in infos if normalizar_nome(info.nome) == tabela_base)
            colunas_base = campos[tabela_base]
            for agrupamento in relatorio.get("agrupar_por") or []:
                nome_coluna = str(agrupamento).rsplit(".", 1)[-1]
                if normalizar_nome(nome_coluna) not in colunas_base:
                    lacunas.append(f"{prefixo}: agrupamento {agrupamento!r} nao existe em {nome_tabela_base}")
            medidas = relatorio.get("medidas") or {}
            if not medidas:
                lacunas.append(f"{prefixo}: declare ao menos uma medida")
            for nome_medida, definicao in medidas.items():
                operacoes = set(definicao or {}) & {"soma", "media", "contagem", "minimo", "maximo"}
                if len(operacoes) != 1:
                    lacunas.append(f"{prefixo}, medida {nome_medida}: declare exatamente uma operacao valida")
                    continue
                operacao = next(iter(operacoes))
                coluna = str((definicao or {})[operacao])
                if coluna == "*" and operacao == "contagem":
                    continue
                if normalizar_nome(coluna) not in colunas_base:
                    lacunas.append(f"{prefixo}, medida {nome_medida}: coluna {coluna!r} nao existe em {nome_tabela_base}")
                elif str(_regra_coluna(regras_por_nome.get(tabela_base, {}), coluna).get("classificacao", "")).upper() in {
                    "CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL",
                }:
                    lacunas.append(f"{prefixo}, medida {nome_medida}: coluna classificada como restrita nao pode ser publicada")
            continue

        tabela_fato = normalizar_nome(relatorio.get("fato", ""))
        fato_origem = next((n for n in infos_por_nome
                            if f"fato_{n}" == tabela_fato and papeis.get(n) == "FATO"), None)
        if modelo == "relacional":
            lacunas.append(f"{prefixo}: relatorios de medidas exigem modelo estrela")
            continue
        if not fato_origem:
            lacunas.append(f"{prefixo}: fato {relatorio.get('fato')!r} nao corresponde a tabela FATO declarada")
            continue

        for agrupamento in relatorio.get("agrupar_por") or []:
            agrupamento = str(agrupamento)
            coluna = normalizar_nome(agrupamento.rsplit(".", 1)[-1])
            if "." not in agrupamento:
                if coluna not in campos[fato_origem]:
                    lacunas.append(f"{prefixo}: agrupamento {agrupamento!r} nao existe no fato")
                elif str(_regra_coluna(regras_por_nome.get(fato_origem, {}), coluna).get("classificacao", "")).upper() in {
                    "CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL",
                }:
                    lacunas.append(f"{prefixo}: agrupamento {agrupamento!r} usa coluna classificada como restrita")
                continue
            nome_dim = normalizar_nome(agrupamento.rsplit(".", 1)[0])
            if nome_dim == "dim_calendario":
                regra_fato = regras_por_nome.get(fato_origem, {})
                data = regra_fato.get("coluna_data")
                if not data:
                    lacunas.append(f"{prefixo}: dim_calendario requer coluna_data declarada no fato")
                elif normalizar_nome(data) not in campos[fato_origem]:
                    lacunas.append(f"{prefixo}: coluna_data {data!r} nao existe no fato")
                continue
            dim_origem = nome_dim.removeprefix("dim_")
            if papeis.get(dim_origem) != "DIM" or coluna not in campos.get(dim_origem, {}):
                lacunas.append(f"{prefixo}: agrupamento {agrupamento!r} nao e uma coluna de dimensao declarada")
            elif not any(r[0] == fato_origem and r[2] == dim_origem for r in relacoes_estrela):
                lacunas.append(f"{prefixo}: nao existe relacionamento declarado entre {fato_origem} e {dim_origem}")
            elif str(_regra_coluna(regras_por_nome.get(dim_origem, {}), coluna).get("classificacao", "")).upper() in {
                "CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL",
            }:
                lacunas.append(f"{prefixo}: agrupamento {agrupamento!r} usa coluna classificada como restrita")

        medidas = relatorio.get("medidas") or {}
        if not medidas:
            lacunas.append(f"{prefixo}: declare ao menos uma medida")
        for nome_medida, definicao in medidas.items():
            operacoes = set(definicao or {}) & {"soma", "media", "contagem", "minimo", "maximo"}
            if len(operacoes) != 1:
                lacunas.append(f"{prefixo}, medida {nome_medida}: declare exatamente uma operacao valida")
                continue
            operacao = next(iter(operacoes))
            coluna = str((definicao or {})[operacao])
            if coluna == "*" and operacao == "contagem":
                continue
            col_norm = normalizar_nome(coluna)
            if col_norm not in campos[fato_origem]:
                lacunas.append(f"{prefixo}, medida {nome_medida}: coluna {coluna!r} nao existe no fato")
                continue
            meta_coluna = _regra_coluna(regras_por_nome.get(fato_origem, {}), coluna)
            tipo_sql = campos[fato_origem][col_norm].tipo_sql.casefold()
            semantica = str(meta_coluna.get("semantica", "")).lower()
            tipo_numerico = any(x in tipo_sql for x in ("int", "numeric", "decimal", "float", "double", "real", "money"))
            numerica_declarada = semantica in {"valor_monetario", "valor_numerico", "quantidade", "percentual"}
            if operacao in {"soma", "media"} and not (tipo_numerico or numerica_declarada):
                lacunas.append(f"{prefixo}, medida {nome_medida}: {operacao} exige coluna numerica ou semantica numerica declarada")
            if str(meta_coluna.get("classificacao", "")).upper() in {"CONFIDENCIAL", "DADO_PESSOAL", "DADO_SENSIVEL"}:
                lacunas.append(f"{prefixo}, medida {nome_medida}: coluna classificada como restrita nao pode ser publicada")

    return list(dict.fromkeys(lacunas))


def metadados_colunas_normalizados(regra_tabela: dict) -> dict[str, dict]:
    """Indexa os metadados de coluna por nome normalizado."""
    return {
        normalizar_nome(nome): dict(meta or {})
        for nome, meta in (regra_tabela.get("colunas") or {}).items()
    }
