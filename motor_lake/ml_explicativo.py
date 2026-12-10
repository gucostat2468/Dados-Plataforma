"""ML Explicativo (aba 12 do relatório completo): veredito, comparação de 3 modelos e importância por permutação."""
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyClassifier, DummyRegressor
from sklearn.ensemble import GradientBoostingClassifier, GradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    mean_absolute_error,
    r2_score,
)
from sklearn.model_selection import (
    KFold,
    StratifiedKFold,
    cross_val_score,
    train_test_split,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler


class SemML(Exception):
    """Configuração ou dados insuficientes para rodar o ML."""


def executar(contexto: dict, moeda_alvo: bool = False) -> dict:
    ml_cfg = contexto["projeto"].get("ml") or {}
    alvo = ml_cfg.get("alvo")
    nome_tab = ml_cfg.get("tabela")
    if not alvo:
        raise SemML("Declare 'alvo' no bloco ml do projetos.yaml.")

    df = None
    if nome_tab in contexto["fatos"]:
        df = contexto["fatos"][nome_tab].copy()
    elif nome_tab in contexto["silver"]:
        df = contexto["silver"][nome_tab].copy()
    else:
        for d in (contexto["fatos"], contexto["silver"]):
            for k, v in d.items():
                if alvo in v.columns:
                    df, nome_tab = v.copy(), k
                    break
            if df is not None:
                break
    if df is None or alvo not in df.columns:
        raise SemML(f"Coluna alvo '{alvo}' não encontrada em '{nome_tab}'.")

    df = df.dropna(subset=[alvo]).copy()
    if len(df) > 30_000:
        df = df.sample(30_000, random_state=42)
    if len(df) < 30:
        raise SemML(f"Apenas {len(df)} linhas válidas (mínimo 30 para treinar e testar).")

    ignorar = set(ml_cfg.get("ignorar") or [])
    fora = []
    candidatas = []
    for c in df.columns:
        if c == alvo:
            continue
        if c in ignorar:
            fora.append({"Coluna": c, "Por que ficou de fora": "Ignorada no projetos.yaml"})
            continue
        low = c.lower()
        if low.startswith(("sk_", "id_", "_")) or low in ("email", "cpf", "telefone", "nome"):
            fora.append({"Coluna": c, "Por que ficou de fora": "Identificador ou dado pessoal (LGPD)"})
            continue
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            fora.append({"Coluna": c, "Por que ficou de fora": "Coluna de data bruta"})
            continue
        if df[c].nunique(dropna=True) <= 1:
            fora.append({"Coluna": c, "Por que ficou de fora": "Valor constante"})
            continue
        candidatas.append(c)

    if not candidatas:
        raise SemML("Nenhuma coluna explicativa disponível após filtros.")

    eh_valor = pd.api.types.is_numeric_dtype(df[alvo]) and df[alvo].nunique() > 10
    X, y = df[candidatas].copy(), df[alvo].copy()
    num_cols = [c for c in candidatas if pd.api.types.is_numeric_dtype(X[c])]
    cat_cols = [c for c in candidatas if c not in num_cols]

    pre = ColumnTransformer([
        ("num", Pipeline([("imp", SimpleImputer(strategy="median")), ("sc", StandardScaler())]), num_cols),
        ("cat", Pipeline([("imp", SimpleImputer(strategy="most_frequent")), ("oh", OneHotEncoder(handle_unknown="ignore", max_categories=15))]), cat_cols),
    ])

    if eh_valor:
        X_tr, X_te, y_tr, y_te = train_test_split(X, y.astype(float), test_size=0.2, random_state=42)
        modelos = [
            ("Chute (média)", DummyRegressor(strategy="mean")),
            ("Linear (Ridge)", Ridge(alpha=1.0)),
            ("Gradient Boosting", GradientBoostingRegressor(random_state=42)),
        ]
        comp, pipes = [], {}
        for nm, est in modelos:
            p = Pipeline([("pre", pre), ("m", est)]).fit(X_tr, y_tr)
            pred = p.predict(X_te)
            comp.append({"Modelo": nm, "Explica (R²)": float(r2_score(y_te, pred)), "Erro médio": float(mean_absolute_error(y_te, pred))})
            pipes[nm] = p
        melhor_row = max(comp[1:], key=lambda d: d["Explica (R²)"])
        melhor_nm = melhor_row["Modelo"]
        r2_v, mae_v = melhor_row["Explica (R²)"], melhor_row["Erro médio"]
        cv_scores = cross_val_score(pipes[melhor_nm], X_tr, y_tr, cv=KFold(5, shuffle=True, random_state=42), scoring="r2")
        sit = "ok" if r2_v >= 0.70 else ("aviso" if r2_v >= 0.35 else "erro")
        titulo = ("🟢 Dá para prever bem com o que temos" if sit == "ok"
                  else ("🟡 Dá para ter uma noção, mas o erro ainda é relevante" if sit == "aviso"
                        else "🔴 Não dá para prever com segurança usando só estas colunas"))
        frase = f"O modelo {melhor_nm} explica {max(r2_v, 0):.0%} das diferenças de {alvo}."
        indicadores = [
            ("EXPLICA (R²)", max(r2_v, 0.0), "percentual"),
            ("ERRO MÉDIO (MAE)", mae_v, "moeda" if moeda_alvo else "decimal"),
            ("MÉDIA DO ALVO", float(y_te.mean()), "moeda" if moeda_alvo else "decimal"),
            ("LINHAS NO TESTE", float(len(y_te)), "decimal"),
        ]
        chave = "Explica (R²)"
    else:
        X_tr, X_te, y_tr, y_te = train_test_split(X, y.astype(str), test_size=0.2, random_state=42, stratify=y.astype(str))
        modelos = [
            ("Chute (mais comum)", DummyClassifier(strategy="most_frequent")),
            ("Regressão Logística", LogisticRegression(max_iter=500)),
            ("Gradient Boosting", GradientBoostingClassifier(random_state=42)),
        ]
        comp, pipes = [], {}
        for nm, est in modelos:
            p = Pipeline([("pre", pre), ("m", est)]).fit(X_tr, y_tr)
            pred = p.predict(X_te)
            comp.append({"Modelo": nm, "Acerto (teste)": float(accuracy_score(y_te, pred)), "Acerto equilibrado": float(balanced_accuracy_score(y_te, pred))})
            pipes[nm] = p
        melhor_row = max(comp[1:], key=lambda d: d["Acerto equilibrado"])
        melhor_nm = melhor_row["Modelo"]
        acc_v = melhor_row["Acerto equilibrado"]
        cv_scores = cross_val_score(pipes[melhor_nm], X_tr, y_tr, cv=StratifiedKFold(5, shuffle=True, random_state=42), scoring="balanced_accuracy")
        sit = "ok" if acc_v >= 0.75 else ("aviso" if acc_v >= 0.55 else "erro")
        titulo = ("🟢 Dá para classificar bem" if sit == "ok" else ("🟡 Acerto moderado" if sit == "aviso" else "🔴 Acerto baixo"))
        frase = f"O modelo {melhor_nm} atingiu {acc_v:.0%} de acerto equilibrado no teste."
        indicadores = [
            ("ACERTO EQUILIBRADO", acc_v, "percentual"),
            ("ACERTO GERAL", melhor_row["Acerto (teste)"], "percentual"),
            ("CLASSES", float(y.nunique()), "decimal"),
            ("LINHAS NO TESTE", float(len(y_te)), "decimal"),
        ]
        chave = "Acerto equilibrado"

    pi = permutation_importance(pipes[melhor_nm], X_te, y_te, n_repeats=5, random_state=42)
    pesos = np.maximum(pi.importances_mean, 0.0)
    tot_p = float(pesos.sum()) or 1.0
    imp_list = sorted(
        [{"Coluna": c, "Peso": float(w / tot_p), "Como pesa": "Associação medida por permutação no conjunto de teste"}
         for c, w in zip(candidatas, pesos)],
        key=lambda d: d["Peso"],
        reverse=True,
    )

    return {
        "alvo": alvo,
        "tabela": nome_tab,
        "tipo": "valor" if eh_valor else "classe",
        "moeda": moeda_alvo,
        "linhas": len(df),
        "colunas": candidatas,
        "como_testou": "80% treino / 20% teste (semente 42) + validação cruzada 5-fold",
        "situacao": sit,
        "titulo": titulo,
        "frase": frase,
        "indicadores": indicadores,
        "comparacao": comp,
        "chave": chave,
        "melhor": melhor_nm,
        "cv": (float(np.mean(cv_scores)), float(np.std(cv_scores))),
        "importancia": imp_list[:10],
        "melhorar": [
            "Trazer mais histórico (meses/anos) e atributos de negócio que expliquem a variação do alvo.",
            "Revisar colunas com muitos vazios na aba 2 (Qualidade) e registros descartados na aba 4 (Anomalias).",
            "Validar se alguma coluna importante ficou de fora na tabela D abaixo.",
        ],
        "fora": fora,
    }
