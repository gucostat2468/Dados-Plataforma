"""Machine Learning com protocolo de confiabilidade (aba 12 do relatório completo).

Regras inegociáveis desta fase:
- nenhum modelo é publicado sem bater um baseline simples no backtest;
- série temporal nunca é embaralhada: treina no passado, testa no futuro,
  em várias janelas (backtest de origem móvel), sem vazar o futuro;
- vários modelos competem lado a lado e a escolha é justificada por métrica;
- previsão sai com faixa de incerteza calibrada e cobertura medida;
- todo modelo aprovado ganha cartão de identidade; monitoramento compara
  previsto x realizado e alerta degradação/drift;
- deep learning (rede neural MLP) só entra como candidato quando há dado
  suficiente e só vence se provar melhor no backtest — em dado tabular
  pequeno, o relatório documenta por que ele não é pertinente.

Tudo é genérico e configurável por projeto no bloco ``ml`` do YAML
(``serie``, ``classificacao``/``alvo``, ``segmentacao``, ``anomalias``,
``texto``, ``monitoramento``). Nada de regra de domínio fixa no código.
Dependência: scikit-learn (já no requirements.txt); o import é preguiçoso
para o núcleo da plataforma continuar leve sem ele.
"""
from __future__ import annotations

import math
import warnings
import re
import unicodedata
from collections import Counter

import numpy as np
import pandas as pd

SEED = 42
VERSAO_PROTOCOLO = "ml-validado/1.0"


class _BlocoPronto(Exception):
    pass


class SemML(Exception):
    """Configuração ou dados insuficientes para rodar o ML com confiabilidade."""


warnings.filterwarnings('ignore', category=Warning, module='sklearn.*')

# Aliases de frequência removidos no pandas 3 ("M" de mês, "Q", "A", "H",
# "T", "S"): configuração antiga com frequencia: M quebrava com ValueError
# cru. Normaliza para o alias atual equivalente, sem mudar a semântica.
_FREQ_LEGADA = {"M": "ME", "Q": "QE", "A": "YE", "Y": "YE", "H": "h",
                "T": "min", "S": "s"}


def _frequencia(frequencia) -> str:
    texto = str(frequencia or "MS").strip()
    m = re.fullmatch(r"(\d*)([A-Za-z]+)", texto)
    if m and m.group(2) in _FREQ_LEGADA:
        texto = m.group(1) + _FREQ_LEGADA[m.group(2)]
    try:
        pd.tseries.frequencies.to_offset(texto)
    except (ValueError, TypeError) as erro:
        raise SemML(
            f"Frequência '{frequencia}' não reconhecida: use MS (mês), "
            "W (semana), D (dia), QE (trimestre) ou YE (ano).") from erro
    return texto


def _sklearn():
    try:
        import sklearn  # noqa: F401
    except ImportError as erro:  # pragma: no cover - ambiente sem sklearn
        raise SemML(
            "falta instalar o scikit-learn para a fase de Machine Learning "
            "(pip install -r requirements-ml.txt). O resto da plataforma "
            "funciona sem ele."
        ) from erro
    return sklearn


# ------------------------------------------------------------------ métricas
def metricas_regressao(y_real, y_prev) -> dict:
    y = np.asarray(y_real, dtype=float).ravel()
    p = np.asarray(y_prev, dtype=float).ravel()
    if len(y) != len(p):
        raise SemML("realizado e previsto com tamanhos diferentes "
                    f"({len(y)} × {len(p)}): métrica não compara desencontro")
    validos = np.isfinite(y) & np.isfinite(p)
    y, p = y[validos], p[validos]
    if not len(y):
        return {"mae": None, "rmse": None, "mape": None, "smape": None,
                "vies": None, "fracao_zeros": None, "n": 0}
    erro = y - p
    denom = np.abs(y) + np.abs(p)
    com_real = np.abs(y) > 0
    return {
        "mae": float(np.mean(np.abs(erro))),
        "rmse": float(np.sqrt(np.mean(erro ** 2))),
        # percentual só onde o realizado não é zero (senão vira astronômico)
        "mape": float(np.mean(np.abs(erro[com_real]) / np.abs(y[com_real])))
                if com_real.any() else None,
        # previsão infinita (série explosiva) dava inf/inf = NaN aqui
        "smape": float(np.mean(np.where(np.isfinite(denom),
                        2 * np.abs(erro) / np.maximum(np.where(np.isfinite(denom), denom, 1.0), 1e-9),
                        2.0))) if len(y) else 0.0,
        "vies": float(np.mean(p - y)),
        "fracao_zeros": float(np.mean(~com_real)) if len(y) else 0.0,
        "n": int(len(y)),
    }


def metricas_classificacao(y_real, prob, limiar=0.5) -> dict:
    from sklearn.metrics import (brier_score_loss, confusion_matrix,
                                 precision_recall_fscore_support, roc_auc_score)

    y = np.asarray(y_real, dtype=int).ravel()
    prob = np.asarray(prob, dtype=float).ravel()
    if len(y) != len(prob) or not len(y):
        raise SemML("classificação sem pares realizado/probabilidade "
                    "comparáveis para medir")
    if not np.isfinite(prob).all() or (prob < 0).any() or (prob > 1).any():
        raise SemML("probabilidade fora de [0, 1] ou inválida: "
                    "métrica de classificação não é calculável")
    pred = (prob >= limiar).astype(int)
    prec, rec, f1, _ = precision_recall_fscore_support(
        y, pred, average="binary", zero_division=0)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {
        "auc": float(roc_auc_score(y, prob)) if len(np.unique(y)) == 2 else None,
        "precisao": float(prec), "revocacao": float(rec), "f1": float(f1),
        "brier": float(brier_score_loss(y, prob)),
        "matriz": {"vp": int(tp), "fp": int(fp), "fn": int(fn), "vn": int(tn)},
        "limiar": float(limiar), "n": int(len(y)),
    }


