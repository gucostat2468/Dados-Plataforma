"""Retenção e limpeza declaradas (espelho em nuvem + Bronze acumulado).

Antes, ``retencao:`` no YAML era ignorado em silêncio: o espelho sempre
mantinha vigente+anterior e foto acumulada no Bronze (que pode conter
dado pessoal) ficava para sempre — ou a pessoa apagava na mão, sem
auditoria e correndo o risco de apagar o rollback.

Agora só apaga o que foi declarado, e nada além:

.. code-block:: yaml

    retencao:
      versoes_nuvem: 3            # versões do espelho mantidas (>= 2)
      bronze_acumulado_dias: 90   # fotos acumuladas mais velhas saem

Travas (nunca apagar rollback nem dado além do declarado):

- espelho: ``versoes_nuvem`` menor que 2 reprova na configuração —
  vigente + anterior (rollback) sempre ficam; versão de publicação
  simultânea mais nova nunca é apagada (ver ``motor_lake/nuvem.py``);
- Bronze: só foto acumulada reconhecida de fonte declarada em
  ``modo: acumular`` (``<fonte>_<carimbo>.<ext>`` ou arquivo que
  casa com o ``padrao`` declarado, na pasta da fonte),
  mais velha que o prazo declarado; a foto acumulada mais recente de
  cada fonte fica sempre (é o rollback local) e arquivo colocado à mão
  no Bronze nunca é tocado — dado pessoal fora do declarado não sai;
- toda limpeza é auditada em ``5_controle/limpeza.jsonl`` (quando,
  projeto, regra declarada, o que apagou com tamanho/idade e o que
  ficou como rollback), mesmo quando nada precisou ser apagado.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

_CARIMBO = re.compile(r"^\d{8}_\d{6}(_\d+)?$")


def retencao_declarada(projeto) -> dict:
    retencao = (projeto or {}).get("retencao")
    return retencao if isinstance(retencao, dict) else {}


def _fotos_acumuladas(pasta_bronze: Path, nome_fonte: str,
                      fonte: dict | None = None) -> list[Path]:
    """Fotos acumuladas reconhecidas da fonte, da mais velha à mais nova.

    Reconhecida = foto com carimbo da própria esteira
    (``<fonte>_<carimbo>.<ext>``) ou, em fonte nuvem de vários
    arquivos, arquivo que casa com o ``padrao`` declarado (ele mantém
    o nome original na pasta gerenciada da fonte). Arquivo à mão fora
    dessas duas formas nunca entra."""
    import fnmatch

    pasta = Path(pasta_bronze) / nome_fonte
    if not pasta.is_dir():
        return []
    padrao = str((fonte or {}).get("padrao") or "")
    fotos = []
    for caminho in pasta.rglob("*"):
        if not caminho.is_file():
            continue
        relativo = caminho.relative_to(pasta).as_posix()
        if any(parte.startswith("_")
               for parte in caminho.relative_to(pasta).parts[:-1]):
            continue
        resto = caminho.stem[len(nome_fonte) + 1:] \
            if caminho.stem.startswith(nome_fonte + "_") else ""
        if _CARIMBO.match(resto):
            fotos.append(caminho)
        elif padrao:
            alvo = relativo if "/" in padrao \
                else relativo.rsplit("/", 1)[-1]
            if fnmatch.fnmatchcase(alvo.casefold(), padrao.casefold()):
                fotos.append(caminho)
    def chave(p):
        resto = p.stem[len(nome_fonte) + 1:] \
            if p.stem.startswith(nome_fonte + "_") else ""
        if _CARIMBO.match(resto):
            try:
                quando = datetime.strptime(
                    resto[:15], "%Y%m%d_%H%M%S").replace(
                    tzinfo=timezone.utc).timestamp()
                return (quando, p.name)
            except ValueError:
                pass
        return (p.stat().st_mtime, p.name)

    return sorted(fotos, key=chave)


def aplicar_retencao(nome, projeto, pasta_bronze, pasta_controle,
                     resultado_nuvem=None, agora=None) -> dict | None:
    """Aplica a retenção declarada e audita; None se nada foi declarado."""
    retencao = retencao_declarada(projeto)
    if not retencao:
        return None
    agora = time.time() if agora is None else agora
    registro = {
        "versao_formato": 1,
        "quando": datetime.fromtimestamp(agora, timezone.utc).isoformat(),
        "projeto": nome,
        "regra_declarada": dict(retencao),
        "bronze_apagados": [],
        "bronze_mantidos_rollback": [],
        "bytes_liberados": 0,
    }
    dias = retencao.get("bronze_acumulado_dias")
    if dias:
        fontes = (projeto or {}).get("fontes") or {}
        for nome_fonte, fonte in fontes.items():
            if not isinstance(fonte, dict) \
                    or fonte.get("modo") != "acumular":
                continue  # só o declarado: fonte em foto não acumula
            if fonte.get("retencao_legal"):
                # retenção legal declarada nunca é apagada pela
                # limpeza local: foto fica inteira, nomeada na
                # auditoria (a trava do bucket não apaga o disco,
                # mas a limpeza da esteira também não)
                registro.setdefault(
                    "bronze_retidos_legalmente", []).append(nome_fonte)
                continue
            fotos = _fotos_acumuladas(Path(pasta_bronze), nome_fonte,
                                      fonte)
            if not fotos:
                continue
            # a mais recente é o rollback local: fica mesmo vencida
            registro["bronze_mantidos_rollback"].append(
                fotos[-1].relative_to(pasta_bronze).as_posix())
            for caminho in fotos[:-1]:
                resto = caminho.stem[len(nome_fonte) + 1:] \
                    if caminho.stem.startswith(nome_fonte + "_") else ""
                nascimento = caminho.stat().st_mtime
                if _CARIMBO.match(resto):
                    try:
                        nascimento = datetime.strptime(
                            resto[:15], "%Y%m%d_%H%M%S").replace(
                            tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        pass
                idade_dias = (agora - nascimento) / 86400
                if idade_dias <= dias:
                    continue
                tamanho = caminho.stat().st_size
                relativo = caminho.relative_to(pasta_bronze).as_posix()
                caminho.unlink()
                registro["bronze_apagados"].append({
                    "arquivo": relativo, "bytes": tamanho,
                    "idade_dias": round(idade_dias, 1)})
                registro["bytes_liberados"] += tamanho
    if retencao.get("versoes_nuvem") or retencao.get("vacuum"):
        if resultado_nuvem and resultado_nuvem.get("limpeza"):
            # auditoria sem nome de arquivo: chave pode carregar
            # dado pessoal; retido legalmente entra como contagem
            limpeza = dict(resultado_nuvem["limpeza"])
            retidos = limpeza.pop("retidos_legalmente", None)
            if retidos:
                limpeza["arquivos_retidos_legalmente"] = len(retidos)
            registro["nuvem"] = limpeza
            if retencao.get("vacuum"):
                registro["vacuum"] = {
                    "regra_declarada": dict(retencao["vacuum"]),
                    "limpeza": limpeza}
        else:
            registro["aviso"] = (
                "versoes_nuvem/vacuum declarado, mas o espelho em "
                "nuvem não publicou nesta rodada (DATALAKE_NUVEM "
                "desligado ou falha nomeada no resultado); nada foi "
                "apagado na nuvem")
    _auditar(Path(pasta_controle), registro)
    return registro


def _auditar(pasta_controle: Path, registro: dict) -> Path:
    """Anexa ao limpeza.jsonl sem colar em linha truncada de queda."""
    pasta_controle.mkdir(parents=True, exist_ok=True)
    arquivo = pasta_controle / "limpeza.jsonl"
    prefixo = ""
    if arquivo.exists() and arquivo.stat().st_size:
        with arquivo.open("rb") as fh:
            fh.seek(-1, 2)
            prefixo = "" if fh.read() == b"\n" else "\n"
    with arquivo.open("a", encoding="utf-8") as fh:
        fh.write(prefixo + json.dumps(registro, ensure_ascii=False)
                 + "\n")
    return arquivo
