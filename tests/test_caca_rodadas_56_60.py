"""Caça a defeitos, rodadas 56-60: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 56: aggregation table/dual declarado ------------------------

def test_rodada56_agregacao_declarada_conferida_guia_e_limite(tmp_path):
    # Antes, modelo.agregacoes era ignorado em silêncio: nem fato
    # inexistente reprovava, nenhum guia saía e média/distinto
    # pré-agregados (número errado) passavam sem aviso.
    import copy

    import pandas as pd

    from motor_lake.agregacoes import montar_agregacoes
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id",
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "data": {"tipo": "data"},
                                   "regiao": {"tipo": "texto"},
                                   "valor": {"tipo": "numero"}}}},
        "modelo": {
            "dimensoes": {"dim_regiao": {"tabela": "vendas",
                                         "chave": "regiao",
                                         "atributos": ["regiao"]}},
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "dimensoes": ["dim_regiao"], "medidas": ["valor"]}},
            "agregacoes": {"agg_vendas_regiao_mes": {
                "fato": "fato_vendas", "modo": "dual",
                "granularidade": ["dim_regiao.regiao",
                                  "dim_calendario.ano_mes"],
                "medidas": {"valor": "soma", "id": "contagem"}}}}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, 2, -1], "regiao": ["Sul", "Norte",
                                            "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2, 3, 4, 5],
        "data": pd.to_datetime(["2026-01-05", "2026-01-20",
                                "2026-02-02", "2026-02-10",
                                "2026-02-11"]),
        "sk_regiao": [1, 1, 2, 2, -1],
        "valor": [100.0, 50.0, 200.0, 30.0, 10.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    agg = montar_agregacoes("loja", projeto, dims, fatos, calendario)
    tab = agg["tabelas"][0]
    # Sul/2026-01, Norte/2026-02, Não informado/2026-02
    assert tab["linhas_fato"] == 5 and tab["linhas_agg"] == 3
    assert tab["reducao_pct"] == 40.0 and tab["soma_confere"] is True

    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Aggregation table" in texto and "duas" in texto
    arquivo = tmp_path / "loja_agregacoes.md"
    assert arquivo.exists()
    texto_agg = arquivo.read_text(encoding="utf-8")
    assert "média de médias" in texto_agg
    assert "fecha com a soma do fato" in texto_agg
    # DAX oficial coerente: agregação não vira medida nem é referenciada
    dax_oficial = (tmp_path / "loja_medidas.dax").read_text(
        encoding="utf-8")
    assert "agg_vendas_regiao_mes" not in dax_oficial

    # referência quebrada, média/distinto, dimensão não ligada, coluna
    # mascarada e colisão de nome reprovam nomeando o campo
    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("fato_x" in p for p in problemas(
        lambda c: c["modelo"]["agregacoes"]
        ["agg_vendas_regiao_mes"].update(fato="fato_x")))
    assert any("media" in p and "recompõe" in p for p in problemas(
        lambda c: c["modelo"]["agregacoes"]
        ["agg_vendas_regiao_mes"].update(medidas={"valor": "media"})))
    assert any("distintos" in p for p in problemas(
        lambda c: c["modelo"]["agregacoes"]
        ["agg_vendas_regiao_mes"].update(medidas={"id": "distintos"})))
    assert any("não é medida declarada" in p for p in problemas(
        lambda c: c["modelo"]["agregacoes"]
        ["agg_vendas_regiao_mes"].update(medidas={"regiao": "soma"})))
    assert any("sk_regiao" in p for p in problemas(
        lambda c: c["modelo"]["agregacoes"]
        ["agg_vendas_regiao_mes"].update(
            granularidade=["dim_regiao.sk_regiao"])))
    assert any("mascarada" in p for p in problemas(
        lambda c: c.update(privacidade={"mascarar": ["regiao"]})))
    assert any("colide" in p for p in problemas(
        lambda c: c["modelo"].update(agregacoes={"fato_vendas": {
            "fato": "fato_vendas",
            "granularidade": ["dim_regiao.regiao"],
            "medidas": {"valor": "soma"}}})))
    assert any("modo" in p for p in problemas(
        lambda c: c["modelo"]["agregacoes"]
        ["agg_vendas_regiao_mes"].update(modo="import")))


# --- Rodada 57: versionamento do bucket --------------------------------

def test_rodada57_versao_declarada_delete_marker_e_foto_antiga(
        tmp_path, monkeypatch):
    # Antes, versao: na fonte nuvem era ignorado em silêncio (baixava a
    # atual achando que era a antiga) e objeto apagado num bucket
    # versionado virava "não encontrado" genérico, escondendo o delete
    # marker e as versões anteriores ainda disponíveis.
    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes
    from motor_lake.validacao_config import validar_projetos

    def projeto_com(fonte):
        return {"fontes": {"arquivo_nuvem": fonte},
                "tabelas": {"vendas": {
                    "fonte": "arquivo_nuvem", "chave": "id",
                    "colunas": {"id": {"tipo": "inteiro"},
                                "valor": {"tipo": "numero"}}}}}

    base = {"tipo": "nuvem",
            "endereco": "s3://meu-bucket/entrada/vendas.csv"}
    assert validar_projetos({"loja": projeto_com(
        {**base, "versao": "abc123"})}) == []
    # versão com vários arquivos e versão em fonte api reprovam
    assert validar_projetos({"loja": projeto_com(
        {"tipo": "nuvem", "endereco": "s3://meu-bucket/entrada/",
         "padrao": "vendas_*.csv", "versao": "abc123"})}) != []
    assert any("versao" in p for p in validar_projetos({"loja": projeto_com(
        {"tipo": "api", "url": "https://exemplo.com/dados",
         "versao": "abc123"})}))
    assert any("versao" in p for p in validar_projetos({"loja": projeto_com(
        {**base, "versao": "id com espaco?token=x"}) }))

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    bronze = tmp_path / "bronze"
    foto = bronze / "arquivo_nuvem" / "arquivo_nuvem.csv"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        s3.put_bucket_versioning(
            Bucket="meu-bucket",
            VersioningConfiguration={"Status": "Enabled"})
        v1 = s3.put_object(Bucket="meu-bucket",
                           Key="entrada/vendas.csv",
                           Body=b"id,valor\n1,100\n")["VersionId"]
        v2 = s3.put_object(Bucket="meu-bucket",
                           Key="entrada/vendas.csv",
                           Body=b"id,valor\n1,999\n")["VersionId"]
        assert v1 and v2 and v1 != v2

        # sem declaração: versão atual, linhagem registra qual foi
        registros = extrair_fontes(projeto_com(base), bronze, tmp_path)
        assert foto.read_bytes() == b"id,valor\n1,999\n"
        assert registros[0]["versao_atual"] == v2

        # versão específica declarada: foto antiga de propósito
        registros = extrair_fontes(
            projeto_com({**base, "versao": v1}), bronze, tmp_path)
        assert foto.read_bytes() == b"id,valor\n1,100\n"
        assert registros[0]["versao"] == v1
        assert registros[0]["versao_declarada"] is True

        # versão inexistente: erro nomeado, foto antiga preservada
        with pytest.raises(ErroFonteSistema, match="versão declarada"):
            extrair_fontes(projeto_com({**base, "versao": "nao-existe"}),
                           bronze, tmp_path)
        assert foto.read_bytes() == b"id,valor\n1,100\n"

        # delete marker na atual: nomeado, com a versão anterior
        marcador = s3.delete_object(
            Bucket="meu-bucket",
            Key="entrada/vendas.csv")["VersionId"]
        with pytest.raises(ErroFonteSistema) as erro:
            extrair_fontes(projeto_com(base), bronze, tmp_path)
        assert "delete marker" in str(erro.value)
        assert v2 in str(erro.value)  # dica da versão anterior
        assert foto.read_bytes() == b"id,valor\n1,100\n"

        # declarar o próprio marcador reprova nomeando o que ele é;
        # declarar a anterior baixa a foto antiga mesmo apagada na atual
        with pytest.raises(ErroFonteSistema, match="marcador de exclusão"):
            extrair_fontes(projeto_com({**base, "versao": marcador}),
                           bronze, tmp_path)
        registros = extrair_fontes(
            projeto_com({**base, "versao": v2}), bronze, tmp_path)
        assert foto.read_bytes() == b"id,valor\n1,999\n"
        assert registros[0]["versao"] == v2


# --- Rodada 58: criptografia em repouso declarada ----------------------

def test_rodada58_criptografia_declarada_espelho_e_fonte(tmp_path,
                                                         monkeypatch):
    # Antes, criptografia declarada era ignorada em silêncio nos dois
    # lados: espelho subia com o padrão do bucket (que pode ser nenhum)
    # e a fonte não conferia o objeto; sem permissão na chave, erro cru.
    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes
    from motor_lake.nuvem import (ErroNuvem, _ClienteS3, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    tabelas = {"vendas": {"fonte": "arquivo_nuvem", "chave": "id",
                          "colunas": {"id": {"tipo": "inteiro"},
                                      "valor": {"tipo": "numero"}}}}
    fonte_kms = {"tipo": "nuvem",
                 "endereco": "s3://meu-bucket/entrada/vendas.csv",
                 "criptografia": {"modo": "kms",
                                  "chave_env": "AWS_KMS_KEY_ID"}}
    projeto = {"fontes": {"arquivo_nuvem": fonte_kms},
               "tabelas": tabelas,
               "nuvem": {"criptografia": {"modo": "kms",
                                          "chave_env": "AWS_KMS_KEY_ID"}}}
    assert validar_projetos({"loja": projeto}) == []
    # credencial/id no YAML, kms sem chave_env e cripto em fonte api
    # reprovam nomeando o campo
    for ruim in (
            {"fontes": {"arquivo_nuvem": {**fonte_kms, "criptografia": {
                "modo": "kms", "chave": "arn:aws:kms:..."}}},
             "tabelas": tabelas},
            {"fontes": {"arquivo_nuvem": {**fonte_kms, "criptografia": {
                "modo": "kms"}}}, "tabelas": tabelas},
            {"fontes": {"arquivo_nuvem": {**fonte_kms, "criptografia": {
                "modo": "provedor", "chave_env": "AWS_KMS_KEY_ID"}}},
             "tabelas": tabelas},
            {"fontes": {"arquivo_nuvem": {
                "tipo": "api", "url": "https://exemplo.com/dados",
                "criptografia": {"modo": "provedor"}}},
             "tabelas": tabelas},
            {"fontes": {"arquivo_nuvem": fonte_kms}, "tabelas": tabelas,
             "nuvem": {"criptografia": {"modo": "aes256"}}}):
        assert validar_projetos({"loja": ruim}) != []

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    bronze = tmp_path / "bronze"
    foto = bronze / "arquivo_nuvem" / "arquivo_nuvem.csv"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        kms = boto3.client("kms", region_name="us-east-1")
        chave_id = kms.create_key()["KeyMetadata"]["KeyId"]
        monkeypatch.setenv("AWS_KMS_KEY_ID", chave_id)
        s3.create_bucket(Bucket="meu-bucket")

        # fonte: objeto SEM criptografia não vira foto quando o
        # declarado é KMS; com KMS da chave declarada, entra
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas.csv",
                      Body=b"id,valor\n1,100\n")
        with pytest.raises(ErroFonteSistema, match="criptograf"):
            extrair_fontes(projeto, bronze, tmp_path)
        assert not foto.exists()
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas.csv",
                      Body=b"id,valor\n1,100\n",
                      ServerSideEncryption="aws:kms",
                      SSEKMSKeyId=chave_id)
        registros = extrair_fontes(projeto, bronze, tmp_path)
        assert foto.read_bytes() == b"id,valor\n1,100\n"
        assert registros[0]["criptografia"] == {
            "modo": "kms", "chave_env": "AWS_KMS_KEY_ID"}
        assert chave_id not in str(registros)  # id da chave não vaza

        # espelho KMS: objetos e manifesto sobem com a chave declarada,
        # conferidos nos metadados; manifesto registra modo, não o id
        gold = tmp_path / "gold"
        gold.mkdir()
        (gold / "fato.parquet").write_bytes(b"PAR1conteudoPAR1")
        destino = destino_nuvem("s3://meu-bucket/lake/loja")
        cliente = _ClienteS3(destino)
        resultado = publicar_na_nuvem(
            {"3_gold": gold}, destino, cliente=cliente,
            criptografia={"modo": "kms", "chave_env": "AWS_KMS_KEY_ID"})
        assert resultado["criptografia"]["modo"] == "kms"
        manifesto = ler_manifesto(destino, cliente=cliente)
        assert manifesto["criptografia"] == {
            "modo": "kms", "chave_env": "AWS_KMS_KEY_ID"}
        for entrada in manifesto["arquivos"].values():
            cabeca = s3.head_object(Bucket="meu-bucket",
                                    Key=entrada["chave"])
            assert cabeca["ServerSideEncryption"] == "aws:kms"
            assert cabeca["SSEKMSKeyId"] == chave_id
        cabeca = s3.head_object(Bucket="meu-bucket",
                                Key="lake/loja/_manifesto.json")
        assert cabeca["ServerSideEncryption"] == "aws:kms"

        # chave_env apontando para variável ausente: erro claro antes
        # de subir, manifesto anterior intacto
        monkeypatch.delenv("AWS_KMS_KEY_ID")
        with pytest.raises(ErroNuvem, match="AWS_KMS_KEY_ID"):
            publicar_na_nuvem(
                {"3_gold": gold}, destino, cliente=cliente,
                criptografia={"modo": "kms",
                              "chave_env": "AWS_KMS_KEY_ID"})
        assert ler_manifesto(destino, cliente=cliente)["versao"] == \
            manifesto["versao"]

        # modo provedor: SSE gerenciado conferido objeto a objeto
        resultado = publicar_na_nuvem(
            {"3_gold": gold}, destino, cliente=cliente,
            criptografia={"modo": "provedor"})
        manifesto2 = ler_manifesto(destino, cliente=cliente)
        assert manifesto2["criptografia"]["modo"] == "provedor"
        for entrada in manifesto2["arquivos"].values():
            cabeca = s3.head_object(Bucket="meu-bucket",
                                    Key=entrada["chave"])
            assert cabeca["ServerSideEncryption"] == "AES256"


# --- Rodada 59: calendário fiscal 4-4-5 e semanas ISO ------------------

def test_rodada59_calendario_fiscal_445_semana_iso_e_dax(tmp_path):
    # Antes, analise.calendario_fiscal era ignorado em silêncio: o
    # calendário saía só com mês civil e o comparativo comparava
    # meses de tamanhos/dias da semana diferentes; semana ISO não
    # existia e a virada do ano caía no ano errado.
    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id",
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "data": {"tipo": "data"},
                                   "valor": {"tipo": "numero"}}}},
        "modelo": {"fatos": {"fato_vendas": {
            "tabela": "vendas", "grao": ["id"], "data": "data",
            "medidas": ["valor"]}}},
        "analise": {"calendario_fiscal": {"tipo": "4-4-5",
                                          "inicio": "2026-02-02"}}}
    assert validar_projetos({"loja": projeto}) == []
    # tipo impossível, início que não existe todo ano e as duas réguas
    # fiscais juntas reprovam nomeando o campo
    for analise_ruim in (
            {"calendario_fiscal": {"tipo": "4-4-6",
                                   "inicio": "2026-02-02"}},
            {"calendario_fiscal": {"tipo": "4-4-5",
                                   "inicio": "2028-02-29"}},
            {"calendario_fiscal": {"tipo": "4-4-5",
                                   "inicio": "2026-02-02"},
             "ano_fiscal_fim": "06-30"}):
        ruim = {**projeto, "analise": analise_ruim}
        assert any("calendario_fiscal" in p
                   for p in validar_projetos({"loja": ruim}))

    calendario, _ = construir_calendario(
        ["2025-12-29", "2029-02-04"], [],
        fiscal={"tipo": "4-4-5", "inicio": "2026-02-02"})
    por_data = calendario.set_index("data")
    # virada ISO: 29/12/2025 já é semana 1 do ano ISO 2026
    linha = por_data.loc["2025-12-29"]
    assert (linha["ano_iso"], linha["semana_iso"],
            linha["ano_semana_iso"]) == (2026, 1, "2026-W01")
    # 4-4-5: período 1 tem 4 semanas (02/02 a 01/03), período 3 tem 5
    assert por_data.loc["2026-02-02", "rotulo_periodo_fiscal"] == \
        "AF2026-P01"
    assert por_data.loc["2026-03-01", "periodo_fiscal"] == 1
    assert por_data.loc["2026-03-02", "periodo_fiscal"] == 2
    assert por_data.loc["2026-05-03", "periodo_fiscal"] == 3
    assert por_data.loc["2026-05-03", "semana_no_periodo"] == 5
    assert por_data.loc["2026-05-04", "periodo_fiscal"] == 4
    # ano fiscal 2028 tem 53 semanas: a extra cai no período 12 e o
    # ano seguinte começa no mesmo dia da semana (segunda)
    assert por_data.loc["2029-02-04", "ano_fiscal"] == 2028
    assert por_data.loc["2029-02-04", "semana_fiscal"] == 53
    assert por_data.loc["2029-02-04", "periodo_fiscal"] == 12
    assert por_data.loc["2029-02-04", "semanas_ano_fiscal"] == 53
    assert por_data.loc["2029-02-05", "ano_fiscal"] == 2029
    assert por_data.loc["2029-02-05", "semana_fiscal"] == 1
    # todo dia tem período/semana fiscal: sem buraco no calendário
    assert calendario["periodo_fiscal"].between(1, 12).all()
    assert calendario["semana_fiscal"].between(1, 53).all()

    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2026-02-10", "2027-02-09"]),
        "valor": [100.0, 120.0]})}
    guia = gerar_guia("loja", projeto, {}, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Calendário fiscal 4-4-5" in texto
    assert "não é mês civil" in texto and "53 semanas" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "acumulado ano fiscal (4-4-5)" in dax
    assert "mesmo período fiscal ano anterior" in dax
    assert "mesmas semanas fiscais" in dax
    assert "mesma semana ISO ano anterior" in dax
    assert "ano_fiscal" in dax and "semana_iso" in dax


# --- Rodada 60: bateria final completa ---------------------------------

def test_rodada60_bateria_final_superficies_56_59_juntas(tmp_path):
    # Bateria: agregação + calendário fiscal + fonte versionada/
    # criptografada declarados no MESMO projeto — guia, DAX e schema
    # do editor coerentes, sem uma superfície quebrar a outra.
    import json

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "fontes": {"arquivo_nuvem": {
            "tipo": "nuvem",
            "endereco": "s3://meu-bucket/entrada/vendas.csv",
            "versao": "v123",
            "criptografia": {"modo": "kms",
                             "chave_env": "AWS_KMS_KEY_ID"}}},
        "tabelas": {"vendas": {"fonte": "arquivo_nuvem", "chave": "id",
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "data": {"tipo": "data"},
                                   "regiao": {"tipo": "texto"},
                                   "valor": {"tipo": "numero"}}}},
        "modelo": {
            "dimensoes": {"dim_regiao": {"tabela": "vendas",
                                         "chave": "regiao",
                                         "atributos": ["regiao"]}},
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "dimensoes": ["dim_regiao"], "medidas": ["valor"]}},
            "agregacoes": {"agg_vendas_periodo": {
                "fato": "fato_vendas", "modo": "dual",
                "granularidade": ["dim_regiao.regiao",
                                  "dim_calendario.rotulo_periodo_fiscal"],
                "medidas": {"valor": "soma"}}}},
        "analise": {"calendario_fiscal": {"tipo": "4-4-5",
                                          "inicio": "2026-02-02"}},
        "nuvem": {"criptografia": {"modo": "kms",
                                   "chave_env": "AWS_KMS_KEY_ID"}}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2, 3],
        "data": pd.to_datetime(["2026-02-10", "2026-02-20",
                                "2027-02-09"]),
        "sk_regiao": [1, 1, 1], "valor": [100.0, 50.0, 120.0]})}
    calendario, _ = construir_calendario(
        fatos["fato_vendas"]["data"], [],
        fiscal=projeto["analise"]["calendario_fiscal"])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Aggregation table" in texto
    assert "Calendário fiscal 4-4-5" in texto
    assert (tmp_path / "loja_agregacoes.md").exists()
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "mesmo período fiscal ano anterior" in dax
    assert "agg_vendas_periodo" not in dax

    # schema do editor cobre as superfícies novas
    schema = (RAIZ / "config" / "projetos.schema.json").read_text(
        encoding="utf-8")
    json.loads(schema)
    for campo in ("agregacoes", "versao", "criptografia",
                  "calendario_fiscal", '"nuvem"'):
        assert campo in schema
