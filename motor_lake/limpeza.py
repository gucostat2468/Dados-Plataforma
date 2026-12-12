"""Conversores e utilidades de limpeza usados pelo motor_lake."""
import math
import re
import unicodedata
from collections import Counter

import pandas as pd

_SIM = {"s", "sim", "true", "1", "yes", "y", "verdadeiro"}
_NAO = {"n", "nao", "não", "false", "0", "no", "falso"}


def chave_texto(v) -> str:
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return ""
    s = unicodedata.normalize("NFKD", str(v)).encode("ascii", "ignore").decode("ascii")
    chave = re.sub(r"\s+", " ", s.strip().lower())
    if chave:
        return chave
    # Categoria só com emoji/símbolo (🔥, ⭐) não pode virar chave vazia:
    # senão todas se fundem numa categoria só na padronização.
    return re.sub(r"\s+", " ", str(v).strip().lower())


def de_para_por_frequencia(serie) -> dict:
    """Agrupa variações com mesma chave_texto e escolhe a grafia mais frequente."""
    grupos: dict[str, Counter] = {}
    for v in serie:
        if v is None or (not isinstance(v, str) and pd.isna(v)):
            continue
        txt = str(v).strip()
        if not txt:
            continue
        k = chave_texto(txt)
        grupos.setdefault(k, Counter())[txt] += 1
    mapa = {}
    for cnt in grupos.values():
        oficial = min(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        for grafia in cnt:
            mapa[grafia] = oficial
    return mapa


def ponto_e_milhar(serie) -> bool:
    """Detecta se o ponto nas strings numéricas representa separador de milhar (padrão BR)."""
    br_pts, us_pts = 0, 0
    for v in serie:
        if v is None or not isinstance(v, str):
            continue
        s = re.sub(r"[R$\s]", "", v.strip())
        if re.match(r"^[+-]?\d{1,3}(\.\d{3})+(,\d+)?$", s):
            br_pts += 1
        elif re.match(r"^[+-]?\d+\.\d{1,2}$", s):
            us_pts += 1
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


def _conv_texto(v):
    if _vazio(v):
        return None, True
    # caractere de controle (NUL etc.) quebra Excel/HTML depois: sai aqui
    limpo = _CONTROLE.sub("", str(v))
    return re.sub(r"\s+", " ", limpo.strip()), True


def _conv_numero(v, milhar=True):
    if _vazio(v):
        return None, True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return (float(v), True) if math.isfinite(v) else (None, False)
    # moeda nacional ou estrangeira (R$, US$, €, £, ¥) e percentual como texto
    s = re.sub(r"(?i)R\$|US\$|EUR|USD|BRL|[€£¥$%\s]", "", str(v).strip())
    negativo_contabil = s.startswith("(") and s.endswith(")")
    if negativo_contabil:
        s = "-" + s[1:-1]
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif milhar and re.match(r"^[+-]?\d{1,3}(\.\d{3})+$", s):
        s = s.replace(".", "")
    try:
        numero = float(s)
    except ValueError:
        return None, False
    # 'inf', '1e999' etc. viram infinito no float: não é valor de negócio
    return (numero, True) if math.isfinite(numero) else (None, False)


def _conv_inteiro(v, milhar=True):
    num, ok = _conv_numero(v, milhar)
    if not ok:
        return None, False
    if num is None:
        return None, True
    if abs(num - round(num)) > 1e-6:
        return None, False
    return round(num), True


def _conv_data(v):
    if _vazio(v):
        return None, True
    if isinstance(v, pd.Timestamp):
        # data com fuso vira a data local declarada, sem fuso (comparável)
        return v.normalize().tz_localize(None), True
    # timestamp Unix em segundos (10 dígitos) ou milissegundos (13), comum
    # em exportação de sistema/API: converte em UTC e fica só a data
    if isinstance(v, (int, float)) and not isinstance(v, bool) or \
            (isinstance(v, str) and re.fullmatch(r"\d{10}|\d{13}", v.strip())):
        numero = float(v)
        if 1e9 <= numero < 1e10 or 1e12 <= numero < 1e13:
            unidade = "s" if numero < 1e11 else "ms"
            return pd.to_datetime(numero, unit=unidade, utc=True).normalize().tz_localize(None), True
        if isinstance(v, (int, float)):
            return None, False
    s = str(v).strip()
    # ISO inválida (2024-13-01) NÃO pode virar 13/01 em silêncio pelo
    # fallback dayfirst: formato ISO é ano-mês-dia, sem troca
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        dt = pd.to_datetime(s, errors="coerce")
        if pd.isna(dt):
            return None, False
        # fuso declarado: vale o dia local escrito, não o dia em UTC
        return dt.normalize().tz_localize(None), True
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        data = pd.to_datetime(s, format=fmt, errors="coerce")
        if not pd.isna(data):
            return data, True
    dt = pd.to_datetime(s, dayfirst=True, errors="coerce")
    if pd.isna(dt):
        return None, False
    if getattr(dt, "tzinfo", None) is not None:
        dt = dt.normalize().tz_localize(None)
    return dt, True


def _conv_email(v):
    if _vazio(v):
        return None, True
    s = str(v).strip().lower()
    ok = bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", s))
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
