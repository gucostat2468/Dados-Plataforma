"""Conectores de fonte com interface única (PostgreSQL, MySQL, SQLite,
MongoDB e Databricks/Spark SQL).

Cada fonte declarada em ``config/bancos.yaml`` (seção ``fontes``) lê as
tabelas/coleções/consultas declaradas e entrega o mesmo formato interno:
``{nome_tabela: DataFrame}`` + linhagem sem credencial. O relatório completo
é gerado pelo MESMO motor da esteira de planilhas (ver
``motor/relatorio_fonte.py``) — fonte nova é configuração + conector, nunca
um segundo motor de relatório.

Segurança:
- credencial só por variável de ambiente (``conexao_env``); URL, senha ou
  token escritos no YAML são rejeitados na validação;
- leitura somente: o conector só emite ``SELECT``/``find`` nas tabelas
  declaradas (consulta declarada precisa começar com SELECT/WITH);
- drivers são opcionais e importados preguiçosamente: sem o driver, o erro
  diz exatamente o que instalar e o núcleo da plataforma continua de pé.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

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
    r"\b(sleep|pg_sleep|benchmark|load_file|dblink|lo_export|lo_import|"
    r"xp_cmdshell|openrowset|load_extension|pg_read_file|pg_ls_dir|"
    r"sys_exec|sys_eval|waitfor)\s*\(",
    re.IGNORECASE)


def _sem_textos_sql(sql: str) -> str:
    """Remove strings/comentários para a checagem não confundir dado com comando."""
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sql = re.sub(r'"(?:[^"]|"")*"', '""', sql)
    return sql


def problema_consulta(consulta) -> str | None:
    """None se a consulta declarada é leitura pura; senão o motivo, em linguagem simples."""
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
    achou = _FUNCOES_PERIGOSAS.search(limpo)
    if achou:
        return (f"só leitura — a função '{achou.group(1).upper()}' dorme, queima CPU, lê "
                "arquivo do servidor ou executa código; não é leitura de negócio")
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
    if cfg.get("conexao_env") and not _ENV.match(str(cfg["conexao_env"])):
        problemas.append(f"{base}.conexao_env: precisa ser o NOME da variável no .env "
                         "(maiúsculas), nunca a URL com senha")
    if cfg.get("schema") and not _IDENT.match(str(cfg["schema"])):
        problemas.append(f"{base}.schema: identificador SQL inválido: {cfg['schema']!r}")
    limite = cfg.get("limite_linhas")
    if limite is not None and (not isinstance(limite, int) or isinstance(limite, bool)
                               or limite <= 0):
        problemas.append(f"{base}.limite_linhas: precisa ser inteiro positivo (veio {limite!r})")
    try:
        tipo = tipo_normalizado(cfg)
    except ErroFonte as erro:
        return problemas + [f"{base}.tipo: {erro}"]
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
    for nome_tabela, regra in itens:
        if not nome_tabela or not _IDENT.match(str(nome_tabela)):
            problemas.append(f"{base}.tabelas: nome de tabela inválido: {nome_tabela!r} "
                             "(cada tabela da lista precisa de 'nome')")
            continue
        if regra is not None and not isinstance(regra, dict):
            problemas.append(f"{base}.tabelas.{nome_tabela}: regra precisa ser um mapa")
            continue
        regra = regra or {}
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
            motivo = problema_consulta(consulta)
            if motivo:
                problemas.append(f"{base}.tabelas.{nome_tabela}.consulta: {motivo}")
        papel = str(regra.get("papel") or "").upper()
        if papel and papel not in {"FATO", "DIM", "TABELA"}:
            problemas.append(f"{base}.tabelas.{nome_tabela}.papel: use FATO, DIM ou TABELA")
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


class ConectorSQL:
    """PostgreSQL/MySQL/SQLite/Databricks via SQLAlchemy (somente leitura)."""

    def __init__(self, tipo: str, engine=None, schema: str | None = None):
        self.tipo = tipo
        self.engine = engine
        self.schema = schema

    def _quote(self, nome: str) -> str:
        if not _IDENT.match(str(nome)):
            raise ErroFonte(f"identificador inválido: {nome!r}")
        aspas = "`" if self.tipo in {"mysql", "databricks"} else '"'
        return f"{aspas}{nome}{aspas}"

    def ler(self, nome_tabela: str, regra: dict, limite: int | None = None) -> pd.DataFrame:
        consulta = (regra or {}).get("consulta")
        if consulta:
            motivo = problema_consulta(consulta)
            if motivo:
                raise ErroFonte(f"consulta declarada recusada: {motivo}")
            sql = str(consulta).strip().rstrip(";").strip()
        else:
            schema = (regra or {}).get("schema") or self.schema
            alvo = f"{self._quote(schema)}.{self._quote(nome_tabela)}" if schema else self._quote(nome_tabela)
            sql = f"SELECT * FROM {alvo}"
        if limite is not None:
            if not isinstance(limite, int) or isinstance(limite, bool) or limite <= 0:
                raise ErroFonte(f"limite de linhas inválido: {limite!r} (inteiro positivo)")
            sql = f"SELECT * FROM ({sql}) AS _amostra LIMIT {limite}"
        # Segunda trava, no servidor: transação somente leitura. Mesmo que uma
        # consulta esperta passe pela checagem de texto, o banco recusa escrever.
        # (Dublê de teste sem connect() cai na leitura direta.)
        if self.engine is None or not hasattr(self.engine, "connect"):
            return pd.read_sql_query(sql, self.engine)
        from sqlalchemy import text
        dialeto = getattr(getattr(self.engine, "dialect", None), "name", self.tipo)
        preparo = {"postgresql": "SET TRANSACTION READ ONLY",
                   "mysql": "SET SESSION TRANSACTION READ ONLY",
                   "sqlite": "PRAGMA query_only = ON"}.get(dialeto)
        with self.engine.connect() as conn:
            with conn.begin():
                if preparo:
                    conn.execute(text(preparo))
                return pd.read_sql_query(sql, conn)

    def fechar(self):
        if self.engine is not None and hasattr(self.engine, "dispose"):
            self.engine.dispose()


class ConectorMongo:
    """MongoDB via pymongo (find somente leitura, _id vira texto)."""

    def __init__(self, cliente=None, banco: str | None = None):
        self.tipo = "mongodb"
        self.cliente = cliente
        self.banco = banco

    def ler(self, nome_tabela: str, regra: dict, limite: int | None = None) -> pd.DataFrame:
        colecao = (regra or {}).get("colecao") or nome_tabela
        if not _IDENT.match(str(colecao)):
            raise ErroFonte(f"nome de coleção inválido: {colecao!r}")
        filtro = (regra or {}).get("filtro") or {}
        if not isinstance(filtro, dict) or _filtro_mongo_perigoso(filtro):
            raise ErroFonte("filtro Mongo inválido: $where/$function executam código "
                            "e não são aceitos")
        cursor = self.cliente[self.banco][colecao].find(filtro)
        if limite:
            cursor = cursor.limit(int(limite))
        df = pd.DataFrame(list(cursor))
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
    if tipo == "mongodb":
        from pymongo import MongoClient

        return ConectorMongo(MongoClient(_url_da_env(cfg), serverSelectionTimeoutMS=10_000),
                             banco=cfg.get("banco"))
    from sqlalchemy import create_engine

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
    return ConectorSQL(tipo, create_engine(url), schema=cfg.get("schema"))


def ler_fonte(nome: str, cfg: dict, conector=None) -> tuple[dict[str, pd.DataFrame], list[dict]]:
    """Lê as tabelas declaradas e devolve (tabelas, linhagem sem credencial)."""
    problemas = validar_config_fonte(nome, cfg)
    if problemas:
        raise ErroFonte("configuração da fonte inválida:\n- " + "\n- ".join(problemas))
    tipo = tipo_normalizado(cfg)
    proprio = conector is None
    conector = conector or criar_conector(cfg)
    limite = cfg.get("limite_linhas")
    tabelas, linhagem = {}, []
    try:
        for nome_tabela, regra in tabelas_declaradas(cfg).items():
            df = conector.ler(nome_tabela, regra, limite=int(limite) if limite else None)
            tabelas[nome_tabela] = df
            linhagem.append({
                "fonte": nome, "tipo": tipo,
                "banco": cfg.get("banco") or "",
                "schema": regra.get("schema") or cfg.get("schema") or "",
                "tabela": regra.get("colecao") or nome_tabela,
                "linhas_lidas": int(len(df)),
                "consulta_declarada": bool(regra.get("consulta")),
            })
    finally:
        if proprio:
            conector.fechar()
    return tabelas, linhagem
