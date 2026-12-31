"""Prova do ambiente de Gustavo: PostgreSQL RO/TLS, Power BI/Deneb, iPhone.
Rode no notebook: python -m motor_lake.verificar_ambiente
Não lê segredo: usa PG_ANALYTICS_URL/PG_TREINO_URL do ambiente/.env local.
"""
import os, platform, shutil
from pathlib import Path
def _carregar_env():
    for nome in (".env",):
        f=Path(nome)
        if f.exists():
            for linha in f.read_text(encoding="utf-8",errors="ignore").splitlines():
                if "=" in linha and not linha.lstrip().startswith("#"):
                    k,v=linha.split("=",1); os.environ.setdefault(k.strip(),v.strip().strip(chr(34)).strip(chr(39)))
def verificar():
    _carregar_env()
    r={"sistema":platform.platform(),"python":platform.python_version()}
    candidatos=[r"C:\\Program Files\\Microsoft Power BI Desktop\\bin\\PBIDesktop.exe",r"C:\\Program Files (x86)\\Microsoft Power BI Desktop\\bin\\PBIDesktop.exe",os.path.expandvars(r"%LOCALAPPDATA%\\Microsoft\\Power BI Desktop\\bin\\PBIDesktop.exe"),os.path.expandvars(r"%LOCALAPPDATA%\\Microsoft\\WindowsApps\\PBIDesktop.exe")]
    r["power_bi_desktop"]=bool(shutil.which("PBIDesktop") or any(os.path.exists(c) for c in candidatos))
    r["deneb"]="conferir no Power BI: Visualizações > Importar visual > Deneb"
    r["iphone8"]="abrir painel/Excel no iPhone 8 e conferir ranking, legenda e corte"
    url=os.getenv("PG_ANALYTICS_URL") or os.getenv("PG_TREINO_URL")
    r["postgres_url_configurada"]=bool(url)
    if url:
        try:
            import importlib
            conn=importlib.import_module("psycopg2").connect(url); conn.set_session(readonly=True)
            with conn.cursor() as cur:
                cur.execute("show transaction_read_only"); r["postgres_somente_leitura"]=cur.fetchone()[0]
                cur.execute("select ssl from pg_stat_ssl where pid=pg_backend_pid()"); r["postgres_tls"]=bool(cur.fetchone()[0])
            conn.close()
        except Exception as e: r["postgres_erro"]=type(e).__name__
    return r
if __name__=="__main__":
    import json; print(json.dumps(verificar(),ensure_ascii=False,indent=2))
