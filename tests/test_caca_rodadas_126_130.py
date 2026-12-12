"""Caça a defeitos, rodadas 126-130: regressões de cada frente."""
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


# --- Rodada 126: segurança por medida em app/audiência -----------------

def test_rodada126_medida_restrita_app_audiencia():
    # Antes, modelo.apps era ignorado em silêncio: audiência
    # sobre o Custo total oculto mostrava o valor restrito
    # para o papel vendedor — audiência esconde página, não
    # é segurança.
    import copy

    from motor_lake.apps import montar_apps, renderizar_md
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {
        "vendedor": {"medidas_ocultas": ["Custo total"],
                     "colunas_ocultas": ["dim_regiao.cidade"]},
        "diretoria": {}}}
    projeto["modelo"]["apps"] = {"app_vendas": {
        "descricao": "App da equipe",
        "audiencias": {
            "equipe": {"papeis": ["vendedor"],
                       "paginas": ["Resumo"],
                       "medidas": ["Valor total"],
                       "filtros": {"dim_regiao.regiao": ["Sul"]}},
            "diretoria": {"papeis": ["diretoria"],
                          "medidas": ["Valor total",
                                      "Custo total"]}}}}
    assert validar_projetos({"loja": projeto}) == []

    def equipe(p):
        return p["modelo"]["apps"]["app_vendas"][
            "audiencias"]["equipe"]

    for mexer in (
            # audiência que abre não vê a medida
            lambda p: equipe(p).update(
                medidas=["Custo total"]),
            lambda p: equipe(p).update(
                medidas=["fato_vendas.custo"]),
            lambda p: equipe(p).update(
                filtros={"fato_vendas.custo": [100]}),
            lambda p: equipe(p).update(
                filtros={"dim_regiao.cidade": ["Santos"]}),
            lambda p: equipe(p).update(
                papeis=["dona@empresa.com"]),
            lambda p: equipe(p).update(papeis=["fantasma"]),
            lambda p: equipe(p).update(papeis=[]),
            lambda p: equipe(p).update(medidas=[]),
            lambda p: equipe(p).update(
                medidas=["Valor total", "Valor total"]),
            lambda p: equipe(p).update(
                paginas=["Resumo", "resumo"]),
            lambda p: p["modelo"]["apps"]["app_vendas"].update(
                audiencias={}),
            lambda p: equipe(p).update(
                responsavel="dona@empresa.com")):
        copia = copy.deepcopy(projeto)
        mexer(copia)
        problemas = validar_projetos({"loja": copia})
        assert problemas, "deveria reprovar"
    copia = copy.deepcopy(projeto)
    equipe(copia).update(medidas=["Custo total"])
    assert any("Custo total" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    texto = renderizar_md(montar_apps("loja", projeto))
    assert "não é segurança" in texto
    assert "não entrega o que o papel esconde" in texto
    assert "@empresa.com" not in texto


# --- Rodada 127: bidirecional com assinatura por região ----------------

def test_rodada127_bidirecional_assinatura_regiao(tmp_path,
                                                  monkeypatch):
    # Antes, uma assinatura só valia para os dois lados: região
    # com par de chaves próprio não verificava com a chave do
    # primário (e declarar regioes[].assinatura era campo
    # desconhecido); se conferisse, o manifesto dela seria
    # re-assinado com a chave privada do primário.
    import copy
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import (gerar_par_chaves, resolver,
                                       verificar)
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.validacao_config import validar_projetos

    cfgs = {}
    privadas = {}
    for lado in ("SA127", "US127"):
        privada, publica = gerar_par_chaves()
        privadas[lado] = privada
        monkeypatch.setenv(f"ASS_{lado}_PRIVADA", privada)
        monkeypatch.setenv(f"ASS_{lado}_PUBLICA", publica)
        cfgs[lado] = {"algoritmo": "ed25519",
                      "chave_privada_env": f"ASS_{lado}_PRIVADA",
                      "chave_publica_env": f"ASS_{lado}_PUBLICA"}
    projeto = _projeto_base()
    projeto["nuvem"] = {
        "regiao": "sa-east-1", "assinatura": cfgs["SA127"],
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "regioes": [
                {"regiao": "us-east-1",
                 "destino_env": "DATALAKE_NUVEM_US",
                 "assinatura": cfgs["US127"]}]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["assinatura"] = \
        cfgs["US127"]
    assert any("dentro de cada região" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["regioes"][0][
        "assinatura"] = {"algoritmo": "ed25519",
                         "chave_privada_env": "mesma",
                         "chave_publica_env": "mesma"}
    assert any("assinatura" in p
               for p in validar_projetos({"loja": copia}))

    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto sa", encoding="utf-8")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa127", "bucket-us127"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa127/lake/loja")
        us = destino_nuvem("s3://bucket-us127/lake/loja")
        publicar_na_nuvem({"gold": pasta}, primario,
                          assinatura=cfgs["SA127"])
        (pasta / "b.txt").write_text("foto us", encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, us,
                          assinatura=cfgs["US127"])
        # chave do primário nos dois lados: não confere o outro
        with pytest.raises(ErroNuvem, match="NÃO confere"):
            sincronizar_bidirecional(
                primario, us, resolucao="primario_vence",
                assinatura=cfgs["SA127"])
        # assinado sem declaração do lado: reprova antes de copiar
        with pytest.raises(ErroNuvem, match="assinatura"):
            sincronizar_bidirecional(
                primario, us, resolucao="primario_vence",
                assinatura_primario=cfgs["SA127"])
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            assinatura_primario=cfgs["SA127"],
            assinatura_secundario=cfgs["US127"],
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        assert resultado["assinatura_preservada"]
        # cada manifesto verifica com a chave da própria região
        # e NÃO com a da outra; privada nunca no manifesto
        for destino, lado, outro in (
                (primario, "SA127", "US127"),
                (us, "US127", "SA127")):
            manifesto = ler_manifesto(destino)
            assert verificar(manifesto, resolver(
                cfgs[lado], "teste")) == "valida"
            assert verificar(manifesto, resolver(
                cfgs[outro], "teste")) != "valida"
            despejo = json.dumps(manifesto)
            assert privadas["SA127"] not in despejo
            assert privadas["US127"] not in despejo
            assert "gold/b.txt" in manifesto["arquivos"]
        # conflito manual: converge o resto, manifestos seguem
        # verificáveis com a chave de cada região
        (pasta / "a.txt").write_text("foto sa nova",
                                     encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, primario,
                          assinatura=cfgs["SA127"])
        (pasta / "a.txt").write_text("foto us nova",
                                     encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, us,
                          assinatura=cfgs["US127"])
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="manual",
            assinatura_primario=cfgs["SA127"],
            assinatura_secundario=cfgs["US127"],
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "conflito"
        assert verificar(ler_manifesto(primario), resolver(
            cfgs["SA127"], "teste")) == "valida"
        assert verificar(ler_manifesto(us), resolver(
            cfgs["US127"], "teste")) == "valida"


# --- Rodada 128: graça com compaction do manifesto antigo -------------

def test_rodada128_graca_compaction_manifesto_antigo(tmp_path,
                                                     monkeypatch):
    # Antes, a compaction do espelho só consolidava ao
    # publicar/sincronizar: espelho antigo cheio de arquivo
    # pequeno nunca consolidava sem republicar a foto inteira
    # (e republicar fora da graça é recusado). A consolidação
    # avulsa confere assinatura e graça antes de consolidar.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver, verificar)
    from motor_lake.compaction import aplicar_compaction
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS128_PRIVADA", privada)
    monkeypatch.setenv("ASS128_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS128_PRIVADA",
           "chave_publica_env": "ASS128_PUBLICA",
           "rotacao": {"intervalo_dias": 365,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 364}}
    projeto = _projeto_base()
    projeto["nuvem"] = {
        "assinatura": cfg,
        "compaction": {"minimo_arquivos": 3,
                       "tamanho_maximo_kb": 1}}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    for i in range(4):
        (pasta / f"pequeno{i}.txt").write_text(
            f"foto {i}", encoding="utf-8")
    controle = tmp_path / "controle"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-128")
        destino = destino_nuvem("s3://bucket-128/lake/loja")
        # publica SEM compaction: espelho antigo só com pequenos
        publicar_na_nuvem({"gold": pasta}, destino,
                          assinatura=cfg)

        def chaves():
            return [o["Key"] for o in s3.list_objects_v2(
                Bucket="bucket-128").get("Contents", [])]

        def trocar_manifesto(manifesto):
            s3.put_object(
                Bucket="bucket-128",
                Key="lake/loja/_manifesto.json",
                Body=json.dumps(manifesto).encode("utf-8"))

        manifesto = ler_manifesto(destino)
        sem_assinatura = {k: v for k, v in manifesto.items()
                          if k != "assinatura"}
        hoje = date.today()
        epoca_atual = (hoje - date(1970, 1, 1)).days // 365
        inicio_atual = date(1970, 1, 1) + timedelta(
            days=epoca_atual * 365)
        # fora da graça: verificável, mas não consolida
        antigo = assinar(sem_assinatura, resolver(
            cfg, "teste", agora=inicio_atual - timedelta(
                days=366)))
        trocar_manifesto(antigo)
        assert verificar(ler_manifesto(destino),
                         resolver(cfg, "teste")) == "valida"
        registro = aplicar_compaction("loja", projeto, destino,
                                      controle)
        assert "graça" in registro["compaction"]["aviso"]
        assert registro["compaction"]["arquivos_compactados"] == 0
        assert not any("compactado/" in c for c in chaves())
        # assinado sem declaração no projeto: não consolida
        sem_declaracao = copy.deepcopy(projeto)
        del sem_declaracao["nuvem"]["assinatura"]
        registro = aplicar_compaction("loja", sem_declaracao,
                                      destino, controle)
        assert "assinatura" in registro["compaction"]["aviso"]
        assert not any("compactado/" in c for c in chaves())
        # adulterado: não consolida
        adulterado = copy.deepcopy(antigo)
        adulterado["anterior"] = "versao-inventada"
        trocar_manifesto(adulterado)
        registro = aplicar_compaction("loja", projeto, destino,
                                      controle)
        assert "NÃO confere" in registro["compaction"]["aviso"]
        assert not any("compactado/" in c for c in chaves())
        # dentro da graça: consolida avisando a data limite,
        # original intacto e manifesto não trocado
        na_graca = assinar(sem_assinatura, resolver(
            cfg, "teste",
            agora=inicio_atual - timedelta(days=1)))
        trocar_manifesto(na_graca)
        registro = aplicar_compaction("loja", projeto, destino,
                                      controle)
        assert registro["compaction"]["arquivos_compactados"] == 4
        assert "graça até" in registro["compaction"]["aviso"]
        assert any("compactado/" in c for c in chaves())
        assert any("pequeno0.txt" in c for c in chaves())
        assert ler_manifesto(destino) == na_graca
        assert verificar(ler_manifesto(destino),
                         resolver(cfg, "teste")) == "valida"
        auditoria = (controle / "limpeza.jsonl").read_text(
            encoding="utf-8")
        assert privada not in auditoria


# --- Rodada 129: composto noturno cruzando década/ano bissexto ---------

def test_rodada129_composto_noturno_decada_bissexto(tmp_path):
    # Antes, não havia coluna decada/ano_bissexto nem medida: o
    # acumulado da década era somado na mão dos anos, fevereiro
    # bissexto distorcia comparativo sem marca, e a madrugada
    # de 01/01/2030 do turno começado em 31/12/2029 abria a
    # década nova pela data civil.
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

    datas = pd.to_datetime(["2028-02-28", "2028-02-29",
                            "2028-03-01", "2029-12-31",
                            "2030-01-01", "2032-02-29"])
    calendario, _ = construir_calendario(
        datas, [], turnos=turnos_declarados(projeto))
    por_data = calendario.set_index("data")
    assert por_data.loc["2029-12-31", "decada"] == 2020
    assert por_data.loc["2030-01-01", "decada"] == 2030
    assert bool(por_data.loc["2028-02-29", "ano_bissexto"])
    assert not bool(por_data.loc["2029-12-31", "ano_bissexto"])
    assert bool(por_data.loc["2032-02-29", "ano_bissexto"])
    fato = pd.DataFrame({
        "id": [1, 2, 3, 4, 5],
        "data": datas[:5],
        "hora_registro": ["23:30", "02:30", "02:30",
                          "23:30", "02:30"],
        "valor": [100.0, 50.0, 30.0, 200.0, 80.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    # madrugada de 29/02 é do turno de 28/02; a de 01/03, do
    # turno de 29/02; a de 01/01/2030, do turno de 31/12/2029
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2028-02-28"), pd.Timestamp("2028-02-28"),
        pd.Timestamp("2028-02-29"), pd.Timestamp("2029-12-31"),
        pd.Timestamp("2029-12-31")]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": fato["id"], "data": datas[:5], "sk_regiao": [1] * 5,
        "valor": fato["valor"], "custo": [40.0] * 5,
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos,
                               calendario)
    por_nome = {m["nome"]: m for m in catalogo["medidas"]}
    operacionais = [m for n, m in por_nome.items()
                    if n.endswith("na década (data operacional)")]
    assert operacionais, sorted(por_nome)
    for medida in operacionais:
        assert "TREATAS" in medida["dax"]
        assert "data_operacional" in medida["dax"]
        assert "decada" in medida["dax"]
        assert "turno" in medida["responde"]
        assert "29/02" in medida["responde"]
    civis = [m for n, m in por_nome.items()
             if n.endswith("na década")]
    assert civis and all(
        "data operacional" in m["armadilha"] for m in civis)
    assert all("ano_bissexto" in m["armadilha"] for m in civis)
    guia = gerar_guia("loja", projeto, dims, fatos, calendario,
                      {}, tmp_path,
                      tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada de década/ano bissexto" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(
        encoding="utf-8")
    assert "na década (data operacional)" in dax


# --- Rodada 130: bateria final completa --------------------------------

def test_rodada130_bateria_superficies_126_129_com_lgpd(
        tmp_path, monkeypatch):
    # Sonda combinada das superfícies 126-129 com LGPD no mesmo
    # projeto: audiência sobre medida restrita reprovando,
    # bidirecional com assinatura por região, compaction fora
    # da graça sem consolidar e década operacional na virada —
    # sem dado pessoal nem chave privada em guia/manifesto.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.apps import montar_apps, renderizar_md
    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver, verificar)
    from motor_lake.compaction import aplicar_compaction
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
    projeto["modelo"]["apps"] = {"app_vendas": {"audiencias": {
        "equipe": {"papeis": ["vendedor"],
                   "medidas": ["Valor total"]},
        "diretoria": {"papeis": ["diretoria"],
                      "medidas": ["Valor total",
                                  "Custo total"]}}}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["modelo"]["apps"]["app_vendas"]["audiencias"][
        "equipe"].update(medidas=["Custo total"])
    assert any("Custo total" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    texto_app = renderizar_md(montar_apps("loja", projeto))
    assert "Maria Exemplo" not in texto_app

    cfgs = {}
    privadas = {}
    for lado in ("SA130", "US130"):
        privada, publica = gerar_par_chaves()
        privadas[lado] = privada
        monkeypatch.setenv(f"ASS_{lado}_PRIVADA", privada)
        monkeypatch.setenv(f"ASS_{lado}_PUBLICA", publica)
        cfgs[lado] = {
            "algoritmo": "ed25519",
            "chave_privada_env": f"ASS_{lado}_PRIVADA",
            "chave_publica_env": f"ASS_{lado}_PUBLICA",
            "rotacao": {"intervalo_dias": 365,
                        "janela_sobreposicao_dias": 14,
                        "prazo_graca_dias": 364}}
    projeto["nuvem"] = {
        "assinatura": cfgs["SA130"],
        "compaction": {"minimo_arquivos": 3,
                       "tamanho_maximo_kb": 1}}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    for i in range(4):
        (pasta / f"pequeno{i}.txt").write_text(
            f"foto {i}", encoding="utf-8")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa130", "bucket-us130"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa130/lake/loja")
        us = destino_nuvem("s3://bucket-us130/lake/loja")
        publicar_na_nuvem({"gold": pasta}, primario,
                          assinatura=cfgs["SA130"])
        (pasta / "b.txt").write_text("foto us", encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, us,
                          assinatura=cfgs["US130"])
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            assinatura_primario=cfgs["SA130"],
            assinatura_secundario=cfgs["US130"],
            rotulo_primario="sa", rotulo_secundario="us")
        assert resultado["estado"] == "sincronizada"
        for destino, lado in ((primario, "SA130"),
                              (us, "US130")):
            manifesto = ler_manifesto(destino)
            assert verificar(manifesto, resolver(
                cfgs[lado], "teste")) == "valida"
            despejo = json.dumps(manifesto)
            assert privadas["SA130"] not in despejo
            assert privadas["US130"] not in despejo
            assert "Maria Exemplo" not in despejo
        # compaction fora da graça não consolida nada
        manifesto = ler_manifesto(primario)
        hoje = date.today()
        epoca_atual = (hoje - date(1970, 1, 1)).days // 365
        inicio_atual = date(1970, 1, 1) + timedelta(
            days=epoca_atual * 365)
        antigo = assinar(
            {k: v for k, v in manifesto.items()
             if k != "assinatura"},
            resolver(cfgs["SA130"], "teste",
                     agora=inicio_atual - timedelta(days=366)))
        s3.put_object(Bucket="bucket-sa130",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(antigo).encode("utf-8"))
        registro = aplicar_compaction("loja", projeto, primario,
                                      tmp_path / "controle")
        assert "graça" in registro["compaction"]["aviso"]
        chaves_sa = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-sa130").get("Contents", [])]
        assert not any("compactado/" in c for c in chaves_sa)

    # década operacional na virada 2029 -> 2030
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["analise"] = {
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00",
                                 "fim": "06:00"}}}}
    datas = pd.to_datetime(["2029-12-31", "2030-01-01"])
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
    assert any("na década (data operacional)" in n
               for n in nomes)
