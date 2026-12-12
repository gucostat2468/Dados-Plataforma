"""Caça a defeitos, rodadas 116-120: regressões de cada frente."""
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


# --- Rodada 116: segurança por medida em alerta/assinatura -------------

def test_rodada116_medida_restrita_alerta_assinatura():
    # Antes, modelo.alertas/assinaturas eram ignorados em
    # silêncio: alerta sobre o Custo total oculto entregava o
    # valor restrito por e-mail/Teams ao papel vendedor, e a
    # foto da assinatura gravava o recorte sobre fato_vendas.custo
    # — as superfícies que saem do Power BI sem RLS/OLS junto.
    import copy

    from motor_lake.alertas import montar_alertas, renderizar_md
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {
        "vendedor": {"medidas_ocultas": ["Custo total"],
                     "colunas_ocultas": ["dim_regiao.cidade"]},
        "diretoria": {}}}
    projeto["modelo"]["alertas"] = {"valor_alto": {
        "medida": "Valor total", "condicao": "acima_de",
        "limite": 100000, "papeis": ["diretoria"]}}
    projeto["modelo"]["assinaturas"] = {"resumo_semanal": {
        "pagina": "Visão geral", "frequencia": "semanal",
        "papeis": ["diretoria"], "medidas": ["Valor total"],
        "filtros": {"dim_regiao.regiao": ["Sul"]}}}
    assert validar_projetos({"loja": projeto}) == []
    # medida restrita para papel que a vê continua permitida
    copia = copy.deepcopy(projeto)
    copia["modelo"]["alertas"]["valor_alto"]["medida"] = \
        "Custo total"
    assert validar_projetos({"loja": copia}) == []

    for mexer in (
            lambda p: p["modelo"]["alertas"]["valor_alto"].update(
                medida="Custo total", papeis=["vendedor"]),
            lambda p: p["modelo"]["alertas"]["valor_alto"].update(
                medida="fato_vendas.custo"),
            lambda p: p["modelo"]["assinaturas"][
                "resumo_semanal"].update(
                    medidas=["Custo total"], papeis=["vendedor"]),
            lambda p: p["modelo"]["assinaturas"][
                "resumo_semanal"].update(
                    filtros={"fato_vendas.custo": [100]}),
            lambda p: p["modelo"]["assinaturas"][
                "resumo_semanal"].update(
                    filtros={"dim_regiao.cidade": ["Santos"]}),
            lambda p: p["modelo"]["alertas"]["valor_alto"].update(
                destinatarios=["vendedor@empresa.com"]),
            lambda p: p["modelo"]["alertas"]["valor_alto"].update(
                papeis=["fantasma"]),
            lambda p: p["modelo"]["alertas"]["valor_alto"].update(
                condicao="perto_de"),
            lambda p: p["modelo"]["assinaturas"][
                "resumo_semanal"].update(frequencia="horaria")):
        copia = copy.deepcopy(projeto)
        mexer(copia)
        problemas = validar_projetos({"loja": copia})
        assert problemas, "deveria reprovar"
    copia = copy.deepcopy(projeto)
    copia["modelo"]["alertas"]["valor_alto"].update(
        medida="Custo total", papeis=["vendedor"])
    assert any("Custo total" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    texto = renderizar_md(montar_alertas("loja", projeto))
    assert "sai do Power BI" in texto
    assert "não entrega o que o papel esconde" in texto
    assert "@empresa.com" not in texto


# --- Rodada 117: bidirecional com vacuum por região --------------------

def test_rodada117_bidirecional_vacuum_regiao(tmp_path, monkeypatch):
    # Antes, sincronizar nunca limpava versão antiga do outro
    # lado (foto velha com dado pessoal para sempre na região) e
    # o manifesto novo herdava o campo vacuum antigo afirmando
    # regra que ninguém aplicava ali. Vacuum pelo nome da versão
    # também apagaria chave referenciada pelo manifesto
    # convergido, que pode morar em versoes/<antiga>/.
    import copy

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.validacao_config import validar_projetos
    from motor_lake.vacuum import aplicar_regra, resolver

    projeto = _projeto_base()
    projeto["nuvem"] = {
        "regiao": "sa-east-1",
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "regioes": [
                {"regiao": "us-east-1",
                 "destino_env": "DATALAKE_NUVEM_US",
                 "vacuum": {"manter_versoes": 2,
                            "idade_minima_dias": 0,
                            "simulacao": True}}]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["vacuum"] = {
        "manter_versoes": 2}
    assert any("dentro de cada região" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["regioes"][0][
        "vacuum"] = {"manter_versoes": 1}
    assert any("vacuum" in p
               for p in validar_projetos({"loja": copia}))

    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "comum.txt").write_text("foto", encoding="utf-8")
    velha = "20200101T000000000000-velha117"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa117", "bucket-us117"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa117/lake/loja")
        us = destino_nuvem("s3://bucket-us117/lake/loja")
        publicar_na_nuvem({"gold": pasta}, primario)
        publicar_na_nuvem({"gold": pasta}, us)
        for bucket in ("bucket-sa117", "bucket-us117"):
            s3.put_object(
                Bucket=bucket,
                Key=f"lake/loja/versoes/{velha}/gold/velho.txt",
                Body=b"foto velha")
        vac_sa = {"manter_versoes": 2, "idade_minima_dias": 0,
                  "simulacao": False}
        vac_us = {"manter_versoes": 2, "idade_minima_dias": 0,
                  "simulacao": True}
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            vacuum_primario=vac_sa, vacuum_secundario=vac_us,
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        assert resultado["vacuum_preservado"]
        assert velha in resultado["vacuum"]["sa"][
            "versoes_apagadas"]
        assert velha in resultado["vacuum"]["us"].get(
            "versoes_apagadas", []) or resultado["vacuum"][
                "us"]["arquivos_que_apagaria"] >= 1
        chaves_sa = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa117").get("Contents", [])]
        chaves_us = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-us117").get("Contents", [])]
        assert not any(velha in c for c in chaves_sa)
        # simulação na região: audita, não apaga
        assert any(velha in c for c in chaves_us)
        # manifesto registra só a regra do próprio lado
        assert ler_manifesto(primario)["vacuum"] == vac_sa
        assert ler_manifesto(us)["vacuum"] == vac_us
        # manifesto declara vacuum sem declaração do lado: reprova
        with pytest.raises(ErroNuvem, match="vacuum"):
            sincronizar_bidirecional(
                primario, us, resolucao="primario_vence")
        # de novo com as regras: convergido, nada quebra
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="manual",
            vacuum_primario=vac_sa, vacuum_secundario=vac_us,
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        assert ler_manifesto(primario)["arquivos"]
        # conflito manual não limpa: versão velha fica nos dois
        (pasta / "comum.txt").write_text("foto SA nova",
                                         encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, primario,
                          vacuum=vac_sa)
        (pasta / "comum.txt").write_text("foto US nova",
                                         encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, us, vacuum=vac_us)
        for bucket in ("bucket-sa117", "bucket-us117"):
            s3.put_object(
                Bucket=bucket,
                Key=f"lake/loja/versoes/{velha}/gold/velho.txt",
                Body=b"foto velha de novo")
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="manual",
            vacuum_primario=vac_sa, vacuum_secundario=vac_us,
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "conflito"
        assert "vacuum" not in resultado
        for bucket in ("bucket-sa117", "bucket-us117"):
            chaves = [o["Key"] for o in s3.list_objects_v2(
                Bucket=bucket).get("Contents", [])]
            assert any(velha in c for c in chaves)
        # chave referenciada pelo manifesto convergido nunca sai,
        # mesmo morando em versão antiga além do manter
        manifesto = ler_manifesto(us)
        entrada = next(iter(manifesto["arquivos"].values()))
        manifesto_ref = {
            "versao": manifesto["versao"],
            "anterior": manifesto.get("anterior"),
            "arquivos": {"gold/comum.txt": {
                "chave": f"lake/loja/versoes/{velha}/gold/"
                         "velho.txt"}},
            "sincronizacao": {"conflitos_resolvidos": [
                {"chave": entrada["chave"]}]}}
        from motor_lake.nuvem import _cliente
        registro = aplicar_regra(
            us, _cliente(us), manifesto_ref,
            resolver({"manter_versoes": 2,
                      "idade_minima_dias": 0}))
        assert velha in registro["versoes_mantidas_referenciadas"]
        chaves_us = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-us117").get("Contents", [])]
        assert any(velha in c for c in chaves_us)


# --- Rodada 118: graça com time-travel de manifesto arquivado ----------

def test_rodada118_graca_time_travel_manifesto_arquivado(
        tmp_path, monkeypatch):
    # Antes, restaurar escrevia o manifesto novo sem
    # criptografia/retenção legal e sem os registros de
    # sincronização/vacuum: manifesto antigo arquivado sob legal
    # hold, restaurado e re-assinado dentro da graça, saía
    # apagável e sem a referência do perdedor preservado.
    import copy
    import json
    from datetime import date

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver, verificar)
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)
    from motor_lake.time_travel import (ErroTimeTravel,
                                       restaurar_versao)

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS118_PRIVADA", privada)
    monkeypatch.setenv("ASS118_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS118_PRIVADA",
           "chave_publica_env": "ASS118_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 30}}
    arq = {"classe": "arquivo",
           "restauracao": {"dias": 7, "velocidade": "padrao"}}
    projeto = _projeto_base()
    projeto["retencao"] = {"versoes_nuvem": 5, "time_travel": {
        "permitido": True, "exigir_motivo": True}}
    projeto["nuvem"] = {
        "assinatura": cfg, "arquivamento": arq,
        "criptografia": {"modo": "provedor"},
        "retencao_legal": {"modo": "legal_hold"}}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto um", encoding="utf-8")
    controle = tmp_path / "controle"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(
            Bucket="bucket-118",
            ObjectLockEnabledForBucket=True)
        destino = destino_nuvem("s3://bucket-118/lake/loja")
        opcoes = dict(arquivamento=arq, assinatura=cfg,
                      criptografia={"modo": "provedor"},
                      retencao_legal={"modo": "legal_hold"})
        v1 = publicar_na_nuvem({"gold": pasta}, destino,
                               **opcoes)["versao"]
        (pasta / "a.txt").write_text("foto dois", encoding="utf-8")
        v2 = publicar_na_nuvem({"gold": pasta}, destino,
                               **opcoes)["versao"]
        # manifesto vigente ganha registros de sincronização/
        # vacuum (assinados) e o lifecycle arquiva o ponteiro
        manifesto = ler_manifesto(destino)
        manifesto["sincronizacao"] = {"conflitos_resolvidos": [
            {"arquivo": "gold/a.txt",
             "chave": f"lake/loja/conflitos/x/gold/a.txt"
                      ".perdedor-12345678"}]}
        manifesto["vacuum"] = {"manter_versoes": 2,
                               "idade_minima_dias": 0,
                               "simulacao": False}
        assinado = assinar(
            {k: v for k, v in manifesto.items()
             if k != "assinatura"}, resolver(cfg, "teste"))
        s3.put_object(Bucket="bucket-118",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(assinado).encode("utf-8"),
                      StorageClass="GLACIER")
        # arquivado: pede restauração e para, sem trocar nada
        with pytest.raises(ErroTimeTravel, match="arquivado"):
            restaurar_versao("loja", projeto, destino, v1,
                             "carga errada", controle)
        # sem declarar a retenção: downgrade reprova nomeando
        sem_trava = copy.deepcopy(projeto)
        del sem_trava["nuvem"]["retencao_legal"]
        with pytest.raises(ErroTimeTravel,
                           match="retenção legal"):
            restaurar_versao("loja", sem_trava, destino, v1,
                             "carga errada", controle)
        assert ler_manifesto(destino)["versao"] == v2
        # restauração pronta (moto) + objetos alvo restaurados:
        # dentro da graça, restaura preservando tudo
        for _ in range(3):
            try:
                resultado = restaurar_versao(
                    "loja", projeto, destino, v1,
                    "carga errada", controle)
                break
            except ErroTimeTravel as erro:
                assert "restaura" in str(erro)
        assert resultado["versao_restaurada"] == v1
        novo = ler_manifesto(destino)
        assert novo["versao"] == v1 and novo["anterior"] == v2
        assert novo["sincronizacao"]["conflitos_resolvidos"]
        assert novo["vacuum"]["manter_versoes"] == 2
        assert novo["criptografia"]["modo"] == "provedor"
        assert novo["retencao_legal"]["modo"] == "legal_hold"
        assert verificar(novo, resolver(cfg, "teste")) == "valida"
        cabeca = s3.head_object(
            Bucket="bucket-118", Key="lake/loja/_manifesto.json")
        assert cabeca.get("StorageClass") in (None, "STANDARD")
        assert cabeca.get("ServerSideEncryption") == "AES256"
        assert cabeca.get("ObjectLockLegalHoldStatus") == "ON"
        # fora da graça: manifesto arquivado restaurado continua
        # verificável, mas não vira base de restauração nova
        antigo = assinar(
            {k: v for k, v in novo.items() if k != "assinatura"},
            resolver(cfg, "teste", agora=date(2026, 1, 1)))
        s3.put_object(Bucket="bucket-118",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(antigo).encode("utf-8"),
                      StorageClass="GLACIER")
        with pytest.raises(ErroTimeTravel, match="arquivado"):
            restaurar_versao("loja", projeto, destino, v2,
                             "voltar de novo", controle)
        with pytest.raises(ErroTimeTravel, match="graça"):
            restaurar_versao("loja", projeto, destino, v2,
                             "voltar de novo", controle)
        assert ler_manifesto(destino)["versao"] == v1
        assert verificar(ler_manifesto(destino),
                         resolver(cfg, "teste")) == "valida"


# --- Rodada 119: composto noturno cruzando semestre/bimestre letivo ----

def test_rodada119_composto_noturno_semestre_bimestre_letivo(
        tmp_path):
    # Antes, não havia coluna semestre/bimestre nem medida de
    # semestre ou de acumulado no período do ciclo: o semestre
    # era somado na mão dos trimestres, o bimestre letivo só
    # tinha o mesmo período do ciclo anterior inteiro, e a
    # madrugada de 01/07 (semestre) ou 01/06 (bimestre) do turno
    # começado na véspera caía no período novo pela data civil.
    import pandas as pd

    from motor_lake.calendario_operacional import declarado as op_decl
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
        "calendario_operacional": {
            "tipo": "ano_letivo", "inicio": "02-01",
            "periodos": [
                {"nome": "1o_bimestre", "inicio": "02-01"},
                {"nome": "2o_bimestre", "inicio": "04-01"},
                {"nome": "3o_bimestre", "inicio": "06-01"},
                {"nome": "4o_bimestre", "inicio": "08-01"},
                {"nome": "5o_bimestre", "inicio": "10-01"},
                {"nome": "6o_bimestre", "inicio": "12-01"}]},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00",
                                 "fim": "06:00"}}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-05-31", "2026-06-01",
                            "2026-06-30", "2026-07-01"])
    calendario, _ = construir_calendario(
        datas, [], operacional=op_decl(projeto),
        turnos=turnos_declarados(projeto))
    por_data = calendario.set_index("data")
    assert por_data.loc["2026-06-30", "semestre"] == 1
    assert por_data.loc["2026-07-01", "semestre"] == 2
    assert por_data.loc["2026-05-31", "bimestre"] == 3
    assert por_data.loc["2026-06-01", "bimestre"] == 3
    assert por_data.loc["2026-05-31",
                        "periodo_operacional"] == "2o_bimestre"
    assert por_data.loc["2026-06-01",
                        "periodo_operacional"] == "3o_bimestre"
    fato = pd.DataFrame({
        "id": [1, 2, 3, 4], "data": datas,
        "hora_registro": ["23:30", "02:30", "23:30", "02:30"],
        "valor": [100.0, 50.0, 200.0, 80.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-05-31"), pd.Timestamp("2026-05-31"),
        pd.Timestamp("2026-06-30"), pd.Timestamp("2026-06-30")]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": fato["id"], "data": datas, "sk_regiao": [1] * 4,
        "valor": fato["valor"], "custo": [40.0] * 4,
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos,
                               calendario)
    por_nome = {m["nome"]: m for m in catalogo["medidas"]}
    semestre_op = [m for n, m in por_nome.items()
                   if n.endswith("no semestre (data operacional)")]
    assert semestre_op, sorted(por_nome)
    for medida in semestre_op:
        assert "TREATAS" in medida["dax"]
        assert "data_operacional" in medida["dax"]
        assert "semestre" in medida["dax"]
        assert "turno" in medida["responde"]
    semestre_civil = [m for n, m in por_nome.items()
                      if n.endswith("no semestre")]
    assert semestre_civil and all(
        "data operacional" in m["armadilha"]
        for m in semestre_civil)
    bimestre_op = [m for n, m in por_nome.items()
                   if "acumulado no período de ano letivo "
                   "(data operacional)" in n]
    assert bimestre_op, sorted(por_nome)
    for medida in bimestre_op:
        assert "TREATAS" in medida["dax"]
        assert "numero_periodo_operacional" in medida["dax"]
        assert "bimestre" in medida["responde"]
    bimestre_civil = [m for n, m in por_nome.items()
                      if n.endswith(
                          "acumulado no período de ano letivo")]
    assert bimestre_civil and all(
        "data operacional" in m["armadilha"]
        for m in bimestre_civil)
    guia = gerar_guia("loja", projeto, dims, fatos, calendario,
                      {}, tmp_path,
                      tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada de semestre civil" in texto
    assert "bimestre letivo" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(
        encoding="utf-8")
    assert "no semestre (data operacional)" in dax
    assert "acumulado no período de ano letivo" in dax


# --- Rodada 120: bateria final completa --------------------------------

def test_rodada120_bateria_superficies_116_119_com_lgpd(
        tmp_path, monkeypatch):
    # Sonda combinada das superfícies 116-119 com LGPD no mesmo
    # projeto: alerta sobre medida restrita reprovando,
    # bidirecional com vacuum por região e assinatura Ed25519
    # com graça, manifesto arquivado restaurado preservando
    # trava e semestre/bimestre operacional — sem dado pessoal
    # nem chave privada em guia/manifesto.
    import copy
    import json

    import boto3
    import pandas as pd
    import pytest
    from moto import mock_aws

    from motor_lake.alertas import montar_alertas, renderizar_md
    from motor_lake.assinatura import gerar_par_chaves
    from motor_lake.dicionario_dax import montar_catalogo
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.turnos import aplicar_no_fato, turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {
        "vendedor": {"medidas_ocultas": ["Custo total"]},
        "diretoria": {}}}
    projeto["modelo"]["alertas"] = {"valor_alto": {
        "medida": "Valor total", "condicao": "acima_de",
        "limite": 100000, "papeis": ["diretoria"]}}
    projeto["modelo"]["assinaturas"] = {"resumo": {
        "pagina": "Visão geral", "frequencia": "semanal",
        "papeis": ["diretoria"], "medidas": ["Valor total"]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["modelo"]["alertas"]["valor_alto"].update(
        medida="Custo total", papeis=["vendedor"])
    assert any("Custo total" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    texto_al = renderizar_md(montar_alertas("loja", projeto))
    assert "Maria Exemplo" not in texto_al

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS120_PRIVADA", privada)
    monkeypatch.setenv("ASS120_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS120_PRIVADA",
           "chave_publica_env": "ASS120_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 30}}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto", encoding="utf-8")
    velha = "20200101T000000000000-velha120"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa120", "bucket-us120"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        primario = destino_nuvem("s3://bucket-sa120/lake/loja")
        us = destino_nuvem("s3://bucket-us120/lake/loja")
        opcoes = dict(assinatura=cfg,
                      retencao_legal={"modo": "legal_hold"})
        publicar_na_nuvem({"gold": pasta}, primario, **opcoes)
        publicar_na_nuvem({"gold": pasta}, us, **opcoes)
        for bucket in ("bucket-sa120", "bucket-us120"):
            s3.put_object(
                Bucket=bucket,
                Key=f"lake/loja/versoes/{velha}/gold/velho.txt",
                Body=b"foto velha")
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            assinatura=cfg,
            retencao_legal={"modo": "legal_hold"},
            vacuum_primario={"manter_versoes": 2,
                             "idade_minima_dias": 0},
            vacuum_secundario={"manter_versoes": 2,
                               "idade_minima_dias": 0,
                               "simulacao": True},
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        assert resultado["vacuum_preservado"]
        for destino in (primario, us):
            manifesto = ler_manifesto(destino)
            despejo = json.dumps(manifesto)
            assert privada not in despejo
            assert "Maria Exemplo" not in despejo
            assert manifesto["vacuum"]["manter_versoes"] == 2
        chaves_sa = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa120").get("Contents", [])]
        assert not any(velha in c for c in chaves_sa)

    # semestre/bimestre operacional na virada
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    from motor_lake.calendario_operacional import declarado as op_decl
    projeto["analise"] = {
        "calendario_operacional": {
            "tipo": "ano_letivo", "inicio": "02-01",
            "periodos": [
                {"nome": "1o_bimestre", "inicio": "02-01"},
                {"nome": "2o_bimestre", "inicio": "04-01"},
                {"nome": "3o_bimestre", "inicio": "06-01"},
                {"nome": "4o_bimestre", "inicio": "08-01"}]},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00",
                                 "fim": "06:00"}}}}
    datas = pd.to_datetime(["2026-06-30", "2026-07-01"])
    calendario, _ = construir_calendario(
        datas, [], operacional=op_decl(projeto),
        turnos=turnos_declarados(projeto))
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
    assert any("no semestre (data operacional)" in n
               for n in nomes)
    assert any("acumulado no período de ano letivo "
               "(data operacional)" in n for n in nomes)
