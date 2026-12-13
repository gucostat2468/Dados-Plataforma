"""Caça a defeitos, rodadas 51-55: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 51: incremental refresh/hybrid declarado --------------------

def test_rodada51_incremental_declarado_guia_dax_e_limite(tmp_path):
    # Antes, modelo.incremental era ignorado em silêncio: nem fato
    # inexistente reprovava, nenhum guia saía e a pessoa ligava a
    # política na mão achando que correção antiga continuaria entrando.
    from datetime import date

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.incremental_refresh import montar_incremental
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id", "colunas": {
            "id": {"tipo": "inteiro"}, "data": {"tipo": "data"},
            "valor": {"tipo": "numero"}}}},
        "modelo": {
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "medidas": ["valor"]}},
            "incremental": {"fato_vendas": {
                "arquivar": {"quantidade": 5, "unidade": "anos"},
                "atualizar": {"quantidade": 30, "unidade": "dias"},
                "hibrido": True}}}}
    assert validar_projetos({"loja": projeto}) == []

    # referência fixa: 1 linha fora do arquivo (2019), 1 arquivada
    # (2024), 1 na janela (2026-12-01), 1 sem data
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2, 3, 4],
        "data": pd.to_datetime(["2019-01-01", "2024-06-01",
                                "2026-12-01", None]),
        "valor": [10.0, 20.0, 30.0, 40.0]})}
    inc = montar_incremental("loja", projeto, fatos,
                             referencia=date(2026, 12, 12))
    tab = inc["tabelas"][0]
    assert tab["coluna_data"] == "data" and tab["hibrido"] is True
    assert tab["fora_arquivo"] == 1 and tab["fora_janela"] == 2
    assert tab["sem_data"] == 1 and tab["particoes_estimadas"] == 6
    assert "RangeStart" in tab["expressao_m"]
    assert any("SAEM do modelo" in a for a in tab["avisos"])
    assert any("NÃO" in a and "entra" in a for a in tab["avisos"])
    assert any("Premium" in a for a in tab["avisos"])

    guia = gerar_guia("loja", projeto, {}, fatos, pd.DataFrame(), {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Incremental refresh" in texto and "não entra" in texto
    arquivo = tmp_path / "loja_incremental_refresh.md"
    assert arquivo.exists()
    texto_inc = arquivo.read_text(encoding="utf-8")
    assert "RangeEnd" in texto_inc and "sai do modelo" in texto_inc
    # DAX oficial coerente: partição não vira medida nem parâmetro
    dax_oficial = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "RangeStart" not in dax_oficial

    # referência quebrada e janela impossível reprovam nomeando o campo
    quebrado = {"tabelas": projeto["tabelas"], "modelo": {
        "fatos": projeto["modelo"]["fatos"],
        "incremental": {"fato_x": {"arquivar": {"quantidade": 1,
                                                "unidade": "anos"},
                                   "atualizar": {"quantidade": 30,
                                                 "unidade": "dias"}}}}}
    assert any("fato_x" in p for p in validar_projetos({"loja": quebrado}))
    invertido = {"tabelas": projeto["tabelas"], "modelo": {
        "fatos": projeto["modelo"]["fatos"],
        "incremental": {"fato_vendas": {
            "coluna_data": "valor",
            "arquivar": {"quantidade": 30, "unidade": "dias"},
            "atualizar": {"quantidade": 5, "unidade": "anos"}}}}}
    problemas = validar_projetos({"loja": invertido})
    assert any("coluna_data" in p for p in problemas)
    assert any("atualizar" in p and "arquivo" in p for p in problemas)


# --- Rodada 52: fonte nuvem com prefixo/vários arquivos -----------------

def test_rodada52_nuvem_prefixo_padrao_conjunto_atomico(tmp_path,
                                                        monkeypatch):
    # Antes, endereco de pasta com vários arquivos não existia (reprovava
    # como "falta o caminho do arquivo"): quem recebia um arquivo por mês
    # num bucket baixava na mão, sem conferência, sem saber se removido
    # na origem continuava valendo no Bronze.
    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes
    from motor_lake.motor import ler_tabela, listar_arquivos, tratar_tabela
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "fontes": {"arquivo_nuvem": {
            "tipo": "nuvem", "endereco": "s3://meu-bucket/entrada/",
            "padrao": "vendas_*.csv"}},
        "tabelas": {"vendas": {"fonte": "arquivo_nuvem", "chave": "id",
                               "colunas": {"id": {"tipo": "inteiro"},
                                           "valor": {"tipo": "numero"}}}}}
    assert validar_projetos({"loja": projeto}) == []
    # prefixo sem padrão, padrão que sai do prefixo e sha256 com vários
    # arquivos reprovam nomeando o campo
    for fonte_ruim in ({"tipo": "nuvem",
                        "endereco": "s3://meu-bucket/entrada/"},
                       {"tipo": "nuvem",
                        "endereco": "s3://meu-bucket/entrada/",
                        "padrao": "../vendas_*.csv"},
                       {"tipo": "nuvem",
                        "endereco": "s3://meu-bucket/entrada/",
                        "padrao": "vendas_*.csv", "sha256": "0" * 64}):
        ruim = {"fontes": {"arquivo_nuvem": fonte_ruim},
                "tabelas": projeto["tabelas"]}
        assert validar_projetos({"loja": ruim}) != []

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    bronze = tmp_path / "bronze"
    pasta = bronze / "arquivo_nuvem"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        # fora de ordem na origem + duplicada de id entre arquivos +
        # subpasta de partição + arquivo que não casa com o padrão
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_2026_02.csv",
                      Body=b"id,valor\n2,200\n3,300\n")
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_2026_01.csv",
                      Body=b"id,valor\n1,100\n2,999\n")
        s3.put_object(Bucket="meu-bucket",
                      Key="entrada/ano=2026/vendas_2026_03.csv",
                      Body=b"id,valor\n4,400\n")
        s3.put_object(Bucket="meu-bucket", Key="entrada/leia_me.txt",
                      Body=b"ignorar")
        registros = extrair_fontes(projeto, bronze, tmp_path)
        assert registros[0]["arquivos"] == [
            "ano=2026/vendas_2026_03.csv", "vendas_2026_01.csv",
            "vendas_2026_02.csv"]
        assert not (pasta / "leia_me.txt").exists()
        # ordem de leitura determinística: a do nome relativo
        from motor_lake.motor import padrao_da_tabela
        arquivos, _copias = listar_arquivos(
            bronze, padrao_da_tabela(projeto["tabelas"]["vendas"]))
        assert [a.name for a in arquivos] == [
            "vendas_2026_03.csv", "vendas_2026_01.csv",
            "vendas_2026_02.csv"]
        bruto, _info = ler_tabela(bronze, "vendas",
                                  projeto["tabelas"]["vendas"])
        silver, _q, duplicadas, resumo, *_ = tratar_tabela(
            bruto, projeto["tabelas"]["vendas"])
        # id 2 veio em dois arquivos: a chave declarada deduplica
        assert resumo["duplicadas"] == 1 and len(duplicadas) == 1
        assert sorted(silver["id"].tolist()) == [1, 2, 3, 4]

        # foto parcial: um arquivo corrompido no conjunto não troca
        # nada — nem o arquivo bom novo entra, nem o removido some
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_2026_02.csv",
                      Body=b"\x00\x01binario")
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_2026_04.csv",
                      Body=b"id,valor\n5,500\n")
        s3.delete_object(Bucket="meu-bucket",
                         Key="entrada/vendas_2026_01.csv")
        with pytest.raises(ErroFonteSistema, match="foto anterior"):
            extrair_fontes(projeto, bronze, tmp_path)
        assert (pasta / "vendas_2026_01.csv").exists()
        assert not (pasta / "vendas_2026_04.csv").exists()
        assert (pasta / "vendas_2026_02.csv").read_bytes() == \
            b"id,valor\n2,200\n3,300\n"

        # conjunto íntegro de novo: removido some, novo entra
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_2026_02.csv",
                      Body=b"id,valor\n2,200\n3,300\n")
        registros = extrair_fontes(projeto, bronze, tmp_path)
        assert registros[0]["removidos"] == ["vendas_2026_01.csv"]
        assert "vendas_2026_04.csv" in registros[0]["novos"]
        assert not (pasta / "vendas_2026_01.csv").exists()
        assert (pasta / "vendas_2026_04.csv").exists()

        # padrão que não casa nada: erro nomeado, foto preservada
        s3.delete_object(Bucket="meu-bucket",
                         Key="entrada/vendas_2026_02.csv")
        s3.delete_object(Bucket="meu-bucket",
                         Key="entrada/vendas_2026_04.csv")
        s3.delete_object(Bucket="meu-bucket",
                         Key="entrada/ano=2026/vendas_2026_03.csv")
        with pytest.raises(ErroFonteSistema, match="nenhum arquivo"):
            extrair_fontes(projeto, bronze, tmp_path)
        assert (pasta / "vendas_2026_04.csv").exists()


# --- Rodada 53: retenção e limpeza declaradas ---------------------------

def test_rodada53_retencao_declarada_sem_apagar_rollback(tmp_path,
                                                         monkeypatch):
    # Antes, retencao: era ignorado em silêncio: espelho sempre com 2
    # versões e foto acumulada (com dado pessoal) para sempre no
    # Bronze — ou apagada na mão, sem auditoria e arriscando o rollback.
    import json
    import os
    import time

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, _ClienteS3, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.retencao import aplicar_retencao
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "fontes": {"arquivo_nuvem": {
            "tipo": "nuvem", "modo": "acumular",
            "endereco": "s3://meu-bucket/entrada/vendas.csv"}},
        "tabelas": {"vendas": {"fonte": "arquivo_nuvem", "chave": "id",
                               "colunas": {"id": {"tipo": "inteiro"}}}},
        "retencao": {"versoes_nuvem": 3, "bronze_acumulado_dias": 90}}
    assert validar_projetos({"loja": projeto}) == []
    # retenção que apagaria o rollback reprova; campo inventado também
    for retencao_ruim in ({"versoes_nuvem": 1},
                          {"bronze_acumulado_dias": 0},
                          {"apagar_tudo": True}):
        ruim = {**projeto, "retencao": retencao_ruim}
        assert validar_projetos({"loja": ruim}) != []

    # espelho: 4 publicações com retenção 3 — a mais velha sai, vigente
    # + anterior (rollback) + a seguinte ficam; auditoria no resultado
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    gold = tmp_path / "gold"
    gold.mkdir()
    destino = destino_nuvem("s3://meu-bucket/lake/loja")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        cliente = _ClienteS3(destino)
        versoes = []
        for i in range(4):
            (gold / "fato.parquet").write_bytes(f"versao {i}".encode())
            r = publicar_na_nuvem({"3_gold": gold}, destino,
                                  cliente=cliente, manter_versoes=3)
            versoes.append(r["versao"])
        assert r["limpeza"]["versoes_apagadas"] == [versoes[0]]
        assert set(r["limpeza"]["versoes_mantidas"]) == set(versoes[1:])
        manifesto = ler_manifesto(destino, cliente=cliente)
        assert manifesto["versao"] == versoes[-1]
        chaves = cliente.listar("lake/loja/versoes/")
        assert not any(versoes[0] in c for c in chaves)
        assert any(versoes[-2] in c for c in chaves)  # rollback intacto
        with pytest.raises(ErroNuvem, match="rollback"):
            publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente,
                              manter_versoes=1)

    # Bronze acumulado: vencida sai, mais recente fica (rollback local),
    # arquivo à mão e foto vigente nunca são tocados; tudo auditado
    bronze = tmp_path / "bronze"
    pasta = bronze / "arquivo_nuvem"
    pasta.mkdir(parents=True)
    agora = time.time()
    velha = pasta / "arquivo_nuvem_20260101_120000_000001.csv"
    velha.write_bytes(b"id\n1\n")
    os.utime(velha, (agora - 200 * 86400, agora - 200 * 86400))
    recente = pasta / "arquivo_nuvem_20260201_120000_000001.csv"
    recente.write_bytes(b"id\n2\n")
    os.utime(recente, (agora - 200 * 86400, agora - 200 * 86400))
    manual = pasta / "planilha_do_chefe.csv"
    manual.write_bytes(b"id\n3\n")
    os.utime(manual, (agora - 500 * 86400, agora - 500 * 86400))
    controle = tmp_path / "controle"
    registro = aplicar_retencao("loja", projeto, bronze, controle,
                                resultado_nuvem=r, agora=agora)
    assert not velha.exists() and recente.exists() and manual.exists()
    assert [a["arquivo"] for a in registro["bronze_apagados"]] == [
        "arquivo_nuvem/arquivo_nuvem_20260101_120000_000001.csv"]
    assert registro["bronze_mantidos_rollback"] == [
        "arquivo_nuvem/arquivo_nuvem_20260201_120000_000001.csv"]
    assert registro["nuvem"]["versoes_apagadas"] == [versoes[0]]
    auditoria = [json.loads(linha) for linha in
                 (controle / "limpeza.jsonl").read_text(
                     encoding="utf-8").splitlines() if linha.strip()]
    assert len(auditoria) == 1
    assert auditoria[0]["regra_declarada"] == projeto["retencao"]
    # sem declaração, nada acontece nem audita
    assert aplicar_retencao("loja", {"fontes": {}}, bronze,
                            controle) is None


# --- Rodada 54: migração de formato interno -----------------------------

def test_rodada54_formato_antigo_leitura_compativel_sem_perder_historico(
        tmp_path, monkeypatch):
    # Antes: registro de modelos antigo (sem tipo_registro) sumia do
    # panorama e derrubava a leitura com KeyError; manifesto do espelho
    # antigo era "ilegível" e o rollback dele era apagado como órfão na
    # publicação seguinte; linhagem antiga não normalizava.
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from ingestao.linhagem import (gravar_linhagem, ler_linhagem,
                                  registro_de_leitura)
    from motor_lake.nuvem import (ErroNuvem, _ClienteS3, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.painel import gerar_indice_paineis
    from motor_lake.registro_modelos import (gravar_registro, ler_registro,
                                            panorama)

    # registro de modelos antigo + linha nova: histórico byte a byte
    caminho = tmp_path / "registro_modelos.jsonl"
    linha_antiga = json.dumps({
        "projeto": "loja", "tarefa": "previsao", "modelo": "Ridge",
        "executado_em": "2025-01-01", "metricas": {"mae": "12,5"},
        "decisao": "aprovado", "dados": {"periodos": 24}})
    caminho.write_text(linha_antiga + "\n", encoding="utf-8")
    visao = panorama(ler_registro(caminho), "loja")
    assert len(visao) == 1
    assert visao.iloc[0]["Modelo"] == "Ridge"
    assert visao.iloc[0]["Erro no backtest"] == "MAE 12,50"  # pt-BR
    gravar_registro(caminho, [{"versao_formato": 1, "projeto": "loja",
                               "tipo_registro": "experimento",
                               "tarefa": "previsao", "modelo": "Ridge",
                               "executado_em_utc": "2026-01-01",
                               "metricas": {"mae": 9.0},
                               "decisao": "aprovado", "dados": {}}])
    assert caminho.read_text(encoding="utf-8").splitlines()[0] == \
        linha_antiga  # upgrade acrescenta, nunca reescreve o passado
    assert panorama(ler_registro(caminho), "loja") \
        .iloc[0]["Execuções registradas"] == 2

    # linhagem antiga normaliza; linha solta não derruba; append isola
    controle = tmp_path / "controle"
    controle.mkdir()
    (controle / "linhagem.jsonl").write_text(
        json.dumps({"arquivo": "v.csv", "linhas": 10,
                    "quando": "2025-01-01"}) + "\n"
        + json.dumps(["lista", "solta"]) + "\n"
        + '{"truncado":', encoding="utf-8")
    gravar_linhagem(controle, [registro_de_leitura(
        {"arquivo": "novo.csv", "linhas_lidas": 3}, tabela="vendas",
        projeto="loja")])
    linhagem = ler_linhagem(controle)
    assert linhagem[0]["origem"] == {"arquivo": "v.csv"}
    assert linhagem[0]["linhas_lidas"] == 10
    assert linhagem[0]["versao_formato"] == 0
    assert linhagem[-1]["versao_formato"] == 1
    assert linhagem[-1]["origem"]["arquivo"] == "novo.csv"

    # manifesto do painel antigo entra no índice (não é "ilegível")
    lake = tmp_path / "lake"
    painel = lake / "4_painel" / "loja"
    painel.mkdir(parents=True)
    (painel / "manifesto.json").write_text(
        json.dumps({"relatorios": [{"arquivo": "dados/x.json"}]}),
        encoding="utf-8")
    gerar_indice_paineis(lake)
    indice = json.loads((lake / "4_painel" / "paineis.json")
                        .read_text(encoding="utf-8"))
    assert indice[0]["projeto"] == "loja"
    assert "ilegível" not in indice[0]["descricao"]
    assert indice[0]["graficos"] == 1

    # manifesto do espelho antigo: rollback reconhecido e preservado
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    gold = tmp_path / "gold"
    gold.mkdir()
    (gold / "fato.parquet").write_bytes(b"novo")
    destino = destino_nuvem("s3://meu-bucket/lake/loja")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        cliente = _ClienteS3(destino)
        cliente.put("lake/loja/versoes/20250101T000000000000-aaaaaaaa/"
                    "3_gold/fato.parquet", b"antigo")
        cliente.put("lake/loja/_manifesto.json", json.dumps({
            "atual": "20250101T000000000000-aaaaaaaa",
            "arquivos": ["3_gold/fato.parquet"]}).encode())
        antigo = ler_manifesto(destino, cliente=cliente)
        assert antigo["versao"] == "20250101T000000000000-aaaaaaaa"
        assert antigo["arquivos"]["3_gold/fato.parquet"]["chave"] \
            .endswith("3_gold/fato.parquet")
        r = publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)
        assert "20250101T000000000000-aaaaaaaa" in \
            r["limpeza"]["versoes_mantidas"]  # rollback antigo fica
        assert ler_manifesto(destino, cliente=cliente)[
            "versao_formato"] == 1
        # formato futuro: recusa sem publicar nem apagar
        cliente.put("lake/loja/_manifesto.json", json.dumps({
            "versao_formato": 99, "versao": "20990101T000000000000-bbbbbbbb",
            "arquivos": {}}).encode())
        with pytest.raises(ErroNuvem, match="mais novo"):
            publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)
        assert ler_manifesto(destino, cliente=cliente)["versao"] == \
            "20990101T000000000000-bbbbbbbb"


# --- Rodada 55: bateria de confirmação 4 --------------------------------

def test_rodada55_bateria_confirmacao_superficies_combinadas(tmp_path,
                                                             monkeypatch):
    # Repetição inteira das frentes duras (ataque 23, concorrência 27,
    # LGPD 13, invariantes 16) roda na suíte; esta sonda combina as
    # superfícies novas 51-54 no mesmo projeto com LGPD: fonte nuvem
    # vários arquivos + incremental + retenção + espelho, varrendo os
    # artefatos gerados atrás de dado pessoal.
    import json
    import os
    import time

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.fontes_sistema import extrair_fontes
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import ler_tabela, tratar_tabela
    from motor_lake.nuvem import (_ClienteS3, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.retencao import aplicar_retencao
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "fontes": {"arquivo_nuvem": {
            "tipo": "nuvem", "modo": "acumular",
            "endereco": "s3://meu-bucket/entrada/",
            "padrao": "vendas_*.csv"}},
        "tabelas": {"vendas": {"fonte": "arquivo_nuvem", "chave": "id",
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "data": {"tipo": "data"},
                                   "cliente": {"tipo": "texto"},
                                   "valor": {"tipo": "numero"}}}},
        "privacidade": {"mascarar": ["cliente"]},
        "modelo": {
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "medidas": ["valor"]}},
            "incremental": {"fato_vendas": {
                "arquivar": {"quantidade": 5, "unidade": "anos"},
                "atualizar": {"quantidade": 30, "unidade": "dias"}}}},
        "retencao": {"versoes_nuvem": 2, "bronze_acumulado_dias": 1}}
    assert validar_projetos({"loja": projeto}) == []

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    bronze = tmp_path / "bronze"
    segredo = "Maria Segredo da Silva"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_01.csv",
                      Body=f"id,data,cliente,valor\n"
                           f"1,2026-12-01,{segredo},100\n".encode())
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas_02.csv",
                      Body=b"id,data,cliente,valor\n"
                           b"2,2026-12-02,Joao Exemplo,200\n")
        registros = extrair_fontes(projeto, bronze, tmp_path)
        assert segredo not in str(registros)
        bruto, _info = ler_tabela(bronze, "vendas",
                                  projeto["tabelas"]["vendas"])
        silver, *_ = tratar_tabela(bruto, projeto["tabelas"]["vendas"])
        assert sorted(silver["id"].tolist()) == [1, 2]

        # foto acumulada vencida plantada: retenção apaga só ela
        pasta = bronze / "arquivo_nuvem"
        vencida = pasta / "vendas_2020.csv"
        vencida.write_bytes(b"id\n9\n")
        velho = time.time() - 30 * 86400
        os.utime(vencida, (velho, velho))

        fatos = {"fato_vendas": pd.DataFrame({
            "id": silver["id"], "data": silver["data"],
            "valor": silver["valor"]})}
        guia = gerar_guia("loja", projeto, {}, fatos, pd.DataFrame(), {},
                          tmp_path, tmp_path / "loja_guia_power_bi.md")
        gold = tmp_path / "gold"
        gold.mkdir()
        (gold / "fato.parquet").write_bytes(b"publicado mascarado")
        destino = destino_nuvem("s3://meu-bucket/lake/loja")
        cliente = _ClienteS3(destino)
        r = publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente,
                              manter_versoes=2)
        controle = tmp_path / "controle"
        registro = aplicar_retencao("loja", projeto, bronze, controle,
                                    resultado_nuvem=r)
        assert not vencida.exists()
        assert registro["bronze_apagados"]

        # varredura LGPD dos artefatos das superfícies novas
        textos = [guia.read_text(encoding="utf-8"),
                  (tmp_path / "loja_incremental_refresh.md")
                  .read_text(encoding="utf-8"),
                  (controle / "limpeza.jsonl").read_text(encoding="utf-8"),
                  json.dumps(ler_manifesto(destino, cliente=cliente)),
                  (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")]
        for texto in textos:
            assert segredo not in texto
            assert "Joao Exemplo" not in texto
