"""Dicionário DAX completo de cada projeto, gerado do modelo publicado.

Princípio anti-adivinhação: só entra como medida OFICIAL o que o modelo
publicado suporta (tabela/coluna declarada e presente). Medida que depende
de regra de negócio não declarada (meta, tabela de previsão) sai marcada
como SUGESTÃO a confirmar, nunca como oficial, e fica fora do arquivo .dax
de colar.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pandas as pd

from motor_lake import config as cfg

FAMILIAS = [
    "Base", "Participação e concentração", "Tempo", "Comparativos e metas",
    "Dimensões", "Fluxo (entrada e saída)", "Qualidade", "Machine Learning",
]

# palavras que indicam medida de média (somar não faz sentido) — PT/EN/ES:
# projeto em inglês/espanhol tinha average_score somado e amount sem moeda
_MEDIA = re.compile(r"(^|_)(nota|nps|csat|satisfacao|media|tempo|horas|minutos|dias|preco|taxa|pct|percentual|idade|avaliacao|average|avg|rating|score|rate|price|promedio|calificacion|precio)(_|$)", re.IGNORECASE)
_MOEDA = re.compile(r"(valor|receita|faturamento|preco|custo|lucro|desconto|frete|salario|total|mrr|ticket|amount|revenue|price|cost|salary|income|profit|discount|freight|importe|precio|ingresos?|coste|gasto|salario)", re.IGNORECASE)
from motor_lake.lgpd import eh_coluna_pessoal as _eh_pessoal

# Agregação declarada da medida (modelo.fatos.<fato>.medidas): só "soma" e
# "contagem" são aditivas. Média, distintos, único, mínimo, máximo e
# percentual NÃO somam entre linhas/recortes — gerar "Total X = SUM(...)"
# oficial para elas é número bonito e errado (somar cupons distintos por
# pedido, 2+1, dá 3 quando os distintos reais são 2). "semiaditiva"
# (estoque/saldo de foto/snapshot) soma entre dimensões, nunca no tempo:
# o oficial é o último valor no tempo. Nome de nota/preço/taxa/estoque
# também bloqueia a soma mesmo se declarada "soma" (preco_total, com
# "total" no nome, continua aditivo: é o total, não o preço unitário).
_AGREGACOES_NAO_ADITIVAS = {"media", "distintos", "unico", "minimo",
                            "maximo", "percentual", "semiaditiva"}
_TOKENS_MEDIA = {"nota", "nps", "csat", "ces", "satisfacao", "media",
                 "preco", "taxa", "pct", "percentual", "idade",
                 "avaliacao", "average", "avg", "rating", "score",
                 "rate", "price", "promedio", "calificacion", "precio"}
_TOKENS_SEMIADITIVA = {"estoque", "inventario", "inventory", "stock"}


def _tokens(coluna: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", str(coluna).lower()) if t}


def _agregacao_efetiva(coluna: str, declarada) -> str:
    """Agregação que manda no DAX oficial desta coluna.

    A declaração vence, exceto quando ela pede soma de algo que por nome
    não soma (nota/preço/taxa viram média; estoque/saldo de foto vira
    semi-aditiva). Sem declaração conhecida, vale "soma" — salvo o nome
    denunciar média/semi-aditiva.
    """
    agg = str(declarada or "soma").strip().lower().replace("-", "_")
    if agg in ("semi_aditiva", "semi", "snapshot", "ultimo_valor"):
        agg = "semiaditiva"
    if agg not in _AGREGACOES_NAO_ADITIVAS | {"soma", "contagem"}:
        agg = "soma"
    if agg in _AGREGACOES_NAO_ADITIVAS or agg == "contagem":
        return agg
    tokens = _tokens(coluna)
    if tokens & _TOKENS_SEMIADITIVA or (
            "saldo" in tokens
            and tokens <= {"saldo", "final", "atual", "estoque", "conta",
                           "bancario", "de", "do", "da"}):
        return "semiaditiva"
    if tokens & _TOKENS_MEDIA and "total" not in tokens:
        return "media"
    return "soma"


def _legivel(nome: str) -> str:
    texto = str(nome).replace("_", " ").strip()
    return texto[:1].upper() + texto[1:] if texto else texto


def _tab(tabela: str) -> str:
    """Nome de tabela DAX: apóstrofo interno é dobrado ('d''loja')."""
    return "'" + str(tabela).replace("'", "''") + "'"


def _col(coluna: str) -> str:
    """Nome de coluna DAX: ']' interno é dobrado ([valor]]total])."""
    return "[" + str(coluna).replace("]", "]]") + "]"


def _ref(tabela: str, coluna: str) -> str:
    return f"{_tab(tabela)}{_col(coluna)}"


def _mref(nome_medida: str) -> str:
    return _col(nome_medida)


def _nome_seguro(nome: str) -> str:
    """Nome de medida sem caracteres que quebram a referência [nome].

    '=' no nome (coluna 'valor=total') fazia a definição virar duas
    expressões; '/' no início viraria comentário no arquivo .dax.
    """
    texto = re.sub(r"[\[\]=\r\n\t]+", " ", str(nome))
    texto = re.sub(r"\s+", " ", texto).strip()
    texto = texto.lstrip("/").strip()
    return texto or "Medida"


def _literal_numero_dax(numero) -> str:
    """Número como literal DAX decimal puro (sem notação científica)."""
    from decimal import Decimal

    try:
        valor = float(numero)
    except (TypeError, ValueError):
        return "0"
    if valor != valor or valor in (float("inf"), float("-inf")):
        return "0"  # NaN/Infinity não são literais DAX válidos
    return format(Decimal(str(valor)), "f")


def _literal_texto_dax(texto: str) -> str:
    """Texto como literal DAX: aspas dobradas, quebra de linha via UNICHAR."""
    partes, atual = [], ""
    for ch in str(texto):
        if ord(ch) < 32 or ord(ch) == 127:
            if atual:
                partes.append('"' + atual.replace('"', '""') + '"')
                atual = ""
            partes.append(f"UNICHAR({ord(ch)})")
        else:
            atual += ch
    if atual or not partes:
        partes.append('"' + atual.replace('"', '""') + '"')
    return " & ".join(partes)


def _formato(coluna: str, padrao: str = "Número", simbolo: str = "R$") -> str:
    if _MOEDA.search(coluna):
        return f"Moeda ({simbolo})"
    if re.search(r"(pct|percentual|taxa|participacao)", coluna, re.IGNORECASE):
        return "Percentual"
    return padrao


def _colunas(df) -> list[str]:
    if df is None:
        return []
    if isinstance(df, (list, tuple)):
        return [str(c) for c in df]
    return [str(c) for c in df.columns]


def _numerica(df, coluna: str) -> bool:
    if df is None or isinstance(df, (list, tuple)) or coluna not in df:
        return True  # sem o dado na mão (SQL), vale a declaração da medida
    return bool(pd.api.types.is_numeric_dtype(df[coluna]))


def _persona(familia: str, nome: str, personas: dict | None = None) -> str:
    """Quem pede esta medida na reunião: persona dona da pergunta.

    Os rótulos são do PROJETO (``analise.personas: {gerencia: ..., fluxo: ...}``):
    cada negócio chama suas áreas do seu jeito. Sem declarar, usa nomes
    genéricos — nunca presume que é comércio ou RH.
    """
    personas = personas or {}
    texto = nome.lower()
    if familia == "Fluxo (entrada e saída)" or any(
            p in texto for p in ("turnover", "rotatividade", "admitid", "demitid", "quadro")):
        return personas.get("fluxo") or "Gestão"
    if familia == "Qualidade" or texto.startswith(("linhas", "membros", "% sem", "% vazio", "duplicadas")):
        return "Operação"
    if any(p in texto for p in ("margem", "meta", "atingimento", "acumulado", "ytd", "ano fiscal")):
        return "Financeiro"
    if familia in ("Participação e concentração",) or any(
            p in texto for p in ("ranking", "top 5", "ticket", "oportunidade", "maior ", "menor ")):
        return personas.get("gerencia") or "Gerência"
    if familia in ("Tempo", "Machine Learning", "Comparativos e metas"):
        return "Diretoria"
    return "Diretoria"


class _Catalogo:
    def __init__(self, projeto_nome: str, reservados=(), personas=None):
        self.projeto = projeto_nome
        self.personas = personas or {}
        self.medidas: list[dict] = []
        # medida não pode colidir com outra medida nem com nome de coluna/tabela
        self._nomes: set[str] = {str(r).strip().lower() for r in reservados if str(r).strip()}

    def prever_nome(self, nome: str) -> str:
        """Nome final que add() daria (saneado e sem colisão), sem registrar."""
        nome = _nome_seguro(nome)
        base, nome_final, n = nome, nome, 2
        while nome_final.lower() in self._nomes:
            nome_final = f"{base} ({n})"
            n += 1
        return nome_final

    def add(self, familia, nome, dax, responde, formato="Número", dependencias="",
            exemplo="", armadilha="", status="oficial", tabela=""):
        nome = _nome_seguro(nome)
        # o DAX nasce com o nome original; se ele foi saneado, acompanha
        if not dax.startswith(f"{nome} =") and " = " in dax and not dax.startswith("//"):
            dax = nome + dax[dax.index(" = "):]
        base, nome_final, n = nome, nome, 2
        while nome_final.lower() in self._nomes:
            nome_final = f"{base} ({n})"
            n += 1
        self._nomes.add(nome_final.lower())
        # o nome técnico dentro do DAX acompanha o nome final (sem duplicar)
        if nome_final != nome and dax.startswith(f"{nome} ="):
            dax = nome_final + dax[len(nome):]
        self.medidas.append({
            "familia": familia, "nome": nome_final, "nome_leigo": nome_final,
            "dax": dax, "responde": responde, "formato": formato,
            "dependencias": dependencias, "exemplo": exemplo,
            "armadilha": armadilha, "status": status, "tabela": tabela,
            "persona": _persona(familia, nome_final, self.personas),
        })
        return nome_final


def _calendario_confiavel(calendario, projeto) -> tuple[bool, str]:
    """Time intelligence oficial só com calendário contínuo e comprovado.

    DataFrame: confere unicidade e continuidade diária. Lista de colunas
    (SQL, sem o dado na mão): só vale se o relacionamento fato-calendário
    foi declarado no modelo; sem prova, vira sugestão, nunca oficial.
    """
    if calendario is None or not _colunas(calendario):
        return False, "sem tabela de calendário no modelo"
    if isinstance(calendario, (list, tuple)):
        if (projeto.get("modelo") or {}).get("calendario_relacionado"):
            return True, ""
        return False, "calendário sem relacionamento declarado com o fato"
    if "data" not in calendario or len(calendario) == 0:
        return False, "calendário sem coluna de data"
    datas = pd.to_datetime(calendario["data"], errors="coerce").dropna()
    if len(datas) != len(calendario) or datas.duplicated().any():
        return False, "calendário com data vazia ou duplicada"
    ordenadas = datas.sort_values()
    if len(ordenadas) > 1 and (ordenadas.diff().dropna() != pd.Timedelta(days=1)).any():
        return False, "calendário com buracos (dias faltando)"
    return True, ""


def _fim_ano_fiscal(projeto) -> str | None:
    bruto = ((projeto.get("analise") or {}).get("ano_fiscal_fim")
             or (projeto.get("modelo") or {}).get("ano_fiscal_fim"))
    if not bruto:
        return None
    texto = str(bruto).strip()
    if re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", texto):
        mes, dia = int(texto[:2]), int(texto[3:])
        # 02-29/02-30/04-31 não existem todo ano: DATESYTD recusaria a medida
        if dia <= (28 if mes == 2 else 30 if mes in (4, 6, 9, 11) else 31):
            return texto
    return None


def montar_catalogo(nome, projeto, dims, fatos, calendario=None, silver=None, ml=None,
                    nome_calendario="dim_calendario", pontes=None):
    """Catálogo DAX do modelo publicado (fato/dimensões/calendário)."""
    projeto = projeto or {}
    modelo_cfg = projeto.get("modelo") or {}
    fatos_cfg = modelo_cfg.get("fatos") or {}
    dims_cfg = modelo_cfg.get("dimensoes") or {}
    dims, fatos = dims or {}, fatos or {}
    pontes = pontes or {}
    tem_cal, motivo_cal = _calendario_confiavel(calendario, projeto)
    fim_fiscal = _fim_ano_fiscal(projeto)
    reservados = [c for df in {**dims, **fatos, **pontes}.values()
                  for c in _colunas(df)]
    reservados += list(dims) + list(fatos) + list(pontes)
    cat = _Catalogo(nome, reservados, (projeto.get("analise") or {}).get("personas"))
    analise_cfg = projeto.get("analise") if isinstance(projeto.get("analise"), dict) else {}
    simbolo = cfg.simbolo_moeda(projeto)

    def formato(coluna, padrao="Número"):
        return _formato(coluna, padrao, simbolo)
    dax_cfg = analise_cfg.get("dax") if isinstance(analise_cfg.get("dax"), dict) else {}
    limite_bruto = dax_cfg.get("limite_rankings_por_fato")
    limite_rankings = limite_bruto if isinstance(limite_bruto, int) \
        and not isinstance(limite_bruto, bool) and limite_bruto >= 0 else 36
    principais: dict[str, str] = {}  # fato -> nome da medida principal
    apelidos: dict[str, str] = {}  # nome declarado -> nome final no catálogo
    somas_por_fato: dict[str, list[str]] = {}
    # metadados do catálogo: é o que validar_catalogo usa como trava de
    # produção (referência inexistente, soma de não-aditiva, time
    # intelligence de fato sem ligação com o calendário)
    modelo_publicado: dict[str, list[str]] = {
        n: _colunas(df)
        for n, df in {**dims, **fatos, **pontes}.items()}
    if calendario is not None and _colunas(calendario):
        modelo_publicado[nome_calendario] = _colunas(calendario)
    agregacoes_meta: dict[str, dict[str, str]] = {}
    fatos_calendario: list[str] = []
    basicas: list[str] = []  # DAX básico oficial (o HTML consome daqui)

    for nf, df in fatos.items():
        fcfg = fatos_cfg.get(nf) or {}
        cols = _colunas(df)
        declaradas = cfg.normalizar_medidas(fcfg.get("medidas"))
        medidas = [m for m in declaradas if m in cols and _numerica(df, m)]
        # medida declarada que não vira oficial (coluna mascarada por
        # LGPD, ex.: salario_* texto '1***', ou ausente do publicado)
        # NÃO some em silêncio: ausência declarada nomeada no catálogo
        # e comentário no .dax (A2)
        for m in declaradas:
            if m in medidas:
                continue
            if m not in cols:
                motivo = f"coluna {m} não está no fato publicado {nf}"
            elif not isinstance(df, (list, tuple)) and \
                    df[m].astype(str).str.contains(r"\*\*\*", regex=True).any():
                motivo = (f"coluna {m} está mascarada por privacidade "
                          f"(LGPD) no fato publicado {nf}: valor "
                          "individual não publicado, soma não é "
                          "recalculável do modelo")
            else:
                motivo = f"coluna {m} não é numérica no fato publicado {nf}"
            cat.add("Base", f"{_legivel(m)} (ausente)",
                    f"// AUSENTE: {motivo}. Nenhuma medida oficial foi "
                    "gerada para ela; agregue por relatório publicado "
                    "ou declare coluna não pessoal.",
                    f"Medida de {_legivel(m).lower()} não gerada: {motivo}.",
                    formato(m), motivo,
                    "Declarar a métrica sobre relatório agregado publicado.",
                    "Somar texto mascarado no Power BI devolveria erro ou "
                    "número errado em silêncio.",
                    status="sugestao", tabela=nf)
        # peso declarado da média ponderada: pesos: {nota: quantidade}
        pesos_cfg = fcfg.get("pesos") if isinstance(fcfg.get("pesos"), dict) else {}
        rotulo = _legivel(nf.removeprefix("fato_"))
        nome_linhas = cat.add(
            "Base", f"Linhas {rotulo}", f"Linhas {rotulo} = COUNTROWS({_tab(nf)})",
            f"Quantos registros de {rotulo.lower()} existem no recorte escolhido.",
            "Inteiro", nf, "Cartão com o total; confira contra o relatório completo.",
            "Respeita todos os filtros da página: é o denominador das participações.", tabela=nf)
        basicas.append(cat.medidas[-1]["dax"])
        principais[nf] = nome_linhas
        somas_por_fato[nf] = []
        nao_aditivas_oficiais: list[str] = []
        agregacoes_meta[nf] = {}
        # fato ligado ao calendário: declaração explícita (esteira SQL,
        # relacionamento publicado) ou data ativa declarada com a coluna
        # "data" publicada (esteira de arquivos renomeia a data ativa
        # para "data" e cria a relação). Sem essa prova, time
        # intelligence oficial não sai — vira sugestão nomeando o motivo.
        if "calendario_relacionado" in fcfg:
            ligado_calendario = bool(fcfg.get("calendario_relacionado"))
        else:
            ligado_calendario = bool(fcfg.get("data")) and "data" in cols
        if ligado_calendario:
            fatos_calendario.append(nf)
        coluna_data_fato = "data" if "data" in cols else (
            fcfg.get("data") if fcfg.get("data") in cols else None)
        for m in medidas:
            leg = _legivel(m)
            agg = _agregacao_efetiva(m, declaradas.get(m))
            agregacoes_meta[nf][m] = agg
            peso = pesos_cfg.get(m)
            peso_valido = bool(peso) and peso in cols and peso != m \
                and _numerica(df, peso)
            principal_medida = None

            def _media_oficial():
                if peso_valido:
                    nome_m = f"Média ponderada {leg} ({rotulo})"
                    return cat.add(
                        "Base", nome_m,
                        f"{nome_m} = DIVIDE(SUMX({_tab(nf)}, "
                        f"{_ref(nf, m)} * {_ref(nf, peso)}), SUM({_ref(nf, peso)}))",
                        f"Média de {leg.lower()} ponderada por "
                        f"{_legivel(peso).lower()} (peso declarado): linha com "
                        "mais peso conta mais, como na média de notas por aluno.",
                        formato(m), f"{_ref(nf, m)}; {_ref(nf, peso)}",
                        "Compare a média ponderada entre categorias para achar "
                        "onde o valor típico é maior.",
                        "Ponderada pelo peso declarado na configuração; peso "
                        "errado ou vazio distorce a média em silêncio.",
                        tabela=nf)
                nome_m = f"Média {leg} ({rotulo})"
                return cat.add(
                    "Base", nome_m,
                    f"{nome_m} = AVERAGE({_ref(nf, m)})",
                    f"Média simples de {leg.lower()} por linha do fato, no "
                    "recorte escolhido (sem ponderação: cada linha conta igual).",
                    formato(m), _ref(nf, m),
                    "Compare a média entre categorias para achar onde o valor "
                    "por linha é maior.",
                    "Média SIMPLES, sem peso declarado: se as linhas têm "
                    "tamanhos diferentes (ex.: nota de turmas com quantidades "
                    "diferentes de alunos), declare pesos: "
                    f"{{{m}: <coluna_peso>}} no fato para a média ponderada "
                    "oficial; somar esta coluna não tem sentido.",
                    tabela=nf)

            def _extremo(rot_ext, func, leitura, cuidado):
                nome_e = f"{rot_ext} {leg} ({rotulo})"
                return cat.add(
                    "Base", nome_e, f"{nome_e} = {func}({_ref(nf, m)})",
                    leitura, formato(m), _ref(nf, m),
                    "Acha o piso/teto: valor zerado, negativo ou gigante aqui "
                    "costuma ser erro de origem.",
                    cuidado, tabela=nf)

            if agg in ("soma", "contagem"):
                soma = cat.add(
                    "Base", f"Total {leg} ({rotulo})",
                    f"Total {leg} ({rotulo}) = SUM({_ref(nf, m)})",
                    f"Quanto {leg.lower()} soma no recorte escolhido.",
                    formato(m), _ref(nf, m),
                    f"Cartão ou barra por dimensão: onde {leg.lower()} se concentra.",
                    "Medida aditiva declarada: soma entre linhas, dimensões e "
                    "tempo. Confira o grão antes de somar com outro fato.",
                    tabela=nf)
                principal_medida = soma
                somas_por_fato[nf].append(soma)
                if principais[nf] == nome_linhas:
                    # a primeira medida aditiva é a principal do fato
                    principais[nf] = soma
                _media_oficial()
                _extremo("Menor", "MIN",
                         f"O menor {leg.lower()} encontrado no recorte.",
                         "Um único registro errado derruba o mínimo: confira "
                         "no relatório de erros.")
                _extremo("Maior", "MAX",
                         f"O maior {leg.lower()} encontrado no recorte.",
                         "Um único registro errado infla o máximo: confira "
                         "no relatório de erros.")
            elif agg in ("media", "unico"):
                # nota/preço/taxa e valor único do grão (frete do pedido):
                # oficial é a média (ponderada se houver peso), nunca a soma
                principal_medida = _media_oficial()
                nao_aditivas_oficiais.append(principal_medida)
                _extremo("Menor", "MIN",
                         f"O menor {leg.lower()} encontrado no recorte.",
                         "Um único registro errado derruba o mínimo: confira "
                         "no relatório de erros.")
                _extremo("Maior", "MAX",
                         f"O maior {leg.lower()} encontrado no recorte.",
                         "Um único registro errado infla o máximo: confira "
                         "no relatório de erros.")
            elif agg == "minimo":
                principal_medida = _extremo(
                    "Menor", "MIN",
                    f"O menor {leg.lower()} do recorte (a coluna já guarda o "
                    "mínimo de cada linha do grão; o mínimo dos mínimos é o "
                    "mínimo geral).",
                    "Somar ou tirar média de mínimos não recompõe nada: só o "
                    "MIN desta coluna é oficial.")
                nao_aditivas_oficiais.append(principal_medida)
            elif agg == "maximo":
                principal_medida = _extremo(
                    "Maior", "MAX",
                    f"O maior {leg.lower()} do recorte (a coluna já guarda o "
                    "máximo de cada linha do grão; o máximo dos máximos é o "
                    "máximo geral).",
                    "Somar ou tirar média de máximos não recompõe nada: só o "
                    "MAX desta coluna é oficial.")
                nao_aditivas_oficiais.append(principal_medida)
            elif agg == "semiaditiva":
                if coluna_data_fato:
                    nome_s = f"{leg} último valor ({rotulo})"
                    principal_medida = cat.add(
                        "Base", nome_s,
                        f"{nome_s} = VAR UltimaData = MAX({_ref(nf, coluna_data_fato)}) "
                        f"RETURN CALCULATE(SUM({_ref(nf, m)}), "
                        f"{_ref(nf, coluna_data_fato)} = UltimaData)",
                        f"{leg} na foto mais recente do recorte (último valor "
                        "no tempo): soma entre dimensões na mesma data, nunca "
                        "entre datas — estoque de janeiro + fevereiro não é "
                        "estoque de nada.",
                        formato(m), f"{_ref(nf, m)}; {_ref(nf, coluna_data_fato)}",
                        "Cartão de posição atual e linha do tempo (cada mês "
                        "mostra a foto do fim dele).",
                        "Semi-aditiva: somar no tempo erra em silêncio. Sem "
                        "foto na data do recorte, vale a foto mais recente "
                        "dentro dele.",
                        tabela=nf)
                    nao_aditivas_oficiais.append(principal_medida)
                else:
                    nome_s = f"{leg} último valor ({rotulo}) (sugestão)"
                    cat.add(
                        "Base", nome_s,
                        f"// SUGESTÃO: {m} é semi-aditiva (estoque/saldo de "
                        "foto), mas o fato não tem coluna de data publicada "
                        "para pegar o último valor no tempo. Declare a data "
                        "do fato e rode de novo; NÃO some esta coluna no tempo.",
                        "Medida semi-aditiva sem data no fato: soma oficial "
                        "bloqueada para não somar foto com foto.",
                        formato(m), _ref(nf, m),
                        "Declare a data ativa do fato para gerar o último "
                        "valor oficial.",
                        "Somar estoque/saldo entre datas devolve número "
                        "bonito e errado.",
                        status="sugestao", tabela=nf)
                    principal_medida = nome_s
            elif agg == "percentual" and peso_valido:
                principal_medida = _media_oficial()
                nao_aditivas_oficiais.append(principal_medida)
            else:
                # distintos/percentual sem peso: o valor publicado já é
                # contagem/percentual por linha do grão e não se recompõe
                # somando nem tirando média (2+1 cupons distintos por
                # pedido não são 3 distintos). Sem a coluna original no
                # modelo, não há oficial correto: sugestão rotulada.
                if agg == "distintos":
                    motivo = (f"{m} já guarda a contagem de distintos de cada "
                              "linha do grão; somar contagens de distintos "
                              "conta repetido quem aparece em duas linhas. "
                              "Publique a coluna original (degenerada ou no "
                              "grão) e use DISTINCTCOUNT sobre ela.")
                    sugestao_dax = (f"// SUGESTÃO: publique a coluna original "
                                    f"de {m} no fato e crie: {leg} distintos "
                                    f"({rotulo}) = DISTINCTCOUNT('"
                                    f"{nf}'[<coluna_original>])")
                else:
                    motivo = (f"{m} é percentual por linha; média simples de "
                              "percentuais com bases diferentes engana. "
                              f"Declare pesos: {{{m}: <coluna_peso>}} no fato "
                              "para a média ponderada oficial.")
                    sugestao_dax = (f"// SUGESTÃO: declare o peso de {m} "
                                    f"(pesos: {{{m}: <coluna_peso>}}) e rode "
                                    "de novo para a média ponderada oficial.")
                nome_s = f"{leg} ({rotulo}) (sugestão)"
                cat.add(
                    "Base", nome_s, sugestao_dax,
                    f"Sem medida oficial de {leg.lower()}: {motivo}",
                    formato(m), _ref(nf, m),
                    "Siga a sugestão e rode a esteira de novo.",
                    "Somar ou tirar média simples desta coluna devolve "
                    "número bonito e errado.",
                    status="sugestao", tabela=nf)
                principal_medida = nome_s
            cat.add(
                "Base", f"Valores preenchidos {leg} ({rotulo})",
                f"Valores preenchidos {leg} ({rotulo}) = COUNT({_ref(nf, m)})",
                f"Em quantas linhas {leg.lower()} veio preenchido.", "Inteiro",
                _ref(nf, m),
                "Compare com Linhas para enxergar buraco de preenchimento.",
                "COUNT ignora vazio; COUNTROWS conta a linha mesmo vazia.",
                tabela=nf)
            if principal_medida:
                basica = next((x["dax"] for x in cat.medidas
                               if x["nome"] == principal_medida), None)
                if basica:
                    basicas.append(basica)        # distintos do grão (ex.: pedidos distintos)
        for g in cfg._lista(fcfg.get("grao")):
            if g in cols:
                cat.add(
                    "Base", f"{_legivel(g)} distintos ({rotulo})",
                    f"{_legivel(g)} distintos ({rotulo}) = DISTINCTCOUNT({_ref(nf, g)})",
                    f"Quantos {_legivel(g).lower()} diferentes existem, sem contar repetido.",
                    "Inteiro", _ref(nf, g), "Base da média por registro distinto: total dividido pela quantidade distinta.",
                    "DISTINCTCOUNT conta o vazio como um valor; trate nulos na origem.", tabela=nf)
        # participação / concentração / ranking de TODAS as medidas de soma
        # (máximo que o modelo suporta, com teto anti-explosão configurável)
        principal = principais[nf]
        alvos = somas_por_fato[nf][:12] or [principal]
        for alvo in alvos:
            cat.add(
                "Participação e concentração", f"% do total {alvo}",
                f"% do total {alvo} = DIVIDE({_mref(alvo)}, CALCULATE({_mref(alvo)}, REMOVEFILTERS()))",
                "Que fatia do total geral o recorte representa.", "Percentual", alvo,
                "Barra por categoria: quem concentra o resultado.",
                "REMOVEFILTERS ignora todos os filtros, inclusive segmentações; para respeitar a seleção da página, use a versão ALLSELECTED.", tabela=nf)
            cat.add(
                "Participação e concentração", f"% do selecionado {alvo}",
                f"% do selecionado {alvo} = DIVIDE({_mref(alvo)}, CALCULATE({_mref(alvo)}, ALLSELECTED()))",
                "Que fatia o recorte representa dentro do que foi selecionado nos filtros da página.",
                "Percentual", alvo, "Participação que muda quando o leitor filtra o período.",
                "ALLSELECTED respeita segmentações externas e ignora o agrupamento do visual.", tabela=nf)
        atributos_ranking = []
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd not in dims:
                continue
            for atributo in _colunas(dims[nd])[1:]:
                if _eh_pessoal(atributo):
                    continue
                if not isinstance(dims[nd], (list, tuple)) and dims[nd][atributo].nunique(dropna=True) > 60:
                    continue
                atributos_ranking.append((nd, atributo))
        pares = [(alvo, nd, atributo) for alvo in alvos[:6]
                 for nd, atributo in atributos_ranking][:limite_rankings]
        for alvo, nd, atributo in pares:
            cat.add(
                "Participação e concentração", f"Ranking {alvo} por {_legivel(atributo)}",
                f"Ranking {alvo} por {_legivel(atributo)} = RANKX(ALLSELECTED({_ref(nd, atributo)}), {_mref(alvo)}, , DESC, Dense)",
                f"Posição de cada {_legivel(atributo).lower()} no ranking de {alvo.lower()} (1 = maior).",
                "Inteiro", f"{alvo}; {_ref(nd, atributo)}",
                f"Tabela ordenada por {_legivel(atributo).lower()} com a posição ao lado.",
                "Empate recebe a mesma posição (Dense); sem o atributo no visual, o ranking perde o sentido.", tabela=nf)
            cat.add(
                "Participação e concentração", f"Top 5 {alvo} por {_legivel(atributo)}",
                f"Top 5 {alvo} por {_legivel(atributo)} = CALCULATE({_mref(alvo)}, TOPN(5, ALLSELECTED({_ref(nd, atributo)}), {_mref(alvo)}, DESC))",
                f"Quanto os 5 maiores {_legivel(atributo).lower()} somam juntos.",
                formato(alvo), f"{alvo}; {_ref(nd, atributo)}",
                "Cartão de concentração: compare com o total para ver dependência dos líderes.",
                "TOPN pode trazer mais de 5 em caso de empate no corte.", tabela=nf)
        # extremos COM NOME: quem é o maior/menor, não só o valor
        for nd, atributo in atributos_ranking[:12]:
            for rot, ordem, func in (("Maior", "DESC", "MAXX"), ("Menor", "ASC", "MINX")):
                cat.add(
                    "Participação e concentração",
                    f"{rot} {_legivel(atributo)} em {principal} (nome)",
                    f"{rot} {_legivel(atributo)} em {principal} (nome) = {func}(TOPN(1, ALLSELECTED({_ref(nd, atributo)}), {_mref(principal)}, {ordem}), {_ref(nd, atributo)})",
                    f"O nome do {_legivel(atributo).lower()} {'líder' if rot == 'Maior' else 'mais fraco'} em {principal.lower()}.",
                    "Texto", f"{principal}; {_ref(nd, atributo)}",
                    "Cartão com o nome do líder ao lado do valor.",
                    "Empate no topo: o nome mostrado é um dos empatados; confira o ranking completo.", tabela=nf)
        # médias por unidade: por dia, por grão distinto e por dimensão
        if tem_cal and ligado_calendario:
            cat.add("Base", f"{principal} por dia",
                    f"{principal} por dia = DIVIDE({_mref(principal)}, DISTINCTCOUNT({_ref(nome_calendario, 'data')}))",
                    "Quanto o resultado rende por dia do período selecionado.",
                    formato(principal), f"{principal}; {nome_calendario}[data]",
                    "Comparar meses de tamanhos diferentes sem distorcer.",
                    "Conta os dias do calendário no filtro, não só os dias com registro.", tabela=nf)
        for g in cfg._lista(fcfg.get("grao"))[:2]:
            if g in cols:
                cat.add("Base", f"{principal} por {_legivel(g)}",
                        f"{principal} por {_legivel(g)} = DIVIDE({_mref(principal)}, DISTINCTCOUNT({_ref(nf, g)}))",
                        f"Valor médio por {_legivel(g).lower()} distinto.",
                        formato(principal), f"{principal}; {_ref(nf, g)}",
                        "Cartão com a média ao lado do total.",
                        "DISTINCTCOUNT conta o vazio como um valor; trate nulos na origem.", tabela=nf)
        # tempo: oficial só com calendário confiável E data ativa declarada
        # presente no fato; várias datas sem declarar qual manda = sugestão
        data_ativa = fcfg.get("data")
        colunas_data = [c for c in cols if c == "data" or c.startswith("data_") or c.endswith("_data")]
        motivo_tempo = ""
        if not tem_cal:
            motivo_tempo = motivo_cal
        elif "calendario_relacionado" in fcfg and not ligado_calendario:
            motivo_tempo = (f"fato {nf} sem ligação publicada com o "
                            f"calendário ({nome_calendario}): sem sk_tempo "
                            "ligado, time intelligence filtraria o "
                            "calendário sem filtrar o fato")
        elif not data_ativa:
            motivo_tempo = ("fato com várias datas e nenhuma declarada como ativa"
                            if len(colunas_data) > 1 else "data ativa do fato não declarada")
        elif data_ativa not in cols and "data" not in cols:
            motivo_tempo = f"data ativa declarada ({data_ativa}) não está no fato publicado"
        elif not ligado_calendario:
            # calendário existe no modelo, mas ESTE fato não está ligado
            # a ele (sem relação publicada/data ativa publicada): MTD/YTD
            # oficial aqui filtraria o calendário sem filtrar o fato
            motivo_tempo = (f"fato {nf} sem ligação publicada com o "
                            f"calendário ({nome_calendario})")
        if motivo_tempo:
            cat.add("Tempo", f"Medidas de tempo {principal} (sugestão)",
                    f"// SUGESTÃO: {motivo_tempo}. Corrija/declare e rode de novo para gerar "
                    "MTD/QTD/YTD, comparativos e médias móveis oficiais.",
                    "Medidas de tempo não foram geradas como oficiais porque falta prova no modelo.",
                    "Número", motivo_tempo, "Declare a data ativa e um calendário contínuo relacionado ao fato.",
                    "Time intelligence com calendário furado ou data errada devolve número bonito e errado.",
                    status="sugestao", tabela=nf)
        if not motivo_tempo:
            # composto noturno cruzando virada de mês/ano fiscal
            # (rodada 104): MTD/YTD fiscal/4-4-5 civis filtram pela
            # relação na data civil — a madrugada de 01/02 do turno
            # começado em 31/01 caía em fevereiro/ano fiscal novo,
            # partindo o turno na virada. Com turno declarado e
            # data_operacional no fato, as variantes operacionais
            # leem o dia em que o turno começou via TREATAS.
            from motor_lake.turnos import (
                turnos_declarados as _turnos_op)
            operacional_tempo = bool(
                _turnos_op(projeto)
                and "data_operacional" in cols)
            cols_cal = set(_colunas(calendario))
            # tempo também para a não-aditiva oficial (média do mês,
            # último valor do ano): CALCULATE recalcula a medida no
            # período, sem somar o que não soma
            for alvo in dict.fromkeys([principal, nome_linhas]
                                      + somas_por_fato[nf][:6]
                                      + nao_aditivas_oficiais[:6]):
                cat.add("Tempo", f"{alvo} no mês (MTD)",
                        f"{alvo} no mês (MTD) = CALCULATE({_mref(alvo)}, DATESMTD({_ref(nome_calendario, 'data')}))",
                        "Acumulado do mês até a data selecionada.", formato(alvo), f"{alvo}; {nome_calendario}[data]",
                        "Cartão do mês corrente.", f"Exige {nome_calendario} marcada como tabela de datas."
                        + (" Lê a data civil: a madrugada do turno da noite na virada do mês cai no mês novo — para contar o turno no mês em que começou, use a variante (data operacional)."
                           if operacional_tempo else ""), tabela=nf)
                cat.add("Tempo", f"{alvo} no trimestre (QTD)",
                        f"{alvo} no trimestre (QTD) = CALCULATE({_mref(alvo)}, DATESQTD({_ref(nome_calendario, 'data')}))",
                        "Acumulado do trimestre até a data selecionada.", formato(alvo), f"{alvo}; {nome_calendario}[data]",
                        "Acompanhamento trimestral.", f"Exige {nome_calendario} marcada como tabela de datas."
                        + (" Lê a data civil: a madrugada do turno da noite na virada do trimestre (31/03 → 01/04) cai no trimestre novo — para contar o turno no trimestre em que começou, use a variante (data operacional)."
                           if operacional_tempo else ""), tabela=nf)
                cat.add("Tempo", f"{alvo} no ano (YTD)",
                        f"{alvo} no ano (YTD) = CALCULATE({_mref(alvo)}, DATESYTD({_ref(nome_calendario, 'data')}))",
                        "Acumulado do ano até a data selecionada.", formato(alvo), f"{alvo}; {nome_calendario}[data]",
                        "Cartão do ano e base da meta anual.", f"Exige {nome_calendario} marcada como tabela de datas."
                        + (" Lê a data civil: a madrugada do turno da noite na virada do ano (31/12 → 01/01) cai no ano novo — para contar o turno no ano em que começou, use a variante (data operacional)."
                           if operacional_tempo else ""), tabela=nf)
                # semestre civil (rodada 119): sem coluna/medida,
                # o acumulado do semestre era somado na mão dos
                # trimestres e a madrugada de 01/07 do turno
                # começado em 30/06 abria o semestre novo
                if {"ano", "semestre"} <= cols_cal:
                    cat.add("Tempo", f"{alvo} no semestre",
                            f"{alvo} no semestre = "
                            f"VAR AnoSel = MAX({_ref(nome_calendario, 'ano')}) "
                            f"VAR SemestreSel = MAX({_ref(nome_calendario, 'semestre')}) "
                            f"VAR DataMax = MAX({_ref(nome_calendario, 'data')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            f"{_ref(nome_calendario, 'ano')} = AnoSel, "
                            f"{_ref(nome_calendario, 'semestre')} = SemestreSel, "
                            f"{_ref(nome_calendario, 'data')} <= DataMax)",
                            "Acumulado do semestre civil (jan-jun ou "
                            "jul-dez) até a data selecionada.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[ano]; "
                            f"{nome_calendario}[semestre]",
                            "Cartão do semestre ao lado do trimestre/ano.",
                            "Semestre aqui é o civil; semestre letivo/"
                            "operacional é o período declarado do ciclo."
                            + (" Lê a data civil: a madrugada do turno "
                               "da noite na virada do semestre "
                               "(30/06 → 01/07) cai no semestre novo — "
                               "para contar o turno no semestre em "
                               "que começou, use a variante (data "
                               "operacional)."
                               if operacional_tempo else ""),
                            tabela=nf)
                # quadrimestre/quinzena civis (rodada 124): sem
                # coluna/medida, o acumulado do quadrimestre era
                # somado na mão dos meses e a quinzena recortada
                # na mão; a madrugada de 01/05 do turno começado
                # em 30/04 abria o quadrimestre novo e a de
                # 16 (ou 01 do mês seguinte) abria a quinzena nova
                for _rotulo_qq, _cols_qq, _resp_qq, _uso_qq, \
                        _arm_qq in (
                        ("quadrimestre",
                         (("ano", "AnoSel"),
                          ("quadrimestre", "QuadrimestreSel")),
                         "Acumulado do quadrimestre civil "
                         "(jan-abr, mai-ago ou set-dez) até a "
                         "data selecionada.",
                         "Cartão do quadrimestre ao lado do "
                         "trimestre/semestre (meta e relatório "
                         "quadrimestral).",
                         "Quadrimestre aqui é o civil; período "
                         "de ciclo declarado é outra régua."
                         + (" Lê a data civil: a madrugada do "
                            "turno da noite na virada do "
                            "quadrimestre (30/04 → 01/05) cai no "
                            "quadrimestre novo — para contar o "
                            "turno no quadrimestre em que "
                            "começou, use a variante (data "
                            "operacional)."
                            if operacional_tempo else "")),
                        ("quinzena",
                         (("ano", "AnoSel"), ("mes", "MesSel"),
                          ("quinzena", "QuinzenaSel")),
                         "Acumulado da quinzena civil do mês "
                         "(dias 1-15 ou 16 até o fim do mês) "
                         "até a data selecionada.",
                         "Cartão da quinzena ao lado do mês "
                         "(folha, pagamento e fechamento "
                         "quinzenal).",
                         "Quinzena aqui é a civil do mês; "
                         "quinzena de folha com regra própria "
                         "é período declarado."
                         + (" Lê a data civil: a madrugada do "
                            "turno da noite na virada da "
                            "quinzena (15 → 16 ou fim do mês → "
                            "01) cai na quinzena nova — para "
                            "contar o turno na quinzena em que "
                            "começou, use a variante (data "
                            "operacional)."
                            if operacional_tempo else ""))):
                    if {c for c, _v in _cols_qq} <= cols_cal:
                        _vars_qq = " ".join(
                            f"VAR {_v} = MAX("
                            f"{_ref(nome_calendario, _c)})"
                            for _c, _v in _cols_qq)
                        _filtros_qq = ", ".join(
                            f"{_ref(nome_calendario, _c)} = {_v}"
                            for _c, _v in _cols_qq)
                        cat.add(
                            "Tempo", f"{alvo} no {_rotulo_qq}"
                            if _rotulo_qq == "quadrimestre"
                            else f"{alvo} na {_rotulo_qq}",
                            f"{alvo} "
                            + ("no " if _rotulo_qq
                               == "quadrimestre" else "na ")
                            + f"{_rotulo_qq} = {_vars_qq} "
                            f"VAR DataMax = MAX("
                            f"{_ref(nome_calendario, 'data')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS("
                            f"{_tab(nome_calendario)}), "
                            f"{_filtros_qq}, "
                            f"{_ref(nome_calendario, 'data')} "
                            "<= DataMax)",
                            _resp_qq, formato(alvo),
                            f"{alvo}; " + "; ".join(
                                f"{nome_calendario}[{_c}]"
                                for _c, _v in _cols_qq),
                            _uso_qq, _arm_qq, tabela=nf)
                # década civil (rodada 129): sem coluna/medida,
                # o acumulado da década era somado na mão dos
                # anos e a madrugada de 01/01/2030 do turno
                # começado em 31/12/2029 abria a década nova
                if {"decada"} <= cols_cal:
                    cat.add("Tempo", f"{alvo} na década",
                            f"{alvo} na década = "
                            f"VAR DecadaSel = MAX({_ref(nome_calendario, 'decada')}) "
                            f"VAR DataMax = MAX({_ref(nome_calendario, 'data')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            f"{_ref(nome_calendario, 'decada')} = DecadaSel, "
                            f"{_ref(nome_calendario, 'data')} <= DataMax)",
                            "Acumulado da década civil (2020-2029, "
                            "2030-2039...) até a data selecionada.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[decada]",
                            "Cartão da década ao lado do ano "
                            "(série histórica longa).",
                            "Década aqui é a civil (ano terminado "
                            "em 0 abre a década); ano bissexto "
                            "(366 dias, 29/02) está marcado em "
                            "ano_bissexto no calendário — "
                            "comparativo de fevereiro entre ano "
                            "bissexto e não bissexto distorce "
                            "sem essa marca."
                            + (" Lê a data civil: a madrugada do "
                               "turno da noite na virada da "
                               "década (31/12/2029 → 01/01/2030) "
                               "cai na década nova — para contar "
                               "o turno na década em que "
                               "começou, use a variante (data "
                               "operacional)."
                               if operacional_tempo else ""),
                            tabela=nf)
                if fim_fiscal:
                    cat.add("Tempo", f"{alvo} no ano fiscal (YTD fiscal)",
                            f"{alvo} no ano fiscal (YTD fiscal) = CALCULATE({_mref(alvo)}, DATESYTD({_ref(nome_calendario, 'data')}, \"{fim_fiscal}\"))",
                            f"Acumulado do ano fiscal (fecha em {fim_fiscal}) até a data selecionada.",
                            formato(alvo), f"{alvo}; {nome_calendario}[data]; ano fiscal declarado",
                            "Cartão do ano fiscal ao lado do ano civil.",
                            "Ano fiscal é regra do projeto: só existe porque foi declarado na configuração.", tabela=nf)
                if operacional_tempo:
                    _treatas_op = lambda datas: (
                        f"TREATAS({datas}, "
                        f"{_ref(nf, 'data_operacional')})")
                    cat.add(
                        "Tempo",
                        f"{alvo} no mês (MTD data operacional)",
                        f"{alvo} no mês (MTD data operacional) = "
                        f"CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        + _treatas_op(
                            f"DATESMTD({_ref(nome_calendario, 'data')})")
                        + ")",
                        "Acumulado do mês pela data operacional: o "
                        "turno da noite que começa no último dia do "
                        "mês e cruza a virada conta inteiro no mês "
                        "em que começou — a madrugada do dia 1º não "
                        "abre o mês novo.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[data]; "
                        f"{nf}[data_operacional]",
                        "Cartão do mês corrente da operação em "
                        "turno noturno.",
                        "REMOVEFILTERS do calendário evita a relação "
                        "pela data civil partir o turno na virada; "
                        "filtro de evento/feriado da página não "
                        "entra nesta medida.",
                        tabela=nf)
                    # composto noturno cruzando trimestre/ano
                    # civil (rodada 114): QTD/YTD civis filtravam
                    # pela data civil — madrugada de 01/04 do
                    # turno começado em 31/03 caía no trimestre
                    # novo (e 01/01 no ano novo), partindo o
                    # turno nas duas viradas; MTD já tinha a
                    # variante, QTD/YTD não
                    for _rotulo_qy, _funcao_qy, _resp_qy in (
                            ("trimestre (QTD data operacional)",
                             "DATESQTD",
                             "Acumulado do trimestre pela data "
                             "operacional: o turno da noite que "
                             "começa no último dia do trimestre "
                             "e cruza a virada conta inteiro no "
                             "trimestre em que começou — a "
                             "madrugada de 01/04 não abre o "
                             "trimestre novo."),
                            ("ano (YTD data operacional)",
                             "DATESYTD",
                             "Acumulado do ano pela data "
                             "operacional: o turno da noite que "
                             "começa em 31/12 e cruza a virada "
                             "conta inteiro no ano em que "
                             "começou — a madrugada de 01/01 "
                             "não abre o ano novo.")):
                        cat.add(
                            "Tempo",
                            f"{alvo} no {_rotulo_qy}",
                            f"{alvo} no {_rotulo_qy} = "
                            f"CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            + _treatas_op(
                                f"{_funcao_qy}("
                                f"{_ref(nome_calendario, 'data')})")
                            + ")",
                            _resp_qy,
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[data]; "
                            f"{nf}[data_operacional]",
                            "Cartão do trimestre/ano da operação "
                            "em turno noturno, ao lado do civil.",
                            "REMOVEFILTERS do calendário evita a "
                            "relação pela data civil partir o "
                            "turno na virada; filtro de "
                            "evento/feriado da página não entra "
                            "nesta medida.",
                            tabela=nf)
                    if {"ano", "semestre"} <= cols_cal:
                        cat.add(
                        "Tempo",
                        f"{alvo} no semestre (data operacional)",
                            f"{alvo} no semestre (data operacional) = "
                            f"VAR AnoSel = MAX({_ref(nome_calendario, 'ano')}) "
                            f"VAR SemestreSel = MAX({_ref(nome_calendario, 'semestre')}) "
                            f"VAR DataMax = MAX({_ref(nome_calendario, 'data')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            + _treatas_op(
                                "CALCULATETABLE(VALUES("
                                f"{_ref(nome_calendario, 'data')}), "
                                f"{_ref(nome_calendario, 'ano')} = AnoSel, "
                                f"{_ref(nome_calendario, 'semestre')} = SemestreSel, "
                                f"{_ref(nome_calendario, 'data')} <= DataMax)")
                            + ")",
                            "Acumulado do semestre civil pela data "
                            "operacional: o turno da noite que começa "
                            "em 30/06 e cruza a virada conta inteiro "
                            "no semestre em que começou — a madrugada "
                            "de 01/07 não abre o semestre novo.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[ano]; "
                            f"{nome_calendario}[semestre]; "
                            f"{nf}[data_operacional]",
                            "Cartão do semestre da operação em turno "
                            "noturno, ao lado do civil.",
                            "REMOVEFILTERS do calendário evita a "
                            "relação pela data civil partir o turno "
                            "na virada; filtro de evento/feriado da "
                            "página não entra nesta medida.",
                            tabela=nf)
                    # quadrimestre/quinzena operacionais
                    # (rodada 124): a madrugada de 01/05 ou de
                    # 16/01 do turno começado na véspera caía
                    # no período novo pela data civil
                    for _rotulo_qo, _cols_qo, _resp_qo in (
                            ("quadrimestre",
                             (("ano", "AnoSel"),
                              ("quadrimestre",
                               "QuadrimestreSel")),
                             "Acumulado do quadrimestre civil "
                             "pela data operacional: o turno da "
                             "noite que começa em 30/04 e cruza "
                             "a virada conta inteiro no "
                             "quadrimestre em que começou — a "
                             "madrugada de 01/05 não abre o "
                             "quadrimestre novo."),
                            ("quinzena",
                             (("ano", "AnoSel"),
                              ("mes", "MesSel"),
                              ("quinzena", "QuinzenaSel")),
                             "Acumulado da quinzena civil pela "
                             "data operacional: o turno da noite "
                             "que começa no dia 15 (ou no último "
                             "dia do mês) e cruza a virada conta "
                             "inteiro na quinzena em que começou "
                             "— a madrugada do dia 16 (ou do "
                             "dia 01) não abre a quinzena nova.")):
                        if {c for c, _v in _cols_qo} <= cols_cal:
                            _vars_qo = " ".join(
                                f"VAR {_v} = MAX("
                                f"{_ref(nome_calendario, _c)})"
                                for _c, _v in _cols_qo)
                            _filtros_qo = ", ".join(
                                f"{_ref(nome_calendario, _c)}"
                                f" = {_v}"
                                for _c, _v in _cols_qo)
                            _nome_qo = (
                                f"{alvo} "
                                + ("no " if _rotulo_qo
                                   == "quadrimestre" else "na ")
                                + f"{_rotulo_qo} "
                                "(data operacional)")
                            cat.add(
                                "Tempo", _nome_qo,
                                f"{_nome_qo} = {_vars_qo} "
                                f"VAR DataMax = MAX("
                                f"{_ref(nome_calendario, 'data')}"
                                ") RETURN CALCULATE("
                                f"{_mref(alvo)}, "
                                f"REMOVEFILTERS("
                                f"{_tab(nome_calendario)}), "
                                + _treatas_op(
                                    "CALCULATETABLE(VALUES("
                                    f"{_ref(nome_calendario, 'data')}"
                                    f"), {_filtros_qo}, "
                                    f"{_ref(nome_calendario, 'data')}"
                                    " <= DataMax)")
                                + ")",
                                _resp_qo, formato(alvo),
                                f"{alvo}; " + "; ".join(
                                    f"{nome_calendario}[{_c}]"
                                    for _c, _v in _cols_qo)
                                + f"; {nf}[data_operacional]",
                                "Cartão do quadrimestre/quinzena "
                                "da operação em turno noturno, "
                                "ao lado do civil.",
                                "REMOVEFILTERS do calendário "
                                "evita a relação pela data civil "
                                "partir o turno na virada; filtro "
                                "de evento/feriado da página não "
                                "entra nesta medida.",
                                tabela=nf)
                    # década operacional (rodada 129): a
                    # madrugada de 01/01/2030 do turno começado
                    # em 31/12/2029 caía na década nova pela
                    # data civil
                    if {"decada"} <= cols_cal:
                        _nome_dec = (f"{alvo} na década "
                                     "(data operacional)")
                        cat.add(
                            "Tempo", _nome_dec,
                            f"{_nome_dec} = "
                            f"VAR DecadaSel = MAX("
                            f"{_ref(nome_calendario, 'decada')}) "
                            f"VAR DataMax = MAX("
                            f"{_ref(nome_calendario, 'data')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS("
                            f"{_tab(nome_calendario)}), "
                            + _treatas_op(
                                "CALCULATETABLE(VALUES("
                                f"{_ref(nome_calendario, 'data')}"
                                f"), "
                                f"{_ref(nome_calendario, 'decada')}"
                                " = DecadaSel, "
                                f"{_ref(nome_calendario, 'data')}"
                                " <= DataMax)")
                            + ")",
                            "Acumulado da década civil pela data "
                            "operacional: o turno da noite que "
                            "começa em 31/12/2029 e cruza a "
                            "virada conta inteiro na década em "
                            "que começou — a madrugada de "
                            "01/01/2030 não abre a década nova. "
                            "Ano bissexto (29/02) idem: turno "
                            "de 28/02 ou 29/02 conta no dia "
                            "operacional em que começou.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[decada]; "
                            f"{nf}[data_operacional]",
                            "Cartão da década da operação em "
                            "turno noturno, ao lado do civil.",
                            "REMOVEFILTERS do calendário evita a "
                            "relação pela data civil partir o "
                            "turno na virada; filtro de "
                            "evento/feriado da página não entra "
                            "nesta medida.",
                            tabela=nf)
                    if fim_fiscal:
                        cat.add(
                            "Tempo",
                            f"{alvo} no ano fiscal (YTD fiscal "
                            "data operacional)",
                            f"{alvo} no ano fiscal (YTD fiscal "
                            f"data operacional) = CALCULATE("
                            f"{_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            + _treatas_op(
                                f"DATESYTD("
                                f"{_ref(nome_calendario, 'data')}, "
                                f'\"{fim_fiscal}\")')
                            + ")",
                            f"Acumulado do ano fiscal (fecha em "
                            f"{fim_fiscal}) pela data operacional: "
                            "o turno da noite que começa no último "
                            "dia do ano fiscal e cruza a virada "
                            "conta no ano fiscal em que começou, "
                            "não no novo pela madrugada.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[data]; "
                            f"{nf}[data_operacional]; ano fiscal "
                            "declarado",
                            "Cartão do ano fiscal da operação em "
                            "turno noturno, ao lado do civil.",
                            "Ano fiscal é regra do projeto: só "
                            "existe porque foi declarado; a leitura "
                            "operacional é do dia em que o turno "
                            "começou.",
                            tabela=nf)
                # calendário fiscal 4-4-5 declarado: período de 4/5
                # semanas inteiras, comparativo na mesma régua — mês
                # civil compararia tamanhos/dias da semana diferentes
                if {"ano_fiscal", "periodo_fiscal",
                        "semana_fiscal"} <= cols_cal:
                    cal_ref = lambda c: _ref(nome_calendario, c)
                    cat.add(
                        "Tempo",
                        f"{alvo} acumulado ano fiscal (4-4-5)",
                        f"{alvo} acumulado ano fiscal (4-4-5) = "
                        f"VAR AnoFiscal = MAX({cal_ref('ano_fiscal')}) "
                        f"VAR DataMax = MAX({cal_ref('data')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{cal_ref('ano_fiscal')} = AnoFiscal, "
                        f"{cal_ref('data')} <= DataMax)",
                        "Acumulado do ano fiscal 4-4-5 (períodos de 4/5 "
                        "semanas inteiras) até a data selecionada.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_fiscal]; "
                        f"{nome_calendario}[data]",
                        "Cartão do ano fiscal ao lado do ano civil.",
                        "REMOVEFILTERS do calendário limpa também filtro "
                        "de evento/feriado da página nesta medida.",
                        tabela=nf)
                    nome_periodo_anterior = cat.add(
                        "Tempo",
                        f"{alvo} mesmo período fiscal ano anterior",
                        f"{alvo} mesmo período fiscal ano anterior = "
                        f"VAR AnoFiscal = MAX({cal_ref('ano_fiscal')}) "
                        f"VAR Periodo = MAX({cal_ref('periodo_fiscal')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{cal_ref('ano_fiscal')} = AnoFiscal - 1, "
                        f"{cal_ref('periodo_fiscal')} = Periodo)",
                        "O mesmo período fiscal (mesmas semanas do ano) "
                        "do ano passado: comparativo na mesma régua, sem "
                        "o efeito de mês civil com tamanho diferente.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_fiscal]; "
                        f"{nome_calendario}[periodo_fiscal]",
                        "Coluna ao lado do período fiscal atual.",
                        "Ano fiscal de 53 semanas contra ano de 52 "
                        "infla o período 12 em ~2%: para o comparativo "
                        "justo use a medida de mesmas semanas fiscais.",
                        tabela=nf)
                    cat.add(
                        "Tempo",
                        f"Variação {alvo} vs período fiscal ano anterior %",
                        f"Variação {alvo} vs período fiscal ano anterior % = "
                        f"DIVIDE({_mref(alvo)} - "
                        f"{_mref(nome_periodo_anterior)}, "
                        f"{_mref(nome_periodo_anterior)})",
                        "Quanto cresceu ou caiu em relação ao mesmo "
                        "período fiscal do ano passado, em %.",
                        "Percentual",
                        f"{alvo}; {alvo} mesmo período fiscal ano anterior",
                        "Cartão com seta de crescimento do período fiscal.",
                        "DIVIDE evita erro quando o ano anterior é zero "
                        "ou vazio.", tabela=nf)
                    cat.add(
                        "Tempo",
                        f"{alvo} ano anterior mesmas semanas fiscais",
                        f"{alvo} ano anterior mesmas semanas fiscais = "
                        f"VAR AnoFiscal = MAX({cal_ref('ano_fiscal')}) "
                        f"VAR Semana = MIN(MAX({cal_ref('semana_fiscal')}), 52) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{cal_ref('ano_fiscal')} = AnoFiscal - 1, "
                        f"{cal_ref('semana_fiscal')} <= Semana)",
                        "Ano fiscal anterior só até a mesma semana "
                        "fiscal (teto 52): comparativo justo mesmo "
                        "quando um dos anos tem 53 semanas.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_fiscal]; "
                        f"{nome_calendario}[semana_fiscal]",
                        "Base do comparativo ano contra ano sem a "
                        "semana extra distorcer.",
                        "A semana 53 fica fora dos dois lados de "
                        "propósito; ela aparece no acumulado do ano.",
                        tabela=nf)
                    if operacional_tempo:
                        cat.add(
                            "Tempo",
                            f"{alvo} acumulado ano fiscal (4-4-5 "
                            "data operacional)",
                            f"{alvo} acumulado ano fiscal (4-4-5 "
                            f"data operacional) = "
                            f"VAR AnoFiscal = MAX({cal_ref('ano_fiscal')}) "
                            f"VAR DataMax = MAX({cal_ref('data')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            f"TREATAS(CALCULATETABLE(VALUES("
                            f"{cal_ref('data')}), "
                            f"{cal_ref('ano_fiscal')} = AnoFiscal, "
                            f"{cal_ref('data')} <= DataMax), "
                            f"{_ref(nf, 'data_operacional')}))",
                            "Acumulado do ano fiscal 4-4-5 pela "
                            "data operacional: o turno da noite "
                            "que começa no último dia do ano "
                            "fiscal e cruza a virada conta no ano "
                            "em que começou — a madrugada não "
                            "abre o ano fiscal novo.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[ano_fiscal]; "
                            f"{nf}[data_operacional]",
                            "Cartão do ano fiscal 4-4-5 da "
                            "operação em turno noturno.",
                            "REMOVEFILTERS do calendário limpa "
                            "também filtro de evento/feriado da "
                            "página nesta medida.",
                            tabela=nf)
                        cat.add(
                            "Tempo",
                            f"{alvo} mesmo período fiscal ano "
                            "anterior (data operacional)",
                            f"{alvo} mesmo período fiscal ano "
                            f"anterior (data operacional) = "
                            f"VAR AnoFiscal = MAX({cal_ref('ano_fiscal')}) "
                            f"VAR Periodo = MAX({cal_ref('periodo_fiscal')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            f"TREATAS(CALCULATETABLE(VALUES("
                            f"{cal_ref('data')}), "
                            f"{cal_ref('ano_fiscal')} = AnoFiscal - 1, "
                            f"{cal_ref('periodo_fiscal')} = Periodo), "
                            f"{_ref(nf, 'data_operacional')}))",
                            "O mesmo período fiscal do ano "
                            "passado pela data operacional: turno "
                            "da noite cruzando a virada de "
                            "período/ano fiscal conta no período "
                            "em que começou, nos dois anos da "
                            "comparação.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[ano_fiscal]; "
                            f"{nome_calendario}[periodo_fiscal]; "
                            f"{nf}[data_operacional]",
                            "Coluna ao lado do período fiscal "
                            "atual operacional.",
                            "Ano fiscal de 53 semanas contra ano "
                            "de 52 infla o período 12 em ~2%, "
                            "como na leitura civil.",
                            tabela=nf)
                if {"ano_iso", "semana_iso"} <= cols_cal:
                    cat.add(
                        "Tempo",
                        f"{alvo} mesma semana ISO ano anterior",
                        f"{alvo} mesma semana ISO ano anterior = "
                        f"VAR AnoISO = MAX({_ref(nome_calendario, 'ano_iso')}) "
                        f"VAR SemanaISO = MAX({_ref(nome_calendario, 'semana_iso')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{_ref(nome_calendario, 'ano_iso')} = AnoISO - 1, "
                        f"{_ref(nome_calendario, 'semana_iso')} = SemanaISO)",
                        "A mesma semana ISO (segunda a domingo) do ano "
                        "passado, para comparar semana contra semana "
                        "sem a virada do ano civil atrapalhar.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_iso]; "
                        f"{nome_calendario}[semana_iso]",
                        "Coluna ao lado da semana ISO atual.",
                        "Nem todo ano ISO tem semana 53: nesse recorte "
                        "o ano anterior volta vazio, e isso é a "
                        "resposta certa."
                        + (" Lê a data civil: a madrugada de segunda "
                           "do turno começado no domingo cai na "
                           "semana ISO nova — use a variante (data "
                           "operacional) para contar o turno na "
                           "semana em que começou."
                           if operacional_tempo else ""),
                        tabela=nf)
                    if operacional_tempo:
                        # composto noturno cruzando semana ISO
                        # (rodada 109): turno de domingo 22h-06h
                        # tinha a madrugada de segunda na semana
                        # ISO nova, partindo o turno na virada
                        cat.add(
                            "Tempo",
                            f"{alvo} mesma semana ISO ano anterior "
                            "(data operacional)",
                            f"{alvo} mesma semana ISO ano anterior "
                            f"(data operacional) = "
                            f"VAR AnoISO = MAX({_ref(nome_calendario, 'ano_iso')}) "
                            f"VAR SemanaISO = MAX({_ref(nome_calendario, 'semana_iso')}) "
                            f"RETURN CALCULATE({_mref(alvo)}, "
                            f"REMOVEFILTERS({_tab(nome_calendario)}), "
                            f"TREATAS(CALCULATETABLE(VALUES("
                            f"{_ref(nome_calendario, 'data')}), "
                            f"{_ref(nome_calendario, 'ano_iso')} = AnoISO - 1, "
                            f"{_ref(nome_calendario, 'semana_iso')} = SemanaISO), "
                            f"{_ref(nf, 'data_operacional')}))",
                            "A mesma semana ISO do ano passado pela "
                            "data operacional: o turno da noite que "
                            "começa no domingo e cruza para segunda "
                            "conta inteiro na semana ISO em que "
                            "começou, nos dois anos da comparação — "
                            "a madrugada não abre a semana nova.",
                            formato(alvo),
                            f"{alvo}; {nome_calendario}[ano_iso]; "
                            f"{nome_calendario}[semana_iso]; "
                            f"{nf}[data_operacional]",
                            "Coluna ao lado da semana ISO atual da "
                            "operação em turno noturno.",
                            "Nem todo ano ISO tem semana 53: nesse "
                            "recorte o ano anterior volta vazio, "
                            "como na leitura civil.",
                            tabela=nf)
                # ano letivo/safra/calendário operacional declarado:
                # comparativo na mesma fase do ciclo, não no mês civil
                if {"ano_operacional", "periodo_operacional",
                        "dia_no_ano_operacional"} <= cols_cal:
                    from motor_lake.calendario_operacional import (
                        declarado as _op_declarado, nome_do_ciclo)
                    _op_cfg = _op_declarado(projeto) or {}
                    _ciclo = nome_do_ciclo(_op_cfg).lower()
                    _cal = lambda c: _ref(nome_calendario, c)
                    cat.add(
                        "Tempo",
                        f"{alvo} acumulado {_ciclo}",
                        f"{alvo} acumulado {_ciclo} = "
                        f"VAR AnoOp = MAX({_cal('ano_operacional')}) "
                        f"VAR DataMax = MAX({_cal('data')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{_cal('ano_operacional')} = AnoOp, "
                        f"{_cal('data')} <= DataMax)",
                        f"Acumulado do ciclo de {_ciclo} (período "
                        "próprio declarado, não o ano civil) até a "
                        "data selecionada.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_operacional]; "
                        f"{nome_calendario}[data]",
                        f"Cartão do ciclo de {_ciclo} ao lado do ano "
                        "civil.",
                        "REMOVEFILTERS do calendário limpa também "
                        "filtro de evento/feriado da página nesta "
                        "medida."
                        + (" Lê a data civil: a madrugada do turno "
                           "da noite na virada do ciclo (ano "
                           "letivo/safra) cai no ciclo novo — use "
                           "a variante (data operacional) para "
                           "contar o turno no ciclo em que "
                           "começou."
                           if operacional_tempo else ""),
                        tabela=nf)
                    # acumulado no período do ciclo (rodada
                    # 119): bimestre letivo declarado não tinha
                    # acumulado do período — só o mesmo período
                    # do ciclo anterior inteiro e o acumulado do
                    # ciclo; a madrugada na virada do bimestre
                    # caía no período novo pela data civil
                    cat.add(
                        "Tempo",
                        f"{alvo} acumulado no período de {_ciclo}",
                        f"{alvo} acumulado no período de {_ciclo} = "
                        f"VAR AnoOp = MAX({_cal('ano_operacional')}) "
                        "VAR PeriodoOp = MAX("
                        f"{_cal('numero_periodo_operacional')}) "
                        f"VAR DataMax = MAX({_cal('data')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{_cal('ano_operacional')} = AnoOp, "
                        f"{_cal('numero_periodo_operacional')} = "
                        "PeriodoOp, "
                        f"{_cal('data')} <= DataMax)",
                        f"Acumulado do período atual de {_ciclo} "
                        "(ex.: bimestre letivo declarado) até a "
                        "data selecionada — não é o ciclo inteiro "
                        "nem o mês civil.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}"
                        "[ano_operacional]; "
                        f"{nome_calendario}"
                        "[numero_periodo_operacional]",
                        f"Cartão do período de {_ciclo} ao lado "
                        "do acumulado do ciclo.",
                        "REMOVEFILTERS do calendário limpa "
                        "também filtro de evento/feriado da "
                        "página nesta medida."
                        + (" Lê a data civil: a madrugada do "
                           "turno da noite na virada do período "
                           "(bimestre letivo) cai no período "
                           "novo — use a variante (data "
                           "operacional) para contar o turno no "
                           "período em que começou."
                           if operacional_tempo else ""),
                        tabela=nf)
                    nome_periodo_op = cat.add(
                        "Tempo",
                        f"{alvo} mesmo período de {_ciclo} ano anterior",
                        f"{alvo} mesmo período de {_ciclo} ano anterior = "
                        f"VAR AnoOp = MAX({_cal('ano_operacional')}) "
                        "VAR PeriodoOp = MAX("
                        f"{_cal('numero_periodo_operacional')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{_cal('ano_operacional')} = AnoOp - 1, "
                        f"{_cal('numero_periodo_operacional')} = "
                        "PeriodoOp)",
                        f"O mesmo período de {_ciclo} do ciclo "
                        "anterior: comparativo na mesma fase, sem "
                        "misturar plantio com colheita pelo mês "
                        "civil.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_operacional]; "
                        f"{nome_calendario}"
                        "[numero_periodo_operacional]",
                        f"Coluna ao lado do período de {_ciclo} atual.",
                        "Período operacional não é mês civil: a "
                        "duração dele é a declarada no ciclo.",
                        tabela=nf)
                    cat.add(
                        "Tempo",
                        f"Variação {alvo} vs período de {_ciclo} "
                        "ano anterior %",
                        f"Variação {alvo} vs período de {_ciclo} "
                        "ano anterior % = "
                        f"DIVIDE({_mref(alvo)} - "
                        f"{_mref(nome_periodo_op)}, "
                        f"{_mref(nome_periodo_op)})",
                        f"Quanto cresceu ou caiu em relação ao "
                        f"mesmo período de {_ciclo} do ciclo "
                        "anterior, em %.",
                        "Percentual",
                        f"{alvo}; {alvo} mesmo período de {_ciclo} "
                        "ano anterior",
                        "Cartão com seta de crescimento do período.",
                        "DIVIDE evita erro quando o ciclo anterior "
                        "é zero ou vazio.",
                        tabela=nf)
                    cat.add(
                        "Tempo",
                        f"{alvo} ciclo anterior mesmo dia de {_ciclo}",
                        f"{alvo} ciclo anterior mesmo dia de {_ciclo} = "
                        f"VAR AnoOp = MAX({_cal('ano_operacional')}) "
                        "VAR DiaOp = MAX("
                        f"{_cal('dia_no_ano_operacional')}) "
                        f"RETURN CALCULATE({_mref(alvo)}, "
                        f"REMOVEFILTERS({_tab(nome_calendario)}), "
                        f"{_cal('ano_operacional')} = AnoOp - 1, "
                        f"{_cal('dia_no_ano_operacional')} <= DiaOp)",
                        f"Ciclo anterior de {_ciclo} só até o mesmo "
                        "dia do ciclo: comparativo justo de ritmo, "
                        "mesmo com fevereiro bissexto no meio.",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[ano_operacional]; "
                        f"{nome_calendario}[dia_no_ano_operacional]",
                        "Base do comparativo de ritmo do ciclo.",
                        "Dia do ciclo conta do inicio declarado, "
                        "não de 1º de janeiro.",
                        tabela=nf)
                    if operacional_tempo:
                        # composto noturno cruzando o ano
                        # operacional (rodada 109): turno da noite
                        # começado no último dia do ciclo tinha a
                        # madrugada no ciclo novo pela data civil
                        for _nome_op, _filtro_op, _resp_op in (
                                (f"{alvo} acumulado {_ciclo} "
                                 "(data operacional)",
                                 f"{_cal('ano_operacional')} = AnoOp, "
                                 f"{_cal('data')} <= DataMax",
                                 f"Acumulado do ciclo de {_ciclo} "
                                 "pela data operacional: o turno "
                                 "da noite que começa no último "
                                 "dia do ciclo conta inteiro no "
                                 "ciclo em que começou — a "
                                 "madrugada não abre o ciclo novo."),
                                (f"{alvo} acumulado no período "
                                 f"de {_ciclo} (data operacional)",
                                 f"{_cal('ano_operacional')} = "
                                 "AnoOp, "
                                 f"{_cal('numero_periodo_operacional')}"
                                 " = PeriodoOp, "
                                 f"{_cal('data')} <= DataMax",
                                 f"Acumulado do período atual de "
                                 f"{_ciclo} (ex.: bimestre letivo) "
                                 "pela data operacional: o turno "
                                 "da noite que começa no último "
                                 "dia do período conta inteiro no "
                                 "período em que começou — a "
                                 "madrugada não abre o bimestre "
                                 "novo."),
                                (f"{alvo} mesmo período de {_ciclo} "
                                 "ano anterior (data operacional)",
                                 f"{_cal('ano_operacional')} = "
                                 "AnoOp - 1, "
                                 f"{_cal('numero_periodo_operacional')}"
                                 " = PeriodoOp",
                                 f"O mesmo período de {_ciclo} do "
                                 "ciclo anterior pela data "
                                 "operacional: turno cruzando a "
                                 "virada de período/ano operacional "
                                 "conta no período em que começou, "
                                 "nos dois ciclos."),
                                (f"{alvo} ciclo anterior mesmo dia "
                                 f"de {_ciclo} (data operacional)",
                                 f"{_cal('ano_operacional')} = "
                                 "AnoOp - 1, "
                                 f"{_cal('dia_no_ano_operacional')} "
                                 "<= DiaOp",
                                 f"Ciclo anterior de {_ciclo} até o "
                                 "mesmo dia, pela data "
                                 "operacional: a madrugada do "
                                 "turno na virada do ciclo não "
                                 "infla o ritmo do ciclo novo.")):
                            cat.add(
                                "Tempo", _nome_op,
                                f"{_nome_op} = "
                                f"VAR AnoOp = MAX({_cal('ano_operacional')}) "
                                f"VAR DataMax = MAX({_cal('data')}) "
                                "VAR PeriodoOp = MAX("
                                f"{_cal('numero_periodo_operacional')}) "
                                "VAR DiaOp = MAX("
                                f"{_cal('dia_no_ano_operacional')}) "
                                f"RETURN CALCULATE({_mref(alvo)}, "
                                f"REMOVEFILTERS({_tab(nome_calendario)}), "
                                f"TREATAS(CALCULATETABLE(VALUES("
                                f"{_cal('data')}), {_filtro_op}), "
                                f"{_ref(nf, 'data_operacional')}))",
                                _resp_op, formato(alvo),
                                f"{alvo}; "
                                f"{nome_calendario}[ano_operacional]; "
                                f"{nf}[data_operacional]",
                                f"Leitura de {_ciclo} da operação "
                                "em turno noturno.",
                                "REMOVEFILTERS do calendário limpa "
                                "também filtro de evento/feriado "
                                "da página nesta medida.",
                                tabela=nf)
                # dia útil (nacional e local declarado): feriado não
                # é dia de trabalho — média por dia civil pune mês
                # com feriado sem nada ter piorado
                if "dia_util" in cols_cal:
                    # semana de trabalho customizada: a descrição
                    # nomeia os dias declarados, não "segunda a sexta"
                    from motor_lake.semana_trabalho import (
                        declarado as _semana_decl,
                        dias_declarados as _dias_st,
                        rotulo_dias as _rotulo_st)
                    dias_st_dax = _dias_st(_semana_decl(projeto))
                    rotulo_semana = (
                        f"semana de trabalho declarada "
                        f"({_rotulo_st(dias_st_dax)}) fora de feriado"
                        if dias_st_dax else
                        "segunda a sexta fora de feriado")
                    nome_dias_uteis = cat.add(
                        "Tempo", f"{alvo} em dias úteis",
                        f"{alvo} em dias úteis = CALCULATE("
                        f"{_mref(alvo)}, "
                        f"{_ref(nome_calendario, 'dia_util')} = TRUE)",
                        f"Só o que aconteceu em dia útil "
                        f"({rotulo_semana} do calendário).",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[dia_util]",
                        "Comparar meses com feriados diferentes na "
                        "mesma régua.",
                        "Dia útil aqui é o do calendário declarado: "
                        "ponto facultativo/emenda não declarados "
                        "contam como úteis.", tabela=nf)
                    cat.add(
                        "Tempo", f"{alvo} por dia útil",
                        f"{alvo} por dia útil = DIVIDE("
                        f"{_mref(nome_dias_uteis)}, "
                        f"CALCULATE(DISTINCTCOUNT("
                        f"{_ref(nome_calendario, 'data')}), "
                        f"{_ref(nome_calendario, 'dia_util')} = TRUE))",
                        "Quanto rende por dia útil do período "
                        "selecionado (feriado e dia fora da semana "
                        "de trabalho fora da conta).",
                        formato(alvo),
                        f"{alvo}; {nome_calendario}[dia_util]; "
                        f"{nome_calendario}[data]",
                        "Cartão de ritmo diário justo entre meses.",
                        "Conta dias úteis do calendário no filtro, "
                        "não só os dias com registro.", tabela=nf)
                    from motor_lake.semana_trabalho import (
                        equipes_declaradas as _equipes_dax,
                        semanas_regionais_declaradas as _sem_reg_dax)
                    reguas_locais = {
                        **{slug_r: dias_r for slug_r, dias_r in
                           _sem_reg_dax(projeto).items()},
                        **{f"equipe_{slug_e}": dias_e
                           for slug_e, dias_e in
                           _equipes_dax(projeto).items()}}
                    for coluna_local in sorted(
                            c for c in cols_cal
                            if c.startswith("dia_util_")):
                        slug = coluna_local[len("dia_util_"):]
                        rotulo_local = slug.replace("_", " ")
                        dias_regua_local = reguas_locais.get(slug)
                        if slug.startswith("composto_"):
                            from motor_lake.semana_trabalho import (
                                compostas_declaradas as _comp_dax)
                            componentes_cp = _comp_dax(
                                projeto).get(
                                    slug[len("composto_"):]) or {}
                            rotulo_regua_local = (
                                "régua composta declarada ("
                                + " + ".join(
                                    f"{campo} {valor}"
                                    for campo, valor in
                                    componentes_cp.items())
                                + "): dia de trabalho da "
                                "equipe/região fora do feriado "
                                "local e só no dia de trabalho "
                                "da escala de turno")
                        else:
                            rotulo_regua_local = (
                                f"semana declarada "
                                f"({_rotulo_st(dias_regua_local)}) "
                                "fora de feriado"
                                if dias_regua_local else
                                "feriado local declarado também "
                                "fora")
                        # composta com escala de turno (rodada 99):
                        # o dia útil composto é do dia em que o
                        # turno COMEÇOU (data_operacional), não do
                        # dia civil do registro — turno da noite da
                        # véspera cruzando o feriado local tinha a
                        # madrugada excluída pelo filtro no
                        # calendário (relação pela data civil), e o
                        # turno começado no feriado entrava pela
                        # madrugada do dia útil seguinte
                        operacional_cp = (
                            slug.startswith("composto_")
                            and componentes_cp.get("escala")
                            and "data_operacional" in cols)
                        if operacional_cp:
                            dax_local = (
                                f"CALCULATE({_mref(alvo)}, "
                                f"REMOVEFILTERS("
                                f"{_tab(nome_calendario)}), "
                                f"TREATAS(CALCULATETABLE(VALUES("
                                f"{_ref(nome_calendario, 'data')}), "
                                f"{_ref(nome_calendario, coluna_local)}"
                                f" = TRUE), "
                                f"{_ref(nf, 'data_operacional')}))")
                            descricao_local = (
                                f"Só dias úteis de {rotulo_local} "
                                f"({rotulo_regua_local}), lidos pela "
                                "data operacional do fato: o turno "
                                "da noite que começa na véspera e "
                                "cruza o feriado local conta inteiro "
                                "na véspera, e o turno começado no "
                                "feriado não entra pela madrugada "
                                "do dia seguinte.")
                            fontes_local = (
                                f"{alvo}; "
                                f"{nome_calendario}[{coluna_local}]; "
                                f"{nf}[data_operacional]")
                            cuidado_local = (
                                "A régua composta com escala lê a "
                                "data operacional (dia em que o "
                                "turno começou), não a data civil "
                                "do registro; REMOVEFILTERS do "
                                "calendário evita a relação pela "
                                "data civil partir o turno da noite "
                                "no feriado.")
                        else:
                            dax_local = (
                                f"CALCULATE({_mref(alvo)}, "
                                f"{_ref(nome_calendario, coluna_local)}"
                                " = TRUE)")
                            descricao_local = (
                                f"Só dias úteis de {rotulo_local} "
                                f"({rotulo_regua_local}): a cidade/"
                                "equipe pode parar num dia em que o "
                                "país trabalha, e trabalhar num dia "
                                "em que a régua global folga.")
                            fontes_local = (
                                f"{alvo}; "
                                f"{nome_calendario}[{coluna_local}]")
                            cuidado_local = (
                                "Vale para o calendário da região "
                                "declarada; outra cidade tem o dia "
                                "útil dela.")
                        nome_local = cat.add(
                            "Tempo",
                            f"{alvo} em dias úteis ({rotulo_local})",
                            f"{alvo} em dias úteis ({rotulo_local}) = "
                            f"{dax_local}",
                            descricao_local,
                            formato(alvo),
                            fontes_local,
                            "Recorte local sem o feriado municipal "
                            "distorcer o ritmo.",
                            cuidado_local, tabela=nf)
                        if operacional_cp:
                            cat.add(
                                "Tempo",
                                f"{alvo} por dia útil "
                                f"({rotulo_local})",
                                f"{alvo} por dia útil "
                                f"({rotulo_local}) = DIVIDE("
                                f"{_mref(nome_local)}, CALCULATE("
                                f"DISTINCTCOUNT("
                                f"{_ref(nome_calendario, 'data')}), "
                                f"{_ref(nome_calendario, coluna_local)}"
                                " = TRUE))",
                                "Quanto rende por dia útil da régua "
                                "composta no período selecionado, "
                                "com o turno da noite contado no "
                                "dia operacional em que começou "
                                "(feriado local cruzado pela "
                                "madrugada não parte o turno).",
                                formato(alvo),
                                f"{nome_local}; "
                                f"{nome_calendario}[{coluna_local}]; "
                                f"{nome_calendario}[data]",
                                "Ritmo diário justo da equipe em "
                                "escala na cidade dela.",
                                "Conta dias úteis compostos do "
                                "calendário no filtro, não só os "
                                "dias com registro.", tabela=nf)
                # turnos declarados: medida por turno (madrugada do
                # turno da noite já vem na data operacional do fato)
                from motor_lake.turnos import (intervalos as _intervalos,
                                               turnos_declarados as _td)
                cfg_turnos_dax = _td(projeto)
                if cfg_turnos_dax and "turno" in cols:
                    for nome_turno, _ini, _fim, _cruza in \
                            _intervalos(cfg_turnos_dax):
                        rotulo_turno = nome_turno.replace("_", " ")
                        cat.add(
                            "Tempo",
                            f"{alvo} turno {rotulo_turno}",
                            f"{alvo} turno {rotulo_turno} = "
                            f"CALCULATE({_mref(alvo)}, "
                            f"{_ref(nf, 'turno')} = "
                            f'"{nome_turno}")',
                            f"Só o que aconteceu no turno "
                            f"{rotulo_turno} declarado; a madrugada "
                            "do turno que cruza a meia-noite conta "
                            "na data operacional, o dia em que o "
                            "turno começou.",
                            formato(alvo),
                            f"{alvo}; {nf}[turno]; "
                            f"{nf}[data_operacional]",
                            "Comparar turno da noite com o dia sem "
                            "partir a madrugada em dois dias.",
                            "Turno é a régua declarada na "
                            "configuração; registro fora de turno "
                            "declarado fica em 'Fora de turno', "
                            "nunca é chutado para o mais perto.",
                            tabela=nf)
                cat.add("Tempo", f"{alvo} mês anterior",
                        f"{alvo} mês anterior = CALCULATE({_mref(alvo)}, DATEADD({_ref(nome_calendario, 'data')}, -1, MONTH))",
                        "O mesmo recorte, um mês atrás, para comparar.", formato(alvo), f"{alvo}; {nome_calendario}[data]",
                        "Coluna ao lado do mês atual na tabela mensal.",
                        "DATEADD desloca as datas selecionadas; selecione um mês inteiro para leitura limpa.", tabela=nf)
                nome_ano_anterior = cat.add("Tempo", f"{alvo} mesmo mês ano anterior",
                        f"{alvo} mesmo mês ano anterior = CALCULATE({_mref(alvo)}, SAMEPERIODLASTYEAR({_ref(nome_calendario, 'data')}))",
                        "O mesmo período do ano passado, para comparar sem o efeito da sazonalidade.",
                        formato(alvo), f"{alvo}; {nome_calendario}[data]",
                        "Comparativo ano contra ano no gráfico de linha.",
                        "Sem histórico do ano anterior, retorna vazio — e isso é a resposta certa.", tabela=nf)
                cat.add("Tempo", f"Variação {alvo} vs ano anterior %",
                        f"Variação {alvo} vs ano anterior % = DIVIDE({_mref(alvo)} - {_mref(nome_ano_anterior)}, {_mref(nome_ano_anterior)})",
                        "Quanto cresceu ou caiu em relação ao mesmo período do ano passado, em %.",
                        "Percentual", f"{alvo}; {alvo} mesmo mês ano anterior",
                        "Cartão com seta de crescimento.", "DIVIDE evita erro quando o ano anterior é zero ou vazio.", tabela=nf)
                for janela in (3, 6, 12):
                    cat.add("Tempo", f"{alvo} média móvel {janela} meses",
                            f"{alvo} média móvel {janela} meses = DIVIDE(CALCULATE({_mref(alvo)}, DATESINPERIOD({_ref(nome_calendario, 'data')}, MAX({_ref(nome_calendario, 'data')}), -{janela}, MONTH)), {janela})",
                            f"Média dos últimos {janela} meses: suaviza o sobe-e-desce e mostra a tendência.",
                            formato(alvo), f"{alvo}; {nome_calendario}[data]",
                            "Linha tracejada sobre a linha mensal.", "É a média mensal da janela; nos primeiros meses, sem histórico cheio, ela subestima.", tabela=nf)
        # datas de papel declaradas (role-playing): relação INATIVA com o
        # calendário, ativada na medida com USERELATIONSHIP. Data extra no
        # fato sem declaração não some em silêncio: vira sugestão nomeando
        # as colunas (antes, analisar por entrega/pagamento era impossível
        # e ninguém era avisado).
        papeis = cfg._lista(fcfg.get("datas_papel"))
        for papel in papeis:
            rot_papel = _legivel(papel.removeprefix("data_"))
            if tem_cal and papel in cols and papel != "data":
                cat.add("Tempo", f"{principal} por {rot_papel.lower()}",
                        f"{principal} por {rot_papel.lower()} = CALCULATE({_mref(principal)}, "
                        f"USERELATIONSHIP({_ref(nf, papel)}, {_ref(nome_calendario, 'data')}))",
                        f"O mesmo resultado, mas contado pela data de {rot_papel.lower()} "
                        "em vez da data ativa do fato.",
                        formato(principal), f"{principal}; {_ref(nf, papel)}; {nome_calendario}[data]",
                        "Gráfico mensal pela data de entrega/pagamento ao lado do da data do pedido.",
                        "Exige relação INATIVA (linha tracejada) entre esta coluna e o calendário; "
                        "só UMA data pode ter relação ativa.", tabela=nf)
                cat.add("Tempo", f"{principal} por {rot_papel.lower()} no ano (YTD)",
                        f"{principal} por {rot_papel.lower()} no ano (YTD) = CALCULATE({_mref(principal)}, "
                        f"USERELATIONSHIP({_ref(nf, papel)}, {_ref(nome_calendario, 'data')}), "
                        f"DATESYTD({_ref(nome_calendario, 'data')}))",
                        f"Acumulado do ano contado pela data de {rot_papel.lower()}.",
                        formato(principal), f"{principal}; {_ref(nf, papel)}; {nome_calendario}[data]",
                        "Cartão do ano pela data de entrega/pagamento.",
                        "Exige relação INATIVA com o calendário e calendário marcado como tabela de datas.",
                        tabela=nf)
            else:
                motivo_papel = (motivo_cal if not tem_cal else
                                f"coluna {papel} não está no fato publicado")
                cat.add("Tempo", f"{principal} por {rot_papel.lower()} (sugestão)",
                        f"// SUGESTÃO: data de papel declarada ({papel}), mas {motivo_papel}. "
                        "Corrija e rode de novo para gerar a medida USERELATIONSHIP oficial.",
                        "Data de papel declarada sem base válida neste modelo.",
                        formato(principal), motivo_papel,
                        "Declare a coluna no fato e um calendário contínuo.",
                        "USERELATIONSHIP sem relação inativa criada devolve erro no Power BI.",
                        status="sugestao", tabela=nf)
        # papel de dimensão (role-playing): sk_<dim>_<papel> é
        # relação nomeada com a mesma dimensão. Só UMA relação por
        # par fato-dimensão pode ficar ativa no Power BI: papel
        # seguinte entra INATIVO e a medida oficial ativa com
        # USERELATIONSHIP; papel único é a ligação ativa e a
        # medida sai sem USERELATIONSHIP. Declarado sem coluna
        # publicada vira sugestão nomeada, nunca some.
        ja_ligadas = {nd for nd in cfg._lista(fcfg.get("dimensoes"))
                      if nd in dims}
        for entrada in cfg._lista(fcfg.get("papeis_dimensao")):
            if not isinstance(entrada, dict):
                continue
            nd, papel = entrada.get("dimensao"), entrada.get("papel")
            if not nd or not papel:
                continue
            rot_papel = _legivel(str(papel))
            rot_dim = _legivel(str(nd).removeprefix("dim_"))
            sk_dim = _colunas(dims[nd])[0] \
                if nd in dims and _colunas(dims[nd]) else None
            sk_papel = f"{sk_dim}_{papel}" if sk_dim else None
            if sk_papel and sk_papel in cols:
                ativa = nd not in ja_ligadas
                ja_ligadas.add(nd)
                nome_m = (f"{principal} por {rot_dim.lower()} "
                          f"({rot_papel.lower()})")
                dax_m = (f"{nome_m} = CALCULATE({_mref(principal)}"
                         + (f", USERELATIONSHIP({_ref(nf, sk_papel)}, "
                            f"{_ref(nd, sk_dim)}))" if not ativa
                            else ")"))
                cat.add(
                    "Dimensões e papéis", nome_m, dax_m,
                    f"O mesmo resultado, mas recortado por "
                    f"{rot_dim.lower()} no papel de "
                    f"{rot_papel.lower()} (coluna {sk_papel}), não "
                    "pela ligação principal da dimensão.",
                    formato(principal),
                    f"{principal}; {_ref(nf, sk_papel)}; "
                    f"{nd}[{sk_dim}]",
                    f"Gráfico por {rot_dim.lower()} "
                    f"({rot_papel.lower()}) ao lado do recorte "
                    "principal, sem duplicar a dimensão.",
                    ("Exige a relação INATIVA (linha tracejada) "
                     f"{nf}[{sk_papel}] → {nd}[{sk_dim}] criada no "
                     "modelo: só uma relação por par fato-dimensão "
                     "pode ficar ativa, e USERELATIONSHIP sem a "
                     "relação inativa dá erro no Power BI."
                     if not ativa else
                     "É a única ligação com esta dimensão: relação "
                     "ATIVA, sem USERELATIONSHIP."),
                    tabela=nf)
                cat.add(
                    "Qualidade",
                    f"% sem {rot_dim} ({rot_papel.lower()}) "
                    f"({rotulo})",
                    f"% sem {rot_dim} ({rot_papel.lower()}) "
                    f"({rotulo}) = DIVIDE(CALCULATE(COUNTROWS("
                    f"{_tab(nf)}), {_ref(nf, sk_papel)} = -1), "
                    f"COUNTROWS({_tab(nf)}))",
                    f"Que fatia das linhas caiu no 'Não informado' "
                    f"no papel de {rot_papel.lower()} por não achar "
                    "par na dimensão (órfã ou chave nula).",
                    "Percentual", _ref(nf, sk_papel),
                    "Semáforo de qualidade do papel: acima de 5%, "
                    "revisar a origem.",
                    "A linha -1 é o membro 'Não informado' criado "
                    "pela esteira.", tabela=nf)
            else:
                motivo = (f"dimensão {nd} não publicada"
                          if nd not in dims else
                          f"coluna {sk_papel} não está no fato "
                          "publicado")
                cat.add(
                    "Dimensões e papéis",
                    f"{principal} por {rot_dim.lower()} "
                    f"({rot_papel.lower()}) (sugestão)",
                    f"// SUGESTÃO: papel de dimensão declarado "
                    f"({nd}, papel {papel}), mas {motivo}. Corrija "
                    "e rode de novo para gerar a medida oficial "
                    "do papel.",
                    "Papel de dimensão declarado sem base válida "
                    "neste modelo.",
                    formato(principal), motivo,
                    "Declare a ligação do papel e publique a "
                    "coluna sk do papel.",
                    "Medida de papel sem relação criada devolve "
                    "erro ou recorte errado no Power BI.",
                    status="sugestao", tabela=nf)
        fluxo_cfg = analise_cfg.get("fluxo") if isinstance(analise_cfg.get("fluxo"), dict) else {}
        extras_data = [c for c in colunas_data
                       if c not in ("data", data_ativa) and c not in papeis
                       and c not in (fluxo_cfg.get("entrada"), fluxo_cfg.get("saida"))]
        if extras_data and tem_cal and not motivo_tempo:
            cat.add("Tempo", f"Outras datas de {rotulo} (sugestão)",
                    f"// SUGESTÃO: o fato tem outras datas ({', '.join(extras_data)}) além da "
                    "ativa. Para analisar por elas, declare em modelo.fatos."
                    f"{nf}.datas_papel: [{', '.join(extras_data)}] e crie a relação INATIVA "
                    "com o calendário — a medida USERELATIONSHIP sai oficial na próxima rodada.",
                    "Datas extras do fato sem declaração de papel: hoje elas não filtram pelo calendário.",
                    "Número", ", ".join(extras_data),
                    "Declare datas_papel para ganhar a análise por essa data.",
                    "Ligar duas datas como ativas ao calendário cria relação ambígua no Power BI.",
                    status="sugestao", tabela=nf)
        # qualidade do fato
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd not in dims:
                continue
            sk = _colunas(dims[nd])[0] if _colunas(dims[nd]) else None
            if sk and sk in cols:
                cat.add("Qualidade", f"% sem {_legivel(nd.removeprefix('dim_'))} ({rotulo})",
                        f"% sem {_legivel(nd.removeprefix('dim_'))} ({rotulo}) = DIVIDE(CALCULATE(COUNTROWS({_tab(nf)}), {_ref(nf, sk)} = -1), COUNTROWS({_tab(nf)}))",
                        "Que fatia das linhas caiu no 'Não informado' por não achar par na dimensão.",
                        "Percentual", _ref(nf, sk), "Semáforo de qualidade: acima de 5%, revisar a origem.",
                        "A linha -1 é o membro 'Não informado' criado pela esteira.", tabela=nf)
        for m in medidas:
            cat.add("Qualidade", f"% vazio { _legivel(m)} ({rotulo})",
                    f"% vazio {_legivel(m)} ({rotulo}) = DIVIDE(COUNTBLANK({_ref(nf, m)}), COUNTROWS({_tab(nf)}))",
                    f"Que fatia das linhas veio sem {_legivel(m).lower()}.", "Percentual", _ref(nf, m),
                    "Completude da coluna no painel de qualidade.",
                    "Vazio não é zero: zero preenchido não entra aqui.", tabela=nf)
        grao = [g for g in cfg._lista(fcfg.get("grao")) if g in cols]
        if len(grao) == 1:
            cat.add("Qualidade", f"Duplicadas do grão ({rotulo})",
                    f"Duplicadas do grão ({rotulo}) = COUNTROWS({_tab(nf)}) - DISTINCTCOUNT({_ref(nf, grao[0])})",
                    "Quantas linhas repetem a mesma chave do grão.", "Inteiro", _ref(nf, grao[0]),
                    "Zero é o esperado; acima disso, investigar duplicidade na origem.",
                    "Só vale para grão de uma coluna; grão composto pede checagem na esteira.", tabela=nf)

    # dimensões: membros e cobertura
    for nd, df in dims.items():
        cols = _colunas(df)
        if not cols:
            continue
        rotulo = _legivel(nd.removeprefix("dim_"))
        cat.add("Dimensões", f"Membros {rotulo}",
                f"Membros {rotulo} = CALCULATE(DISTINCTCOUNT({_ref(nd, cols[0])}), {_ref(nd, cols[0])} <> -1)",
                f"Quantos {rotulo.lower()} diferentes existem no cadastro (sem o 'Não informado').",
                "Inteiro", _ref(nd, cols[0]), "Cartão de tamanho do cadastro.",
                "A linha -1 é o 'Não informado' e fica fora desta contagem.", tabela=nd)

    # filtro bidirecional DECLARADO: CROSSFILTER(..., BOTH) só nesta medida,
    # sem mudar a direção do relacionamento no modelo (bidirecional global
    # cria relação ambígua e filtro surpresa em outras páginas)
    for bi in analise_cfg.get("bidirecionais") or [] \
            if isinstance(analise_cfg.get("bidirecionais"), list) else []:
        if not isinstance(bi, dict):
            continue
        nd, nf = bi.get("dimensao"), bi.get("fato")
        sk = _colunas(dims[nd])[0] if nd in dims and _colunas(dims[nd]) else None
        principal_bi = principais.get(nf)
        if sk and nf in fatos and sk in _colunas(fatos[nf]) and principal_bi:
            rot_dim = _legivel(str(nd).removeprefix("dim_"))
            cat.add("Dimensões", f"{principal_bi} (bidirecional {rot_dim.lower()})",
                    f"{principal_bi} (bidirecional {rot_dim.lower()}) = CALCULATE({_mref(principal_bi)}, "
                    f"CROSSFILTER({_ref(nd, sk)}, {_ref(nf, sk)}, BOTH))",
                    f"O resultado com o filtro fluindo nos dois sentidos entre {rot_dim.lower()} "
                    "e o fato, só nesta medida.",
                    formato(principal_bi), f"{principal_bi}; {_ref(nd, sk)}; {_ref(nf, sk)}",
                    "Segmentação que precisa filtrar a dimensão a partir do fato (ex.: só lojas com venda).",
                    "Bidirecional pode criar relação ambígua e resultado difícil de explicar: "
                    "use só onde foi declarado, nunca no modelo inteiro.", tabela=nf)
        else:
            cat.add("Dimensões", f"Bidirecional {nd} x {nf} (sugestão)",
                    f"// SUGESTÃO: bidirecional declarado, mas dimensão/fato/chave não confere "
                    f"neste projeto ({nd} x {nf}). Confira a declaração e rode de novo.",
                    "Filtro bidirecional declarado sem base válida neste projeto.",
                    "Número", f"{nd}; {nf}", "Corrija a declaração para gerar a medida oficial.",
                    "CROSSFILTER em relação inexistente devolve erro no Power BI.",
                    status="sugestao")
    # TREATAS declarado: aplicar os valores de uma dimensão sem relacionamento
    # sobre uma coluna do fato (ex.: lista de lojas selecionada filtrando a
    # coluna degenerada loja_nome). Sem declaração, nunca é adivinhado.
    for tr in analise_cfg.get("treatas") or [] \
            if isinstance(analise_cfg.get("treatas"), list) else []:
        if not isinstance(tr, dict):
            continue
        nf, nd = tr.get("fato"), tr.get("dimensao")
        col_fato, col_dim = tr.get("coluna_fato"), tr.get("coluna_dimensao")
        principal_tr = principais.get(nf)
        rotulo_tr = _nome_seguro(tr.get("rotulo") or
                                 f"{principal_tr or 'Medida'} por {_legivel(col_dim or '')} (TREATAS)")
        if principal_tr and col_fato in _colunas(fatos.get(nf)) \
                and col_dim in _colunas(dims.get(nd)):
            cat.add("Dimensões", rotulo_tr,
                    f"{rotulo_tr} = CALCULATE({_mref(principal_tr)}, "
                    f"TREATAS(VALUES({_ref(nd, col_dim)}), {_ref(nf, col_fato)}))",
                    f"O resultado filtrado pelos valores de {_legivel(col_dim).lower()} "
                    "selecionados, mesmo sem relacionamento direto com o fato.",
                    formato(principal_tr),
                    f"{principal_tr}; {_ref(nd, col_dim)}; {_ref(nf, col_fato)}",
                    "Segmentação de uma tabela solta (lista de referência) filtrando o fato.",
                    "TREATAS casa por valor: grafia diferente entre dimensão e fato não filtra nada.",
                    tabela=nf)
        else:
            cat.add("Dimensões", f"{rotulo_tr} (sugestão)",
                    f"// SUGESTÃO: TREATAS declarado, mas fato/dimensão/coluna não confere "
                    f"neste projeto ({nf}.{col_fato} <- {nd}.{col_dim}). Confira e rode de novo.",
                    "TREATAS declarado sem base válida neste projeto.",
                    "Número", f"{nf}.{col_fato}; {nd}.{col_dim}",
                    "Corrija a declaração para gerar a medida oficial.",
                    "Cada projeto é um projeto: TREATAS de outro não se aplica aqui.",
                    status="sugestao")

    # contagens condicionais declaradas (ex.: pedidos entregues, NPS promotor):
    # só oficial com fato/coluna/operador válidos neste projeto
    condicoes = (projeto.get("analise") or {}).get("condicoes") or {}
    for nome_cond, regra in condicoes.items():
        if not isinstance(regra, dict):
            continue
        fato_c, coluna_c = regra.get("fato"), regra.get("coluna")
        operador = str(regra.get("operador") or "=")
        valor_c = regra.get("valor")
        rotulo_c = _nome_seguro(regra.get("rotulo") or _legivel(nome_cond))
        tabelas_todas = {**fatos, **dims}
        literal_ok = isinstance(valor_c, (str, bool)) or (
            isinstance(valor_c, (int, float)) and valor_c == valor_c
            and abs(valor_c) != float("inf"))
        if fato_c in tabelas_todas and coluna_c in _colunas(tabelas_todas[fato_c]) \
                and operador in ("=", "<>", ">", ">=", "<", "<=") and literal_ok:
            if isinstance(valor_c, bool):
                literal = "TRUE()" if valor_c else "FALSE()"
            elif isinstance(valor_c, str):
                literal = _literal_texto_dax(valor_c)
            elif isinstance(valor_c, (int, float)) and valor_c == valor_c \
                    and abs(valor_c) != float("inf"):
                literal = _literal_numero_dax(valor_c)
            else:
                literal = None
            nome_cond = cat.add("Base", rotulo_c,
                    f"{rotulo_c} = CALCULATE(COUNTROWS({_tab(fato_c)}), "
                    f"{_ref(fato_c, coluna_c)} {operador} {literal})",
                    regra.get("responde") or
                    f"Quantas linhas têm {_legivel(coluna_c).lower()} {operador} {valor_c}.",
                    "Inteiro", _ref(fato_c, coluna_c),
                    "Cartão do recorte declarado, ao lado do total.",
                    "Condição é regra deste projeto: mudou a regra, declare de novo.",
                    tabela=fato_c)
            apelidos[rotulo_c] = nome_cond
            cat.add("Base", f"% {rotulo_c}",
                    f"% {rotulo_c} = DIVIDE({_mref(nome_cond)}, COUNTROWS({_tab(fato_c)}))",
                    "Que fatia do total o recorte declarado representa.",
                    "Percentual", rotulo_c, "Taxa de conversão/atingimento do recorte.",
                    "Denominador é a tabela inteira no filtro; confira o recorte da página.",
                    tabela=fato_c)
        else:
            cat.add("Base", f"{rotulo_c} (sugestão)",
                    f"// SUGESTÃO: condição declarada, mas fato/coluna/operador não confere "
                    f"neste projeto ({fato_c}.{coluna_c} {operador} {valor_c}).",
                    "Contagem condicional declarada sem base válida neste projeto.",
                    "Inteiro", f"{fato_c}.{coluna_c}", "Corrija a declaração e rode de novo.",
                    "Cada projeto é um projeto: condição de outro não se aplica aqui.",
                    status="sugestao")

    # fluxo entrada/saída (RH e afins), só com colunas presentes no modelo
    fluxo = (projeto.get("analise") or {}).get("fluxo") or {}
    tabelas_modelo = {**fatos, **dims}
    if fluxo.get("entrada") and fluxo.get("saida"):
        entrada, saida = fluxo["entrada"], fluxo["saida"]
        tabela_fluxo = next((t for t, df in tabelas_modelo.items()
                             if entrada in _colunas(df) and saida in _colunas(df)), None)
        rot_e = fluxo.get("rotulo_entrada") or "Entradas"
        rot_s = fluxo.get("rotulo_saida") or "Saídas"
        if tabela_fluxo:
            nome_e, nome_s = cat.prever_nome(rot_e), cat.prever_nome(rot_s)
            apelidos[rot_e] = cat.add("Fluxo (entrada e saída)", rot_e,
                    f"{rot_e} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), USERELATIONSHIP({_ref(tabela_fluxo, entrada)}, {_ref(nome_calendario, 'data')}))"
                    if tem_cal else f"{rot_e} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), NOT ISBLANK({_ref(tabela_fluxo, entrada)}))",
                    f"Quantas entradas aconteceram no período selecionado.", "Inteiro",
                    _ref(tabela_fluxo, entrada), "Colunas mensais de entrada.",
                    "Exige relação (inativa) entre a data de entrada e o calendário para o USERELATIONSHIP.", tabela=tabela_fluxo)
            apelidos[rot_s] = cat.add("Fluxo (entrada e saída)", rot_s,
                    f"{rot_s} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), USERELATIONSHIP({_ref(tabela_fluxo, saida)}, {_ref(nome_calendario, 'data')}))"
                    if tem_cal else f"{rot_s} = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), NOT ISBLANK({_ref(tabela_fluxo, saida)}))",
                    "Quantas saídas aconteceram no período selecionado.", "Inteiro",
                    _ref(tabela_fluxo, saida), "Colunas mensais de saída, ao lado das entradas.",
                    "Exige relação (inativa) entre a data de saída e o calendário.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", "Saldo do fluxo",
                    f"Saldo do fluxo = {_mref(nome_e)} - {_mref(nome_s)}",
                    "Entradas menos saídas no período: positivo cresce, negativo encolhe.",
                    "Inteiro", f"{rot_e}; {rot_s}", "Coluna de saldo com verde/vermelho.",
                    "Saldo do período não é o quadro total: quadro é acumulado.", tabela=tabela_fluxo)
            if tem_cal:
                nome_quadro = cat.add("Fluxo (entrada e saída)", "Quadro no fim do período",
                        f"Quadro no fim do período = CALCULATE(COUNTROWS({_tab(tabela_fluxo)}), FILTER(ALL({_tab(tabela_fluxo)}), {_ref(tabela_fluxo, entrada)} <= MAX({_ref(nome_calendario, 'data')}) && (ISBLANK({_ref(tabela_fluxo, saida)}) || {_ref(tabela_fluxo, saida)} > MAX({_ref(nome_calendario, 'data')}))))",
                        "Quantas pessoas estavam ativas no último dia do período selecionado.",
                        "Inteiro", f"{_ref(tabela_fluxo, entrada)}; {_ref(tabela_fluxo, saida)}",
                        "Linha do quadro ao longo dos meses.", "FILTER sobre a tabela inteira: em base gigante, prefira snapshot mensal na esteira.", tabela=tabela_fluxo)
                cat.add("Fluxo (entrada e saída)", "Rotatividade (turnover) %",
                        f"Rotatividade (turnover) % = DIVIDE({_mref(nome_s)}, {_mref(nome_quadro)})",
                        "Saídas do período divididas pelo quadro: que fatia do time saiu.",
                        "Percentual", f"{rot_s}; Quadro no fim do período",
                        "Cartão de rotatividade com comparativo anual.",
                        "Defina o período (mês/ano) antes de comparar: turnover mensal não compara com anual.", tabela=tabela_fluxo)
            cat.add("Fluxo (entrada e saída)", "Tempo médio de casa (anos)",
                    f"Tempo médio de casa (anos) = AVERAGEX({_tab(tabela_fluxo)}, DIVIDE(DATEDIFF({_ref(tabela_fluxo, entrada)}, COALESCE({_ref(tabela_fluxo, saida)}, TODAY()), DAY), 365.25))",
                    "Há quanto tempo, em média, as pessoas estão (ou ficaram) na casa.",
                    "Decimal", f"{_ref(tabela_fluxo, entrada)}; {_ref(tabela_fluxo, saida)}",
                    "Cartão de senioridade média.", "TODAY() muda todo dia: para foto fixa, troque pela data de corte declarada.", tabela=tabela_fluxo)
        else:
            cat.add("Fluxo (entrada e saída)", f"{rot_e} / {rot_s} (sugestão)",
                    f"// SUGESTÃO: declare a tabela do fluxo no modelo com as colunas {entrada} e {saida} para gerar as medidas oficiais",
                    "O fluxo foi declarado, mas as datas não estão numa tabela do modelo publicado.",
                    "Inteiro", f"{entrada}; {saida}", "Publique a tabela do fluxo no modelo e rode de novo.",
                    "Sem a tabela no modelo, qualquer DAX aqui seria adivinhação.", status="sugestao")

    # ML aprovado: só oficial se houver tabela de previsão no modelo
    ml_cfg = projeto.get("ml") or {}
    tabela_prev = next((t for t, df in tabelas_modelo.items()
                        if {"previsao"} & set(_colunas(df))), None)
    if tabela_prev:
        cols = _colunas(tabelas_modelo[tabela_prev])
        # previsão de série de média (nota/preço/taxa) não se soma:
        # a agregação segue a do valor declarado da série
        valor_serie = str(((ml_cfg.get("serie") or {}).get("valor")
                           if isinstance(ml_cfg.get("serie"), dict) else "") or "")
        func_prev = "AVERAGE" if _MEDIA.search(valor_serie) else "SUM"
        cat.add("Machine Learning", "Previsão do modelo",
                f"Previsão do modelo = {func_prev}({_ref(tabela_prev, 'previsao')})",
                "Valor previsto pelo modelo aprovado no teste com o passado (backtest), no recorte escolhido.",
                "Número", _ref(tabela_prev, "previsao"), "Linha tracejada depois do realizado.",
                "Previsão sem faixa engana: mostre sempre junto da faixa provável.", tabela=tabela_prev)
        for col, rot in (("min80", "Faixa provável mínima"), ("max80", "Faixa provável máxima")):
            if col in cols:
                cat.add("Machine Learning", rot, f"{rot} = {func_prev}({_ref(tabela_prev, col)})",
                        "Limite da faixa onde o resultado real caiu em 80% dos testes com o passado.",
                        "Número", _ref(tabela_prev, col), "Sombra da faixa no gráfico de previsão.",
                        "Fora da faixa não é impossível: é o que aconteceu em 20% dos testes.", tabela=tabela_prev)
    elif ml_cfg:
        cat.add("Machine Learning", "Previsão do modelo (sugestão)",
                "// SUGESTÃO: publique a tabela de previsões do modelo aprovado (data, previsao, min80, max80) no modelo para gerar as medidas oficiais",
                "Há ML declarado, mas nenhuma tabela de previsão publicada no modelo.",
                "Número", "tabela de previsões a publicar", "Depois de publicar, rode a esteira de novo.",
                "Modelo sem aprovação no teste com o passado (backtest) não vira medida oficial.", status="sugestao")

    # razões declaradas por projeto (ticket médio, margem %...): regra de
    # negócio só vira oficial se declarada NESTE projeto e se numerador e
    # denominador existirem como medidas do catálogo dele
    razoes = (projeto.get("analise") or {}).get("razoes") or {}
    nomes_agora = {m["nome"] for m in cat.medidas}
    for nome_razao, regra in razoes.items():
        if not isinstance(regra, dict):
            continue
        num = apelidos.get(regra.get("numerador"), regra.get("numerador"))
        den = apelidos.get(regra.get("denominador"), regra.get("denominador"))
        rotulo_razao = regra.get("rotulo") or _legivel(nome_razao)
        if num in nomes_agora and den in nomes_agora:
            apelidos[rotulo_razao] = cat.add("Comparativos e metas", rotulo_razao,
                    f"{rotulo_razao} = DIVIDE({_mref(num)}, {_mref(den)})",
                    regra.get("responde") or f"{num} dividido por {den}, no recorte escolhido.",
                    regra.get("formato") or "Decimal", f"{num}; {den}",
                    "Cartão ou coluna ao lado do total: eficiência, não volume.",
                    "DIVIDE devolve vazio com denominador zero; média de razões não é a razão dos totais.")
        else:
            cat.add("Comparativos e metas", f"{rotulo_razao} (sugestão)",
                    f"// SUGESTÃO: razão declarada, mas numerador ({num}) ou denominador ({den}) "
                    "não existe como medida deste projeto. Confira os nomes e rode de novo.",
                    "Razão declarada sem as medidas-base neste projeto não vira oficial.",
                    regra.get("formato") or "Decimal", f"{num}; {den}",
                    "Declare as medidas-base no modelo deste projeto.",
                    "Cada projeto é um projeto: regra de outro projeto não se aplica aqui.",
                    status="sugestao")

    # ponte M:N declarada (modelo.pontes): fato 1:* ponte *:1
    # dimensão. Somar o fato direto por essa dimensão duplicaria a
    # linha em cada membro; a medida oficial recorta pela ponte —
    # ponderada pelo peso quando declarado, TREATAS sem peso.
    # Ponte declarada sem tabela publicada vira sugestão nomeada.
    pontes_cfg = modelo_cfg.get("pontes") or {}
    for np_, pcfg in pontes_cfg.items():
        pcfg = pcfg if isinstance(pcfg, dict) else {}
        nf_p, nd_p = pcfg.get("fato"), pcfg.get("dimensao")
        peso_p = pcfg.get("peso")
        rot_ponte = _legivel(str(np_).removeprefix("ponte_"))
        rot_dim = _legivel(str(nd_p or "").removeprefix("dim_"))
        df_p = pontes.get(np_)
        principal_p = principais.get(nf_p)
        sk_p = _colunas(dims[nd_p])[0] \
            if nd_p in dims and _colunas(dims[nd_p]) else None
        grao_p = [g for g in cfg._lista(
            (fatos_cfg.get(nf_p) or {}).get("grao"))
            if df_p is not None and g in _colunas(df_p)
            and nf_p in fatos and g in _colunas(fatos[nf_p])]
        if df_p is None or not principal_p or not sk_p \
                or sk_p not in _colunas(df_p) or not grao_p:
            motivo = ("tabela da ponte não publicada"
                      if df_p is None else
                      "fato/dimensão/grão da ponte não confere com "
                      "o publicado")
            cat.add(
                "Ponte M:N", f"{rot_ponte} (sugestão)",
                f"// SUGESTÃO: ponte M:N declarada ({np_}: "
                f"{nf_p} × {nd_p}), mas {motivo}. Corrija e rode "
                "de novo para gerar as medidas oficiais da ponte.",
                "Ponte declarada sem base válida neste modelo.",
                "Número", motivo,
                "Publique a ponte com grão do fato + sk da "
                "dimensão (+ peso, se houver alocação).",
                "Recortar o fato por dimensão M:N sem ponte "
                "duplica a linha em cada membro.",
                status="sugestao", tabela=nf_p or "")
            continue
        cat.add(
            "Ponte M:N", f"Linhas {rot_ponte}",
            f"Linhas {rot_ponte} = COUNTROWS({_tab(np_)})",
            f"Quantas ligações fato × {rot_dim.lower()} a ponte "
            "publicou no recorte escolhido.",
            "Inteiro", np_,
            "Cartão de conferência da ponte contra o publicado.",
            "Linha da ponte não é linha do fato: um fato com 3 "
            f"{rot_dim.lower()} gera 3 linhas aqui.", tabela=np_)
        cat.add(
            "Ponte M:N", f"Membros {rot_dim} via {rot_ponte}",
            f"Membros {rot_dim} via {rot_ponte} = CALCULATE("
            f"DISTINCTCOUNT({_ref(np_, sk_p)}), "
            f"{_ref(np_, sk_p)} <> -1)",
            f"Quantos membros de {rot_dim.lower()} aparecem "
            "ligados pela ponte no recorte (sem contar o -1 "
            "'Não informado').",
            "Inteiro", _ref(np_, sk_p),
            f"Cartão de cobertura de {rot_dim.lower()} no "
            "recorte.", "Membro órfão (-1) fica fora de propósito; "
            "a fatia órfã é a medida de qualidade da ponte.",
            tabela=np_)
        cat.add(
            "Qualidade", f"% órfã {rot_ponte}",
            f"% órfã {rot_ponte} = DIVIDE(CALCULATE(COUNTROWS("
            f"{_tab(np_)}), {_ref(np_, sk_p)} = -1), "
            f"COUNTROWS({_tab(np_)}))",
            "Que fatia das linhas da ponte caiu no -1 'Não "
            "informado' por membro sem correspondência na "
            "dimensão (órfã ou chave nula, contada).",
            "Percentual", _ref(np_, sk_p),
            "Semáforo de qualidade da ponte: acima de 5%, "
            "revisar a origem.",
            "Órfã continua no total geral; só não recorta por "
            f"{rot_dim.lower()}.", tabela=np_)
        if peso_p and peso_p in _colunas(df_p):
            cat.add(
                "Ponte M:N", f"Peso total {rot_ponte}",
                f"Peso total {rot_ponte} = SUM({_ref(np_, peso_p)})",
                "Soma dos pesos de alocação da ponte no recorte: "
                "conferência de que a repartição fecha (peso por "
                "linha do fato somando a fração declarada).",
                "Decimal", _ref(np_, peso_p),
                "Cartão de conferência da alocação por "
                f"{rot_dim.lower()}.",
                "Peso é fração de alocação, não medida de negócio: "
                "não some peso como se fosse valor do fato.",
                tabela=np_)
            if len(grao_p) == 1:
                g = grao_p[0]
                nome_m = (f"{principal_p} ponderado por "
                          f"{rot_dim.lower()} ({rot_ponte})")
                cat.add(
                    "Ponte M:N", nome_m,
                    f"{nome_m} = SUMX({_tab(np_)}, "
                    f"{_ref(np_, peso_p)} * CALCULATE("
                    f"{_mref(principal_p)}, TREATAS("
                    f"{{{_ref(np_, g)}}}, {_ref(nf_p, g)})))",
                    f"{principal_p} repartido por "
                    f"{rot_dim.lower()} pelo peso da ponte: cada "
                    "linha do fato entra só na fração do peso, e "
                    "a soma dos membros volta ao total.",
                    formato(principal_p),
                    f"{principal_p}; {_ref(np_, peso_p)}; "
                    f"{_ref(np_, g)}; {_ref(nf_p, g)}",
                    f"Gráfico por {rot_dim.lower()} sem duplicar "
                    "o fato em cada membro.",
                    "Exige as relações fato → ponte e dimensão → "
                    "ponte criadas (direção única) e peso somando "
                    "a fração declarada por linha do fato; peso "
                    "errado reparte errado em silêncio.",
                    tabela=nf_p)
            else:
                cat.add(
                    "Ponte M:N",
                    f"{principal_p} ponderado por "
                    f"{rot_dim.lower()} ({rot_ponte}) (sugestão)",
                    f"// SUGESTÃO: grão composto "
                    f"({' + '.join(grao_p)}) com peso {peso_p}: "
                    "monte a ponderada com SUMX sobre a ponte e "
                    "TREATAS do grão composto conferindo o total "
                    "contra a medida principal antes de oficializar.",
                    "Ponderada de grão composto pede conferência "
                    "manual do total.",
                    formato(principal_p),
                    f"{principal_p}; {_ref(np_, peso_p)}",
                    "Confira a soma dos membros contra o total "
                    "geral antes de usar.",
                    "Grão composto errado no TREATAS reparte para "
                    "a linha errada do fato.",
                    status="sugestao", tabela=nf_p)
        else:
            if len(grao_p) == 1:
                g = grao_p[0]
                nome_m = (f"{principal_p} via {rot_ponte} "
                          f"({rot_dim.lower()})")
                cat.add(
                    "Ponte M:N", nome_m,
                    f"{nome_m} = CALCULATE({_mref(principal_p)}, "
                    f"TREATAS(VALUES({_ref(np_, g)}), "
                    f"{_ref(nf_p, g)}))",
                    f"{principal_p} só das linhas do fato ligadas "
                    f"ao recorte de {rot_dim.lower()} pela ponte, "
                    "contando cada linha do fato uma vez.",
                    formato(principal_p),
                    f"{principal_p}; {_ref(np_, g)}; "
                    f"{_ref(nf_p, g)}",
                    f"Gráfico por {rot_dim.lower()} sem duplicar: "
                    "a soma dos membros pode passar do total "
                    "(linha em vários membros conta em cada um).",
                    "Sem peso não há repartição: para a soma dos "
                    "membros fechar no total, declare peso na "
                    "ponte. Exige relações fato → ponte e "
                    "dimensão → ponte (direção única).",
                    tabela=nf_p)
            else:
                colunas_treatas = ", ".join(
                    _ref(np_, g) for g in grao_p)
                destino = ", ".join(_ref(nf_p, g) for g in grao_p)
                nome_m = (f"{principal_p} via {rot_ponte} "
                          f"({rot_dim.lower()})")
                cat.add(
                    "Ponte M:N", nome_m,
                    f"{nome_m} = CALCULATE({_mref(principal_p)}, "
                    f"TREATAS(SUMMARIZE({_tab(np_)}, "
                    f"{colunas_treatas}), {destino}))",
                    f"{principal_p} só das linhas do fato ligadas "
                    f"ao recorte de {rot_dim.lower()} pela ponte "
                    "(grão composto), cada linha uma vez.",
                    formato(principal_p),
                    f"{principal_p}; {colunas_treatas}; {destino}",
                    f"Gráfico por {rot_dim.lower()} sem duplicar "
                    "o fato.",
                    "Sem peso a soma dos membros pode passar do "
                    "total; declare peso para repartir. Exige "
                    "relações fato → ponte e dimensão → ponte "
                    "(direção única).",
                    tabela=nf_p)

    # metas declaradas: por último, para valer também sobre medida de
    # razão/condição/fluxo/ML. Meta sem medida correspondente NÃO some em
    # silêncio: vira sugestão explicando o nome que não confere.
    metas = {}
    for fonte in (projeto.get("metas"), (projeto.get("analise") or {}).get("metas")):
        if isinstance(fonte, dict):
            metas.update(fonte)
    nomes_medidas = {m["nome"] for m in cat.medidas}
    for alvo, valor in metas.items():
        numero = valor.get("valor") if isinstance(valor, dict) else valor
        alvo_final = apelidos.get(alvo, alvo)
        if alvo_final in nomes_medidas and isinstance(numero, (int, float)) \
                and not isinstance(numero, bool) and numero == numero \
                and abs(numero) != float("inf") and numero >= 0:
            nome_meta = cat.add(
                "Comparativos e metas", f"Meta {alvo}",
                f"Meta {alvo} = {_literal_numero_dax(numero)}",
                "Meta declarada na configuração do projeto.", formato(alvo),
                "configuração do projeto", "Linha de meta no gráfico.",
                "Meta é regra de negócio: só muda com declaração nova.", tabela="")
            cat.add("Comparativos e metas", f"Atingimento {alvo} %",
                    f"Atingimento {alvo} % = DIVIDE({_mref(alvo_final)}, {_mref(nome_meta)})",
                    "Quanto da meta já foi atingido, em %.", "Percentual",
                    f"{alvo_final}; {nome_meta}",
                    "Cartão de atingimento com semáforo.",
                    "Compare períodos iguais: mês parcial contra meta do mês inteiro engana.",
                    tabela="")
        else:
            motivo = (f"a medida '{alvo}' não existe neste projeto"
                      if alvo_final not in nomes_medidas
                      else f"o valor da meta ({numero!r}) não é número válido >= 0")
            cat.add("Comparativos e metas", f"Meta {alvo} (sugestão)",
                    f"// SUGESTÃO: meta declarada, mas {motivo}. Confira o nome "
                    "da medida e o valor na configuração e rode de novo.",
                    "Meta declarada sem base válida neste projeto não vira oficial.",
                    "Número", "meta a corrigir",
                    "Corrija a declaração para gerar meta e atingimento oficiais.",
                    "Meta órfã em silêncio é número que a diretoria procura e não acha.",
                    status="sugestao", tabela="")
    if not metas and principais:
        exemplo = next(iter(principais.values()))
        cat.add("Comparativos e metas", f"Meta {exemplo} (sugestão)",
                f"Meta {exemplo} = 0  // SUGESTÃO: troque 0 pela meta declarada e confirme antes de usar",
                "Modelo de medida de meta. Só vira oficial quando a meta for declarada na configuração.",
                formato(exemplo), "meta a declarar", "Depois de confirmar, crie o atingimento % com DIVIDE.",
                "Não use com o zero: atingimento sem meta declarada é adivinhação.",
                status="sugestao")

    catalogo = {"projeto": nome, "medidas": cat.medidas,
                "contagem_por_familia": dict(Counter(m["familia"] for m in cat.medidas)),
                "contagem_por_persona": dict(Counter(m["persona"] for m in cat.medidas)),
                "oficiais": sum(1 for m in cat.medidas if m["status"] == "oficial"),
                "sugestoes": sum(1 for m in cat.medidas if m["status"] != "oficial"),
                "modelo": modelo_publicado,
                "agregacoes": agregacoes_meta,
                "fatos_calendario": fatos_calendario,
                "nome_calendario": nome_calendario,
                "basicas": basicas}
    # trava de produção: catálogo inválido não sai como oficial. Se uma
    # geração futura produzir referência quebrada, soma de não-aditiva ou
    # time intelligence de fato sem calendário, a esteira reprova aqui
    # nomeando o problema, em vez de entregar DAX errado para colar.
    problemas = validar_catalogo(catalogo, modelo_publicado)
    if problemas:
        raise ValueError(
            f"catálogo DAX de '{nome}' reprovado na validação de produção "
            f"({len(problemas)} problema(s)):\n- " + "\n- ".join(problemas))
    return catalogo


def montar_catalogo_sql(nome, gold_info):
    """Catálogo da esteira SQL, só do modelo PUBLICADO (gold_info).

    Trava de produção: o catálogo nasce validado contra as tabelas e
    colunas publicadas — referência a coluna que não existe, medida
    citada inexistente ou ciclo levantam erro aqui, antes de qualquer
    arquivo/HTML prometer a medida. Time intelligence oficial só para
    fato com sk_tempo publicado E relacionamento fato->calendário;
    fato sem sk_tempo recebe sugestão nomeada, nunca MTD/YTD oficial
    que devolveria número bonito e errado no Power BI.
    """
    tabelas = (gold_info or {}).get("tabelas") or {}
    fatos, dims, calendario, nome_calendario = {}, {}, None, "dim_calendario"
    projeto = {"modelo": {"fatos": {}, "dimensoes": {}}}
    rels = (gold_info or {}).get("relacionamentos") or []
    avisos: list[str] = []
    fatos_sem_tempo: list[str] = []
    for tnome, meta in tabelas.items():
        if tnome == "dim_calendario" or str(meta.get("tipo") or "").upper() == "CALENDARIO":
            nome_calendario = tnome
            break
    for tnome, meta in tabelas.items():
        cols = [str(c) for c in meta.get("colunas") or []]
        tipo = str(meta.get("tipo") or "").upper()
        if tnome == "dim_calendario" or tipo == "CALENDARIO":
            calendario, nome_calendario = cols, tnome
        elif tipo in ("FATO", "TABELA"):
            # TABELA = modelo relacional sem star: entra como fato de si
            # mesma, sem dimensão/calendário inventados
            fatos[tnome] = cols
            declaradas = meta.get("medidas")
            if isinstance(declaradas, dict) and declaradas:
                medidas = {str(c): str(a) for c, a in declaradas.items()                           if str(c) in cols}
            elif declaradas:
                medidas = [str(c) for c in declaradas if str(c) in cols]
            else:
                # metadado declarado (uso_analitico=medida) vence a
                # heurística de nome; sem nenhum dos dois, heurística
                # conservadora de nome (média nunca soma: ver Base)
                metadados = meta.get("metadados_colunas") or {}
                medidas = {
                    c: ("media" if str((metadados.get(c) or {}).get(
                            "semantica", "")).lower() == "percentual"
                        or _MEDIA.search(c) else "soma")
                    for c in cols
                    if str((metadados.get(c) or {}).get(
                        "uso_analitico", "")).lower() == "medida"}
                if not medidas:
                    excluir = ({str(meta.get("pk") or "")}
                               | {str(c) for c in meta.get("chave_negocio") or []}
                               if not isinstance(meta.get("pk"), list)
                               else {str(c) for c in meta.get("pk") or []}
                               | {str(c) for c in meta.get("chave_negocio") or []})
                    medidas = [c for c in cols
                               if c not in excluir and not c.startswith("sk_")
                               and c != "data"
                               and (_MOEDA.search(c)
                                    or re.search(r"(quantidade|qtd|horas|nota|avaliacao|estoque|saldo)",
                                                 c, re.IGNORECASE))]
            # tempo oficial só com sk_tempo publicado e ligado ao
            # calendário (outro fato ligado não autoriza este)
            ligado_tempo = "sk_tempo" in cols and any(
                r.get("fato") == tnome and r.get("dim") == nome_calendario
                and r.get("coluna_fato") == "sk_tempo" for r in rels)
            if ligado_tempo:
                data_ativa = meta.get("coluna_data")
                if not data_ativa or str(data_ativa) not in cols:
                    data_ativa = "sk_tempo"
            else:
                data_ativa = None
                fatos_sem_tempo.append(tnome)
            projeto["modelo"]["fatos"][tnome] = {
                "medidas": medidas,
                "grao": [c for c in (meta.get("chave_negocio") or [])
                         if str(c) in cols],
                "data": data_ativa,
                "datas_papel": [d for d in (meta.get("datas_papel") or [])
                                if str(d) in cols],
                "pesos": meta.get("pesos") or {},
                "dimensoes": [r["dim"] for r in rels
                              if r.get("fato") == tnome
                              and r.get("dim") in tabelas
                              and str((tabelas[r["dim"]] or {}).get(
                                  "tipo") or "").upper() == "DIM"],
                "calendario_relacionado": ligado_tempo,
            }
        elif tipo == "DIM":
            dims[tnome] = cols
            projeto["modelo"]["dimensoes"][tnome] = {}
    if calendario and any(r.get("dim") == nome_calendario
                          and r.get("coluna_fato") == "sk_tempo" for r in rels):
        projeto["modelo"]["calendario_relacionado"] = True
    if calendario and "status_data" in calendario:
        avisos.append(
            "dim_calendario tem a linha -1 (data vazia, status_data = "
            "'Data nao informada'): NÃO marque como Tabela de Datas no "
            "Power BI (a validação exige datas únicas, contínuas e sem "
            "vazio). A relação por sk_tempo filtra o fato; nas análises "
            "temporais filtre status_data = Valida.")
    if fatos_sem_tempo and calendario:
        avisos.append(
            "Sem medidas de tempo oficiais (sem sk_tempo ligado ao "
            "calendário): " + ", ".join(sorted(fatos_sem_tempo))
            + ". Declare coluna_data na configuração para ligar.")
    if not calendario:
        avisos.append(
            "Modelo sem dim_calendario publicado: nenhuma medida de "
            "tempo (MTD/YTD/comparativos) foi gerada como oficial.")
    for chave in ("analise", "metas", "ml", "regional"):
        if (gold_info or {}).get(chave):
            projeto[chave] = gold_info[chave]
    catalogo = montar_catalogo(nome, projeto, dims, fatos, calendario,
                               nome_calendario=nome_calendario)
    catalogo["avisos"] = avisos
    modelo_publicado = {t: [str(c) for c in (meta.get("colunas") or [])]
                        for t, meta in tabelas.items()}
    problemas = validar_catalogo(catalogo, modelo_publicado)
    if problemas:
        raise ValueError(
            "Dicionário DAX reprovado contra o modelo publicado "
            f"({len(problemas)} problema(s)): " + "; ".join(problemas[:10]))
    return catalogo


_RE_REF = re.compile(r"'((?:[^']|'')+)'\[((?:[^\]]|\]\])+)\]")
_RE_MEDIDA = re.compile(r"\[((?:[^\]]|\]\])+)\]")
_FUNCOES = {  # função DAX conhecida -> (min, max) de argumentos
    "SUM": (1, 1), "SUMX": (2, 2), "AVERAGE": (1, 1), "MIN": (1, 2), "MAX": (1, 2),
    "COUNT": (1, 1), "COUNTROWS": (1, 1), "COUNTBLANK": (1, 1),
    "DISTINCTCOUNT": (1, 1), "DIVIDE": (2, 3), "CALCULATE": (1, 99),
    "ALL": (0, 99), "ALLSELECTED": (0, 99), "RANKX": (2, 5), "TOPN": (2, 99),
    "DATESMTD": (1, 1), "DATESQTD": (1, 1), "DATESYTD": (1, 2),
    "DATEADD": (3, 3), "SAMEPERIODLASTYEAR": (1, 1), "DATESINPERIOD": (4, 4),
    "AVERAGEX": (2, 2), "MAXX": (2, 2), "MINX": (2, 2), "FILTER": (2, 2), "ISBLANK": (1, 1),
    "USERELATIONSHIP": (2, 2), "DATEDIFF": (3, 3), "COALESCE": (2, 99), "NOT": (1, 1),
    "REMOVEFILTERS": (0, 99), "TRUE": (0, 0), "FALSE": (0, 0),
    "UNICHAR": (1, 1),
    "TODAY": (0, 0),
    # role-playing/bidirecional/TREATAS e condicionais básicos: DAX válido
    # não pode reprovar no validador (ele é a prova antes de colar no Power BI)
    "TREATAS": (2, 99), "VALUES": (1, 1), "CALCULATETABLE": (1, 99), "CROSSFILTER": (3, 3),
    "IF": (2, 3), "BLANK": (0, 0), "HASONEVALUE": (1, 1),
    "SELECTEDVALUE": (1, 2), "ALLNOBLANKROW": (0, 99),
}


def _limpar_dax(dax: str) -> str:
    """DAX sem strings nem comentários (conteúdo vira ""), para validar a gramática.

    Respeita aspas dobradas ("a ""b"" c"), apóstrofo dobrado em tabela
    ('d''loja'[col]) e colchete dobrado ([valor]]total]).
    """
    saida, i, n = [], 0, len(dax)
    while i < n:
        ch = dax[i]
        if dax.startswith("//", i):
            fim = dax.find("\n", i)
            i = n if fim < 0 else fim
        elif dax.startswith("/*", i):
            fim = dax.find("*/", i + 2)
            i = n if fim < 0 else fim + 2
        elif ch == '"':
            i += 1
            while i < n:
                if dax[i] == '"':
                    if i + 1 < n and dax[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            saida.append('""')
        elif ch == "'":
            inicio = i
            i += 1
            while i < n:
                if dax[i] == "'":
                    if i + 1 < n and dax[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            saida.append(dax[inicio:i])
        elif ch == "[":
            inicio = i
            i += 1
            while i < n:
                if dax[i] == "]":
                    if i + 1 < n and dax[i + 1] == "]":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            saida.append(dax[inicio:i])
        else:
            saida.append(ch)
            i += 1
    return "".join(saida)


_RE_REF_SEM_ASPAS = re.compile(r"(?<![\w'])([A-Za-z_]\w*)\[((?:[^\]]|\]\])+)\]")


def _refs_sem_aspas(dax: str) -> list[tuple[str, str]]:
    return [(t, c.replace("]]", "]")) for t, c in _RE_REF_SEM_ASPAS.findall(_limpar_dax(dax))]


def _refs_dax(dax: str) -> list[tuple[str, str]]:
    return [(t.replace("''", "'"), c.replace("]]", "]"))
            for t, c in _RE_REF.findall(dax)]


def _citadas_dax(dax: str) -> list[str]:
    sem_refs = _RE_REF_SEM_ASPAS.sub("", _RE_REF.sub("", _limpar_dax(dax)))
    corpo = sem_refs.split("=", 1)[1] if "=" in sem_refs else sem_refs
    return [c.replace("]]", "]") for c in _RE_MEDIDA.findall(corpo)]


def referencias(catalogo) -> set[tuple[str, str]]:
    """(tabela, coluna) referenciados nas medidas oficiais."""
    refs = set()
    for m in catalogo["medidas"]:
        if m["status"] == "oficial":
            refs.update(_refs_dax(_limpar_dax(m["dax"])))
    return refs


def _argumentos(dax: str, inicio: int) -> int:
    """Conta argumentos de topo da chamada que abre em dax[inicio] == '('."""
    profundidade, virgulas, tem_conteudo = 0, 0, False
    i = inicio
    while i < len(dax):
        ch = dax[i]
        if ch == '"':
            i += 1
            while i < len(dax) and dax[i] != '"':
                i += 1
        elif ch == "(":
            profundidade += 1
        elif ch == ")":
            profundidade -= 1
            if profundidade == 0:
                return virgulas + 1 if tem_conteudo else 0
        elif profundidade == 1 and ch == ",":
            virgulas += 1
        elif profundidade >= 1 and not ch.isspace():
            tem_conteudo = True
        i += 1
    return -1


def _problemas_sintaxe(dax: str) -> list[str]:
    """Construções não fechadas que o Power BI recusaria ao colar.

    String/aspa de tabela/colchete/comentário de bloco sem fechar passavam
    no validador (a limpeza tratava o resto do arquivo como conteúdo).
    Só o corpo (depois do primeiro '=') é varrido: o nome da medida pode
    ter apóstrofo/aspas legítimos ("Linhas Vendas d'loja = ...").
    """
    if "=" in dax and not dax.lstrip().startswith("//"):
        dax = dax.split("=", 1)[1]
    problemas, i, n = [], 0, len(dax)
    while i < n:
        if dax.startswith("//", i):
            fim = dax.find("\n", i)
            i = n if fim < 0 else fim
        elif dax.startswith("/*", i):
            fim = dax.find("*/", i + 2)
            if fim < 0:
                problemas.append("comentário de bloco /* sem fechar")
                break
            i = fim + 2
        elif dax[i] in "\"'[":
            fecha = {'"': '"', "'": "'", "[": "]"}[dax[i]]
            rotulo = {'"': "texto entre aspas", "'": "nome de tabela entre apóstrofos",
                      "[": "nome entre colchetes"}[dax[i]]
            i += 1
            fechou = False
            while i < n:
                if dax[i] == fecha:
                    if fecha in "\"'" and i + 1 < n and dax[i + 1] == fecha:
                        i += 2
                        continue
                    if fecha == "]" and i + 1 < n and dax[i + 1] == "]":
                        i += 2
                        continue
                    fechou = True
                    i += 1
                    break
                i += 1
            if not fechou:
                problemas.append(f"{rotulo} sem fechar")
        else:
            i += 1
    return problemas


def _dividir_argumentos(corpo: str, inicio: int) -> list[str]:
    """Argumentos de topo da chamada que abre em corpo[inicio] == '('."""
    args, profundidade, atual = [], 0, ""
    for ch in corpo[inicio:]:
        if ch == "(":
            profundidade += 1
            if profundidade > 1:
                atual += ch
        elif ch == ")":
            profundidade -= 1
            if profundidade == 0:
                args.append(atual.strip())
                return args
            atual += ch
        elif ch == "," and profundidade == 1:
            args.append(atual.strip())
            atual = ""
        else:
            atual += ch
    return args


def _problemas_operadores(corpo: str) -> list[str]:
    """Operador pendurado/inicial/duplicado e comparação encadeada.

    Referências, textos e números viram um operando só (§); o que sobra é
    a estrutura de operadores, conferida sem depender de nomes.
    """
    texto = _RE_REF.sub("§", corpo)
    texto = _RE_REF_SEM_ASPAS.sub("§", texto)
    texto = _RE_MEDIDA.sub("§", texto)
    texto = re.sub(r"'((?:[^']|'')+)'", "§", texto)
    texto = texto.replace('""', "§")  # literal de texto já limpo
    texto = re.sub(r"\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b", "§", texto)
    problemas = []
    if re.search(r"(?<![<>=!])([+\-*/^&]|<=|>=|<>|<|>|=)\s*$", texto.strip()):
        problemas.append("expressão termina em operador (falta o operando)")
    if re.match(r"\s*([*/^&]|<=|>=|<>|<|>)", texto):
        problemas.append("expressão começa com operador sem operando")
    if re.search(r"[+*/^]\s*[*/^]", texto) or re.search(r"=\s*[<>]", texto) \
            or re.search(r"[<>]\s*[<>](?!=)", texto.replace("<>", "≠")):
        problemas.append("operadores duplicados seguidos")
    if re.search(r"\(\s*\)", re.sub(r"[A-Za-z]\w*\s*\(\s*\)", "§", texto)):
        problemas.append("parênteses vazios sem função")
    comparacao = r"(?:<=|>=|<>|<|>|=)"
    if re.search(rf"§\s*{comparacao}\s*§\s*{comparacao}\s*§", texto):
        problemas.append("comparação encadeada (a < b < c não é DAX válido)")
    return problemas


_FUNCOES_TEMPO = ("DATESMTD", "DATESQTD", "DATESYTD", "DATEADD",
                  "SAMEPERIODLASTYEAR", "DATESINPERIOD")
# função de agregação direta permitida por agregação declarada da coluna:
# fora daqui, o oficial recompõe errado (soma de média/distintos, média
# de mínimos, máximo de mínimos...)
_AGREGACAO_PERMITIDA = {
    "media": {"AVERAGE", "MIN", "MAX", "COUNT"},
    "unico": {"AVERAGE", "MIN", "MAX", "COUNT"},
    "percentual": {"MIN", "MAX", "COUNT"},
    "distintos": {"COUNT"},
    "minimo": {"MIN", "COUNT"},
    "maximo": {"MAX", "COUNT"},
    "semiaditiva": {"MIN", "MAX", "COUNT"},
}


def validar_catalogo(catalogo, modelo: dict[str, list[str]] | None = None) -> list[str]:
    """Validação forte: referências, medidas citadas, funções, divisão, ciclo.

    Também reprova soma/agregação de medida não-aditiva (agregação
    declarada no catálogo ou denunciada pelo nome: nota/preço/taxa/
    estoque) e time intelligence oficial de fato sem ligação publicada
    com o calendário. Sem ``modelo``, usa o modelo gravado no catálogo;
    sem nenhum dos dois, a referência não é conferida, mas a soma de
    não-aditiva continua reprovando pelo nome/agregação.
    """
    if modelo is None:
        modelo = catalogo.get("modelo")
    agregacoes_meta = catalogo.get("agregacoes") or {}
    fatos_calendario = catalogo.get("fatos_calendario")
    problemas = []
    nomes = [m["nome"].lower() for m in catalogo["medidas"]]
    if len(nomes) != len(set(nomes)):
        problemas.append("nomes de medida duplicados")
    oficiais = {m["nome"] for m in catalogo["medidas"] if m["status"] == "oficial"}
    grafo: dict[str, set[str]] = {}
    for m in catalogo["medidas"]:
        dax = m["dax"]
        limpo = _limpar_dax(dax)
        if limpo.count("(") != limpo.count(")"):
            problemas.append(f"{m['nome']}: parênteses desequilibrados")
        for problema in _problemas_sintaxe(dax):
            problemas.append(f"{m['nome']}: {problema}")
        if m["status"] != "oficial":
            continue
        if modelo is not None:
            for tabela, coluna in _refs_dax(limpo) + _refs_sem_aspas(dax):
                if coluna not in modelo.get(tabela, []):
                    problemas.append(f"{m['nome']}: referência inexistente {tabela}[{coluna}]")
        # agregação direta sobre coluna não-aditiva: SUM(nota),
        # AVERAGE(mínimos), SUM(distintos)... O único SUM permitido em
        # semi-aditiva é o do último valor (filtrado na maior data).
        for func_agg in re.finditer(
                r"\b(SUM|AVERAGE|MIN|MAX|COUNT)\s*\(\s*"
                r"(?:'((?:[^']|'')+)'|([A-Za-z_]\w*))\[((?:[^\]]|\]\])+)\]\s*\)",
                limpo):
            func_nome = func_agg.group(1)
            tabela_agg = (func_agg.group(2) or func_agg.group(3) or "") \
                .replace("''", "'")
            coluna_agg = func_agg.group(4).replace("]]", "]")
            agg_coluna = (agregacoes_meta.get(tabela_agg) or {}).get(coluna_agg) \
                or _agregacao_efetiva(coluna_agg, None)
            permitidas = _AGREGACAO_PERMITIDA.get(agg_coluna)
            if permitidas is None or func_nome in permitidas:
                continue
            if agg_coluna == "semiaditiva" and func_nome == "SUM" \
                    and re.search(r"\bMAX\s*\(", limpo) \
                    and "CALCULATE" in limpo.upper():
                continue  # último valor no tempo, não soma no tempo
            problemas.append(
                f"{m['nome']}: {func_nome} de medida não-aditiva "
                f"{tabela_agg}[{coluna_agg}] (agregação {agg_coluna}) — "
                "soma/média disso recompõe errado; gere a agregação "
                "correta ou marque como sugestão")
        # time intelligence só de fato ligado ao calendário (data de
        # papel com USERELATIONSHIP é a exceção declarada)
        if fatos_calendario is not None and m.get("tabela") \
                and m["tabela"] not in fatos_calendario \
                and "USERELATIONSHIP" not in limpo.upper() \
                and any(re.search(rf"\b{f}\s*\(", limpo) for f in _FUNCOES_TEMPO):
            problemas.append(
                f"{m['nome']}: time intelligence oficial de fato sem "
                f"ligação publicada com o calendário ({m['tabela']})")
        citadas = _citadas_dax(dax)
        grafo[m["nome"]] = set()
        for citada in citadas:
            if citada == m["nome"]:
                problemas.append(f"{m['nome']}: medida cita a si mesma")
            elif citada not in oficiais:
                problemas.append(f"{m['nome']}: medida citada inexistente [{citada}]")
            else:
                grafo[m["nome"]].add(citada)
        if "=" not in limpo:
            problemas.append(f"{m['nome']}: DAX sem '=' de definição")
            continue
        nome_no_dax = limpo.split("=", 1)[0].strip()
        if nome_no_dax != m["nome"]:
            problemas.append(
                f"{m['nome']}: nome no DAX ({nome_no_dax!r}) difere do catálogo")
        corpo = limpo.split("=", 1)[1]
        for problema in _problemas_operadores(corpo):
            problemas.append(f"{m['nome']}: {problema}")
        # semântica das funções de relacionamento: argumento precisa ser
        # referência de coluna, e os dois lados não podem ser a mesma coluna
        for func in re.finditer(r"\b(USERELATIONSHIP|CROSSFILTER|TREATAS)\s*\(", corpo):
            args = _dividir_argumentos(corpo, func.end() - 1)
            nome_func = func.group(1)
            if nome_func in ("USERELATIONSHIP", "CROSSFILTER") and len(args) >= 2:
                lados = [_refs_dax(a) + _refs_sem_aspas(a) for a in args[:2]]
                if any(len(lado) != 1 or _RE_REF.sub("", _RE_REF_SEM_ASPAS.sub("", a)).strip()
                       for lado, a in zip(lados, args[:2])):
                    problemas.append(
                        f"{m['nome']}: {nome_func} pede duas referências de coluna "
                        f"(tabela[coluna]), veio {args[:2]}")
                elif lados[0] == lados[1]:
                    problemas.append(
                        f"{m['nome']}: {nome_func} com a mesma coluna dos dois lados "
                        f"({lados[0][0][0]}[{lados[0][0][1]}]) não liga nada")
            if nome_func == "CROSSFILTER" and len(args) >= 3 \
                    and args[2].strip().upper() not in ("BOTH", "ONEWAY", "NONE"):
                problemas.append(
                    f"{m['nome']}: CROSSFILTER com direção inválida {args[2]!r} "
                    "(use BOTH, ONEWAY ou NONE)")
            if nome_func == "TREATAS":
                for arg in args[1:]:
                    if len(_refs_dax(arg) + _refs_sem_aspas(arg)) != 1:
                        problemas.append(
                            f"{m['nome']}: TREATAS pede coluna de destino "
                            f"(tabela[coluna]), veio {arg!r}")
        # nome de medida/coluna entre colchetes nao e chamada de funcao
        corpo = _RE_MEDIDA.sub("[]", _RE_REF.sub("[]", corpo))
        if "/" in corpo:
            problemas.append(f"{m['nome']}: divisão crua fora de DIVIDE")
        # identificador solto (coluna/função digitada errada) não passa:
        # fora funções conhecidas e enums do DAX, palavra solta é erro
        sem_refs = _RE_REF_SEM_ASPAS.sub("[]", corpo)
        sem_refs = re.sub(r"'((?:[^']|'')+)'", "''", sem_refs)  # tabela sozinha
        enums = {"MONTH", "QUARTER", "YEAR", "DAY", "DESC", "ASC", "DENSE",
                 "BOTH", "ONEWAY", "NONE", "VAR", "RETURN"}
        # variáveis declaradas com VAR são identificadores legítimos
        variaveis = {v.lower() for v in
                     re.findall(r"\bVAR\s+([A-Za-z_][A-Za-z0-9_]*)\s*=", corpo,
                                re.IGNORECASE)}
        for palavra in re.finditer(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", sem_refs):
            nome_palavra = palavra.group(1)
            if nome_palavra.upper() not in _FUNCOES \
                    and nome_palavra.upper() not in enums \
                    and nome_palavra.lower() not in variaveis:
                problemas.append(
                    f"{m['nome']}: identificador desconhecido {nome_palavra}")
        for intervalo in re.finditer(
                r"DATEADD\([^)]*,\s*-?\d+\s*,\s*([A-Za-z]+)\s*\)", corpo):
            if intervalo.group(1).upper() not in {"DAY", "MONTH", "QUARTER", "YEAR"}:
                problemas.append(
                    f"{m['nome']}: DATEADD com intervalo inválido {intervalo.group(1)}")
        for fiscal in re.finditer(r'DATESYTD\([^)]*,\s*"([^"]*)"\s*\)', dax):
            if not _fim_ano_fiscal({"analise": {"ano_fiscal_fim": fiscal.group(1)}}):
                problemas.append(
                    f"{m['nome']}: fim de ano fiscal inválido {fiscal.group(1)!r}")
        for func in re.finditer(r"\b([A-Za-z][A-Za-z0-9.]*)\s*\(", corpo):
            nome_func = func.group(1).upper()
            if nome_func not in _FUNCOES:
                problemas.append(f"{m['nome']}: função desconhecida {nome_func}")
                continue
            n_args = _argumentos(corpo, func.end() - 1)
            minimo, maximo = _FUNCOES[nome_func]
            if not minimo <= n_args <= maximo:
                problemas.append(f"{m['nome']}: {nome_func} com {n_args} argumentos")
    # ciclo de dependência entre medidas oficiais
    visitando, visitado = set(), set()

    def dfs(no, caminho):
        if no in visitando:
            problemas.append("ciclo de dependência: " + " -> ".join(caminho + [no]))
            return
        if no in visitado:
            return
        visitando.add(no)
        for dep in grafo.get(no, ()):
            dfs(dep, caminho + [no])
        visitando.discard(no)
        visitado.add(no)

    for no in list(grafo):
        dfs(no, [])
    return problemas


def _ordenar_por_dependencia(medidas: list[dict]) -> list[dict]:
    """Ordem de criação: medida citada sempre aparece antes de quem a cita."""
    por_nome = {m["nome"]: m for m in medidas}
    ordenadas, vistos = [], set()

    def visita(m):
        if m["nome"] in vistos:
            return
        vistos.add(m["nome"])
        for citada in _citadas_dax(m["dax"]):
            if citada in por_nome:
                visita(por_nome[citada])
        ordenadas.append(m)

    for m in medidas:
        visita(m)
    return ordenadas


def _uma_linha(texto) -> str:
    return " ".join(str(texto).splitlines())


def renderizar_md(catalogo) -> str:
    linhas = [f"# Dicionário DAX — {_uma_linha(catalogo['projeto'])}", "",
              f"{catalogo['oficiais']} medidas oficiais geradas do modelo publicado"
              + (f" e {catalogo['sugestoes']} sugestão(ões) a confirmar (não usar sem declarar a regra)."
                 if catalogo["sugestoes"] else "."),
              "", "Como usar: no Power BI, Ferramentas de tabela → Nova medida → cole o DAX. "
              "Ajuste o formato da medida para o formato sugerido.", ""]
    for aviso in catalogo.get("avisos") or []:
        linhas += [f"> ⚠ {_uma_linha(aviso)}", ""]
    for familia in FAMILIAS:
        itens = [m for m in catalogo["medidas"] if m["familia"] == familia]
        if not itens:
            continue
        linhas += [f"## {familia}", ""]
        for m in itens:
            selo = " ⚠️ SUGESTÃO A CONFIRMAR" if m["status"] != "oficial" else ""
            cerca = "`" * max(3, max((len(s) for s in re.findall(r"`+", m["dax"])),
                                     default=0) + 1)
            linhas += [f"### {m['nome']}{selo}", "", f"**Responde:** {m['responde']}", "",
                       f"**Formato sugerido:** {m['formato']} · **Depende de:** {m['dependencias']} · "
                       f"**Quem pede:** {m.get('persona', 'Diretoria')}", "",
                       f"{cerca}dax", m["dax"], cerca, "",
                       f"**Exemplo de leitura:** {m['exemplo']}", "",
                       f"**Cuidado:** {m['armadilha']}", ""]
    from motor_lake.cobertura_perspectivas import roteiro_power_bi
    linhas += ["", roteiro_power_bi(catalogo)]
    return "\n".join(linhas)


def renderizar_dax(catalogo) -> str:
    linhas = [f"// Dicionário DAX — {_uma_linha(catalogo['projeto'])}",
              "// Cole cada medida em Ferramentas de tabela > Nova medida.",
              "// Só medidas OFICIAIS (geradas do modelo publicado). Sugestões ficam no .md.", ""]
    for m in catalogo["medidas"]:
        if m["status"] != "oficial" and m["dax"].startswith("// AUSENTE"):
            linhas += [f"// {_uma_linha(m['nome'])}: "
                       f"{_uma_linha(m['dax'][len('// AUSENTE: '):])}", ""]
    oficiais = _ordenar_por_dependencia(
        [m for m in catalogo["medidas"] if m["status"] == "oficial"])
    familia_atual = None
    for m in oficiais:
        if m["familia"] != familia_atual:
            familia_atual = m["familia"]
            linhas += [f"// ===== {_uma_linha(familia_atual)} =====", ""]
        linhas += [f"// {_uma_linha(m['responde'])} Formato: {_uma_linha(m['formato'])}.",
                   m["dax"], ""]
    return "\n".join(linhas)


def escrever_dicionario(catalogo, pasta, nome, modelo=None) -> dict:
    """Escreve .md/.dax; com `modelo` (tabela -> colunas publicadas),
    validar_catalogo é trava: catálogo reprovado não vira arquivo."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", str(nome)) or ".." in str(nome):
        raise ValueError(f"nome de projeto inválido para arquivo: {nome!r}")
    # trava de produção na escrita: catálogo inválido (referência
    # inexistente, soma de não-aditiva, tempo sem calendário) não vira
    # arquivo para colar no Power BI
    problemas = validar_catalogo(
        catalogo, modelo if modelo is not None else catalogo.get("modelo"))
    if problemas:
        raise ValueError(
            f"catálogo DAX de '{nome}' reprovado na validação de produção "
            f"({len(problemas)} problema(s)):\n- " + "\n- ".join(problemas))
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    md = pasta / f"{nome}_dicionario_dax.md"
    dax = pasta / f"{nome}_medidas.dax"
    md.write_text(renderizar_md(catalogo), encoding="utf-8")
    dax.write_text(renderizar_dax(catalogo), encoding="utf-8")
    # TRAVA NA ESCRITA (todas as esteiras): relê o que foi entregue e
    # confere oficial × sugestão no artefato, não só no objeto em
    # memória — sugestão vazando para o .dax oficial, ou oficial
    # sumindo dele, reprova aqui em vez de sair errada em silêncio.
    texto_dax = dax.read_text(encoding="utf-8")
    texto_md = md.read_text(encoding="utf-8")
    problemas = []
    for medida in catalogo["medidas"]:
        definicao = f"\n{medida['nome']} ="
        if medida["status"] == "oficial":
            if definicao not in "\n" + texto_dax:
                problemas.append(
                    f"medida oficial {medida['nome']!r} não está no "
                    f"{dax.name} entregue")
        else:
            if definicao in "\n" + texto_dax:
                problemas.append(
                    f"sugestão {medida['nome']!r} vazou para o "
                    f"{dax.name} oficial")
            if f"### {medida['nome']} ⚠️ SUGESTÃO A CONFIRMAR" not in texto_md:
                problemas.append(
                    f"sugestão {medida['nome']!r} sem rótulo de sugestão "
                    f"no {md.name} entregue")
    if problemas:
        raise ValueError("Dicionário DAX entregue diverge do catálogo: "
                         + "; ".join(problemas))
    return {"md": md, "dax": dax}
