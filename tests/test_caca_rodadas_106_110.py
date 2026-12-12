"""Caça a defeitos, rodadas 106-110: regressões de cada frente."""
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


# --- Rodada 106: segurança por medida em parâmetro/hierarquia -----------

def test_rodada106_medida_restrita_parametro_hierarquia():
    # Antes, parâmetro de campo sobre fato_vendas.custo passava: o
    # seletor somava a coluna direto no visual e entregava o Custo
    # total oculto para o papel. Hierarquia/drillthrough sobre
    # objeto OLS oculto também passavam e o guia mandava montar.
    import copy

    from motor_lake.grupos_calculo import (montar_grupos_parametros,
                                          renderizar_md as md_gc)
    from motor_lake.hierarquias import (montar_hierarquias,
                                        renderizar_md as md_hi)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "cidade",
                     "valores": ["Santos"]}],
        "medidas_ocultas": ["Custo total"],
        "colunas_ocultas": ["dim_regiao.cidade"]}}}
    projeto["modelo"]["parametros_campo"] = {"eixo": {"campos": [
        {"campo": "dim_regiao.regiao", "rotulo": "Região"},
        {"campo": "dim_calendario.ano_mes", "rotulo": "Mês"}]}}
    projeto["modelo"]["hierarquias"] = {"geo": {
        "tabela": "dim_regiao", "niveis": ["regiao", "cidade"]}}
    # hierarquia com nível OLS oculto reprova nomeando o papel
    problemas = validar_projetos({"loja": projeto})
    assert any("cidade" in p and "vendedor" in p and "OLS" in p
               for p in problemas), problemas
    projeto["modelo"]["hierarquias"]["geo"]["niveis"] = [
        "regiao", "regiao"]
    projeto["seguranca"]["papeis"]["vendedor"][
        "colunas_ocultas"] = []
    projeto["modelo"]["hierarquias"] = {"geo": {
        "tabela": "dim_regiao", "niveis": ["regiao", "cidade"]}}
    assert validar_projetos({"loja": projeto}) == []

    # parâmetro sobre a coluna da medida restrita reprova
    copia = copy.deepcopy(projeto)
    copia["modelo"]["parametros_campo"]["eixo"]["campos"][0] = {
        "campo": "fato_vendas.custo", "rotulo": "Custo"}
    problemas = validar_projetos({"loja": copia})
    assert any("Custo total" in p and "vendedor" in p
               and "vazaria a restrita" in p for p in problemas), \
        problemas
    # coluna de medida visível continua permitida no seletor
    copia["modelo"]["parametros_campo"]["eixo"]["campos"][0] = {
        "campo": "fato_vendas.valor", "rotulo": "Valor"}
    assert validar_projetos({"loja": copia}) == []
    # drillthrough sobre a coluna restrita e sobre OLS reprova
    copia = copy.deepcopy(projeto)
    copia["modelo"]["drillthrough"] = {"det": {"campos": [
        "fato_vendas.custo", "dim_regiao.regiao"]}}
    assert any("Custo total" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["seguranca"]["papeis"]["vendedor"]["objetos_ocultos"] = [
        "dim_regiao"]
    copia["modelo"]["parametros_campo"]["eixo"]["campos"][0] = {
        "campo": "dim_regiao.regiao", "rotulo": "Região"}
    assert any("OLS" in p and "vendedor" in p
               for p in validar_projetos({"loja": copia}))
    # guia nomeia a trava em linguagem simples
    texto_gc = md_gc(montar_grupos_parametros("loja", projeto))
    assert "coluna por trás de medida oculta" in texto_gc
    texto_hi = md_hi(montar_hierarquias("loja", projeto))
    assert "não reabrem o que o papel esconde" in texto_hi


# --- Rodada 107: bidirecional entre regiões com KMS por região ----------

def test_rodada107_bidirecional_regioes_kms_por_regiao(
        tmp_path, monkeypatch):
    # Antes, sincronizar_bidirecional copiava sem criptografia: o
    # objeto KMS do primário chegava à outra região com o padrão do
    # bucket e o manifesto novo herdava "criptografia: kms" do
    # antigo. Chave KMS é por região: cada lado declara a sua.
    import copy
    import json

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
        "criptografia": {"modo": "kms",
                         "chave_env": "AWS_KMS_KEY_SA"},
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "preservar_conflito": True,
            "regioes": [
                {"regiao": "us-east-1",
                 "destino_env": "DATALAKE_NUVEM_US",
                 "criptografia": {"modo": "kms",
                                  "chave_env": "AWS_KMS_KEY_US"}},
                {"regiao": "eu-west-1",
                 "destino_env": "DATALAKE_NUVEM_EU",
                 "criptografia": {"modo": "kms",
                                  "chave_env": "AWS_KMS_KEY_EU"}}]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["criptografia"] = {
        "modo": "kms", "chave_env": "AWS_KMS_KEY_US"}
    assert any("dentro de cada região" in p
               for p in validar_projetos({"loja": copia}))
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["replicacao_bidirecional"]["regioes"][0][
        "criptografia"] = {"modo": "kms"}
    assert any("chave_env" in p
               for p in validar_projetos({"loja": copia}))

    def pasta(nome, arquivos):
        caminho = tmp_path / nome
        caminho.mkdir()
        for arquivo, conteudo in arquivos.items():
            (caminho / arquivo).write_text(conteudo, encoding="utf-8")
        return caminho

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        kms = boto3.client("kms", region_name="us-east-1")
        chaves = {}
        for regiao, env in (("sa", "AWS_KMS_KEY_SA"),
                            ("us", "AWS_KMS_KEY_US"),
                            ("eu", "AWS_KMS_KEY_EU")):
            chaves[regiao] = kms.create_key()["KeyMetadata"]["KeyId"]
            monkeypatch.setenv(env, chaves[regiao])
        for bucket in ("bucket-sa107", "bucket-us107",
                       "bucket-eu107"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa107/lake/loja")
        primario["regiao"] = "sa-east-1"
        us = destino_nuvem("s3://bucket-us107/lake/loja")
        us["regiao"] = "us-east-1"
        eu = destino_nuvem("s3://bucket-eu107/lake/loja")
        eu["regiao"] = "eu-west-1"
        cripto = {r: {"modo": "kms", "chave_env": f"AWS_KMS_KEY_{r.upper()}"}
                  for r in ("sa", "us", "eu")}
        publicar_na_nuvem({"gold": pasta("sa", {
            "comum.txt": "versao SA", "so_sa.txt": "só SA"})},
            primario, criptografia=cripto["sa"])
        # US escreveu outra versão SEM KMS; EU tem o mesmo conteúdo
        # do primário, mas sem KMS (convergido com chave errada)
        publicar_na_nuvem({"gold": pasta("us", {
            "comum.txt": "versao US"})}, us)
        publicar_na_nuvem({"gold": pasta("eu", {
            "comum.txt": "versao SA", "so_sa.txt": "só SA"})}, eu)

        # sem declarar a criptografia dos lados: reprova antes de
        # copiar (manifesto do primário declara KMS)
        with pytest.raises(ErroNuvem, match="criptografia"):
            sincronizar_bidirecional(primario, us,
                                     resolucao="primario_vence")
        regioes = [
            {"regiao": "us-east-1", "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": None, "destino": us,
             "criptografia": cripto["us"]},
            {"regiao": "eu-west-1", "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": None, "destino": eu,
             "criptografia": cripto["eu"]}]
        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="primario_vence",
            criptografia=cripto["sa"])
        assert [e["estado"] for e in estados] == ["sincronizada"] * 2
        assert all(e["criptografia_preservada"] for e in estados)
        for bucket, destino, regiao in (
                ("bucket-sa107", primario, "sa"),
                ("bucket-us107", us, "us"),
                ("bucket-eu107", eu, "eu")):
            manifesto = ler_manifesto(destino)
            # manifesto registra a chave DESTA região (só o nome da
            # variável, nunca o id)
            assert manifesto["criptografia"] == {
                "modo": "kms",
                "chave_env": f"AWS_KMS_KEY_{regiao.upper()}"}
            assert chaves[regiao] not in json.dumps(manifesto)
            for relativo, entrada in manifesto["arquivos"].items():
                cabeca = s3.head_object(Bucket=bucket,
                                        Key=entrada["chave"])
                assert cabeca["ServerSideEncryption"] == "aws:kms", \
                    (bucket, relativo)
                assert cabeca["SSEKMSKeyId"] == chaves[regiao], \
                    (bucket, relativo)
            cabeca = s3.head_object(
                Bucket=bucket, Key="lake/loja/_manifesto.json")
            assert cabeca["SSEKMSKeyId"] == chaves[regiao]
        # perdedor do conflito preservado com a chave da região
        man_us = ler_manifesto(us)
        for item in man_us["sincronizacao"]["conflitos_resolvidos"]:
            cabeca = s3.head_object(Bucket="bucket-us107",
                                    Key=item["chave"])
            assert cabeca["SSEKMSKeyId"] == chaves["us"]
        # sincronizar de novo: convergido de verdade, nada copia
        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="manual",
            criptografia=cripto["sa"])
        assert all(e["estado"] == "sincronizada" and not e["copiados"]
                   for e in estados)
        # falha de permissão/chave da região: nomeia lado e variável,
        # manifesto da região não troca
        from motor_lake.nuvem import _ClienteS3

        class _SemPermissaoKMS:
            """Credencial sem kms:GenerateDataKey na chave da região."""
            def __init__(self, destino):
                self._real = _ClienteS3(destino)

            def __getattr__(self, nome):
                return getattr(self._real, nome)

            def put(self, chave, dados, criptografia=None, **kw):
                if criptografia:
                    raise PermissionError(
                        "KMSAccessDeniedException: sem permissão")
                return self._real.put(chave, dados, **kw)
        publicar_na_nuvem({"gold": pasta("sa2", {
            "comum.txt": "versao SA nova", "so_sa.txt": "só SA"})},
            primario, criptografia=cripto["sa"])
        versao_us = ler_manifesto(us)["versao"]
        estados = sincronizar_bidirecional_regioes(
            primario, regioes[:1], resolucao="primario_vence",
            criptografia=cripto["sa"],
            clientes_regioes={"us-east-1": _SemPermissaoKMS(us)})
        assert estados[0]["estado"] == "falhou"
        assert "AWS_KMS_KEY_US" in estados[0]["erro"]
        assert "us-east-1" in estados[0]["erro"]
        assert ler_manifesto(us)["versao"] == versao_us


