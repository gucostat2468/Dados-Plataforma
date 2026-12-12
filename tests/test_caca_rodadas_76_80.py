"""Caça a defeitos, rodadas 76-80: regressões de cada frente."""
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


# --- Rodada 76: bookmarks e relatório paginado declarados --------------

def test_rodada76_bookmark_paginado_estado_guia_e_limite(tmp_path):
    # Antes, modelo.bookmarks/relatorio_paginado eram ignorados em
    # silêncio: filtro em campo inexistente/mascarado, página vazia
    # e parâmetro com padrão de outro tipo passavam, nenhum guia saía.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "cliente"]
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["modelo"]["bookmarks"] = {
        "sul_2026": {"descricao": "Visão do Sul em 2026",
                     "pagina": "Visão geral",
                     "filtros": {"dim_regiao.regiao": ["Sul"],
                                 "dim_calendario.ano": [2026]},
                     "capturar_dados": True,
                     "capturar_exibicao": True,
                     "pagina_atual": True},
        "norte_futuro": {"pagina": "Visão geral",
                         "filtros": {"dim_regiao.regiao": ["Norte"]}}}
    projeto["modelo"]["relatorio_paginado"] = {
        "vendas_por_regiao": {
            "descricao": "Lista impressa para a reunião",
            "parametros": {
                "regiao": {"tipo": "texto", "padrao": "Sul",
                           "campo": "dim_regiao.regiao"},
                "ano": {"tipo": "inteiro", "padrao": 2026}},
            "campos": ["dim_regiao.regiao",
                       "dim_calendario.ano_mes",
                       "fato_vendas.valor"],
            "agrupar_por": ["dim_regiao.regiao"]}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "valor": [100.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"],
                                        [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Bookmarks e relatório paginado" in texto
    assert "sul_2026" in texto and "vendas_por_regiao" in texto
    assert "não é segurança" in texto
    # valor ausente nesta foto avisa (bookmark abriria vazio)
    assert "não aparecem nesta foto" in texto
    arquivo = tmp_path / "loja_bookmarks_paginado.md"
    texto_bk = arquivo.read_text(encoding="utf-8")
    assert "dim_regiao[regiao]" in texto_bk
    assert "Capturar dados" in texto_bk
    assert "Parâmetro `regiao`" in texto_bk
    assert "Agrupar por" in texto_bk
    assert "RLS/OLS" in texto_bk
    # DAX oficial coerente: bookmark/paginado não viram medida
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "sul_2026" not in dax and "vendas_por_regiao" not in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("não está na tabela publicada" in p for p in problemas(
        lambda c: c["modelo"]["bookmarks"]["sul_2026"].update(
            filtros={"dim_regiao.bairro": ["Sul"]})))
    assert any("mascarada" in p for p in problemas(
        lambda c: c["modelo"]["bookmarks"]["sul_2026"].update(
            filtros={"fato_vendas.cliente": ["Maria"]})))
    assert any("sem página" in p for p in problemas(
        lambda c: c["modelo"]["bookmarks"]["sul_2026"].update(
            pagina="")))
    assert any("não guardaria os filtros" in p for p in problemas(
        lambda c: c["modelo"]["bookmarks"]["sul_2026"].update(
            capturar_dados=False)))
    assert any("valor de filtro repetido" in p for p in problemas(
        lambda c: c["modelo"]["bookmarks"]["sul_2026"].update(
            filtros={"dim_regiao.regiao": ["Sul", "Sul"]})))
    assert any("campo desconhecido" in p for p in problemas(
        lambda c: c["modelo"]["bookmarks"]["sul_2026"].update(
            filtro={"dim_regiao.regiao": ["Sul"]})))
    assert any("não é do tipo declarado" in p for p in problemas(
        lambda c: c["modelo"]["relatorio_paginado"]
        ["vendas_por_regiao"]["parametros"]["ano"].update(
            padrao="2026")))
    assert any("não está em campos" in p for p in problemas(
        lambda c: c["modelo"]["relatorio_paginado"]
        ["vendas_por_regiao"].update(
            agrupar_por=["dim_calendario.ano"])))
    assert any("mascarada" in p for p in problemas(
        lambda c: c["modelo"]["relatorio_paginado"]
        ["vendas_por_regiao"].update(
            campos=["fato_vendas.cliente"])))
    assert any("campo repetido" in p for p in problemas(
        lambda c: c["modelo"]["relatorio_paginado"]
        ["vendas_por_regiao"].update(
            campos=["dim_regiao.regiao", "dim_regiao.regiao"])))


# --- Rodada 77: replicação entre regiões declarada ---------------------

def test_rodada77_replicacao_regioes_atraso_falha_parcial_manifesto(
        tmp_path):
    # Antes, nuvem.regiao/replicacao_regioes eram campo desconhecido:
    # a cópia na outra região não existia, atraso ninguém media e
    # falha parcial não tinha onde ser nomeada.
    import copy
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto,
                                  publicar_com_regioes)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {
        "regiao": "sa-east-1",
        "replicacao_regioes": [
            {"regiao": "us-east-1",
             "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": 30},
            {"regiao": "eu-west-1",
             "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": 60}]}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("mesma região" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_regioes"][0].update(
            regiao="sa-east-1")))
    assert any("região repetida" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_regioes"][1].update(
            regiao="us-east-1")))
    assert any("variável" in p and "repetida" in p
               for p in problemas(
                   lambda c: c["nuvem"]["replicacao_regioes"][1]
                   .update(destino_env="DATALAKE_NUVEM_US")))
    assert any("atraso_maximo_minutos" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_regioes"][0].update(
            atraso_maximo_minutos=0)))
    assert any("campo desconhecido" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_regioes"][0].update(
            apagar_origem=True)))
    assert any("não os dois" in p for p in problemas(
        lambda c: c["nuvem"].update(
            replicacao={"destino_env": "DATALAKE_NUVEM_REPLICA"})))

    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "dados.txt").write_text("foto um", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa", "bucket-us", "bucket-eu"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa/lake/loja")
        primario["regiao"] = "sa-east-1"
        destino_us = destino_nuvem("s3://bucket-us/lake/loja")
        destino_us["regiao"] = "us-east-1"
        destino_eu = destino_nuvem("s3://bucket-eu/lake/loja")
        destino_eu["regiao"] = "eu-west-1"
        regioes = [
            {"regiao": "us-east-1", "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": 30, "destino": destino_us},
            {"regiao": "eu-west-1", "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": 60, "destino": destino_eu}]

        # réplica no destino do primário reprova antes de publicar
        with pytest.raises(ErroNuvem, match="mesmo do espelho"):
            publicar_com_regioes(
                {"gold": pasta}, primario,
                [{**regioes[0], "destino": primario}])
        assert ler_manifesto(primario) is None

        resultado = publicar_com_regioes({"gold": pasta}, primario,
                                         regioes)
        estados = {e["regiao"]: e
                   for e in resultado["replicacao_regioes"]}
        assert estados["us-east-1"]["estado"] == "replicada"
        assert estados["eu-west-1"]["estado"] == "replicada"
        assert estados["us-east-1"]["atraso_segundos"] >= 0
        manifesto_us = ler_manifesto(destino_us)
        assert manifesto_us["replicacao"]["regiao"] == "us-east-1"
        assert manifesto_us["replicacao"]["regiao_origem"] == \
            "sa-east-1"
        assert manifesto_us["replicacao"]["versao_origem"] == \
            resultado["versao"]
        chave = list(manifesto_us["arquivos"].values())[0]["chave"]
        assert s3.get_object(Bucket="bucket-us", Key=chave)[
            "Body"].read() == b"foto um"

        # falha parcial numa região + atraso estourado na outra:
        # primário vigente, região quebrada na foto anterior inteira,
        # atrasada nomeada, origem nunca apagada
        class ClienteQuebrado:
            def get_etag(self, chave):
                return None, None

            def put(self, *a, **k):
                raise RuntimeError("região fora do ar")

            def tamanho(self, chave):
                return None

            def listar(self, prefixo):
                return []

            def apagar(self, chave):
                raise AssertionError("nunca apagar na falha parcial")

        (pasta / "dados.txt").write_text("foto dois",
                                         encoding="utf-8")
        tempos = iter([0.0, 4000.0, 4000.0, 4001.0])
        parcial = publicar_com_regioes(
            {"gold": pasta}, primario, regioes,
            clientes_regioes={"eu-west-1": ClienteQuebrado()},
            relogio=lambda: next(tempos),
            tentativas=1, dormir=lambda _: None)
        estados = {e["regiao"]: e
                   for e in parcial["replicacao_regioes"]}
        assert estados["us-east-1"]["estado"] == \
            "replicada_com_atraso"
        assert "acima do atraso máximo" in \
            estados["us-east-1"]["aviso"]
        assert estados["eu-west-1"]["estado"] == "falhou"
        assert "nada da origem foi apagado" in \
            estados["eu-west-1"]["aviso"]
        assert ler_manifesto(primario)["versao"] == \
            parcial["versao"]
        bruto_eu = s3.get_object(
            Bucket="bucket-eu", Key="lake/loja/_manifesto.json")
        manifesto_eu = json.loads(bruto_eu["Body"].read())
        assert manifesto_eu["replicacao"]["versao_origem"] == \
            resultado["versao"]  # continua na foto anterior


