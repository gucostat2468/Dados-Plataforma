import fnmatch
import json
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from motor.conexao import conexao_somente_leitura

PALAVRAS_PESSOAIS_LGPD = {
    "email", "e_mail", "cpf", "cnpj", "telefone", "celular", "endereco", "rg", "whatsapp",
    "nome_cliente", "nome_colaborador", "nome_paciente", "titular", "senha", "password",
}


def eh_coluna_lgpd(nome_col: str) -> bool:
    low = str(nome_col).strip().lower()
    if low in PALAVRAS_PESSOAIS_LGPD:
        return True
    partes = set(low.split("_"))
    return bool(partes & {"email", "cpf", "telefone", "celular", "endereco", "rg", "whatsapp", "senha"})


@dataclass
class InfoColuna:
    nome: str
    tipo_sql: str
    anulavel: bool
    eh_pk: bool = False
    fk_destino: str | None = None
    eh_lgpd: bool = False


@dataclass
class InfoTabela:
    schema: str
    nome: str
    linhas_estimadas: int
    tamanho_mb: float
    pks: list[str] = field(default_factory=list)
    fks: list[dict] = field(default_factory=list)
    colunas: list[InfoColuna] = field(default_factory=list)
    papel_sugerido: str = "NAO_CLASSIFICADO"  # somente a configuracao de negocio define FATO/DIM


def listar_tabelas_schema(engine: Engine, schema: str = "public") -> list[dict]:
    """Lista todas as tabelas do schema com contagem estimada e tamanho em MB."""
    if engine.dialect.name != "postgresql":
        insp = inspect(engine)
        return [{"nome": nome, "linhas_estimadas": None, "tamanho_mb": None}
                for nome in insp.get_table_names(schema=schema)]
    sql = text("""
        SELECT
            t.table_name AS nome,
            COALESCE(c.reltuples::bigint, 0) AS linhas_estimadas,
            ROUND(pg_total_relation_size(quote_ident(t.table_schema) || '.' || quote_ident(t.table_name)) / 1048576.0, 2) AS tamanho_mb
        FROM information_schema.tables t
        LEFT JOIN pg_catalog.pg_namespace n ON n.nspname = t.table_schema
        LEFT JOIN pg_catalog.pg_class c ON c.relnamespace = n.oid AND c.relname = t.table_name
        WHERE t.table_schema = :schema
          AND t.table_type = 'BASE TABLE'
        ORDER BY t.table_name
    """)
    with conexao_somente_leitura(engine) as conn:
        rows = conn.execute(sql, {"schema": schema}).mappings().all()
    return [dict(r) for r in rows]


def filtrar_tabelas_selecionadas(
    todas: list[dict],
    selecao: str | list[str],
    ignorar: list[str] | None = None,
) -> list[dict]:
    """Aplica seleção explícita (ex: ['vendas', 'clientes']) ou '*' com padrões de exclusão."""
    ignorar = ignorar or []
    nomes_disponiveis = {t["nome"]: t for t in todas}

    if isinstance(selecao, list):
        faltando = [n for n in selecao if n not in nomes_disponiveis]
        if faltando:
            raise ValueError(f"Tabela(s) não encontrada(s) no schema: {faltando}")
        return [nomes_disponiveis[n] for n in selecao]

    if str(selecao).strip() != "*":
        lista = [x.strip() for x in str(selecao).split(",") if x.strip()]
        return filtrar_tabelas_selecionadas(todas, lista, ignorar)

    escolhidas = []
    for t in todas:
        nome = t["nome"]
        if any(fnmatch.fnmatch(nome, pad) for pad in ignorar):
            continue
        escolhidas.append(t)
    return escolhidas