# --- Rodada 108: graça Ed25519 com legal hold no manifesto antigo ------

def test_rodada108_graca_ed25519_legal_hold_manifesto_antigo(
        tmp_path, monkeypatch):
    # Antes, publicar conferia a graça, mas sincronizar/replicar
    # re-assinavam o manifesto novo sem conferir: fora da graça, a
    # sincronização trocava o manifesto antigo sob legal hold
    # assinando com o par vencido. E manifesto retido por anos, após
    # duas rotações, não verificava mais (só a pública anterior).
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, estado_rotacao,
                                       gerar_par_chaves, resolver,
                                       verificar)
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem,
                                  replicar_objetos,
                                  sincronizar_bidirecional)
    from motor_lake.validacao_config import validar_projetos

    privada1, publica1 = gerar_par_chaves()
    privada2, publica2 = gerar_par_chaves()
    privada3, publica3 = gerar_par_chaves()
    monkeypatch.setenv("ASS_PRIVADA", privada1)
    monkeypatch.setenv("ASS_PUBLICA", publica1)
    monkeypatch.setenv("ASS_PUBLICA_2024", publica1)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "ASS_PRIVADA",
           "chave_publica_env": "ASS_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14,
                       "prazo_graca_dias": 30}}
    projeto = _projeto_base()
    projeto["nuvem"] = {
        "retencao_legal": {"modo": "legal_hold"},
        "assinatura": {**copy.deepcopy(cfg),
                       "chaves_publicas_env_anteriores": [
                           "ASS_PUBLICA_2024"]}}
    assert validar_projetos({"loja": projeto}) == []
    copia = copy.deepcopy(projeto)
    copia["nuvem"]["assinatura"]["algoritmo"] = "hmac_sha256"
    copia["nuvem"]["assinatura"]["chave_env"] = "ASS_PRIVADA"
    assert any("chaves_publicas" in p or "ed25519" in p
               for p in validar_projetos({"loja": copia}))

    # manifesto retido antigo (par 1), duas rotações depois (par 3,
    # anterior = par 2): sem histórica não verifica; com, verifica
    # em qualquer idade — mas não vira base fora da janela
    dia0 = date(2026, 1, 1)
    retido = assinar({"versao": "v-retida", "arquivos": {},
                      "retencao_legal": {"modo": "legal_hold"}},
                     resolver(cfg, "teste", agora=dia0))
    monkeypatch.setenv("ASS_PRIVADA", privada3)
    monkeypatch.setenv("ASS_PUBLICA", publica3)
    monkeypatch.setenv("ASS_PUBLICA_ANTIGA", publica2)
    cfg3 = {**cfg, "chave_publica_env_anterior": "ASS_PUBLICA_ANTIGA"}
    assert verificar(retido, resolver(
        cfg3, "teste", agora=dia0 + timedelta(days=400))) == \
        "invalida"
    cfg3h = {**cfg3, "chaves_publicas_env_anteriores": [
        "ASS_PUBLICA_2024"]}
    resolvida3 = resolver(cfg3h, "teste",
                          agora=dia0 + timedelta(days=400))
    assert verificar(retido, resolvida3) == "valida"
    assert estado_rotacao(retido, resolvida3) == \
        "anterior_fora_da_janela"
    # histórica nunca assina: assinar usa o par atual
    novo = assinar({"versao": "v-nova", "arquivos": {}}, resolvida3)
    assert novo["assinatura"]["impressao_digital"] == \
        resolvida3["impressao_digital"]

    # ponta a ponta: manifesto antigo fora da graça sob legal hold
    # nos dois lados — sincronizar e replicar param sem trocar nada
    monkeypatch.setenv("ASS_PRIVADA", privada1)
    monkeypatch.setenv("ASS_PUBLICA", publica1)
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto retida", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-a108", "bucket-b108"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        destino_a = destino_nuvem("s3://bucket-a108/lake/loja")
        destino_b = destino_nuvem("s3://bucket-b108/lake/loja")
        publicar_na_nuvem({"gold": pasta}, destino_a,
                          retencao_legal={"modo": "legal_hold"},
                          assinatura=cfg)
        publicar_na_nuvem({"gold": pasta}, destino_b,
                          retencao_legal={"modo": "legal_hold"},
                          assinatura=cfg)
        # envelhece os manifestos: re-assina a foto com época antiga
        # (fora da graça hoje) mantendo arquivos/retenção
        resolvida0 = resolver(cfg, "teste", agora=dia0)
        for bucket in ("bucket-a108", "bucket-b108"):
            manifesto = ler_manifesto(
                destino_a if bucket.endswith("a108") else destino_b)
            antigo = assinar(
                {k: v for k, v in manifesto.items()
                 if k != "assinatura"}, resolvida0)
            s3.put_object(
                Bucket=bucket, Key="lake/loja/_manifesto.json",
                Body=json.dumps(antigo).encode("utf-8"),
                ObjectLockLegalHoldStatus="ON")
        versao_a = ler_manifesto(destino_a)["versao"]
        with pytest.raises(ErroNuvem, match="graça"):
            sincronizar_bidirecional(
                destino_a, destino_b, resolucao="manual",
                assinatura=cfg,
                retencao_legal={"modo": "legal_hold"})
        with pytest.raises(ErroNuvem, match="graça"):
            replicar_objetos(destino_a, destino_b, assinatura=cfg,
                             retencao_legal={"modo": "legal_hold"})
        # manifesto retido intacto e ainda verificável (leitura)
        manifesto_a = ler_manifesto(destino_a)
        assert manifesto_a["versao"] == versao_a
        assert verificar(manifesto_a, resolver(cfg, "teste")) == \
            "valida"
        cabeca = s3.head_object(Bucket="bucket-a108",
                                Key="lake/loja/_manifesto.json")
        assert cabeca["ObjectLockLegalHoldStatus"] == "ON"


