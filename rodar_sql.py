import argparse
import time
from pathlib import Path

from motor.auditoria import auditar_parquet_vs_gold, auditar_sql_silver_vs_gold
from motor.catalogo import (
    detectar_schema_drift,
    filtrar_tabelas_selecionadas,
    inspecionar_tabelas,
    listar_tabelas_schema,
)
from motor.conexao import carregar_config_bancos, criar_engine_banco
from motor.diagrama_powerbi import gerar_diagrama_e_dax
from motor.dicionario_dados import gerar_dicionario_dados
from motor.exportador_parquet import (
    exportar_gold_parquet_staging,
    exportar_silver_parquet,
    publicar_parquet_atomico,
    salvar_controle_e_manifesto,
)
from motor.gold_sql import construir_gold_staging, publicar_gold_atomico
from motor.silver_sql import executar_silver_tabela


def imprimir_lista_tabelas(nome_banco: str, schema: str, tabelas: list[dict]) -> None:
    print(f"\n📦 Banco '{nome_banco}' (schema '{schema}') — {len(tabelas)} tabela(s) encontrada(s):")
    print(f"  {'TABELA':32s} | {'LINHAS (est.)':>14s} | {'TAMANHO':>10s}")
    print("  " + "-" * 64)
    for t in tabelas:
        print(f"  {t['nome']:32s} | {int(t['linhas_estimadas']):>14,} | {float(t['tamanho_mb']):>7.2f} MB".replace(",", "."))


