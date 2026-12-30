"""Conectores de fonte com interface única (PostgreSQL, MySQL, SQLite,
MongoDB e Databricks/Spark SQL).

Cada fonte declarada em ``config/bancos.yaml`` (seção ``fontes``) lê as
tabelas/coleções/consultas declaradas e entrega o mesmo formato interno:
``{nome_tabela: DataFrame}`` + linhagem sem credencial. O relatório completo
e o modelo dimensional publicado (Parquet em ``modelo/``, com manifesto)
são gerados reaproveitando o MESMO motor da esteira de planilhas (ver
``motor/relatorio_fonte.py``) — fonte nova é configuração + conector, nunca
um segundo motor de relatório nem um star schema fingido no HTML.

Contrato de modelagem da fonte (nada é adivinhado):
- ``papel: FATO|DIM|TABELA`` por tabela; sem nenhum FATO o relatório
  reprova nomeando o problema (a maior tabela NÃO vira fato);
- ``chave`` simples ou composta (lista) — composta nunca é truncada;
- ``relacionamentos`` da fonte no mesmo formato da esteira SQL
  (``tabela_origem``/``coluna_origem``/``tabela_destino``/
  ``coluna_destino``, coluna simples ou lista para chave composta):
  é assim que uma FK com nome diferente da chave da dimensão liga;
- ``medidas``/``dimensoes`` por tabela FATO funcionam (medida declarada
  sobre atributo de dimensão é proibida como oficial e registrada);
- ``limite_linhas`` da fonte e/ou da tabela funciona de verdade
  (vale o menor dos dois) e o truncamento é avisado na linhagem.

Segurança:
- credencial só por variável de ambiente (``conexao_env``); URL, senha ou
  token escritos no YAML são rejeitados na validação;
- leitura somente: o conector só emite ``SELECT``/``find`` nas tabelas
  declaradas (consulta declarada precisa começar com SELECT/WITH);
- drivers são opcionais e importados preguiçosamente: sem o driver, o erro
  diz exatamente o que instalar e o núcleo da plataforma continua de pé.
"""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pandas as pd

TIPOS_SUPORTADOS = {
    "postgresql": "postgresql", "postgres": "postgresql", "pg": "postgresql",
    "mysql": "mysql", "mariadb": "mysql",
    "sqlite": "sqlite",
    "mongodb": "mongodb", "mongo": "mongodb",
    "databricks": "databricks", "spark": "databricks", "spark_sql": "databricks",
}

# driver pip por tipo (None = já vem com o núcleo/stdlib)
DRIVERS = {
    "postgresql": ("psycopg2", "psycopg2-binary"),
    "mysql": ("pymysql", "PyMySQL"),
    "sqlite": (None, None),
    "mongodb": ("pymongo", "pymongo"),
    "databricks": ("databricks.sqlalchemy", "databricks-sqlalchemy"),
}

_CHAVES_PROIBIDAS = {"url", "conexao", "senha", "password", "token", "secret", "usuario", "user"}
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]*$")
# Palavras que escrevem/executam: consulta declarada é SÓ leitura, mesmo
# escondida num WITH (CTE que apaga), num SELECT ... INTO ou após ';'.
_ESCRITA_SQL = re.compile(
    r"\b(insert|update|delete|merge|upsert|drop|create|alter|truncate|copy|"
    r"call|do|grant|revoke|vacuum|reindex|into|replace|lock|set|use)\b",
    re.IGNORECASE)
# Funções que dormem, queimam CPU, leem arquivo do servidor ou executam:
# SELECT também pode atacar sem escrever nada.
_FUNCOES_PERIGOSAS = re.compile(
    r"\b(sleep|pg_sleep|benchmark|load_file|dblink\w*|lo_\w+|"
    r"xp_cmdshell|openrowset|load_extension|readfile|writefile|"
    r"pg_read\w*|pg_ls\w*|pg_stat_file|pg_logdir_ls|pg_terminate_backend|"
    r"pg_cancel_backend|pg_reload_conf|pg_rotate_logfile|set_config|"
    r"get_lock|release_lock|reflect|java_method|"
    r"sys_exec|sys_eval|waitfor|nextval|setval|currval|pg_advisory\w*|"
    r"pg_notify|current_setting|pg_try_advisory\w*)\s*\(",
    re.IGNORECASE)


def _sem_textos_sql(sql: str) -> str:
    """Remove strings/comentários para a checagem não confundir dado com comando."""
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sql = re.sub(r'"(?:[^"]|"")*"', '""', sql)
    return sql


