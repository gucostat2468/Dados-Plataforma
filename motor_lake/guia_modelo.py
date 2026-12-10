"""Gera o guia Markdown (<projeto>_guia_power_bi.md) para montar o Star Schema no Power BI."""
from pathlib import Path

from motor_lake import config as cfg


def gerar_guia(nome, projeto, dims, fatos, calendario, relatorios, pasta_gold_final, caminho_md):
    linhas = [
        f"# Guia Power BI — {nome}",
        "",
        f"Pasta do modelo Parquet: `{pasta_gold_final / 'modelo'}`",
        "",
        "## Tabelas do Modelo",
    ]
    for nf, df in fatos.items():
        linhas.append(f"- **Fato `{nf}`**: {len(df):,} linhas".replace(",", "."))
    for nd, df in dims.items():
        linhas.append(f"- **Dimensão `{nd}`**: {max(0, len(df)-1):,} linhas (+ linha `-1` Não informado)".replace(",", "."))
    if len(calendario):
        linhas.append(f"- **Calendário `dim_calendario`**: {len(calendario):,} dias (marcar como Tabela de Datas)".replace(",", "."))

    linhas += ["", "## Relacionamentos (1 : N, direção única)"]
    fatos_cfg = (projeto.get("modelo") or {}).get("fatos") or {}
    for nf, fcfg in fatos_cfg.items():
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd in dims:
                sk = dims[nd].columns[0]
                linhas.append(f"- `{nd}[{sk}]` (1) → (*) `{nf}[{sk}]`")
        if fcfg.get("data") and len(calendario):
            linhas.append(f"- `dim_calendario[data]` (1) → (*) `{nf}[data]`")

    Path(caminho_md).write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return Path(caminho_md)
