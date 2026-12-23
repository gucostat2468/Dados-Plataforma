import argparse
import json
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from motor.auditoria import auditar_parquet_vs_gold, auditar_sql_silver_vs_gold
from motor.catalogo import (
    detectar_schema_drift,
    filtrar_tabelas_selecionadas,
    inspecionar_tabelas,
    listar_tabelas_schema,
)
from motor.conexao import (
    carregar_config_bancos,
    criar_engine_destino,
    criar_engine_origem,
    validar_origem_destino_separados,
)
from motor.contrato_semantico_sql import validar_contrato_semantico
from motor.dicionario_dados import gerar_dicionario_dados
from motor.exportador_parquet import (
    exportar_gold_parquet_staging,
    exportar_silver_parquet,
    publicar_parquets_atomico,
    salvar_controle_e_manifesto,
)
from motor.gold_sql import (
    conferir_modelo_publicado,
    construir_gold_staging,
    publicar_silver_gold_atomico,
)
from motor.governanca_sql import gerar_relatorio_governanca
from motor.painel_sql import publicar_painel_sql
from motor.relatorio_analitico_sql import (
    construir_relatorios_negocio,
    gerar_relatorios_analiticos_sql,
)
from motor.silver_sql import executar_silver_tabela
from motor.snapshot_sql import capturar_snapshot_bronze, excluir_schema_snapshot


def imprimir_lista_tabelas(nome_banco: str, schema: str, tabelas: list[dict]) -> None:
    print(f"\n📦 Banco '{nome_banco}' (schema '{schema}') — {len(tabelas)} tabela(s) encontrada(s):")
    print(f"  {'TABELA':32s} | {'LINHAS (est.)':>14s} | {'TAMANHO':>10s}")
    print("  " + "-" * 64)
    for t in tabelas:
        linhas = f"{int(t['linhas_estimadas']):,}".replace(",", ".") if t.get("linhas_estimadas") is not None else "n/d"
        tamanho = f"{float(t['tamanho_mb']):.2f} MB" if t.get("tamanho_mb") is not None else "n/d"
        print(f"  {t['nome']:32s} | {linhas:>14s} | {tamanho:>10s}")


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


def chave_da_trava(banco_destino: str, schema_silver: str, schema_gold: str) -> str:
    """A trava protege os SCHEMAS publicados, não o nome do banco na config.

    Dois bancos configurados com nomes diferentes apontando para o mesmo
    destino e os mesmos schemas silver/gold publicavam ao mesmo tempo e um
    sobrescrevia o Gold do outro (o manifesto de cada pasta apontando para
    dados do vizinho). Quem compartilha schema compartilha a trava.
    """
    return f"esteira_sql:{banco_destino}:{schema_silver}:{schema_gold}"


def limpar_staging_orfao(destino, schema_silver: str, schema_gold: str) -> list[str]:
    """Remove schemas de staging de rodadas mortas (kill/queda) destes schemas.

    Só é seguro sob a trava dos schemas: outra rodada viva com os mesmos
    schemas estaria barrada nela. Sem isto, cada rodada morta deixava uma
    cópia inteira dos dados num schema *_stg_* esquecido no destino.
    """
    removidos = []
    with destino.begin() as conn:
        for base in (schema_silver, schema_gold):
            orfaos = conn.execute(text(
                "SELECT nspname FROM pg_namespace WHERE nspname LIKE :padrao ESCAPE '\\'"
            ), {"padrao": base.replace("\\", "\\\\").replace("%", r"\%")
                .replace("_", r"\_") + r"\_stg\_%"}).scalars().all()
            for nome in orfaos:
                if not nome.startswith(base + "_stg_"):
                    continue
                conn.exec_driver_sql(
                    'DROP SCHEMA IF EXISTS "'
                    + str(nome).replace('"', '""') + '" CASCADE')
                removidos.append(nome)
    return removidos


def gerar_dicionario_dax_sql(nome_banco: str, gold_info: dict, pasta: Path) -> dict:
    """Dicionário DAX da esteira SQL, na mesma pasta do HTML do modelo.

    O HTML promete `<banco>_dicionario_dax.md` e `<banco>_medidas.dax`
    ao lado dele; antes montar_catalogo_sql só era chamado por um
    diagrama morto e os arquivos nunca existiam. O catálogo nasce do
    gold_info publicado e validar_catalogo é trava: referência a
    coluna inexistente barra a rodada antes de publicar.
    """
    from motor_lake.dicionario_dax import (
        escrever_dicionario,
        montar_catalogo_sql,
    )

    catalogo = montar_catalogo_sql(nome_banco, gold_info)
    modelo = {t: list(m.get("colunas") or [])
              for t, m in (gold_info.get("tabelas") or {}).items()}
    return escrever_dicionario(catalogo, pasta, nome_banco, modelo=modelo)


