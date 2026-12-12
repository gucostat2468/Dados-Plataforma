"""Caça a defeitos, rodadas 121-125: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _projeto_base():
    return {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id",
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "data": {"tipo": "data"},
                                   "regiao": {"tipo": "texto"},
                                   "cidade": {"tipo": "texto"},
                                   "custo": {"tipo": "numero"},
                                   "valor": {"tipo": "numero"}}}},
        "modelo": {
            "dimensoes": {"dim_regiao": {"tabela": "vendas",
                                         "chave": "regiao",
                                         "atributos": ["regiao",
                                                       "cidade"]}},
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "dimensoes": ["dim_regiao"],
                "medidas": ["valor", "custo"]}}}}


# --- Rodada 121: segurança por medida em métrica/goals -----------------

def test_rodada121_medida_restrita_metrica_goals():
    # Antes, modelo.metricas era ignorado em silêncio: scorecard
    # sobre o Custo total oculto mostrava valor e atingimento
    # para o papel vendedor, e o check-in entregava o status
    # fora do Power BI sem RLS/OLS junto.
    import copy

    from motor_lake.metricas import montar_metricas, renderizar_md
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {
        "vendedor": {"medidas_ocultas": ["Custo total"],
                     "colunas_ocultas": ["dim_regiao.cidade"]},
        "diretoria": {}}}
    projeto["modelo"]["metricas"] = {"painel_diretoria": {
        "descricao": "Metas do trimestre",
        "papeis": ["diretoria"],
        "objetivos": {"valor_do_trimestre": {
            "medida": "Valor total", "alvo": 1000000,
            "direcao": "maior_melhor",
            "responsavel_papel": "diretoria",
            "filtros": {"dim_regiao.regiao": ["Sul"]}}}}}
    assert validar_projetos({"loja": projeto}) == []
    # medida restrita para papel que a vê continua permitida
    copia = copy.deepcopy(projeto)
    copia["modelo"]["metricas"]["painel_diretoria"][
        "objetivos"]["valor_do_trimestre"].update(
            medida="Custo total", direcao="menor_melhor")
    assert validar_projetos({"loja": copia}) == []

    def objetivo(p):
        return p["modelo"]["metricas"]["painel_diretoria"][
            "objetivos"]["valor_do_trimestre"]

    for mexer in (
            # quem vê o scorecard não vê a medida
            lambda p: (objetivo(p).update(medida="Custo total"),
                       p["modelo"]["metricas"][
                           "painel_diretoria"].update(
                               papeis=["vendedor"])),
            # responsável não vê a medida, mesmo sem ver o painel
            lambda p: objetivo(p).update(
                medida="Custo total",
                responsavel_papel="vendedor"),
            lambda p: objetivo(p).update(
                medida="fato_vendas.custo"),
            lambda p: objetivo(p).update(
                filtros={"fato_vendas.custo": [100]}),
            lambda p: objetivo(p).update(
                filtros={"dim_regiao.cidade": ["Santos"]}),
            lambda p: objetivo(p).update(
                responsavel="dona@empresa.com"),
            lambda p: objetivo(p).update(
                responsavel_papel="fantasma"),
            lambda p: p["modelo"]["metricas"][
                "painel_diretoria"].update(papeis=["fantasma"]),
            lambda p: objetivo(p).update(direcao="tanto_faz"),
            lambda p: objetivo(p).update(alvo="Custo total"),
            lambda p: objetivo(p).update(alvo=float("inf"))):
        copia = copy.deepcopy(projeto)
        mexer(copia)
        problemas = validar_projetos({"loja": copia})
        assert problemas, "deveria reprovar"
    copia = copy.deepcopy(projeto)
    objetivo(copia).update(medida="Custo total",
                           responsavel_papel="vendedor")
    assert any("Custo total" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    texto = renderizar_md(montar_metricas("loja", projeto))
    assert "não é segurança" in texto
    assert "não entrega o que o papel esconde" in texto
    assert "@empresa.com" not in texto


# --- Rodada 122: bidirecional com compaction por região ----------------

def test_rodada122_bidirecional_compaction_regiao(tmp_path,
                                                  monkeypatch):
    # Antes, sincronizar nunca consolidava os arquivos pequenos
    # do espelho e o manifesto novo herdava o campo compaction
    # antigo afirmando regra que ninguém aplicava naquela região.
    import copy
    import hashlib
    import io
    import zipfile

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {
        "regiao": "sa-east-1",
        "compaction": {"minimo_arquivos": 3,
                       "tamanho_maximo_kb": 1},
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "regioes": [
                {"regiao": "us-east-1",
                 "destino_env": "DATALAKE_NUVEM_US",
                 "compaction": {"minimo_arquivos": 3,
                                "tamanho_maximo_kb": 1,
                                "simulacao": True}}]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["compaction"] = {
        "minimo_arquivos": 3}
    assert any("dentro de cada região" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["compaction"] = {"minimo_arquivos": 1}
    assert any("compaction" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["compaction"] = {"minimo_arquivos": 3,
                                    "apagar_originais": True}
    assert any("nunca apaga" in p
               for p in validar_projetos({"loja": copia}))

    pasta = tmp_path / "gold"
    pasta.mkdir()
    for i in range(4):
        (pasta / f"pequeno{i}.txt").write_text(
            f"foto {i}", encoding="utf-8")
    (pasta / "grande.bin").write_bytes(b"x" * 4096)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa122", "bucket-us122"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa122/lake/loja")
        us = destino_nuvem("s3://bucket-us122/lake/loja")
        comp_sa = {"minimo_arquivos": 3, "tamanho_maximo_kb": 1,
                   "simulacao": False}
        comp_us = {"minimo_arquivos": 3, "tamanho_maximo_kb": 1,
                   "simulacao": True}
        publicar_na_nuvem({"gold": pasta}, primario,
                          compaction=comp_sa)
        publicar_na_nuvem({"gold": pasta}, us,
                          compaction=comp_us)
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            compaction_primario=comp_sa,
            compaction_secundario=comp_us,
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        assert resultado["compaction_preservada"]
        registro_sa = resultado["compaction"]["sa"]
        assert registro_sa["arquivos_compactados"] == 4
        assert "gold/grande.bin" not in registro_sa["arquivos"]
        # objeto consolidado confere e guarda os 4 pequenos
        corpo = s3.get_object(
            Bucket="bucket-sa122",
            Key=registro_sa["objeto"])["Body"].read()
        assert hashlib.sha256(corpo).hexdigest() == \
            registro_sa["sha256"]
        with zipfile.ZipFile(io.BytesIO(corpo)) as pacote:
            assert sorted(pacote.namelist()) == [
                f"gold/pequeno{i}.txt" for i in range(4)]
            assert pacote.read("gold/pequeno0.txt") == b"foto 0"
        # simulação na região: audita, não sobe objeto
        registro_us = resultado["compaction"]["us"]
        assert registro_us["arquivos_que_compactaria"] == 4
        chaves_us = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-us122").get("Contents", [])]
        assert not any("compactado/" in c for c in chaves_us)
        # original nunca apagado nem fora do manifesto
        chaves_sa = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa122").get("Contents", [])]
        assert any("pequeno0.txt" in c for c in chaves_sa)
        assert "gold/pequeno0.txt" in \
            ler_manifesto(primario)["arquivos"]
        # manifesto registra só a regra do próprio lado
        assert ler_manifesto(primario)["compaction"] == comp_sa
        assert ler_manifesto(us)["compaction"] == comp_us
        # manifesto declara compaction sem declaração: reprova
        with pytest.raises(ErroNuvem, match="compaction"):
            sincronizar_bidirecional(
                primario, us, resolucao="primario_vence")
        # conflito manual não compacta: objeto novo não nasce
        (pasta / "pequeno0.txt").write_text("foto SA nova",
                                            encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, primario,
                          compaction=comp_sa)
        (pasta / "pequeno0.txt").write_text("foto US nova",
                                            encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, us,
                          compaction=comp_us)
        antes_sa = {o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa122").get("Contents", [])
            if "compactado/" in o["Key"]}
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="manual",
            compaction_primario=comp_sa,
            compaction_secundario=comp_us,
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "conflito"
        assert "compaction" not in resultado
        depois_sa = {o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa122").get("Contents", [])
            if "compactado/" in o["Key"]}
        assert depois_sa == antes_sa


# --- Rodada 123: graça com vacuum do manifesto antigo ------------------

def test_rodada123_graca_vacuum_manifesto_antigo(tmp_path,
                                                 monkeypatch):
    # Antes, publicar/sincronizar conferiam assinatura e graça,
    # mas o vacuum avulso apagava versão antiga confiando no
    # ponteiro sem conferir nada: manifesto adulterado, assinado
    # sem declaração ou fora da graça apagava a história.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver, verificar)
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)
    from motor_lake.vacuum import aplicar_vacuum

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS123_PRIVADA", privada)
    monkeypatch.setenv("ASS123_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS123_PRIVADA",
           "chave_publica_env": "ASS123_PUBLICA",
           "rotacao": {"intervalo_dias": 365,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 364}}
    projeto = _projeto_base()
    projeto["retencao"] = {"vacuum": {"manter_versoes": 2,
                                      "idade_minima_dias": 0}}
    projeto["nuvem"] = {"assinatura": cfg}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto um", encoding="utf-8")
    controle = tmp_path / "controle"
    velha = "20200101T000000000000-velha123"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-123")
        destino = destino_nuvem("s3://bucket-123/lake/loja")
        publicar_na_nuvem({"gold": pasta}, destino, assinatura=cfg)
        (pasta / "a.txt").write_text("foto dois", encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, destino, assinatura=cfg)
        s3.put_object(
            Bucket="bucket-123",
            Key=f"lake/loja/versoes/{velha}/gold/velho.txt",
            Body=b"foto velha")

        def chaves():
            return [o["Key"] for o in s3.list_objects_v2(
                Bucket="bucket-123").get("Contents", [])]

        def trocar_manifesto(manifesto):
            s3.put_object(
                Bucket="bucket-123",
                Key="lake/loja/_manifesto.json",
                Body=json.dumps(manifesto).encode("utf-8"))

        manifesto = ler_manifesto(destino)
        sem_assinatura = {k: v for k, v in manifesto.items()
                          if k != "assinatura"}
        hoje = date.today()
        epoca_atual = (hoje - date(1970, 1, 1)).days // 365
        inicio_atual = date(1970, 1, 1) + timedelta(
            days=epoca_atual * 365)
        # fora da graça (duas épocas atrás): verificável, mas
        # não vira base de apagamento
        antigo = assinar(sem_assinatura, resolver(
            cfg, "teste", agora=inicio_atual - timedelta(
                days=366)))
        trocar_manifesto(antigo)
        assert verificar(ler_manifesto(destino),
                         resolver(cfg, "teste")) == "valida"
        registro = aplicar_vacuum("loja", projeto, destino,
                                  controle)
        assert "graça" in registro["vacuum"]["aviso"]
        assert registro["vacuum"]["arquivos_apagados"] == 0
        assert any(velha in c for c in chaves())
        # assinado sem declaração no projeto: não apaga
        sem_declaracao = copy.deepcopy(projeto)
        del sem_declaracao["nuvem"]["assinatura"]
        registro = aplicar_vacuum("loja", sem_declaracao, destino,
                                  controle)
        assert "assinatura" in registro["vacuum"]["aviso"]
        assert any(velha in c for c in chaves())
        # adulterado: não apaga
        adulterado = copy.deepcopy(antigo)
        adulterado["anterior"] = velha
        trocar_manifesto(adulterado)
        registro = aplicar_vacuum("loja", projeto, destino,
                                  controle)
        assert "NÃO confere" in registro["vacuum"]["aviso"]
        assert any(velha in c for c in chaves())
        # dentro da graça (época anterior): apaga avisando a data
        na_graca = assinar(sem_assinatura, resolver(
            cfg, "teste",
            agora=inicio_atual - timedelta(days=1)))
        trocar_manifesto(na_graca)
        registro = aplicar_vacuum("loja", projeto, destino,
                                  controle)
        assert velha in registro["vacuum"]["versoes_apagadas"]
        assert "graça até" in registro["vacuum"]["aviso"]
        assert not any(velha in c for c in chaves())
        # vigente e rollback intactos, manifesto verificável
        assert ler_manifesto(destino)["arquivos"]
        assert verificar(ler_manifesto(destino),
                         resolver(cfg, "teste")) == "valida"
        auditoria = (controle / "limpeza.jsonl").read_text(
            encoding="utf-8")
        assert privada not in auditoria


# --- Rodada 124: composto noturno cruzando quadrimestre/quinzena -------

def test_rodada124_composto_noturno_quadrimestre_quinzena(tmp_path):
    # Antes, não havia coluna quadrimestre/quinzena nem medida:
    # o quadrimestre era somado na mão dos meses, a quinzena
    # recortada na mão, e a madrugada de 01/05 (quadrimestre) ou
    # de 16/01 (quinzena) do turno começado na véspera caía no
    # período novo pela data civil.
    import pandas as pd

    from motor_lake.dicionario_dax import montar_catalogo
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.turnos import aplicar_no_fato, turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["analise"] = {
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00",
                                 "fim": "06:00"}}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-04-15", "2026-04-16",
                            "2026-04-30", "2026-05-01",
                            "2026-08-31", "2026-09-01"])
    calendario, _ = construir_calendario(
        datas, [], turnos=turnos_declarados(projeto))
    por_data = calendario.set_index("data")
    assert por_data.loc["2026-04-30", "quadrimestre"] == 1
    assert por_data.loc["2026-05-01", "quadrimestre"] == 2
    assert por_data.loc["2026-08-31", "quadrimestre"] == 2
    assert por_data.loc["2026-09-01", "quadrimestre"] == 3
    assert por_data.loc["2026-04-15", "quinzena"] == 1
    assert por_data.loc["2026-04-16", "quinzena"] == 2
    assert por_data.loc["2026-04-30", "quinzena"] == 2
    assert por_data.loc["2026-05-01", "quinzena"] == 1
    assert por_data.loc["2026-04-16",
                        "ano_quinzena_numero"] < \
        por_data.loc["2026-05-01", "ano_quinzena_numero"]
    fato = pd.DataFrame({
        "id": [1, 2, 3, 4], "data": datas[:4],
        "hora_registro": ["23:30", "02:30", "23:30", "02:30"],
        "valor": [100.0, 50.0, 200.0, 80.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-04-15"), pd.Timestamp("2026-04-15"),
        pd.Timestamp("2026-04-30"), pd.Timestamp("2026-04-30")]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": fato["id"], "data": datas[:4], "sk_regiao": [1] * 4,
        "valor": fato["valor"], "custo": [40.0] * 4,
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos,
                               calendario)
    por_nome = {m["nome"]: m for m in catalogo["medidas"]}
    for sufixo, coluna in (
            ("no quadrimestre (data operacional)",
             "quadrimestre"),
            ("na quinzena (data operacional)", "quinzena")):
        operacionais = [m for n, m in por_nome.items()
                        if n.endswith(sufixo)]
        assert operacionais, sorted(por_nome)
        for medida in operacionais:
            assert "TREATAS" in medida["dax"]
            assert "data_operacional" in medida["dax"]
            assert coluna in medida["dax"]
            assert "turno" in medida["responde"]
    for sufixo in ("no quadrimestre", "na quinzena"):
        civis = [m for n, m in por_nome.items()
                 if n.endswith(sufixo)]
        assert civis and all(
            "data operacional" in m["armadilha"] for m in civis)
    guia = gerar_guia("loja", projeto, dims, fatos, calendario,
                      {}, tmp_path,
                      tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada de quadrimestre/quinzena civil" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(
        encoding="utf-8")
    assert "no quadrimestre (data operacional)" in dax
    assert "na quinzena (data operacional)" in dax


# --- Rodada 125: bateria de confirmação 11 ------------------------------

def test_rodada125_bateria_superficies_121_124_com_lgpd(
        tmp_path, monkeypatch):
    # Sonda combinada das superfícies 121-124 com LGPD no mesmo
    # projeto: scorecard sobre medida restrita reprovando,
    # bidirecional com compaction por região e assinatura
    # Ed25519, vacuum fora da graça sem apagar e
    # quadrimestre/quinzena operacional — sem dado pessoal nem
    # chave privada em guia/manifesto.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver)
    from motor_lake.dicionario_dax import montar_catalogo
    from motor_lake.metricas import montar_metricas, renderizar_md
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.turnos import aplicar_no_fato, turnos_declarados
    from motor_lake.vacuum import aplicar_vacuum
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {
        "vendedor": {"medidas_ocultas": ["Custo total"]},
        "diretoria": {}}}
    projeto["modelo"]["metricas"] = {"painel": {
        "papeis": ["diretoria"],
        "objetivos": {"valor": {
            "medida": "Valor total", "alvo": 1000000,
            "direcao": "maior_melhor",
            "responsavel_papel": "diretoria"}}}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["modelo"]["metricas"]["painel"]["objetivos"][
        "valor"].update(medida="Custo total",
                        responsavel_papel="vendedor")
    assert any("Custo total" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    texto_me = renderizar_md(montar_metricas("loja", projeto))
    assert "Maria Exemplo" not in texto_me

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS125_PRIVADA", privada)
    monkeypatch.setenv("ASS125_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS125_PRIVADA",
           "chave_publica_env": "ASS125_PUBLICA",
           "rotacao": {"intervalo_dias": 365,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 364}}
    projeto["retencao"] = {"vacuum": {"manter_versoes": 2,
                                      "idade_minima_dias": 0}}
    projeto["nuvem"] = {"assinatura": cfg}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    for i in range(4):
        (pasta / f"pequeno{i}.txt").write_text(
            f"foto {i}", encoding="utf-8")
    velha = "20200101T000000000000-velha125"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa125", "bucket-us125"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa125/lake/loja")
        us = destino_nuvem("s3://bucket-us125/lake/loja")
        comp_sa = {"minimo_arquivos": 3, "tamanho_maximo_kb": 1,
                   "simulacao": False}
        comp_us = {"minimo_arquivos": 3, "tamanho_maximo_kb": 1,
                   "simulacao": True}
        publicar_na_nuvem({"gold": pasta}, primario,
                          assinatura=cfg, compaction=comp_sa)
        publicar_na_nuvem({"gold": pasta}, us, assinatura=cfg,
                          compaction=comp_us)
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            assinatura=cfg,
            compaction_primario=comp_sa,
            compaction_secundario=comp_us,
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        assert resultado["compaction"]["sa"][
            "arquivos_compactados"] == 4
        assert resultado["compaction"]["us"][
            "arquivos_que_compactaria"] == 4
        for destino in (primario, us):
            despejo = json.dumps(ler_manifesto(destino))
            assert privada not in despejo
            assert "Maria Exemplo" not in despejo
        # vacuum fora da graça não apaga a versão velha
        s3.put_object(
            Bucket="bucket-sa125",
            Key=f"lake/loja/versoes/{velha}/gold/velho.txt",
            Body=b"foto velha")
        manifesto = ler_manifesto(primario)
        hoje = date.today()
        epoca_atual = (hoje - date(1970, 1, 1)).days // 365
        inicio_atual = date(1970, 1, 1) + timedelta(
            days=epoca_atual * 365)
        antigo = assinar(
            {k: v for k, v in manifesto.items()
             if k != "assinatura"},
            resolver(cfg, "teste",
                     agora=inicio_atual - timedelta(days=366)))
        s3.put_object(Bucket="bucket-sa125",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(antigo).encode("utf-8"))
        registro = aplicar_vacuum("loja", projeto, primario,
                                  tmp_path / "controle")
        assert "graça" in registro["vacuum"]["aviso"]
        chaves_sa = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa125").get("Contents", [])]
        assert any(velha in c for c in chaves_sa)
        assert any("compactado/" in c for c in chaves_sa)

    # quadrimestre/quinzena operacional na virada
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["analise"] = {
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00",
                                 "fim": "06:00"}}}}
    datas = pd.to_datetime(["2026-04-30", "2026-05-01"])
    calendario, _ = construir_calendario(
        datas, [], turnos=turnos_declarados(projeto))
    fato = pd.DataFrame({
        "id": [1, 2], "data": datas,
        "hora_registro": ["23:30", "02:30"],
        "valor": [100.0, 50.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": datas, "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos,
                               calendario)
    nomes = [m["nome"] for m in catalogo["medidas"]]
    assert any("no quadrimestre (data operacional)" in n
               for n in nomes)
    assert any("na quinzena (data operacional)" in n
               for n in nomes)
