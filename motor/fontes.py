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
    for chave in cfg:
        if str(chave).lower() in _CHAVES_PROIBIDAS:
            problemas.append(
                f"{base}.{chave}: credencial não vai no YAML; use conexao_env "
                "apontando para a variável de ambiente do .env"
            )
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
            problemas.append(f"{base}.tabelas: nome de tabela inválido: {nome_tabela!r}")
            continue
        regra = regra or {}
        consulta = regra.get("consulta")
        if consulta and not re.match(r"^\s*(select|with)\b", str(consulta), re.IGNORECASE):
            problemas.append(
                f"{base}.tabelas.{nome_tabela}.consulta: só leitura — a consulta "
                "precisa começar com SELECT ou WITH"
            )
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
    tabelas = cfg.get("tabelas") or {}
    if isinstance(tabelas, dict):
        return {str(n): dict(r or {}) for n, r in tabelas.items()}
    saida = {}
    for item in tabelas:
        if isinstance(item, dict):
            saida[str(item["nome"])] = dict(item)
        else:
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
            sql = str(consulta).strip().rstrip(";")
            if not re.match(r"^\s*(select|with)\b", sql, re.IGNORECASE):
                raise ErroFonte("consulta declarada precisa começar com SELECT ou WITH (somente leitura)")
        else:
            schema = (regra or {}).get("schema") or self.schema
            alvo = f"{self._quote(schema)}.{self._quote(nome_tabela)}" if schema else self._quote(nome_tabela)
            sql = f"SELECT * FROM {alvo}"
        if limite:
            sql = f"SELECT * FROM ({sql}) AS _amostra LIMIT {int(limite)}"
        return pd.read_sql_query(sql, self.engine)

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
        filtro = (regra or {}).get("filtro") or {}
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
