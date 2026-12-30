"""Registro de modelos (model registry): o panorama de todos os testes de ML.

Três camadas, como pedido:
1. Panorama humano — seção "Panorama dos Modelos" na aba 12 do relatório
   completo e aba própria no relatório de governança: todos os modelos
   testados, status (aprovado/barrado/monitorando/degradado), erro no
   backtest contra o baseline, quando treinou, com que dado, próxima revisão.
2. Registro por execução legível por máquina e versionável —
   ``datalake/5_controle/registro_modelos.jsonl``: uma linha JSON por
   experimento (modelo, hiperparâmetros, semente, variáveis, janelas de
   backtest, métricas por janela e agregadas, baseline, decisão e motivo,
   cartão do modelo, hash dos dados e da configuração). Só acrescenta:
   o passado nunca é sobrescrito.
3. Monitoramento no mesmo arquivo: previsto x realizado, erro ao longo do
   tempo, alertas de degradação e retreinos — o panorama mostra a evolução.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from motor_lake.machine_learning import SEED, VERSAO_PROTOCOLO

NOME_ARQUIVO = "registro_modelos.jsonl"
# formato do registro; leitor normaliza o antigo (sem tipo_registro,
# 'executado_em', métrica em texto) em memória, sem reescrever o
# JSONL — antes, experimento antigo sumia do panorama (e derrubava a
# leitura com KeyError quando era o único registro)
VERSAO_FORMATO_REGISTRO = 1
HIPERPARAMETROS = {
    "Regressão linear (tendência + sazonalidade + lags)": "Ridge alpha=1.0, variáveis padronizadas",
    "Regressão logística": "LogisticRegression max_iter=1000, variáveis padronizadas/one-hot",
    "Floresta aleatória": "RandomForest 150 árvores",
    "Gradient Boosting": "HistGradientBoosting (padrões do scikit-learn)",
    "Rede neural (MLP)": "MLP 1 camada oculta (16), early stopping, alvo padronizado",
}


def _hash_json(obj) -> str:
    texto = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


def _hash_tabela(df) -> str:
    if df is None or not len(df):
        return ""
    return hashlib.sha256(
        pd.util.hash_pandas_object(df, index=True).to_numpy().tobytes()
    ).hexdigest()[:16]


def caminho_registro(caminho_relatorio, contexto=None) -> Path:
    """Onde o registro mora: 5_controle/ do datalake (ou ao lado, fora dele)."""
    if contexto and contexto.get("registro_modelos"):
        return Path(contexto["registro_modelos"])
    caminho = Path(caminho_relatorio)
    partes = caminho.parts
    if "3_gold" in partes:
        i = partes.index("3_gold")
        return Path(*partes[:i]) / "5_controle" / NOME_ARQUIVO
    return caminho.parent / "5_controle" / NOME_ARQUIVO


def montar_experimentos(secoes: dict, contexto: dict) -> list[dict]:
    """Uma linha de registro por modelo testado nesta execução (+ monitoramento)."""
    agora = datetime.now(timezone.utc)
    projeto = contexto.get("nome", "")
    cfg_ml = (contexto.get("projeto") or {}).get("ml") or {}
    hash_cfg = _hash_json(cfg_ml)
    revisao_dias = int(cfg_ml.get("revisao_dias", 30))
    base = {"versao_formato": VERSAO_FORMATO_REGISTRO,
            "projeto": projeto, "executado_em_utc": agora.isoformat(),
            "seed": SEED, "protocolo": VERSAO_PROTOCOLO,
            "hash_configuracao": hash_cfg,
            "proxima_revisao": (agora + timedelta(days=revisao_dias)).date().isoformat()}
    registros = []

    serie = secoes.get("serie")
    if serie:
        bt = serie["backtest"]
        hist = serie["historico"]
        hash_dados = _hash_json([str(d) for d in hist.index] +
                                [round(float(v), 6) for v in hist.values])
        mae_base = bt["resultados"][bt["melhor_baseline"]]["mae"]
        for nome, v in bt["resultados"].items():
            aprovado = nome == bt["escolhido"] and bt["aprovado"]
            # "barrado" só para quem de fato não errou menos que a conta
            # simples; modelo/baseline alternativo com erro menor que a
            # referência é "não escolhido" — rotular de barrado contradizia
            # os números publicados (frente B: floresta 41.852 e sazonal
            # 56.414 < média histórica 77.873 constavam barrados)
            if aprovado:
                decisao = "aprovado"
                motivo = ("bateu o baseline com margem e na maioria "
                          "das janelas")
            elif nome == bt["escolhido"]:
                decisao = "referencia_publicada"
                motivo = ("nenhum modelo passou no critério de aprovação "
                          "(errar pelo menos 5% menos que a conta simples "
                          "e vencer na maioria das janelas da metade de "
                          "aprovação); publica-se a referência simples")
            elif v["tipo"] == "baseline":
                decisao = "nao_escolhido"
                motivo = ("conta simples alternativa; a referência de "
                          f"comparação é '{bt['melhor_baseline']}' "
                          "(escolhida na metade de seleção do teste)")
            elif nome == bt.get("melhor_modelo"):
                decisao = "nao_escolhido" if v["mae"] < mae_base else "barrado"
                motivo = ("errou menos que a conta simples no conjunto "
                          "das janelas, mas não passou no critério de "
                          "aprovação (margem de 5% e maioria das janelas "
                          "da metade de aprovação)"
                          if v["mae"] < mae_base else
                          "não errou menos que a conta simples com a "
                          "margem exigida no critério de aprovação")
            else:
                decisao = "nao_escolhido" if v["mae"] < mae_base else "barrado"
                motivo = ("não foi o modelo de menor erro na metade de "
                          "seleção do teste; só um modelo é publicado "
                          "por tarefa"
                          + (" (mesmo errando menos que a conta simples "
                             "no conjunto das janelas)"
                             if v["mae"] < mae_base else
                             " e não errou menos que a conta simples"))
            registros.append({**base, "tipo_registro": "experimento",
                "tarefa": "previsao_serie_temporal", "modelo": nome,
                "familia": v["tipo"],
                "hiperparametros": HIPERPARAMETROS.get(nome, "baseline sem ajuste"),
                "variaveis": ["lags", "medias_moveis", "calendario", "eventos_declarados"],
                "dados": {"periodos": int(len(hist)),
                          "inicio": str(hist.index.min()), "fim": str(hist.index.max()),
                          "hash": hash_dados},
                "backtest": {"janelas": bt["janelas"], "periodo_sazonal": bt["periodo"],
                             "por_janela": [{"data": str(d), "real": float(r),
                                             "previsto": float(p)}
                                            for d, r, p in zip(v["datas"], v["reais"],
                                                               v["previstos"])]},
                "metricas": {k: v[k] for k in ("mae", "rmse", "mape", "smape", "vies", "n")},
                "baseline_referencia": bt["melhor_baseline"],
                "mae_baseline": mae_base,
                "decisao": decisao,
                "motivo": motivo,
                "faixa_incerteza": bt["faixa"] if nome == bt["escolhido"] else None,
                "cartao": next((c for c in secoes.get("cartoes", [])
                                if c["Modelo"] == nome), None)})

    clf = secoes.get("classificacao")
    if clf:
        # hash dos DADOS (features+alvo da tabela), não só dos nomes
        cfg_clf = cfg_ml.get("classificacao") or {}
        df_clf = None
        for origem in ("fatos", "silver"):
            if cfg_clf.get("tabela") in (contexto.get(origem) or {}):
                df_clf = contexto[origem][cfg_clf["tabela"]]
                break
        if df_clf is None:
            for origem in ("fatos", "silver"):
                for cand in (contexto.get(origem) or {}).values():
                    if clf["alvo"] in cand.columns:
                        df_clf = cand
                        break
        colunas_hash = [c for c in clf["features"] + [clf["alvo"]]
                        if df_clf is not None and c in df_clf.columns]
        hash_dados_clf = _hash_tabela(df_clf[colunas_hash]) \
            if colunas_hash else _hash_json(clf["features"])
        for nome, v in clf["resultados"].items():
            aprovado = nome == clf["melhor_modelo"] and clf["aprovado"]
            registros.append({**base, "tipo_registro": "experimento",
                "tarefa": f"classificacao:{clf['alvo']}={clf['classe_positiva']}",
                "modelo": nome, "familia": v["tipo"],
                "hiperparametros": HIPERPARAMETROS.get(nome, "baseline sem ajuste"),
                "variaveis": clf["features"],
                "dados": {"linhas_teste": v["n"], "hash": hash_dados_clf},
                "backtest": {"metodo": clf["como_testou"]},
                "metricas": {k: v[k] for k in
                             ("auc", "precisao", "revocacao", "f1", "brier", "matriz", "n")},
                "baseline_referencia": "Baseline: classe mais comum",
                "decisao": ("aprovado" if aprovado else
                            "barrado" if nome == clf["melhor_modelo"]
                            else "nao_escolhido"),
                "motivo": ("superou o baseline em AUC e F1 fora da amostra" if aprovado
                           else "não superou a conta simples com a margem "
                                "exigida no teste fora da amostra"
                           if nome == clf["melhor_modelo"] else
                           "não foi o modelo de melhor desempenho no teste "
                           "fora da amostra; só um modelo é publicado "
                           "por tarefa"),
                "limiar_sugerido": clf["limiar_sugerido"] if aprovado else None,
                "calibracao": clf["calibracao"] if aprovado else None,
                "cartao": next((c for c in secoes.get("cartoes", [])
                                if c["Modelo"] == nome), None)})

    for chave, tarefa in (("segmentacao", "segmentacao_rfm"),
                          ("anomalias", "deteccao_anomalias"),
                          ("texto", "texto_nps")):
        if secoes.get(chave):
            dados = secoes[chave]
            metricas = {k: dados[k] for k in
                        ("silhueta", "estabilidade_ari", "taxa_alerta",
                         "acuracia_rotulada", "n") if k in dados}
            registros.append({**base, "tipo_registro": "experimento", "tarefa": tarefa,
                              "modelo": chave, "familia": "analise",
                              "hiperparametros": "configuração declarada no YAML",
                              "variaveis": [], "dados": {}, "backtest": {},
                              "metricas": metricas, "decisao": "registrado",
                              "motivo": "análise descritiva validada, sem previsão publicada"})

    mon = secoes.get("monitoramento")
    if mon:
        registros.append({**base, "tipo_registro": "monitoramento",
                          "tarefa": "previsto_x_realizado", "modelo": "modelo_em_uso",
                          "metricas": {k: mon[k] for k in
                                       ("mae", "rmse", "mape", "smape", "vies", "n", "psi")},
                          "decisao": "degradado_retreinar" if mon["retreinar"] else "monitorando",
                          "motivo": mon["leitura"]})
    return registros


def gravar_registro(caminho, registros: list[dict]) -> Path:
    """Acrescenta ao JSONL. Nunca sobrescreve o passado.

    Reexecução idêntica (mesmo projeto/tarefa/modelo/hash de dados e
    config/decisão/métricas) não duplica: gerar relatório de novo não
    é experimento novo.
    """
    existentes = set()
    if Path(caminho).exists():
        for r in ler_registro(caminho):
            existentes.add(_chave_registro(r))
    registros = [r for r in registros
                 if _chave_registro(r) not in existentes]
    if not registros:
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        Path(caminho).touch(exist_ok=True)
        return Path(caminho)
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    prefixo = ""
    if caminho.exists() and caminho.stat().st_size:
        with caminho.open("rb") as arquivo:
            arquivo.seek(-1, 2)
            prefixo = "" if arquivo.read() == b"\n" else "\n"
    with caminho.open("a", encoding="utf-8") as arquivo:
        for i, registro in enumerate(registros):
            arquivo.write((prefixo if i == 0 else "")
                          + json.dumps(registro, ensure_ascii=False,
                                       default=str) + "\n")
    return caminho


def _normalizar_registro(registro) -> dict | None:
    """Experimento de formato antigo -> formato atual, só em memória."""
    if not isinstance(registro, dict):
        return None
    metricas = registro.get("metricas")
    if isinstance(metricas, dict):
        convertidas = {}
        for chave, valor in metricas.items():
            if isinstance(valor, str):
                try:
                    valor = float(valor.replace(",", "."))
                except ValueError:
                    pass
            convertidas[chave] = valor
        metricas = convertidas
    return {**registro,
            "versao_formato": registro.get("versao_formato", 0),
            # antigo não tinha tipo: experimento é o que tem modelo/tarefa
            "tipo_registro": registro.get("tipo_registro")
            or ("experimento" if registro.get("modelo")
                or registro.get("tarefa") else None),
            "executado_em_utc": registro.get("executado_em_utc")
            or registro.get("executado_em") or registro.get("quando"),
            "metricas": metricas if isinstance(metricas, dict) else {},
            "dados": registro.get("dados")
            if isinstance(registro.get("dados"), dict) else {}}


def _chave_registro(r: dict):
    return (r.get("projeto"), r.get("tipo_registro"), r.get("tarefa"),
            r.get("modelo"), (r.get("dados") or {}).get("hash"),
            r.get("hash_configuracao"), r.get("decisao"),
            _hash_json(r.get("metricas") or {}))


def ler_registro(caminho) -> list[dict]:
    caminho = Path(caminho)
    if not caminho.exists():
        return []
    registros = []
    with caminho.open(encoding="utf-8", errors="replace") as arquivo:
        for linha in arquivo:  # streaming: registro grande não vai inteiro p/ RAM
            linha = linha.strip()
            if linha:
                try:
                    normalizado = _normalizar_registro(json.loads(linha))
                except json.JSONDecodeError:
                    continue  # linha corrompida não derruba o panorama
                if normalizado is not None:
                    registros.append(normalizado)
    return registros


def panorama(registros: list[dict], projeto: str | None = None) -> pd.DataFrame:
    """Visão humana: última situação de cada modelo/tarefa + evolução do erro."""
    if projeto:
        registros = [r for r in registros if r.get("projeto") == projeto]
    if not registros:
        return pd.DataFrame()
    monitoramentos = [r for r in registros if r.get("tipo_registro") == "monitoramento"]
    status_monitor = ("degradado — retreinar" if monitoramentos and
                      monitoramentos[-1].get("decisao") == "degradado_retreinar"
                      else "monitorando" if monitoramentos else None)
    ultimos: dict[tuple, dict] = {}
    contagem: dict[tuple, int] = {}
    # situação atual é a mais recente pela data, não a última do arquivo
    for r in sorted(registros,
                    key=lambda x: str(x.get("executado_em_utc") or "")):
        if r.get("tipo_registro") != "experimento":
            continue
        chave = (r.get("tarefa"), r.get("modelo"))
        ultimos[chave] = r
        contagem[chave] = contagem.get(chave, 0) + 1
    linhas = []
    for (tarefa, modelo), r in ultimos.items():
        metricas = r.get("metricas") or {}
        erro = metricas.get("mae")
        if not isinstance(erro, (int, float)) or isinstance(erro, bool):
            erro = None
        erro_txt = (("MAE " + f"{erro:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")) if erro is not None else
                    f"AUC {metricas['auc']:.3f}" if metricas.get("auc") is not None else "—")
        base = r.get("mae_baseline")
        status = {"aprovado": "✅ aprovado", "barrado": "⛔ barrado",
                  "nao_escolhido": "não escolhido nesta rodada",
                  "referencia_publicada": "⚠️ referência simples publicada",
                  "registrado": "registrado"}.get(r.get("decisao"), r.get("decisao"))
        if r.get("decisao") == "aprovado" and status_monitor:
            status = f"✅ aprovado · {status_monitor}"
        linhas.append({
            "Tarefa": tarefa, "Modelo": modelo, "Status": status,
            "Erro no backtest": erro_txt,
            "Baseline (MAE)": round(base, 2) if base is not None else "—",
            "Treinou/testou em": str(r.get("executado_em_utc", ""))[:10],
            "Com que dado": (f"{r['dados'].get('periodos')} períodos"
                             if (r.get("dados") or {}).get("periodos") else
                             f"{r['dados'].get('linhas_teste')} linhas de teste"
                             if (r.get("dados") or {}).get("linhas_teste") else "—"),
            "Execuções registradas": contagem[(tarefa, modelo)],
            "Próxima revisão": r.get("proxima_revisao"),
            "Motivo da decisão": r.get("motivo"),
        })
    if not linhas:
        return pd.DataFrame()
    return pd.DataFrame(linhas).sort_values(["Tarefa", "Status", "Modelo"],
                                            ascending=[True, True, True]).reset_index(drop=True)


def _slug(texto) -> str:
    import re
    import unicodedata
    limpo = "".join(c for c in unicodedata.normalize("NFKD", str(texto).lower())
                    if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", limpo).strip("-")[:60]


def escrever_cartoes_md(caminho_registro, registros: list[dict]) -> list[Path]:
    """Cartão de identidade de cada modelo aprovado em Markdown (VS Code/GitHub).

    Fica em ``5_controle/modelos/``, ao lado do registro JSONL, fácil de ler
    e versionar. Um arquivo por modelo aprovado + índice do panorama.
    """
    pasta = Path(caminho_registro).parent / "modelos"
    pasta.mkdir(parents=True, exist_ok=True)
    escritos = []
    aprovados = [r for r in registros
                 if r.get("decisao") in ("aprovado", "referencia_publicada")]
    for r in aprovados:
        nome = f"{_slug(r.get('projeto'))}_{_slug(r.get('tarefa'))}_{_slug(r.get('modelo'))}.md"
        cartao = r.get("cartao") or {}
        linhas = [f"# Cartão do modelo — {r.get('modelo')}", "",
                  f"- **Projeto:** {r.get('projeto')}",
                  f"- **Tarefa:** {r.get('tarefa')}",
                  f"- **Status:** {'✅ aprovado (bateu o baseline no backtest)' if r.get('decisao') == 'aprovado' else '⚠️ referência simples publicada (nenhum modelo passou no critério de aprovação contra o baseline)'}",
                  f"- **Treinou/testou em:** {str(r.get('executado_em_utc', ''))[:10]}",
                  f"- **Próxima revisão:** {r.get('proxima_revisao')}",
                  f"- **Motivo da aprovação:** {r.get('motivo')}", ""]
        for chave, valor in cartao.items():
            linhas.append(f"- **{chave}:** {valor}")
        linhas += ["", "## Métricas do backtest", ""]
        for chave, valor in (r.get("metricas") or {}).items():
            linhas.append(f"- **{chave}:** {valor}")
        linhas += ["", f"Registro completo do experimento: `{NOME_ARQUIVO}` "
                   "(uma linha JSON por experimento, histórico acumulativo).", ""]
        destino = pasta / nome
        destino.write_text("\n".join(linhas), encoding="utf-8")
        escritos.append(destino)
    # índice do panorama em Markdown, regenerado a partir do histórico completo
    historico = ler_registro(caminho_registro)
    tabela = panorama(historico)
    indice = pasta / "panorama_modelos.md"
    conteudo = ["# Panorama dos Modelos", "",
                "Todos os modelos testados, última situação de cada um. "
                f"Detalhe auditável em `../{NOME_ARQUIVO}`.", ""]
    if len(tabela):
        colunas = list(tabela.columns)
        conteudo.append("| " + " | ".join(colunas) + " |")
        conteudo.append("|" + "---|" * len(colunas))
        for _, linha_t in tabela.iterrows():
            conteudo.append("| " + " | ".join(
                str(linha_t[c]).replace("|", "/") for c in colunas) + " |")
    else:
        conteudo.append("Nenhum modelo registrado ainda.")
    indice.write_text("\n".join(conteudo) + "\n", encoding="utf-8")
    escritos.append(indice)
    return escritos