# ------------------------------------------------------- série temporal
def _features_serie(valores: np.ndarray, datas: pd.DatetimeIndex,
                    periodo: int, eventos: set | None = None):
    """Features só com informação disponível na data da previsão.

    Para prever o ponto i usa apenas valores anteriores (lags/médias móveis
    deslocadas) e o calendário da própria data (conhecido de antemão).
    """
    eventos = eventos or set()
    valores = np.asarray(valores, dtype=float)
    inicio = max(int(periodo), 3)
    idx = list(range(inicio, len(valores)))
    if not idx:
        colunas = ["lag1", "lag2", "lag_periodo", "media_3",
                   "media_periodo", "mes", "trimestre", "seno_ano",
                   "cosseno_ano", "evento"]
        return pd.DataFrame(columns=colunas), np.asarray([], dtype=float), idx
    pos = np.asarray(idx)
    # Soma acumulada: média dos últimos k pontos sem revarrer o histórico
    # a cada linha (série diária longa pagava O(n²) de fatias/médias).
    acumulado = np.concatenate(([0.0], np.cumsum(valores)))

    def media_ultimos(k):
        return (acumulado[pos] - acumulado[pos - k]) / k

    meses = np.asarray(datas.month, dtype=float)[pos]
    if eventos:
        evento = np.asarray(
            datas.normalize().isin(list(eventos)), dtype=float)[pos]
    else:
        evento = np.zeros(len(pos), dtype=float)
    X = pd.DataFrame({
        "lag1": valores[pos - 1],
        "lag2": valores[pos - 2],
        "lag_periodo": valores[pos - int(periodo)],
        "media_3": media_ultimos(3),
        "media_periodo": media_ultimos(int(periodo)),
        "mes": meses.astype(int),
        "trimestre": ((meses.astype(int) - 1) // 3 + 1),
        "seno_ano": np.sin(2 * np.pi * meses / 12),
        "cosseno_ano": np.cos(2 * np.pi * meses / 12),
        "evento": evento,
    })
    return X, valores[pos], idx


def _candidatos_serie(n: int, periodo: int):
    """(nome, tipo, fábrica). tipo: baseline | classico | boosting | rede_neural."""
    from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
    from sklearn.linear_model import Ridge
    from sklearn.neural_network import MLPRegressor
    from sklearn.compose import TransformedTargetRegressor
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    cand = [
        ("Baseline: média histórica", "baseline", None),
        ("Baseline: último valor", "baseline", None),
        ("Baseline: média móvel (3)", "baseline", None),
        (f"Baseline: sazonal ingênuo (mesmo período, -{periodo})", "baseline", None),
        ("Regressão linear (tendência + sazonalidade + lags)", "classico",
         lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0))),
        ("Floresta aleatória", "classico",
         lambda: RandomForestRegressor(n_estimators=150, random_state=SEED, n_jobs=-1)),
        ("Gradient Boosting", "boosting",
         lambda: HistGradientBoostingRegressor(random_state=SEED)),
    ]
    if n >= 60:  # rede neural só é candidata com histórico suficiente
        cand.append(("Rede neural (MLP)", "rede_neural",
                     lambda: TransformedTargetRegressor(
                         regressor=make_pipeline(
                             StandardScaler(),
                             MLPRegressor(hidden_layer_sizes=(16,), max_iter=600,
                                          early_stopping=True, random_state=SEED)),
                         transformer=StandardScaler())))
    return cand


def _prever_baseline(nome, hist: np.ndarray, periodo: int) -> float:
    if "média histórica" in nome:
        return float(np.mean(hist))
    if "último valor" in nome:
        return float(hist[-1])
    if "média móvel" in nome:
        return float(np.mean(hist[-3:]))
    return float(hist[-periodo]) if len(hist) >= periodo else float(hist[-1])


def _serie_saneada(serie: pd.Series) -> pd.Series:
    """Série pronta para modelar, sem número inventado.

    Infinito recusa (previsão infinita não é previsão). Buraco no meio
    (mês sem linha) é recolocado na grade como VAZIO — interpolar usava
    o futuro dentro do backtest e inventava o "real" testado. Buraco
    nas pontas é cortado; janela com alvo vazio não é testada.
    """
    serie = serie.sort_index()
    if serie.index.has_duplicates:
        raise SemML("Série com data repetida: some/agrupe os períodos antes de "
                    "prever (data duplicada desalinharia lag e sazonalidade).")
    valores = serie.to_numpy(dtype=float)
    if np.isinf(valores).any():
        raise SemML("Série com valor infinito: corrija a fonte antes de prever. "
                    "Nenhuma previsão inventada.")
    serie = serie.dropna()
    if len(serie) >= 3 and isinstance(serie.index, pd.DatetimeIndex):
        grade = pd.date_range(serie.index.min(), serie.index.max(), freq="MS")
        # só recoloca na grade se a série é mensal (inícios de mês)
        if len(grade) > len(serie) and (serie.index.day == 1).all() and \
                set(serie.index) <= set(grade):
            serie = serie.reindex(grade)
        elif len(serie) >= 3:
            # passo fixo (semanal etc.): buraco é múltiplo do passo e some
            # da grade do mesmo jeito; diário fica de fora porque fim de
            # semana também é "buraco" legítimo
            diffs = serie.index.to_series().diff().dropna()
            passo = diffs.min()
            if passo >= pd.Timedelta(days=2) and (diffs % passo == pd.Timedelta(0)).all():
                grade = pd.date_range(serie.index.min(), serie.index.max(), freq=passo)
                if len(grade) > len(serie):
                    serie = serie.reindex(grade)
    return serie