def tabelas_usadas_consulta(consulta) -> set[str]:
    """Tabelas físicas citadas em FROM/JOIN (sem CTEs nem subconsultas).

    Identificador entre aspas/crases/colchetes, lista separada por
    vírgula, schema qualificado e função de tabela contam. CTE só
    isenta uso dentro do escopo onde foi definida — CTE dentro de
    subconsulta não libera a tabela homônima fora dela.
    """
    sql = str(consulta or "")
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)

    def codificar(nome):
        # "vendas-2024" não pode virar vendas: caractere fora de
        # identificador é codificado, nome continua distinto
        return "".join(c if c.isalnum() or c == "_"
                       else f"_x{ord(c):x}_" for c in nome)

    sql = re.sub(r'"((?:[^"]|"")*)"',
                 lambda m: codificar(m.group(1).replace('""', '"')), sql)
    sql = re.sub(r"`([^`]*)`", lambda m: codificar(m.group(1)), sql)
    sql = re.sub(r"\[([^\]]*)\]", lambda m: codificar(m.group(1)), sql)

    def profundidade(pos):
        return sql[:pos].count("(") - sql[:pos].count(")")

    recursiva = bool(re.match(r"\s*with\s+recursive\b", sql, re.IGNORECASE))
    ctes = []
    for m in re.finditer(r"\b([A-Za-z_][\w]*)\s*(?:\([^)]*\))?\s+as\s*\(",
                         sql, re.IGNORECASE):
        abre = sql.index("(", m.start())
        nivel, fecha = 0, len(sql)
        for i in range(abre, len(sql)):
            nivel += (sql[i] == "(") - (sql[i] == ")")
            if nivel == 0:
                fecha = i
                break
        ctes.append((m.group(1).lower(), m.start(),
                     profundidade(m.start()), abre, fecha))
    usadas = set()
    fim_clausula = {"where", "group", "order", "having", "limit", "offset",
                    "union", "intersect", "except", "window", "fetch",
                    "for", "on", "using", "join", "inner", "left", "right",
                    "full", "cross", "natural", "lateral"}
    for m in re.finditer(r"\b(from|join)\b", sql, re.IGNORECASE):
        pos = m.end()
        while True:
            resto = sql[pos:]
            desloc = len(resto) - len(resto.lstrip())
            pos += desloc
            resto = sql[pos:]
            for prefixo in ("only ", "lateral "):
                if resto.lower().startswith(prefixo):
                    pos += len(prefixo)
                    resto = sql[pos:].lstrip()
                    pos = len(sql) - len(resto)
            if resto.startswith("("):
                break
            ident = re.match(r"([A-Za-z_][\w]*)"
                             r"(?:\s*\.\s*([A-Za-z_][\w]*))?", resto)
            if not ident:
                break
            depois = resto[ident.end():].lstrip()
            if depois.startswith("("):
                # função de tabela (pragma_table_info etc.) lê fora da
                # declaração: nunca é tabela permitida
                usadas.add("funcao:" + ident.group(1).lower())
                break
            if ident.group(2):
                nome = f"{ident.group(1).lower()}.{ident.group(2).lower()}"
                base = ident.group(2).lower()
            else:
                nome = base = ident.group(1).lower()
            # dentro da própria definição, o nome é a tabela física
            # (salvo WITH RECURSIVE, onde autorreferência é o desenho)
            eh_cte = any(cte == base and ini < pos
                         and prof <= profundidade(pos)
                         and (recursiva or not (abre < pos < fecha))
                         for cte, ini, prof, abre, fecha in ctes)
            if not eh_cte and base not in fim_clausula:
                usadas.add(nome)
            pos += ident.end()
            resto = sql[pos:].lstrip()
            pos = len(sql) - len(resto)
            alias = re.match(r"(?:as\s+)?([A-Za-z_][\w]*)", resto,
                             re.IGNORECASE)
            if alias and alias.group(1).lower() not in fim_clausula:
                pos += alias.end()
                resto = sql[pos:].lstrip()
                pos = len(sql) - len(resto)
            if m.group(1).lower() == "from" and resto.startswith(","):
                pos += 1
                continue
            break
    return usadas


def problema_consulta(consulta, tabelas_permitidas=None) -> str | None:
    """None se a consulta declarada é leitura pura; senão o motivo, em linguagem simples.

    Com ``tabelas_permitidas``, a consulta só pode ler tabela declarada
    (ou listada em ``tabelas_permitidas`` da regra): SELECT livre lendo
    tabela fora da declaração era o furo — a declaração é o contrato.
    """
    sql = str(consulta or "").strip()
    if "/*!" in sql:
        # comentário condicional do MySQL EXECUTA no servidor, mas some
        # na checagem de texto: recusar sempre
        return "só leitura — comentário condicional /*!...*/ do MySQL executa no servidor e não é aceito"
    if not re.match(r"^(select|with)\b", sql, re.IGNORECASE):
        return "só leitura — a consulta precisa começar com SELECT ou WITH"
    limpo = _sem_textos_sql(sql).strip().rstrip(";").strip()
    if ";" in limpo:
        return "só leitura — uma consulta por vez, sem ';' separando comandos"
    achou = _ESCRITA_SQL.search(limpo)
    if achou:
        return (f"só leitura — a consulta contém '{achou.group(1).upper()}', que escreve ou "
                "executa no banco; declare apenas um SELECT de leitura")
    # identificador entre aspas continua sendo função: "pg_sleep"(5)
    # executa no PostgreSQL; só string literal é apagada nesta checagem
    sem_strings = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sem_strings = re.sub(r'"((?:[^"]|"")*)"', r"\1", sem_strings)
    sem_strings = re.sub(r"`([^`]*)`", r"\1", sem_strings)
    achou = _FUNCOES_PERIGOSAS.search(sem_strings)
    if achou:
        return (f"só leitura — a função '{achou.group(1).upper()}' dorme, queima CPU, lê "
                "arquivo do servidor ou executa código; não é leitura de negócio")
    if re.search(r"\bfor\s+(update|share|no\s+key\s+update|key\s+share)\b",
                 limpo, re.IGNORECASE):
        return ("só leitura — FOR UPDATE/SHARE trava linha na origem; "
                "declare apenas um SELECT de leitura")
    if tabelas_permitidas is not None:
        permitidas = {str(t).lower() for t in tabelas_permitidas}
        fora = sorted(
            u for u in tabelas_usadas_consulta(sql)
            if u not in permitidas
            and not ("." not in u and any(
                p.rsplit(".", 1)[-1] == u for p in permitidas)))
        if fora:
            return ("tabela não declarada — a consulta lê "
                    + ", ".join(fora)
                    + ", fora das tabelas declaradas da fonte; declare a tabela "
                    "ou liste-a em tabelas_permitidas da regra")
    return None


