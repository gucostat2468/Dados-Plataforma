"""Publica resultados SQL no mesmo painel web e indice usados pelos projetos de arquivos."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from motor_lake.caminhos import GOLD, raiz_do_lake
from motor_lake.painel import gerar_indice_paineis, gerar_painel


def publicar_painel_sql(
    nome: str,
    projeto_sql: dict,
    relatorios: dict,
    definicoes: dict,
    html_modelagem: Path,
    tipo_modelagem: str,
) -> tuple[Path, Path]:
    """Gera o dashboard SQL e atualiza o indice geral depois da publicacao Gold."""
    raiz = raiz_do_lake()
    slug = f"SQL_{nome}"
    pasta_gold = raiz / GOLD / slug
    pasta_auxiliar = pasta_gold / "_painel"
    pasta_auxiliar.mkdir(parents=True, exist_ok=True)
    for antigo in pasta_auxiliar.glob("*.json"):
        antigo.unlink()

    if tipo_modelagem == "relacional":
        nome_html = f"{slug}_guia_modelagem.html"
        dados_modelagem = {
            "tipo_modelagem": "relacional",
            "titulo_modelagem": "Guia de modelagem para Power BI",
            "descricao_modelagem": "Consulte entidades, chaves e relacoes e siga as instrucoes para escolher a modelagem apropriada.",
        }
    else:
        nome_html = f"{slug}_star_schema.html"
        dados_modelagem = {
            "tipo_modelagem": "estrela",
            "titulo_modelagem": "O modelo para o Power BI (star schema)",
            "descricao_modelagem": "Explore o desenho, mova as tabelas e siga as instrucoes com os nomes deste projeto.",
        }
    shutil.copy2(html_modelagem, pasta_gold / nome_html)

    relatorios_cfg = projeto_sql.get("relatorios") or {}
    for nome_relatorio, (df, formatos) in relatorios.items():
        definicao = definicoes.get(nome_relatorio) or relatorios_cfg.get(nome_relatorio) or {}
        agrupamentos_cfg = definicao.get("agrupar_por") or []
        agrupamentos = [str(c).rsplit(".", 1)[-1] for c in agrupamentos_cfg]
        temporal = [str(c).rsplit(".", 1)[-1] for c in agrupamentos_cfg
                    if str(c).startswith("dim_calendario.")]
        medidas = [c for c in df.columns if c not in agrupamentos]
        conteudo = {
            "agrupar_por": agrupamentos,
            "temporal": temporal,
            "medidas": [{"nome": medida, "formato": formatos.get(medida, "decimal")} for medida in medidas],
            "filtro": definicao.get("filtro"),
            "linhas": json.loads(df.to_json(orient="records", force_ascii=False, date_format="iso")),
        }
        (pasta_auxiliar / f"{nome_relatorio}.json").write_text(
            json.dumps(conteudo, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    projeto_painel = {
        **dados_modelagem,
        "descricao": projeto_sql.get("objetivo_analise") or projeto_sql.get("descricao") or f"Analise SQL: {nome}",
        "perguntas_negocio": projeto_sql.get("perguntas_negocio") or [],
        "relatorios": relatorios_cfg,
        "visualizacao_web": projeto_sql.get("visualizacao_web"),
    }
    painel = gerar_painel(slug, projeto_painel, raiz)
    indice = gerar_indice_paineis(raiz)
    return painel, indice
