"""Camada anti-adivinhação: regras declaradas, perfilamento e hipóteses.

Princípio único das duas esteiras (planilhas ``motor_lake`` e fontes/SQL
``motor``): uma regra só vale quando está DECLARADA em configuração validada
ou CONFIRMADA por uma pessoa. O que o perfilamento infere dos dados é
HIPÓTESE: sai no relatório de regras sugeridas com evidência e confiança e
NUNCA é aplicado em silêncio nem apresentado como fato.

Regras declarativas (YAML, em ``regras:`` do projeto/fonte ou de cada tabela):

    regras:
      - id: valor_nao_negativo        # opcional; gerado se faltar
        tipo: faixa                   # ver TIPOS_REGRA
        tabela: vendas
        coluna: valor
        minimo: 0
        severidade: bloqueia          # bloqueia (linha sai) | alerta (linha fica)
        mensagem: "Valor da venda não pode ser negativo."
        acao: "Corrigir na fonte ou declarar estorno em outra coluna."
      - tipo: formula
        tabela: vendas
        coluna: total                 # coluna conferida
        expressao: "quantidade * preco_unitario"
        tolerancia: 0.01
      - tipo: referencial
        tabela: vendas
        coluna: id_cliente
        tabela_referencia: clientes
        coluna_referencia: id_cliente
      - tipo: condicional
        tabela: pedidos
        quando: {coluna: status, operador: "==", valor: entregue}
        entao: {coluna: data_entrega, obrigatoria: true}

Uma regra com ``status: sugerida`` (ou ``confirmada: false``) é hipótese
pendente: é listada na governança e NÃO é avaliada. Confirmar = tirar o
status (ou pôr ``confirmada: true``) no YAML — a confirmação fica versionada.
"""
from __future__ import annotations

import ast
import getpass
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from motor_lake.privacidade import mascarar_texto_livre, mascarar_valor

TIPOS_REGRA = {
    "obrigatoriedade", "unicidade", "dominio", "faixa", "formato",
    "referencial", "comparacao", "formula", "frescor", "volume",
    "condicional",
}
SEVERIDADES = {"bloqueia", "alerta"}
OPERADORES = {"==", "!=", ">", ">=", "<", "<="}
_STATUS_PENDENTE = {"sugerida", "sugerido", "hipotese", "hipótese", "pendente"}

MENSAGEM_PADRAO = {
    "obrigatoriedade": "Campo obrigatório veio vazio.",
    "unicidade": "Chave repetida: já existe outra linha com o mesmo valor.",
    "dominio": "Valor fora da lista permitida declarada.",
    "faixa": "Valor fora da faixa permitida declarada.",
    "formato": "Valor fora do formato (padrão) declarado.",
    "referencial": "Valor sem correspondência na tabela de referência (órfã).",
    "comparacao": "Comparação entre colunas/valores não confere.",
    "formula": "O total não bate com a fórmula declarada.",
    "frescor": "Dado mais recente está velho demais para o limite declarado.",
    "volume": "Quantidade de linhas fora do volume declarado.",
    "condicional": "Na condição declarada, o campo exigido não confere.",
}
ACAO_PADRAO = {
    "obrigatoriedade": "Preencher na fonte, ou tornar a coluna opcional nas regras.",
    "unicidade": "Verificar a exportação na origem; manter uma linha por chave.",
    "dominio": "Valor novo ou grafia diferente: corrigir na fonte ou declarar o valor novo.",
    "faixa": "Conferir na fonte. Se o valor é real, ajustar minimo/maximo nas regras.",
    "formato": "Corrigir o formato na fonte conforme o padrão declarado.",
    "referencial": "Cadastrar o registro na tabela de referência ou corrigir a chave na fonte.",
    "comparacao": "Conferir as duas colunas na fonte; uma delas está errada.",
    "formula": "Recalcular na fonte: total precisa ser igual à fórmula declarada.",
    "frescor": "Verificar se a carga/exportação rodou; dado parado costuma ser falha de processo.",
    "volume": "Conferir se a exportação veio completa (filtro, período, arquivo trocado).",
    "condicional": "Preencher/corrigir o campo exigido para essa situação na fonte.",
}


