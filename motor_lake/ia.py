"""Contrato unico de IA: API com teto, roteamento por necessidade e fallback local.

Numero continua vindo de regra/SQL/ML classico. IA explica, classifica,
resume e sugere; nunca decide numero sozinha. Chave so no .env local/cofre.
"""
from __future__ import annotations
import os
from dataclasses import dataclass

PERFIS = {
 "extracao_volume": {"provedor":"qwen","modelo_env":"QWEN_MODELO_BARATO","saida":"json_curto","temperatura":0.0},
 "rag_documento": {"provedor":"qwen","modelo_env":"QWEN_MODELO_BARATO","saida":"resposta_com_citacao","temperatura":0.0},
 "codigo_agente": {"provedor":"deepseek","modelo_env":"DEEPSEEK_MODELO_CODIGO","saida":"plano_com_aprovacao","temperatura":0.1},
 "contexto_gigante": {"provedor":"gemini","modelo_env":"GEMINI_MODELO_CONTEXTO","saida":"resumo_curto","temperatura":0.0},
 "decisao_dificil": {"provedor":"forte","modelo_env":"OPENAI_MODELO_FORTE","saida":"revisao_curta","temperatura":0.0},
 "fallback_local": {"provedor":"ollama","modelo_env":"OLLAMA_MODELO_PADRAO","saida":"resposta_curta","temperatura":0.0},
}
CHAVES = {"qwen":"QWEN_API_KEY","deepseek":"DEEPSEEK_API_KEY","gemini":"GEMINI_API_KEY","forte":"OPENAI_API_KEY","ollama":None}

@dataclass
class OrcamentoIA:
    teto_mensal_usd: float = 10.0
    teto_diario_usd: float = 1.0
    teto_execucao_usd: float = 0.25
    gasto_mes_usd: float = 0.0
    gasto_dia_usd: float = 0.0
    def autorizar(self, custo_estimado_usd: float) -> dict:
        if custo_estimado_usd > self.teto_execucao_usd:
            return {"autorizado": False, "motivo": "teto por execucao"}
        if self.gasto_dia_usd + custo_estimado_usd > self.teto_diario_usd:
            return {"autorizado": False, "motivo": "teto diario"}
        if self.gasto_mes_usd + custo_estimado_usd > self.teto_mensal_usd:
            return {"autorizado": False, "motivo": "teto mensal"}
        return {"autorizado": True, "motivo": "dentro do teto"}

def escolher_perfil(necessidade: str, ambiente: dict | None = None) -> dict:
    env = ambiente if ambiente is not None else os.environ
    perfil = dict(PERFIS.get(necessidade, PERFIS["extracao_volume"]))
    perfil["necessidade"] = necessidade if necessidade in PERFIS else "extracao_volume"
    chave = CHAVES.get(perfil["provedor"])
    perfil["chave_configurada"] = True if chave is None else bool(env.get(chave))
    perfil["modelo"] = env.get(perfil["modelo_env"], "")
    if not perfil["chave_configurada"] and env.get("IA_FALLBACK_LOCAL", "true").lower() == "true":
        local = dict(PERFIS["fallback_local"])
        local.update({"necessidade": perfil["necessidade"], "chave_configurada": True,
                      "modelo": env.get(local["modelo_env"], "qwen3:1.7b"),
                      "fallback_de": perfil["provedor"]})
        return local
    return perfil

def pasta_entrega(projeto: str, versao: str, ambiente: dict | None = None) -> str:
    env = ambiente if ambiente is not None else os.environ
    base = env.get("ENTREGAS_DIR") or "Entregas-Dados-Plataforma"
    return f"{base}/{projeto}/{versao}"