def _filtro_mongo_perigoso(filtro) -> bool:
    """$where/$function/$accumulator como CHAVE, em qualquer profundidade.

    Valor de texto contendo '$where' é dado legítimo e passa; a checagem
    antiga por substring recusava esse caso e era frágil.
    """
    if isinstance(filtro, dict):
        return any(str(k) in ("$where", "$function", "$accumulator")
                   or _filtro_mongo_perigoso(v) for k, v in filtro.items())
    if isinstance(filtro, list):
        return any(_filtro_mongo_perigoso(v) for v in filtro)
    return False


class ErroFonte(Exception):
    """Configuração ou leitura de fonte inválida (mensagem para o usuário)."""


def tipo_normalizado(cfg: dict) -> str:
    tipo = str((cfg or {}).get("tipo") or "").strip().lower()
    if tipo not in TIPOS_SUPORTADOS:
        raise ErroFonte(
            f"tipo de fonte inválido: {tipo!r}. Use um de: "
            "postgresql, mysql, sqlite, mongodb, databricks."
        )
    return TIPOS_SUPORTADOS[tipo]


def validar_config_fonte(nome: str, cfg) -> list[str]:
    """Problemas de configuração da fonte, em linguagem simples ([] = ok)."""
    problemas: list[str] = []
    base = f"fontes.{nome}"
    if not isinstance(cfg, dict):
        return [f"{base}: precisa ser um mapa de configuração"]
    def _proibidas(obj, caminho):
        if isinstance(obj, dict):
            for chave, valor in obj.items():
                if str(chave).lower() in _CHAVES_PROIBIDAS:
                    problemas.append(
                        f"{caminho}.{chave}: credencial não vai no YAML; use conexao_env "
                        "apontando para a variável de ambiente do .env")
                _proibidas(valor, f"{caminho}.{chave}")
        elif isinstance(obj, list):
            for i, valor in enumerate(obj):
                _proibidas(valor, f"{caminho}[{i}]")
    _proibidas(cfg, base)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", str(nome)):
        problemas.append(f"{base}: nome de fonte inválido {nome!r} "
                         "(vira caminho de saída; use letras/números/-/_)")
    _CHAVES_FONTE = {"tipo", "conexao_env", "schema", "arquivo", "banco",
                     "descricao", "objetivo_analise", "perguntas_negocio",
                     "tabelas", "privacidade", "analise", "ml", "regras",
                     "responsavel", "limite_linhas", "timeout_segundos",
                     "relatorios", "qualidade", "relacionamentos"}
    if "dimensoes" in cfg:
        # era aceita e ignorada: reprova claro dizendo onde declarar
        problemas.append(
            f"{base}.dimensoes: não existe 'dimensoes' no nível da fonte; "
            "declare as dimensões do modelo em tabelas.<fato>.dimensoes "
            "(nomes das tabelas DIM) e as colunas de agrupamento do "
            "relatório em analise.dimensoes")
    for chave in cfg:
        if chave not in _CHAVES_FONTE and chave != "dimensoes":
            problemas.append(
                f"{base}.{chave}: chave desconhecida na fonte (typo? "
                "como está, seria ignorada em silêncio)")
    from motor_lake.validacao_config import problemas_segredos
    # url/conexao/usuario já saem acima; aqui entram as variantes
    # (api_key, dsn, senha_banco...) e URL com credencial em qualquer campo
    ja = {p.split(":")[0] for p in problemas}
    problemas += [p for p in problemas_segredos(cfg, base)
                  if p.split(":")[0] not in ja]
    if cfg.get("conexao_env") and not _ENV.match(str(cfg["conexao_env"])):
        problemas.append(f"{base}.conexao_env: precisa ser o NOME da variável no .env "
                         "(maiúsculas), nunca a URL com senha")
    if cfg.get("schema") and not _IDENT.match(str(cfg["schema"])):
        problemas.append(f"{base}.schema: identificador SQL inválido: {cfg['schema']!r}")
    limite = cfg.get("limite_linhas")
    if limite is not None and (not isinstance(limite, int) or isinstance(limite, bool)
                               or limite <= 0 or limite > 10_000_000):
        problemas.append(f"{base}.limite_linhas: inteiro positivo até 10000000 (veio {limite!r})")
    timeout = cfg.get("timeout_segundos")
    if timeout is not None and (not isinstance(timeout, (int, float))
                                or isinstance(timeout, bool) or not 0 < timeout <= 86_400):
        problemas.append(f"{base}.timeout_segundos: precisa ser número de segundos "
                         f"entre 1 e 86400 (veio {timeout!r})")
    try:
        tipo = tipo_normalizado(cfg)
    except ErroFonte as erro:
        return problemas + [f"{base}.tipo: {erro}"]
    arquivo = cfg.get("arquivo")
    if arquivo and ".." in Path(str(arquivo)).parts:
        problemas.append(f"{base}.arquivo: caminho com '..' sai do "
                         "projeto; declare o caminho direto do .db")
    if tipo == "sqlite":
        if not (cfg.get("arquivo") or cfg.get("conexao_env")):
            problemas.append(f"{base}: fonte sqlite precisa de 'arquivo' (caminho do .db) ou conexao_env")
    elif not cfg.get("conexao_env"):
        problemas.append(f"{base}.conexao_env: informe o nome da variável de ambiente com a conexão")
    if tipo == "mongodb" and not cfg.get("banco"):
        problemas.append(f"{base}.banco: fonte mongodb precisa do nome do banco (database)")
    tabelas = cfg.get("tabelas")
    if not isinstance(tabelas, (list, dict)) or not tabelas:
        problemas.append(f"{base}.tabelas: declare ao menos uma tabela/coleção")
        return problemas
    itens = tabelas.items() if isinstance(tabelas, dict) else (
        (t.get("nome") if isinstance(t, dict) else t, t if isinstance(t, dict) else {})
        for t in tabelas
    )
    _vistos_tabela = set()
    for nome_tabela, regra in itens:
        if nome_tabela and str(nome_tabela).casefold() in _vistos_tabela:
            problemas.append(f"{base}.tabelas: tabela repetida "
                             f"{nome_tabela!r} (a segunda sobrescreveria)")
        if nome_tabela:
            _vistos_tabela.add(str(nome_tabela).casefold())
        if not nome_tabela or not _IDENT.match(str(nome_tabela)):
            problemas.append(f"{base}.tabelas: nome de tabela inválido: {nome_tabela!r} "
                             "(cada tabela da lista precisa de 'nome')")
            continue
        if regra is not None and not isinstance(regra, dict):
            problemas.append(f"{base}.tabelas.{nome_tabela}: regra precisa ser um mapa")
            continue
        regra = regra or {}
        _CHAVES_TABELA = {"nome", "papel", "chave", "coluna_data", "colunas",
                          "consulta", "tabelas_permitidas", "schema",
                          "colecao", "filtro", "obrigatorias", "regras",
                          "analise", "descricao", "limite_linhas",
                          "medidas", "dimensoes"}
        for chave_regra in regra:
            if chave_regra not in _CHAVES_TABELA:
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.{chave_regra}: chave "
                    "desconhecida na tabela (typo? seria ignorada)")
        if regra.get("filtro") is not None and tipo != "mongodb":
            problemas.append(
                f"{base}.tabelas.{nome_tabela}.filtro: filtro só vale "
                "para MongoDB; em SQL declare a consulta com WHERE")
        if regra.get("schema") and not _IDENT.match(str(regra["schema"])):
            problemas.append(f"{base}.tabelas.{nome_tabela}.schema: identificador SQL "
                             f"inválido: {regra['schema']!r}")
        if regra.get("colecao") and not _IDENT.match(str(regra["colecao"])):
            problemas.append(f"{base}.tabelas.{nome_tabela}.colecao: nome de coleção "
                             f"inválido: {regra['colecao']!r}")
        filtro = regra.get("filtro")
        if filtro is not None:
            if not isinstance(filtro, dict):
                problemas.append(f"{base}.tabelas.{nome_tabela}.filtro: precisa ser um mapa")
            elif _filtro_mongo_perigoso(filtro):
                problemas.append(f"{base}.tabelas.{nome_tabela}.filtro: $where/$function "
                                 "executam código no Mongo e não são aceitos")
        consulta = regra.get("consulta")
        if consulta:
            permitidas = set(tabelas_declaradas(cfg)) | {
                str(x) for x in (regra.get("tabelas_permitidas") or [])}
            motivo = problema_consulta(consulta, permitidas)
            if motivo:
                problemas.append(f"{base}.tabelas.{nome_tabela}.consulta: {motivo}")
        papel = str(regra.get("papel") or "").upper()
        if papel and papel not in {"FATO", "DIM", "TABELA"}:
            problemas.append(f"{base}.tabelas.{nome_tabela}.papel: use FATO, DIM ou TABELA")
        limite_tab = regra.get("limite_linhas")
        if limite_tab is not None and (
                not isinstance(limite_tab, int) or isinstance(limite_tab, bool)
                or limite_tab <= 0 or limite_tab > 10_000_000):
            problemas.append(
                f"{base}.tabelas.{nome_tabela}.limite_linhas: inteiro positivo "
                f"até 10000000 (veio {limite_tab!r})")
        chave_tab = regra.get("chave")
        if chave_tab is not None and not (
                isinstance(chave_tab, str) and chave_tab.strip()
                or isinstance(chave_tab, list) and chave_tab
                and all(isinstance(c, str) and c.strip() for c in chave_tab)):
            problemas.append(
                f"{base}.tabelas.{nome_tabela}.chave: nome de coluna ou lista "
                f"de colunas (chave composta) (veio {chave_tab!r})")
        medidas_tab = regra.get("medidas")
        if medidas_tab is not None:
            if papel and papel != "FATO":
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.medidas: medida mora no FATO; "
                    f"esta tabela é {papel} (somar atributo de dimensão repete "
                    "o valor por linha do fato)")
            if not isinstance(medidas_tab, dict) or not medidas_tab:
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.medidas: mapa "
                    "{nome: {soma|media|minimo|maximo|contagem: coluna}}")
            else:
                for nome_med, definicao in medidas_tab.items():
                    caminho_med = f"{base}.tabelas.{nome_tabela}.medidas.{nome_med}"
                    if isinstance(definicao, str) and definicao.strip():
                        continue  # atalho: nome: coluna = soma da coluna
                    if not isinstance(definicao, dict):
                        problemas.append(
                            f"{caminho_med}: use {{soma|media|minimo|maximo|"
                            "contagem: coluna} ou o nome da coluna")
                        continue
                    ops = [op for op in ("soma", "media", "minimo", "maximo",
                                         "contagem") if op in definicao]
                    extras = set(definicao) - {"soma", "media", "minimo",
                                               "maximo", "contagem", "formato"}
                    if len(ops) != 1 or extras:
                        problemas.append(
                            f"{caminho_med}: exatamente uma operação "
                            "(soma/media/minimo/maximo/contagem) e, se quiser, "
                            f"'formato' (veio {sorted(definicao)})")
                    elif ops[0] != "contagem" and not (
                            isinstance(definicao[ops[0]], str)
                            and definicao[ops[0]].strip()):
                        problemas.append(
                            f"{caminho_med}.{ops[0]}: nome da coluna do fato")
        dimensoes_tab = regra.get("dimensoes")
        if dimensoes_tab is not None:
            if papel and papel != "FATO":
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.dimensoes: só tabela FATO "
                    "declara as dimensões que usa")
            if not isinstance(dimensoes_tab, list) or not dimensoes_tab or not all(
                    isinstance(d, str) and d.strip() for d in dimensoes_tab):
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.dimensoes: lista com os "
                    "nomes das tabelas DIM que este fato usa (coluna de "
                    "agrupamento do relatório vai em analise.dimensoes)")
    declaradas = tabelas_declaradas(cfg)
    for nome_tabela, regra in declaradas.items():
        for dim in regra.get("dimensoes") or []:
            if dim not in declaradas:
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.dimensoes: dimensão "
                    f"{dim!r} não é uma tabela declarada da fonte")
            elif str(declaradas[dim].get("papel") or "").upper() != "DIM":
                problemas.append(
                    f"{base}.tabelas.{nome_tabela}.dimensoes: {dim!r} não "
                    "está declarada com papel DIM")
    relacionamentos = cfg.get("relacionamentos")
    if relacionamentos is not None:
        if not isinstance(relacionamentos, list):
            problemas.append(
                f"{base}.relacionamentos: lista de "
                "{tabela_origem, coluna_origem, tabela_destino, coluna_destino}")
        else:
            for i, rel in enumerate(relacionamentos):
                caminho_rel = f"{base}.relacionamentos[{i}]"
                if not isinstance(rel, dict):
                    problemas.append(f"{caminho_rel}: precisa ser um mapa")
                    continue
                extras = set(rel) - {"tabela_origem", "coluna_origem",
                                     "tabela_destino", "coluna_destino"}
                if extras:
                    problemas.append(
                        f"{caminho_rel}: chave(s) desconhecida(s) "
                        f"{sorted(extras)} (seriam ignoradas)")
                for campo in ("tabela_origem", "tabela_destino"):
                    if rel.get(campo) not in declaradas:
                        problemas.append(
                            f"{caminho_rel}.{campo}: {rel.get(campo)!r} não "
                            "é uma tabela declarada da fonte")
                colunas = {}
                for campo in ("coluna_origem", "coluna_destino"):
                    valor = rel.get(campo)
                    lista = [valor] if isinstance(valor, str) else valor
                    if not isinstance(lista, list) or not lista or not all(
                            isinstance(c, str) and c.strip() for c in lista):
                        problemas.append(
                            f"{caminho_rel}.{campo}: nome de coluna ou lista "
                            "de colunas (chave composta, na mesma ordem dos "
                            "dois lados)")
                        lista = []
                    colunas[campo] = lista
                if colunas["coluna_origem"] and colunas["coluna_destino"] and (
                        len(colunas["coluna_origem"])
                        != len(colunas["coluna_destino"])):
                    problemas.append(
                        f"{caminho_rel}: coluna_origem tem "
                        f"{len(colunas['coluna_origem'])} coluna(s) e "
                        f"coluna_destino tem {len(colunas['coluna_destino'])}; "
                        "chave composta precisa do mesmo tamanho dos dois lados")
    # regras declarativas anti-adivinhação: validadas antes de ler a fonte
    from motor_lake.qualidade import validar_regras
    tabelas_conhecidas = {str(n): [] for n in tabelas_declaradas(cfg)}
    problemas += validar_regras(cfg.get("regras"), tabelas=tabelas_conhecidas,
                                caminho=f"{base}.regras")
    for nome_tabela, regra in tabelas_declaradas(cfg).items():
        if regra.get("regras"):
            regras_tab = [dict(r, tabela=nome_tabela) if isinstance(r, dict) else r
                          for r in regra["regras"]] \
                if isinstance(regra["regras"], list) else regra["regras"]
            problemas += validar_regras(
                regras_tab, tabelas=tabelas_conhecidas,
                caminho=f"{base}.tabelas.{nome_tabela}.regras")
    return problemas


