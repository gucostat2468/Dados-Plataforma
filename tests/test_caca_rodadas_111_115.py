"""Caça a defeitos, rodadas 111-115: regressões de cada frente."""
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


# --- Rodada 111: segurança por medida em bookmark/paginado --------------

def test_rodada111_medida_restrita_bookmark_paginado():
    # Antes, filtro de bookmark e campo/agrupamento/parâmetro do
    # paginado sobre fato_vendas.custo passavam: o estado gravava o
    # recorte sobre o custo e o paginado imprimia a coluna por trás
    # do Custo total oculto linha a linha. Objeto OLS oculto idem.
    import copy

    from motor_lake.bookmarks import montar_bookmarks, renderizar_md
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "medidas_ocultas": ["Custo total"],
        "colunas_ocultas": ["dim_regiao.cidade"]}}}
    projeto["modelo"]["bookmarks"] = {"sul": {
        "pagina": "Visão geral",
        "filtros": {"dim_regiao.regiao": ["Sul"]}}}
    projeto["modelo"]["relatorio_paginado"] = {"lista": {
        "campos": ["dim_regiao.regiao", "fato_vendas.valor"],
        "agrupar_por": ["dim_regiao.regiao"],
        "parametros": {"regiao": {"tipo": "texto", "padrao": "Sul",
                                  "campo": "dim_regiao.regiao"}}}}
    assert validar_projetos({"loja": projeto}) == []

    for mexer in (
            lambda p: p["modelo"]["bookmarks"]["sul"].update(
                filtros={"fato_vendas.custo": [100]}),
            lambda p: p["modelo"]["bookmarks"]["sul"].update(
                filtros={"dim_regiao.cidade": ["Santos"]}),
            lambda p: p["modelo"]["relatorio_paginado"]["lista"].update(
                campos=["dim_regiao.regiao", "fato_vendas.custo"]),
            lambda p: p["modelo"]["relatorio_paginado"]["lista"].update(
                campos=["dim_regiao.regiao", "fato_vendas.custo"],
                agrupar_por=["fato_vendas.custo"]),
            lambda p: p["modelo"]["relatorio_paginado"]["lista"].update(
                parametros={"c": {"tipo": "numero",
                                  "campo": "fato_vendas.custo"}}),
            lambda p: p["modelo"]["relatorio_paginado"]["lista"].update(
                parametros={"c": {"tipo": "texto",
                                  "campo": "dim_regiao.cidade"}})):
        copia = copy.deepcopy(projeto)
        mexer(copia)
        problemas = validar_projetos({"loja": copia})
        assert any("vendedor" in p and ("Custo total" in p
                                        or "OLS" in p)
                   for p in problemas), problemas
    texto = renderizar_md(montar_bookmarks("loja", projeto))
    assert "não reabrem o que o papel esconde" in texto


# --- Rodada 112: bidirecional com arquivamento frio por região ---------