def _gravar_status_snapshot(pasta: Path, run_id: str, estado: str, erro: Exception | None = None) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    conteudo = {"run_id": run_id, "estado": estado,
                "atualizado_em_utc": datetime.now(UTC).isoformat(timespec="seconds")}
    if erro is not None:
        conteudo["tipo_erro"] = type(erro).__name__
    temporario = pasta / "_status.tmp"
    temporario.write_text(json.dumps(conteudo, ensure_ascii=False, indent=2), encoding="utf-8")
    temporario.replace(pasta / "_status.json")


def _garantia_entregas_sql(nome_banco, gold_info, report_tmp, relatorios,
                           governanca, dic_paths, reconciliacao,
                           pasta_silver=None, pasta_modelo=None,
                           resumos_silver=None, relatorios_negocio=None,
                           projeto=None):
    """Trava transversal da esteira SQL, antes da troca atômica.

    Nenhuma entrega errada em silêncio: dicionário DAX auditado contra
    o modelo Gold publicado (referência, agregação, formato, time
    intelligence só com calendário ligado), arquivos prometidos
    existindo (incluindo os DAX que o HTML promete "na mesma pasta"),
    planilhas íntegras com gráfico rotulado e reconciliação aprovada.
    Devolve problemas; vazio = pode publicar e grava o manifesto.
    """
    from motor_lake.dicionario_dax import montar_catalogo_sql
    from motor_lake.garantia_entregas import (
        auditar_catalogo_dax, conferir_arquivo_prometido, conferir_planilha,
        conferir_promessa_dax_no_html, conferir_promessas_no_texto,
        conferir_texto_entregue, escrever_manifesto_garantia)

    problemas = []
    report_tmp = Path(report_tmp)
    # PARIDADE 7+1 + INVENTÁRIO 80 (regra 2026-12-22): SQL entrega o
    # mesmo conjunto das demais esteiras, gerado do que já publicou.
    from motor_lake.contrato_entregas import (
        conferir_conjunto, conferir_inventario, gerar_paridade_sql,
        gravar_registro_inventario, registro_do_projeto)
    relatorios_declarados = bool(relatorios_negocio)
    registro_inventario = registro_do_projeto(
        "sql", projeto,
        tabelas={k: v for k, v in (relatorios_negocio or {}).items()
                 if hasattr(v, "columns")},
        relatorios_declarados=relatorios_declarados)
    gerar_paridade_sql(report_tmp, nome_banco, relatorios=relatorios,
                       governanca=governanca, pasta_silver=pasta_silver,
                       pasta_modelo=pasta_modelo,
                       resumos_silver=resumos_silver,
                       relatorios_negocio=relatorios_negocio,
                       registro=registro_inventario)
    gravar_registro_inventario(report_tmp, nome_banco, registro_inventario)
    problemas += conferir_inventario(registro_inventario)
    problemas += conferir_conjunto(
        report_tmp, nome_banco, publicado=True,
        relatorios_declarados=relatorios_declarados,
        ausencias_declaradas={} if relatorios_declarados else {
            f"{nome_banco}_relatorios.xlsx": "projeto não declara "
            "relatórios de negócio no YAML"})
    if not reconciliacao.get("aprovado"):
        problemas.append("reconciliação Silver×Gold/Parquet não aprovada")
    nome_html = (f"{nome_banco}_guia_modelagem.html"
                 if gold_info.get("modelo_analitico") == "relacional"
                 else f"{nome_banco}_star_schema.html")
    prometidos = {
        "relatorio_completo": [Path(relatorios["completo"]).name,
                               nome_html],
        "governanca": [Path(governanca["xlsx"]).name,
                       Path(governanca["json"]).name],
        "dicionario_dax": [f"{nome_banco}_dicionario_dax.md",
                           f"{nome_banco}_medidas.dax"],
        "star_schema_html": [nome_html],
        "paridade_7_mais_1": [
            f"{nome_banco}_dados.xlsx", f"{nome_banco}_qualidade.xlsx",
            f"{nome_banco}_modelo.xlsx",
            f"{nome_banco}_relatorio_completo.xlsx",
            f"{nome_banco}_relatorio_erros.xlsx",
            f"{nome_banco}_devolucao_erros.xlsx"]
        + ([f"{nome_banco}_relatorios.xlsx"]
           if relatorios_declarados else []),
    }
    entregas = {}
    for entrega, arquivos in prometidos.items():
        entregas[entrega] = {"arquivos": arquivos,
                             "checagens": ["arquivo prometido existe",
                                           "integridade do artefato"]}
        for arquivo in arquivos:
            problemas += conferir_arquivo_prometido(report_tmp / arquivo,
                                                    entrega)
    for caminho in dic_paths.values():
        problemas += conferir_arquivo_prometido(
            report_tmp / Path(caminho).name, "dicionário de dados")
    for caminho in sorted(report_tmp.glob("*.xlsx")):
        problemas += conferir_planilha(caminho, caminho.name)
    html = report_tmp / nome_html
    if html.is_file():
        texto = html.read_text(encoding="utf-8", errors="replace")
        problemas += conferir_texto_entregue(html, "star schema HTML")
        problemas += conferir_promessas_no_texto(texto, report_tmp,
                                                 "star schema HTML")
        problemas += conferir_promessa_dax_no_html(
            texto, report_tmp, nome_banco, "star schema HTML")
    # dicionário DAX auditado contra o Gold publicado desta esteira
    tabelas = gold_info.get("tabelas") or {}
    modelo_publicado = {str(t): [str(c) for c in meta.get("colunas") or []]
                        for t, meta in tabelas.items()}
    rels = gold_info.get("relacionamentos") or []
    relacoes = [(str(r["fato"]), str(r["dim"])) for r in rels
                if r.get("fato") and r.get("dim")]
    relacoes_colunas = [((str(r["dim"]), str(r["coluna_dim"])),
                         (str(r["fato"]), str(r["coluna_fato"])))
                        for r in rels if r.get("coluna_dim")
                        and r.get("coluna_fato")]
    agregacoes = {}
    for tnome, meta in tabelas.items():
        declaradas = meta.get("medidas")
        if isinstance(declaradas, dict):
            for coluna, agg in declaradas.items():
                agregacoes[(str(tnome), str(coluna))] = agg
    try:
        catalogo = montar_catalogo_sql(nome_banco, gold_info)
        problemas += auditar_catalogo_dax(
            catalogo, modelo_publicado, relacoes=relacoes,
            agregacoes_declaradas=agregacoes,
            relacoes_colunas=relacoes_colunas)
        entregas["dicionario_dax"]["checagens"] += [
            "toda medida oficial referencia tabela/coluna publicada",
            "agregação oficial respeita a declarada",
            "time intelligence só com calendário ligado ao fato",
            "oficial × sugestão rotulado e contagens batendo"]
    except Exception as erro:  # noqa: BLE001 - auditoria que quebra reprova
        problemas.append(f"dicionário DAX: auditoria não rodou "
                         f"({type(erro).__name__}: {erro})")
    if not problemas:
        escrever_manifesto_garantia(report_tmp, nome_banco,
                                    "SQL (rodar_sql.py)", entregas)
    return problemas