def tabelas_declaradas(cfg: dict) -> dict[str, dict]:
    """Normaliza tabelas (lista ou mapa) para {nome: regra}."""
    tabelas = (cfg or {}).get("tabelas") or {}
    if isinstance(tabelas, dict):
        return {str(n): dict(r) if isinstance(r, dict) else {}
                for n, r in tabelas.items()}
    saida = {}
    for item in tabelas if isinstance(tabelas, list) else []:
        if isinstance(item, dict):
            if item.get("nome"):
                saida[str(item["nome"])] = dict(item)
        elif item:
            saida[str(item)] = {}
    return saida


def relacionamentos_declarados(cfg: dict) -> list[dict]:
    """Relacionamentos declarados normalizados (colunas sempre listas).

    Mesmo formato da esteira SQL (``config/bancos.yaml``): é a declaração
    que liga FK com nome diferente da chave da dimensão e chave composta
    sem truncar. Sem declaração, só liga a chave da DIM com o mesmo nome
    no fato — o resto é registrado com motivo, nunca some em silêncio.
    """
    saida = []
    for rel in (cfg or {}).get("relacionamentos") or []:
        if not isinstance(rel, dict):
            continue
        def _lista(valor):
            return [valor] if isinstance(valor, str) else list(valor or [])
        saida.append({
            "tabela_origem": rel.get("tabela_origem"),
            "coluna_origem": _lista(rel.get("coluna_origem")),
            "tabela_destino": rel.get("tabela_destino"),
            "coluna_destino": _lista(rel.get("coluna_destino")),
        })
    return saida