def test_rodada112_bidirecional_arquivamento_frio_regiao(
        tmp_path, monkeypatch):
    # Antes, sincronizar copiava sem classe: objeto frio chegava
    # quente à outra região, o perdedor idem, o manifesto herdava
    # "arquivamento" antigo e objeto em Glacier derrubava a
    # pré-conferência com erro cru. Classe fria é por região.
    import copy

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem,
                                  sincronizar_bidirecional,
                                  sincronizar_bidirecional_regioes)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {
        "regiao": "sa-east-1",
        "arquivamento": {"classe": "fria"},
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "regioes": [
                {"regiao": "us-east-1",
                 "destino_env": "DATALAKE_NUVEM_US",
                 "arquivamento": {"classe": "infrequente"}},
                {"regiao": "eu-west-1",
                 "destino_env": "DATALAKE_NUVEM_EU",
                 "arquivamento": {
                     "classe": "arquivo",
                     "restauracao": {"dias": 7,
                                     "velocidade": "padrao"}}}]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["arquivamento"] = {
        "classe": "fria"}
    assert any("dentro de cada região" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["regioes"][0][
        "arquivamento"] = {"classe": "gelada"}
    assert any("arquivamento" in p
               for p in validar_projetos({"loja": copia}))

    def pasta(nome, arquivos):
        caminho = tmp_path / nome
        caminho.mkdir()
        for arquivo, conteudo in arquivos.items():
            (caminho / arquivo).write_text(conteudo,
                                           encoding="utf-8")
        return caminho

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa112", "bucket-us112",
                       "bucket-eu112"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa112/lake/loja")
        primario["regiao"] = "sa-east-1"
        us = destino_nuvem("s3://bucket-us112/lake/loja")
        us["regiao"] = "us-east-1"
        eu = destino_nuvem("s3://bucket-eu112/lake/loja")
        eu["regiao"] = "eu-west-1"
        arq_sa = {"classe": "fria"}
        publicar_na_nuvem({"gold": pasta("sa", {
            "comum.txt": "versao SA", "so_sa.txt": "só SA"})},
            primario, arquivamento=arq_sa)
        # US escreveu outra versão quente; EU tem o mesmo conteúdo,
        # mas quente onde a região declara fria (convergido errado)
        publicar_na_nuvem({"gold": pasta("us", {
            "comum.txt": "versao US"})}, us)
        publicar_na_nuvem({"gold": pasta("eu", {
            "comum.txt": "versao SA", "so_sa.txt": "só SA"})}, eu)
        # sem declarar a classe dos lados: reprova antes de copiar
        with pytest.raises(ErroNuvem, match="arquivamento"):
            sincronizar_bidirecional(primario, us,
                                     resolucao="primario_vence")
        regioes = [
            {"regiao": "us-east-1",
             "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": None, "destino": us,
             "arquivamento": {"classe": "infrequente"}},
            {"regiao": "eu-west-1",
             "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": None, "destino": eu,
             "arquivamento": {"classe": "fria"}}]
        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="primario_vence",
            arquivamento=arq_sa)
        assert [e["estado"] for e in estados] == ["sincronizada"] * 2
        assert all(e["arquivamento_preservado"] for e in estados)
        esperado = {"bucket-sa112": (primario, "fria", "GLACIER_IR"),
                    "bucket-us112": (us, "infrequente",
                                     "STANDARD_IA"),
                    "bucket-eu112": (eu, "fria", "GLACIER_IR")}
        for bucket, (destino, classe, provedor) in esperado.items():
            manifesto = ler_manifesto(destino)
            assert manifesto["arquivamento"]["classe"] == classe
            for relativo, entrada in manifesto["arquivos"].items():
                cabeca = s3.head_object(Bucket=bucket,
                                        Key=entrada["chave"])
                assert cabeca.get("StorageClass") == provedor, \
                    (bucket, relativo, cabeca.get("StorageClass"))
            # manifesto fica quente: ponteiro legível
            cabeca = s3.head_object(
                Bucket=bucket, Key="lake/loja/_manifesto.json")
            assert cabeca.get("StorageClass") in (None, "STANDARD")
        # perdedor preservado na classe da região
        man_us = ler_manifesto(us)
        for item in man_us["sincronizacao"]["conflitos_resolvidos"]:
            cabeca = s3.head_object(Bucket="bucket-us112",
                                    Key=item["chave"])
            assert cabeca.get("StorageClass") == "STANDARD_IA"
        # de novo: convergido de verdade, nada copia
        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="manual",
            arquivamento=arq_sa)
        assert all(e["estado"] == "sincronizada"
                   and not e["copiados"] for e in estados)
        # primário arquiva em Glacier: sincronizar pede restauração
        # e para nomeando, sem trocar o manifesto da região
        arq_arquivo = {"classe": "arquivo",
                       "restauracao": {"dias": 7,
                                       "velocidade": "padrao"}}
        publicar_na_nuvem({"gold": pasta("sa2", {
            "comum.txt": "versao SA arquivada",
            "so_sa.txt": "só SA"})}, primario,
            arquivamento=arq_arquivo)
        versao_us = ler_manifesto(us)["versao"]
        with pytest.raises(ErroNuvem, match="restauração"):
            sincronizar_bidirecional(
                primario, us, resolucao="primario_vence",
                arquivamento_primario=arq_arquivo,
                arquivamento_secundario={"classe": "infrequente"})
        assert ler_manifesto(us)["versao"] == versao_us
        # restauração pronta (moto conclui na hora): converge
        resultado = sincronizar_bidirecional(
            primario, us, resolucao="primario_vence",
            arquivamento_primario=arq_arquivo,
            arquivamento_secundario={"classe": "infrequente"})
        assert resultado["estado"] == "sincronizada"
        assert ler_manifesto(us)["arquivamento"] == {
            "classe": "infrequente"}
        assert ler_manifesto(primario)["arquivamento"]["classe"] \
            == "arquivo"


