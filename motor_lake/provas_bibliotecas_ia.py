"""Matriz de prova de todas as bibliotecas IA/ML/Big Data citadas.

Núcleo leve: importar este módulo não importa pacote pesado nenhum.
Cada biblioteca vive num extra isolado por família, é importada de forma
preguiçosa só dentro da sua prova e, quando ausente, o estado é
declarado ("ausente") — nunca fingido como instalado.

Comparação justa: nas frentes tabulares/deep o protocolo é o mesmo do
UCI Wine Quality público (alvo qualidade>=7, ordenação determinística,
teste a cada 4), sempre contra baseline da classe mais comum, com
resultado real ao lado do preditivo e métrica traduzida.

CI rápido roda sem rede e sem extra pesado (matriz + observabilidade).
Treino real repetido roda no job manual/agendado com teto de minutos
(ver docs/ci_treino_ia.md), artefatos pequenos e sem segredo.
"""
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util

from motor_lake.observabilidade_ia import (Cronometro, RegistroExecucao,
                                           memoria_pico_mb)

# chave -> (rótulo, família/extra, pacote importável, distribuição pip,
#           frente, prova mínima, onde não usar)
MATRIZ_BIBLIOTECAS_IA = {
    "scikit_learn": ("scikit-learn", "ml", "sklearn", "scikit-learn",
                     "tabular clássico", "HistGradientBoosting no vinho UCI",
                     "deep learning ou volume distribuído"),
    "xgboost": ("XGBoost", "ml-tabular", "xgboost", "xgboost",
                "tabular boosting", "XGBClassifier no vinho UCI",
                "sem baseline e split temporal quando houver tempo"),
    "lightgbm": ("LightGBM", "ml-tabular", "lightgbm", "lightgbm",
                 "tabular boosting", "LGBMClassifier no vinho UCI",
                 "sem baseline e split temporal quando houver tempo"),
    "catboost": ("CatBoost", "ml-tabular", "catboost", "catboost",
                 "tabular categórico", "CatBoostClassifier no vinho UCI",
                 "sem baseline; pesado para dado pequeno simples"),
    "optuna": ("Optuna", "ml-tabular", "optuna", "optuna",
               "busca de hiperparâmetros", "estudo curto com teto de trials",
               "sem trava de tempo/validação vira overfitting"),
    "autogluon": ("AutoGluon", "automl", "autogluon", "autogluon",
                  "AutoML", "TabularPredictor leve com time_limit",
                  "caixa-preta de produção; pesado p/ notebook 4 GB"),
    "flaml": ("FLAML", "automl", "flaml", "flaml",
              "AutoML", "AutoML com time_budget curto",
              "caixa-preta de produção sem leitura do modelo escolhido"),
    "mlflow": ("MLflow", "mlops", "mlflow", "mlflow",
               "tracking/observabilidade", "log local + leitura de volta",
               "substituir governança/aprovação humana"),
    "langchain": ("LangChain", "ia", "langchain", "langchain",
                  "RAG", "retriever citado sem LLM decidindo número",
                  "fluxo simples que regra resolve"),
    "langgraph": ("LangGraph", "ia", "langgraph", "langgraph",
                  "agente com aprovação", "grafo propor->aprovar->executar",
                  "ação sensível sem aprovação humana"),
    "llamaindex": ("LlamaIndex", "ia", "llama_index", "llama-index",
                   "RAG/documentos", "índice vetorial com citação",
                   "junto do LangChain no mesmo fluxo sem motivo"),
    "huggingface": ("Hugging Face", "ia", "transformers", "transformers",
                    "embeddings/modelos", "embedding pequeno público",
                    "sem conferir licença e avaliação do modelo"),
    "pytorch": ("PyTorch", "deep-learning", "torch", "torch",
                "deep learning", "MLP CPU pequeno no vinho UCI",
                "tabular que árvore resolve; treino pesado sem GPU"),
    "tensorflow": ("TensorFlow", "deep-learning", "tensorflow", "tensorflow",
                   "deep learning", "MLP Keras no vinho UCI",
                   "junto de PyTorch sem demanda do destino"),
    "keras": ("Keras", "deep-learning", "keras", "keras",
              "deep learning", "API de alto nível, MLP pequeno",
              "sem ganho contra baseline"),
    "jax": ("JAX", "deep-learning", "jax", "jax",
            "numérico acelerado", "regressão com grad/jit em CPU",
            "uso comum sem GPU/TPU e sem necessidade de pesquisa"),
    "opencv": ("OpenCV", "visao", "cv2", "opencv-python-headless",
               "visão", "cinza + bordas Canny + contornos",
               "sem demanda de imagem/documento"),
    "pyspark": ("PySpark", "bigdata", "pyspark", "pyspark",
                "big data", "agregação local (exige JDK 17)",
                "volume que PostgreSQL resolve; sem Java não roda"),
}

EXTRAS_POR_FAMILIA = {
    "ml": "requirements-ml.txt",
    "ml-tabular": "requirements-ml-tabular.txt",
    "automl": "requirements-automl.txt",
    "mlops": "requirements-mlops.txt",
    "ia": "requirements-ia.txt",
    "deep-learning": "requirements-deep-learning.txt",
    "visao": "requirements-visao.txt",
    "bigdata": "requirements-bigdata.txt",
}


