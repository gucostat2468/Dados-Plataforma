"""Conversores e utilidades de limpeza usados pelo motor_lake."""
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
    return re.sub(r"\s+", " ", s.strip().lower())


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


def _conv_texto(v):
    if _vazio(v):
        return None, True
    return re.sub(r"\s+", " ", str(v).strip()), True


def _conv_numero(v, milhar=True):
    if _vazio(v):
        return None, True
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v), True
    s = re.sub(r"[R$%\s]", "", str(v).strip())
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
        return float(s), True
    except ValueError:
        return None, False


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
        return v.normalize(), True
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S"):
        data = pd.to_datetime(s, format=fmt, errors="coerce")
        if not pd.isna(data):
            return data, True
    dt = pd.to_datetime(s, dayfirst=True, errors="coerce")
    return (dt, True) if not pd.isna(dt) else (None, False)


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
    return (digs, True) if len(digs) == 11 else (None, False)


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
