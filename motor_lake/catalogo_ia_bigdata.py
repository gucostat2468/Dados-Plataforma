"""Catálogo IA/ML/big data opcional, por camada e demanda.

Núcleo leve: nada aqui é importado na partida. ``estado_ia_bigdata`` usa
find_spec (não importa o pacote) e declara ausência sem quebrar o motor.
Número continua vindo de regra/SQL/ML clássico validado contra baseline.
"""
import importlib.util

CATALOGO_IA_BIGDATA = {
    # ML clássico/tabular
    "scikit_learn": {"rotulo": "scikit-learn", "camada": "ml", "uso": "ML clássico, baseline e validação", "pacote": "sklearn", "extra": "ml", "quando_nao": "deep learning ou volume distribuído"},
    "xgboost": {"rotulo": "XGBoost", "camada": "ml-tabular", "uso": "árvores fortes para dado tabular", "pacote": "xgboost", "extra": "ml-tabular", "quando_nao": "sem baseline temporal"},
    "lightgbm": {"rotulo": "LightGBM", "camada": "ml-tabular", "uso": "árvores rápidas para dado tabular", "pacote": "lightgbm", "extra": "ml-tabular", "quando_nao": "sem baseline temporal"},
    "catboost": {"rotulo": "CatBoost", "camada": "ml-tabular", "uso": "tabular com muitas categorias", "pacote": "catboost", "extra": "ml-tabular", "quando_nao": "sem baseline temporal"},
    "optuna": {"rotulo": "Optuna", "camada": "ml-tabular", "uso": "busca de hiperparâmetros com registro", "pacote": "optuna", "extra": "ml-tabular", "quando_nao": "sem trava de tempo/validação"},
    "autogluon": {"rotulo": "AutoGluon", "camada": "automl", "uso": "AutoML para teto rápido", "pacote": "autogluon", "extra": "automl", "quando_nao": "como caixa-preta de produção"},
    "flaml": {"rotulo": "FLAML", "camada": "automl", "uso": "AutoML leve com orçamento de tempo", "pacote": "flaml", "extra": "automl", "quando_nao": "como caixa-preta de produção"},
    "mlflow": {"rotulo": "MLflow", "camada": "mlops", "uso": "registro de modelo, dado, métrica e artefato", "pacote": "mlflow", "extra": "mlops", "quando_nao": "substituir governança/aprovação"},
    # Contexto/RAG/agentes
    "langchain": {"rotulo": "LangChain", "camada": "ia", "uso": "RAG/agentes com ferramentas", "pacote": "langchain", "extra": "ia", "quando_nao": "fluxo simples que regra resolve"},
    "langgraph": {"rotulo": "LangGraph", "camada": "ia", "uso": "agentes com estado/aprovação humana", "pacote": "langgraph", "extra": "ia", "quando_nao": "sem aprovação em ação sensível"},
    "llamaindex": {"rotulo": "LlamaIndex", "camada": "ia", "uso": "RAG/busca em documentos", "pacote": "llama_index", "extra": "ia", "quando_nao": "junto do LangChain no mesmo fluxo sem motivo"},
    "huggingface": {"rotulo": "Hugging Face Transformers", "camada": "ia", "uso": "modelos/embeddings prontos", "pacote": "transformers", "extra": "ia", "quando_nao": "sem conferir licença/avaliação"},
    # Deep learning/visão: escolher um caminho por projeto
    "pytorch": {"rotulo": "PyTorch", "camada": "deep-learning", "uso": "deep learning/CNN/treino sob medida", "pacote": "torch", "extra": "deep-learning", "quando_nao": "tabular que árvore resolve"},
    "tensorflow": {"rotulo": "TensorFlow/Keras", "camada": "deep-learning", "uso": "deep learning/produção TF", "pacote": "tensorflow", "extra": "deep-learning", "quando_nao": "junto de PyTorch sem demanda do destino"},
    "keras": {"rotulo": "Keras", "camada": "deep-learning", "uso": "API de alto nível de redes neurais", "pacote": "keras", "extra": "deep-learning", "quando_nao": "sem ganho contra baseline"},
    "jax": {"rotulo": "JAX", "camada": "deep-learning", "uso": "computação numérica acelerada/pesquisa", "pacote": "jax", "extra": "deep-learning", "quando_nao": "uso comum sem GPU/TPU"},
    "opencv": {"rotulo": "OpenCV", "camada": "visao", "uso": "imagem/documento: recorte, borda e preparo", "pacote": "cv2", "extra": "visao", "quando_nao": "sem demanda de imagem"},
    # Big data
    "pyspark": {"rotulo": "PySpark", "camada": "bigdata", "uso": "big data distribuído/Databricks", "pacote": "pyspark", "extra": "bigdata", "quando_nao": "volume que PostgreSQL resolve"},
}


def estado_ia_bigdata():
    """Estado por ferramenta sem importar pacote pesado."""
    return {
        chave: {**info, "instalado": importlib.util.find_spec(info["pacote"]) is not None}
        for chave, info in CATALOGO_IA_BIGDATA.items()
    }


def escolher_ia_bigdata(necessidade):
    n = (necessidade or "").lower()
    regras = [
        (("spark", "distribu", "big data"), "pyspark"),
        (("documento", "busca semantica", "busca semântica"), "llamaindex"),
        (("agente", "rag", "ferramenta", "aprovacao", "aprovação"), "langgraph"),
        (("embedding", "modelo pronto", "transformer"), "huggingface"),
        (("categoria", "categorica", "categórica"), "catboost"),
        (("tabular", "churn", "inadimplencia", "inadimplência"), "lightgbm"),
        (("hiperparametro", "hiperparâmetro", "tuning"), "optuna"),
        (("automl", "auto ml"), "flaml"),
        (("registro de modelo", "mlops", "experimento"), "mlflow"),
        (("imagem", "documento escaneado", "ocr", "foto"), "opencv"),
        (("cnn", "deep", "rede neural"), "pytorch"),
    ]
    for termos, ferramenta in regras:
        if any(termo in n for termo in termos):
            return ferramenta
    return None
