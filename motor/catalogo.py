import fnmatch
import json
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import text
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
    papel_sugerido: str = "DIM"  # "FATO" ou "DIM"


def listar_tabelas_schema(engine: Engine, schema: str = "public") -> list[dict]:
    """Lista todas as tabelas do schema com contagem estimada e tamanho em MB."""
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


def _inferir_papel_tabela(info: InfoTabela) -> str:
    """Classifica automaticamente se a tabela tende a ser FATO ou DIMENSÃO."""
    nome_low = info.nome.lower()
    if any(p in nome_low for p in ("venda", "pedido", "item", "lancamento", "transacao", "fatura", "entrega", "atendimento", "folha", "chamado")):
        return "FATO"
    if any(p in nome_low for p in ("cliente", "produto", "loja", "fornecedor", "colaborador", "departamento", "categoria", "conta", "plano", "unidade")):
        return "DIM"
    # Heurística estrutural: tabelas com >= 2 FKs ou FK + coluna monetária/data tendem a ser FATO
    n_fks = len(info.fks) + sum(
        1 for c in info.colunas
        if c.nome.lower().startswith("id_") and not c.eh_pk and c.nome.lower() not in {f"id_{nome_low}", f"id_{nome_low.rstrip('s')}"}
    )
    tem_medida = any(
        c.tipo_sql in ("numeric", "double precision", "real", "money")
        for c in info.colunas
    )
    return "FATO" if (n_fks >= 2 or (n_fks >= 1 and tem_medida)) else "DIM"


def inspecionar_tabelas(engine: Engine, schema: str, tabelas_meta: list[dict]) -> list[InfoTabela]:
    """Extrai metadados completos (colunas, tipos, PKs, FKs, LGPD) via information_schema."""
    nomes = [t["nome"] for t in tabelas_meta]
    if not nomes:
        return []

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
        info.papel_sugerido = _inferir_papel_tabela(info)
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