def versao_instalada(distribuicao: str) -> str | None:
    try:
        return importlib.metadata.version(distribuicao)
    except importlib.metadata.PackageNotFoundError:
        return None


def estado_matriz() -> list[dict]:
    """Estado de todas sem importar pacote pesado (find_spec + metadata)."""
    linhas = []
    for chave, (rotulo, familia, pacote, dist, frente, prova, nao) in \
            MATRIZ_BIBLIOTECAS_IA.items():
        instalado = importlib.util.find_spec(pacote) is not None
        linhas.append({
            "chave": chave, "biblioteca": rotulo, "familia": familia,
            "extra": EXTRAS_POR_FAMILIA[familia], "pacote": pacote,
            "instalado": instalado,
            "versao": versao_instalada(dist) if instalado else None,
            "frente": frente, "prova": prova, "onde_nao_usar": nao,
            "estado": "instalado" if instalado else "ausente",
        })
    return linhas


def _registro_base(chave: str) -> RegistroExecucao:
    rotulo, familia, pacote, dist, frente, prova, nao = \
        MATRIZ_BIBLIOTECAS_IA[chave]
    return RegistroExecucao(biblioteca=rotulo, frente=frente, estado="ausente",
                            versao=versao_instalada(dist), prova=prova,
                            onde_nao_usar=nao)


def executar_prova(chave: str, dados=None) -> RegistroExecucao:
    """Prova mínima de uma biblioteca; ausência/erro são nomeados.

    ``dados`` é o protocolo tabular já dividido (dict com X_treino,
    y_treino, X_teste, y_teste, baseline_acuracia_pct) para as frentes
    que treinam; sem dados, só import/versão é provado e declarado.
    """
    if chave not in MATRIZ_BIBLIOTECAS_IA:
        raise ValueError(f"biblioteca fora da matriz: {chave}")
    rotulo, familia, pacote, dist, frente, prova, nao = \
        MATRIZ_BIBLIOTECAS_IA[chave]
    registro = _registro_base(chave)
    if importlib.util.find_spec(pacote) is None:
        registro.limite = (f"extra {EXTRAS_POR_FAMILIA[familia]} não "
                           "instalado neste ambiente; ausência declarada")
        return registro
    try:
        with Cronometro() as crono:
            modulo = importlib.import_module(pacote)
            resultado = {"import_ok": True,
                         "versao_modulo": getattr(modulo, "__version__", None)}
            if dados and chave in _TREINADORES:
                resultado.update(_TREINADORES[chave](dados))
        registro.estado = "provado"
        registro.resultado = resultado
        registro.tempo_s = crono.tempo_s
        registro.memoria_mb = memoria_pico_mb()
        if "acuracia_pct" in resultado and dados:
            registro.metrica_leiga = (
                f"acerta {resultado['acuracia_pct']}% no teste contra "
                f"{dados['baseline_acuracia_pct']}% do chute mais comum")
    except Exception as exc:  # erro nomeado, nunca silencioso
        registro.estado = "erro"
        registro.erro = f"{type(exc).__name__}: {exc}"[:500]
    return registro


def _metricas(y_teste, probabilidade) -> dict:
    from sklearn.metrics import roc_auc_score
    previsao = [1 if p >= 0.5 else 0 for p in probabilidade]
    acuracia = sum(1 for p, y in zip(previsao, y_teste) if p == y) / len(y_teste)
    return {"acuracia_pct": round(100 * acuracia, 1),
            "auc": round(float(roc_auc_score(y_teste, probabilidade)), 3)}


def _treinar_sklearn(d):
    from sklearn.ensemble import HistGradientBoostingClassifier
    m = HistGradientBoostingClassifier(random_state=42)
    m.fit(d["X_treino"], d["y_treino"])
    return _metricas(d["y_teste"], m.predict_proba(d["X_teste"])[:, 1])


def _treinar_xgboost(d):
    XGBClassifier = importlib.import_module("xgboost").XGBClassifier
    m = XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.06,
                      subsample=0.9, colsample_bytree=0.9,
                      eval_metric="logloss", random_state=42, n_jobs=2)
    m.fit(d["X_treino"], d["y_treino"])
    return _metricas(d["y_teste"], m.predict_proba(d["X_teste"])[:, 1])


def _treinar_lightgbm(d):
    LGBMClassifier = importlib.import_module("lightgbm").LGBMClassifier
    m = LGBMClassifier(n_estimators=200, learning_rate=0.06,
                       random_state=42, n_jobs=2, verbose=-1)
    m.fit(d["X_treino"], d["y_treino"])
    return _metricas(d["y_teste"], m.predict_proba(d["X_teste"])[:, 1])


def _treinar_catboost(d):
    CatBoostClassifier = importlib.import_module("catboost").CatBoostClassifier
    m = CatBoostClassifier(iterations=300, learning_rate=0.06, depth=6,
                           random_seed=42, verbose=False, thread_count=2)
    m.fit(d["X_treino"], d["y_treino"])
    return _metricas(d["y_teste"], m.predict_proba(d["X_teste"])[:, 1])


_TREINADORES = {
    "scikit_learn": _treinar_sklearn,
    "xgboost": _treinar_xgboost,
    "lightgbm": _treinar_lightgbm,
    "catboost": _treinar_catboost,
}
