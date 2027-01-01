"""Contrato único de IA: provedores gratuitos, teto, cache e fallback local.

Número continua vindo de regra/SQL/ML clássico. IA explica, classifica,
resume e sugere; nunca decide número sozinha. Chave só no .env local/cofre.
Nenhum registro/cache guarda chave ou prompt.
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

USER_AGENT = "Dados-Plataforma/1.0"
STATUS_FALLBACK = {401, 402, 403, 404, 410, 429, 500, 502, 503, 504}

# Ordem pensada para não bater no teto: contexto no Gemini, código no Groq,
# reserva barata na Cloudflare, OpenRouter só :free e Ollama local por último.
PERFIS = {
    "extracao_volume": {"ordem": ["gemini", "cloudflare", "groq", "openrouter", "ollama"], "saida": "json_curto", "temperatura": 0.0},
    "rag_documento": {"ordem": ["gemini", "groq", "cloudflare", "openrouter", "ollama"], "saida": "resposta_com_citacao", "temperatura": 0.0},
    "codigo_agente": {"ordem": ["groq", "gemini", "cloudflare", "openrouter", "ollama"], "saida": "plano_com_aprovacao", "temperatura": 0.1},
    "contexto_gigante": {"ordem": ["gemini", "groq", "cloudflare", "openrouter", "ollama"], "saida": "resumo_curto", "temperatura": 0.0},
    "decisao_dificil": {"ordem": ["groq", "gemini", "cloudflare", "openrouter", "ollama"], "saida": "revisao_curta", "temperatura": 0.0},
    "fallback_local": {"ordem": ["ollama"], "saida": "resposta_curta", "temperatura": 0.0},
}

PROVEDORES = {
    "gemini": {"chave_env": "GEMINI_API_KEY", "modelo_env": "GEMINI_MODELO_CONTEXTO", "modelo_padrao": "gemini-3.5-flash-lite", "gratis": True},
    "groq": {"chave_env": "GROQ_API_KEY", "modelo_env": "GROQ_MODELO_CODIGO", "modelo_padrao": "openai/gpt-oss-120b", "gratis": True},
    "cloudflare": {"chave_env": "CLOUDFLARE_API_TOKEN", "modelo_env": "CLOUDFLARE_MODELO", "modelo_padrao": "@cf/ibm-granite/granite-4.0-h-micro", "gratis": True},
    "openrouter": {"chave_env": "OPENROUTER_API_KEY", "modelo_env": "OPENROUTER_MODELO_GRATIS", "modelo_padrao": "google/gemma-4-31b-it:free", "gratis": True},
    "ollama": {"chave_env": None, "modelo_env": "OLLAMA_MODELO_PADRAO", "modelo_padrao": "qwen3:1.7b", "gratis": True},
    # Reservados: só entram se um perfil futuro pedir e houver saldo/documento.
    "deepseek": {"chave_env": "DEEPSEEK_API_KEY", "modelo_env": "DEEPSEEK_MODELO_CODIGO", "modelo_padrao": "deepseek-flash", "gratis": False},
    "qwen": {"chave_env": "QWEN_API_KEY", "modelo_env": "QWEN_MODELO_BARATO", "modelo_padrao": "qwen3.7-flash", "gratis": False},
}
CHAVES = {nome: cfg["chave_env"] for nome, cfg in PROVEDORES.items()}


@dataclass
class OrcamentoIA:
    teto_mensal_usd: float = 10.0
    teto_diario_usd: float = 1.0
    teto_execucao_usd: float = 0.25
    gasto_mes_usd: float = 0.0
    gasto_dia_usd: float = 0.0

    @classmethod
    def do_ambiente(cls, ambiente: dict | None = None) -> "OrcamentoIA":
        env = ambiente if ambiente is not None else os.environ
        def numero(nome, padrao):
            try:
                return float(env.get(nome, padrao))
            except (TypeError, ValueError):
                return float(padrao)
        return cls(
            teto_mensal_usd=numero("IA_TETO_MENSAL_USD", 10),
            teto_diario_usd=numero("IA_TETO_DIARIO_USD", 1),
            teto_execucao_usd=numero("IA_TETO_EXECUCAO_USD", 0.25),
        )

    def autorizar(self, custo_estimado_usd: float) -> dict:
        if custo_estimado_usd > self.teto_execucao_usd:
            return {"autorizado": False, "motivo": "teto por execucao"}
        if self.gasto_dia_usd + custo_estimado_usd > self.teto_diario_usd:
            return {"autorizado": False, "motivo": "teto diario"}
        if self.gasto_mes_usd + custo_estimado_usd > self.teto_mensal_usd:
            return {"autorizado": False, "motivo": "teto mensal"}
        return {"autorizado": True, "motivo": "dentro do teto"}

    def registrar_gasto(self, custo_usd: float) -> None:
        self.gasto_dia_usd += max(0.0, custo_usd)
        self.gasto_mes_usd += max(0.0, custo_usd)


class ErroProvedorIA(Exception):
    def __init__(self, provedor: str, status: int | None, mensagem: str = ""):
        super().__init__(mensagem or f"{provedor}: HTTP {status}")
        self.provedor = provedor
        self.status = status


@dataclass
class ResultadoIA:
    texto: str
    provedor: str
    modelo: str
    tokens_entrada: int = 0
    tokens_saida: int = 0
    custo_usd: float = 0.0
    cache: bool = False
    tentativas: list = field(default_factory=list)


def carregar_env(caminho: str | Path = ".env", ambiente: dict | None = None) -> dict:
    """Lê .env para dict sem imprimir valores; ambiente explícito tem prioridade."""
    env: dict = {}
    arquivo = Path(caminho)
    if arquivo.exists():
        for linha in arquivo.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            chave, valor = linha.split("=", 1)
            env[chave.strip()] = valor.strip().strip('"').strip("'")
    if ambiente:
        env.update(ambiente)
    return env


def _modelo(provedor: str, env: dict) -> str:
    cfg = PROVEDORES[provedor]
    return (env.get(cfg["modelo_env"]) or cfg["modelo_padrao"]).strip()


def _configurado(provedor: str, env: dict) -> bool:
    if provedor == "ollama":
        return env.get("IA_FALLBACK_LOCAL", "true").lower() == "true"
    if provedor == "cloudflare":
        return bool(env.get("CLOUDFLARE_ACCOUNT_ID") and env.get("CLOUDFLARE_API_TOKEN"))
    chave = PROVEDORES[provedor]["chave_env"]
    return bool(chave and env.get(chave))


def escolher_perfil(necessidade: str, ambiente: dict | None = None) -> dict:
    env = ambiente if ambiente is not None else os.environ
    nome = necessidade if necessidade in PERFIS else "extracao_volume"
    perfil = dict(PERFIS[nome])
    perfil["necessidade"] = nome
    escolhido = next((p for p in perfil["ordem"] if _configurado(p, env)), "ollama")
    perfil.update({
        "provedor": escolhido,
        "modelo": _modelo(escolhido, env),
        "modelo_env": PROVEDORES[escolhido]["modelo_env"],
        "chave_configurada": _configurado(escolhido, env),
    })
    if escolhido == "ollama" and perfil["ordem"][0] != "ollama":
        perfil["fallback_de"] = perfil["ordem"][0]
    return perfil


def _transporte_urllib(url: str, headers: dict, payload: dict, provedor: str) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resposta:
            return json.loads(resposta.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise ErroProvedorIA(provedor, exc.code) from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ErroProvedorIA(provedor, 503, str(exc)) from None


def _requisicao(provedor: str, env: dict, prompt: str, temperatura: float, max_tokens: int):
    modelo = _modelo(provedor, env)
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    mensagens = [{"role": "user", "content": prompt}]
    if provedor == "gemini":
        headers["x-goog-api-key"] = env["GEMINI_API_KEY"]
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": temperatura},
        }
        return url, headers, payload, modelo
    if provedor == "groq":
        headers["Authorization"] = "Bearer " + env["GROQ_API_KEY"]
        url = "https://api.groq.com/openai/v1/chat/completions"
    elif provedor == "cloudflare":
        headers["Authorization"] = "Bearer " + env["CLOUDFLARE_API_TOKEN"]
        conta = env["CLOUDFLARE_ACCOUNT_ID"]
        url = f"https://api.cloudflare.com/client/v4/accounts/{conta}/ai/v1/chat/completions"
    elif provedor == "openrouter":
        if not modelo.endswith(":free"):
            raise ErroProvedorIA(provedor, 402, "OpenRouter somente modelo :free")
        headers["Authorization"] = "Bearer " + env["OPENROUTER_API_KEY"]
        headers["HTTP-Referer"] = "http://localhost"
        headers["X-Title"] = "Dados-Plataforma"
        url = "https://openrouter.ai/api/v1/chat/completions"
    elif provedor == "ollama":
        base = (env.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
        url = f"{base}/v1/chat/completions"
    else:  # pragma: no cover - perfis atuais não chamam reservados
        raise ErroProvedorIA(provedor, 404, "provedor não roteado")
    payload = {"model": modelo, "messages": mensagens, "max_tokens": max_tokens, "temperature": temperatura}
    return url, headers, payload, modelo


def _extrair(provedor: str, dados: dict, modelo: str) -> ResultadoIA:
    if provedor == "gemini":
        texto = dados["candidates"][0]["content"]["parts"][0].get("text", "")
        uso = dados.get("usageMetadata", {})
        return ResultadoIA(texto.strip(), provedor, modelo, uso.get("promptTokenCount", 0), uso.get("candidatesTokenCount", 0), 0.0)
    escolha = (dados.get("choices") or [{}])[0]
    texto = (escolha.get("message") or {}).get("content") or ""
    uso = dados.get("usage", {}) or {}
    return ResultadoIA(
        texto.strip(), provedor, dados.get("model") or modelo,
        uso.get("prompt_tokens", 0), uso.get("completion_tokens", 0),
        float(uso.get("cost") or 0.0),
    )


class RoteadorIA:
    """Roteia entre provedores gratuitos; transporte injetável para testes."""

    def __init__(self, ambiente: dict | None = None, orcamento: OrcamentoIA | None = None,
                 transporte: Callable | None = None, cache: dict | None = None):
        self.env = dict(ambiente) if ambiente is not None else carregar_env()
        self.orcamento = orcamento or OrcamentoIA.do_ambiente(self.env)
        self.transporte = transporte or _transporte_urllib
        self.cache = cache if cache is not None else {}
        self.registro: list[dict] = []

    def executar(self, necessidade: str, prompt: str, *, max_tokens: int = 300,
                 custo_estimado_usd: float = 0.0) -> ResultadoIA:
        autorizacao = self.orcamento.autorizar(custo_estimado_usd)
        if not autorizacao["autorizado"]:
            raise ErroProvedorIA("orcamento", 402, autorizacao["motivo"])
        nome = necessidade if necessidade in PERFIS else "extracao_volume"
        perfil = PERFIS[nome]
        usar_cache = self.env.get("IA_CACHE_PROMPT", "true").lower() == "true"
        chave_cache = hashlib.sha256(f"{nome}\0{max_tokens}\0{prompt}".encode()).hexdigest()
        if usar_cache and chave_cache in self.cache:
            guardado = self.cache[chave_cache]
            resultado = ResultadoIA(**{**guardado.__dict__, "cache": True, "tentativas": []})
            self.registro.append(self._linha(resultado, "cache"))
            return resultado

        tentativas = []
        ultimo_erro = None
        for provedor in perfil["ordem"]:
            if not _configurado(provedor, self.env):
                tentativas.append({"provedor": provedor, "status": "sem_chave"})
                continue
            try:
                url, headers, payload, modelo = _requisicao(
                    provedor, self.env, prompt, perfil["temperatura"], max_tokens)
                dados = self.transporte(url, headers, payload, provedor)
                resultado = _extrair(provedor, dados, modelo)
                if not resultado.texto:
                    raise ErroProvedorIA(provedor, 503, "resposta vazia")
                resultado.tentativas = tentativas
                self.orcamento.registrar_gasto(resultado.custo_usd)
                self.registro.append(self._linha(resultado, "ok"))
                if usar_cache:
                    self.cache[chave_cache] = resultado
                return resultado
            except ErroProvedorIA as exc:
                ultimo_erro = exc
                tentativas.append({"provedor": provedor, "status": exc.status, "erro": str(exc)[:120]})
                self.registro.append({"provedor": provedor, "modelo": _modelo(provedor, self.env),
                                       "status": exc.status, "erro": str(exc)[:120]})
                if exc.status not in STATUS_FALLBACK:
                    break
            except Exception as exc:  # transporte falso/inesperado também cai para o próximo
                ultimo_erro = ErroProvedorIA(provedor, 503, type(exc).__name__)
                tentativas.append({"provedor": provedor, "status": 503, "erro": type(exc).__name__})
        raise ultimo_erro or ErroProvedorIA("roteador", 503, "nenhum provedor configurado")

    @staticmethod
    def _linha(resultado: ResultadoIA, status: str) -> dict:
        return {
            "provedor": resultado.provedor, "modelo": resultado.modelo, "status": status,
            "tokens_entrada": resultado.tokens_entrada, "tokens_saida": resultado.tokens_saida,
            "custo_usd": resultado.custo_usd, "cache": resultado.cache,
        }


def pasta_entrega(projeto: str, versao: str, ambiente: dict | None = None) -> str:
    env = ambiente if ambiente is not None else os.environ
    base = env.get("ENTREGAS_DIR") or "Entregas-Dados-Plataforma"
    return f"{base}/{projeto}/{versao}"