def main() -> None:
    parser = argparse.ArgumentParser(description="Esteira ELT PostgreSQL -> Star Schema -> Parquet (Power BI)")
    parser.add_argument("--banco", required=True, help="Nome do banco configurado em config/bancos.yaml")
    parser.add_argument("--tabelas", default=None, help="Sobrescreve o YAML: lista separada por vírgula (ex: vendas,clientes) ou '*'")
    parser.add_argument("--listar", action="store_true", help="Apenas lista as tabelas disponíveis no banco e encerra")
    parser.add_argument("--plano", action="store_true", help="Raio-X (Dry-Run): mostra PKs, FKs, Fato/Dim, LGPD e Schema Drift sem gravar nada")
    parser.add_argument("--incremental", action="store_true", help="Ativa carga incremental por watermark nas tabelas configuradas")
    args = parser.parse_args()

    t0 = time.perf_counter()
    bancos = carregar_config_bancos()
    if args.banco not in bancos:
        raise SystemExit(f"❌ Banco '{args.banco}' não encontrado em config/bancos.yaml. Disponíveis: {list(bancos.keys())}")

    cfg_banco = bancos[args.banco]
    schema_orig = cfg_banco.get("schema_origem", "public")
    schema_sil = cfg_banco.get("schema_silver", "dw_silver")
    schema_gold = cfg_banco.get("schema_gold", "dw_gold")

    origem = criar_engine_origem(cfg_banco)
    todas = listar_tabelas_schema(origem, schema_orig)

    if args.listar:
        imprimir_lista_tabelas(args.banco, schema_orig, todas)
        origem.dispose()
        return

    selecao = args.tabelas if args.tabelas is not None else cfg_banco.get("tabelas", "*")
    escolhidas = filtrar_tabelas_selecionadas(todas, selecao, cfg_banco.get("ignorar"))
    if not escolhidas:
        raise SystemExit("⚠️ Nenhuma tabela selecionada após aplicar os filtros.")

    infos = inspecionar_tabelas(origem, schema_orig, escolhidas)
    for info in infos:
        papel = (cfg_banco.get("regras_tabelas") or {}).get(info.nome, {}).get("papel")
        if papel:
            papel = str(papel).upper()
            papeis_validos = {"FATO", "DIM"} if cfg_banco.get("modelo_analitico", "auto") != "relacional" else {"FATO", "DIM", "TABELA"}
            if papel not in papeis_validos:
                origem.dispose()
                raise SystemExit(f"Papel inválido para {info.nome}: use FATO ou DIM.")
            info.papel_sugerido = papel
    lacunas_semanticas = validar_contrato_semantico(infos, cfg_banco)
    # a pasta do lake pode ser configurada: o drift tem de olhar o manifesto
    # onde a rodada anterior publicou, não sempre em datalake_sql/
    root_dl = Path(cfg_banco.get("pasta_datalake") or os.getenv("DATALAKE_SQL_PASTA") or "datalake_sql")
    drift = detectar_schema_drift(infos, root_dl / args.banco / "02_gold" / "_manifesto.json")

    if args.plano:
        imprimir_plano(args.banco, infos, drift)
        if lacunas_semanticas:
            print("\n  METADADOS DE NEGÓCIO PENDENTES (a execução integral será bloqueada):")
            for lacuna in lacunas_semanticas:
                print(f"     - {lacuna}")
        origem.dispose()
        return

    if lacunas_semanticas:
        origem.dispose()
        detalhes = "\n - ".join(lacunas_semanticas)
        raise SystemExit(
            "Execução interrompida antes de extrair os dados: o contrato semântico está incompleto. "
            "Complete config/bancos.yaml e revise no modo --plano:\n - " + detalhes
        )

    if args.incremental:
        origem.dispose()
        raise SystemExit("--incremental foi desativado nesta versao segura: a captura Bronze usa snapshot completo para preservar consistencia entre tabelas.")

    try:
        destino = criar_engine_destino(cfg_banco)
        validar_origem_destino_separados(origem, destino)
    except Exception:
        if "destino" in locals():
            destino.dispose()
        origem.dispose()
        raise
    # microssegundos + pid: dois bancos no mesmo destino (ou duas rodadas no
    # mesmo segundo) nao podem compartilhar schema snapshot/staging
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ") + f"_{os.getpid()}"
    sufixo = run_id.replace("T", "_").replace("Z", "")
    schema_snapshot = f"bronze_{sufixo}"
    schema_silver_stg = f"{schema_sil}_stg_{sufixo}"
    schema_gold_stg = f"{schema_gold}_stg_{sufixo}"
    root_dl = Path(cfg_banco.get("pasta_datalake") or os.getenv("DATALAKE_SQL_PASTA") or "datalake_sql")
    raiz_banco = root_dl / args.banco
    bronze_dir = raiz_banco / "00_bronze" / run_id
    gold_dir = raiz_banco / "02_gold"
    report_tmp = gold_dir / f"_relatorios_tmp_{run_id}"
    pasta_silver_tmp = raiz_banco / f"01_silver_tmp_{sufixo}"
    pasta_modelo_tmp = gold_dir / f"modelo_tmp_{sufixo}"

    print(f"🚀 ESTEIRA SQL ISOLADA — '{args.banco}' ({len(infos)} tabela(s)); origem somente leitura; destino separado")
    lock_conn = destino.connect()
    lock_key = chave_da_trava(destino.url.database, schema_sil, schema_gold)
    lock_adquirido = bool(lock_conn.execute(
        text("SELECT pg_try_advisory_lock(hashtext(:chave))"), {"chave": lock_key}
    ).scalar())
    if not lock_adquirido:
        lock_conn.close()
        destino.dispose()
        origem.dispose()
        raise SystemExit(
            f"Ja existe uma execucao da esteira publicando nos schemas "
            f"'{schema_sil}'/'{schema_gold}' deste banco de destino "
            f"(banco '{args.banco}' ou outro com os mesmos schemas).")
    commit_publicado = False
    captura_completa = False
    try:
        orfaos = limpar_staging_orfao(destino, schema_sil, schema_gold)
        if orfaos:
            print(f"   Limpeza: {len(orfaos)} schema(s) de staging de rodada morta removido(s).")
        captura = capturar_snapshot_bronze(
            origem, destino, infos, schema_orig, schema_snapshot, bronze_dir,
            tamanho_lote=int(cfg_banco.get("tamanho_lote_extracao", 10_000)),
        )
        captura_completa = True
        _gravar_status_snapshot(bronze_dir, run_id, "snapshot_capturado")
        cfg_exec = {
            **cfg_banco, "schema_origem": schema_snapshot, "schema_silver": schema_silver_stg,
            "schema_gold_staging": schema_gold_stg, "_linhas_snapshot": captura["linhas_por_tabela"],
        }
        resumos_silver = []
        for info in infos:
            res = executar_silver_tabela(destino, args.banco, info, cfg_exec, Path("sql"), incremental=False)
            resumos_silver.append(res)
            detalhe_data = (f"; {res['linhas_data_invalida']:,} com data invalida"
                            if res.get("linhas_data_invalida") else "")
            print(f"  Silver [{res['tabela']}]: {res['linhas_origem']:,} -> {res['linhas_silver']:,}; "
                  f"{res['linhas_duplicadas']:,} duplicadas; {res['linhas_quarentena']:,} separadas para revisao"
                  f"{detalhe_data}".replace(",", "."))

        gold_info = construir_gold_staging(destino, infos, cfg_exec)
        # Trava HTML = publicado = DAX = FKs reais: divergência entre o
        # banco staging, o gold_info do guia e o catálogo DAX barra a
        # publicação nomeando o problema, em vez de entregar guia errado.
        divergencias_modelo = conferir_modelo_publicado(destino, gold_info)
        if divergencias_modelo:
            raise RuntimeError(
                "Conferencia do modelo publicado reprovada: "
                + "; ".join(divergencias_modelo[:10]))
        reconciliacao = auditar_sql_silver_vs_gold(destino, schema_silver_stg, gold_info["schema_staging"], gold_info)
        if not reconciliacao["aprovado"]:
            raise RuntimeError(f"Reconciliacao SQL reprovada: {[c for c in reconciliacao['checagens'] if not c['ok']]}")

        if pasta_silver_tmp.exists():
            shutil.rmtree(pasta_silver_tmp)
        if pasta_modelo_tmp.exists():
            shutil.rmtree(pasta_modelo_tmp)
        exportar_silver_parquet(
            destino, args.banco, schema_silver_stg, resumos_silver,
            root_datalake=root_dl, cfg_banco=cfg_exec, pasta_staging=pasta_silver_tmp,
        )
        pasta_modelo_tmp, mapa_arqs = exportar_gold_parquet_staging(
            destino, args.banco, gold_info["schema_staging"], gold_info, cfg_exec,
            root_datalake=root_dl, pasta_staging=pasta_modelo_tmp,
        )
        # layout real do Parquet publicado (arquivo único x partes
        # fato__ano=AAAA__part-*.parquet) vai para o HTML: a
        # importação aponta para o que existe, nunca para um
        # fato.parquet inexistente em fato particionado/em partes
        gold_info["arquivos_modelo"] = mapa_arqs
        reconciliacao = auditar_parquet_vs_gold(pasta_modelo_tmp, gold_info, reconciliacao)
        if not reconciliacao["aprovado"]:
            raise RuntimeError(f"Reconciliacao Parquet reprovada: {[c for c in reconciliacao['checagens'] if not c['ok']]}")

        # DAX na mesma pasta onde o HTML do modelo promete os arquivos
        # (report_tmp publica atomicamente junto com os relatórios)
        dax_paths = gerar_dicionario_dax_sql(args.banco, gold_info, report_tmp)
        limite_amostra = int(cfg_banco.get("limite_amostra_relatorio", 20_000))
        relatorios_negocio, definicoes_relatorios = construir_relatorios_negocio(
            destino, cfg_exec, gold_info,
            limite_linhas=int(cfg_banco.get("max_linhas_relatorio", 10_000)),
        )
        relatorios = gerar_relatorios_analiticos_sql(
            args.banco, destino, cfg_exec, relatorios_negocio, definicoes_relatorios,
            infos, resumos_silver, gold_info, reconciliacao,
            schema_snapshot, schema_silver_stg, report_tmp, limite_amostra=limite_amostra,
            run_id=run_id, origem={"dialeto": origem.dialect.name, "banco": origem.url.database,
                                  "schema": schema_orig},
            gerado_em_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        governanca = gerar_relatorio_governanca(
            args.banco, origem, destino, schema_orig, schema_sil, schema_gold, run_id,
            infos, captura, resumos_silver, gold_info, reconciliacao, drift,
            time.perf_counter() - t0, report_tmp, schema_silver_staging=schema_silver_stg,
            cfg_banco=cfg_exec, pasta_sql=Path("sql"),
            pasta_historico=raiz_banco / "_controle" / "execucoes.csv",
            responsavel=cfg_banco.get("responsavel"),
            limite_detalhes=int(cfg_banco.get("limite_detalhes_governanca", 5_000)),
        )
        dic_paths = gerar_dicionario_dados(
            args.banco, infos, resumos_silver, gold_info, report_tmp, incluir_excel=False
        )

        # TRAVA DE GARANTIA DAS ENTREGAS: nenhuma entrega errada em
        # silêncio, em nenhum banco/projeto. Divergiu, reprova antes da
        # troca atômica e o publicado anterior fica intacto.
        problemas_garantia = _garantia_entregas_sql(
            args.banco, gold_info, report_tmp, relatorios, governanca,
            dic_paths, reconciliacao, pasta_silver=pasta_silver_tmp,
            pasta_modelo=pasta_modelo_tmp, resumos_silver=resumos_silver,
            relatorios_negocio=relatorios_negocio, projeto=cfg_banco)
        if problemas_garantia:
            from motor_lake.garantia_entregas import ErroGarantiaEntrega
            raise ErroGarantiaEntrega(
                problemas_garantia, f"banco {args.banco!r} (SQL)")
        # A trava é da sessão: se a conexão dela caiu no meio (rede, servidor
        # reiniciado), o PostgreSQL soltou a trava em silêncio e outra rodada
        # pode ter entrado. Reconfirmar antes de publicar: na mesma sessão o
        # try_lock é reentrante e devolve True; se outra sessão pegou, devolve
        # False e esta rodada para sem sobrescrever a outra.
        if not bool(lock_conn.execute(
                text("SELECT pg_try_advisory_lock(hashtext(:chave))"),
                {"chave": lock_key}).scalar()):
            raise RuntimeError(
                "A trava da esteira foi perdida no meio da rodada (conexão com "
                "o destino caiu?) e outra execução assumiu os schemas. Nada "
                "foi publicado por esta rodada; rode de novo quando a outra "
                "terminar.")
        # A fonte só foi lida. Schemas e arquivos trocam juntos com rollback em caso de erro.
        pasta_silver = raiz_banco / "01_silver"
        gold_dir.mkdir(parents=True, exist_ok=True)
        report_dir = gold_dir / "relatorios" / run_id
        publicar_parquets_atomico(
            [(pasta_silver_tmp, pasta_silver), (pasta_modelo_tmp, gold_dir / "modelo"), (report_tmp, report_dir)],
            apos_publicar=lambda: publicar_silver_gold_atomico(
                destino, schema_sil, schema_silver_stg, schema_gold, gold_info["schema_staging"]
            ),
        )
        commit_publicado = True
        try:
            _gravar_status_snapshot(bronze_dir, run_id, "publicado")
        except OSError as erro_status:
            print(f"Aviso: dados publicados, mas status Bronze nao foi atualizado: {erro_status}")
        pasta_modelo = gold_dir / "modelo"

        dur = time.perf_counter() - t0
        arqs_ctrl = salvar_controle_e_manifesto(
            args.banco, infos, resumos_silver, gold_info, reconciliacao, mapa_arqs, drift, dur,
            root_datalake=root_dl,
            metadados_execucao={
                "run_id": run_id, "responsavel": cfg_banco.get("responsavel", ""),
                "versao_regras": governanca["versao_regras"],
                "origem": f"{origem.dialect.name}://{origem.url.host}:{origem.url.port}/{origem.url.database}",
                "destino_analitico": f"{destino.dialect.name}://{destino.url.host}:{destino.url.port}/{destino.url.database}",
            },
        )
        excluir_schema_snapshot(destino, schema_snapshot)
        nome_modelagem = (f"{args.banco}_guia_modelagem.html"
                          if gold_info.get("modelo_analitico") == "relacional"
                          else f"{args.banco}_star_schema.html")
        try:
            painel_sql, indice_paineis = publicar_painel_sql(
                args.banco, cfg_exec, relatorios_negocio, definicoes_relatorios,
                report_dir / nome_modelagem, gold_info.get("modelo_analitico", "estrela"),
            )
        except Exception as erro_painel:
            raise RuntimeError(
                f"A execucao {run_id} foi publicada, mas o dashboard web SQL nao foi gerado: {erro_painel}"
            ) from erro_painel
        print(f"\n✅ PUBLICADO em {dur:.1f}s; divergencia={reconciliacao['divergencia_max']} · orfaos={reconciliacao['total_orfaos']}")
        print(f"   Bronze: {bronze_dir}")
        print(f"   Silver: {pasta_silver}; Gold/Parquet: {pasta_modelo}")
        print(f"   Excel executivo/analitico: {relatorios['completo'].name} em {report_dir}")
        print(f"   Excel governanca/rastreabilidade: {governanca['xlsx'].name} em {report_dir}")
        modelo_html = f"{args.banco}_{'guia_modelagem' if gold_info.get('modelo_analitico') == 'relacional' else 'star_schema'}.html"
        print(f"   Modelagem: {modelo_html}; Dicionario: {dic_paths['html'].name}")
        print(f"   Hierarquias/seguranca: {relatorios['hierarquias_seguranca'].name} em {report_dir}")
        print(f"   DAX: {dax_paths['md'].name} e {dax_paths['dax'].name} em {report_dir}")
        print(f"   Painel web: {painel_sql}; indice geral: {indice_paineis}")
        print(f"   Manifesto: {arqs_ctrl['manifesto']}; Auditoria: {arqs_ctrl['reconciliacao']}")
    except Exception as erro:
        if commit_publicado:
            raise RuntimeError(
                f"Os dados da execucao {run_id} foram publicados, mas houve falha em uma etapa pos-publicacao. "
                "Valide manifesto e historico antes de continuar."
            ) from erro
        if captura_completa:
            try:
                estado_falha = "falha_pos_publicacao" if commit_publicado else "falha_apos_snapshot"
                _gravar_status_snapshot(bronze_dir, run_id, estado_falha, erro)
            except OSError as erro_status:
                print(f"Aviso: falha ao registrar status do Bronze: {erro_status}")
        elif bronze_dir.exists():
            shutil.rmtree(bronze_dir)
        # Tudo que e removido aqui pertence ao run atual e ao destino analitico separado.
        for schema in (schema_snapshot, schema_silver_stg, schema_gold_stg):
            try:
                with destino.begin() as conn:
                    conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            except SQLAlchemyError as erro_limpeza:
                print(f"Aviso: falha ao remover schema temporario {schema}: {erro_limpeza}")
        for pasta in (pasta_silver_tmp, pasta_modelo_tmp, report_tmp):
            if pasta.exists():
                try:
                    shutil.rmtree(pasta)
                except OSError as erro_limpeza:
                    print(f"Aviso: falha ao remover temporarios em {pasta}: {erro_limpeza}")
        raise
    finally:
        try:
            lock_conn.execute(text("SELECT pg_advisory_unlock(hashtext(:chave))"), {"chave": lock_key})
        except SQLAlchemyError as erro_lock:
            print(f"Aviso: falha ao liberar advisory lock; invalidando conexao: {erro_lock}")
            lock_conn.invalidate()
        finally:
            lock_conn.close()
        origem.dispose()
        destino.dispose()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, FileNotFoundError) as erro:
        # Ex.: variável do .env faltando — mensagem simples, sem traceback.
        raise SystemExit(f"❌ {erro}") from erro