def imprimir_plano(nome_banco: str, infos: list, drift: list[dict]) -> None:
    print(f"\n🔍 PLANO DE EXECUÇÃO (DRY-RUN) — Banco '{nome_banco}' ({len(infos)} tabela(s))")
    print("  Nenhuma alteração foi feita no PostgreSQL nem nos arquivos Parquet.\n")
    for info in infos:
        pks = ", ".join(info.pks) or "-"
        fks = ", ".join(f"{f['coluna_origem']}->{f['tabela_destino']}" for f in info.fks) or "-"
        lgpd = [c.nome for c in info.colunas if c.eh_lgpd]
        print(f"  • [{info.papel_sugerido:4s}] {info.nome} ({info.linhas_estimadas:,} linhas · {info.tamanho_mb:.2f} MB)".replace(",", "."))
        print(f"         PK: {pks} | FKs: {fks}")
        if lgpd:
            print(f"         🛡️ LGPD detectada (excluída da Gold): {', '.join(lgpd)}")
    if drift:
        print("\n  ⚠️ ALERTAS DE SCHEMA DRIFT (mudanças desde a última execução):")
        for d in drift:
            print(f"     - [{d['tipo']}] {d['tabela']}: {d['detalhe']}")
    else:
        print("\n  ✅ Sem alterações inesperadas de schema (Schema Drift = 0).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Esteira ELT PostgreSQL -> Star Schema -> Parquet (Power BI)")
    parser.add_argument("--banco", required=True, help="Nome do banco configurado em config/bancos.yaml")
    parser.add_argument("--tabelas", default=None, help="Sobrescreve o YAML: lista separada por vírgula (ex: vendas,clientes) ou '*'")
    parser.add_argument("--listar", action="store_true", help="Apenas lista as tabelas disponíveis no banco e encerra")
    parser.add_argument("--plano", action="store_true", help="Raio-X (Dry-Run): mostra PKs, FKs, Fato/Dim, LGPD e Schema Drift sem gravar nada")
    parser.add_argument("--incremental", action="store_true", help="Ativa carga incremental por watermark nas tabelas configuradas")
    args = parser.parse_args()

    t0 = time.time()
    bancos = carregar_config_bancos()
    if args.banco not in bancos:
        raise SystemExit(f"❌ Banco '{args.banco}' não encontrado em config/bancos.yaml. Disponíveis: {list(bancos.keys())}")

    cfg_banco = bancos[args.banco]
    schema_orig = cfg_banco.get("schema_origem", "public")
    schema_sil = cfg_banco.get("schema_silver", "dw_silver")
    schema_gold = cfg_banco.get("schema_gold", "dw_gold")

    engine = criar_engine_banco(cfg_banco)
    todas = listar_tabelas_schema(engine, schema_orig)

    if args.listar:
        imprimir_lista_tabelas(args.banco, schema_orig, todas)
        return

    selecao = args.tabelas if args.tabelas is not None else cfg_banco.get("tabelas", "*")
    escolhidas = filtrar_tabelas_selecionadas(todas, selecao, cfg_banco.get("ignorar"))
    if not escolhidas:
        raise SystemExit("⚠️ Nenhuma tabela selecionada após aplicar os filtros.")

    infos = inspecionar_tabelas(engine, schema_orig, escolhidas)
    root_dl = Path("datalake_sql")
    drift = detectar_schema_drift(infos, root_dl / args.banco / "02_gold" / "_manifesto.json")

    if args.plano:
        imprimir_plano(args.banco, infos, drift)
        return

    print(f"🚀 ESTEIRA POSTGRESQL — Banco '{args.banco}' ({len(infos)} tabela(s))")
    if drift:
        print(f"⚠️  Schema Drift detectado ({len(drift)} alerta(s)):")
        for d in drift:
            print(f"    - [{d['tipo']}] {d['tabela']}: {d['detalhe']}")

    # 1. SILVER (Limpeza, Padronização, Deduplicação, Quarentena e Regras de Negócio em SQL)
    pasta_sql = Path("sql")
    resumos_silver = []
    for info in infos:
        res = executar_silver_tabela(engine, args.banco, info, cfg_banco, pasta_sql, incremental=args.incremental)
        resumos_silver.append(res)
        regra_txt = f" · regra={res['regra_negocio']}" if res["regra_negocio"] else ""
        print(f"  🧹 Silver [{res['tabela']}]: {res['linhas_origem']:,} -> {res['linhas_silver']:,} válidas · {res['linhas_quarentena']:,} quarentena{regra_txt}".replace(",", "."))

    # 2. GOLD STAGING (Star Schema com PK, FK, índices, linha -1 Kimball e Dicionário COMMENT ON)
    gold_info = construir_gold_staging(engine, infos, cfg_banco)
    print(f"  ⭐ Gold Staging ({gold_info['schema_staging']}): {len(gold_info['tabelas'])} tabela(s) · {len(gold_info['relacionamentos'])} FK(s)")

    # 3. TRAVA CONTÁBIL SQL (Silver == Gold Staging + 0 órfãos)
    reconciliacao = auditar_sql_silver_vs_gold(engine, schema_sil, gold_info["schema_staging"], gold_info)
    if not reconciliacao["aprovado"]:
        falhas = [c for c in reconciliacao["checagens"] if not c["ok"]]
        raise SystemExit(f"❌ TRAVA CONTÁBIL SQL FALHOU — publicação abortada: {falhas}")

    # 4. EXPORTAÇÃO PARQUET (Staging) + RECONCILIAÇÃO PARQUET == GOLD
    exportar_silver_parquet(engine, args.banco, schema_sil, resumos_silver, root_datalake=root_dl)
    pasta_modelo_tmp, mapa_arqs = exportar_gold_parquet_staging(
        engine, args.banco, gold_info["schema_staging"], gold_info, cfg_banco, root_datalake=root_dl
    )
    reconciliacao = auditar_parquet_vs_gold(pasta_modelo_tmp, gold_info, reconciliacao)
    if not reconciliacao["aprovado"]:
        falhas = [c for c in reconciliacao["checagens"] if not c["ok"]]
        raise SystemExit(f"❌ TRAVA CONTÁBIL PARQUET FALHOU — publicação abortada: {falhas}")

    # 5. PUBLICAÇÃO ATÔMICA (Postgres dw_gold_staging -> dw_gold + Parquet modelo_tmp -> modelo)
    publicar_gold_atomico(engine, schema_gold)
    pasta_modelo = publicar_parquet_atomico(pasta_modelo_tmp)

    dur = time.time() - t0
    arqs_ctrl = salvar_controle_e_manifesto(
        args.banco, infos, resumos_silver, gold_info, reconciliacao, mapa_arqs, drift, dur, root_datalake=root_dl
    )
    diag_path = gerar_diagrama_e_dax(args.banco, gold_info, reconciliacao, root_dl / args.banco / "02_gold")
    dic_paths = gerar_dicionario_dados(args.banco, infos, resumos_silver, gold_info, root_dl / args.banco / "02_gold")

    print(f"\n✅ PUBLICADO COM SUCESSO em {dur:.1f}s — Divergência: R$ {reconciliacao['divergencia_max']:.2f} · Órfãos: {reconciliacao['total_orfaos']}")
    print(f"   📁 Parquet Power BI: {pasta_modelo}")
    print(f"   ⭐ Diagrama + DAX:   {diag_path}")
    print(f"   📖 Dicionário HTML:  {dic_paths['html']}")
    print(f"   📝 Dicionário MD:    {dic_paths['md']}")
    if "xlsx" in dic_paths:
        print(f"   📊 Dicionário Excel: {dic_paths['xlsx']}")
    print(f"   📋 Manifesto:        {arqs_ctrl['manifesto']}")
    print(f"   🧾 Auditoria:        {arqs_ctrl['reconciliacao']}")


if __name__ == "__main__":
    main()
