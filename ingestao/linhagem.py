"""Registro de linhagem da ingestão (Fase 5).

Cada arquivo lido gera um registro auditável: de onde veio (arquivo,
hash SHA-256, tamanho, formato e como foi interpretado), quando foi lido,
quantas linhas entraram e qual regra/tabela do projeto o consumiu.
Os registros são anexados em JSONL na pasta de controle do lake
(``5_controle/linhagem.jsonl``), um por linha, sem reescrever o passado.
"""
import json
from datetime import datetime, timezone
from pathlib import Path


def registro_de_leitura(metadados, tabela=None, regra=None, projeto=None) -> dict:
    """Monta o registro de linhagem a partir dos metadados do leitor."""
    return {
        "lido_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "projeto": projeto,
        "tabela": tabela,
        "regra": regra,
        "origem": {k: metadados.get(k) for k in
                   ("arquivo", "formato", "sha256", "tamanho_bytes", "aba",
                    "separador", "codificacao", "cabecalho_linha",
                    "linhas_total_removidas") if metadados.get(k) is not None},
        "linhas_lidas": metadados.get("linhas_lidas"),
        "colunas": metadados.get("colunas"),
    }


def gravar_linhagem(pasta_controle, registros) -> Path:
    """Anexa registros ao linhagem.jsonl da pasta de controle e devolve o caminho."""
    pasta = Path(pasta_controle)
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / "linhagem.jsonl"
    with arquivo.open("a", encoding="utf-8") as fh:
        for registro in registros:
            fh.write(json.dumps(registro, ensure_ascii=False, default=str) + "\n")
    return arquivo


def ler_linhagem(pasta_controle) -> list[dict]:
    arquivo = Path(pasta_controle) / "linhagem.jsonl"
    if not arquivo.exists():
        return []
    return [json.loads(linha) for linha in
            arquivo.read_text(encoding="utf-8").splitlines() if linha.strip()]
