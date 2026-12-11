"""Adaptador fonte (SQL/Mongo) -> relatório completo da esteira de planilhas.

Lê as tabelas declaradas pelo conector (``motor/fontes.py``), monta o mesmo
contexto que a esteira de arquivos monta e chama o MESMO
``escrever_relatorio_completo``: Visão Executiva com score e melhor caminho,
Dashboard colorido, Indicadores, Tendências, Segmentos/Rankings,
Cruzamentos/Distribuição, Análise Descritiva, Descobertas e Soluções,
Tomada de Decisão, Qualidade e Confiança, Glossário e Preditiva quando
declarada. Nada de motor duplicado: melhoria no relatório vale para
planilha e para qualquer fonte ao mesmo tempo.

Uso:
    python -m motor.relatorio_fonte --fonte minha_fonte [--saida pasta]

A fonte é declarada na seção ``fontes`` de ``config/bancos.yaml``; a
credencial fica só no ``.env`` (``conexao_env``).
"""
from __future__ import annotations

import argparse
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
import yaml

from motor.fontes import ErroFonte, ler_fonte, tabelas_declaradas, tipo_normalizado
from motor_lake.privacidade import colunas_sensiveis, mascarar_tabelas
from motor_lake.relatorio_completo import escrever_relatorio_completo, escrever_relatorio_erros

_ROTULO_TIPO = {"postgresql": "PostgreSQL", "mysql": "MySQL", "sqlite": "SQLite",
                "mongodb": "MongoDB", "databricks": "Databricks"}
# nome de PRODUTO/categoria não é dado pessoal: só nome de pessoa mascara
_PESSOAL = re.compile(
    r"(cpf|email|e_mail|telefone|celular|endereco|^nome$|nome_cliente|"
    r"nome_colaborador|nome_funcionario|nome_pessoa)", re.IGNORECASE)


def _lista(valor) -> list:
    if valor is None:
        return []
    return list(valor) if isinstance(valor, (list, tuple)) else [valor]


def _eh_data(serie: pd.Series) -> bool:
    return pd.api.types.is_datetime64_any_dtype(serie)


def _converter_datas(df: pd.DataFrame, regra: dict) -> pd.DataFrame:
    df = df.copy()
    candidatas = _lista(regra.get("coluna_data")) + _lista((regra.get("analise") or {}).get("datas"))
    fluxo = (regra.get("analise") or {}).get("fluxo") or {}
    candidatas += [fluxo.get("entrada"), fluxo.get("saida")]
    candidatas += [c for c in df.columns
                   if re.search(r"(data|admissao|desligamento|contratacao|demissao)", c, re.IGNORECASE)]
    for coluna in candidatas:
        if coluna in df:
            df[coluna] = pd.to_datetime(df[coluna], errors="coerce")
    return df


def _papel(nome: str, regra: dict, tabelas: dict) -> str:
    papel = str(regra.get("papel") or "").upper()
    if papel in {"FATO", "DIM", "TABELA"}:
        return papel
    return "TABELA"


def _medidas_declaradas(cfg: dict, regra_fato: dict, df: pd.DataFrame) -> dict:
    """Medidas do relatório: declaradas ou inferidas das colunas numéricas."""
    declaradas = (cfg.get("analise") or {}).get("medidas") or regra_fato.get("medidas")
    medidas = {}
    if isinstance(declaradas, dict) and declaradas:
        for nome, definicao in declaradas.items():
            if isinstance(definicao, dict):
                medidas[nome] = dict(definicao)
            else:  # nome: coluna
                medidas[nome] = {"soma": definicao, "formato": "decimal"}
        return {n: d for n, d in medidas.items()
                if (d.get("soma") or d.get("media") or d.get("contagem")) in df.columns
                or d.get("contagem") == "*"}
    for coluna in df.columns:
        if pd.api.types.is_numeric_dtype(df[coluna]) and not re.search(r"(^id_|_id$|^sk_)", coluna):
            formato = "moeda" if re.search(r"(valor|preco|receita|faturamento|total|salario|custo)",
                                           coluna, re.IGNORECASE) else "decimal"
            medidas[coluna] = {"soma": coluna, "formato": formato}
    medidas.setdefault("registros", {"contagem": "*", "formato": "inteiro"})
    return medidas


