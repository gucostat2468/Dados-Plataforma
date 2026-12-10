import os
import re
from contextlib import contextmanager
from pathlib import Path

import yaml
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def quote_ident(nome: str) -> str:
    """Valida e protege identificadores SQL (schema, tabela, coluna) contra SQL injection."""
    limpo = str(nome).strip()
    if not limpo or not IDENT_RE.match(limpo):
        raise ValueError(f"Identificador SQL inválido: {nome!r}")
    return f'"{limpo}"'


def carregar_config_bancos(caminho: Path = Path("config/bancos.yaml")) -> dict:
    load_dotenv()
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {caminho}")
    dados = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
    return dados.get("bancos") or {}


def criar_engine_banco(cfg_banco: dict) -> Engine:
    env_var = cfg_banco.get("conexao_env")
    url = os.getenv(env_var) if env_var else cfg_banco.get("url")
    if not url:
        raise ValueError(
            f"Variável de ambiente '{env_var}' não definida. "
            f"Copie .env.example para .env e informe a URL do PostgreSQL."
        )
    return create_engine(url, pool_pre_ping=True, future=True)


@contextmanager
def conexao_somente_leitura(engine: Engine):
    """Abre uma transação estritamente READ ONLY para leitura segura na origem."""
    with engine.connect() as conn, conn.begin():
        conn.execute(text("SET TRANSACTION READ ONLY"))
        yield conn