def inspecionar_tabelas(engine: Engine, schema: str, tabelas_meta: list[dict]) -> list[InfoTabela]:
    """Extrai metadados completos (colunas, tipos, PKs, FKs, LGPD) via information_schema."""
    nomes = [t["nome"] for t in tabelas_meta]
    if not nomes:
        return []

    if engine.dialect.name != "postgresql":
        insp = inspect(engine)
        resultado = []
        for meta in tabelas_meta:
            tabela = meta["nome"]
            pk = insp.get_pk_constraint(tabela, schema=schema).get("constrained_columns") or []
            fks, fk_col_dest = [], {}
            for fk_meta in insp.get_foreign_keys(tabela, schema=schema):
                tabela_destino = fk_meta.get("referred_table") or ""
                for col_o, col_d in zip(fk_meta.get("constrained_columns") or [],
                                        fk_meta.get("referred_columns") or []):
                    fk = {"tabela_origem": tabela, "coluna_origem": col_o,
                          "tabela_destino": tabela_destino, "coluna_destino": col_d}
                    fks.append(fk)
                    fk_col_dest[(tabela, col_o)] = f"{tabela_destino}.{col_d}"
            colunas = [
                InfoColuna(
                    nome=c["name"], tipo_sql=str(c["type"]), anulavel=bool(c.get("nullable", True)),
                    eh_pk=c["name"] in pk, fk_destino=fk_col_dest.get((tabela, c["name"])),
                    eh_lgpd=eh_coluna_lgpd(c["name"]),
                )
                for c in insp.get_columns(tabela, schema=schema)
            ]
            info = InfoTabela(
                schema=schema, nome=tabela,
                linhas_estimadas=max(0, int(meta.get("linhas_estimadas") or 0)),
                tamanho_mb=float(meta.get("tamanho_mb") or 0), pks=list(pk), fks=fks, colunas=colunas,
            )
            resultado.append(info)
        return resultado

    sql_cols = text("""
        SELECT table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema = :schema AND table_name = ANY(:tabelas)
        ORDER BY table_name, ordinal_position
    """)
    sql_pks = text("""
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
        WHERE tc.table_schema = :schema
          AND tc.constraint_type = 'PRIMARY KEY'
          AND tc.table_name = ANY(:tabelas)
        ORDER BY tc.table_name, kcu.ordinal_position
    """)
    sql_fks = text("""
        SELECT
            tc.table_name AS tabela_origem,
            kcu.column_name AS coluna_origem,
            ccu.table_name AS tabela_destino,
            ccu.column_name AS coluna_destino
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage ccu
          ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
        WHERE tc.table_schema = :schema
          AND tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_name = ANY(:tabelas)
    """)

    with conexao_somente_leitura(engine) as conn:
        cols_rows = conn.execute(sql_cols, {"schema": schema, "tabelas": nomes}).mappings().all()
        pks_rows = conn.execute(sql_pks, {"schema": schema, "tabelas": nomes}).mappings().all()
        fks_rows = conn.execute(sql_fks, {"schema": schema, "tabelas": nomes}).mappings().all()

    pks_map: dict[str, list[str]] = {}
    for r in pks_rows:
        pks_map.setdefault(r["table_name"], []).append(r["column_name"])

    fks_map: dict[str, list[dict]] = {}
    fk_col_dest: dict[tuple[str, str], str] = {}
    for r in fks_rows:
        fks_map.setdefault(r["tabela_origem"], []).append(dict(r))
        fk_col_dest[(r["tabela_origem"], r["coluna_origem"])] = f"{r['tabela_destino']}.{r['coluna_destino']}"

    cols_map: dict[str, list[InfoColuna]] = {}
    for r in cols_rows:
        tn, cn = r["table_name"], r["column_name"]
        cols_map.setdefault(tn, []).append(
            InfoColuna(
                nome=cn,
                tipo_sql=r["data_type"],
                anulavel=(r["is_nullable"] == "YES"),
                eh_pk=(cn in pks_map.get(tn, [])),
                fk_destino=fk_col_dest.get((tn, cn)),
                eh_lgpd=eh_coluna_lgpd(cn),
            )
        )

    resultado: list[InfoTabela] = []
    for meta in tabelas_meta:
        tn = meta["nome"]
        info = InfoTabela(
            schema=schema,
            nome=tn,
            linhas_estimadas=max(0, int(meta.get("linhas_estimadas", 0))),
            tamanho_mb=float(meta.get("tamanho_mb", 0.0)),
            pks=pks_map.get(tn, []),
            fks=fks_map.get(tn, []),
            colunas=cols_map.get(tn, []),
        )
        resultado.append(info)
    return resultado


def detectar_schema_drift(infos_atuais: list[InfoTabela], manifesto_anterior: Path) -> list[dict]:
    """Compara o schema atual do PostgreSQL contra o último _manifesto.json publicado."""
    if not manifesto_anterior.exists():
        return []
    try:
        ant = json.loads(manifesto_anterior.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    origem_ant = ant.get("schema_origem") or {}
    alertas: list[dict] = []

    for info in infos_atuais:
        if info.nome not in origem_ant:
            alertas.append({"tabela": info.nome, "tipo": "TABELA_NOVA", "detalhe": "Tabela nova detectada na origem."})
            continue
        cols_ant = origem_ant[info.nome]
        cols_atu = {c.nome: c.tipo_sql for c in info.colunas}

        for cn in sorted(set(cols_ant) - set(cols_atu)):
            alertas.append({"tabela": info.nome, "tipo": "COLUNA_REMOVIDA", "detalhe": f"Coluna '{cn}' sumiu da origem (era {cols_ant[cn]})."})
        for cn in sorted(set(cols_atu) - set(cols_ant)):
            alertas.append({"tabela": info.nome, "tipo": "COLUNA_NOVA", "detalhe": f"Coluna nova '{cn}' ({cols_atu[cn]})."})
        for cn in sorted(set(cols_atu) & set(cols_ant)):
            if cols_ant[cn] != cols_atu[cn]:
                alertas.append({"tabela": info.nome, "tipo": "TIPO_ALTERADO", "detalhe": f"Coluna '{cn}' mudou de '{cols_ant[cn]}' para '{cols_atu[cn]}'."})
    return alertas
