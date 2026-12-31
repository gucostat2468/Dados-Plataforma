"""Catálogo IA/big data opcional: entra por demanda, nunca no núcleo leve.

LangChain/LangGraph: agentes/RAG. PyTorch/TensorFlow: deep learning.
Hugging Face: modelos/embeddings. PySpark: volume distribuído.
Sem instalar, o motor declara ausência; número continua de regra/SQL/ML.
"""
import importlib.util
CATALOGO_IA_BIGDATA = {
 "langchain": {"rotulo":"LangChain", "uso":"RAG/agentes com ferramentas", "pacote":"langchain", "extra":"ia"},
 "langgraph": {"rotulo":"LangGraph", "uso":"agentes com estado/aprovação humana", "pacote":"langgraph", "extra":"ia"},
 "pytorch": {"rotulo":"PyTorch", "uso":"deep learning/CNN/treino sob medida", "pacote":"torch", "extra":"deep-learning"},
 "tensorflow": {"rotulo":"TensorFlow/Keras", "uso":"deep learning/produção TF", "pacote":"tensorflow", "extra":"deep-learning"},
 "huggingface": {"rotulo":"Hugging Face Transformers", "uso":"modelos/embeddings prontos", "pacote":"transformers", "extra":"ia"},
 "pyspark": {"rotulo":"PySpark", "uso":"big data distribuído", "pacote":"pyspark", "extra":"bigdata"},
}
def estado_ia_bigdata():
    return {k:{**v,"instalado":importlib.util.find_spec(v["pacote"]) is not None} for k,v in CATALOGO_IA_BIGDATA.items()}
def escolher_ia_bigdata(necessidade):
    n=(necessidade or "").lower()
    if any(x in n for x in ("spark","distribu","tb","big data")): return "pyspark"
    if any(x in n for x in ("agente","rag","ferramenta")): return "langgraph"
    if any(x in n for x in ("embedding","modelo pronto","transformer")): return "huggingface"
    if any(x in n for x in ("cnn","imagem","deep")): return "pytorch"
    return None
