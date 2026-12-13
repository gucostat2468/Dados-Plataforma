"""Conversores e utilidades de limpeza usados pelo motor_lake."""
import math
import re
import unicodedata
from collections import Counter

import pandas as pd

_SIM = {"s", "sim", "true", "1", "yes", "y", "verdadeiro",
        "si", "sí", "verdadero"}  # espanhol
_NAO = {"n", "nao", "não", "false", "0", "no", "falso"}


# homógrafos cirílicos/gregos que parecem letras latinas (colar de outro
# sistema): sem mapear, "Аna" com А cirílico virava categoria separada
_HOMOGRAFOS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "Х": "X", "ο": "o", "α": "a", "е": "e",
})
_MOJIBAKE = re.compile(r"Ã[\u0080-\u00bf]|Â[\u0080-\u00bf]|â€|Ãƒ|Ã‚")


def chave_texto(v) -> str:
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return ""
    s = unicodedata.normalize("NFKD", str(v).translate(_HOMOGRAFOS)) \
        .encode("ascii", "ignore").decode("ascii")
    chave = re.sub(r"\s+", " ", s.strip().lower())
    if chave:
        return chave
    # Categoria só com emoji/símbolo (🔥, ⭐) não pode virar chave vazia:
    # senão todas se fundem numa categoria só na padronização.
    return re.sub(r"\s+", " ", str(v).strip().lower())


def de_para_por_frequencia(serie) -> dict:
    """Agrupa variações com mesma chave_texto e escolhe a grafia mais frequente."""
    # conta por valor único primeiro: categoria repetida milhões de vezes
    # normaliza uma vez só
    grupos: dict[str, Counter] = {}
    for v, qtd in serie.value_counts(dropna=True).items():
        # NFC: "São" composto e decomposto são a mesma grafia, não duas
        txt = unicodedata.normalize("NFC", str(v).strip())
        if not txt:
            continue
        grupos.setdefault(chave_texto(txt), Counter())[txt] += int(qtd)
    mapa = {}
    for cnt in grupos.values():
        # grafia com mojibake ("SÃ£o Paulo") nunca vira a oficial, mesmo
        # sendo a mais frequente: ela é o erro, não o padrão
        oficial = min(cnt.items(),
                      key=lambda kv: (bool(_MOJIBAKE.search(kv[0])),
                                      -kv[1], kv[0]))[0]
        for grafia in cnt:
            mapa[grafia] = oficial
    return mapa


def virgula_e_milhar(serie) -> bool:
    """Detecta vírgula como separador de milhar (padrão US: 1,234.56).

    Sem isto, coluna americana com "1,234" (mil duzentos) virava 1.234 —
    mil vezes menor, em silêncio. A decisão é da coluna: se os valores
    com decimal usam ponto (1,234.56), a vírgula sozinha é milhar.
    """
    us, br = 0, 0
    if len(serie) > 20_000:
        passo = len(serie) / 20_000
        serie = serie.iloc[[int(i * passo) for i in range(20_000)]]
    for v in serie:
        if v is None or not isinstance(v, str):
            continue
        s = re.sub(r"(?i)R\$|US\$|EUR|USD|BRL|[€£¥$\s]", "", v.strip())
        if re.match(r"^[+-]?\d{1,3}(,\d{3})+\.\d+$", s):
            us += 1
        elif re.match(r"^[+-]?\d+,\d{1,2}$", s):
            br += 1
    return us > br


def ponto_e_milhar(serie) -> bool:
    """Detecta se o ponto nas strings numéricas representa separador de milhar (padrão BR)."""
    br_pts, us_pts = 0, 0
    # decisão por amostra determinística: não precisa varrer milhões
    if len(serie) > 20_000:
        passo = len(serie) / 20_000
        serie = serie.iloc[[int(i * passo) for i in range(20_000)]]
    for v in serie:
        if v is None or not isinstance(v, str):
            continue
        s = re.sub(r"[R$\s]", "", v.strip())
        if re.match(r"^[+-]?\d{1,3}(\.\d{3})+,\d+$", s):
            br_pts += 1
        elif re.match(r"^[+-]?\d+\.\d{1,2}$", s) or \
                re.match(r"^[+-]?\d+\.\d{4,}$", s):
            # ponto com 4+ casas é decimal (índice IBGE "82.62240"): sem
            # isto, o valor raro com exatamente 3 casas ("101.571") era
            # lido como milhar e virava 101571 em silêncio
            us_pts += 1
        elif re.match(r"^[+-]?\d{1,3}(\.\d{3})+$", s):
            br_pts += 1
    return br_pts > us_pts


