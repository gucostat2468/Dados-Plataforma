"""Prova ML tabular forte: baseline, backtest temporal e extras opcionais.

Primeira prova da camada ML (não é treino de produção): dado sintético
realista rotulado, baseline obrigatório, janelas temporais sem embaralhar,
scikit-learn sempre que instalado e LightGBM/XGBoost/CatBoost apenas quando
o extra estiver instalado — ausência é declarada, nunca fingida. Optuna e
MLflow também são extras: sem eles, o registro local em JSON/Markdown na
pasta de entregas continua valendo. Métrica técnica sempre traduzida em
linguagem leiga, com resultado real ao lado do preditivo.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from motor_lake.entregas import Entrega, registrar_manifesto

SEED = 42
FEATURES = ["recencia_dias", "frequencia_90d", "valor_medio", "meses_relacionamento", "atrasos_90d"]
EXTRAS_TABULARES = {
    "lightgbm": ("LightGBM", "lightgbm"),
    "xgboost": ("XGBoost", "xgboost"),
    "catboost": ("CatBoost", "catboost"),
}


def gerar_dados_sinteticos_tabular(n: int = 360, seed: int = SEED) -> pd.DataFrame:
    """Clientes sintéticos mensais; alvo = cancelou no mês seguinte (0/1)."""
    rng = np.random.default_rng(seed)
    datas = pd.date_range("2024-01-01", periods=18, freq="MS")
    por_mes = max(10, n // len(datas))
    linhas = []
    for indice, data in enumerate(datas):
        recencia = rng.gamma(2.0, 18.0, por_mes)
        frequencia = rng.poisson(4.0, por_mes)
        valor = rng.lognormal(4.6, 0.55, por_mes)
        meses = rng.integers(1, 49, por_mes)
        atrasos = rng.poisson(0.7, por_mes)
        risco = (-2.4 + 0.035 * recencia - 0.28 * frequencia
                 - 0.006 * valor - 0.025 * meses + 0.55 * atrasos
                 + 0.03 * indice)
        prob = 1 / (1 + np.exp(-risco))
        alvo = (rng.random(por_mes) < prob).astype(int)
        for i in range(por_mes):
            linhas.append({
                "data": data, "recencia_dias": float(recencia[i]),
                "frequencia_90d": int(frequencia[i]), "valor_medio": float(valor[i]),
                "meses_relacionamento": int(meses[i]), "atrasos_90d": int(atrasos[i]),
                "cancelou": int(alvo[i]),
            })
    return pd.DataFrame(linhas).sort_values("data").reset_index(drop=True)


def _auc(y, prob) -> float | None:
    y = np.asarray(y, dtype=int)
    prob = np.asarray(prob, dtype=float)
    if len(np.unique(y)) < 2:
        return None
    ordem = np.argsort(prob)
    ranks = np.empty(len(prob), dtype=float)
    ranks[ordem] = np.arange(1, len(prob) + 1)
    # empates: rank médio
    ordenado = prob[ordem]
    i = 0
    while i < len(prob):
        j = i
        while j + 1 < len(prob) and ordenado[j + 1] == ordenado[i]:
            j += 1
        if j > i:
            ranks[ordem[i:j + 1]] = ranks[ordem[i:j + 1]].mean()
        i = j + 1
    positivos = y.sum()
    negativos = len(y) - positivos
    return float((ranks[y == 1].sum() - positivos * (positivos + 1) / 2) / (positivos * negativos))


def _metricas(y, prob) -> dict:
    y = np.asarray(y, dtype=int)
    prob = np.clip(np.asarray(prob, dtype=float), 0, 1)
    pred = (prob >= 0.5).astype(int)
    vp = int(((pred == 1) & (y == 1)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    return {
        "auc": _auc(y, prob),
        "brier": float(np.mean((prob - y) ** 2)),
        "precisao": float(vp / (vp + fp)) if vp + fp else 0.0,
        "revocacao": float(vp / (vp + fn)) if vp + fn else 0.0,
        "n": int(len(y)), "positivos": int(y.sum()),
    }


def _candidatos() -> tuple[dict, dict]:
    """Fábricas preguiçosas; extra ausente vira ausência declarada."""
    candidatos: dict = {}
    ausencias: dict = {}
    if importlib.util.find_spec("sklearn") is not None:
        from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
        candidatos["scikit-learn HistGradientBoosting"] = lambda: HistGradientBoostingClassifier(random_state=SEED)
        candidatos["scikit-learn RandomForest"] = lambda: RandomForestClassifier(
            n_estimators=200, random_state=SEED, n_jobs=-1)
        candidatos["scikit-learn RegressaoLogistica"] = lambda: make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=1000))
    else:
        ausencias["scikit-learn"] = "extra ml nao instalado; baseline continua provado"
    for chave, (rotulo, pacote) in EXTRAS_TABULARES.items():
        if importlib.util.find_spec(pacote) is None:
            ausencias[rotulo] = f"extra ml-tabular nao instalado ({pacote}); ausencia declarada"
            continue
        # Import dinâmico do extra: núcleo não declara nem carrega pacote
        # pesado; requirements-ml-tabular.txt é quem declara o extra.
        modulo = importlib.import_module(pacote)
        if chave == "lightgbm":
            candidatos[rotulo] = lambda m=modulo: m.LGBMClassifier(
                n_estimators=200, random_state=SEED, verbose=-1)
        elif chave == "xgboost":
            candidatos[rotulo] = lambda m=modulo: m.XGBClassifier(
                n_estimators=200, max_depth=4, learning_rate=0.06,
                subsample=0.9, colsample_bytree=0.9, random_state=SEED,
                eval_metric="logloss")
        else:
            candidatos[rotulo] = lambda m=modulo: m.CatBoostClassifier(
                iterations=250, depth=6, learning_rate=0.06,
                random_seed=SEED, verbose=False)
    return candidatos, ausencias


def _probabilidade(modelo, X) -> np.ndarray:
    if hasattr(modelo, "predict_proba"):
        return np.asarray(modelo.predict_proba(X))[:, 1]
    return np.asarray(modelo.predict(X), dtype=float)


def backtest_tabular(dados: pd.DataFrame, *, alvo: str = "cancelou",
                     coluna_data: str = "data", janelas: int = 4) -> dict:
    """Treina no passado, testa no mês seguinte, em várias janelas."""
    dados = dados.sort_values(coluna_data).reset_index(drop=True)
    meses = sorted(pd.to_datetime(dados[coluna_data]).dt.to_period("M").unique())
    if len(meses) < janelas + 3:
        raise ValueError("backtest temporal exige meses suficientes para treino e janelas")
    candidatos, ausencias = _candidatos()
    resultados: dict[str, dict] = {}
    previsoes: list[dict] = []

    def acumular(nome, y, prob, janela):
        resultados.setdefault(nome, {"y": [], "prob": [], "janelas": []})
        resultados[nome]["y"] += list(np.asarray(y, dtype=int))
        resultados[nome]["prob"] += list(np.asarray(prob, dtype=float))
        resultados[nome]["janelas"].append({"janela": janela, **_metricas(y, prob)})

    for janela, mes_teste in enumerate(meses[-janelas:], start=1):
        mascara_teste = pd.to_datetime(dados[coluna_data]).dt.to_period("M") == mes_teste
        treino, teste = dados[~mascara_teste & (pd.to_datetime(dados[coluna_data]).dt.to_period("M") < mes_teste)], dados[mascara_teste]
        taxa = float(treino[alvo].mean())
        acumular("Baseline: taxa historica", teste[alvo], np.full(len(teste), taxa), janela)
        for nome, fabrica in candidatos.items():
            modelo = fabrica()
            modelo.fit(treino[FEATURES], treino[alvo])
            prob = _probabilidade(modelo, teste[FEATURES])
            acumular(nome, teste[alvo], prob, janela)
            if janela == janelas:
                for real, previsto in zip(teste[alvo], prob):
                    previsoes.append({"modelo": nome, "real": int(real),
                                      "probabilidade": round(float(previsto), 4)})

    resumo = {}
    for nome, dados_modelo in resultados.items():
        metricas = _metricas(dados_modelo["y"], dados_modelo["prob"])
        aucs = [j["auc"] for j in dados_modelo["janelas"] if j["auc"] is not None]
        metricas["auc_desvio_janelas"] = float(np.std(aucs)) if len(aucs) > 1 else 0.0
        metricas["janelas"] = dados_modelo["janelas"]
        resumo[nome] = metricas
    baseline_auc = resumo["Baseline: taxa historica"]["auc"] or 0.5
    ordenados = sorted(resumo.items(), key=lambda item: (item[1]["auc"] or 0), reverse=True)
    melhor_nome, melhor = ordenados[0]
    aprovado = melhor_nome != "Baseline: taxa historica" and (melhor["auc"] or 0) > baseline_auc
    return {
        "natureza": "prova sintetica rotulada; nao e treino de producao",
        "alvo": alvo, "features": FEATURES, "janelas_temporais": janelas,
        "linhas": int(len(dados)), "periodo": [str(dados[coluna_data].min().date()),
                                               str(dados[coluna_data].max().date())],
        "resultados": resumo, "ausencias_declaradas": ausencias,
        "melhor_modelo": melhor_nome, "aprovado_contra_baseline": bool(aprovado),
        "previsoes_ultima_janela": previsoes,
        "leitura_leiga": _leitura_leiga(melhor_nome, melhor, baseline_auc),
        "optuna": _estado_extra("optuna", "ajuste de hiperparametros nao executado nesta prova"),
        "mlflow": _estado_extra("mlflow", "registro local JSON/Markdown usado; MLflow nao exigido no CI"),
    }


def _estado_extra(pacote: str, nota: str) -> dict:
    instalado = importlib.util.find_spec(pacote) is not None
    return {"instalado": instalado,
            "estado": "disponivel_opcional" if instalado else "ausente_declarado",
            "nota": nota}


def _leitura_leiga(nome: str, metricas: dict, baseline_auc: float) -> str:
    auc = metricas.get("auc") or 0.5
    acertos = round(auc * 100)
    desvio = round((metricas.get("auc_desvio_janelas") or 0) * 100, 1)
    return (
        f"{nome}: pegando um cliente que cancelou e um que ficou, o modelo "
        f"aponta quem tinha mais risco em cerca de {acertos} de cada 100 vezes; "
        f"o chute simples fica em {round(baseline_auc * 100)} de cada 100. "
        f"A variacao entre janelas foi de {desvio} pontos, entao leia como "
        "faixa de incerteza, nao como promessa. Resultado real da ultima "
        "janela esta ao lado da probabilidade prevista no arquivo de evidencias.")


def executar_prova_ml_tabular(entrega: Entrega, *, dados: pd.DataFrame | None = None) -> dict:
    """Roda a prova e grava relatório/modelo/evidências fora do repositório."""
    dados = dados if dados is not None else gerar_dados_sinteticos_tabular()
    resultado = backtest_tabular(dados)
    pasta_modelo = entrega.subpastas["modelo"]
    pasta_relatorio = entrega.subpastas["relatorio"]
    pasta_evidencias = entrega.subpastas["evidencias"]
    (pasta_modelo / "prova_ml_tabular.json").write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    pd.DataFrame(resultado["previsoes_ultima_janela"]).to_csv(
        pasta_evidencias / "real_ao_lado_do_preditivo.csv", index=False)
    linhas = [
        "# Prova ML tabular forte (sintética, rotulada)",
        "",
        resultado["leitura_leiga"],
        "",
        f"- Melhor modelo: {resultado['melhor_modelo']}",
        f"- Aprovado contra baseline: {resultado['aprovado_contra_baseline']}",
        f"- Janelas temporais: {resultado['janelas_temporais']} (treina no passado, testa no mês seguinte)",
        f"- Linhas: {resultado['linhas']} | Período: {resultado['periodo'][0]} a {resultado['periodo'][1]}",
        "",
        "| Modelo | AUC | Brier | Precisão | Revocação |",
        "|---|---:|---:|---:|---:|",
    ]
    for nome, m in sorted(resultado["resultados"].items(),
                          key=lambda item: (item[1]["auc"] or 0), reverse=True):
        linhas.append(f"| {nome} | {m['auc']:.3f} | {m['brier']:.3f} | "
                      f"{m['precisao']:.3f} | {m['revocacao']:.3f} |")
    if resultado["ausencias_declaradas"]:
        linhas += ["", "## Ausências declaradas"]
        linhas += [f"- {nome}: {motivo}" for nome, motivo in resultado["ausencias_declaradas"].items()]
    linhas += ["", "Limite: prova com dado sintético; produção exige dado real, "
               "homologação e monitoramento previsto x realizado."]
    (pasta_relatorio / "prova_ml_tabular.md").write_text("\n".join(linhas) + "\n", encoding="utf-8")
    registrar_manifesto(
        entrega, origem="prova ML tabular sintetica rotulada",
        modelo_ia={"ml": resultado["melhor_modelo"], "ia_api": "nenhuma nesta prova"},
        detalhes={"natureza": resultado["natureza"],
                  "aprovado_contra_baseline": resultado["aprovado_contra_baseline"],
                  "ausencias_declaradas": resultado["ausencias_declaradas"]})
    return resultado
