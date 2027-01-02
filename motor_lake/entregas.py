"""Entregas fora do repositório, com estrutura e manifesto rastreável.

O repositório é a fábrica (código, contrato e teste). Resultado de execução
— relatório, painel, Excel, modelo, evidência e dado publicado — mora numa
raiz separada, apontada por ``ENTREGAS_DIR`` no ``.env`` local. Gustavo só
cria a pasta raiz no notebook; projeto/cliente, data/versão e subpastas são
criados automaticamente aqui. Destino dentro do repositório reprova nomeado,
para saída gerada nunca poluir o código nem entrar no Git por acidente.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

SUBPASTAS_ENTREGA = ("relatorio", "painel", "excel", "modelo", "evidencias", "dados")
_CHAVES_SEGREDO = ("key", "token", "secret", "senha", "password", "credential", "auth")


class EntregaDentroDoRepositorio(ValueError):
    """Destino de entrega dentro do repo: reprovado nomeado, sem escrever."""


def slug_legivel(texto: str, padrao: str = "projeto") -> str:
    """Nome de pasta legível e seguro: sem acento, espaço ou separador."""
    normalizado = unicodedata.normalize("NFKD", str(texto or ""))
    ascii_texto = normalizado.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_texto).strip("-")
    return slug or padrao


def _raiz_repositorio(repo_dir: str | Path | None = None) -> Path:
    if repo_dir:
        return Path(repo_dir).expanduser().resolve()
    atual = Path.cwd().resolve()
    for candidato in (atual, *atual.parents):
        if (candidato / ".git").exists():
            return candidato
    # motor_lake/entregas.py -> raiz do repo é o pai do pacote.
    return Path(__file__).resolve().parent.parent


def validar_fora_do_repositorio(destino: str | Path,
                                 repo_dir: str | Path | None = None) -> Path:
    """Resolve o destino e reprova nomeado se ele estiver dentro do repo."""
    repo = _raiz_repositorio(repo_dir)
    caminho = Path(destino).expanduser()
    if not caminho.is_absolute():
        caminho = (repo.parent / caminho)
    caminho = caminho.resolve()
    if caminho == repo or repo in caminho.parents:
        raise EntregaDentroDoRepositorio(
            f"entrega dentro do repositorio reprovada: {caminho} esta em {repo}; "
            "aponte ENTREGAS_DIR para uma pasta irma/fora do repositorio")
    return caminho


def raiz_entregas(ambiente: dict | None = None,
                  repo_dir: str | Path | None = None) -> Path:
    """Raiz de entregas do .env; sem ENTREGAS_DIR, pasta irmã do repo."""
    env = ambiente if ambiente is not None else os.environ
    repo = _raiz_repositorio(repo_dir)
    configurada = (env.get("ENTREGAS_DIR") or "").strip()
    destino = configurada or str(repo.parent / "Dados-Plataforma-Entregas")
    return validar_fora_do_repositorio(destino, repo)


@dataclass
class Entrega:
    projeto: str
    versao: str
    data: str
    raiz: Path
    caminho: Path
    cliente: str | None = None

    @property
    def subpastas(self) -> dict[str, Path]:
        return {nome: self.caminho / nome for nome in SUBPASTAS_ENTREGA}


def criar_estrutura_entrega(projeto: str, versao: str = "v1", *,
                            cliente: str | None = None,
                            data: str | date | None = None,
                            ambiente: dict | None = None,
                            repo_dir: str | Path | None = None) -> Entrega:
    """Cria raiz/projeto/data_versao/subpastas; cliente entra se declarado.

    Estrutura: ``ENTREGAS_DIR/[cliente/]projeto/AAAA-MM-DD_versao/`` com
    ``relatorio/ painel/ excel/ modelo/ evidencias/ dados/``. Idempotente:
    rodar de novo não apaga arquivo existente.
    """
    repo = _raiz_repositorio(repo_dir)
    raiz = raiz_entregas(ambiente, repo)
    dia = data.isoformat() if isinstance(data, date) else (str(data) if data else date.today().isoformat())
    projeto_slug = slug_legivel(projeto)
    versao_slug = slug_legivel(versao, "v1")
    cliente_slug = slug_legivel(cliente, "") if cliente else None
    partes = [raiz]
    if cliente_slug:
        partes.append(cliente_slug)
    partes += [projeto_slug, f"{dia}_{versao_slug}"]
    caminho = validar_fora_do_repositorio(Path(*partes), repo)
    for subpasta in SUBPASTAS_ENTREGA:
        (caminho / subpasta).mkdir(parents=True, exist_ok=True)
    return Entrega(projeto=projeto_slug, versao=versao_slug, data=dia,
                   raiz=raiz, caminho=caminho, cliente=cliente_slug)


def _sem_segredo(valor):
    if isinstance(valor, dict):
        return {str(k): _sem_segredo(v) for k, v in valor.items()
                if not any(termo in str(k).lower() for termo in _CHAVES_SEGREDO)}
    if isinstance(valor, (list, tuple)):
        return [_sem_segredo(v) for v in valor]
    return valor


def _hash_arquivo(caminho: Path) -> str:
    digest = hashlib.sha256()
    with caminho.open("rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


def registrar_manifesto(entrega: Entrega, *, origem: str = "",
                        modelo_ia: dict | None = None,
                        detalhes: dict | None = None) -> dict:
    """Grava manifesto.json/.md com arquivos, hash, tamanho e origem.

    Nunca grava chave/token/senha: chaves com nome de segredo são removidas
    de ``modelo_ia``/``detalhes`` antes de escrever.
    """
    arquivos = []
    for caminho in sorted(p for p in entrega.caminho.rglob("*") if p.is_file()):
        if caminho.name in {"manifesto.json", "MANIFESTO.md"}:
            continue
        arquivos.append({
            "caminho": caminho.relative_to(entrega.caminho).as_posix(),
            "bytes": caminho.stat().st_size,
            "sha256": _hash_arquivo(caminho),
        })
    manifesto = {
        "projeto": entrega.projeto,
        "cliente": entrega.cliente,
        "versao_legivel": entrega.versao,
        "data": entrega.data,
        "gerado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "origem": origem,
        "modelo_ia": _sem_segredo(modelo_ia or {}),
        "detalhes": _sem_segredo(detalhes or {}),
        "subpastas": list(SUBPASTAS_ENTREGA),
        "arquivos": arquivos,
    }
    (entrega.caminho / "manifesto.json").write_text(
        json.dumps(manifesto, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    linhas = [
        f"# Entrega {entrega.projeto} — {entrega.data} ({entrega.versao})",
        "",
        f"- Origem: {origem or 'não declarada'}",
        f"- Arquivos: {len(arquivos)}",
        "- Subpastas: " + ", ".join(SUBPASTAS_ENTREGA),
        "",
        "| Arquivo | Bytes | SHA-256 |",
        "|---|---:|---|",
    ]
    linhas += [f"| {a['caminho']} | {a['bytes']} | `{a['sha256']}` |" for a in arquivos]
    (entrega.caminho / "MANIFESTO.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return manifesto