def _url_da_env(cfg: dict) -> str:
    env = cfg.get("conexao_env")
    url = os.environ.get(str(env or ""), "").strip()
    if not url:
        raise ErroFonte(
            f"variável de ambiente {env} não definida. Coloque a conexão no .env "
            f"(ex.: {env}=...) — nunca no YAML."
        )
    return url


def _exigir_driver(tipo: str):
    modulo, pacote = DRIVERS[tipo]
    if not modulo:
        return None
    try:
        __import__(modulo)
    except ImportError:
        raise ErroFonte(
            f"driver da fonte {tipo} não instalado. Instale com: "
            f"pip install {pacote}  (ou pip install -r requirements-fontes.txt)"
        ) from None
    return modulo


# Teto padrão de uma leitura: fonte fora do ar ou consulta travada não pode
# prender a rodada para sempre (antes: sem timeout nenhum, a rodada esperava
# o TCP desistir — minutos — ou a consulta terminar, sem limite).
TIMEOUT_PADRAO_SEGUNDOS = 600
TIMEOUT_CONEXAO_SEGUNDOS = 15


class ConectorSQL:
    """PostgreSQL/MySQL/SQLite/Databricks via SQLAlchemy (somente leitura)."""

    def __init__(self, tipo: str, engine=None, schema: str | None = None,
                 timeout_segundos: float = TIMEOUT_PADRAO_SEGUNDOS):
        self.tipo = tipo
        self.engine = engine
        self.schema = schema
        self.timeout_segundos = timeout_segundos
        self.ultimo_truncado = False

    def _quote(self, nome: str) -> str:
        if not _IDENT.match(str(nome)):
            raise ErroFonte(f"identificador inválido: {nome!r}")
        aspas = "`" if self.tipo in {"mysql", "databricks"} else '"'
        return f"{aspas}{nome}{aspas}"

    def ler(self, nome_tabela: str, regra: dict, limite: int | None = None,
            tabelas_permitidas=None) -> pd.DataFrame:
        consulta = (regra or {}).get("consulta")
        if consulta:
            # contrato sempre: sem lista explícita, só a própria tabela
            permitidas = tabelas_permitidas
            if permitidas is None:
                permitidas = {nome_tabela,
                              *((regra or {}).get("tabelas_permitidas") or [])}
            motivo = problema_consulta(consulta, permitidas)
            if motivo:
                raise ErroFonte(f"consulta declarada recusada: {motivo}")
            sql = re.sub(r"--[^\n]*$", "", str(consulta).strip()).strip()
            sql = sql.rstrip(";").strip()
        else:
            schema = (regra or {}).get("schema") or self.schema
            alvo = f"{self._quote(schema)}.{self._quote(nome_tabela)}" if schema else self._quote(nome_tabela)
            sql = f"SELECT * FROM {alvo}"
        self.ultimo_truncado = False
        if limite is not None:
            if not isinstance(limite, int) or isinstance(limite, bool) or limite <= 0:
                raise ErroFonte(f"limite de linhas inválido: {limite!r} (inteiro positivo)")
            # limite+1: a linha extra prova truncamento (aviso na linhagem),
            # em vez de cortar em silêncio parecendo base completa
            sql = f"SELECT * FROM ({sql}) AS _amostra LIMIT {limite + 1}"
        # Segunda trava, no servidor: transação somente leitura. Mesmo que uma
        # consulta esperta passe pela checagem de texto, o banco recusa escrever.
        # (Dublê de teste sem connect() cai na leitura direta.)
        if self.engine is None or not hasattr(self.engine, "connect"):
            return self._ler_em_lotes(sql, self.engine, limite)
        from sqlalchemy import text
        dialeto = getattr(getattr(self.engine, "dialect", None), "name", self.tipo)
        preparo = {"postgresql": "SET TRANSACTION READ ONLY",
                   "mysql": None,
                   "sqlite": "PRAGMA query_only = ON"}.get(dialeto)
        # Teto de tempo da consulta no próprio servidor: leitura legítima
        # mas travada (lock, plano ruim) para com erro claro em vez de
        # prender a rodada sem limite.
        ms = int(self.timeout_segundos * 1000)
        tetos = {"postgresql": [f"SET LOCAL statement_timeout = {ms}"],
                 # MySQL: MAX_EXECUTION_TIME (ms); MariaDB não tem essa
                 # variável — lá é max_statement_time (segundos)
                 "mysql": [f"SET SESSION MAX_EXECUTION_TIME = {ms}",
                           f"SET SESSION max_statement_time = {self.timeout_segundos:g}"],
                 }.get(dialeto, [])
        with self.engine.connect() as conn:
            if dialeto == "mysql":
                # SET TRANSACTION vale para a PRÓXIMA transação e não
                # vaza para a sessão do pool
                conn.execute(text("SET TRANSACTION READ ONLY"))
                preparo = None
            if dialeto == "sqlite":
                try:
                    bruto = conn.connection.dbapi_connection
                    import time as _time
                    prazo = _time.monotonic() + self.timeout_segundos
                    bruto.set_progress_handler(
                        lambda: 1 if _time.monotonic() > prazo else 0,
                        10_000)
                except Exception:  # noqa: BLE001 - teto é reforço
                    pass
            with conn.begin():
                if preparo:
                    conn.execute(text(preparo))
                for teto in tetos:
                    try:
                        conn.execute(text(teto))
                        break
                    except Exception:  # noqa: BLE001 - tenta a grafia do outro servidor
                        continue
                return self._ler_em_lotes(sql, conn, limite)

    def _ler_em_lotes(self, sql, conexao, limite):
        """Lê em lotes (cursor do servidor), nunca fetchall de uma vez."""
        partes = list(pd.read_sql_query(sql, conexao, chunksize=50_000))
        df = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
        if limite is not None and len(df) > limite:
            self.ultimo_truncado = True
            df = df.iloc[:limite].reset_index(drop=True)
        return df

    def fechar(self):
        if self.engine is not None and hasattr(self.engine, "dispose"):
            self.engine.dispose()