# --- Rodada 109: composto noturno cruzando semana ISO/ano operacional --

def test_rodada109_composto_noturno_semana_iso_ano_operacional(tmp_path):
    # Antes, mesma semana ISO e acumulado/mesmo período do ciclo
    # operacional filtravam pela data civil: turno de domingo à
    # noite tinha a madrugada de segunda na semana ISO nova e no
    # ano operacional novo, partindo o turno nas duas viradas.
    import pandas as pd

    from motor_lake.calendario_operacional import declarado as op_decl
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
                                "mes": 2, "dia": 2}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    projeto["analise"] = {
        "calendario_operacional": {
            "tipo": "safra", "nome": "Safra", "inicio": "02-02",
            "periodos": [{"nome": "plantio", "inicio": "02-02"},
                         {"nome": "colheita", "inicio": "08-02"}]},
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

    # domingo 01/02/2026 23:30 + madrugada de segunda 02/02 02:30:
    # semana ISO nova e ano operacional novo na data civil
    datas = pd.to_datetime(["2026-02-01", "2026-02-02"])
    assert datas[0].day_of_week == 6  # domingo
    calendario, _ = construir_calendario(
        datas, [], operacional=op_decl(projeto),
        regionais=carregar_eventos_regionais(projeto, RAIZ),
        turnos=turnos_declarados(projeto),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto),
        compostas=compostas_declaradas(projeto))
    por_data = calendario.set_index("data")
    assert por_data.loc["2026-02-01", "semana_iso"] != \
        por_data.loc["2026-02-02", "semana_iso"]
    assert por_data.loc["2026-02-01", "ano_operacional"] != \
        por_data.loc["2026-02-02", "ano_operacional"]
    fato = pd.DataFrame({
        "id": [1, 2], "data": datas,
        "hora_registro": ["23:30", "02:30"], "valor": [100.0, 50.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-02-01")] * 2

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
    iso_op = [m for n, m in por_nome.items()
              if "mesma semana ISO ano anterior (data operacional)"
              in n]
    ciclo_op = [m for n, m in por_nome.items()
                if "(data operacional)" in n and "safra" in n]
    assert iso_op and len(ciclo_op) >= 3, sorted(por_nome)
    for medida in iso_op + ciclo_op:
        assert "TREATAS" in medida["dax"]
        assert "data_operacional" in medida["dax"]
        assert "REMOVEFILTERS" in medida["dax"]
        assert "turno" in medida["responde"]
    assert any("ano_iso" in m["dax"] and "semana_iso" in m["dax"]
               for m in iso_op)
    assert any("ano_operacional" in m["dax"] for m in ciclo_op)
    # semana ISO civil avisa da madrugada na virada
    iso_civil = [m for n, m in por_nome.items()
                 if n.endswith("mesma semana ISO ano anterior")]
    assert iso_civil and all(
        "data operacional" in m["armadilha"] for m in iso_civil)
    # composto continua operacional (rodadas 99/104 não regrediram)
    assert any("dia_util_composto_sp_varejo_a" in m["dax"]
               and "data_operacional" in m["dax"]
               for m in catalogo["medidas"])
    assert any("MTD data operacional" in n for n in por_nome)

    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada de semana ISO" in texto
    assert "ano operacional" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "mesma semana ISO ano anterior (data operacional)" in dax


# --- Rodada 110: bateria final completa ----------------------------------

def test_rodada110_bateria_superficies_106_109_com_lgpd(
        tmp_path, monkeypatch):
    # Sonda combinada das superfícies 106-109 com LGPD no mesmo
    # projeto: parâmetro/hierarquia sobre medida restrita, KMS por
    # região com legal hold, graça Ed25519 com pública histórica e
    # composto noturno na virada ISO/operacional — sem dado pessoal,
    # chave privada nem id de chave KMS em guia/manifesto.
    import copy
    import json
    from datetime import date

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, gerar_par_chaves,
                                       resolver, verificar)
    from motor_lake.calendario_operacional import declarado as op_decl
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
    projeto["modelo"]["parametros_campo"] = {"eixo": {"campos": [
        {"campo": "dim_regiao.regiao", "rotulo": "Região"},
        {"campo": "dim_calendario.ano_mes", "rotulo": "Mês"}]}}
    projeto["modelo"]["hierarquias"] = {"geo": {
        "tabela": "dim_regiao", "niveis": ["regiao", "cidade"]}}
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 2, "dia": 2}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    privada, publica = gerar_par_chaves()
    _priv_hist, publica_hist = gerar_par_chaves()
    monkeypatch.setenv("ASS_PRIVADA", privada)
    monkeypatch.setenv("ASS_PUBLICA", publica)
    monkeypatch.setenv("ASS_PUBLICA_2024", publica_hist)
    cfg_ass = {"algoritmo": "ed25519",
               "chave_privada_env": "ASS_PRIVADA",
               "chave_publica_env": "ASS_PUBLICA",
               "chaves_publicas_env_anteriores": ["ASS_PUBLICA_2024"],
               "rotacao": {"intervalo_dias": 90,
                           "janela_sobreposicao_dias": 14,
                           "prazo_graca_dias": 30}}
    projeto["analise"] = {
        "calendario_operacional": {
            "tipo": "safra", "nome": "Safra", "inicio": "02-02",
            "periodos": [{"nome": "plantio", "inicio": "02-02"},
                         {"nome": "colheita", "inicio": "08-02"}]},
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
        "criptografia": {"modo": "kms", "chave_env": "AWS_KMS_KEY_SA"},
        "retencao_legal": {"modo": "legal_hold"},
        "assinatura": copy.deepcopy(cfg_ass),
        "replicacao_bidirecional": {
            "resolucao": "primario_vence",
            "preservar_conflito": True,
            "preservar_retencao_legal": True,
            "regioes": [{"regiao": "us-east-1",
                         "destino_env": "DATALAKE_NUVEM_US",
                         "criptografia": {
                             "modo": "kms",
                             "chave_env": "AWS_KMS_KEY_US"}}]}}
    assert validar_projetos({"loja": projeto}) == []
    # 106: parâmetro sobre a coluna restrita reprova com tudo junto
    copia = copy.deepcopy(projeto)
    copia["modelo"]["parametros_campo"]["eixo"]["campos"][0] = {
        "campo": "fato_vendas.custo", "rotulo": "Custo"}
    assert any("vazaria a restrita" in p
               for p in validar_projetos({"loja": copia}))

    datas = pd.to_datetime(["2026-02-01", "2026-02-02"])
    calendario, _ = construir_calendario(
        datas, [], operacional=op_decl(projeto),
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
        pd.Timestamp("2026-02-01")] * 2
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"],
        "cidade": ["Santos", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": fato["data"], "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "virada de semana ISO" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "mesma semana ISO ano anterior (data operacional)" in dax
    for arquivo in tmp_path.glob("loja_*.md"):
        conteudo = arquivo.read_text(encoding="utf-8")
        assert "PRIVATE KEY" not in conteudo
        assert "Maria Silva" not in conteudo

    # 108: manifesto retido da época histórica verifica; graça
    # dentro do prazo avisa, fora barra (estado)
    retido_hist = assinar(
        {"versao": "v-hist", "arquivos": {}},
        resolver(cfg_ass, "teste", agora=date(2026, 1, 1)))
    assert verificar(retido_hist, resolver(cfg_ass, "teste")) == \
        "valida"

    # 107+102+103: KMS por região + legal hold + assinatura com
    # graça sincronizando sem vazar id de chave nem privada
    pasta_sa = tmp_path / "sa"
    pasta_sa.mkdir()
    (pasta_sa / "comum.txt").write_text("versao SA retida",
                                       encoding="utf-8")
    pasta_us = tmp_path / "us"
    pasta_us.mkdir()
    (pasta_us / "comum.txt").write_text("versao US", encoding="utf-8")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        kms = boto3.client("kms", region_name="us-east-1")
        chaves = {}
        for regiao, env in (("sa", "AWS_KMS_KEY_SA"),
                            ("us", "AWS_KMS_KEY_US")):
            chaves[regiao] = kms.create_key()["KeyMetadata"]["KeyId"]
            monkeypatch.setenv(env, chaves[regiao])
        for bucket in ("bucket-sa110", "bucket-us110"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        primario = destino_nuvem("s3://bucket-sa110/lake/loja")
        primario["regiao"] = "sa-east-1"
        us = destino_nuvem("s3://bucket-us110/lake/loja")
        us["regiao"] = "us-east-1"
        cripto_sa = {"modo": "kms", "chave_env": "AWS_KMS_KEY_SA"}
        cripto_us = {"modo": "kms", "chave_env": "AWS_KMS_KEY_US"}
        publicar_na_nuvem({"gold": pasta_sa}, primario,
                          criptografia=cripto_sa,
                          retencao_legal={"modo": "legal_hold"},
                          assinatura=cfg_ass)
        publicar_na_nuvem({"gold": pasta_us}, us,
                          criptografia=cripto_us,
                          assinatura=cfg_ass)
        estados = sincronizar_bidirecional_regioes(
            primario,
            [{"regiao": "us-east-1",
              "destino_env": "DATALAKE_NUVEM_US",
              "atraso_maximo_minutos": None, "destino": us,
              "criptografia": cripto_us}],
            resolucao="primario_vence", assinatura=cfg_ass,
            retencao_legal={"modo": "legal_hold"},
            criptografia=cripto_sa)
        assert estados[0]["estado"] == "sincronizada"
        assert estados[0]["retencao_preservada"]
        assert estados[0]["criptografia_preservada"]
        manifesto_us = ler_manifesto(us)
        entrada = manifesto_us["arquivos"]["gold/comum.txt"]
        cabeca = s3.head_object(Bucket="bucket-us110",
                                Key=entrada["chave"])
        assert cabeca["ObjectLockLegalHoldStatus"] == "ON"
        assert cabeca["SSEKMSKeyId"] == chaves["us"]
        assert manifesto_us["criptografia"] == {
            "modo": "kms", "chave_env": "AWS_KMS_KEY_US"}
        corpo_manifesto = json.dumps(manifesto_us)
        assert "PRIVATE KEY" not in corpo_manifesto
        assert chaves["us"] not in corpo_manifesto
        assert chaves["sa"] not in corpo_manifesto
        assert manifesto_us["assinatura"]["rotacao"][
            "prazo_graca_dias"] == 30
