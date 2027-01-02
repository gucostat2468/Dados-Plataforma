"""Matriz IA/ML/Big Data + observabilidade: sem rede, sem extra pesado."""
import subprocess
import sys

from motor_lake.observabilidade_ia import (RegistroExecucao, alertas_de_saude,
                                           escrever_log_estruturado, psi,
                                           redigir, relatorio_saude)
from motor_lake.provas_bibliotecas_ia import (MATRIZ_BIBLIOTECAS_IA,
                                              estado_matriz, executar_prova)

ESPERADAS = {"scikit_learn", "xgboost", "lightgbm", "catboost", "jax",
             "llamaindex", "opencv", "optuna", "autogluon", "flaml",
             "mlflow", "keras", "tensorflow", "langchain", "langgraph",
             "pytorch", "huggingface", "pyspark"}


def test_matriz_completa_todas_as_citadas():
    assert set(MATRIZ_BIBLIOTECAS_IA) == ESPERADAS
    matriz = estado_matriz()
    assert len(matriz) == len(ESPERADAS)
    for linha in matriz:
        assert linha["extra"].startswith("requirements-")
        assert linha["estado"] in {"instalado", "ausente"}
        assert linha["onde_nao_usar"]


def test_importar_matriz_nao_importa_pesado():
    codigo = (
        "import sys; import motor_lake.provas_bibliotecas_ia; "
        "pesados={'torch','tensorflow','jax','xgboost','lightgbm',"
        "'catboost','mlflow','langchain','pyspark','cv2','autogluon'}; "
        "print(sorted(pesados & set(sys.modules)))")
    saida = subprocess.run([sys.executable, "-c", codigo],
                           capture_output=True, text=True, check=True)
    assert saida.stdout.strip() == "[]"


def test_ausencia_declarada_nunca_fingida():
    for linha in estado_matriz():
        if not linha["instalado"]:
            registro = executar_prova(linha["chave"])
            assert registro.estado == "ausente"
            assert "não" in registro.limite
            return
    # Ambiente com tudo instalado: prova de import do sklearn basta.
    assert executar_prova("scikit_learn").estado == "provado"


def test_log_redige_segredo_e_prompt(tmp_path):
    registro = RegistroExecucao(
        biblioteca="X", frente="tabular", estado="provado",
        resultado={"api_key": "segredo", "prompt": "texto", "auc": 0.9})
    caminho = escrever_log_estruturado([registro], tmp_path / "log.jsonl")
    texto = caminho.read_text(encoding="utf-8")
    assert "segredo" not in texto and "texto" not in texto
    assert "[redigido]" in texto and "0.9" in texto
    assert redigir({"token": "abc"}) == {"token": "[redigido]"}


def test_drift_psi_e_alertas_nomeados():
    referencia = [float(i) for i in range(100)]
    assert psi(referencia, referencia) < 0.1
    deslocada = [float(i + 60) for i in range(100)]
    assert psi(referencia, deslocada) > 0.25
    registros = [RegistroExecucao(biblioteca="Y", frente="deep",
                                  estado="erro", erro="ImportError: x",
                                  tempo_s=9999)]
    alertas = alertas_de_saude(registros, psi_valor=0.4)
    nomes = {a["alerta"] for a in alertas}
    assert {"biblioteca_com_erro", "execucao_lenta", "drift_alto"} <= nomes
    saude = relatorio_saude(registros, psi_valor=0.4)
    assert saude["por_estado"] == {"erro": 1}
    assert "LLM nunca decide" in saude["regra"]