def _vazio(v) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip() == "" or v.strip().lower() in ("nan", "none", "null", "n/a", "-")
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


_CONTROLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MESES_PT = {"janeiro": 1, "fevereiro": 2, "março": 3, "marco": 3, "abril": 4,
             "maio": 5, "junho": 6, "julho": 7, "agosto": 8, "setembro": 9,
             "outubro": 10, "novembro": 11, "dezembro": 12}
_MESES_ES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5,
             "junio": 6, "julio": 7, "agosto": 8, "septiembre": 9,
             "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
             "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
             "jul": 7, "ago": 8, "sep": 9, "oct": 10, "nov": 11, "dic": 12}
_MESES_EN = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
             "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
             "november": 11, "december": 12, "jan": 1, "feb": 2, "mar": 3,
             "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "sept": 9,
             "oct": 10, "nov": 11, "dec": 12}


def _conv_texto(v):
    if _vazio(v):
        return None, True
    # caractere de controle (NUL etc.) quebra Excel/HTML depois: sai aqui
    if isinstance(v, (dict, list, tuple, set)) or type(v).__name__ == "ndarray":
        # JSON aninhado/lista Parquet em coluna de texto: JSON legível e
        # estável, não o repr do Python ("{'a': 1}", "array(['a'])")
        import json as _json
        valor = v.tolist() if type(v).__name__ == "ndarray" else \
            list(v) if isinstance(v, (tuple, set)) else v
        return _json.dumps(valor, ensure_ascii=False, sort_keys=True,
                           default=str), True
    # NFC + invisíveis fora (ZWSP/BOM/word-joiner colados de outro sistema
    # criavam categoria "igual" separada); ZWJ fica (emoji de família)
    limpo = _CONTROLE.sub("", unicodedata.normalize("NFC", str(v)))
    limpo = limpo.translate({0x200B: None, 0xFEFF: None, 0x2060: None})
    return re.sub(r"\s+", " ", limpo.strip()), True


def _conv_numero(v, milhar=True, virgula_milhar=False):
    if _vazio(v):
        return None, True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return (float(v), True) if math.isfinite(v) else (None, False)
    # moeda nacional ou estrangeira (R$, US$, €, £, ¥) e percentual como texto
    s = re.sub(r"(?i)R\$|US\$|EUR|USD|BRL|[€£¥$%\s]", "", str(v).strip())
    # milhar com apóstrofo (Suíça/Excel en: 1'234.56)
    if re.fullmatch(r"[+-]?\d{1,3}('\d{3})+([.,]\d+)?", s):
        s = s.replace("'", "")
    negativo_contabil = s.startswith("(") and s.endswith(")")
    if negativo_contabil:
        s = "-" + s[1:-1]
    elif s.endswith("-") and len(s) > 1:
        s = "-" + s[:-1]  # negativo contábil à direita: 1.234,56-
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        if virgula_milhar and re.match(r"^[+-]?\d{1,3}(,\d{3})+$", s):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif milhar and re.match(r"^[+-]?\d{1,3}(\.\d{3})+$", s):
        s = s.replace(".", "")
    try:
        numero = float(s)
    except ValueError:
        return None, False
    # 'inf', '1e999' etc. viram infinito no float: não é valor de negócio
    return (numero, True) if math.isfinite(numero) else (None, False)