class ConectorMongo:
    """MongoDB via pymongo (find somente leitura, _id vira texto)."""

    def __init__(self, cliente=None, banco: str | None = None,
                 timeout_segundos: float = TIMEOUT_PADRAO_SEGUNDOS):
        self.tipo = "mongodb"
        self.cliente = cliente
        self.banco = banco
        self.timeout_segundos = timeout_segundos
        self.ultimo_truncado = False

    def ler(self, nome_tabela: str, regra: dict, limite: int | None = None) -> pd.DataFrame:
        self.ultimo_truncado = False
        if limite is not None and (isinstance(limite, bool)
                                   or not isinstance(limite, int) or limite < 1):
            raise ErroFonte(f"limite de linhas inválido: {limite!r}")
        colecao = (regra or {}).get("colecao") or nome_tabela
        if not _IDENT.match(str(colecao)):
            raise ErroFonte(f"nome de coleção inválido: {colecao!r}")
        filtro = (regra or {}).get("filtro") or {}
        if not isinstance(filtro, dict) or _filtro_mongo_perigoso(filtro):
            raise ErroFonte("filtro Mongo inválido: $where/$function executam código "
                            "e não são aceitos")
        cursor = self.cliente[self.banco][colecao].find(filtro)
        # teto de tempo também no Mongo (find travado não prende a rodada)
        if hasattr(cursor, "max_time_ms"):
            cursor = cursor.max_time_ms(int(self.timeout_segundos * 1000))
        if limite:
            cursor = cursor.limit(int(limite) + 1)
        df = pd.DataFrame(list(cursor))
        if limite and len(df) > int(limite):
            self.ultimo_truncado = True
            df = df.iloc[:int(limite)].reset_index(drop=True)
        if "_id" in df.columns:
            df["_id"] = df["_id"].astype(str)
        return df

    def fechar(self):
        if self.cliente is not None and hasattr(self.cliente, "close"):
            self.cliente.close()