def backtest_serie(serie: pd.Series, periodo=12, janelas=12, eventos=None) -> dict:
    """Backtest de origem móvel: cada janela treina só com o passado dela."""
    _sklearn()
    if int(periodo) < 2 or int(janelas) < 1:
        raise SemML("Período sazonal precisa ser >= 2 e janelas >= 1.")
    periodo, janelas = int(periodo), int(janelas)
    serie = _serie_saneada(serie)
    valores = serie.to_numpy(dtype=float)
    datas = pd.DatetimeIndex(serie.index)
    n = len(valores)
    # primeira janela precisa de treino de verdade antes dela
    if n - janelas < max(periodo, 3) + 5:
        raise SemML(f"Série com {n} pontos não sustenta {janelas} janelas com "
                    f"período {periodo}: reduza as janelas ou junte mais histórico.")
    if n < max(18, periodo + 8):
        raise SemML(f"Série com {n} pontos: histórico insuficiente para backtest "
                    f"confiável (mínimo {max(18, periodo + 8)}). Nenhuma previsão inventada.")
    eventos_set = {pd.Timestamp(e).normalize() for e in (eventos or [])}
    # features só com passado: buraco vira último valor conhecido (ffill
    # causal), nunca interpolação com o futuro; alvo vazio não é testado
    valores_causais = pd.Series(valores).ffill().to_numpy(dtype=float)
    X, y, idx = _features_serie(valores_causais, datas, periodo, eventos_set)
    y = valores[np.asarray(idx)] if idx else y
    pos = {v: k for k, v in enumerate(idx)}
    cortes = [c for c in range(n - janelas, n)
              if np.isfinite(valores[c]) and c in pos]
    if len(cortes) < max(4, janelas // 2):
        raise SemML("Buracos demais nas janelas de backtest: sem alvo real "
                    "suficiente para validar sem inventar número.")
    resultados = {}
    for nome, tipo, fabrica in _candidatos_serie(n, periodo):
        reais, previstos, quando = [], [], []
        for corte in cortes:
            hist = valores_causais[:corte]
            if tipo == "baseline":
                prev = _prever_baseline(nome, hist, periodo)
            else:
                treino = [pos[i] for i in idx
                          if i < corte and np.isfinite(valores[i])]
                modelo = fabrica().fit(X.iloc[treino], y[treino])
                prev = float(modelo.predict(X.iloc[[pos[corte]]])[0])
            reais.append(valores[corte]); previstos.append(prev); quando.append(datas[corte])
        resultados[nome] = {"tipo": tipo, "reais": reais, "previstos": previstos,
                            "datas": quando, **metricas_regressao(reais, previstos)}
    # seleção e aprovação em metades separadas: escolher o melhor e
    # aprovar nas mesmas janelas aprovava ruído puro (viés do vencedor)
    metade_sel = max(1, len(cortes) // 2)

    def _mae_parte(nome, parte):
        reais = np.array(resultados[nome]["reais"])[parte]
        prev = np.array(resultados[nome]["previstos"])[parte]
        return float(np.mean(np.abs(reais - prev)))

    baselines = {k: v for k, v in resultados.items() if v["tipo"] == "baseline"}
    melhor_baseline = min(baselines,
                          key=lambda k: _mae_parte(k, slice(None, metade_sel)))
    modelos = {k: v for k, v in resultados.items() if v["tipo"] != "baseline"}
    melhor_modelo = min(modelos,
                        key=lambda k: _mae_parte(k, slice(None, metade_sel))) \
        if modelos else None
    vitorias = 0
    aprovado = False
    if melhor_modelo:
        parte = slice(metade_sel, None)
        erros_modelo = np.abs(np.array(resultados[melhor_modelo]["reais"])[parte] -
                              np.array(resultados[melhor_modelo]["previstos"])[parte])
        erros_base = np.abs(np.array(resultados[melhor_baseline]["reais"])[parte] -
                            np.array(resultados[melhor_baseline]["previstos"])[parte])
        vitorias_aprovacao = int(np.sum(erros_modelo < erros_base))
        erros_m_total = np.abs(np.array(resultados[melhor_modelo]["reais"]) -
                               np.array(resultados[melhor_modelo]["previstos"]))
        erros_b_total = np.abs(np.array(resultados[melhor_baseline]["reais"]) -
                               np.array(resultados[melhor_baseline]["previstos"]))
        vitorias = int(np.sum(erros_m_total < erros_b_total))
        aprovado = bool(
            _mae_parte(melhor_modelo, parte)
            < _mae_parte(melhor_baseline, parte) * 0.95
            and vitorias_aprovacao > len(erros_modelo) / 2)
    escolhido = melhor_modelo if aprovado else melhor_baseline
    # faixa de incerteza: calibra na 1ª metade dos resíduos, mede cobertura na 2ª
    # faixa proporcional ao nível previsto (série que cresce tem erro maior em R$)
    previstos_bt = np.array(resultados[escolhido]["previstos"], dtype=float)
    escala = float(np.median(np.abs(np.array(
        resultados[escolhido]["reais"], dtype=float)))) or 1.0
    res = np.abs(np.array(resultados[escolhido]["reais"]) - previstos_bt) / \
        np.maximum(np.abs(previstos_bt), 0.05 * escala)
    res = np.minimum(res, 5.0)  # faixa relativa não explode perto de zero
    metade = max(1, len(res) // 2)
    q80 = float(np.quantile(res[:metade], 0.80))
    q95 = float(np.quantile(res[:metade], 0.95))
    cobertura80 = float(np.mean(res[metade:] <= q80)) if len(res) > metade else None
    cobertura95 = float(np.mean(res[metade:] <= q95)) if len(res) > metade else None
    # faixa publicada recalibra com TODOS os resíduos e alarga se a
    # cobertura medida ficou longe do prometido (não publica faixa
    # otimista fingindo 80/95%)
    q80 = max(q80, float(np.quantile(res, 0.80)))
    q95 = max(q95, float(np.quantile(res, 0.95)), q80)
    faixa_ajustada = False
    if cobertura80 is not None and cobertura80 < 0.5:
        q80 *= 1.5
        q95 = max(q95 * 1.5, q80)
        faixa_ajustada = True
    return {
        "resultados": resultados, "melhor_baseline": melhor_baseline,
        "melhor_modelo": melhor_modelo, "aprovado": aprovado, "escolhido": escolhido,
        "janelas": int(len(resultados[escolhido]["reais"])),
        "janelas_pedidas": janelas, "periodo": periodo,
        "vitorias_janelas": vitorias,
        "faixa": {"q80": q80, "q95": q95, "cobertura80": cobertura80,
                  "cobertura95": cobertura95,
                  "janelas_cobertura": int(len(res) - metade),
                  "faixa_ajustada": faixa_ajustada,
                  "mae_escolhido": resultados[escolhido]["mae"],
                  "mae_baseline": resultados[melhor_baseline]["mae"]},
        "rede_neural_avaliada": any(v["tipo"] == "rede_neural" for v in resultados.values()),
    }


def prever_serie(serie: pd.Series, horizonte=6, periodo=12, eventos=None,
                 frequencia="MS") -> dict:
    """Backtest + previsão futura com faixa. Se nenhum modelo bater o baseline,
    a previsão publicada é a do baseline, rotulada como tal."""
    if int(horizonte) < 1:
        raise SemML("Horizonte de previsão precisa ser de pelo menos 1 período.")
    horizonte = int(horizonte)
    bt = backtest_serie(serie, periodo=periodo, eventos=eventos)
    serie = _serie_saneada(serie)
    valores = list(pd.Series(serie.to_numpy(dtype=float)).ffill())
    datas = list(pd.DatetimeIndex(serie.index))
    eventos_set = {pd.Timestamp(e).normalize() for e in (eventos or [])}
    nome = bt["escolhido"]
    tipo = bt["resultados"][nome]["tipo"]
    modelo = None
    if tipo != "baseline":
        causais = pd.Series(valores, dtype=float).ffill().to_numpy()
        X, _y, idx_treino = _features_serie(causais, pd.DatetimeIndex(datas),
                                            periodo, eventos_set)
        y = np.asarray(valores, dtype=float)[np.asarray(idx_treino)]
        validas = np.isfinite(y)
        fabrica = dict((n, f) for n, t, f in _candidatos_serie(len(valores), periodo))[nome]
        modelo = fabrica().fit(X[validas], y[validas])
    futuras = pd.date_range(datas[-1], periods=horizonte + 1,
                                freq=_frequencia(frequencia))[1:]
    previsoes = []
    for passo, d in enumerate(futuras, start=1):
        hist = np.array(valores, dtype=float)
        if tipo == "baseline":
            prev = _prever_baseline(nome, hist, periodo)
        else:
            todas_datas = pd.DatetimeIndex(datas + [d])
            Xf, _, idxf = _features_serie(np.array(valores + [0.0]), todas_datas,
                                          periodo, eventos_set)
            prev = float(modelo.predict(Xf.iloc[[-1]])[0])
        if not math.isfinite(prev):
            raise SemML("A previsão explodiu para infinito (série explosiva): "
                        "nenhuma previsão inventada; revise a escala da série.")
        # A faixa ALARGA com o horizonte: prever 6 períodos à frente é
        # mais incerto que o próximo. Fator sqrt(passo) (passeio aleatório:
        # variância soma por passo) — antes a faixa do mês 6 era igual à
        # do mês 1, precisão fingida.
        fator_horizonte = math.sqrt(passo)
        # piso absoluto pelo erro medido: faixa não colapsa perto de zero
        piso = bt["faixa"].get("mae_escolhido", 0.0) * fator_horizonte
        q80 = max(bt["faixa"]["q80"] * abs(prev) * fator_horizonte, piso)
        q95 = max(bt["faixa"]["q95"] * abs(prev) * fator_horizonte, piso, q80)
        nao_negativa = bool(np.nanmin(serie.to_numpy(dtype=float)) >= 0)
        previsoes.append({"data": d, "previsao": prev,
                          "min80": max(0.0, prev - q80) if nao_negativa else prev - q80,
                          "max80": prev + q80,
                          "min95": max(0.0, prev - q95) if nao_negativa else prev - q95,
                          "max95": prev + q95})
        valores.append(prev); datas.append(d)
    return {"backtest": bt, "previsoes": previsoes, "horizonte": horizonte,
            "historico": serie}


# ------------------------------------------------------- classificação
def classificar(df: pd.DataFrame, alvo: str, features: list[str],
                coluna_data: str | None = None, limiar=0.5,
                custo_fp=1.0, custo_fn=1.0, classe_positiva=None,
                features_confirmadas=True) -> dict:
    """Classificação binária com split temporal (se houver data) ou estratificado."""
    _sklearn()
    from sklearn.compose import ColumnTransformer
    from sklearn.dummy import DummyClassifier
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold
    from sklearn.neural_network import MLPClassifier
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    if not 0.0 <= float(limiar) <= 1.0:
        raise SemML("Limiar de classificação precisa estar entre 0 e 1.")
    if float(custo_fp) < 0 or float(custo_fn) < 0:
        raise SemML("Custo de falso positivo/negativo não pode ser negativo.")
    if not features:
        raise SemML("Classificação sem nenhuma variável explicativa declarada.")
    dados = df.dropna(subset=[alvo]).copy()
    amostra_declarada = None
    if len(dados) > 30_000:
        # teto declarado: amostra estratificada reproduzível em vez de
        # 30 min de floresta/MLP sem aviso
        amostra_declarada = f"amostra estratificada de 30.000 de {len(dados)} linhas"
        dados = dados.groupby(alvo, group_keys=False).apply(
            lambda g: g.sample(
                n=max(20, int(30_000 * len(g) / len(dados))),
                random_state=SEED)).copy()
    # alvo numérico ordena como número (2 < 10); como texto, "10" < "2" e a
    # classe positiva saía trocada
    if pd.api.types.is_numeric_dtype(dados[alvo]):
        classes = [str(c) for c in sorted(dados[alvo].unique())]
    else:
        classes = sorted(dados[alvo].astype(str).unique())
    if len(classes) != 2:
        raise SemML(f"Alvo '{alvo}' tem {len(classes)} classes; esta fase trata "
                    "classificação binária declarada (ex.: cancelou sim/não).")
    positiva = str(classe_positiva) if classe_positiva is not None \
        else classes[-1]
    if positiva not in classes:
        raise SemML(f"classe_positiva '{positiva}' não é uma das classes "
                    f"do alvo {classes}.")
    y = (dados[alvo].astype(str) == positiva).astype(int).to_numpy()
    if y.sum() < 20 or (len(y) - y.sum()) < 20:
        raise SemML("Poucos exemplos de uma das classes (mínimo 20 de cada) "
                    "para validar com confiabilidade.")
    X = dados[features].copy()
    # infinito vira vazio (imputado pela mediana); variável 100% vazia sai,
    # senão o imputador derruba o pipeline com erro técnico cru
    for c in X.columns:
        if pd.api.types.is_numeric_dtype(X[c]):
            X[c] = X[c].replace([np.inf, -np.inf], np.nan)
    features = [c for c in features if X[c].notna().any()]
    if not features:
        raise SemML("Todas as variáveis explicativas estão vazias.")
    X = X[features]
    # tela de vazamento: variável que sozinha separa as classes quase
    # perfeitamente costuma ser pós-desfecho (dias_ate_cancelamento)
    from sklearn.metrics import roc_auc_score as _auc
    for c in features if not features_confirmadas else []:
        if pd.api.types.is_numeric_dtype(X[c]):
            serie_c = pd.to_numeric(X[c], errors="coerce")
            masc = serie_c.notna().to_numpy()
            if masc.sum() > 40 and len(np.unique(y[masc])) == 2:
                auc_c = _auc(y[masc], serie_c[masc])
                if max(auc_c, 1 - auc_c) >= 0.98:
                    raise SemML(
                        f"Variável '{c}' separa o alvo quase perfeitamente "
                        f"sozinha (AUC {max(auc_c, 1 - auc_c):.3f}): sinal de "
                        "vazamento pós-desfecho. Declare features sem ela "
                        "ou confirme em ml.classificacao.features.")
    num = [c for c in features if pd.api.types.is_numeric_dtype(X[c])]
    cat = [c for c in features if c not in num]
    pre = ColumnTransformer([
        ("num", Pipeline([("imp", SimpleImputer(strategy="median")),
                          ("sc", StandardScaler())]), num),
        ("cat", Pipeline([("imp", SimpleImputer(strategy="most_frequent")),
                          ("oh", OneHotEncoder(handle_unknown="ignore",
                                               max_categories=15))]), cat),
    ])
    candidatos = [
        ("Baseline: classe mais comum", "baseline",
         lambda: DummyClassifier(strategy="prior")),
        ("Regressão logística", "classico",
         lambda: Pipeline([("pre", pre), ("m", LogisticRegression(max_iter=1000))])),
        ("Floresta aleatória", "classico",
         lambda: Pipeline([("pre", pre), ("m", RandomForestClassifier(
             n_estimators=150, random_state=SEED, n_jobs=-1))])),
        ("Gradient Boosting", "boosting",
         lambda: Pipeline([("pre", pre), ("m", HistGradientBoostingClassifier(
             random_state=SEED))])),
    ]
    if len(dados) >= 1000:
        candidatos.append(("Rede neural (MLP)", "rede_neural",
                           lambda: Pipeline([("pre", pre), ("m", MLPClassifier(
                               hidden_layer_sizes=(16,), max_iter=400,
                               random_state=SEED))])))
    # dobras: temporal se houver data (passado -> futuro), senão estratificada
    if coluna_data and coluna_data in dados:
        datas_clf = pd.to_datetime(dados[coluna_data], errors="coerce")
        if datas_clf.isna().all():
            raise SemML(f"Coluna de data '{coluna_data}' sem nenhuma data válida "
                        "para o backtest temporal.")
        # linha sem data não tem lugar no tempo: fora do backtest temporal
        # (antes o NaT caía no fim e virava "futuro" inventado)
        validas = np.where(datas_clf.notna().to_numpy())[0]
        ordem = validas[np.argsort(datas_clf.iloc[validas].to_numpy())]
        cortes = np.array_split(ordem, 5)
        dobras = [(np.concatenate(cortes[:i]), cortes[i]) for i in range(2, 5)]
        como = "backtest temporal (treina no passado, testa no futuro, 3 janelas)"
    else:
        dobras = list(StratifiedKFold(5, shuffle=True, random_state=SEED).split(X, y))
        como = "validação cruzada estratificada (5 dobras, semente fixa)"
    resultados = {}
    for nome, tipo, fabrica in candidatos:
        reais, probs = [], []
        for treino, teste in dobras:
            if len(np.unique(y[treino])) < 2:
                continue  # classe ainda não existia no passado (drift): janela inválida
            modelo = fabrica()
            if tipo == "baseline":
                modelo.fit(np.zeros((len(treino), 1)), y[treino])
                prob = modelo.predict_proba(np.zeros((len(teste), 1)))[:, 1]
            else:
                modelo.fit(X.iloc[treino], y[treino])
                prob = modelo.predict_proba(X.iloc[teste])[:, 1]
            reais.extend(y[teste]); probs.extend(prob)
        if not reais or len(np.unique(reais)) < 2:
            raise SemML("No backtest temporal, o passado não contém as duas "
                        "classes (a classe positiva só aparece no fim): sem "
                        "validação confiável, nenhum modelo publicado.")
        resultados[nome] = {"tipo": tipo, **metricas_classificacao(reais, probs, limiar)}
        resultados[nome]["_reais"], resultados[nome]["_probs"] = reais, probs
    base = resultados["Baseline: classe mais comum"]
    modelos = {k: v for k, v in resultados.items() if v["tipo"] != "baseline"}

    def _auc_parte(nome, parte):
        r = np.array(resultados[nome]["_reais"])[parte]
        pr = np.array(resultados[nome]["_probs"])[parte]
        if len(np.unique(r)) < 2:
            return 0.5
        from sklearn.metrics import roc_auc_score as _auc2
        return float(_auc2(r, pr))

    n_oos = len(resultados[base and "Baseline: classe mais comum"]["_reais"])
    metade_oos = max(1, n_oos // 2)
    melhor = max(modelos, key=lambda k: _auc_parte(k, slice(None, metade_oos)))
    parte_aprov = slice(metade_oos, None)
    aprovado = bool(_auc_parte(melhor, parte_aprov)
                    > _auc_parte("Baseline: classe mais comum", parte_aprov) + 0.05
                    and modelos[melhor]["f1"] > base["f1"])
    # limiar escolhido na 1ª metade, desempenho reportado na 2ª
    reais = np.array(resultados[melhor]["_reais"]); probs = np.array(resultados[melhor]["_probs"])
    melhor_limiar, menor_custo = limiar, None
    for cand in np.arange(0.1, 0.91, 0.05):
        m = metricas_classificacao(reais[:metade_oos], probs[:metade_oos],
                                   float(cand))["matriz"]
        custo = m["fp"] * custo_fp + m["fn"] * custo_fn
        if menor_custo is None or custo < menor_custo:
            menor_custo, melhor_limiar = custo, float(cand)
    metricas_limiar = metricas_classificacao(
        reais[metade_oos:], probs[metade_oos:], melhor_limiar)
    # calibração: probabilidade prometida x frequência real, em 5 faixas
    calibracao = []
    for ini in np.arange(0, 1, 0.2):
        masc = (probs >= ini) & (probs < ini + 0.2 if ini < 0.8 else probs <= 1.0)
        if masc.sum() >= 10:
            calibracao.append({"faixa": f"{ini:.0%}–{ini + 0.2:.0%}",
                               "prometido": float(probs[masc].mean()),
                               "real": float(reais[masc].mean()),
                               "n": int(masc.sum())})
    for v in resultados.values():
        v.pop("_reais"); v.pop("_probs")
    return {"resultados": resultados, "melhor_modelo": melhor, "aprovado": aprovado,
            "classe_positiva": positiva, "como_testou": como,
            "limiar_sugerido": melhor_limiar,
            "metricas_limiar_sugerido": metricas_limiar,
            "amostra_declarada": amostra_declarada,
            "calibracao": calibracao,
            "rede_neural_avaliada": any(v["tipo"] == "rede_neural"
                                        for v in resultados.values())}


# ------------------------------------------------------- segmentação
def segmentar(df: pd.DataFrame, cliente: str, data: str, valor: str,
              grupos=4, referencia=None) -> dict:
    """RFM + K-Means com estabilidade por bootstrap (ARI médio)."""
    _sklearn()
    from sklearn.cluster import KMeans
    from sklearn.metrics import adjusted_rand_score, silhouette_score
    from sklearn.preprocessing import StandardScaler

    if int(grupos) < 2:
        raise SemML("Segmentação precisa de pelo menos 2 grupos.")
    grupos = int(grupos)
    dados = df.copy()
    dados[data] = pd.to_datetime(dados[data], errors="coerce")
    dados = dados.dropna(subset=[cliente, data, valor])
    if not np.isfinite(pd.to_numeric(dados[valor], errors="coerce")).all():
        raise SemML("Segmentação com valor infinito/vazio: corrija a fonte antes.")
    ref = pd.Timestamp(referencia) if referencia else dados[data].max()
    if ref < dados[data].max():
        raise SemML("Data de referência anterior à última compra: recência "
                    "ficaria negativa. Use uma referência >= última data.")
    rfm = dados.groupby(cliente).agg(
        recencia=(data, lambda s: (ref - s.max()).days),
        frequencia=(data, "count"), monetario=(valor, "sum")).reset_index()
    if len(rfm) < grupos * 10:
        raise SemML(f"Só {len(rfm)} clientes: pouco para segmentar em {grupos} grupos.")
    bruto = np.log1p(rfm[["recencia", "frequencia", "monetario"]].clip(lower=0))
    if (bruto.nunique() <= 1).all():
        raise SemML("Todos os clientes são idênticos em recência/frequência/valor: "
                    "não há segmento para descobrir.")
    X = StandardScaler().fit_transform(bruto)
    km = KMeans(n_clusters=grupos, n_init=10, random_state=SEED).fit(X)
    rfm["grupo"] = km.labels_
    rng = np.random.default_rng(SEED)
    aris = []
    for _ in range(10):
        # bootstrap com teto: 100 mil clientes não viram O(n²)
        tamanho = min(int(len(X) * 0.8), 20_000)
        amostra = rng.choice(len(X), size=tamanho, replace=False)
        rotulos = KMeans(n_clusters=grupos, n_init=10,
                         random_state=SEED).fit_predict(X[amostra])
        aris.append(adjusted_rand_score(km.labels_[amostra], rotulos))
    resumo = (rfm.groupby("grupo")
              .agg(clientes=(cliente, "count"), recencia_media=("recencia", "mean"),
                   frequencia_media=("frequencia", "mean"),
                   monetario_medio=("monetario", "mean"),
                   monetario_total=("monetario", "sum"))
              .reset_index().sort_values("monetario_medio", ascending=False))
    total = float(resumo["monetario_total"].sum())
    resumo["participacao"] = (resumo["monetario_total"] / total
                              if total > 0 else np.nan)
    # silhueta é O(n²): amostra declarada acima de 5 mil clientes
    if len(X) > 5_000:
        idx_sil = rng.choice(len(X), size=5_000, replace=False)
        silhueta = float(silhouette_score(X[idx_sil], km.labels_[idx_sil]))
        silhueta_amostra = "silhueta em amostra de 5.000 clientes"
    else:
        silhueta = float(silhouette_score(X, km.labels_)) \
            if len(np.unique(km.labels_)) > 1 else 0.0
        silhueta_amostra = None
    return {"rfm": rfm, "resumo": resumo, "grupos": grupos,
            "silhueta": silhueta, "silhueta_amostra": silhueta_amostra,
            "estabilidade_ari": float(np.mean(aris))}


# ------------------------------------------------------- anomalias
def anomalias(serie: pd.Series, periodo=12, eventos=None, limiar_z=3.5) -> dict:
    """Anomalia = desvio robusto do esperado sazonal; evento conhecido não é anomalia.

    A taxa de falso alarme é medida no próprio histórico fora de eventos.
    """
    if not isinstance(periodo, int) or isinstance(periodo, bool) or periodo < 1:
        raise SemML("período sazonal precisa ser inteiro >= 1")
    if not np.isfinite(limiar_z) or limiar_z <= 0:
        raise SemML("limiar de anomalia precisa ser positivo")
    serie = serie.dropna().sort_index()
    if len(serie) <= periodo:
        raise SemML("série curta demais para anomalia sazonal: "
                    "precisa de mais pontos que o período")
    valores = serie.to_numpy(dtype=float)
    if not np.isfinite(valores).all():
        raise SemML("Série de anomalias com valor infinito: corrija a fonte antes.")
    datas = pd.DatetimeIndex(serie.index)
    eventos_set = {pd.Timestamp(e).normalize() for e in (eventos or [])}
    esperado = np.array([valores[i - periodo] if i >= periodo else np.median(valores[:i + 1])
                         for i in range(len(valores))], dtype=float)
    residuo = valores - esperado
    # piso de 1% do nível típico: série constante + pico dava z de bilhões
    mad = max(np.median(np.abs(residuo - np.median(residuo))),
              0.01 * np.median(np.abs(valores)), 1e-9)
    z = 0.6745 * (residuo - np.median(residuo)) / mad
    itens, falsos, avaliados = [], 0, 0
    for i, d in enumerate(datas):
        if i < periodo:
            continue
        avaliados += 1
        eh_evento = d.normalize() in eventos_set
        if abs(z[i]) >= limiar_z and not eh_evento:
            itens.append({"data": d, "valor": float(valores[i]),
                          "esperado": float(esperado[i]), "z": float(z[i]),
                          "leitura": "acima do esperado" if z[i] > 0 else "abaixo do esperado"})
            falsos += 1
    return {"itens": itens, "avaliados": avaliados,
            "taxa_alerta": falsos / avaliados if avaliados else 0.0,
            "eventos_ignorados": int(sum(
                1 for d in datas[periodo:] if d.normalize() in eventos_set)),
            "limiar_z": limiar_z}


# ------------------------------------------------------- texto / NPS
def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(texto).lower())
                   if not unicodedata.combining(c))


def analisar_texto(textos, dicionario: dict, rotulos=None) -> dict:
    """Temas e sentimento por dicionário declarativo auditável (sem API paga)."""
    def _termos(lista):
        # termo vazio casava com todo texto ("" está em qualquer string)
        return [t for t in (_sem_acento(p).strip() for p in lista or []) if t]
    pos, neg = _termos(dicionario.get("positivo")), _termos(dicionario.get("negativo"))
    temas_cfg = {t: _termos(palavras)
                 for t, palavras in (dicionario.get("temas") or {}).items()}
    negacoes = {"nao", "nunca", "nem", "sem", "jamais"}
    sentimentos, temas = [], Counter()
    rotulos_lista = list(rotulos) if rotulos is not None else None
    rotulos_validos, n_vazios = [], 0
    for i, texto in enumerate(textos):
        # comentário vazio não é texto neutro: fora da base, declarado.
        # Contar vazio como neutro diluía positivo/negativo (frente B).
        if texto is None or (not isinstance(texto, str) and pd.isna(texto)) \
                or not str(texto).strip():
            n_vazios += 1
            continue
        if rotulos_lista is not None and i < len(rotulos_lista):
            rotulos_validos.append(rotulos_lista[i])
        t = _sem_acento(texto)
        tokens = re.findall(r"\w+", t)
        contagem = Counter(tokens)

        def _conta(termos):
            total = 0
            for termo in termos:
                if " " in termo:  # expressão: busca textual rara
                    for m in re.finditer(
                            r"(?<!\w)" + re.escape(termo) + r"(?!\w)", t):
                        antes = t[:m.start()].split()[-3:]
                        total += -1 if negacoes & set(antes) else 1
                else:
                    for i, token in enumerate(tokens):
                        if token == termo:
                            antes = tokens[max(0, i - 3):i]
                            total += -1 if negacoes & set(antes) else 1
            return total

        pontos = _conta(pos) - _conta(neg)
        sentimentos.append("positivo" if pontos > 0 else
                           "negativo" if pontos < 0 else "neutro")
        for tema, palavras in temas_cfg.items():
            if any((p in contagem) if " " not in p else
                   re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", t)
                   for p in palavras):
                temas[tema] += 1
    resultado = {"n": len(sentimentos),
                 "n_vazios_excluidos": n_vazios,
                 "sentimento": dict(Counter(sentimentos)),
                 "temas": dict(temas.most_common())}
    if rotulos is not None:
        rotulos = [str(r).lower() for r in rotulos_validos]
        pares = list(zip(sentimentos, rotulos))
        acertos = sum(1 for a, b in pares if a == b)
        resultado["acuracia_rotulada"] = acertos / len(pares) if pares else None
        resultado["n_rotulados"] = len(pares)
    return resultado


# ------------------------------------------------------- monitoramento
def monitorar(previsto, realizado, mae_referencia=None, limiar_degradacao=1.5,
              referencia_distribuicao=None) -> dict:
    """Previsto x realizado: erro, degradação e drift (PSI).

    PSI compara a distribuição ATUAL do realizado com a de REFERÊNCIA
    (treino/backtest) quando declarada; sem referência, compara
    previsto×realizado e o rótulo diz isso — drift de verdade é
    treino×atual, não viés do modelo.
    """
    p = np.asarray(previsto, dtype=float)
    r = np.asarray(realizado, dtype=float)
    if len(p) != len(r) or len(p) == 0:
        raise SemML("Monitoramento precisa de previsto e realizado do mesmo tamanho.")
    if not (np.isfinite(p).all() and np.isfinite(r).all()):
        # NaN/infinito virava MAE NaN e leitura "dentro do esperado"
        raise SemML("Monitoramento com valor vazio ou infinito no previsto/realizado: "
                    "corrija a fonte antes de julgar o modelo.")
    m = metricas_regressao(r, p)
    referencia = np.asarray(referencia_distribuicao, dtype=float) \
        if referencia_distribuicao is not None else r
    atual_dist = r if referencia_distribuicao is not None else p
    cortes = np.unique(np.quantile(referencia, np.linspace(0, 1, 11)))
    psi = 0.0
    if len(cortes) > 2:
        esperado = np.histogram(referencia, bins=cortes)[0] / len(referencia)
        atual = np.histogram(atual_dist, bins=cortes)[0] / len(atual_dist)
        esperado = np.clip(esperado, 1e-4, None); atual = np.clip(atual, 1e-4, None)
        psi = float(np.sum((atual - esperado) * np.log(atual / esperado)))
    if mae_referencia is not None and not np.isfinite(float(mae_referencia)):
        raise SemML("MAE de referência inválido (vazio/infinito).")
    if mae_referencia is not None and float(mae_referencia) < 0:
        raise SemML("MAE de referência não pode ser negativo.")
    if not np.isfinite(limiar_degradacao) or limiar_degradacao <= 0:
        raise SemML("limiar de degradação precisa ser positivo.")
    degradou = bool(mae_referencia is not None
                    and m["mae"] > float(mae_referencia) * limiar_degradacao)
    return {**m, "psi": psi,
            "psi_base": ("referência (treino) × atual"
                         if referencia_distribuicao is not None
                         else "previsto × realizado (sem referência de treino)"),
            "degradou": degradou,
            "retreinar": bool(degradou or psi > 0.25),
            "leitura": ("Erro muito acima do backtest ou distribuição mudou: retreinar "
                        "e revalidar antes de continuar usando."
                        if degradou or psi > 0.25 else
                        "Erro dentro do esperado do backtest; seguir monitorando.")}


# ------------------------------------------------------- cartão do modelo
def cartao_modelo(nome, tarefa, dados_treino, features, erro_backtest,
                  aprovado, serve_para, nao_serve_para, premissas,
                  referencia=False) -> dict:
    return {
        "Modelo": nome, "Tarefa": tarefa, "Dados de treino": dados_treino,
        "Variáveis usadas": ", ".join(features) if features else "histórico da própria série",
        "Erro no backtest": erro_backtest,
        "Aprovado (bateu o baseline)": (
            "sim" if aprovado else
            "referência simples publicada (nenhum modelo passou no "
            "critério de aprovação contra o baseline; não é previsão "
            "validada)" if referencia else
            "NÃO — não publicar como previsão"),
        "Serve para": serve_para, "Não serve para": nao_serve_para,
        "Premissas": premissas, "Semente": SEED, "Protocolo": VERSAO_PROTOCOLO,
    }


# ------------------------------------------------------- orquestração
def _tabela(contexto, nome):
    for origem in ("fatos", "silver"):
        if nome and nome in (contexto.get(origem) or {}):
            return contexto[origem][nome]
    return None


def _coluna_data(df, declarada):
    """A coluna de data declarada pode virar 'data' no fato publicado.

    O modelo fato/dimensões renomeia a data do fato para 'data'; a
    configuração de ML declara o nome original da fonte. Aceita os dois,
    sem adivinhar: só cai para 'data' quando ela existe de fato.
    """
    if declarada in df.columns:
        return declarada
    if "data" in df.columns:
        return "data"
    raise SemML(f"Coluna de data '{declarada}' não encontrada na tabela "
                f"(colunas: {', '.join(map(str, df.columns))}).")


def _coluna_numerica(df, coluna, rotulo):
    """Série numérica da coluna declarada, ou recusa NOMEADA.

    Coluna mascarada por privacidade (salario_* vira texto '1***' no
    publicado) quebrava com ValueError cru exposto na aba 12 (A2). ML
    não lê valor mascarado nem inventa número: declara a ausência.
    """
    original = df[coluna]
    numerica = pd.to_numeric(original, errors="coerce")
    preenchidos = original.notna() & (original.astype(str).str.strip() != "")
    if preenchidos.any() and numerica[preenchidos].isna().all():
        mascarada = original[preenchidos].astype(str).str.contains(
            r"\*\*\*", regex=True).any()
        raise SemML(
            f"coluna '{coluna}' está mascarada por privacidade (LGPD) no "
            "publicado: o ML não lê valor individual mascarado. Declare "
            "uma coluna agregada/não pessoal para esta análise."
            if mascarada else
            f"coluna '{coluna}' de {rotulo} não é numérica no publicado: "
            "corrija a declaração/fonte antes de rodar o ML.")
    return numerica


def executar(contexto: dict) -> dict:
    """Roda os blocos declarados em projeto.ml e devolve as seções do relatório."""
    cfg_ml = contexto["projeto"].get("ml") or {}
    secoes: dict = {"cartoes": [], "resumo_executivo": None}
    erros = []

    cfg_serie = cfg_ml.get("serie")
    if cfg_serie:
        try:
            df = _tabela(contexto, cfg_serie.get("tabela"))
            if df is None:
                raise SemML(f"Tabela da série '{cfg_serie.get('tabela')}' não encontrada.")
            col_valor = cfg_serie["valor"]
            if col_valor not in df.columns:
                raise SemML(f"Coluna de valor '{col_valor}' não encontrada na tabela.")
            col_data = _coluna_data(df, cfg_serie["data"])
            tmp = df[[col_data, col_valor]].copy()
            tmp[col_valor] = _coluna_numerica(tmp, col_valor, "série")
            tmp[col_data] = pd.to_datetime(tmp[col_data], errors="coerce")
            tmp = tmp.dropna()
            freq = _frequencia(cfg_serie.get("frequencia", "MS"))
            agg = cfg_serie.get("agregacao", "soma")
            agrupada = tmp.set_index(col_data)[col_valor].groupby(
                pd.Grouper(freq=freq))
            # mês sem linha é buraco (vazio), não venda zero inventada
            serie = (agrupada.sum(min_count=1) if agg == "soma"
                     else agrupada.mean())
            resultado = prever_serie(
                serie, horizonte=int(cfg_serie.get("horizonte", 6)),
                periodo=int(cfg_serie.get("periodo", 12)),
                eventos=cfg_serie.get("eventos"), frequencia=freq)
            bt = resultado["backtest"]
            secoes["serie"] = resultado
            mae = bt["resultados"][bt["escolhido"]]["mae"]
            secoes["cartoes"].append(cartao_modelo(
                bt["escolhido"], f"prever {col_valor} ({agg} por período)",
                f"{len(serie)} períodos, {serie.index.min():%m/%Y} a {serie.index.max():%m/%Y}",
                ["lags, médias móveis, calendário e eventos declarados"],
                f"MAE {mae:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + f" em {bt['janelas']} janelas de backtest temporal",
                bt["aprovado"],
                "planejar o próximo horizonte com faixa de incerteza",
                "decisão automática sem revisão humana; horizontes longos sem revalidar",
                "padrão histórico (tendência/sazonalidade) se mantém; eventos futuros declarados",
                referencia=not bt["aprovado"]))
            if bt["aprovado"]:
                prox = resultado["previsoes"][0]
                secoes["resumo_executivo"] = (
                    f"Previsão validada ({bt['escolhido']}): próximo período "
                    f"{prox['previsao']:,.0f} (faixa 80%: {prox['min80']:,.0f} a "
                    f"{prox['max80']:,.0f}); bateu o baseline no backtest.")
            else:
                secoes["resumo_executivo"] = (
                    "Nenhum modelo passou no critério de aprovação contra o "
                    "baseline no backtest (errar pelo menos 5% menos e vencer "
                    "na maioria das janelas da metade de aprovação): a "
                    "previsão publicada "
                    f"é a referência simples ({bt['escolhido']}), sem fingir precisão.")
        except SemML as erro:
            erros.append(f"Série temporal: {erro}")

    cfg_clf = cfg_ml.get("classificacao") or (
        {"alvo": cfg_ml["alvo"], "tabela": cfg_ml.get("tabela"),
         "ignorar": cfg_ml.get("ignorar")} if cfg_ml.get("alvo") else None)
    if cfg_clf and cfg_clf.get("alvo"):
        try:
            df = _tabela(contexto, cfg_clf.get("tabela"))
            if df is None:
                for origem in ("fatos", "silver"):
                    for nome_tab, cand in (contexto.get(origem) or {}).items():
                        if cfg_clf["alvo"] in cand.columns:
                            df, cfg_clf = cand, {**cfg_clf, "tabela": nome_tab}
                            break
                    if df is not None:
                        break
            if df is None or cfg_clf["alvo"] not in df.columns:
                raise SemML(f"Alvo '{cfg_clf['alvo']}' não encontrado.")
            ignorar = set(cfg_clf.get("ignorar") or [])
            if cfg_clf.get("features"):
                features = [c for c in cfg_clf["features"] if c in df.columns]
                resultado = classificar(
                    df, cfg_clf["alvo"], features,
                    coluna_data=cfg_clf.get("data"),
                    limiar=float(cfg_clf.get("limiar", 0.5)),
                    custo_fp=float(cfg_clf.get("custo_fp", 1.0)),
                    custo_fn=float(cfg_clf.get("custo_fn", 1.0)),
                    classe_positiva=cfg_clf.get("classe_positiva"),
                    features_confirmadas=True)
                secoes["classificacao"] = {**resultado, "alvo": cfg_clf["alvo"],
                                           "features": features}
                m = resultado["resultados"][resultado["melhor_modelo"]]
                secoes["cartoes"].append(cartao_modelo(
                    resultado["melhor_modelo"],
                    f"classificar {cfg_clf['alvo']} = {resultado['classe_positiva']}",
                    f"{len(df)} linhas; {resultado['como_testou']}", features,
                    f"AUC {m['auc']:.3f}, F1 {m['f1']:.3f} fora da amostra",
                    resultado["aprovado"],
                    "priorizar casos por probabilidade, com limiar pelo custo declarado",
                    "decisão automática sobre pessoas sem revisão; provar causa",
                    "distribuição futura parecida com a do histórico validado"))
                raise _BlocoPronto
            colunas_data = [c for c in df.columns
                            if pd.api.types.is_datetime64_any_dtype(df[c])]
            if colunas_data and not cfg_clf.get("data"):
                raise SemML(
                    f"Há coluna de data ({colunas_data[0]}) sem declaração "
                    "em ml.classificacao.data: sem ela a validação "
                    "embaralha passado e futuro. Declare a data.")
            features = []
            for c in df.columns:
                if c == cfg_clf["alvo"] or c in ignorar:
                    continue
                low = c.lower()
                if low.startswith(("sk_", "id_", "_")) or low in (
                        "email", "cpf", "telefone", "nome"):
                    continue
                if pd.api.types.is_datetime64_any_dtype(df[c]):
                    continue
                if df[c].nunique(dropna=True) <= 1:
                    continue
                features.append(c)
            resultado = classificar(
                df, cfg_clf["alvo"], features,
                coluna_data=cfg_clf.get("data"),
                limiar=float(cfg_clf.get("limiar", 0.5)),
                custo_fp=float(cfg_clf.get("custo_fp", 1.0)),
                custo_fn=float(cfg_clf.get("custo_fn", 1.0)),
                classe_positiva=cfg_clf.get("classe_positiva"),
                features_confirmadas=False)
            secoes["classificacao"] = {**resultado, "alvo": cfg_clf["alvo"],
                                       "features": features}
            m = resultado["resultados"][resultado["melhor_modelo"]]
            secoes["cartoes"].append(cartao_modelo(
                resultado["melhor_modelo"],
                f"classificar {cfg_clf['alvo']} = {resultado['classe_positiva']}",
                f"{len(df)} linhas; {resultado['como_testou']}", features,
                f"AUC {m['auc']:.3f}, F1 {m['f1']:.3f} fora da amostra",
                resultado["aprovado"],
                "priorizar casos por probabilidade, com limiar pelo custo declarado",
                "decisão automática sobre pessoas sem revisão; provar causa",
                "distribuição futura parecida com a do histórico validado"))
        except _BlocoPronto:
            pass
        except SemML as erro:
            erros.append(f"Classificação: {erro}")

    cfg_seg = cfg_ml.get("segmentacao")
    if cfg_seg:
        try:
            df = _tabela(contexto, cfg_seg.get("tabela"))
            if df is None:
                raise SemML(f"Tabela da segmentação '{cfg_seg.get('tabela')}' não encontrada.")
            secoes["segmentacao"] = segmentar(
                df, cfg_seg["cliente"], _coluna_data(df, cfg_seg["data"]),
                cfg_seg["valor"],
                grupos=int(cfg_seg.get("grupos", 4)))
        except SemML as erro:
            erros.append(f"Segmentação: {erro}")

    cfg_anom = cfg_ml.get("anomalias")
    if cfg_anom:
        try:
            df = _tabela(contexto, cfg_anom.get("tabela"))
            if df is None:
                raise SemML(f"Tabela de anomalias '{cfg_anom.get('tabela')}' não encontrada.")
            col_data_anom = _coluna_data(df, cfg_anom["data"])
            tmp = df[[col_data_anom, cfg_anom["valor"]]].copy()
            tmp[cfg_anom["valor"]] = _coluna_numerica(
                tmp, cfg_anom["valor"], "anomalias")
            tmp[col_data_anom] = pd.to_datetime(tmp[col_data_anom], errors="coerce")
            serie = (tmp.dropna().set_index(col_data_anom)[cfg_anom["valor"]]
                     .groupby(pd.Grouper(freq=_frequencia(cfg_anom.get("frequencia", "MS"))))
                     .sum(min_count=1).dropna())
            secoes["anomalias"] = anomalias(
                serie, periodo=int(cfg_anom.get("periodo", 12)),
                eventos=cfg_anom.get("eventos"))
        except SemML as erro:
            erros.append(f"Anomalias: {erro}")

    cfg_texto = cfg_ml.get("texto")
    if cfg_texto:
        try:
            df = _tabela(contexto, cfg_texto.get("tabela"))
            if df is None or cfg_texto["coluna"] not in df.columns:
                raise SemML("Coluna de texto declarada não encontrada.")
            rotulos = df[cfg_texto["rotulo"]] if cfg_texto.get("rotulo") in df else None
            secoes["texto"] = analisar_texto(
                df[cfg_texto["coluna"]].fillna("").astype(str),
                cfg_texto.get("dicionario") or {}, rotulos=rotulos)
        except SemML as erro:
            erros.append(f"Texto/NPS: {erro}")

    cfg_mon = cfg_ml.get("monitoramento")
    if cfg_mon:
        try:
            df = _tabela(contexto, cfg_mon.get("tabela"))
            if df is None:
                raise SemML("Tabela de monitoramento não encontrada.")
            dados = df.dropna(subset=[cfg_mon["previsto"], cfg_mon["realizado"]])
            mae_ref = cfg_mon.get("mae_referencia")
            if mae_ref is None and "serie" in secoes:
                bt_mon = secoes["serie"]["backtest"]
                mae_ref = bt_mon["resultados"][bt_mon["escolhido"]]["mae"]
            secoes["monitoramento"] = monitorar(
                dados[cfg_mon["previsto"]], dados[cfg_mon["realizado"]],
                mae_referencia=mae_ref)
        except SemML as erro:
            erros.append(f"Monitoramento: {erro}")

    secoes["erros"] = erros
    secoes["deep_learning"] = (
        "Rede neural (MLP) entra como candidata quando há histórico/volume "
        "suficiente e só é escolhida se vencer no backtest. Em dado tabular "
        "pequeno ela costuma perder para gradient boosting e custa mais para "
        "explicar; deep learning pesado (transformers etc.) só se justifica com "
        "volume de texto/imagem/série longa que este projeto ainda não declarou.")
    if not any(k in secoes for k in
               ("serie", "classificacao", "segmentacao", "anomalias", "texto",
                "monitoramento")):
        raise SemML("; ".join(erros) or
                    "Declare ao menos um bloco em ml: serie, classificacao/alvo, "
                    "segmentacao, anomalias, texto ou monitoramento.")
    return secoes