def _agregar(largo: pd.DataFrame, grupos: list[str], medidas: dict):
    formatos, resultado = {}, pd.DataFrame()
    agrupado = largo.groupby(grupos, dropna=False, sort=True) if grupos else None
    resultado = pd.DataFrame(index=agrupado.size().index) if grupos else pd.DataFrame(index=[0])
    for nome, definicao in medidas.items():
        operacao = next((op for op in ("soma", "media", "contagem", "minimo", "maximo")
                         if definicao.get(op) not in (None, False)), None)
        if not operacao:
            continue
        alvo = definicao[operacao]
        if operacao == "contagem":
            valor = agrupado.size() if grupos else len(largo)
        else:
            funcao = {"soma": "sum", "media": "mean", "minimo": "min", "maximo": "max"}[operacao]
            valor = agrupado[alvo].agg(funcao) if grupos else largo[alvo].agg(funcao)
        resultado[nome] = valor
        formatos[nome] = definicao.get("formato", "decimal")
    return (resultado.reset_index() if grupos else resultado), formatos


def construir_contexto(nome: str, cfg: dict, tabelas_brutas: dict, linhagem: list) -> dict:
    """Monta o contexto padrão do relatório a partir das tabelas da fonte."""
    regras = tabelas_declaradas(cfg)
    tabelas = {}
    for n, df in tabelas_brutas.items():
        regra_n = dict(regras.get(n, {}))
        if (cfg.get("analise") or {}).get("fluxo"):
            regra_n["analise"] = {**(regra_n.get("analise") or {}),
                                  "fluxo": cfg["analise"]["fluxo"]}
        tabelas[n] = _converter_datas(df, regra_n)
    papeis = {n: _papel(n, regras.get(n, {}), tabelas) for n in tabelas}
    if "FATO" not in papeis.values():  # maior tabela vira o fato da análise
        fato_nome = max(tabelas, key=lambda n: len(tabelas[n]))
        papeis[fato_nome] = "FATO"
    fato_nome = next(n for n, p in papeis.items() if p == "FATO")
    regra_fato = regras.get(fato_nome, {})
    dims = {n: df for n, df in tabelas.items() if papeis[n] == "DIM"}
    fatos = {f"fato_{fato_nome}": tabelas[fato_nome]}

    # fato largo: fato + atributos das dimensões ligadas pela chave declarada
    largo = tabelas[fato_nome].copy()
    orfas, ligacoes = {}, []
    for nome_dim, df_dim in dims.items():
        chave = regras.get(nome_dim, {}).get("chave")
        chave = chave[0] if isinstance(chave, list) and chave else chave
        if not chave or chave not in largo.columns or chave not in df_dim.columns:
            continue
        orfas[nome_dim] = int((~largo[chave].isin(df_dim[chave]) & largo[chave].notna()).sum())
        atributos = df_dim.drop_duplicates(subset=[chave]).set_index(chave)
        novos = [c for c in atributos.columns if c not in largo.columns]
        largo = largo.merge(atributos[novos], left_on=chave, right_index=True, how="left")
        ligacoes.append(nome_dim)

    coluna_data = regra_fato.get("coluna_data")
    if coluna_data and coluna_data in largo.columns:
        largo["data"] = pd.to_datetime(largo[coluna_data], errors="coerce")
        largo["ano_mes"] = largo["data"].dt.strftime("%Y-%m")
    medidas = _medidas_declaradas(cfg, regra_fato, largo)
    principal = next((n for n, d in medidas.items() if d.get("formato") == "moeda"),
                     next(iter(medidas), "registros"))

    analise_cfg = cfg.get("analise") or {}
    dimensoes = [d for d in _lista(analise_cfg.get("dimensoes") or regra_fato.get("dimensoes"))
                 if d in largo.columns]
    if not dimensoes:  # categóricas com cardinalidade legível
        for coluna in largo.columns:
            if coluna in medidas or coluna in ("data", "ano_mes"):
                continue
            if pd.api.types.is_numeric_dtype(largo[coluna]) or _eh_data(largo[coluna]):
                continue
            if 2 <= largo[coluna].nunique(dropna=True) <= 50:
                dimensoes.append(coluna)
        dimensoes = dimensoes[:6]

    relatorios, regras_relatorios = {}, {}

    def registrar(nome_rel, tipo, titulo, grupos):
        df_rel, formatos = _agregar(largo, grupos, medidas)
        relatorios[nome_rel] = (df_rel, formatos)
        regras_relatorios[nome_rel] = {
            "tipo_analise": tipo, "titulo": titulo, "fato": f"fato_{fato_nome}",
            "agrupar_por": grupos, "principal": principal, "medidas": medidas,
            "descricao": f"{titulo} — calculado sobre as linhas lidas da fonte.",
        }

    registrar("resumo_geral", "indicadores", "Resumo geral", [])
    if "ano_mes" in largo.columns:
        registrar("evolucao_mensal", "tendencias", "Evolução mensal", ["ano_mes"])
    for dimensao in dimensoes:
        registrar(f"por_{dimensao}", "segmentos", f"Por {dimensao.replace('_', ' ')}", [dimensao])
    if len(dimensoes) >= 2:
        registrar("cruzamento_principal", "segmentos",
                  f"{dimensoes[0].replace('_', ' ')} × {dimensoes[1].replace('_', ' ')}",
                  dimensoes[:2])

    # qualidade real da leitura: duplicidade, obrigatórias, referencial, frescor
    resultado_tabelas, qualidade, validacoes, duplicadas, quarentenas = {}, [], [], {}, {}
    for nome_tabela, df in tabelas.items():
        regra = regras.get(nome_tabela, {})
        chave = _lista(regra.get("chave"))
        dup = int(df.duplicated(subset=chave).sum()) if chave and all(c in df for c in chave) else 0
        obrigatorias = [c for c in _lista(regra.get("obrigatorias")) if c in df.columns]
        sem_obrigatoria = int(df[obrigatorias].isna().any(axis=1).sum()) if obrigatorias else 0
        resultado_tabelas[nome_tabela] = {
            "linhas_bronze": int(len(df)), "linhas_silver": int(len(df) - sem_obrigatoria),
            "duplicadas": dup, "quarentena": sem_obrigatoria, "arquivos": [], "copias": [],
        }
        duplicadas[nome_tabela] = df[df.duplicated(subset=chave, keep=False)] if dup else pd.DataFrame()
        quarentenas[nome_tabela] = (df[df[obrigatorias].isna().any(axis=1)]
                                    if sem_obrigatoria else pd.DataFrame())
        if chave:
            validacoes.append((f"{nome_tabela}: chave sem duplicidade", dup, dup == 0))
        for coluna in df.columns:
            preenchido = float(df[coluna].notna().mean() * 100) if len(df) else None
            qualidade.append({"tabela": nome_tabela, "coluna": coluna,
                              "tipo": "data" if _eh_data(df[coluna]) else
                              "numero" if pd.api.types.is_numeric_dtype(df[coluna]) else "texto",
                              "preenchido_pct": preenchido, "preenchido_%": preenchido,
                              "invalidos": None, "fora_da_faixa": None, "fora_da_lista": None,
                              "variacoes_unificadas": None})
    for nome_dim, total_orfas in orfas.items():
        validacoes.append((f"ligação {fato_nome} → {nome_dim} sem órfãs", total_orfas, total_orfas == 0))
    frescor_max = (analise_cfg.get("qualidade") or {}).get("frescor_max_dias")
    if frescor_max and "data" in largo.columns and largo["data"].notna().any():
        idade = (pd.Timestamp.now().normalize() - largo["data"].max().normalize()).days
        validacoes.append((f"frescor: dado mais recente há {idade} dia(s) (limite {frescor_max})",
                           idade, idade <= int(frescor_max)))
    validacoes.append(("leitura da fonte concluída nas tabelas declaradas", len(tabelas), True))

    tipo = tipo_normalizado(cfg)
    origem_txt = "; ".join(
        f"{_ROTULO_TIPO[tipo]}"
        + (f" banco {item['banco']}" if item.get("banco") else "")
        + (f" schema {item['schema']}" if item.get("schema") else "")
        + f" tabela {item['tabela']} ({item['linhas_lidas']:,} linhas)".replace(",", ".")
        for item in linhagem
    )
    tabelas_cfg = {}
    for nome_tabela, df in tabelas.items():
        regra = regras.get(nome_tabela, {})
        colunas_cfg = {}
        for coluna in df.columns:
            declarada = (regra.get("colunas") or {}).get(coluna) or {}
            colunas_cfg[coluna] = {
                "tipo": declarada.get("tipo") or ("data" if _eh_data(df[coluna]) else
                        "numero" if pd.api.types.is_numeric_dtype(df[coluna]) else "texto"),
                "descricao": declarada.get("descricao", ""),
                "classificacao": declarada.get("classificacao") or
                ("DADO_PESSOAL" if _PESSOAL.search(coluna) else "INTERNO"),
            }
        tabelas_cfg[nome_tabela] = {"chave": _lista(regra.get("chave")), "colunas": colunas_cfg,
                                    "descricao": regra.get("descricao", "")}
    privacidade = dict(cfg.get("privacidade") or {})
    privacidade.setdefault("mascarar_automatico", True)
    # colunas classificadas como dado pessoal entram no mascaramento
    pessoais = [c for t in tabelas_cfg.values() for c, meta in t["colunas"].items()
                if meta["classificacao"] == "DADO_PESSOAL"]
    privacidade["mascarar"] = sorted(set(_lista(privacidade.get("mascarar"))) | set(pessoais))

    projeto = {
        "descricao": (cfg.get("descricao") or cfg.get("objetivo_analise") or nome)
        + f" · Fonte: {origem_txt} · gerado em {datetime.now():%d/%m/%Y %H:%M}",
        "objetivo_analise": (cfg.get("objetivo_analise") or cfg.get("descricao") or nome)
        + f" · Fonte: {origem_txt}",
        "perguntas_negocio": cfg.get("perguntas_negocio") or [],
        "tabelas": tabelas_cfg,
        "modelo": {
            "dimensoes": {n: {"tabela": n, "chave": _lista(regras.get(n, {}).get("chave")),
                              "colunas": tabelas_cfg[n]["colunas"]} for n in dims},
            "fatos": {f"fato_{fato_nome}": {"tabela": fato_nome, "dimensoes": ligacoes,
                                            "medidas": {}, "data": coluna_data,
                                            "colunas": tabelas_cfg[fato_nome]["colunas"]}},
        },
        "relatorios": regras_relatorios,
        "analise": analise_cfg,
        "privacidade": privacidade,
        "ml": cfg.get("ml"),
    }
    sensiveis = colunas_sensiveis(projeto)
    contexto = {
        "nome": nome, "projeto": projeto,
        "resultado": {"tabelas": resultado_tabelas, "validacoes": validacoes,
                      "publicado": True, "bronze": {"arquivos": len(tabelas)}},
        "silver": mascarar_tabelas(tabelas, sensiveis),
        "quarentenas": mascarar_tabelas(quarentenas, sensiveis),
        "duplicadas": mascarar_tabelas(duplicadas, sensiveis),
        "erros_detalhados": [], "qualidade": qualidade, "de_paras": [],
        "dims": mascarar_tabelas(dims, sensiveis),
        "fatos": mascarar_tabelas(fatos, sensiveis),
        "calendario": pd.DataFrame(),
        "relatorios": {n: (mascarar_tabelas({"_": df}, sensiveis)["_"], f)
                       for n, (df, f) in relatorios.items()},
        "_linhagem_fonte": linhagem,
    }
    return contexto