def criar_conector(cfg: dict):
    """Cria o conector do tipo declarado (driver importado só aqui)."""
    tipo = tipo_normalizado(cfg)
    _exigir_driver(tipo)
    timeout = float(cfg.get("timeout_segundos") or TIMEOUT_PADRAO_SEGUNDOS)
    if tipo == "mongodb":
        from pymongo import MongoClient

        return ConectorMongo(
            MongoClient(_url_da_env(cfg),
                        serverSelectionTimeoutMS=TIMEOUT_CONEXAO_SEGUNDOS * 1000,
                        connectTimeoutMS=TIMEOUT_CONEXAO_SEGUNDOS * 1000,
                        socketTimeoutMS=int(timeout * 1000)),
            banco=cfg.get("banco"), timeout_segundos=timeout)
    from sqlalchemy import create_engine

    arquivo = cfg.get("arquivo")
    if arquivo and ".." in Path(str(arquivo)).parts:
        raise ErroFonte("arquivo: caminho com '..' sai do projeto; "
                        "declare o caminho direto do .db")
    if tipo == "sqlite":
        if cfg.get("arquivo"):
            caminho = Path(str(cfg["arquivo"])).expanduser()
            if not caminho.exists():
                raise ErroFonte(f"arquivo SQLite não encontrado: {caminho}")
            url = f"sqlite:///{caminho.resolve()}"
        else:
            url = _url_da_env(cfg)
    else:
        url = _url_da_env(cfg)
        # aceita URL "crua" do banco e completa o driver padrão
        prefixos = {"postgresql": ("postgresql://", "postgresql+psycopg2://"),
                    "mysql": ("mysql://", "mysql+pymysql://"),
                    "databricks": ("databricks://", "databricks://")}
        cru, com_driver = prefixos[tipo]
        if url.startswith(cru) and "+" not in url.split("://", 1)[0]:
            url = com_driver + url[len(cru):]
    # pool_pre_ping: servidor reiniciado/backend morto entre uma tabela e
    # outra da mesma fonte reconecta em vez de derrubar a leitura com
    # "server closed the connection"; connect_timeout: host fora do ar
    # falha em segundos com erro claro, não depois do TCP desistir.
    connect_args = {"mysql": {"connect_timeout": TIMEOUT_CONEXAO_SEGUNDOS,
                              "read_timeout": int(timeout) + 30},
                    "sqlite": {"timeout": TIMEOUT_CONEXAO_SEGUNDOS}}.get(tipo, {})
    if tipo == "postgresql":
        # TLS em host remoto + somente leitura/timeouts no servidor
        from motor.conexao import validar_url_postgres
        try:
            connect_args = validar_url_postgres(url, "origem")
        except ValueError as erro:
            raise ErroFonte(str(erro)) from erro
    engine = create_engine(url, pool_pre_ping=True, pool_recycle=1800,
                           pool_size=2, max_overflow=0, pool_timeout=15,
                           connect_args=connect_args)
    return ConectorSQL(tipo, engine, schema=cfg.get("schema"),
                       timeout_segundos=timeout)