# --- Rodada 78: time travel/restauração de versão declarada ------------

def test_rodada78_time_travel_restaura_com_auditoria_sem_perder_vigente(
        tmp_path):
    # Antes, retencao.time_travel era campo desconhecido: voltar a
    # foto era trocar o manifesto na mão, sem conferir a versão alvo,
    # sem auditoria e arriscando perder a vigente na limpeza.
    import copy
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import destino_nuvem, ler_manifesto, \
        publicar_na_nuvem
    from motor_lake.time_travel import (ErroTimeTravel, listar_versoes,
                                        restaurar_versao)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["retencao"] = {"versoes_nuvem": 5, "time_travel": {
        "permitido": True, "exigir_motivo": True,
        "manter_vigente_como_rollback": True}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("nunca perde a vigente" in p for p in problemas(
        lambda c: c["retencao"]["time_travel"].update(
            manter_vigente_como_rollback=False)))
    assert any("nunca apaga" in p for p in problemas(
        lambda c: c["retencao"]["time_travel"].update(
            apagar_vigente=True)))
    assert any("true ou false" in p for p in problemas(
        lambda c: c["retencao"]["time_travel"].update(
            permitido="sim")))

    pasta = tmp_path / "gold"
    pasta.mkdir()
    controle = tmp_path / "5_controle"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-lake")
        destino = destino_nuvem("s3://bucket-lake/lake/loja")
        (pasta / "dados.txt").write_text("foto boa", encoding="utf-8")
        primeira = publicar_na_nuvem({"gold": pasta}, destino,
                                     manter_versoes=5)
        (pasta / "dados.txt").write_text("foto errada",
                                         encoding="utf-8")
        segunda = publicar_na_nuvem({"gold": pasta}, destino,
                                    manter_versoes=5)
        manifesto = ler_manifesto(destino)
        assert manifesto["versao"] == segunda["versao"]
        assert manifesto["anterior"] == primeira["versao"]

        info = listar_versoes(destino)
        assert info["vigente"] == segunda["versao"]
        assert {v["versao"] for v in info["versoes"]} == {
            primeira["versao"], segunda["versao"]}

        # sem declaração, sem motivo, alvo inexistente e alvo igual
        # à vigente reprovam sem tocar no ponteiro
        sem_declaracao = _projeto_base()
        with pytest.raises(ErroTimeTravel, match="não declarada"):
            restaurar_versao("loja", sem_declaracao, destino,
                             primeira["versao"], "carga errada",
                             controle)
        with pytest.raises(ErroTimeTravel, match="motivo"):
            restaurar_versao("loja", projeto, destino,
                             primeira["versao"], "", controle)
        with pytest.raises(ErroTimeTravel, match="não existe"):
            restaurar_versao("loja", projeto, destino,
                             "19990101T000000000000-deadbeef",
                             "carga errada", controle)
        with pytest.raises(ErroTimeTravel, match="já está vigente"):
            restaurar_versao("loja", projeto, destino,
                             segunda["versao"], "carga errada",
                             controle)
        assert ler_manifesto(destino)["versao"] == segunda["versao"]
        assert not (controle / "restauracoes.jsonl").exists()

        resultado = restaurar_versao(
            "loja", projeto, destino, primeira["versao"],
            "carga de ontem veio errada", controle)
        assert resultado["versao_restaurada"] == primeira["versao"]
        assert resultado["versao_anterior"] == segunda["versao"]
        manifesto = ler_manifesto(destino)
        assert manifesto["versao"] == primeira["versao"]
        # vigente nunca se perde: vira rollback nomeado no ponteiro
        assert manifesto["anterior"] == segunda["versao"]
        assert manifesto["restauracao"]["de"] == segunda["versao"]
        chave = list(manifesto["arquivos"].values())[0]["chave"]
        assert s3.get_object(Bucket="bucket-lake", Key=chave)[
            "Body"].read() == b"foto boa"
        # arquivos da foto que estava vigente continuam no espelho
        chaves = [o["Key"] for o in s3.list_objects_v2(
            Bucket="bucket-lake",
            Prefix=f"lake/loja/versoes/{segunda['versao']}/"
        ).get("Contents", [])]
        assert chaves, "vigente apagada na restauração"
        # auditoria antes e depois da troca, com motivo
        linhas = [json.loads(l) for l in
                  (controle / "restauracoes.jsonl")
                  .read_text(encoding="utf-8").splitlines()]
        assert [l["estado"] for l in linhas] == ["iniciada",
                                                 "concluida"]
        assert all(l["motivo"] == "carga de ontem veio errada"
                   for l in linhas)
        assert all(l["versao_vigente"] == segunda["versao"]
                   and l["versao_alvo"] == primeira["versao"]
                   for l in linhas)

        # voltar de novo para a outra foto também funciona (ida e
        # volta sem perder nenhuma das duas)
        volta = restaurar_versao("loja", projeto, destino,
                                 segunda["versao"],
                                 "a foto nova era a certa", controle)
        assert volta["versao_restaurada"] == segunda["versao"]
        assert ler_manifesto(destino)["anterior"] == \
            primeira["versao"]


# --- Rodada 79: feriado móvel por regra nova (data_observada) ----------

def test_rodada79_data_observada_excecao_vigencia_e_dia_util():
    # Antes, feriado fixo observado em dia útil não tinha regra:
    # data_fixa_anual marcava o sábado e a sexta trabalhada contava
    # como dia útil; e typo em campo de regra (deslocamento_dia)
    # era ignorado em silêncio, mudando a data sem avisar.
    import pandas as pd

    from motor_lake.motor import construir_calendario
    from transformacao.eventos import (calcular_ocorrencias,
                                       eh_feriado, verificar)

    evento = {"evento": "Independência observada", "tipo": "feriado",
              "prioridade": 1,
              "regra": {"tipo": "data_observada", "mes": 9, "dia": 7,
                        "quando_sabado": "sexta_anterior",
                        "quando_domingo": "segunda_seguinte"}}
    assert verificar([evento]) == []
    # 07/09/2024 sábado -> sexta 06/09; 2025 domingo -> segunda
    # 08/09; 2026 segunda -> no dia
    assert [i.isoformat() for i, _f in
            calcular_ocorrencias(evento, 2024, 2026)] == [
                "2024-09-06", "2025-09-08", "2026-09-07"]
    # a data civil não vira feriado junto do observado
    from datetime import date
    assert eh_feriado(date(2024, 9, 6), [evento])
    assert not eh_feriado(date(2024, 9, 7), [evento])
    # virada de ano: 01/01/2022 sábado -> sexta 31/12/2021
    ano_novo = {"evento": "Ano Novo observado", "tipo": "feriado",
                "prioridade": 1,
                "regra": {"tipo": "data_observada", "mes": 1,
                          "dia": 1,
                          "quando_sabado": "sexta_anterior",
                          "quando_domingo": "segunda_seguinte"}}
    assert calcular_ocorrencias(ano_novo, 2022, 2023) == [
        (date(2021, 12, 31), date(2021, 12, 31)),
        (date(2023, 1, 2), date(2023, 1, 2))]
    # sábado -> segunda seguinte são +2, domingo -> sexta são -2
    invertido = {**evento, "regra": {
        "tipo": "data_observada", "mes": 9, "dia": 7,
        "quando_sabado": "segunda_seguinte",
        "quando_domingo": "sexta_anterior"}}
    assert [i.isoformat() for i, _f in
            calcular_ocorrencias(invertido, 2024, 2025)] == [
                "2024-09-09", "2025-09-05"]

    # vigência e exceção valem como nas outras regras
    com_vigencia = {**evento, "vigencia": {"de": 2025},
                    "excecoes": {2026: ["2026-09-04", "2026-09-04"]}}
    assert [i.isoformat() for i, _f in
            calcular_ocorrencias(com_vigencia, 2024, 2026)] == [
                "2025-09-08", "2026-09-04"]

    # declarações quebradas reprovam nomeando o campo
    for regra_quebrada in (
            {"tipo": "data_observada", "mes": 9, "dia": 7},
            {"tipo": "data_observada", "mes": 9, "dia": 7,
             "quando_sabado": "manter", "quando_domingo": "manter"},
            {"tipo": "data_observada", "mes": 9, "dia": 7,
             "quando_sabado": "quinta_anterior"},
            {"tipo": "data_observada", "mes": 13, "dia": 7,
             "quando_sabado": "sexta_anterior"},
            {"tipo": "pascoa", "deslocamento_dia": -2},
            {"tipo": "data_fixa_anual", "mes": 9, "diaa": 7}):
        quebrado = {**evento, "regra": regra_quebrada}
        assert verificar([quebrado]) != [], regra_quebrada
    assert any("deslocamento_dia" in p and "desconhecido" in p
               for p in verificar([{**evento, "regra": {
                   "tipo": "pascoa", "deslocamento_dia": -2}}]))
    assert verificar([{**evento, "janelaa": {"dias_antes": 1}}]) != []

    # calendário/DAX dia útil: sexta observada sai do dia útil, o
    # sábado civil não ganha feriado e a segunda seguinte idem
    datas = pd.to_datetime(["2024-09-02", "2025-09-01"])
    calendario, _ponte = construir_calendario(datas, [evento])
    por_data = calendario.set_index(
        calendario["data"].dt.strftime("%Y-%m-%d"))
    assert bool(por_data.loc["2024-09-06", "eh_feriado"])
    assert not bool(por_data.loc["2024-09-06", "dia_util"])
    assert not bool(por_data.loc["2024-09-07", "eh_feriado"])
    assert bool(por_data.loc["2025-09-08", "eh_feriado"])
    assert not bool(por_data.loc["2025-09-08", "dia_util"])
    assert bool(por_data.loc["2024-09-05", "dia_util"])


# --- Rodada 80: bateria final (sonda combinada 76-79 com LGPD) ---------

def test_rodada80_sonda_combinada_superficies_76_79_com_lgpd(tmp_path):
    # Bookmarks/paginado + replicação entre regiões + time travel +
    # data_observada no mesmo projeto com coluna mascarada: barrada
    # nas superfícies novas, sem dado pessoal em guia/arquivos e
    # guia/DAX coerentes.
    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "cliente"]
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["modelo"]["bookmarks"] = {
        "sul": {"pagina": "Visão geral",
                "filtros": {"dim_regiao.regiao": ["Sul"]}}}
    projeto["modelo"]["relatorio_paginado"] = {
        "impressao": {"campos": ["dim_regiao.regiao",
                                 "fato_vendas.valor"],
                      "agrupar_por": ["dim_regiao.regiao"],
                      "parametros": {"regiao": {
                          "tipo": "texto", "padrao": "Sul",
                          "campo": "dim_regiao.regiao"}}}}
    projeto["nuvem"] = {
        "regiao": "sa-east-1",
        "replicacao_regioes": [{
            "regiao": "us-east-1",
            "destino_env": "DATALAKE_NUVEM_US",
            "atraso_maximo_minutos": 30}]}
    projeto["retencao"] = {"versoes_nuvem": 5, "time_travel": {
        "permitido": True, "exigir_motivo": True}}
    evento = {"evento": "Independência observada", "tipo": "feriado",
              "prioridade": 1,
              "regra": {"tipo": "data_observada", "mes": 9, "dia": 7,
                        "quando_sabado": "sexta_anterior",
                        "quando_domingo": "segunda_seguinte"}}
    assert validar_projetos({"loja": projeto}) == []

    # coluna mascarada barrada nas superfícies novas
    import copy
    for mutacao in (
            lambda c: c["modelo"]["bookmarks"]["sul"].update(
                filtros={"fato_vendas.cliente": ["Maria Silva"]}),
            lambda c: c["modelo"]["relatorio_paginado"]["impressao"]
            .update(campos=["fato_vendas.cliente"])):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        assert any("mascarada" in p for p in
                   validar_projetos({"loja": copia}))

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2024-09-02"]),
        "sk_regiao": [1], "valor": [100.0],
        "cliente": ["Maria Silva"]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"],
                                        [evento])
    por_data = calendario.set_index(
        calendario["data"].dt.strftime("%Y-%m-%d"))
    assert bool(por_data.loc["2024-09-06", "eh_feriado"])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    for caminho in tmp_path.iterdir():
        if caminho.is_file():
            texto = caminho.read_text(encoding="utf-8",
                                      errors="ignore")
            assert "Maria Silva" not in texto, caminho.name
    texto_guia = guia.read_text(encoding="utf-8")
    assert "Bookmarks e relatório paginado" in texto_guia
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "dia_util" in dax  # DAX de dia útil segue no catálogo
    assert "sul" not in dax.split("dia_util")[0][-200:]
