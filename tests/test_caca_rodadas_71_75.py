"""Caça a defeitos, rodadas 71-75: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _projeto_base():
    return {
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
                "dimensoes": ["dim_regiao"], "medidas": ["valor"]}}}}


# --- Rodada 71: hierarquias e drillthrough declarados ------------------

def test_rodada71_hierarquia_drillthrough_ordem_guia_e_limite(tmp_path):
    # Antes, modelo.hierarquias/drillthrough eram ignorados em
    # silêncio: nível inexistente/repetido/mascarado e página de
    # detalhe para campo que não existe passavam, nenhum guia saía.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cidade"] = {
        "tipo": "texto"}
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    projeto["modelo"]["dimensoes"]["dim_regiao"]["atributos"] = [
        "regiao", "cidade"]
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "cliente"]
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["modelo"]["hierarquias"] = {
        "geografia": {"descricao": "Região até a cidade",
                      "tabela": "dim_regiao",
                      "niveis": ["regiao",
                                 {"coluna": "cidade",
                                  "rotulo": "Cidade"}]},
        "calendario": {"tabela": "dim_calendario",
                       "niveis": ["ano", "trimestre", "nome_mes",
                                  "data"]}}
    projeto["modelo"]["drillthrough"] = {
        "detalhe_vendas": {
            "descricao": "Linhas por trás do número clicado",
            "campos": ["dim_regiao.regiao",
                       "dim_calendario.ano_mes"],
            "manter_filtros": True}}
    assert validar_projetos({"loja": projeto}) == []

    # cidade homônima sob duas regiões: aviso calculado, sem reprovar
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, 2, -1],
        "regiao": ["Sul", "Sudeste", "Não informado"],
        "cidade": ["Santa Rosa", "Santa Rosa", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2026-01-05", "2026-02-02"]),
        "sk_regiao": [1, 2], "valor": [100.0, 50.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"],
                                        [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Hierarquias e drillthrough" in texto
    assert "geografia" in texto and "detalhe_vendas" in texto
    assert "não fura segurança" in texto
    assert "não muda nenhum total" in texto
    assert "mais de um regiao" in texto  # aviso do homônimo
    arquivo = tmp_path / "loja_hierarquias_drillthrough.md"
    texto_hi = arquivo.read_text(encoding="utf-8")
    assert "1. `regiao`" in texto_hi and "2. `cidade`" in texto_hi
    assert "dim_regiao[regiao]" in texto_hi
    assert "Manter todos os filtros" in texto_hi
    assert "RLS/OLS" in texto_hi
    # DAX oficial coerente: hierarquia/página não viram medida oficial
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "geografia" not in dax and "detalhe_vendas" not in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("não é" in p and "publicado" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"]["geografia"]
        .update(tabela="dim_x")))
    assert any("não está na tabela publicada" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"]["geografia"]
        .update(niveis=["regiao", "bairro"])))
    assert any("nível repetido" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"]["geografia"]
        .update(niveis=["regiao", "regiao"])))
    assert any("2 a 8 níveis" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"]["geografia"]
        .update(niveis=["regiao"])))
    assert any("chave de relacionamento" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"]["geografia"]
        .update(niveis=["regiao", "sk_regiao"])))
    assert any("mascarada" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"].update(
            cliente={"tabela": "fato_vendas",
                     "niveis": ["data", "cliente"]})))
    assert any("é medida" in p for p in problemas(
        lambda c: c["modelo"]["hierarquias"].update(
            valor={"tabela": "fato_vendas",
                   "niveis": ["data", "valor"]})))
    assert any("não está na tabela publicada" in p for p in problemas(
        lambda c: c["modelo"]["drillthrough"]["detalhe_vendas"]
        .update(campos=["dim_regiao.bairro"])))
    assert any("mascarada" in p for p in problemas(
        lambda c: c["modelo"]["drillthrough"]["detalhe_vendas"]
        .update(campos=["fato_vendas.cliente"])))
    assert any("manter_filtros" in p for p in problemas(
        lambda c: c["modelo"]["drillthrough"]["detalhe_vendas"]
        .update(manter_filtros="sim")))
    assert any("campo repetido" in p for p in problemas(
        lambda c: c["modelo"]["drillthrough"]["detalhe_vendas"]
        .update(campos=["dim_regiao.regiao", "dim_regiao.regiao"])))


# --- Rodada 72: lifecycle/arquivamento frio na fonte e no espelho ------

def test_rodada72_arquivamento_frio_restauracao_e_nunca_apagar(tmp_path):
    # Antes, arquivamento na fonte era ignorado (Glacier baixava com
    # erro genérico) e no espelho era campo desconhecido (subia na
    # classe padrão achando que estava frio).
    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import (ErroFonteSistema,
                                          _extrair_nuvem)
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["fontes"] = {"historico": {
        "tipo": "nuvem", "endereco": "s3://bucket72/hist/vendas.csv",
        "arquivamento": {"classe": "arquivo",
                         "restauracao": {"dias": 7,
                                         "velocidade": "padrao"}}}}
    projeto["nuvem"] = {"arquivamento": {"classe": "infrequente"}}
    assert validar_projetos({"loja": projeto}) == []
    for declaracao in ({"classe": "arquivo", "expiracao_dias": 30},
                       {"classe": "arquivo", "apagar_apos_dias": 30},
                       {"classe": "gelo"},
                       {"classe": "frequente",
                        "restauracao": {"dias": 7}},
                       {"classe": "arquivo",
                        "restauracao": {"dias": 0}},
                       {"classe": "arquivo",
                        "restauracao": {"velocidade": "teleporte"}}):
        copia = _projeto_base()
        copia["fontes"] = {"historico": {
            "tipo": "nuvem",
            "endereco": "s3://bucket72/hist/vendas.csv",
            "arquivamento": declaracao}}
        assert validar_projetos({"loja": copia}) != [], declaracao
    copia = _projeto_base()
    copia["nuvem"] = {"arquivamento": {
        "classe": "arquivo", "restauracao": {"dias": 7}}}
    assert validar_projetos({"loja": copia}) != []

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket72")
        s3.put_object(Bucket="bucket72", Key="hist/vendas.csv",
                      Body=b"id,valor\n1,10\n",
                      StorageClass="GLACIER")
        temporario = tmp_path / "foto.csv"
        # sem declarar: erro claro nomeando restauração, sem apagar
        with pytest.raises(ErroFonteSistema, match="restauração"):
            _extrair_nuvem(
                "historico",
                {"tipo": "nuvem",
                 "endereco": "s3://bucket72/hist/vendas.csv"},
                temporario)
        assert s3.head_object(Bucket="bucket72",
                              Key="hist/vendas.csv")["StorageClass"] \
            == "GLACIER"
        # declarado: pede restauração, baixa e registra na linhagem
        extensao, detalhe = _extrair_nuvem(
            "historico", projeto["fontes"]["historico"], temporario)
        assert extensao == ".csv"
        assert temporario.read_bytes() == b"id,valor\n1,10\n"
        assert detalhe["arquivamento"]["classe"] == "arquivo"
        assert detalhe["arquivamento"]["restauracao"]["dias"] == 7
        # classe divergente da declarada não substitui a foto boa
        s3.put_object(Bucket="bucket72", Key="hist/vendas.csv",
                      Body=b"id,valor\n2,20\n")
        with pytest.raises(ErroFonteSistema, match="classe frequente"):
            _extrair_nuvem(
                "historico", projeto["fontes"]["historico"],
                temporario)
        assert temporario.read_bytes() == b"id,valor\n1,10\n"

        # restauração em andamento: erro claro de espera, sem apagar
        class ClienteRestaurando:
            def classe_objeto(self, chave, versao=None):
                return {"classe": "arquivo",
                        "restauracao_em_andamento": True,
                        "restaurado_ate": None}

            def restaurar(self, *a, **k):
                raise AssertionError("já está restaurando")

            def apagar(self, chave):
                raise AssertionError("nunca apagar")

        with pytest.raises(ErroFonteSistema,
                           match="ainda não ficou pronta"):
            _extrair_nuvem(
                "historico", projeto["fontes"]["historico"],
                temporario, cliente=ClienteRestaurando())

        # espelho: foto na classe declarada, manifesto quente
        s3.create_bucket(Bucket="espelho72")
        pasta = tmp_path / "gold"
        pasta.mkdir()
        (pasta / "dados.txt").write_text("foto fria",
                                         encoding="utf-8")
        destino = destino_nuvem("s3://espelho72/lake/loja")
        resultado = publicar_na_nuvem(
            {"gold": pasta}, destino,
            arquivamento={"classe": "infrequente"})
        assert resultado["arquivamento"]["classe"] == "infrequente"
        manifesto = ler_manifesto(destino)
        assert manifesto["arquivamento"]["classe"] == "infrequente"
        assert manifesto["arquivamento"]["manifesto_classe"] == \
            "frequente"
        chave = list(manifesto["arquivos"].values())[0]["chave"]
        assert s3.head_object(Bucket="espelho72", Key=chave)[
            "StorageClass"] == "STANDARD_IA"
        cabeca_manifesto = s3.head_object(
            Bucket="espelho72", Key="lake/loja/_manifesto.json")
        assert cabeca_manifesto.get("StorageClass") in (
            None, "STANDARD")
        # classe de arquivo no espelho: avisa que ler pede restauração
        resultado2 = publicar_na_nuvem(
            {"gold": pasta}, destino,
            arquivamento={"classe": "arquivo"})
        assert "restaurar" in resultado2["arquivamento"]["aviso"]
        assert "nada" in resultado2["arquivamento"]["aviso"]
        manifesto2 = ler_manifesto(destino)
        chave2 = list(manifesto2["arquivos"].values())[0]["chave"]
        assert s3.head_object(Bucket="espelho72", Key=chave2)[
            "StorageClass"] == "GLACIER"


# --- Rodada 73: vacuum de versões antigas do lake -----------------------

def test_rodada73_vacuum_rollback_auditoria_e_dado_pessoal(tmp_path):
    # Antes, retencao.vacuum era campo desconhecido: versão antiga
    # ficava para sempre ou era apagada na mão/sem idade mínima,
    # correndo o risco de apagar o rollback.
    import json
    from datetime import datetime, timezone

    import boto3
    from moto import mock_aws

    from motor_lake.nuvem import destino_nuvem, publicar_na_nuvem
    from motor_lake.vacuum import aplicar_vacuum
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["retencao"] = {"vacuum": {"manter_versoes": 3,
                                      "idade_minima_dias": 30,
                                      "simulacao": False}}
    assert validar_projetos({"loja": projeto}) == []
    for retencao in ({"vacuum": {"manter_versoes": 1}},
                     {"vacuum": {"idade_minima_dias": -1}},
                     {"vacuum": {"simulacao": "sim"}},
                     {"vacuum": {"apagar_rollback": True}},
                     {"versoes_nuvem": 2,
                      "vacuum": {"manter_versoes": 3}}):
        copia = _projeto_base()
        copia["retencao"] = retencao
        assert validar_projetos({"loja": copia}) != [], retencao

    agora = datetime(2026, 12, 12, tzinfo=timezone.utc).timestamp()
    vigente = "20261210T120000000000-aaaaaaaa"
    rollback = "20261209T120000000000-bbbbbbbb"
    jovem = "20261208T120000000000-cccccccc"
    velha = "20260101T120000000000-dddddddd"
    velha_retida = "20251201T120000000000-eeeeeeee"
    concorrente = "20261211T120000000000-ffffffff"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="vacuum73",
                         ObjectLockEnabledForBucket=True)
        base = "lake/loja"
        for versao in (vigente, rollback, jovem, velha,
                       velha_retida, concorrente):
            s3.put_object(
                Bucket="vacuum73",
                Key=f"{base}/versoes/{versao}/gold/dados.txt",
                Body=f"foto {versao}".encode())
        # nome de arquivo com dado pessoal na versão velha: a
        # auditoria não pode carregar esse nome
        s3.put_object(
            Bucket="vacuum73",
            Key=f"{base}/versoes/{velha}/gold/Maria_Silva.txt",
            Body=b"dado pessoal")
        s3.put_object(
            Bucket="vacuum73",
            Key=f"{base}/versoes/{velha_retida}/gold/dados.txt",
            Body=b"retido", ObjectLockLegalHoldStatus="ON")
        s3.put_object(
            Bucket="vacuum73", Key=f"{base}/_manifesto.json",
            Body=json.dumps({"versao_formato": 1, "versao": vigente,
                             "arquivos": {}}).encode())
        destino = destino_nuvem("s3://vacuum73/lake/loja")
        controle = tmp_path / "5_controle"

        # simulação: audita o que apagaria, não apaga nada
        projeto_sim = _projeto_base()
        projeto_sim["retencao"] = {"vacuum": {
            "manter_versoes": 3, "idade_minima_dias": 30,
            "simulacao": True}}
        registro = aplicar_vacuum("loja", projeto_sim, destino,
                                  controle, agora=agora)
        assert registro["vacuum"]["versoes_apagadas"] == [velha]
        assert registro["vacuum"]["arquivos_que_apagaria"] == 2
        assert s3.head_object(
            Bucket="vacuum73",
            Key=f"{base}/versoes/{velha}/gold/dados.txt")

        # vacuum de verdade: vigente/rollback/jovem/concorrente e
        # retida legalmente ficam; só a velha além do manter sai
        registro = aplicar_vacuum("loja", projeto, destino, controle,
                                  agora=agora)
        vacuum = registro["vacuum"]
        assert vacuum["versao_vigente"] == vigente
        assert vacuum["versao_rollback"] == rollback
        assert vacuum["versoes_apagadas"] == [velha]
        assert velha_retida in vacuum["versoes_retidas_legalmente"]
        assert concorrente in \
            vacuum["versoes_mantidas_concorrentes"]
        for versao in (vigente, rollback, jovem, velha_retida,
                       concorrente):
            assert s3.head_object(
                Bucket="vacuum73",
                Key=f"{base}/versoes/{versao}/gold/dados.txt")
        chaves = [o["Key"] for o in s3.list_objects_v2(
            Bucket="vacuum73", Prefix=f"{base}/versoes/{velha}/")
            .get("Contents") or []]
        assert chaves == []
        # auditoria: regra e versões, sem nome de arquivo/dado pessoal
        auditoria = (controle / "limpeza.jsonl").read_text(
            encoding="utf-8")
        assert "Maria_Silva" not in auditoria
        assert "dado pessoal" not in auditoria
        assert velha in auditoria and rollback in auditoria

        # manifesto ilegível: vacuum não apaga nada
        s3.put_object(Bucket="vacuum73",
                      Key=f"{base}/_manifesto.json", Body=b"quebrado")
        registro = aplicar_vacuum("loja", projeto, destino, controle,
                                  agora=agora)
        assert "não apagou nada" in registro["vacuum"]["aviso"]
        assert s3.head_object(
            Bucket="vacuum73",
            Key=f"{base}/versoes/{rollback}/gold/dados.txt")

        # limpeza da publicação respeita idade mínima do vacuum:
        # versão além da retenção mas jovem fica, nomeada
        s3.create_bucket(Bucket="vacuum73b")
        pasta = tmp_path / "gold"
        pasta.mkdir()
        destino_b = destino_nuvem("s3://vacuum73b/lake/loja")
        for i in range(3):
            (pasta / "dados.txt").write_text(f"foto {i}",
                                             encoding="utf-8")
            resultado = publicar_na_nuvem(
                {"gold": pasta}, destino_b, manter_versoes=2,
                vacuum={"manter_versoes": 2,
                        "idade_minima_dias": 30,
                        "simulacao": False},
                tentativas=1, dormir=lambda _: None)
        limpeza = resultado["limpeza"]
        assert limpeza["versoes_apagadas"] == []
        assert len(limpeza["versoes_mantidas_idade_minima"]) == 1


# --- Rodada 74: ano letivo/safra/calendário operacional -----------------

def test_rodada74_safra_ano_letivo_periodo_proprio_e_dax(tmp_path):
    # Antes, analise.calendario_operacional era ignorado: safra de
    # setembro comparava por mês civil, misturando fases do ciclo.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["analise"] = {"calendario_operacional": {
        "tipo": "safra", "nome": "Safra", "inicio": "09-01",
        "periodos": [
            {"nome": "plantio", "inicio": "09-01"},
            {"nome": "desenvolvimento", "inicio": "11-01"},
            {"nome": "colheita", "inicio": "02-01"},
            {"nome": "entressafra", "inicio": "06-01"}]}}
    assert validar_projetos({"loja": projeto}) == []
    cfg = projeto["analise"]["calendario_operacional"]

    calendario, _ = construir_calendario(
        pd.to_datetime(["2025-09-01", "2026-08-31"]), [],
        operacional=cfg)
    por_data = calendario.set_index("data")
    inicio = por_data.loc["2025-09-01"]
    assert inicio["ano_operacional"] == 2025
    assert inicio["rotulo_ano_operacional"] == "2025/26"
    assert inicio["periodo_operacional"] == "plantio"
    assert inicio["dia_no_ano_operacional"] == 1
    assert por_data.loc["2026-01-31", "periodo_operacional"] == \
        "desenvolvimento"
    assert por_data.loc["2026-02-01", "periodo_operacional"] == \
        "colheita"
    assert por_data.loc["2026-02-01",
                        "rotulo_periodo_operacional"] == \
        "2025/26-colheita"
    fim = por_data.loc["2026-08-31"]
    assert fim["periodo_operacional"] == "entressafra"
    assert fim["ano_operacional"] == 2025
    assert fim["dia_no_ano_operacional"] == 365
    assert por_data.loc["2026-09-01", "ano_operacional"] == 2026
    assert por_data.loc["2026-09-01",
                        "rotulo_ano_operacional"] == "2026/27"

    # ano letivo começando em fevereiro, bimestres
    letivo = {"tipo": "ano_letivo", "inicio": "02-01", "periodos": [
        {"nome": "1o_bimestre", "inicio": "02-01"},
        {"nome": "2o_bimestre", "inicio": "04-01"},
        {"nome": "3o_bimestre", "inicio": "08-01"},
        {"nome": "4o_bimestre", "inicio": "10-01"}]}
    calendario_l, _ = construir_calendario(
        pd.to_datetime(["2026-02-01", "2027-01-31"]), [],
        operacional=letivo)
    por_data_l = calendario_l.set_index("data")
    assert por_data_l.loc["2026-12-15", "periodo_operacional"] == \
        "4o_bimestre"
    assert por_data_l.loc["2027-01-15", "ano_operacional"] == 2026
    assert por_data_l.loc["2027-01-15",
                          "rotulo_ano_operacional"] == "2026/27"

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2025-10-05", "2026-03-02"]),
        "sk_regiao": [1, 1], "valor": [100.0, 50.0]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Calendário operacional — Safra" in texto
    assert "não é mês civil" in texto
    assert "plantio" in texto and "colheita" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "mesmo período de safra ano anterior" in dax
    assert "ano_operacional" in dax
    assert "dia_no_ano_operacional" in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["analise"]["calendario_operacional"])
        return validar_projetos({"loja": copia})

    assert any("tipo" in p for p in problemas(
        lambda c: c.update(tipo="trimestre")))
    assert any("inicio" in p for p in problemas(
        lambda c: c.update(inicio="02-29")))
    assert any("primeiro período" in p for p in problemas(
        lambda c: c["periodos"][0].update(inicio="09-15")))
    assert any("ordem do ciclo" in p for p in problemas(
        lambda c: c.update(periodos=list(reversed(c["periodos"])))))
    assert any("repetido" in p for p in problemas(
        lambda c: c["periodos"][1].update(nome="plantio")))
    assert any("2 a 24 períodos" in p for p in problemas(
        lambda c: c.update(periodos=c["periodos"][:1])))
    assert any("campo desconhecido" in p for p in problemas(
        lambda c: c.update(ferias="julho")))


# --- Rodada 75: bateria de confirmação 6 --------------------------------
# Frentes duras repetidas inteiras fora da suíte (ataque combinado
# 23, LGPD 13, invariantes 16, concorrência 27 — arquivos das
# rodadas 11-30; registro em rodadas-caca-defeitos.md) + sonda
# combinada das superfícies 71-74 com LGPD no mesmo projeto.

def test_rodada75_sonda_combinada_71_74_com_lgpd(tmp_path):
    import copy
    import json

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)
    from motor_lake.vacuum import aplicar_vacuum
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cidade"] = {
        "tipo": "texto"}
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    projeto["modelo"]["dimensoes"]["dim_regiao"]["atributos"] = [
        "regiao", "cidade"]
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "cliente"]
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["modelo"]["hierarquias"] = {"geografia": {
        "tabela": "dim_regiao", "niveis": ["regiao", "cidade"]}}
    projeto["modelo"]["drillthrough"] = {"detalhe": {
        "campos": ["dim_regiao.regiao"], "manter_filtros": True}}
    projeto["analise"] = {"calendario_operacional": {
        "tipo": "safra", "inicio": "09-01", "periodos": [
            {"nome": "plantio", "inicio": "09-01"},
            {"nome": "colheita", "inicio": "02-01"}]}}
    projeto["fontes"] = {"historico": {
        "tipo": "nuvem", "endereco": "s3://bucket75/hist/vendas.csv",
        "arquivamento": {"classe": "arquivo",
                         "restauracao": {"dias": 7,
                                         "velocidade": "padrao"}}}}
    projeto["nuvem"] = {"arquivamento": {"classe": "infrequente"}}
    projeto["retencao"] = {"vacuum": {"manter_versoes": 2,
                                      "idade_minima_dias": 30,
                                      "simulacao": True}}
    assert validar_projetos({"loja": projeto}) == []

    # LGPD: coluna mascarada barrada nas superfícies novas
    for mutacao in (
            lambda c: c["modelo"]["hierarquias"].update(
                cliente={"tabela": "fato_vendas",
                         "niveis": ["data", "cliente"]}),
            lambda c: c["modelo"]["drillthrough"]["detalhe"]
            .update(campos=["fato_vendas.cliente"]),
            lambda c: c["nuvem"]["arquivamento"]
            .update(expiracao_dias=30),
            lambda c: c["retencao"]["vacuum"]
            .update(apagar_rollback=True)):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        assert validar_projetos({"loja": copia}) != []

    calendario, _ = construir_calendario(
        pd.to_datetime(["2025-09-01", "2026-03-31"]), [],
        operacional=projeto["analise"]["calendario_operacional"])
    assert "periodo_operacional" in calendario.columns
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"],
        "cidade": ["Curitiba", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2025-10-05", "2026-03-02"]),
        "sk_regiao": [1, 1], "valor": [100.0, 50.0]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    textos = {p.name: p.read_text(encoding="utf-8")
              for p in tmp_path.iterdir() if p.is_file()}
    junto = "\n".join(textos.values())
    for marcador in ("Hierarquias e drillthrough",
                     "não fura segurança",
                     "Calendário operacional — Safra",
                     "não é mês civil",
                     "mesmo período de safra ano anterior"):
        assert marcador in junto, marcador
    assert "Maria Silva" not in junto

    # espelho frio + vacuum em simulação no mesmo projeto, sem
    # dado pessoal em manifesto/auditoria
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "guia.md").write_text(textos["loja_guia_power_bi.md"],
                                   encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="espelho75")
        destino = destino_nuvem("s3://espelho75/lake/loja")
        for i in range(3):
            (pasta / "guia.md").write_text(f"foto {i}",
                                           encoding="utf-8")
            resultado = publicar_na_nuvem(
                {"gold": pasta}, destino,
                arquivamento=projeto["nuvem"]["arquivamento"],
                vacuum=projeto["retencao"]["vacuum"],
                tentativas=1, dormir=lambda _: None)
        assert resultado["arquivamento"]["classe"] == "infrequente"
        assert resultado["limpeza"]["vacuum"]["simulacao"] is True
        manifesto = ler_manifesto(destino)
        assert manifesto["arquivamento"]["manifesto_classe"] == \
            "frequente"
        bruto = s3.get_object(
            Bucket="espelho75",
            Key="lake/loja/_manifesto.json")["Body"].read().decode()
        assert "Maria Silva" not in bruto
        registro = aplicar_vacuum("loja", projeto, destino,
                                  tmp_path / "5_controle")
        assert registro["vacuum"]["simulacao"] is True
        auditoria = (tmp_path / "5_controle" / "limpeza.jsonl") \
            .read_text(encoding="utf-8")
        assert "Maria Silva" not in auditoria
        assert json.loads(auditoria.splitlines()[-1])["projeto"] == \
            "loja"