def gerar_relatorio_fonte(nome: str, cfg: dict, pasta_saida, conector=None) -> dict:
    """Lê a fonte e gera relatório completo + erros na pasta de saída."""
    tabelas, linhagem = ler_fonte(nome, cfg, conector=conector)
    contexto = construir_contexto(nome, cfg, tabelas, linhagem)
    pasta = Path(pasta_saida)
    pasta.mkdir(parents=True, exist_ok=True)
    completo = pasta / f"{nome}_relatorio_completo.xlsx"
    escrever_relatorio_completo(contexto, completo)
    erros = pasta / f"{nome}_relatorio_erros.xlsx"
    try:
        escrever_relatorio_erros(contexto, erros)
    except Exception:  # relatório de erros é complementar
        erros = None
    return {"completo": completo, "erros": erros, "linhagem": linhagem,
            "tabelas": {n: len(df) for n, df in tabelas.items()}}


def carregar_fontes(caminho_config="config/bancos.yaml") -> dict:
    dados = yaml.safe_load(Path(caminho_config).read_text(encoding="utf-8")) or {}
    return dados.get("fontes") or {}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Relatório completo (mesmo da esteira de planilhas) a partir de "
                    "PostgreSQL, MySQL, SQLite, MongoDB ou Databricks.")
    parser.add_argument("--fonte", required=True, help="Nome da fonte em config/bancos.yaml (seção fontes)")
    parser.add_argument("--config", default="config/bancos.yaml")
    parser.add_argument("--saida", default=None, help="Pasta de saída (padrão: datalake_sql/<fonte>/relatorios)")
    args = parser.parse_args(argv)
    fontes = carregar_fontes(args.config)
    if args.fonte not in fontes:
        raise SystemExit(f"Fonte '{args.fonte}' não encontrada em {args.config}. "
                         f"Disponíveis: {sorted(fontes) or 'nenhuma — declare na seção fontes'}")
    saida = args.saida or Path("datalake_sql") / args.fonte / "relatorios"
    try:
        resultado = gerar_relatorio_fonte(args.fonte, fontes[args.fonte], saida)
    except ErroFonte as erro:
        raise SystemExit(f"❌ {erro}") from erro
    print(f"✅ Relatório completo: {resultado['completo']}")
    if resultado["erros"]:
        print(f"   Relatório de erros: {resultado['erros']}")
    for item in resultado["linhagem"]:
        print(f"   {item['tipo']} · {item['tabela']}: {item['linhas_lidas']:,} linhas".replace(",", "."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