def _conv_inteiro(v, milhar=True, virgula_milhar=False):
    num, ok = _conv_numero(v, milhar, virgula_milhar)
    if not ok:
        return None, False
    if num is None:
        return None, True
    if abs(num - round(num)) > 1e-6:
        return None, False
    # inteiro grande exato: via float, 9223372036854775807 virava ...808
    if isinstance(v, str):
        limpo = re.sub(r"(?i)R\$|US\$|EUR|USD|BRL|[€£¥$%\s()]", "", v.strip())
        if re.fullmatch(r"[+-]?\d+", limpo):
            exato = int(limpo)
            if not -(2 ** 63) <= exato < 2 ** 63:
                return None, False  # fora do Int64: quarentena, não overflow
            return exato, True
    inteiro = round(num)
    if not -(2 ** 63) <= inteiro < 2 ** 63:
        return None, False
    return inteiro, True


def _dia_no_fuso(dt, fuso):
    """Dia do instante no fuso declarado da coluna (com horário de verão).

    Sem fuso declarado vale o dia local escrito no valor (comportamento
    histórico). Com fuso, timestamp em UTC/outro fuso é convertido antes
    de cortar o dia: 2026-01-15T01:30Z é 14/01 em America/Sao_Paulo, e
    atribuir ao dia 15 jogava a venda para o evento/feriado errado.
    """
    if getattr(dt, "tzinfo", None) is not None:
        if fuso:
            dt = dt.tz_convert(fuso)
        return dt.normalize().tz_localize(None)
    return dt.normalize()


