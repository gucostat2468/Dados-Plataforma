import os
import re
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

IDENT_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def quote_ident(nome: str) -> str:
    """Valida e protege identificadores SQL (schema, tabela, coluna) contra SQL injection."""
    limpo = str(nome).strip()
    if not limpo or not IDENT_RE.match(limpo):
        raise ValueError(f"Identificador SQL inválido: {nome!r}")
    if len(limpo.encode("utf-8")) > 63:
        raise ValueError(
            f"Identificador SQL longo demais ({len(limpo)} caracteres; "
            f"PostgreSQL corta em 63 bytes e colide): {nome!r}")
    return f'"{limpo}"'


def carregar_config_bancos(caminho: Path = Path("config/bancos.yaml")) -> dict:
    load_dotenv()
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {caminho}")
    from motor_lake.yaml_seguro import carregar_yaml
    dados = carregar_yaml(caminho, padrao={})
    bancos = dados.get("bancos") or {}
    from motor_lake.validacao_config import garantir, validar_bancos
    garantir(str(caminho), validar_bancos(bancos))
    return bancos


def _criar_engine(cfg_banco: dict, chave_env: str, legado: str | None = None) -> Engine:
    env_var = cfg_banco.get(chave_env) or (cfg_banco.get(legado) if legado else None)
    # sem fallback para url no YAML: credencial só pelo .env
    url = os.getenv(env_var) if env_var else None
    if not url:
        raise ValueError(
            f"Variável de ambiente '{env_var}' não definida. "
            f"Copie .env.example para .env e informe a URL do PostgreSQL."
        )
    # URL "crua" do banco (como nos exemplos da documentação) completa o
    # driver que o projeto instala: postgresql:// cairia no psycopg (v3),
    # que não vem nas dependências, e quebrava com ModuleNotFoundError cru.
    url = str(url)
    for cru, com_driver in (("postgresql://", "postgresql+psycopg2://"),
                            ("postgres://", "postgresql+psycopg2://"),
                            ("mysql://", "mysql+pymysql://"),
                            ("mariadb://", "mysql+pymysql://")):
        if url.startswith(cru):
            url = com_driver + url[len(cru):]
            break
    kwargs = {"pool_pre_ping": True, "future": True}
    if not url.startswith("sqlite"):
        kwargs.update(pool_size=2, max_overflow=2)
    try:
        return create_engine(url, **kwargs)
    except ModuleNotFoundError as erro:
        raise ValueError(
            f"Driver do banco não instalado ({erro.name}). Instale as "
            "dependências do projeto (pip install -r requirements.txt; "
            "fontes opcionais em requirements-fontes.txt) e rode de novo."
        ) from erro


def criar_engine_banco(cfg_banco: dict) -> Engine:
    """Compatibilidade para scripts de treino antigos; não usar como engine de escrita."""
    return _criar_engine(cfg_banco, "conexao_origem_env", "conexao_env")


def criar_engine_origem(cfg_banco: dict) -> Engine:
    """Cria a conexão de leitura. Para uma origem PostgreSQL, prefira usuário SELECT-only."""
    return _criar_engine(cfg_banco, "conexao_origem_env", "conexao_env")


def criar_engine_destino(cfg_banco: dict) -> Engine:
    """Cria o banco analítico isolado. Nunca infere o destino a partir da URL da origem."""
    env_var = cfg_banco.get("conexao_destino_env")
    if not env_var or not os.getenv(env_var):
        raise ValueError(
            "Destino analítico não configurado. Defina conexao_destino_env em config/bancos.yaml "
            "e a URL correspondente no .env. A origem nunca será usada para gravar camadas."
        )
    engine = _criar_engine(cfg_banco, "conexao_destino_env")
    if engine.dialect.name != "postgresql" or engine.dialect.driver != "psycopg2":
        engine.dispose()
        raise ValueError("O destino precisa usar PostgreSQL com o driver psycopg2 instalado.")
    return engine


def validar_origem_destino_separados(origem: Engine, destino: Engine) -> None:
    """Bloqueia escrita se origem e destino apontarem para o mesmo banco físico lógico."""
    a, b = origem.url, destino.url
    mesmo_host = (a.host or "").casefold() == (b.host or "").casefold()
    mesmo_porta = a.port == b.port
    mesmo_banco = (a.database or "").casefold() == (b.database or "").casefold()
    if origem.dialect.name == destino.dialect.name and mesmo_host and mesmo_porta and mesmo_banco:
        raise ValueError(
            "Origem e destino apontam para o mesmo banco. A execução foi bloqueada para proteger os dados de origem. "
            "Configure um banco analítico separado em conexao_destino_env."
        )
    if origem.dialect.name == destino.dialect.name == "postgresql":
        consulta = text("SELECT current_database(), inet_server_addr()::text, inet_server_port()")
        with conexao_somente_leitura(origem) as conn_origem:
            identidade_origem = tuple(conn_origem.execute(consulta).one())
        with conexao_somente_leitura(destino) as conn_destino:
            identidade_destino = tuple(conn_destino.execute(consulta).one())
        if identidade_origem == identidade_destino:
            raise ValueError(
                "Origem e destino resolveram para a mesma instância e banco PostgreSQL. "
                "A publicação foi bloqueada para proteger a origem."
            )


@contextmanager
def conexao_somente_leitura(engine: Engine, isolation: str = "REPEATABLE READ"):
    """Transação de snapshot. No PostgreSQL, READ ONLY é imposto pelo próprio servidor."""
    with engine.connect() as conn, conn.begin():
        if engine.dialect.name == "postgresql":
            if isolation not in {"READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"}:
                raise ValueError("Nível de isolamento não permitido.")
            conn.execute(text(f"SET TRANSACTION ISOLATION LEVEL {isolation}, READ ONLY"))
        yield conn
