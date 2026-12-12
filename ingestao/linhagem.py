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

# formato do registro; leitor normaliza o antigo (sem o campo, origem
# em texto, 'linhas'/'quando') em memória, sem reescrever o JSONL —
# upgrade acrescenta linha nova e o histórico fica byte a byte
VERSAO_FORMATO_LINHAGEM = 1


def registro_de_leitura(metadados, tabela=None, regra=None, projeto=None) -> dict:
    """Monta o registro de linhagem a partir dos metadados do leitor."""
    return {
        "versao_formato": VERSAO_FORMATO_LINHAGEM,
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
    prefixo = ""
    if arquivo.exists() and arquivo.stat().st_size:
        with arquivo.open("rb") as fh:
            fh.seek(-1, 2)
            prefixo = "" if fh.read() == b"\n" else "\n"
    with arquivo.open("a", encoding="utf-8") as fh:
        for i, registro in enumerate(registros):
            fh.write((prefixo if i == 0 else "")
                     + json.dumps(registro, ensure_ascii=False,
                                  default=str) + "\n")
    return arquivo


def _normalizar_registro(registro) -> dict | None:
    """Registro antigo -> formato atual; linha que não é mapa é pulada."""
    if not isinstance(registro, dict):
        return None
    conhecidos = {"versao_formato", "lido_em", "quando", "projeto",
                  "tabela", "regra", "origem", "arquivo", "linhas",
                  "linhas_lidas", "colunas"}
    if not conhecidos & set(registro):
        return registro  # linha desconhecida: preserva como está
    origem = registro.get("origem")
    if isinstance(origem, str):
        origem = {"arquivo": origem}
    elif not isinstance(origem, dict):
        origem = {"arquivo": registro["arquivo"]} \
            if registro.get("arquivo") else {}
    return {**registro,
            "versao_formato": registro.get("versao_formato", 0),
            "lido_em": registro.get("lido_em") or registro.get("quando"),
            "projeto": registro.get("projeto"),
            "tabela": registro.get("tabela"),
            "regra": registro.get("regra"),
            "origem": origem,
            "linhas_lidas": registro.get("linhas_lidas",
                                         registro.get("linhas")),
            "colunas": registro.get("colunas")}


def ler_linhagem(pasta_controle) -> list[dict]:
    arquivo = Path(pasta_controle) / "linhagem.jsonl"
    if not arquivo.exists():
        return []
    registros = []
    for linha in arquivo.read_text(encoding="utf-8", errors="replace").splitlines():
        if linha.strip():
            try:
                normalizado = _normalizar_registro(json.loads(linha))
            except json.JSONDecodeError:
                continue  # append interrompido não derruba a leitura
            if normalizado is not None:
                registros.append(normalizado)
    return registros
