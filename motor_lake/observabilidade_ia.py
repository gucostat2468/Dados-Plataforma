"""Observabilidade de IA/ML: log estruturado, drift e saúde, sem segredo.

Regras permanentes:
- log nunca carrega chave, token, senha nem prompt; campo sensível é
  redigido por nome antes de escrever;
- número de decisão vem de regra/SQL/ML validado contra baseline, nunca
  de LLM sozinho;
- toda execução registra biblioteca, versão, dataset (hash), métrica,
  tempo e limite, para reproduzir e comparar;
- alerta é nomeado (o que, onde, limiar), nunca genérico.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

_CAMPOS_SENSIVEIS = ("key", "token", "secret", "senha", "password",
                     "credential", "auth", "prompt", "cookie")
REDACTADO = "[redigido]"


def redigir(valor):
    """Redige recursivamente qualquer campo com nome sensível."""
    if isinstance(valor, dict):
        return {k: (REDACTADO if any(s in str(k).lower()
                                      for s in _CAMPOS_SENSIVEIS)
                    else redigir(v)) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [redigir(v) for v in valor]
    return valor


def hash_dataset(dados: bytes) -> str:
    return hashlib.sha256(dados).hexdigest()


@dataclass
class RegistroExecucao:
    biblioteca: str
    frente: str
    estado: str  # provado | ausente | erro
    versao: str | None = None
    prova: str = ""
    resultado: dict = field(default_factory=dict)
    metrica_leiga: str = ""
    tempo_s: float | None = None
    memoria_mb: float | None = None
    dataset: dict = field(default_factory=dict)  # fonte, licenca, url, sha256, bytes
    limite: str = ""
    onde_nao_usar: str = ""
    erro: str | None = None
    registrado_em: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def para_dict(self) -> dict:
        return redigir(asdict(self))


class Cronometro:
    def __enter__(self):
        self.inicio = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.tempo_s = round(time.perf_counter() - self.inicio, 3)
        return False


def memoria_pico_mb() -> float | None:
    try:
        import resource
        # ru_maxrss em KiB no Linux.
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except Exception:
        return None


def escrever_log_estruturado(registros, destino: str | Path) -> Path:
    """Uma linha JSON por execução (JSONL), já redigido."""
    caminho = Path(destino)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    linhas = [json.dumps(r.para_dict() if isinstance(r, RegistroExecucao)
                          else redigir(r), ensure_ascii=False)
              for r in registros]
    caminho.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return caminho


def psi(referencia: list[float], atual: list[float], faixas: int = 5) -> float:
    """Population Stability Index: quanto a distribuição andou.

    Leitura leiga: abaixo de 0,1 estável; 0,1 a 0,25 atenção; acima de
    0,25 mudou de verdade e o modelo precisa de revisão.
    """
    if len(referencia) < faixas or len(atual) < faixas:
        raise ValueError("drift exige amostras suficientes nas duas janelas")
    ordenada = sorted(referencia)
    cortes = [ordenada[min(len(ordenada) - 1, int(len(ordenada) * i / faixas))]
              for i in range(1, faixas)]

    def proporcoes(valores):
        contagens = [0] * faixas
        for v in valores:
            faixa = sum(1 for c in cortes if v > c)
            contagens[faixa] += 1
        return [max(c / len(valores), 1e-4) for c in contagens]

    esperado, observado = proporcoes(referencia), proporcoes(atual)
    return round(sum((o - e) * math.log(o / e)
                     for e, o in zip(esperado, observado)), 4)


def alertas_de_saude(registros, *, psi_valor: float | None = None,
                     tempo_limite_s: float = 600.0) -> list[dict]:
    """Alertas nomeados a partir dos registros; lista vazia = saudável."""
    alertas = []
    for r in registros:
        d = r.para_dict() if isinstance(r, RegistroExecucao) else r
        if d.get("estado") == "erro":
            alertas.append({"alerta": "biblioteca_com_erro",
                            "biblioteca": d.get("biblioteca"),
                            "detalhe": d.get("erro")})
        if (d.get("tempo_s") or 0) > tempo_limite_s:
            alertas.append({"alerta": "execucao_lenta",
                            "biblioteca": d.get("biblioteca"),
                            "tempo_s": d.get("tempo_s"),
                            "limite_s": tempo_limite_s})
    if psi_valor is not None and psi_valor > 0.25:
        alertas.append({"alerta": "drift_alto", "psi": psi_valor,
                        "limiar": 0.25,
                        "acao": "revisar modelo antes de decidir com ele"})
    elif psi_valor is not None and psi_valor > 0.1:
        alertas.append({"alerta": "drift_atencao", "psi": psi_valor,
                        "limiar": 0.1})
    return alertas


def relatorio_saude(registros, *, psi_valor: float | None = None) -> dict:
    dicts = [r.para_dict() if isinstance(r, RegistroExecucao) else r
             for r in registros]
    por_estado: dict[str, int] = {}
    for d in dicts:
        por_estado[d.get("estado", "?")] = por_estado.get(d.get("estado", "?"), 0) + 1
    return {
        "total_bibliotecas": len(dicts),
        "por_estado": por_estado,
        "alertas": alertas_de_saude(dicts, psi_valor=psi_valor),
        "psi_drift": psi_valor,
        "regra": "numero de decisao vem de regra/SQL/ML com baseline; "
                 "LLM nunca decide numero sozinho",
    }
