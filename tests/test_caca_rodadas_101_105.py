"""Caça a defeitos, rodadas 101-105: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _projeto_base():
    return {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id",
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "data": {"tipo": "data"},
                                   "regiao": {"tipo": "texto"},
                                   "custo": {"tipo": "numero"},
                                   "valor": {"tipo": "numero"}}}},
        "modelo": {
            "dimensoes": {"dim_regiao": {"tabela": "vendas",
                                         "chave": "regiao",
                                         "atributos": ["regiao"]}},
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"], "data": "data",
                "dimensoes": ["dim_regiao"],
                "medidas": ["valor", "custo"]}}}}


# --- Rodada 101: segurança por medida em perspectiva/grupo de cálculo ---

def test_rodada101_medida_restrita_perspectiva_e_grupo_calculo(tmp_path):
    # Antes, perspectiva não aceitava declarar medidas (campo
    # desconhecido) e o guia mandava marcar só tabelas/colunas: quem
    # montava podia incluir a medida restrita achando que a
    # perspectiva a escondia. E item de grupo de cálculo podia
    # referenciar [Custo total] oculta para um papel: aplicado sobre
    # [Valor total] visível, subtrair deduzia a restrita.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.perspectivas import montar_perspectivas, renderizar_md
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "medidas_ocultas": ["Custo total"]}}}
    projeto["modelo"]["perspectivas"] = {"operacional": {
        "descricao": "Visão do vendedor",
        "objetos": {"fato_vendas": ["valor"],
                    "dim_regiao": ["regiao"],
                    "dim_calendario": ["ano_mes"]},
        "medidas": ["Valor total"]}}
    projeto["modelo"]["grupos_calculo"] = {"variacao": {
        "precedencia": 10,
        "itens": {"Atual": "SELECTEDMEASURE()",
                  "Ano anterior": "CALCULATE(SELECTEDMEASURE(), "
                                  "SAMEPERIODLASTYEAR("
                                  "dim_calendario[data]))"}}}
    assert validar_projetos({"loja": projeto}) == []
    estrutura = montar_perspectivas(
        "loja", projeto, fatos_cfg=projeto["modelo"]["fatos"])
    perspectiva = estrutura["perspectivas"][0]
    assert perspectiva["medidas"] == ["Valor total"]
    assert perspectiva["avisos"] == []
    texto = renderizar_md(estrutura)
    assert "`[Valor total]`" in texto and "só estas" in texto

    # perspectiva incluindo a restrita: válido (diretoria pode), mas
    # avisa nomeando medida e papel — perspectiva não libera OLS
    copia = copy.deepcopy(projeto)
    copia["modelo"]["perspectivas"]["operacional"]["medidas"] = [
        "Valor total", "Custo total"]
    assert validar_projetos({"loja": copia}) == []
    avisos = montar_perspectivas(
        "loja", copia, fatos_cfg=copia["modelo"]["fatos"]
    )["perspectivas"][0]["avisos"]
    assert any("Custo total" in a and "vendedor" in a
               and "perspectiva não libera" in a for a in avisos)

    # perspectiva com fato, sem medidas, havendo restrita: avisa
    copia = copy.deepcopy(projeto)
    del copia["modelo"]["perspectivas"]["operacional"]["medidas"]
    avisos = montar_perspectivas(
        "loja", copia, fatos_cfg=copia["modelo"]["fatos"]
    )["perspectivas"][0]["avisos"]
    assert any("sem medidas declaradas" in a and "Custo total" in a
               for a in avisos)

    # grupo de cálculo referenciando a oculta reprova, nomeando papel
    for expressao in (
            "SELECTEDMEASURE() + [Custo total]",
            'IF(SELECTEDMEASURENAME() = "Valor total", '
            "[Custo total], SELECTEDMEASURE())"):
        copia = copy.deepcopy(projeto)
        copia["modelo"]["grupos_calculo"]["variacao"]["itens"][
            "Com custo"] = expressao
        problemas = validar_projetos({"loja": copia})
        assert any("Custo total" in p and "vendedor" in p
                   and "vazaria a restrita" in p for p in problemas), \
            problemas
    # referência só dentro de texto é rótulo, não vazamento
    copia = copy.deepcopy(projeto)
    copia["modelo"]["grupos_calculo"]["variacao"]["itens"]["Rotulo"] = \
        'IF(SELECTEDMEASURENAME() = "[Custo total]", ' \
        "SELECTEDMEASURE(), SELECTEDMEASURE())"
    assert validar_projetos({"loja": copia}) == []

    def problemas_medidas(medidas):
        copia = copy.deepcopy(projeto)
        copia["modelo"]["perspectivas"]["operacional"]["medidas"] = \
            medidas
        return validar_projetos({"loja": copia})

    assert any("medidas" in p for p in problemas_medidas([]))
    assert any("repetida" in p for p in problemas_medidas(
        ["Valor total", "Valor total"]))
    assert any("colchetes" in p for p in problemas_medidas(
        ["[Valor total]"]))

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "valor": [100.0], "custo": [40.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto_guia = guia.read_text(encoding="utf-8")
    assert "Medidas da perspectiva (só estas): `[Valor total]`" \
        in texto_guia
    texto_pv = (tmp_path / "loja_perspectivas_pastas.md").read_text(
        encoding="utf-8")
    assert "`[Valor total]`" in texto_pv


# --- Rodada 102: bidirecional entre regiões com retenção legal ----------

def test_rodada102_bidirecional_regioes_legal_hold_nunca_apaga(tmp_path):
    # Antes, sincronizar_bidirecional copiava sem retencao_legal:
    # objeto sob legal hold no primário chegava à outra região sem a
    # trava (cópia apagável do dado retido), o perdedor do conflito
    # idem, e nuvem.retencao_legal declarada não era repassada.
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
        "retencao_legal": {"modo": "legal_hold"},
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "preservar_conflito": True,
            "preservar_retencao_legal": True,
            "regioes": [{"regiao": "us-east-1",
                         "destino_env": "DATALAKE_NUVEM_US"},
                        {"regiao": "eu-west-1",
                         "destino_env": "DATALAKE_NUVEM_EU"}]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"][
        "preservar_retencao_legal"] = False
    assert any("preservar_retencao_legal" in p
               for p in validar_projetos({"loja": copia}))

    def pasta(nome, arquivos):
        caminho = tmp_path / nome
        caminho.mkdir()
        for arquivo, conteudo in arquivos.items():
            (caminho / arquivo).write_text(conteudo, encoding="utf-8")
        return caminho

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa102", "bucket-us102", "bucket-eu102"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        primario = destino_nuvem("s3://bucket-sa102/lake/loja")
        primario["regiao"] = "sa-east-1"
        us = destino_nuvem("s3://bucket-us102/lake/loja")
        us["regiao"] = "us-east-1"
        eu = destino_nuvem("s3://bucket-eu102/lake/loja")
        eu["regiao"] = "eu-west-1"
        # primário sob legal hold; US escreveu outra versão sem trava;
        # EU tem o mesmo conteúdo do primário, mas sem trava
        publicar_na_nuvem({"gold": pasta("sa", {
            "comum.txt": "versao SA retida",
            "so_sa.txt": "só SA"})}, primario,
            retencao_legal={"modo": "legal_hold"})
        publicar_na_nuvem({"gold": pasta("us", {
            "comum.txt": "versao US"})}, us)
        publicar_na_nuvem({"gold": pasta("eu", {
            "comum.txt": "versao SA retida",
            "so_sa.txt": "só SA"})}, eu)

        regioes = [
            {"regiao": "us-east-1", "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": None, "destino": us},
            {"regiao": "eu-west-1", "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": None, "destino": eu}]
        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="primario_vence",
            retencao_legal={"modo": "legal_hold"})
        assert [e["estado"] for e in estados] == ["sincronizada"] * 2
        assert all(e["retencao_preservada"] for e in estados)
        assert all("gold/comum.txt" in e["retidos_legalmente"]
                   for e in estados)

        def hold(bucket, chave):
            return s3.head_object(Bucket=bucket, Key=chave).get(
                "ObjectLockLegalHoldStatus")

        for bucket, destino in (("bucket-sa102", primario),
                                ("bucket-us102", us),
                                ("bucket-eu102", eu)):
            manifesto = ler_manifesto(destino)
            assert manifesto["sincronizacao"]["retencao_preservada"]
            assert "gold/comum.txt" in manifesto["sincronizacao"][
                "retidos_legalmente"]
            for relativo, entrada in manifesto["arquivos"].items():
                # toda cópia convergida está sob legal hold, inclusive
                # a recópia do EU (hash igual, trava que faltava)
                assert hold(bucket, entrada["chave"]) == "ON", \
                    (bucket, relativo)
        # perdedor do conflito preservado nos dois lados, com a trava
        man_us = ler_manifesto(us)
        preservados = man_us["sincronizacao"]["conflitos_resolvidos"]
        assert preservados
        for item in preservados:
            assert hold("bucket-us102", item["chave"]) == "ON"
            corpo = s3.get_object(
                Bucket="bucket-us102", Key=item["chave"])["Body"].read()
            assert corpo.decode() == "versao US"
        # nada retido apagado: objeto original do primário continua
        # sob hold e legível; sincronizar de novo não copia nem apaga
        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="manual",
            retencao_legal={"modo": "legal_hold"})
        assert all(e["estado"] == "sincronizada" and not e["copiados"]
                   for e in estados)
        # preservar false na função reprova antes de copiar
        with pytest.raises(ErroNuvem, match="preservar_retencao_legal"):
            sincronizar_bidirecional(
                primario, us, preservar_retencao_legal=False)


# --- Rodada 103: rotação Ed25519 assistida com prazo de graça -----------

def test_rodada103_rotacao_ed25519_prazo_graca(tmp_path, monkeypatch):
    # Antes, prazo_graca_dias era campo desconhecido e rotacao_devida
    # avisava para sempre sem nunca barrar: o mesmo par assinava
    # época após época e o aviso virava paisagem.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import (ErroAssinatura, assinar,
                                       estado_rotacao, gerar_par_chaves,
                                       graca_ate, registro, resolver,
                                       verificar)
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    privada1, publica1 = gerar_par_chaves()
    privada2, publica2 = gerar_par_chaves()
    monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada1)
    monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica1)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "DATALAKE_ASSINATURA_PRIVADA",
           "chave_publica_env": "DATALAKE_ASSINATURA_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 30}}
    projeto = _projeto_base()
    projeto["nuvem"] = {"assinatura": copy.deepcopy(cfg)}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["nuvem"]["assinatura"])
        return validar_projetos({"loja": copia})

    assert any("prazo_graca_dias" in p for p in problemas(
        lambda a: a["rotacao"].update(prazo_graca_dias=91)))
    assert any("prazo_graca_dias" in p for p in problemas(
        lambda a: a.update(algoritmo="hmac_sha256")))
    with pytest.raises(ErroAssinatura, match="prazo_graca_dias"):
        resolver({"algoritmo": "hmac_sha256",
                  "chave_env": "DATALAKE_ASSINATURA_PRIVADA",
                  "rotacao": {"intervalo_dias": 90,
                              "prazo_graca_dias": 30}}, "teste")

    dia0 = date(2026, 1, 1)
    resolvida0 = resolver(cfg, "teste", agora=dia0)
    manifesto = assinar({"versao": "v1", "arquivos": {}}, resolvida0)
    rot = manifesto["assinatura"]["rotacao"]
    assert rot["prazo_graca_dias"] == 30
    fim_epoca = date.fromisoformat(rot["proxima_rotacao_em"])
    assert rot["graca_ate"] == (fim_epoca + timedelta(days=30)) \
        .isoformat()
    assert registro(resolvida0)["rotacao"]["graca_ate"] == \
        rot["graca_ate"]
    assert "PRIVATE KEY" not in json.dumps(manifesto)

    # dentro da graça: avisa com data limite; fora: estado próprio;
    # manifesto antigo verificável nos dois casos (leitura/auditoria)
    na_graca = resolver(cfg, "teste",
                        agora=fim_epoca + timedelta(days=30))
    assert estado_rotacao(manifesto, na_graca) == \
        "rotacao_devida_na_graca"
    assert graca_ate(manifesto, na_graca) == \
        fim_epoca + timedelta(days=30)
    fora = resolver(cfg, "teste", agora=fim_epoca + timedelta(days=31))
    assert estado_rotacao(manifesto, fora) == \
        "rotacao_devida_fora_da_graca"
    assert verificar(manifesto, fora) == "valida"
    # sem graça declarada, comportamento anterior (aviso sem prazo)
    cfg_sem = copy.deepcopy(cfg)
    del cfg_sem["rotacao"]["prazo_graca_dias"]
    assert estado_rotacao(
        manifesto, resolver(cfg_sem, "teste",
                            agora=fim_epoca + timedelta(days=300))) \
        == "rotacao_devida"

    # ponta a ponta: manifesto antigo fora da graça barra a
    # publicação nomeando o passo, sem apagar nem trocar nada;
    # trocando o par + pública anterior, publica de novo
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-103")
        destino = destino_nuvem("s3://bucket-103/lake/loja")
        antigo = assinar(
            {"versao": "v-antiga", "versao_formato": 1,
             "gerado_em": "2026-01-01T00:00:00+00:00",
             "arquivos": {}}, resolvida0)
        s3.put_object(Bucket="bucket-103",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(antigo).encode("utf-8"))
        with pytest.raises(ErroNuvem, match="prazo de graça"):
            publicar_na_nuvem({"gold": pasta}, destino, assinatura=cfg)
        assert ler_manifesto(destino)["versao"] == "v-antiga"
        # dentro da graça publica avisando a data limite: manifesto
        # assinado numa época cujo fim + graça ainda alcança hoje
        hoje = date.today()
        assinado_graca = None
        for recuo in range(0, 200):
            tentativa = resolver(
                cfg, "teste", agora=hoje - timedelta(days=recuo))
            candidato = assinar(
                {"versao": "v-graca", "versao_formato": 1,
                 "gerado_em": "2026-01-01T00:00:00+00:00",
                 "arquivos": {}}, tentativa)
            if estado_rotacao(
                    candidato,
                    resolver(cfg, "teste", agora=hoje)) == \
                    "rotacao_devida_na_graca":
                assinado_graca = candidato
                break
        assert assinado_graca is not None
        s3.put_object(Bucket="bucket-103",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(assinado_graca).encode("utf-8"))
        resultado = publicar_na_nuvem({"gold": pasta}, destino,
                                      assinatura=cfg)
        assert "graça" in resultado["assinatura"]["aviso"]
        assert "publicação para" in resultado["assinatura"]["aviso"]
        # par trocado + anterior declarada: sai da devida
        monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada2)
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica2)
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA_ANTIGA",
                           publica1)
        cfg2 = {**cfg, "chave_publica_env_anterior":
                "DATALAKE_ASSINATURA_PUBLICA_ANTIGA"}
        resultado = publicar_na_nuvem({"gold": pasta}, destino,
                                      assinatura=cfg2)
        assert resultado["assinatura"]["impressao_digital"] != \
            antigo["assinatura"]["impressao_digital"]


# --- Rodada 104: composto noturno cruzando virada de mês/ano fiscal -----

def test_rodada104_composto_noturno_virada_mes_ano_fiscal(tmp_path):
    # Antes, só a medida de dias úteis compostos lia a
    # data_operacional (rodada 99): MTD, YTD fiscal e acumulado
    # 4-4-5 filtravam pela data civil — a madrugada de 01/02 do
    # turno começado em 31/01 caía em fevereiro e no ano fiscal
    # novo, partindo o turno na virada.
    import copy

    import pandas as pd

    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.dicionario_dax import montar_catalogo
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.semana_trabalho import (compostas_declaradas,
                                           equipes_declaradas,
                                           semanas_regionais_declaradas)
    from motor_lake.turnos import aplicar_no_fato, turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 2, "dia": 1}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    projeto["analise"] = {
        "ano_fiscal_fim": "01-31",
        "semana_trabalho": {
            "equipes": {"varejo": {"dias_uteis": [
                "seg", "ter", "qua", "qui", "sex", "sab"]}},
            "compostas": {"sp_varejo_a": {
                "regiao": "sp", "equipe": "varejo",
                "escala": "equipe_a"}}},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}},
            "escala": {"tipo": "12x36", "ancora": "2026-01-30",
                       "equipes": {
                           "equipe_a": {"deslocamento_dias": 0},
                           "equipe_b": {"deslocamento_dias": 1}}}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-31", "2026-02-01"])
    calendario, _ = construir_calendario(
        datas, [],
        regionais=carregar_eventos_regionais(projeto, RAIZ),
        turnos=turnos_declarados(projeto),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto),
        compostas=compostas_declaradas(projeto))
    fato = pd.DataFrame({
        "id": [1, 2], "data": datas,
        "hora_registro": ["23:30", "02:30"], "valor": [100.0, 50.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    # virada de mês E de ano fiscal (fecha 31/01): a madrugada de
    # 01/02 pertence ao turno de 31/01
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-01-31")] * 2

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": fato["data"], "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos, calendario)
    por_nome = {m["nome"]: m for m in catalogo["medidas"]}
    mtd_op = [m for n, m in por_nome.items()
              if n.endswith("no mês (MTD data operacional)")]
    ytd_op = [m for n, m in por_nome.items()
              if "YTD fiscal data operacional" in n]
    assert mtd_op and ytd_op
    for medida in mtd_op + ytd_op:
        assert "TREATAS" in medida["dax"]
        assert "data_operacional" in medida["dax"]
        assert "REMOVEFILTERS" in medida["dax"]
        assert "turno" in medida["responde"]
    assert any("DATESMTD" in m["dax"] for m in mtd_op)
    assert any('DATESYTD' in m["dax"] and '"01-31"' in m["dax"]
               for m in ytd_op)
    # MTD civil avisa que a madrugada cai no mês novo
    mtd_civil = [m for n, m in por_nome.items()
                 if n.endswith("no mês (MTD)")]
    assert mtd_civil and all(
        "data operacional" in m["armadilha"] for m in mtd_civil)
    # dia útil composto continua operacional (rodada 99 não regrediu)
    assert any("dia_util_composto_sp_varejo_a" in m["dax"]
               and "data_operacional" in m["dax"]
               for m in catalogo["medidas"])

    # variante 4-4-5: mesmo turno, régua fiscal de semanas
    projeto445 = copy.deepcopy(projeto)
    del projeto445["analise"]["ano_fiscal_fim"]
    projeto445["analise"]["calendario_fiscal"] = {
        "tipo": "4-4-5", "inicio": "2026-02-02"}
    assert validar_projetos({"loja": projeto445}) == []
    calendario445, _ = construir_calendario(
        datas, [],
        fiscal={"tipo": "4-4-5", "inicio": "2026-02-02"},
        regionais=carregar_eventos_regionais(projeto445, RAIZ),
        turnos=turnos_declarados(projeto445),
        semana_trabalho=projeto445["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto445),
        equipes=equipes_declaradas(projeto445),
        compostas=compostas_declaradas(projeto445))
    catalogo445 = montar_catalogo(
        "loja", projeto445, dims, fatos, calendario445)
    op445 = [m for m in catalogo445["medidas"]
             if "4-4-5 data operacional" in m["nome"]
             or "período fiscal ano anterior (data operacional)"
             in m["nome"]]
    assert len(op445) >= 2
    for medida in op445:
        assert "TREATAS" in medida["dax"]
        assert "data_operacional" in medida["dax"]
        assert "ano_fiscal" in medida["dax"]

    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada de mês/ano fiscal" in texto
    assert "(data operacional)" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "MTD data operacional" in dax
    assert "YTD fiscal data operacional" in dax


# --- Rodada 105: bateria de confirmação 9 --------------------------------

def test_rodada105_bateria_superficies_101_104_com_lgpd(tmp_path,
                                                        monkeypatch):
    # Sonda combinada das superfícies novas com LGPD no mesmo
    # projeto: perspectiva com medidas + grupo de cálculo barrado,
    # bidirecional entre regiões com legal hold, rotação Ed25519 com
    # graça e composto noturno na virada fiscal — sem dado pessoal
    # nem chave privada em guia/arquivos/manifesto.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, estado_rotacao,
                                       gerar_par_chaves, resolver)
    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional_regioes)
    from motor_lake.semana_trabalho import (compostas_declaradas,
                                           equipes_declaradas,
                                           semanas_regionais_declaradas)
    from motor_lake.turnos import aplicar_no_fato, turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["tabelas"]["vendas"]["colunas"]["nome_cliente"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["privacidade"] = {"mascarar": ["nome_cliente"],
                              "mascarar_automatico": True}
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "medidas_ocultas": ["Custo total"]}}}
    projeto["modelo"]["perspectivas"] = {"operacional": {
        "objetos": {"fato_vendas": ["valor"],
                    "dim_regiao": ["regiao"],
                    "dim_calendario": ["ano_mes"]},
        "medidas": ["Valor total"]}}
    projeto["modelo"]["grupos_calculo"] = {"variacao": {
        "precedencia": 10,
        "itens": {"Atual": "SELECTEDMEASURE()"}}}
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 2, "dia": 1}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada)
    monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica)
    cfg_ass = {"algoritmo": "ed25519",
               "chave_privada_env": "DATALAKE_ASSINATURA_PRIVADA",
               "chave_publica_env": "DATALAKE_ASSINATURA_PUBLICA",
               "rotacao": {"intervalo_dias": 90,
                           "janela_sobreposicao_dias": 14,
                           "prazo_graca_dias": 30}}
    projeto["analise"] = {
        "ano_fiscal_fim": "01-31",
        "semana_trabalho": {
            "equipes": {"varejo": {"dias_uteis": [
                "seg", "ter", "qua", "qui", "sex", "sab"]}},
            "compostas": {"sp_varejo_a": {
                "regiao": "sp", "equipe": "varejo",
                "escala": "equipe_a"}}},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}},
            "escala": {"tipo": "12x36", "ancora": "2026-01-30",
                       "equipes": {
                           "equipe_a": {"deslocamento_dias": 0},
                           "equipe_b": {"deslocamento_dias": 1}}}}}
    projeto["nuvem"] = {
        "regiao": "sa-east-1",
        "retencao_legal": {"modo": "legal_hold"},
        "assinatura": copy.deepcopy(cfg_ass),
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "preservar_conflito": True,
            "preservar_retencao_legal": True,
            "regioes": [{"regiao": "us-east-1",
                         "destino_env": "DATALAKE_NUVEM_US"}]}}
    assert validar_projetos({"loja": projeto}) == []
    # grupo referenciando a restrita reprova mesmo com tudo junto
    copia = copy.deepcopy(projeto)
    copia["modelo"]["grupos_calculo"]["variacao"]["itens"][
        "Com custo"] = "SELECTEDMEASURE() + [Custo total]"
    assert any("vazaria a restrita" in p
               for p in validar_projetos({"loja": copia}))

    datas = pd.to_datetime(["2026-01-31", "2026-02-01"])
    calendario, _ = construir_calendario(
        datas, [],
        regionais=carregar_eventos_regionais(projeto, RAIZ),
        turnos=turnos_declarados(projeto),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto),
        compostas=compostas_declaradas(projeto))
    fato = pd.DataFrame({
        "id": [1, 2], "data": datas,
        "hora_registro": ["23:30", "02:30"], "valor": [100.0, 50.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-01-31")] * 2
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": fato["data"], "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Medidas da perspectiva (só estas): `[Valor total]`" in texto
    assert "virada de mês/ano fiscal" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "YTD fiscal data operacional" in dax
    for arquivo in tmp_path.glob("loja_*.md"):
        conteudo = arquivo.read_text(encoding="utf-8")
        assert "PRIVATE KEY" not in conteudo
        assert "Maria Silva" not in conteudo

    # graça: dentro avisa, fora barra (estado), antigo verificável
    resolvida0 = resolver(cfg_ass, "teste", agora=date(2026, 1, 1))
    manifesto0 = assinar({"versao": "v1", "arquivos": {}}, resolvida0)
    fim = date.fromisoformat(
        manifesto0["assinatura"]["rotacao"]["proxima_rotacao_em"])
    assert estado_rotacao(manifesto0, resolver(
        cfg_ass, "teste", agora=fim + timedelta(days=7))) == \
        "rotacao_devida_na_graca"
    assert estado_rotacao(manifesto0, resolver(
        cfg_ass, "teste", agora=fim + timedelta(days=31))) == \
        "rotacao_devida_fora_da_graca"

    # bidirecional entre regiões com legal hold + assinatura com
    # graça: cópia chega retida, manifesto sem privada nem PII
    pasta_sa = tmp_path / "sa"
    pasta_sa.mkdir()
    (pasta_sa / "comum.txt").write_text("versao SA retida",
                                       encoding="utf-8")
    pasta_us = tmp_path / "us"
    pasta_us.mkdir()
    (pasta_us / "comum.txt").write_text("versao US", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa105", "bucket-us105"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        primario = destino_nuvem("s3://bucket-sa105/lake/loja")
        primario["regiao"] = "sa-east-1"
        us = destino_nuvem("s3://bucket-us105/lake/loja")
        us["regiao"] = "us-east-1"
        publicar_na_nuvem({"gold": pasta_sa}, primario,
                          retencao_legal={"modo": "legal_hold"},
                          assinatura=cfg_ass)
        publicar_na_nuvem({"gold": pasta_us}, us,
                          assinatura=cfg_ass)
        estados = sincronizar_bidirecional_regioes(
            primario,
            [{"regiao": "us-east-1",
              "destino_env": "DATALAKE_NUVEM_US",
              "atraso_maximo_minutos": None, "destino": us}],
            resolucao="primario_vence", assinatura=cfg_ass,
            retencao_legal={"modo": "legal_hold"})
        assert estados[0]["estado"] == "sincronizada"
        assert estados[0]["retencao_preservada"]
        manifesto_us = ler_manifesto(us)
        entrada = manifesto_us["arquivos"]["gold/comum.txt"]
        cabeca = s3.head_object(Bucket="bucket-us105",
                                Key=entrada["chave"])
        assert cabeca["ObjectLockLegalHoldStatus"] == "ON"
        corpo = s3.get_object(Bucket="bucket-us105",
                              Key=entrada["chave"])["Body"].read()
        assert corpo.decode() == "versao SA retida"
        assert "PRIVATE KEY" not in json.dumps(manifesto_us)
        assert manifesto_us["assinatura"]["rotacao"][
            "prazo_graca_dias"] == 30