def _conv_data(v, fuso=None, formato=None):
    # formato declarado (coluna ou regional do projeto): "MDY" (mês/dia/ano,
    # padrão US), "DMY" ou strftime ("%m/%d/%Y"). Sem declarar, vale o
    # histórico dia/mês — mas aí 01/02/2024 de um projeto americano virava
    # 1º de fevereiro em silêncio; declarar é o contrato.
    if _vazio(v):
        return None, True
    if isinstance(v, pd.Timestamp):
        return _dia_no_fuso(v, fuso), True
    # timestamp Unix em segundos (10 dígitos) ou milissegundos (13), comum
    # em exportação de sistema/API: converte em UTC e fica só a data
    if isinstance(v, (int, float)) and not isinstance(v, bool) or \
            (isinstance(v, str) and re.fullmatch(r"\d{10}|\d{13}|\d{16}", v.strip())):
        numero = float(v)
        if 1e9 <= numero < 1e10 or 1e12 <= numero < 1e13 or 1e15 <= numero < 1e16:
            unidade = "s" if numero < 1e11 else "ms" if numero < 1e14 else "us"
            # timestamp Unix é instante em UTC: com fuso declarado, o dia
            # é o dia nesse fuso; sem, fica o dia em UTC (histórico)
            return _dia_no_fuso(pd.to_datetime(numero, unit=unidade, utc=True),
                                fuso), True
        if isinstance(v, (int, float)):
            return None, False
    s = str(v).strip()
    if formato and "%" in str(formato):
        dt = pd.to_datetime(s, format=str(formato), errors="coerce")
        if pd.isna(dt):
            return None, False
        return _dia_no_fuso(dt, fuso), True
    if str(formato or "").upper() == "MDY":
        for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%Y %H:%M:%S", "%m-%d-%Y %H:%M:%S"):
            dt = pd.to_datetime(s, format=fmt, errors="coerce")
            if not pd.isna(dt):
                return dt.normalize(), True
        # ISO/extenso continuam valendo abaixo; ambíguo sem formato MDY
        # reconhecido não cai no dayfirst (trocaria mês/dia em silêncio)
        if re.fullmatch(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", s):
            return None, False
    # AAAAMMDD compacto (exportação de sistema): só se for data de verdade
    if re.fullmatch(r"\d{8}", s):
        dt = pd.to_datetime(s, format="%Y%m%d", errors="coerce")
        return (dt, True) if not pd.isna(dt) else (None, False)
    # por extenso PT/ES: "15 de janeiro de 2024" / "15 de enero de 2024"
    m = re.fullmatch(r"(\d{1,2}) de ([a-zçñ]+) de (\d{4})", s.lower())
    if m and (m.group(2) in _MESES_PT or m.group(2) in _MESES_ES):
        mes = _MESES_PT.get(m.group(2)) or _MESES_ES[m.group(2)]
        dt = pd.to_datetime(
            f"{m.group(3)}-{mes:02d}-{int(m.group(1)):02d}", errors="coerce")
        return (dt, True) if not pd.isna(dt) else (None, False)
    # mês abreviado/extenso EN/ES: "Jan 15, 2024", "15 Jan 2024", "15/ene/2024"
    # (explícito: o fallback do pandas emitia warning e dependia do locale)
    baixo = s.lower().replace(",", " ")
    m = re.fullmatch(r"([a-zñ]+)\.?\s+(\d{1,2})\s+(\d{4})", baixo) or \
        re.fullmatch(r"(\d{1,2})[/\-\s]([a-zñ]+)\.?[/\-\s](\d{4})", baixo)
    if m:
        grupos = m.groups()
        nome_mes = grupos[0] if grupos[0].isalpha() else grupos[1]
        dia = grupos[1] if grupos[0].isalpha() else grupos[0]
        mes = _MESES_EN.get(nome_mes) or _MESES_ES.get(nome_mes) \
            or _MESES_PT.get(nome_mes)
        if mes:
            dt = pd.to_datetime(f"{grupos[2]}-{mes:02d}-{int(dia):02d}",
                                errors="coerce")
            return (dt, True) if not pd.isna(dt) else (None, False)
    # ISO inválida (2024-13-01) NÃO pode virar 13/01 em silêncio pelo
    # fallback dayfirst: formato ISO é ano-mês-dia, sem troca. Idem com
    # ponto/barra: 2024.02.01 é 1º de fevereiro, não 2 de janeiro.
    if re.match(r"^\d{4}[-./]\d{2}[-./]\d{2}", s):
        # só os separadores da DATA viram hífen: o ponto da fração de
        # segundo ("2011-01-03 17:37:45.128", API do Banco Central) não
        # pode virar hífen, senão a data inteira invalida em silêncio
        s = re.sub(r"^(\d{4})[-./](\d{2})[-./](\d{2})", r"\1-\2-\3", s)
        dt = pd.to_datetime(s, errors="coerce")
        if pd.isna(dt):
            return None, False
        return _dia_no_fuso(dt, fuso), True
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        data = pd.to_datetime(s, format=fmt, errors="coerce")
        if not pd.isna(data):
            # coluna de data é o DIA: hora residual quebrava o join com o
            # calendário (meia-noite) e duplicava o grão do fato
            return data.normalize(), True
    # fallback: warning do pandas ("Parsing dates in %m/%d/%Y...") vazava
    # para o terminal do usuário a cada data americana sem formato declarado
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        dt = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if pd.isna(dt):
        return None, False
    return _dia_no_fuso(dt, fuso), True


def _conv_email(v):
    if _vazio(v):
        return None, True
    s = str(v).strip().lower()
    ok = bool(re.match(r"^[^@\s.][^@\s]*@[^@\s.]+(\.[^@\s.]+)+$", s))
    return (s, True) if ok else (None, False)


def _conv_telefone(v):
    if _vazio(v):
        return None, True
    digs = re.sub(r"\D", "", str(v))
    return (digs, True) if 8 <= len(digs) <= 15 else (None, False)


def _conv_cpf(v):
    if _vazio(v):
        return None, True
    digs = re.sub(r"\D", "", str(v))
    if len(digs) != 11 or len(set(digs)) == 1:
        return None, False
    # dígito verificador: CPF inventado/errado não passa como válido
    for corte in (9, 10):
        soma = sum(int(digs[i]) * (corte + 1 - i) for i in range(corte))
        esperado = (soma * 10) % 11 % 10
        if esperado != int(digs[corte]):
            return None, False
    return digs, True


def _conv_booleano(v):
    if _vazio(v):
        return None, True
    if isinstance(v, bool):
        return v, True
    if isinstance(v, (int, float)) and v in (0, 1):
        return bool(v), True  # Excel/exportação grava sim/não como 1.0/0.0
    k = chave_texto(v)
    if k in _SIM:
        return True, True
    if k in _NAO:
        return False, True
    return None, False


CONVERSORES = {
    "texto": _conv_texto,
    "numero": _conv_numero,
    "inteiro": _conv_inteiro,
    "data": _conv_data,
    "email": _conv_email,
    "telefone": _conv_telefone,
    "cpf": _conv_cpf,
    "booleano": _conv_booleano,
}
