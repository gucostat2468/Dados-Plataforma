"""Captura versionada de origens SQL em transacao somente leitura.

O extrator nunca executa DDL nem DML na origem. Os resultados seguem em lotes
para um schema temporario PostgreSQL e para arquivos Parquet Bronze.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import date, datetime
from datetime import time as datetime_time
from io import StringIO
from pathlib import Path
from typing import Any
from uuid import UUID

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from motor.catalogo import InfoTabela
from motor.conexao import conexao_somente_leitura
from motor.silver_sql import normalizar_nome


def _gravar_parquet_bronze(linhas: list[tuple], colunas: list[str], caminho: Path) -> None:
    """Grava um lote do Bronze com schema textual explícito em todas as colunas.

    Sem o schema explícito, coluna toda nula no lote infere tipo null no
    Parquet e o conjunto de parts fica ilegível quando o lote seguinte
    traz valor (coluna esparsa em carga grande).
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    tabela = pa.table({
        coluna: pa.array([_texto(linha[i]) for linha in linhas], type=pa.large_string())
        for i, coluna in enumerate(colunas)
    })
    pq.write_table(tabela, caminho, compression="snappy")


def _identificador(nome: str) -> str:
    if not nome or "\x00" in nome:
        raise ValueError(f"Identificador de origem invalido: {nome!r}")
    return '"' + nome.replace('"', '""') + '"'


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    if isinstance(valor, (bytes, bytearray, memoryview)):
        return "base64:" + base64.b64encode(bytes(valor)).decode("ascii")
    if isinstance(valor, (dict, list, tuple)):
        return json.dumps(valor, ensure_ascii=False, default=str, separators=(",", ":"))
    if isinstance(valor, (datetime, date, datetime_time)):
        return valor.isoformat()
    if isinstance(valor, UUID):
        return str(valor)
    return str(valor)


def _csv_linha(valores: tuple[Any, ...]) -> str:
    campos = []
    for valor in valores:
        convertido = _texto(valor)
        if convertido is None:
            campos.append(r"\N")
        else:
            campos.append('"' + convertido.replace('"', '""') + '"')
    return ",".join(campos) + "\n"


def capturar_snapshot_bronze(
    origem: Engine,
    destino: Engine,
    infos: list[InfoTabela],
    schema_origem: str,
    schema_snapshot: str,
    pasta_bronze: Path,
    tamanho_lote: int = 10_000,
) -> dict:
    """Copia tabelas selecionadas em lotes, sem materializar tabelas inteiras em RAM."""
    if destino.dialect.name != "postgresql":
        raise ValueError("O destino Bronze temporario precisa ser PostgreSQL nesta versao.")
    if tamanho_lote < 100 or tamanho_lote > 100_000:
        raise ValueError("tamanho_lote deve ficar entre 100 e 100000 linhas.")

    pasta_bronze.mkdir(parents=True, exist_ok=True)
    counts, tempos = {}, {}
    prep = origem.dialect.identifier_preparer
    nomes_tabela = [normalizar_nome(info.nome) for info in infos]
    if len(set(nomes_tabela)) != len(nomes_tabela):
        raise ValueError("Duas tabelas de origem geram o mesmo nome apos normalizacao; ajuste a selecao.")

    with destino.begin() as conn_dest:
        conn_dest.execute(text(f"CREATE SCHEMA {_identificador(schema_snapshot)}"))
        raw = conn_dest.connection.driver_connection
        with conexao_somente_leitura(origem):
            pass  # valida conexao e permissao READ ONLY antes de qualquer leitura grande

        # Uma transacao repeatable-read unica garante que todas as tabelas venham do mesmo snapshot.
        with conexao_somente_leitura(origem) as conn_src:
            for info in infos:
                inicio = time.perf_counter()
                nomes_norm = [normalizar_nome(c.nome) for c in info.colunas]
                if len(set(nomes_norm)) != len(nomes_norm):
                    raise ValueError(f"Colunas de {info.nome} colidem depois da normalizacao.")
                nome_tab = normalizar_nome(info.nome)
                cols_orig = [c.nome for c in info.colunas]
                if not cols_orig:
                    raise ValueError(f"Tabela {info.nome} nao possui colunas legiveis.")
                fqn = f"{_identificador(schema_snapshot)}.{_identificador(nome_tab)}"
                defs = ", ".join(f"{_identificador(c)} TEXT" for c in cols_orig)
                conn_dest.execute(text(f"CREATE TABLE {fqn} ({defs})"))

                schema_q = prep.quote_schema(schema_origem) if schema_origem else None
                table_q = prep.quote(info.nome)
                source_fqn = f"{schema_q}.{table_q}" if schema_q else table_q
                columns_q = ", ".join(prep.quote(c) for c in cols_orig)
                query = text(f"SELECT {columns_q} FROM {source_fqn}")
                arquivo_dir = pasta_bronze / nome_tab
                arquivo_dir.mkdir(parents=True, exist_ok=True)
                linhas = 0
                copy_sql = f"COPY {fqn} ({', '.join(_identificador(c) for c in cols_orig)}) FROM STDIN WITH (FORMAT CSV, NULL E'\\\\N')"
                result = conn_src.execution_options(yield_per=tamanho_lote).execute(query)
                try:
                    for numero_lote, particao in enumerate(result.partitions(tamanho_lote)):
                        linhas_df = [tuple(row) for row in particao]
                        if not linhas_df:
                            continue
                        buffer = StringIO("".join(_csv_linha(row) for row in linhas_df))
                        with raw.cursor() as cursor:
                            cursor.copy_expert(copy_sql, buffer)
                        # Parquet Bronze na MESMA representação textual do
                        # snapshot no destino: tipo inferido por lote quebrava
                        # o conjunto (coluna toda nula no 1º lote vira tipo
                        # null, o lote seguinte vem int e o dataset inteiro
                        # fica ilegível — coluna esparsa em carga grande).
                        _gravar_parquet_bronze(
                            linhas_df, cols_orig,
                            arquivo_dir / f"part-{numero_lote:05d}.parquet")
                        linhas += len(linhas_df)
                finally:
                    result.close()
                if linhas == 0:
                    _gravar_parquet_bronze([], cols_orig,
                                           arquivo_dir / "part-00000.parquet")
                counts[info.nome] = linhas
                tempos[info.nome] = round(time.perf_counter() - inicio, 3)

    return {
        "schema": schema_snapshot,
        "linhas_por_tabela": counts,
        "segundos_por_tabela": tempos,
        "linhas_total": sum(counts.values()),
        "origem_snapshot": "REPEATABLE READ + READ ONLY (PostgreSQL); SELECT-only + permissao least-privilege (outros drivers)",
    }


def excluir_schema_snapshot(engine: Engine, schema_snapshot: str) -> None:
    """Remove apenas o schema temporario de extracao no banco analitico separado."""
    with engine.begin() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {_identificador(schema_snapshot)} CASCADE"))