def _normalizar_celula(valor):
    """Tipo de banco que o relatório não sabe ler vira texto/número seguro.

    BLOB (bytes) derrubava o relatório com UnicodeDecodeError cru;
    Decimal128 do Mongo é não-hasheável e quebrava agrupamento; JSONB/array
    do PostgreSQL e documento aninhado do Mongo chegam como dict/list.
    Binário vira marcador com o tamanho (conteúdo não é analisável);
    estrutura vira JSON em texto (mascaramento da coluna continua valendo).
    """
    if isinstance(valor, (bytes, bytearray, memoryview)):
        return f"<binário: {len(valor)} bytes>"
    if isinstance(valor, Decimal):
        return float(valor)
    if type(valor).__name__ == "Decimal128":  # bson, sem importar pymongo aqui
        return float(valor.to_decimal())
    if isinstance(valor, UUID):
        return str(valor)
    if isinstance(valor, (dict, list, tuple, set)):
        return json.dumps(valor, ensure_ascii=False, default=str)
    if _eh_exotico(valor):
        # range do PostgreSQL, inet, timedelta solto, ObjectId...: texto
        # legível em vez de objeto que quebra agrupamento/Excel depois
        return str(valor)
    return valor


# Escalares que o relatório já sabe ler; qualquer outro objeto numa coluna
# de fonte é tipo exótico do banco e vira texto/número seguro.
_ESCALARES_OK = (str, int, float, bool)


def _eh_exotico(valor) -> bool:
    if valor is None or isinstance(valor, _ESCALARES_OK):
        return False
    if type(valor).__module__ == "numpy" and type(valor).__name__ != "ndarray":
        return False  # escalar numpy (int64/float64/bool_) já é número
    # date/datetime/time chegam como tipo próprio e são lidos depois
    if type(valor).__name__ in {"date", "datetime", "time", "Timestamp", "NaTType"}:
        return False
    try:
        if pd.isna(valor):
            return False
    except (TypeError, ValueError):
        pass
    return True


def _normalizar_tabela(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Normaliza células exóticas; devolve (tabela, colunas normalizadas)."""
    if df is None or not len(df.columns):
        return df, []
    df = df.copy()
    # Consulta com alias repetido (SELECT 1 AS a, 2 AS a) ou documento
    # Mongo com chave repetida: nome duplicado quebra qualquer acesso por
    # coluna depois (df["a"] vira DataFrame). Desambigua com sufixo.
    if df.columns.duplicated().any():
        usados: set[str] = set()
        nomes = []
        for coluna in df.columns:
            nome = str(coluna)
            candidato, sufixo = nome, 2
            while candidato in usados:
                candidato = f"{nome}_{sufixo}"; sufixo += 1
            usados.add(candidato)
            nomes.append(candidato)
        df.columns = nomes
    normalizadas = []
    for coluna in df.columns:
        serie = df[coluna]
        if serie.dtype != object:
            continue
        # Coluna INTEIRA, não amostra: tipo exótico que só aparece depois
        # da linha 200 (BLOB/JSON esparso) escapava e quebrava depois.
        if any(_eh_exotico(v) or isinstance(v, Decimal) for v in serie):
            df[coluna] = serie.map(_normalizar_celula)
            normalizadas.append(str(coluna))
    return df, normalizadas


def ler_fonte(nome: str, cfg: dict, conector=None) -> tuple[dict[str, pd.DataFrame], list[dict]]:
    """Lê as tabelas declaradas e devolve (tabelas, linhagem sem credencial)."""
    problemas = validar_config_fonte(nome, cfg)
    if problemas:
        raise ErroFonte("configuração da fonte inválida:\n- " + "\n- ".join(problemas))
    tipo = tipo_normalizado(cfg)
    proprio = conector is None
    conector = conector or criar_conector(cfg)
    limite_fonte = cfg.get("limite_linhas")
    tabelas, linhagem = {}, []
    try:
        for nome_tabela, regra in tabelas_declaradas(cfg).items():
            # limite da tabela funciona de verdade (antes era aceito e
            # ignorado): vale o menor entre o da fonte e o da tabela
            limites = [int(x) for x in (limite_fonte, regra.get("limite_linhas"))
                       if x]
            limite = min(limites) if limites else None
            try:
                permitidas = set(tabelas_declaradas(cfg)) | {
                    str(x) for x in (regra.get("tabelas_permitidas") or [])}
                import inspect
                kwargs = {"limite": limite}
                if "tabelas_permitidas" in inspect.signature(conector.ler).parameters:
                    kwargs["tabelas_permitidas"] = permitidas
                df = conector.ler(nome_tabela, regra, **kwargs)
            except ErroFonte:
                raise
            except Exception as erro:  # noqa: BLE001 - erro do driver vira frase clara
                detalhe = str(erro).split("\n")[0][:240]
                raise ErroFonte(
                    f"não consegui ler '{nome_tabela}' da fonte '{nome}' "
                    f"({tipo}): {detalhe}. Confira se o banco está no ar, se a "
                    "conexão do .env está certa e se a tabela existe.") from erro
            df, colunas_normalizadas = _normalizar_tabela(df)
            tabelas[nome_tabela] = df
            linhagem.append({
                "fonte": nome, "tipo": tipo,
                "banco": cfg.get("banco") or "",
                "schema": regra.get("schema") or cfg.get("schema") or "",
                "tabela": regra.get("colecao") or nome_tabela,
                "linhas_lidas": int(len(df)),
                "consulta_declarada": bool(regra.get("consulta")),
                "colunas_normalizadas": colunas_normalizadas,
                "limite_linhas": limite,
                "truncado": bool(getattr(conector, "ultimo_truncado", False)),
                **({"aviso": f"limite_linhas={limite} atingido: há mais linhas "
                             "na fonte; o relatório cobre só as primeiras "
                             f"{len(df)} — não é a base completa"}
                   if getattr(conector, "ultimo_truncado", False) else {}),
            })
    finally:
        if proprio:
            conector.fechar()
    return tabelas, linhagem
