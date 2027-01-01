import pytest

from motor_lake.catalogo_ia_bigdata import (
    CATALOGO_IA_BIGDATA,
    escolher_ia_bigdata,
    estado_ia_bigdata,
)
from motor_lake.ia import ErroProvedorIA, OrcamentoIA, RoteadorIA


def test_catalogo_completo_por_camada_sem_importar_pesado():
    esperadas = {
        "scikit_learn", "xgboost", "lightgbm", "catboost", "jax", "llamaindex",
        "opencv", "optuna", "autogluon", "flaml", "mlflow", "keras",
        "tensorflow", "langchain", "langgraph", "pytorch", "huggingface", "pyspark",
    }
    assert esperadas <= set(CATALOGO_IA_BIGDATA)
    estado = estado_ia_bigdata()
    assert all("instalado" in item and "camada" in item for item in estado.values())
    assert escolher_ia_bigdata("churn tabular") == "lightgbm"
    assert escolher_ia_bigdata("registro de modelo") == "mlflow"


def _resposta_openai(texto="ok"):
    return {"choices": [{"message": {"content": texto}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cost": 0}}


def test_roteador_fallback_429_e_headers_sem_segredo_no_registro():
    chamadas = []

    def transporte(url, headers, payload, provedor):
        chamadas.append((provedor, headers, payload))
        if provedor == "groq":
            raise ErroProvedorIA(provedor, 429)
        return {"candidates": [{"content": {"parts": [{"text": "resposta curta"}]}}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2}}

    roteador = RoteadorIA(
        {"GROQ_API_KEY": "segredo-groq", "GEMINI_API_KEY": "segredo-gemini"},
        transporte=transporte,
    )
    resultado = roteador.executar("codigo_agente", "explique")
    assert resultado.provedor == "gemini" and resultado.texto == "resposta curta"
    assert chamadas[0][1]["User-Agent"] == "Dados-Plataforma/1.0"
    assert "segredo" not in str(roteador.registro)
    assert resultado.tentativas[0]["status"] == 429


def test_cloudflare_usa_modelo_do_env_e_openrouter_so_free():
    vistos = []

    def transporte(url, headers, payload, provedor):
        vistos.append((provedor, payload["model"]))
        return _resposta_openai("reserva")

    roteador = RoteadorIA(
        {
            "CLOUDFLARE_ACCOUNT_ID": "conta", "CLOUDFLARE_API_TOKEN": "token",
            "CLOUDFLARE_MODELO": "@cf/ibm-granite/granite-4.0-h-micro",
            "OPENROUTER_API_KEY": "token", "OPENROUTER_MODELO_GRATIS": "modelo-pago",
        },
        transporte=transporte,
    )
    resultado = roteador.executar("extracao_volume", "resuma")
    assert resultado.provedor == "cloudflare"
    assert vistos == [("cloudflare", "@cf/ibm-granite/granite-4.0-h-micro")]

    roteador_pago = RoteadorIA(
        {"OPENROUTER_API_KEY": "token", "OPENROUTER_MODELO_GRATIS": "modelo-pago",
         "IA_FALLBACK_LOCAL": "false"},
        transporte=transporte,
    )
    with pytest.raises(ErroProvedorIA):
        roteador_pago.executar("extracao_volume", "resuma")


def test_cache_e_teto():
    chamadas = 0

    def transporte(url, headers, payload, provedor):
        nonlocal chamadas
        chamadas += 1
        return _resposta_openai("cacheado")

    roteador = RoteadorIA({"GROQ_API_KEY": "x"}, transporte=transporte)
    assert not roteador.executar("codigo_agente", "oi").cache
    assert roteador.executar("codigo_agente", "oi").cache
    assert chamadas == 1

    caro = RoteadorIA({"GROQ_API_KEY": "x"}, OrcamentoIA(teto_execucao_usd=0.01), transporte)
    with pytest.raises(ErroProvedorIA, match="teto"):
        caro.executar("codigo_agente", "oi", custo_estimado_usd=0.02)


@pytest.mark.parametrize("status", [402, 403, 410, 503])
def test_fallback_status_conhecidos(status):
    def transporte(url, headers, payload, provedor):
        if provedor == "groq":
            raise ErroProvedorIA(provedor, status)
        return _resposta_openai("local")

    roteador = RoteadorIA({"GROQ_API_KEY": "x"}, transporte=transporte)
    assert roteador.executar("codigo_agente", "oi").provedor == "ollama"