def _lista(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _vazio(v) -> bool:
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(v, str) and not v.strip()


def _mascara_vazio(serie: pd.Series) -> pd.Series:
    """_vazio vetorizado: nulo ou texto só com espaços."""
    mascara = serie.isna()
    if not (pd.api.types.is_numeric_dtype(serie)
            or pd.api.types.is_datetime64_any_dtype(serie)
            or pd.api.types.is_bool_dtype(serie)):
        try:
            mascara = mascara | (serie.str.strip() == "")
        except (AttributeError, TypeError, ValueError):
            mascara = mascara | serie.map(
                lambda v: isinstance(v, str) and not v.strip())
    return mascara.fillna(False).astype(bool)


def _chave_canonica(valor) -> str:
    """Chave comparável: 1.0 == 1 == '1'; 'São Paulo' == 'Sao Paulo'."""
    from motor_lake.limpeza import chave_texto

    if isinstance(valor, bool):
        return str(valor).casefold()
    try:
        numero = float(str(valor).strip().replace(",", "."))
        if numero == numero and numero not in (float("inf"), float("-inf")):
            return str(int(numero)) if numero == int(numero) else repr(numero)
    except (TypeError, ValueError):
        pass
    return chave_texto(valor)


def _amostra(serie, teto=20_000):
    """Amostra determinística por passo (não só o começo, que pode ser
    ordenado e enviesar a inferência) para perfil/inferência em tabela
    gigante: tipo/formato não precisam de 1 milhão de linhas."""
    if len(serie) <= teto:
        return serie
    passo = len(serie) / teto
    return serie.iloc[[int(i * passo) for i in range(teto)]]


def eh_pendente(regra: dict) -> bool:
    """Hipótese ainda não confirmada: nunca é avaliada."""
    if not isinstance(regra, dict):
        return True  # regra malformada nunca é avaliada como se valesse
    if regra.get("confirmada") is False:
        return True
    return str(regra.get("status") or "").strip().lower() in _STATUS_PENDENTE


def _id_regra(regra: dict, indice: int) -> str:
    if regra.get("id"):
        return str(regra["id"])
    alvo = regra.get("coluna") or "+".join(map(str, _lista(regra.get("colunas")))) or "tabela"
    return f"{regra.get('tabela', '?')}.{alvo}.{regra.get('tipo', '?')}#{indice + 1}"


# ------------------------------------------------------------------ validação
def validar_regras(regras, tabelas=None, caminho="regras") -> list[str]:
    """Problemas de configuração das regras declaradas ([] = ok).

    ``tabelas``: {tabela: [colunas]} conhecidas, quando disponíveis; sem ele,
    valida só a estrutura (a existência é conferida na avaliação).
    """
    problemas = []
    if regras is None:
        return problemas
    if not isinstance(regras, list):
        return [f"{caminho}: precisa ser uma lista de regras"]
    ids = set()
    for i, regra in enumerate(regras):
        c = f"{caminho}[{i}]"
        if not isinstance(regra, dict):
            problemas.append(f"{c}: regra precisa ser um mapa")
            continue
        tipo = regra.get("tipo")
        if tipo not in TIPOS_REGRA:
            problemas.append(f"{c}.tipo: use um de {sorted(TIPOS_REGRA)} (veio {tipo!r})")
            continue
        if regra.get("severidade", "bloqueia") not in SEVERIDADES:
            problemas.append(f"{c}.severidade: use 'bloqueia' ou 'alerta'")
        if "confirmada" in regra and not isinstance(regra["confirmada"], bool):
            problemas.append(f"{c}.confirmada: precisa ser true ou false")
        rid = _id_regra(regra, i)
        if rid in ids:
            problemas.append(f"{c}.id: id de regra repetido: {rid!r}")
        ids.add(rid)
        tabela = regra.get("tabela")
        if not tabela:
            problemas.append(f"{c}.tabela: regra precisa declarar a tabela")
        elif tabelas is not None and tabela not in tabelas:
            problemas.append(f"{c}.tabela: tabela '{tabela}' não declarada")
        colunas = _lista(regra.get("colunas") or regra.get("coluna"))
        precisa_coluna = tipo not in {"volume", "condicional"}
        if precisa_coluna and not colunas:
            problemas.append(f"{c}.coluna: regra do tipo {tipo} precisa declarar 'coluna'")
        if tabelas is not None and tabela in (tabelas or {}):
            conhecidas = set(tabelas[tabela] or [])
            if conhecidas:
                for coluna in colunas:
                    if coluna not in conhecidas:
                        problemas.append(f"{c}.coluna: '{coluna}' não existe em {tabela}")
        # coluna fantasma em qualquer posição da regra reprova na
        # validação: regra bloqueante com typo não vira enfeite silencioso
        if tabelas is not None and tabela in (tabelas or {}):
            conhecidas = set(tabelas[tabela] or [])
            if conhecidas:
                extras = []
                if regra.get("coluna_comparacao"):
                    extras.append(("coluna_comparacao",
                                   regra["coluna_comparacao"]))
                if tipo == "formula" and regra.get("expressao"):
                    extras += [("expressao", nome) for nome in
                               _colunas_expressao(str(regra["expressao"]))]
                if tipo == "condicional":
                    for parte in ("quando", "entao"):
                        bloco = regra.get(parte) or {}
                        if isinstance(bloco, dict) and bloco.get("coluna"):
                            extras.append((f"{parte}.coluna",
                                           bloco["coluna"]))
                for campo, coluna in extras:
                    if coluna not in conhecidas:
                        problemas.append(
                            f"{c}.{campo}: '{coluna}' não existe em {tabela}")
            ref = regra.get("tabela_referencia")
            coluna_ref = regra.get("coluna_referencia")
            if ref in (tabelas or {}) and coluna_ref:
                conhecidas_ref = set(tabelas[ref] or [])
                if conhecidas_ref and coluna_ref not in conhecidas_ref:
                    problemas.append(
                        f"{c}.coluna_referencia: '{coluna_ref}' não existe "
                        f"em {ref}")
        if tipo == "dominio" and not isinstance(regra.get("valores"), list):
            problemas.append(f"{c}.valores: domínio precisa da lista de valores permitidos")
        if tipo == "faixa":
            minimo, maximo = regra.get("minimo"), regra.get("maximo")
            if minimo is None and maximo is None:
                problemas.append(f"{c}: faixa precisa de 'minimo' e/ou 'maximo'")
            for campo, valor in (("minimo", minimo), ("maximo", maximo)):
                if isinstance(valor, bool):
                    problemas.append(f"{c}.{campo}: precisa ser número ou data ISO")
                elif valor is not None and not isinstance(valor, (int, float)):
                    # datas em texto ISO são aceitas para coluna de data
                    if not (isinstance(valor, str) and _data(valor) is not None):
                        problemas.append(f"{c}.{campo}: precisa ser número ou data ISO")
            if isinstance(minimo, (int, float)) and isinstance(maximo, (int, float)) \
                    and minimo > maximo:
                problemas.append(f"{c}: minimo maior que maximo")
        if tipo == "formato":
            padrao = regra.get("padrao") or regra.get("regex")
            if not padrao:
                problemas.append(f"{c}.padrao: formato precisa do padrão (regex)")
            else:
                texto_padrao = str(padrao)
                # grupo quantificado com alternação ou quantificador dentro
                # ((a+)+, (a|aa)+) trava a avaliação em texto longo (ReDoS
                # exponencial): recusa na validação, antes de rodar
                if len(texto_padrao) > 500 or _regex_perigosa(texto_padrao):
                    problemas.append(f"{c}.padrao: padrão complexo demais "
                                     "(risco de travar a avaliação); simplifique a regex")
                try:
                    re.compile(texto_padrao)
                except re.error as erro:
                    problemas.append(f"{c}.padrao: regex inválida ({erro})")
        if tipo == "referencial":
            if not regra.get("tabela_referencia"):
                problemas.append(f"{c}.tabela_referencia: referencial precisa da tabela de referência")
            elif tabelas is not None and regra["tabela_referencia"] not in tabelas:
                problemas.append(
                    f"{c}.tabela_referencia: '{regra['tabela_referencia']}' não declarada")
        if tipo == "comparacao":
            if regra.get("operador", ">=") not in OPERADORES:
                problemas.append(f"{c}.operador: use um de {sorted(OPERADORES)}")
            if not regra.get("coluna_comparacao") and "valor" not in regra:
                problemas.append(f"{c}: comparação precisa de 'coluna_comparacao' ou 'valor'")
        if tipo == "formula":
            if not regra.get("expressao"):
                problemas.append(f"{c}.expressao: fórmula precisa da expressão (ex.: 'quantidade * preco')")
            else:
                problemas += [f"{c}.expressao: {p}" for p in _validar_expressao(str(regra["expressao"]))]
            tolerancia = regra.get("tolerancia", 0.01)
            if not isinstance(tolerancia, (int, float)) or isinstance(tolerancia, bool) \
                    or tolerancia != tolerancia or tolerancia in (float("inf"), float("-inf")) \
                    or tolerancia < 0:
                problemas.append(f"{c}.tolerancia: precisa ser número finito >= 0 "
                                 f"(veio {tolerancia!r})")
        if tipo == "frescor" and (not isinstance(regra.get("max_dias"), (int, float))
                                  or isinstance(regra.get("max_dias"), bool)
                                  or regra.get("max_dias", -1) < 0):
            problemas.append(f"{c}.max_dias: frescor precisa do limite em dias (>= 0)")
        if tipo == "volume":
            if regra.get("minimo_linhas") is None and regra.get("maximo_linhas") is None:
                problemas.append(f"{c}: volume precisa de 'minimo_linhas' e/ou 'maximo_linhas'")
            for campo in ("minimo_linhas", "maximo_linhas"):
                valor = regra.get(campo)
                if valor is not None and (not isinstance(valor, int)
                                          or isinstance(valor, bool) or valor < 0):
                    problemas.append(f"{c}.{campo}: precisa ser inteiro >= 0")
        if tipo == "condicional":
            quando = regra.get("quando") if isinstance(regra.get("quando"), dict) else {}
            entao = regra.get("entao") if isinstance(regra.get("entao"), dict) else {}
            if not quando.get("coluna") or "valor" not in quando:
                problemas.append(f"{c}.quando: precisa de 'coluna' e 'valor'")
            if quando.get("operador", "==") not in OPERADORES:
                problemas.append(f"{c}.quando.operador: use um de {sorted(OPERADORES)}")
            if not entao.get("coluna"):
                problemas.append(f"{c}.entao: precisa declarar a coluna exigida")
            elif not (entao.get("obrigatoria") or entao.get("valores")
                      or entao.get("minimo") is not None or entao.get("maximo") is not None):
                problemas.append(f"{c}.entao: declare 'obrigatoria: true', 'valores' ou faixa")
    return problemas


def _regex_perigosa(padrao: str) -> bool:
    """Grupo repetido contendo alternação ou outra repetição = ReDoS.

    Analisa a árvore da regex (não o texto): ``(a|aa)+$`` e ``((a+))+``
    são recusados; ``(sim|nao)`` sem repetição e ``(abc)+`` passam.
    """
    try:
        from re import _parser as _re_parser
        arvore = _re_parser.parse(padrao)
    except Exception:  # noqa: BLE001 - regex inválida é problema separado
        return False
    repeticoes = {_re_parser.MAX_REPEAT, _re_parser.MIN_REPEAT,
                  _re_parser.REPEAT, _re_parser.REPEAT_ONE,
                  _re_parser.MIN_REPEAT_ONE}

    def contem_perigo(no) -> bool:
        if isinstance(no, _re_parser.SubPattern):
            return any(contem_perigo(filho) for filho in no)
        op, args = no
        if op == _re_parser.BRANCH or op in repeticoes:
            return True
        if isinstance(args, (list, tuple)):
            return any(contem_perigo(a) for a in args
                       if isinstance(a, (_re_parser.SubPattern, tuple)))
        return False

    def visita(no) -> bool:
        if isinstance(no, _re_parser.SubPattern):
            return any(visita(filho) for filho in no)
        op, args = no
        if op in repeticoes:
            # args: (min, max, subpadrão) ou (min, max, subpadrão, ...)
            for arg in args:
                if isinstance(arg, _re_parser.SubPattern) and contem_perigo(arg):
                    return True
        if isinstance(args, (list, tuple)):
            return any(visita(a) for a in args
                       if isinstance(a, (_re_parser.SubPattern, tuple)))
        return False

    return visita(arvore)


def _validar_expressao(expressao: str) -> list[str]:
    """Expressão aritmética segura: só colunas, números e + - * / ( )."""
    if len(expressao) > 500:
        return ["expressão longa demais (máximo de 500 caracteres); "
                "quebre em regras menores"]
    try:
        arvore = ast.parse(expressao, mode="eval")
    except SyntaxError as erro:
        return [f"expressão inválida ({erro.msg})"]
    except (RecursionError, MemoryError):
        return ["expressão aninhada demais; simplifique os parênteses"]
    problemas = []
    for no in ast.walk(arvore):
        if isinstance(no, ast.Expression):
            continue
        if isinstance(no, ast.BinOp) and isinstance(
                no.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            continue
        if isinstance(no, ast.UnaryOp) and isinstance(no.op, (ast.USub, ast.UAdd)):
            continue
        if isinstance(no, (ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div,
                           ast.USub, ast.UAdd)):
            continue
        if isinstance(no, ast.Name):
            continue
        if isinstance(no, ast.Constant) and isinstance(no.value, (int, float)):
            continue
        problemas.append("só são aceitas colunas, números e + - * / ( )")
        break
    return problemas


def _colunas_expressao(expressao: str) -> list[str]:
    return sorted({no.id for no in ast.walk(ast.parse(expressao, mode="eval"))
                   if isinstance(no, ast.Name)})


def _avaliar_expressao(expressao: str, linha: dict):
    def rec(no):
        if isinstance(no, ast.Expression):
            return rec(no.body)
        if isinstance(no, ast.Constant):
            return float(no.value)
        if isinstance(no, ast.Name):
            valor = linha.get(no.id)
            return None if _vazio(valor) else float(valor)
        if isinstance(no, ast.UnaryOp):
            v = rec(no.operand)
            return None if v is None else (-v if isinstance(no.op, ast.USub) else v)
        if isinstance(no, ast.BinOp):
            a, b = rec(no.left), rec(no.right)
            if a is None or b is None:
                return None
            if isinstance(no.op, ast.Add):
                return a + b
            if isinstance(no.op, ast.Sub):
                return a - b
            if isinstance(no.op, ast.Mult):
                return a * b
            return a / b if b else None
        return None
    try:
        return rec(ast.parse(expressao, mode="eval"))
    except (TypeError, ValueError, ZeroDivisionError, RecursionError,
            SyntaxError, MemoryError):
        return None


def _data(valor):
    if _vazio(valor):
        return None
    try:
        ts = pd.to_datetime(valor, errors="raise")
    except Exception:  # noqa: BLE001 - valor ilegível vira None, não exceção
        return None
    return None if pd.isna(ts) else ts


# ------------------------------------------------------- regras já declaradas
def _regras_do_bloco(bloco: dict, tabela_padrao=None) -> list[dict]:
    """'regras:' de um bloco (projeto/fonte/tabela), com a tabela preenchida."""
    saida = []
    for regra in (bloco or {}).get("regras") or []:
        if isinstance(regra, dict):
            regra = dict(regra)
            regra.setdefault("tabela", tabela_padrao)
            regra.setdefault("origem_config", "regras declaradas no YAML")
            saida.append(regra)
    return saida


def regras_declaradas_projeto(projeto: dict) -> tuple[list[dict], list[dict]]:
    """(aplicadas, pendentes) do projeto de planilhas.

    Inclui as regras legadas das colunas (obrigatória/faixa/valores/chave) como
    aplicadas — elas já são executadas no tratamento e entram no catálogo —
    marcadas com ``legada: True`` para não serem avaliadas duas vezes.
    """
    aplicadas, pendentes = [], []
    for nt, tabela in (projeto.get("tabelas") or {}).items():
        tabela = tabela or {}
        chave = _lista(tabela.get("chave"))
        if chave:
            aplicadas.append({"id": f"{nt}.chave.unicidade", "tipo": "unicidade",
                              "tabela": nt, "colunas": chave, "severidade": "bloqueia",
                              "legada": True, "origem_config": "chave declarada da tabela"})
        for nc, coluna in (tabela.get("colunas") or {}).items():
            coluna = coluna or {}
            if coluna.get("obrigatoria") or nc in chave:
                aplicadas.append({"id": f"{nt}.{nc}.obrigatoriedade",
                                  "tipo": "obrigatoriedade", "tabela": nt, "coluna": nc,
                                  "severidade": "bloqueia", "legada": True,
                                  "origem_config": "coluna obrigatória declarada"})
            if coluna.get("valores"):
                aplicadas.append({"id": f"{nt}.{nc}.dominio", "tipo": "dominio",
                                  "tabela": nt, "coluna": nc, "valores": coluna["valores"],
                                  "severidade": "bloqueia", "legada": True,
                                  "origem_config": "valores permitidos declarados"})
            if coluna.get("minimo") is not None or coluna.get("maximo") is not None:
                aplicadas.append({"id": f"{nt}.{nc}.faixa", "tipo": "faixa", "tabela": nt,
                                  "coluna": nc, "minimo": coluna.get("minimo"),
                                  "maximo": coluna.get("maximo"), "severidade": "bloqueia",
                                  "legada": True, "origem_config": "faixa declarada da coluna"})
        for regra in _regras_do_bloco(tabela, nt):
            (pendentes if eh_pendente(regra) else aplicadas).append(regra)
    for regra in _regras_do_bloco(projeto):
        (pendentes if eh_pendente(regra) else aplicadas).append(regra)
    return aplicadas, pendentes


def regras_declaradas_fonte(cfg: dict, tabelas_cfg: dict) -> tuple[list[dict], list[dict]]:
    """(aplicadas, pendentes) de uma fonte SQL/Mongo declarada em bancos.yaml."""
    aplicadas, pendentes = [], []
    for nt, regra_tab in (tabelas_cfg or {}).items():
        regra_tab = regra_tab or {}
        chave = _lista(regra_tab.get("chave"))
        if chave:
            aplicadas.append({"id": f"{nt}.chave.unicidade", "tipo": "unicidade",
                              "tabela": nt, "colunas": chave, "severidade": "bloqueia",
                              "origem_config": "chave declarada da tabela"})
        for coluna in _lista(regra_tab.get("obrigatorias")):
            aplicadas.append({"id": f"{nt}.{coluna}.obrigatoriedade",
                              "tipo": "obrigatoriedade", "tabela": nt, "coluna": coluna,
                              "severidade": "bloqueia",
                              "origem_config": "obrigatorias declaradas da tabela"})
        for coluna in _lista(regra_tab.get("positivas")):
            aplicadas.append({"id": f"{nt}.{coluna}.faixa", "tipo": "faixa", "tabela": nt,
                              "coluna": coluna, "minimo": 0, "severidade": "bloqueia",
                              "origem_config": "positivas declaradas da tabela"})
        for nc, coluna in (regra_tab.get("colunas") or {}).items():
            coluna = coluna or {}
            if coluna.get("valores"):
                aplicadas.append({"id": f"{nt}.{nc}.dominio", "tipo": "dominio", "tabela": nt,
                                  "coluna": nc, "valores": coluna["valores"],
                                  "severidade": "bloqueia",
                                  "origem_config": "valores permitidos declarados"})
            if coluna.get("minimo") is not None or coluna.get("maximo") is not None:
                aplicadas.append({"id": f"{nt}.{nc}.faixa", "tipo": "faixa", "tabela": nt,
                                  "coluna": nc, "minimo": coluna.get("minimo"),
                                  "maximo": coluna.get("maximo"), "severidade": "bloqueia",
                                  "origem_config": "faixa declarada da coluna"})
        for regra in _regras_do_bloco(regra_tab, nt):
            (pendentes if eh_pendente(regra) else aplicadas).append(regra)
    for regra in _regras_do_bloco(cfg):
        (pendentes if eh_pendente(regra) else aplicadas).append(regra)
    # ids repetidos (ex.: obrigatoria também em regras:) ficam uma vez só
    vistos, unicas = set(), []
    for i, regra in enumerate(aplicadas):
        rid = _id_regra(regra, i)
        if rid not in vistos:
            vistos.add(rid)
            unicas.append(regra)
    return unicas, pendentes


def versao_config(config: dict) -> str:
    """Versão rastreável da configuração: declarada ou hash do conteúdo."""
    if config.get("versao_regras"):
        return str(config["versao_regras"])
    try:
        base = json.dumps(config, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError, RecursionError):
        base = repr(config)[:100_000]  # ciclo/âncora: hash do resumo, sem quebrar
    return "hash:" + hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


def hash_tabela(df: pd.DataFrame) -> str:
    """SHA-256 do conteúdo (colunas + linhas) para a linhagem."""
    if df is None:
        return ""
    # em blocos: to_csv inteiro de 5M de linhas montava uma string gigante
    h = hashlib.sha256()
    if len(df) == 0:
        h.update(df.to_csv(index=False).encode("utf-8"))
    for ini in range(0, len(df), 100_000):
        h.update(df.iloc[ini:ini + 100_000].to_csv(
            index=False, header=(ini == 0)).encode("utf-8"))
    return h.hexdigest()[:16]


# ------------------------------------------------------------------ avaliação
def _comparar(a, operador, b) -> bool:
    if a is None or b is None:
        return True  # vazio é problema de obrigatoriedade, não desta regra
    da, db = _data(a), _data(b)
    if da is not None and db is not None and not isinstance(a, (int, float)):
        a, b = da, db
    else:
        try:
            a, b = float(a), float(b)
        except (TypeError, ValueError):
            a, b = str(a), str(b)
    return {"==": a == b, "!=": a != b, ">": a > b, ">=": a >= b,
            "<": a < b, "<=": a <= b}[operador]


def _esperado(regra: dict) -> str:
    tipo = regra["tipo"]
    if tipo == "obrigatoriedade":
        return "preenchimento obrigatório"
    if tipo == "unicidade":
        return "valor único (uma linha por chave)"
    if tipo == "dominio":
        return "um de: " + ", ".join(map(str, regra.get("valores") or []))
    if tipo == "faixa":
        return (f"entre {regra.get('minimo', 'sem mínimo')} e "
                f"{regra.get('maximo', 'sem máximo')}")
    if tipo == "formato":
        return f"formato {regra.get('padrao') or regra.get('regex')}"
    if tipo == "referencial":
        return (f"existir em {regra.get('tabela_referencia')}."
                f"{regra.get('coluna_referencia') or regra.get('coluna')}")
    if tipo == "comparacao":
        alvo = regra.get("coluna_comparacao") or regra.get("valor")
        return f"{regra.get('coluna')} {regra.get('operador', '>=')} {alvo}"
    if tipo == "formula":
        return f"{regra.get('coluna')} = {regra.get('expressao')}"
    if tipo == "frescor":
        return f"dado mais recente com no máximo {regra.get('max_dias')} dia(s)"
    if tipo == "volume":
        return (f"entre {regra.get('minimo_linhas', 'sem mínimo')} e "
                f"{regra.get('maximo_linhas', 'sem máximo')} linhas")
    if tipo == "condicional":
        q, e = regra.get("quando") or {}, regra.get("entao") or {}
        return (f"quando {q.get('coluna')} {q.get('operador', '==')} {q.get('valor')}, "
                f"{e.get('coluna')} precisa estar "
                + ("preenchido" if e.get("obrigatoria") else "dentro do declarado"))
    return tipo


def avaliar_regras(tabelas: dict, regras: list[dict], sensiveis=None,
                   chaves=None, origens=None, referencia=None) -> list[dict]:
    """Avalia SOMENTE regras declaradas/confirmadas. Devolve as violações.

    Cada violação identifica a linha (origem/arquivo, linha, chave), a coluna,
    o valor (mascarado se sensível), a regra esperada, a severidade e a ação.
    Regra pendente (sugerida/não confirmada) é ignorada aqui por construção.
    """
    sensiveis = sensiveis or {}
    chaves = chaves or {}
    origens = origens or {}
    violacoes = []

    _cache_tabela: dict = {}

    def _contexto_tabela(tabela):
        """Arrays de linha/origem/chave uma vez por tabela: registrar 500 mil
        violações com df.at por célula levava minutos."""
        if tabela not in _cache_tabela:
            df = tabelas[tabela]
            if "_linha" in df.columns:
                linhas = df["_linha"].to_numpy()
            else:
                linhas = np.array([int(i) + 1 if isinstance(i, (int, np.integer))
                                   else i for i in df.index], dtype=object)
            origens_arr = (df["_arquivo"].to_numpy()
                           if "_arquivo" in df.columns else None)
            chave_cols = [c for c in _lista(chaves.get(tabela)) if c in df.columns]
            chaves_arr = None
            if chave_cols:
                partes = [df[c].astype(str) for c in chave_cols]
                junto = partes[0].radd(f"{chave_cols[0]}=")
                for c, parte in zip(chave_cols[1:], partes[1:]):
                    junto = junto + " | " + c + "=" + parte
                chaves_arr = junto.to_numpy()
            _cache_tabela[tabela] = (linhas, origens_arr, chaves_arr)
        return _cache_tabela[tabela]

    def registrar_lote(regra, tabela, coluna, indices, valores, detalhes=None):
        if not len(indices):
            return
        df = tabelas[tabela]
        posicoes = df.index.get_indexer(indices)
        linhas, origens_arr, chaves_arr = _contexto_tabela(tabela)
        esperado = _esperado(regra)
        severidade = regra.get("severidade", "bloqueia")
        mensagem = regra.get("mensagem") or MENSAGEM_PADRAO[regra["tipo"]]
        acao = regra.get("acao") or ACAO_PADRAO[regra["tipo"]]
        regra_id = regra.get("_id") or _id_regra(regra, 0)
        sensivel = coluna in sensiveis
        detalhes = detalhes if detalhes is not None else [""] * len(indices)
        for pos, indice, valor, detalhe in zip(posicoes, indices, valores, detalhes):
            if sensivel:
                valor_txt = mascarar_valor(valor, sensiveis.get(coluna))
            elif _vazio(valor):
                valor_txt = "(vazio)"
            elif sensiveis:
                valor_txt = mascarar_texto_livre(str(valor))[:250]
            else:
                valor_txt = str(valor)[:250]
            violacoes.append({
                "tabela": tabela,
                "origem": str(origens_arr[pos]) if origens_arr is not None
                          else origens.get(tabela, tabela),
                "linha": linhas[pos],
                "chave": chaves_arr[pos] if chaves_arr is not None else "",
                "coluna": coluna or "(tabela)",
                "valor": valor_txt, "regra_id": regra_id,
                "tipo_regra": regra["tipo"], "esperado": esperado,
                "severidade": severidade, "rejeitada": severidade == "bloqueia",
                "mensagem": mensagem, "acao": acao,
                "detalhe": detalhe, "_indice": indice,
            })

    def registrar(regra, tabela, indice, coluna, valor, detalhe=""):
        registrar_lote(regra, tabela, coluna, [indice], [valor], [detalhe])

    for i, regra in enumerate(regras):
        if eh_pendente(regra) or regra.get("legada"):
            continue  # hipótese não se aplica; legada já foi executada no tratamento
        regra = {**regra, "_id": _id_regra(regra, i)}
        tabela, tipo = regra.get("tabela"), regra["tipo"]
        if tabela not in tabelas:
            continue
        df = tabelas[tabela]
        coluna = regra.get("coluna")
        if tipo == "volume":
            n = len(df)
            if (regra.get("minimo_linhas") is not None and n < regra["minimo_linhas"]) or \
                    (regra.get("maximo_linhas") is not None and n > regra["maximo_linhas"]):
                violacoes.append({
                    "tabela": tabela, "origem": origens.get(tabela, tabela), "linha": "-",
                    "chave": "", "coluna": "(tabela)", "valor": f"{n} linhas",
                    "regra_id": regra["_id"], "tipo_regra": tipo,
                    "esperado": _esperado(regra),
                    "severidade": regra.get("severidade", "bloqueia"),
                    "rejeitada": False,  # volume não rejeita linha: é do conjunto
                    "mensagem": regra.get("mensagem") or MENSAGEM_PADRAO[tipo],
                    "acao": regra.get("acao") or ACAO_PADRAO[tipo],
                    "detalhe": "volume do conjunto fora do declarado", "_indice": None})
            continue
        if tipo == "frescor":
            if coluna in df.columns and len(df):
                datas = pd.to_datetime(df[coluna], errors="coerce").dropna()
                if len(datas):
                    ref = _data(regra.get("referencia")) or referencia or pd.Timestamp.now()
                    idade = (pd.Timestamp(ref).normalize() - datas.max().normalize()).days
                    try:
                        max_dias = float(regra["max_dias"])
                    except (TypeError, ValueError):
                        max_dias = float("inf")  # validação já aponta; não quebra
                    if idade > max_dias or idade < -1:
                        # data futura além de 1 dia também é defeito:
                        # frescor não aprova dado de 2099
                        idx = datas.idxmax()
                        registrar(regra, tabela, idx, coluna, datas.max().date(),
                                  f"dado mais recente há {idade} dia(s)"
                                  if idade >= 0 else
                                  f"dado mais recente está {-idade} dia(s) "
                                  "no futuro")
            continue
        if tipo == "unicidade":
            declaradas = _lista(regra.get("colunas") or coluna)
            faltantes = [c for c in declaradas if c not in df.columns]
            if faltantes:
                # coluna faltante é erro de configuração, não subconjunto
                registrar(regra, tabela, df.index[0] if len(df) else None,
                          "+".join(declaradas), "",
                          f"coluna(s) da unicidade não existe(m): "
                          f"{', '.join(faltantes)}")
                continue
            cols = declaradas
            if cols and len(df):
                dup = df.duplicated(subset=cols, keep="first") & df[cols].notna().all(axis=1)
                idxs = df.index[dup]
                valores_dup = [" | ".join(map(str, linha)) for linha in
                               df.loc[dup, cols].itertuples(index=False, name=None)]
                registrar_lote(regra, tabela, "+".join(cols), idxs, valores_dup,
                               ["cópia repetida da chave (a primeira foi mantida)"] * len(idxs))
            continue
        if tipo == "referencial":
            ref_df = tabelas.get(regra.get("tabela_referencia"))
            ref_col = regra.get("coluna_referencia") or coluna
            if coluna in df.columns and ref_df is not None and ref_col in ref_df.columns:
                validos = {_chave_canonica(v)
                           for v in ref_df[ref_col].dropna()}
                orfa = ~_mascara_vazio(df[coluna]) & ~df[coluna].map(
                    _chave_canonica).isin(validos)
                registrar_lote(regra, tabela, coluna, df.index[orfa],
                               df.loc[orfa, coluna].tolist(),
                               ["chave órfã"] * int(orfa.sum()))
            continue
        if tipo == "condicional":
            # quando/entao como texto (ex.: "status == 'X'") é erro de
            # configuração já nomeado por validar_regras; aqui não quebra
            # com AttributeError cru — regra malformada simplesmente não
            # avalia, como regex inválida no tipo formato.
            q = regra.get("quando") if isinstance(regra.get("quando"), dict) else {}
            e = regra.get("entao") if isinstance(regra.get("entao"), dict) else {}
            if q.get("coluna") in df.columns and e.get("coluna") in df.columns:
                for idx in df.index:
                    if _vazio(df.at[idx, q["coluna"]]) or not _comparar(
                            df.at[idx, q["coluna"]], q.get("operador", "=="), q.get("valor")):
                        continue
                    valor = df.at[idx, e["coluna"]]
                    falhou = (e.get("obrigatoria") and _vazio(valor)) or (
                        e.get("valores") and not _vazio(valor)
                        and str(valor) not in {str(v) for v in e["valores"]}) or (
                        not _vazio(valor) and (
                            (e.get("minimo") is not None and not _comparar(valor, ">=", e["minimo"]))
                            or (e.get("maximo") is not None
                                and not _comparar(valor, "<=", e["maximo"]))))
                    if falhou:
                        registrar(regra, tabela, idx, e["coluna"], valor,
                                  f"condição: {q['coluna']}={df.at[idx, q['coluna']]}")
            continue
        if coluna not in df.columns:
            continue
        serie = df[coluna]
        if tipo == "obrigatoriedade":
            vazia = _mascara_vazio(serie)
            registrar_lote(regra, tabela, coluna, df.index[vazia],
                           serie[vazia].tolist())
        elif tipo == "dominio":
            permitidos = {_chave_canonica(v)
                          for v in regra.get("valores") or []}
            fora = ~_mascara_vazio(serie) & ~serie.map(
                _chave_canonica).isin(permitidos)
            registrar_lote(regra, tabela, coluna, df.index[fora], serie[fora].tolist())
        elif tipo == "faixa" and pd.api.types.is_numeric_dtype(serie) and all(
                regra.get(k) is None or isinstance(regra.get(k), (int, float))
                for k in ("minimo", "maximo")):
            num = pd.to_numeric(serie, errors="coerce")
            fora = pd.Series(False, index=serie.index)
            if regra.get("minimo") is not None:
                fora |= num < regra["minimo"]
            if regra.get("maximo") is not None:
                fora |= num > regra["maximo"]
            fora &= ~_mascara_vazio(serie)
            registrar_lote(regra, tabela, coluna, df.index[fora], serie[fora].tolist())
        elif tipo == "faixa":
            idxs, vals = [], []
            for idx, valor in serie.items():
                if _vazio(valor):
                    continue
                if (regra.get("minimo") is not None
                        and not _comparar(valor, ">=", regra["minimo"])) or (
                        regra.get("maximo") is not None
                        and not _comparar(valor, "<=", regra["maximo"])):
                    idxs.append(idx); vals.append(valor)
            registrar_lote(regra, tabela, coluna, idxs, vals)
        elif tipo == "formato":
            texto_padrao = str(regra.get("padrao") or regra.get("regex"))
            if _regex_perigosa(texto_padrao):
                continue  # ReDoS: validação já bloqueia; aqui não trava
            try:
                padrao = re.compile(texto_padrao)
            except re.error:
                continue  # regex inválida é problema de validação, não quebra
            texto = serie.astype(str).str.strip()
            # texto gigante fora do formato declarado não roda a regex
            fora = ~_mascara_vazio(serie) & (
                (texto.str.len() > 20_000)
                | ~texto.str.fullmatch(texto_padrao, na=False))
            registrar_lote(regra, tabela, coluna, df.index[fora], serie[fora].tolist())
        elif tipo == "comparacao":
            outra = regra.get("coluna_comparacao")
            for idx, valor in serie.items():
                alvo = df.at[idx, outra] if outra in df.columns else regra.get("valor")
                if not _vazio(valor) and not _vazio(alvo) and not _comparar(
                        valor, regra.get("operador", ">="), alvo):
                    registrar(regra, tabela, idx, coluna, valor,
                              f"{outra or 'valor'}={alvo}")
        elif tipo == "formula":
            try:
                tolerancia = float(regra.get("tolerancia", 0.01))
            except (TypeError, ValueError):
                tolerancia = 0.01
            for idx, valor in serie.items():
                if _vazio(valor):
                    continue
                esperado = _avaliar_expressao(str(regra.get("expressao") or ""),
                                              {c: df.at[idx, c] for c in df.columns})
                try:
                    valor_num = float(valor)
                except (TypeError, ValueError):
                    # total em texto não confere com fórmula nenhuma: viola
                    registrar(regra, tabela, idx, coluna, valor,
                              f"valor não é número para conferir com {regra.get('expressao')}")
                    continue
                if esperado is not None and abs(valor_num - esperado) > tolerancia:
                    registrar(regra, tabela, idx, coluna, valor,
                              f"esperado {esperado:.2f} por {regra['expressao']}")
    return violacoes


def indices_rejeitados(violacoes, tabela) -> set:
    """Índices de linha rejeitados (severidade bloqueia) de uma tabela."""
    return {v["_indice"] for v in violacoes
            if v["tabela"] == tabela and v["rejeitada"] and v["_indice"] is not None}


# --------------------------------------------------------------- perfilamento
_PADROES = [
    ("email", re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")),
    ("cpf", re.compile(r"^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$")),
    ("cep", re.compile(r"^\d{5}-?\d{3}$")),
    ("uf", re.compile(r"^[A-Z]{2}$")),
    ("telefone", re.compile(r"^\+?[\d\s()\-]{10,16}$")),
]


def _tipo_inferido(serie: pd.Series) -> str:
    valores = serie[~_mascara_vazio(serie)]
    if not len(valores):
        return "texto (sem valores)"
    if pd.api.types.is_bool_dtype(serie):
        return "booleano"
    if pd.api.types.is_datetime64_any_dtype(serie):
        return "data"
    if pd.api.types.is_numeric_dtype(serie):
        return "inteiro" if (valores % 1 == 0).all() else "numero"
    texto = valores.astype(str)
    for nome, padrao in _PADROES:
        if texto.str.fullmatch(padrao).mean() >= 0.95:
            return nome
    if pd.to_numeric(texto.str.replace(",", ".", regex=False),
                     errors="coerce").notna().mean() >= 0.95:
        return "numero (em texto)"
    if pd.to_datetime(texto, errors="coerce", format="mixed").notna().mean() >= 0.95:
        return "data (em texto)"
    return "texto"


def _padrao_formato(valores: pd.Series) -> tuple[str, float]:
    """Padrão dominante (ex.: AA-9999) e sua cobertura nos valores."""
    def forma(v):
        return re.sub(r"\d", "9", re.sub(r"[A-Za-zÀ-ÿ]", "A", str(v).strip()))
    formas = valores.astype(str).map(forma)
    if not len(formas):
        return "", 0.0
    contagens = formas.value_counts()
    dominante, contagem = contagens.index[0], contagens.iloc[0]
    return dominante, float(contagem / len(formas))


def perfilar_tabelas(tabelas: dict, declaradas=None, sensiveis=None,
                     chaves=None) -> tuple[list[dict], list[dict]]:
    """Perfil por coluna + regras SUGERIDAS (hipóteses, nunca aplicadas).

    ``declaradas``: {tabela: {coluna: {tipo, descricao}}} do YAML — o perfil
    mostra tipo declarado × inferido e só sugere o que ainda não é regra.
    Cada sugestão traz evidência, confiança (0–1) e o YAML pronto para
    confirmar (copiar para ``regras:`` sem o ``status: sugerida``).
    """
    declaradas = declaradas or {}
    sensiveis = sensiveis or {}
    chaves = chaves or {}
    perfil, sugestoes = [], []

    def sugerir(tabela, coluna, tipo, evidencia, confianca, regra_yaml):
        sugestoes.append({
            "tabela": tabela, "coluna": coluna, "tipo_sugerido": tipo,
            "evidencia": evidencia, "confianca": round(float(confianca), 2),
            "status": "HIPÓTESE — aguardando confirmação (não aplicada)",
            "yaml_para_confirmar": yaml.safe_dump(
                {"regras": [{**regra_yaml, "status": "sugerida"}]},
                allow_unicode=True, sort_keys=False).strip(),
        })

    for nt, df in tabelas.items():
        if df is None:
            continue
        colunas = [c for c in df.columns if not str(c).startswith("_")]
        for coluna in colunas:
            serie = df[coluna]
            n = len(df)
            vazios = _mascara_vazio(serie)
            nulos = int(vazios.sum()) if n else 0
            preenchidos = serie[~vazios]
            unicos = int(preenchidos.nunique(dropna=True))
            inferido = _tipo_inferido(_amostra(serie, 5_000))
            declarado = (declaradas.get(nt, {}).get(coluna) or {})
            numerica = pd.to_numeric(preenchidos, errors="coerce").dropna() \
                if inferido.startswith(("numero", "inteiro")) else pd.Series(dtype=float)
            datas = pd.to_datetime(preenchidos, errors="coerce", format="mixed").dropna() \
                if inferido.startswith("data") else pd.Series(dtype="datetime64[ns]")
            try:
                frequentes = preenchidos.value_counts().head(3)
            except TypeError:  # valor não-hasheável (lista/dict)
                frequentes = preenchidos.astype(str).value_counts().head(3)
            forma, cobertura_forma = _padrao_formato(_amostra(preenchidos, 5_000)) \
                if inferido in {"texto", "uf", "cep", "cpf", "email", "telefone"} else ("", 0.0)
            perfil.append({
                "tabela": nt, "coluna": coluna,
                "significado_declarado": declarado.get("descricao") or "(não declarado)",
                "tipo_declarado": declarado.get("tipo") or "(não declarado)",
                "tipo_inferido": inferido + " (hipótese)",
                "linhas": n, "nulos": nulos,
                "preenchido_pct": round(100 * (1 - nulos / n), 1) if n else 0.0,
                "unicos": unicos,
                "cardinalidade_pct": round(100 * unicos / len(preenchidos), 1)
                if len(preenchidos) else 0.0,
                "minimo": ("(oculto por privacidade)" if coluna in sensiveis
                           else float(numerica.min()) if len(numerica)
                           else str(datas.min().date()) if len(datas) else ""),
                "maximo": ("(oculto por privacidade)" if coluna in sensiveis
                           else float(numerica.max()) if len(numerica)
                           else str(datas.max().date()) if len(datas) else ""),
                "padrao_formato": forma, "cobertura_padrao_pct": round(100 * cobertura_forma, 1),
                "mais_frequentes": "(oculto por privacidade)" if coluna in sensiveis else
                "; ".join(f"{mascarar_texto_livre(str(v)) if sensiveis else v} ({c})"
                          for v, c in frequentes.items()),
                "possivel_chave": "sim (hipótese)" if n and nulos == 0 and unicos == n
                else "não",
            })
            if n < 5:
                continue
            ja_chave = coluna in _lista(chaves.get(nt))
            if nulos == 0 and not declarado.get("obrigatoria") and not ja_chave:
                sugerir(nt, coluna, "obrigatoriedade",
                        f"{n} de {n} linhas preenchidas (100%) nesta execução",
                        0.7 if n < 100 else 0.9,
                        {"id": f"{nt}.{coluna}.obrigatoriedade", "tipo": "obrigatoriedade",
                         "tabela": nt, "coluna": coluna, "severidade": "alerta"})
            if nulos == 0 and unicos == n and not ja_chave:
                sugerir(nt, coluna, "unicidade (possível chave)",
                        f"{unicos} valores distintos em {n} linhas, sem vazios",
                        0.85,
                        {"id": f"{nt}.{coluna}.unicidade", "tipo": "unicidade",
                         "tabela": nt, "coluna": coluna, "severidade": "alerta"})
            if 2 <= unicos <= 20 and len(preenchidos) >= 3 * unicos \
                    and not declarado.get("valores") and coluna not in sensiveis:
                valores = sorted(preenchidos.astype(str).unique())
                if sensiveis and any(mascarar_texto_livre(v) != v for v in valores):
                    pass  # domínio com dado pessoal dentro não vira sugestão publicada
                else:
                    sugerir(nt, coluna, "dominio",
                            f"só {unicos} valores distintos em {len(preenchidos)} linhas: "
                            + ", ".join(valores[:10]),
                            0.75,
                            {"id": f"{nt}.{coluna}.dominio", "tipo": "dominio", "tabela": nt,
                             "coluna": coluna, "valores": valores, "severidade": "alerta"})
            if len(numerica) >= 20 and declarado.get("minimo") is None \
                    and declarado.get("maximo") is None and not ja_chave:
                sugerir(nt, coluna, "faixa",
                        f"valores observados entre {numerica.min():g} e {numerica.max():g} "
                        f"em {len(numerica)} linhas (faixa observada, não regra de negócio)",
                        0.5,
                        {"id": f"{nt}.{coluna}.faixa", "tipo": "faixa", "tabela": nt,
                         "coluna": coluna, "minimo": float(numerica.min()),
                         "maximo": float(numerica.max()), "severidade": "alerta"})
            if len(datas):
                # data muito no futuro sem regra declarada passava em
                # silêncio e contaminava período/ML (A3: pedidos em 2028).
                # Hipótese de frescor declarada — nunca quarentena
                # inventada: confirmar a regra é decisão de quem conhece
                # o negócio (vencimento/ferias futuras podem ser legítimos).
                hoje = pd.Timestamp.now().normalize()
                if datas.max() > hoje + pd.Timedelta(days=366):
                    futuras = int((datas > hoje + pd.Timedelta(days=1)).sum())
                    sugerir(nt, coluna, "frescor (data futura)",
                            f"{futuras} linha(s) com data no futuro, a mais "
                            f"distante em {datas.max().date()} (hoje: "
                            f"{hoje.date()}); sem regra declarada, elas "
                            "entram na análise e esticam o período",
                            0.8,
                            {"id": f"{nt}.{coluna}.data_futura",
                             "tipo": "frescor", "tabela": nt,
                             "coluna": coluna, "max_dias": 36500,
                             "severidade": "alerta",
                             "mensagem": "Data muito no futuro: conferir "
                                         "se é erro de digitação/carga ou "
                                         "compromisso futuro legítimo."})
            if inferido in {"email", "cpf", "cep", "uf"} and not declarado.get("tipo"):
                sugerir(nt, coluna, f"formato ({inferido})",
                        f"≥95% dos valores seguem o formato de {inferido}",
                        0.9,
                        {"id": f"{nt}.{coluna}.formato", "tipo": "formato", "tabela": nt,
                         "coluna": coluna,
                         "padrao": dict(_PADROES)[inferido].pattern,
                         "severidade": "alerta"})
        # possíveis relacionamentos: coluna com nome de chave de outra tabela
        for coluna in colunas:
            for outra, df_outra in tabelas.items():
                if outra == nt or df_outra is None or coluna not in df_outra.columns:
                    continue
                if coluna not in _lista(chaves.get(outra)):
                    continue
                valores = set(df[coluna].dropna().astype(str))
                referencia = set(df_outra[coluna].dropna().astype(str))
                if valores and len(valores & referencia) / len(valores) >= 0.9:
                    sugerir(nt, coluna, "referencial",
                            f"{len(valores & referencia)} de {len(valores)} valores "
                            f"distintos existem em {outra}.{coluna} (chave declarada lá)",
                            0.9,
                            {"id": f"{nt}.{coluna}.referencial", "tipo": "referencial",
                             "tabela": nt, "coluna": coluna, "tabela_referencia": outra,
                             "coluna_referencia": coluna, "severidade": "alerta"})
        # fórmula exata entre colunas numéricas: c = a * b ou c = a + b
        # teto anti-explosão combinatória (100 colunas numéricas = 161 mil
        # trios) e amostra: sugestão é hipótese, não precisa da tabela toda
        numericas = [c for c in colunas
                     if pd.api.types.is_numeric_dtype(df[c])
                     and c not in _lista(chaves.get(nt))][:30]
        base_formula = _amostra(df, 20_000) if len(df) > 20_000 else df
        # pré-filtro em amostra pequena (500 linhas) com arrays float:
        # trio que não fecha na amostra não é conferido na base toda —
        # 30 colunas numéricas deixam de custar 19s
        amostra = _amostra(base_formula, 500)
        arrays_amostra = {c: pd.to_numeric(amostra[c], errors="coerce")
                          .astype(float).to_numpy() for c in numericas}
        arrays_base = {c: pd.to_numeric(base_formula[c], errors="coerce")
                       .astype(float).to_numpy() for c in numericas}
        for alvo in numericas:
            for a in numericas:
                for b in numericas:
                    if len({alvo, a, b}) < 3 or a >= b:
                        continue
                    mascara = ~(np.isnan(arrays_amostra[alvo])
                                | np.isnan(arrays_amostra[a])
                                | np.isnan(arrays_amostra[b]))
                    if mascara.sum() < 10:
                        continue
                    for simbolo, calculado in (
                            ("*", arrays_amostra[a] * arrays_amostra[b]),
                            ("+", arrays_amostra[a] + arrays_amostra[b])):
                        if not np.allclose(arrays_amostra[alvo][mascara],
                                           calculado[mascara], atol=0.01):
                            continue
                        mascara_base = ~(np.isnan(arrays_base[alvo])
                                         | np.isnan(arrays_base[a])
                                         | np.isnan(arrays_base[b]))
                        calculado_base = (arrays_base[a] * arrays_base[b]
                                          if simbolo == "*"
                                          else arrays_base[a] + arrays_base[b])
                        if mascara_base.sum() < 10 or not np.allclose(
                                arrays_base[alvo][mascara_base],
                                calculado_base[mascara_base], atol=0.01):
                            continue
                        n_base = int(mascara_base.sum())
                        sugerir(nt, alvo, "formula",
                                f"{alvo} = {a} {simbolo} {b} exato em "
                                + (f"{n_base} linhas conferidas (amostra da tabela)"
                                   if len(df) > 20_000
                                   else f"{n_base} de {n_base} linhas"),
                                0.95,
                                {"id": f"{nt}.{alvo}.formula", "tipo": "formula",
                                 "tabela": nt, "coluna": alvo,
                                 "expressao": f"{a} {simbolo} {b}",
                                 "tolerancia": 0.01, "severidade": "alerta"})
    # uma sugestão por (tabela, coluna, tipo)
    vistos, unicas = set(), []
    for s in sugestoes:
        chave = (s["tabela"], s["coluna"], s["tipo_sugerido"])
        if chave not in vistos:
            vistos.add(chave)
            unicas.append(s)
    return perfil, sorted(unicas, key=lambda s: -s["confianca"])


# ------------------------------------------------- contexto, auditoria, score
def montar_qualidade(*, nome, esteira, tabelas, regras_aplicadas, regras_pendentes,
                     violacoes, perfil, sugestoes, linhagem_etapas, catalogo,
                     mascaramento, config, comando=None, responsavel=None,
                     contagens=None, arquivos=None, historico_anterior=None) -> dict:
    """Pacote único de qualidade que alimenta erros, governança, capa e score."""
    bloqueios = [v for v in violacoes if v["severidade"] == "bloqueia"]
    alertas = [v for v in violacoes if v["severidade"] == "alerta"]
    linhas_rejeitadas = {(v["tabela"], v["_indice"]) for v in bloqueios
                         if v["_indice"] is not None}
    # quem chama conhece a quarentena legada (sem índice): ela também conta
    total_rejeitadas = (contagens or {}).get("linhas_rejeitadas",
                                             len(linhas_rejeitadas))
    agora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    registro = {
        "executado_em_utc": agora, "nome": nome, "esteira": esteira,
        "quem": responsavel or _quem(), "comando": comando or " ".join(sys.argv),
        "versao_config": versao_config(config),
        "regras_aplicadas": len(regras_aplicadas),
        "hipoteses_pendentes": len(sugestoes) + len(regras_pendentes),
        "violacoes_bloqueia": len(bloqueios), "violacoes_alerta": len(alertas),
        "linhas_rejeitadas": total_rejeitadas,
        **(contagens or {}),
    }
    return {
        "nome": nome, "esteira": esteira, "registro": registro,
        "violacoes": violacoes, "perfil": perfil, "sugestoes": sugestoes,
        "regras_aplicadas": regras_aplicadas, "regras_pendentes": regras_pendentes,
        "linhagem_etapas": linhagem_etapas, "catalogo": catalogo,
        "mascaramento": mascaramento, "arquivos": arquivos or {},
        "historico": list(historico_anterior or []) + [registro],
        "resumo": {
            "violacoes": len(violacoes), "bloqueia": len(bloqueios),
            "alerta": len(alertas), "linhas_rejeitadas": total_rejeitadas,
            "regras_aplicadas": len(regras_aplicadas),
            "hipoteses_pendentes": len(sugestoes) + len(regras_pendentes),
            "versao_config": registro["versao_config"],
        },
    }


def _quem() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return os.environ.get("USER") or "não informado"


def gravar_auditoria_jsonl(caminho, qualidade: dict) -> Path:
    """Anexa o registro da execução ao JSONL de auditoria (nunca reescreve)."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    prefixo = ""
    if caminho.exists() and caminho.stat().st_size:
        with caminho.open("rb") as fh:
            fh.seek(-1, 2)
            prefixo = "" if fh.read() == b"\n" else "\n"  # isola linha truncada
    with caminho.open("a", encoding="utf-8") as fh:
        fh.write(prefixo + json.dumps({**qualidade["registro"],
                             "resumo": qualidade["resumo"],
                             "linhagem_etapas": qualidade["linhagem_etapas"],
                             "arquivos": qualidade["arquivos"]},
                            ensure_ascii=False, default=str) + "\n")
    return caminho


def ler_historico_jsonl(caminho, limite=50) -> list[dict]:
    caminho = Path(caminho)
    if not caminho.exists():
        return []
    # rodada morta no meio do append deixa a última linha truncada: ela é
    # ignorada, o histórico válido continua (não derruba a próxima rodada)
    linhas = []
    for linha in caminho.read_text(encoding="utf-8", errors="replace").splitlines():
        if linha.strip():
            try:
                linhas.append(json.loads(linha))
            except json.JSONDecodeError:
                continue
    if limite is None or limite <= 0:
        return []
    return linhas[-limite:]


def escrever_regras_sugeridas_yaml(caminho, sugestoes, regras_pendentes=None) -> Path:
    """YAML das hipóteses: confirmar = copiar p/ a config sem 'status: sugerida'."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    cabecalho = (
        "# REGRAS SUGERIDAS (hipóteses do perfilamento) — NADA aqui está aplicado.\n"
        "# Para confirmar uma regra: copie o bloco para 'regras:' do projeto/fonte\n"
        "# no YAML de configuração, apague a linha 'status: sugerida', ajuste a\n"
        "# severidade (bloqueia/alerta) e rode de novo. Sem confirmação, a\n"
        "# sugestão continua sendo só hipótese com evidência e confiança.\n\n")
    blocos = []
    for s in sugestoes:
        blocos.append(f"# {s['tabela']}.{s['coluna']} — {s['tipo_sugerido']} "
                      f"(confiança {s['confianca']:.2f})\n# Evidência: {s['evidencia']}\n"
                      + s["yaml_para_confirmar"])
    for regra in regras_pendentes or []:
        blocos.append("# Declarada como sugerida na config (pendente de confirmação)\n"
                      + yaml.safe_dump({"regras": [regra]}, allow_unicode=True,
                                       sort_keys=False).strip())
    caminho.write_text(cabecalho + ("\n\n".join(blocos) or "# Nenhuma hipótese nesta execução.")
                       + "\n", encoding="utf-8")
    return caminho


def montar_catalogo(declaradas: dict, tabelas: dict) -> list[dict]:
    """Catálogo: significado/tipo só quando declarados; resto é '(não declarado)'."""
    catalogo = []
    for nt, df in (tabelas or {}).items():
        meta_tab = declaradas.get(nt) or {}
        catalogo.append({
            "Tabela": nt, "Coluna": "(tabela inteira)",
            "Significado declarado": meta_tab.get("descricao") or "(não declarado)",
            "Tipo declarado": meta_tab.get("papel") or "(não declarado)",
            "Chave declarada": ", ".join(map(str, _lista(meta_tab.get("chave"))))
            or "(não declarada)",
            "Linhas": len(df) if df is not None else 0,
        })
        colunas = [c for c in (df.columns if df is not None else [])
                   if not str(c).startswith("_")]
        for coluna in colunas:
            meta = (meta_tab.get("colunas") or {}).get(coluna) or {}
            catalogo.append({
                "Tabela": nt, "Coluna": coluna,
                "Significado declarado": meta.get("descricao") or "(não declarado)",
                "Tipo declarado": meta.get("tipo") or "(não declarado)",
                "Chave declarada": "sim" if coluna in _lista(meta_tab.get("chave")) else "",
                "Linhas": len(df) if df is not None else 0,
            })
    return catalogo


def violacoes_legadas(erros_detalhados, duplicadas, sensiveis=None) -> list[dict]:
    """Erros do tratamento legado (planilha) no formato único de violação."""
    violacoes = []
    for item in erros_detalhados or []:
        problema = str(item.get("problema", ""))
        tipo = ("obrigatoriedade" if "obrigatória" in problema or "ausente" in problema
                else "faixa" if "faixa" in problema
                else "dominio" if "lista" in problema else "formato")
        violacoes.append({
            "tabela": item.get("tabela", ""), "origem": item.get("arquivo", ""),
            "linha": item.get("linha"), "chave": "", "coluna": item.get("campo", ""),
            "valor": "(vazio)" if _vazio(item.get("valor_recebido"))
            else mascarar_valor(item.get("valor_recebido"),
                                (sensiveis or {}).get(item.get("campo")))
            if item.get("campo") in (sensiveis or {})
            else mascarar_texto_livre(str(item.get("valor_recebido")))
            if sensiveis and item.get("valor_recebido") is not None
            else str(item.get("valor_recebido"))[:250],
            "regra_id": f"{item.get('tabela')}.{item.get('campo')}.{tipo}",
            "tipo_regra": tipo, "esperado": "regra declarada da coluna no YAML",
            "severidade": "bloqueia", "rejeitada": True, "mensagem": problema,
            "acao": ACAO_PADRAO[tipo], "detalhe": "", "_indice": None})
    for nt, df in (duplicadas or {}).items():
        if df is None or not len(df):
            continue
        for _, linha in df.iterrows():
            violacoes.append({
                "tabela": nt, "origem": linha.get("arquivo", ""),
                "linha": linha.get("linha"), "chave": "", "coluna": "(chave)",
                "valor": "cópia repetida", "regra_id": f"{nt}.chave.unicidade",
                "tipo_regra": "unicidade", "esperado": "uma linha por chave declarada",
                "severidade": "bloqueia", "rejeitada": True,
                "mensagem": MENSAGEM_PADRAO["unicidade"],
                "acao": ACAO_PADRAO["unicidade"], "detalhe": "", "_indice": None})
    return violacoes