# --- Rodada 113: graça Ed25519 com arquivamento do manifesto antigo ----

def test_rodada113_graca_ed25519_arquivamento_manifesto_antigo(
        tmp_path, monkeypatch):
    # Antes, manifesto antigo movido para Glacier pelo lifecycle
    # derrubava publicar/restaurar com InvalidObjectState cru, sem
    # pedir restauração e sem chegar à conferência de graça; e o
    # time-travel re-assinava o manifesto novo sem conferir a
    # graça (fora dela, assinava com par vencido).
    import json
    from datetime import date

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver, verificar)
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.time_travel import (ErroTimeTravel,
                                       restaurar_versao)

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS113_PRIVADA", privada)
    monkeypatch.setenv("ASS113_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS113_PRIVADA",
           "chave_publica_env": "ASS113_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 30}}
    arq = {"classe": "arquivo",
           "restauracao": {"dias": 7, "velocidade": "padrao"}}
    projeto = _projeto_base()
    projeto["retencao"] = {"versoes_nuvem": 5, "time_travel": {
        "permitido": True, "exigir_motivo": True}}
    projeto["nuvem"] = {"assinatura": cfg, "arquivamento": arq}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto um", encoding="utf-8")
    controle = tmp_path / "controle"
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-113")
        destino = destino_nuvem("s3://bucket-113/lake/loja")
        v1 = publicar_na_nuvem({"gold": pasta}, destino,
                               arquivamento=arq,
                               assinatura=cfg)["versao"]
        (pasta / "a.txt").write_text("foto dois", encoding="utf-8")
        v2 = publicar_na_nuvem({"gold": pasta}, destino,
                               arquivamento=arq,
                               assinatura=cfg)["versao"]
        assert ler_manifesto(destino)["anterior"] == v1
        # lifecycle move o manifesto antigo para Glacier: publicar
        # pede restauração e para nomeando (não erro cru, não
        # trata como ausente e republica por cima da história)
        corpo = s3.get_object(
            Bucket="bucket-113",
            Key="lake/loja/_manifesto.json")["Body"].read()
        s3.put_object(Bucket="bucket-113",
                      Key="lake/loja/_manifesto.json", Body=corpo,
                      StorageClass="GLACIER")
        with pytest.raises(ErroNuvem, match="manifesto.*arquivado"):
            publicar_na_nuvem({"gold": pasta}, destino,
                              arquivamento=arq, assinatura=cfg)
        # restauração pronta (moto conclui): manifesto antigo
        # verifica e a publicação segue
        manifesto = ler_manifesto(destino)
        assert manifesto["versao"] == v2
        assert verificar(manifesto, resolver(cfg, "teste")) == \
            "valida"
        # time-travel para a foto arquivada: pede restauração de
        # todos e para sem trocar o ponteiro
        with pytest.raises(ErroTimeTravel, match="restauração"):
            restaurar_versao("loja", projeto, destino, v1,
                             "carga errada", controle)
        assert ler_manifesto(destino)["versao"] == v2
        resultado = restaurar_versao("loja", projeto, destino, v1,
                                     "carga errada", controle)
        assert resultado["versao_restaurada"] == v1
        assert ler_manifesto(destino)["versao"] == v1
        # manifesto vigente envelhecido fora da graça: restaurar
        # (re-assina) para nomeando a graça, sem trocar nada
        manifesto = ler_manifesto(destino)
        antigo = assinar(
            {k: v for k, v in manifesto.items()
             if k != "assinatura"},
            resolver(cfg, "teste", agora=date(2026, 1, 1)))
        s3.put_object(Bucket="bucket-113",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(antigo).encode("utf-8"))
        with pytest.raises(ErroTimeTravel, match="graça"):
            restaurar_versao("loja", projeto, destino, v2,
                             "voltar de novo", controle)
        assert ler_manifesto(destino)["versao"] == v1
        assert verificar(ler_manifesto(destino),
                         resolver(cfg, "teste")) == "valida"


# --- Rodada 114: composto noturno cruzando trimestre/ano letivo --------

def test_rodada114_composto_noturno_trimestre_ano_letivo(tmp_path):
    # Antes, QTD/YTD civis filtravam pela data civil: madrugada de
    # 01/04 do turno começado em 31/03 caía no trimestre novo (e
    # 01/01 no ano novo); MTD/YTD fiscal já tinham a variante
    # operacional, QTD/YTD não. Ano letivo idem na virada do ciclo.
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
            "tipo": "ano_letivo", "inicio": "04-01",
            "periodos": [{"nome": "primeiro_semestre",
                          "inicio": "04-01"},
                         {"nome": "segundo_semestre",
                          "inicio": "10-01"}]},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}}}}
    assert validar_projetos({"loja": projeto}) == []

    # 31/03 23:30 + madrugada de 01/04 02:30: trimestre novo e ano
    # letivo novo na data civil, mesmo turno na operacional
    datas = pd.to_datetime(["2026-03-31", "2026-04-01"])
    calendario, _ = construir_calendario(
        datas, [], operacional=op_decl(projeto),
        turnos=turnos_declarados(projeto))
    por_data = calendario.set_index("data")
    assert por_data.loc["2026-03-31", "trimestre"] != \
        por_data.loc["2026-04-01", "trimestre"]
    assert por_data.loc["2026-03-31", "ano_operacional"] != \
        por_data.loc["2026-04-01", "ano_operacional"]
    fato = pd.DataFrame({
        "id": [1, 2], "data": datas,
        "hora_registro": ["23:30", "02:30"], "valor": [100.0, 50.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-03-31")] * 2

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": fato["data"], "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos,
                               calendario)
    por_nome = {m["nome"]: m for m in catalogo["medidas"]}
    for trecho, funcao in (("no trimestre (QTD data operacional)",
                            "DATESQTD"),
                           ("no ano (YTD data operacional)",
                            "DATESYTD")):
        medidas = [m for n, m in por_nome.items() if trecho in n]
        assert medidas, sorted(por_nome)
        for medida in medidas:
            assert funcao in medida["dax"]
            assert "TREATAS" in medida["dax"]
            assert "data_operacional" in medida["dax"]
            assert "REMOVEFILTERS" in medida["dax"]
            assert "turno" in medida["responde"]
    # QTD/YTD civis avisam da madrugada na virada
    for fim in ("no trimestre (QTD)", "no ano (YTD)"):
        civis = [m for n, m in por_nome.items() if n.endswith(fim)]
        assert civis and all("data operacional" in m["armadilha"]
                             for m in civis)
    # ano letivo: acumulado operacional existe e o civil avisa
    letivo_op = [m for n, m in por_nome.items()
                 if "ano letivo" in n
                 and "(data operacional)" in n]
    assert letivo_op, sorted(por_nome)
    letivo_civil = [m for n, m in por_nome.items()
                    if n.endswith("acumulado ano letivo")]
    assert letivo_civil and all(
        "data operacional" in m["armadilha"]
        for m in letivo_civil)
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada" in texto and "trimestre/ano civil" in texto
    assert "ano operacional/letivo" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "QTD data operacional" in dax
    assert "YTD data operacional" in dax


# --- Rodada 115: bateria de confirmação 10 -----------------------------

def test_rodada115_bateria_superficies_111_114_com_lgpd(
        tmp_path, monkeypatch):
    # Sonda combinada das superfícies 111-114 com LGPD no mesmo
    # projeto: bookmark/paginado sobre coluna restrita reprovando,
    # bidirecional com arquivamento por região e assinatura
    # Ed25519 com graça, manifesto arquivado restaurado e QTD
    # operacional — sem dado pessoal nem chave privada em
    # guia/manifesto.
    import copy
    import json

    import boto3
    import pandas as pd
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import gerar_par_chaves
    from motor_lake.bookmarks import montar_bookmarks, renderizar_md
    from motor_lake.dicionario_dax import montar_catalogo
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.turnos import aplicar_no_fato, turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "medidas_ocultas": ["Custo total"]}}}
    projeto["modelo"]["bookmarks"] = {"sul": {
        "pagina": "Visão geral",
        "filtros": {"dim_regiao.regiao": ["Sul"]}}}
    projeto["modelo"]["relatorio_paginado"] = {"lista": {
        "campos": ["dim_regiao.regiao", "fato_vendas.valor"]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["modelo"]["relatorio_paginado"]["lista"]["campos"] = [
        "dim_regiao.regiao", "fato_vendas.custo"]
    assert any("Custo total" in p
               for p in validar_projetos({"loja": copia}))
    texto_bk = renderizar_md(montar_bookmarks("loja", projeto))
    assert "Maria Exemplo" not in texto_bk

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS115_PRIVADA", privada)
    monkeypatch.setenv("ASS115_PUBLICA", publica)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS115_PRIVADA",
           "chave_publica_env": "ASS115_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 30}}
    arq_sa = {"classe": "arquivo",
              "restauracao": {"dias": 7, "velocidade": "padrao"}}
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto SA", encoding="utf-8")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa115", "bucket-us115"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa115/lake/loja")
        us = destino_nuvem("s3://bucket-us115/lake/loja")
        publicar_na_nuvem({"gold": pasta}, primario,
                          arquivamento=arq_sa, assinatura=cfg)
        (pasta / "a.txt").write_text("foto US", encoding="utf-8")
        publicar_na_nuvem({"gold": pasta}, us, assinatura=cfg)
        # manifesto do primário arquivado pelo lifecycle: a
        # sincronização pede restauração e para nomeando
        corpo = s3.get_object(
            Bucket="bucket-sa115",
            Key="lake/loja/_manifesto.json")["Body"].read()
        s3.put_object(Bucket="bucket-sa115",
                      Key="lake/loja/_manifesto.json", Body=corpo,
                      StorageClass="GLACIER")
        with pytest.raises(Exception, match="arquivado"):
            sincronizar_bidirecional(
                primario, us, resolucao="primario_vence",
                assinatura=cfg, arquivamento_primario=arq_sa,
                arquivamento_secundario={"classe": "infrequente"})
        # restauração pronta + objetos arquivados restaurados:
        # converge na classe de cada região, manifesto quente
        for _ in range(3):
            try:
                resultado = sincronizar_bidirecional(
                    primario, us, resolucao="primario_vence",
                    assinatura=cfg, arquivamento_primario=arq_sa,
                    arquivamento_secundario={
                        "classe": "infrequente"})
                break
            except Exception as erro:
                assert "restaura" in str(erro)
        assert resultado["estado"] == "sincronizada"
        assert resultado["arquivamento_preservado"]
        for destino, classe in ((primario, "arquivo"),
                                (us, "infrequente")):
            manifesto = ler_manifesto(destino)
            assert manifesto["arquivamento"]["classe"] == classe
            despejo = json.dumps(manifesto)
            assert privada not in despejo
            assert "Maria Exemplo" not in despejo

    # QTD operacional na virada do trimestre
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["analise"] = {"turnos": {
        "coluna_hora": "hora_registro",
        "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}}}}
    datas = pd.to_datetime(["2026-03-31", "2026-04-01"])
    calendario, _ = construir_calendario(
        datas, [], turnos=turnos_declarados(projeto))
    fato = pd.DataFrame({
        "id": [1, 2], "data": datas,
        "hora_registro": ["23:30", "02:30"], "valor": [100.0, 50.0]})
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
    assert any("QTD data operacional" in m["nome"]
               for m in catalogo["medidas"])
