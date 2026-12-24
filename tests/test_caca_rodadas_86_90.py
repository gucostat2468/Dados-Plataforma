"""Caça a defeitos, rodadas 86-90: regressões de cada frente."""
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


# --- Rodada 86: OLS declarado por papel (objeto oculto) ------------------

def test_rodada86_ols_objetos_ocultos_por_papel_e_dinamico_recusado(
        tmp_path):
    # Antes, objetos_ocultos era campo desconhecido: só dava para
    # ocultar coluna a coluna, tabela inteira (ex.: fato de custo, mapa
    # de acesso) não tinha declaração — e "OLS dinâmico" (coluna que
    # some só para uma pessoa) não existe no Power BI: OLS é por papel.
    # Declarar isso precisa reprovar nomeando o limite, não virar
    # promessa silenciosa de vazamento.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {
        "vendedor": {
            "descricao": "Não vê custo",
            "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                         "valores": ["Sul"]}],
            "objetos_ocultos": ["fato_vendas.custo"]},
        "auditor": {"objetos_ocultos": ["dim_regiao"]}}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, 2, -1],
        "regiao": ["Sul", "Norte", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "valor": [100.0], "custo": [40.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    arquivo = tmp_path / "loja_seguranca_rls.md"
    texto_seg = arquivo.read_text(encoding="utf-8")
    assert "fato_vendas.custo" in texto_seg
    assert "Tabelas ocultas para este papel (OLS)" in texto_seg
    assert "`dim_regiao`" in texto_seg
    # limite nomeado: OLS é por papel, não por pessoa dentro do papel
    assert "OLS é por papel" in texto_seg
    assert "não existe coluna que some só para uma pessoa" in texto_seg
    assert "objetos ocultos" in texto

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    def papel(copia, nome="vendedor"):
        return copia["seguranca"]["papeis"][nome]

    # OLS dinâmico/por usuário: recusado nomeando o limite
    assert any("OLS é por papel" in p and "dinâmico" in p
               for p in problemas(lambda c: papel(c).update(
                   ols_dinamico={"coluna": "fato_vendas.custo"})))
    assert any("OLS é por papel" in p for p in problemas(
        lambda c: papel(c).update(
            colunas_ocultas_dinamicas=["fato_vendas.custo"])))
    # objeto inexistente / coluna inexistente não protege nada
    assert any("não protege nada" in p for p in problemas(
        lambda c: papel(c).update(objetos_ocultos=["fato_custo"])))
    assert any("não protege nada" in p for p in problemas(
        lambda c: papel(c).update(
            objetos_ocultos=["fato_vendas.margem"])))
    # chave de relacionamento oculta quebra a relação do papel
    assert any("chave de relacionamento" in p for p in problemas(
        lambda c: papel(c).update(
            objetos_ocultos=["fato_vendas.sk_regiao"])))
    # redundância: coluna dentro de tabela já oculta / repetida
    assert any("já está oculta" in p for p in problemas(
        lambda c: papel(c).update(
            objetos_ocultos=["fato_vendas", "fato_vendas.custo"])))
    assert any("repetido" in p for p in problemas(
        lambda c: papel(c).update(
            objetos_ocultos=["fato_vendas.custo",
                             "fato_vendas.custo"])))
    assert any("já está oculta" in p for p in problemas(
        lambda c: papel(c).update(
            colunas_ocultas=["fato_vendas.custo"])))
    # filtro em tabela oculta: contradição (filtra o que não enxerga)
    assert any("oculta e filtrada" in p for p in problemas(
        lambda c: papel(c).update(objetos_ocultos=["dim_regiao"])))
    # calendário inteiro oculto quebra as medidas de tempo do papel
    assert any("dim_calendario" in p and "tempo" in p
               for p in problemas(lambda c: papel(
                   c, "auditor").update(
                       objetos_ocultos=["dim_calendario"])))
    # esconder tudo: papel sem nada visível é erro de declaração
    assert any("nada visível" in p for p in problemas(
        lambda c: papel(c, "auditor").update(
            objetos_ocultos=["dim_regiao", "fato_vendas",
                             "dim_calendario"])))


# --- Rodada 87: assinatura assimétrica do manifesto ----------------------

def test_rodada87_assinatura_ed25519_par_no_ambiente_e_rotacao(
        tmp_path, monkeypatch):
    # Antes, algoritmo ed25519 e chave_privada_env/chave_publica_env
    # eram campo desconhecido: só existia HMAC, em que quem verifica
    # precisa da MESMA chave secreta de quem assina — auditor/terceiro
    # com a chave para conferir também assina manifesto adulterado.
    import copy
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import (gerar_par_chaves, resolver,
                                       verificar)
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {"assinatura": {
        "algoritmo": "ed25519",
        "chave_privada_env": "DATALAKE_ASSINATURA_PRIVADA",
        "chave_publica_env": "DATALAKE_ASSINATURA_PUBLICA"}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    def ass(copia):
        return copia["nuvem"]["assinatura"]

    # chave literal no YAML / mistura de algoritmos reprova
    assert any("chave_privada_env" in p for p in problemas(
        lambda c: ass(c).update(
            chave_privada_env="-----BEGIN " + "PRIVATE KEY-----abc")))
    assert any("hmac" in p for p in problemas(
        lambda c: ass(c).update(chave_env="DATALAKE_CHAVE")))
    assert any("chave_publica_env" in p for p in problemas(
        lambda c: ass(c).pop("chave_publica_env")))
    assert any("diferente" in p for p in problemas(
        lambda c: ass(c).update(
            chave_publica_env="DATALAKE_ASSINATURA_PRIVADA")))

    privada, publica = gerar_par_chaves()
    cfg = projeto["nuvem"]["assinatura"]
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "dados.txt").write_text("foto boa", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-lake")
        destino = destino_nuvem("s3://bucket-lake/lake/loja")

        # sem privada no ambiente: nada sobe
        monkeypatch.delenv("DATALAKE_ASSINATURA_PRIVADA",
                           raising=False)
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica)
        with pytest.raises(ErroNuvem, match="não está definida"):
            publicar_na_nuvem({"gold": pasta}, destino, assinatura=cfg)
        assert ler_manifesto(destino) is None

        # par trocado (pública de outro par): reprova antes de subir
        _outra_privada, outra_publica = gerar_par_chaves()
        monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada)
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", outra_publica)
        with pytest.raises(ErroNuvem, match="não é o par"):
            publicar_na_nuvem({"gold": pasta}, destino, assinatura=cfg)
        assert ler_manifesto(destino) is None

        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica)
        primeira = publicar_na_nuvem({"gold": pasta}, destino,
                                     assinatura=cfg)
        manifesto = ler_manifesto(destino)
        assert manifesto["assinatura"]["algoritmo"] == "ed25519"
        assert manifesto["assinatura"]["impressao_digital"]
        # privada nunca vai para manifesto nem resultado
        assert privada not in json.dumps(manifesto)
        assert "PRIVATE KEY" not in json.dumps(manifesto)
        assert "PRIVATE KEY" not in json.dumps(primeira)
        # verificação só com a pública (auditor sem a privada)
        monkeypatch.delenv("DATALAKE_ASSINATURA_PRIVADA")
        so_publica = resolver(cfg, "teste", exigir_privada=False)
        assert verificar(manifesto, so_publica) == "valida"
        adulterado = copy.deepcopy(manifesto)
        adulterado["versao"] = "19990101T000000000000-deadbeef"
        assert verificar(adulterado, so_publica) == "invalida"
        # pública errada não valida
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", outra_publica)
        assert verificar(manifesto, resolver(
            cfg, "teste", exigir_privada=False)) == "invalida"

        # rotação: verifica a pública anterior, assina com o par novo
        privada2, publica2 = gerar_par_chaves()
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA_ANTIGA", publica)
        monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada2)
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica2)
        cfg_rotacao = {**cfg, "chave_publica_env_anterior":
                       "DATALAKE_ASSINATURA_PUBLICA_ANTIGA"}
        segunda = publicar_na_nuvem({"gold": pasta}, destino,
                                    assinatura=cfg_rotacao)
        manifesto2 = ler_manifesto(destino)
        assert manifesto2["versao"] == segunda["versao"]
        assert manifesto2["assinatura"]["impressao_digital"] != \
            manifesto["assinatura"]["impressao_digital"]
        assert verificar(manifesto2,
                         resolver(cfg_rotacao, "teste")) == "valida"
        # sem declarar a anterior, manifesto do par antigo não confere
        monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica2)
        assert verificar(manifesto, resolver(
            cfg, "teste", exigir_privada=False)) == "invalida"


# --- Rodada 88: semana de trabalho por região/equipe ---------------------

def test_rodada88_semana_por_regiao_e_equipe_feriado_local_e_dax(
        tmp_path):
    # Antes, semana_trabalho dentro de eventos.regionais e equipes
    # dentro de analise.semana_trabalho eram campo desconhecido: uma
    # régua só para o projeto inteiro — SP trabalhando sábado e a
    # equipe de varejo idem comparavam "por dia útil" com a régua do
    # escritório (segunda a quinta).
    import copy

    import pandas as pd

    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.semana_trabalho import (
        equipes_declaradas, semanas_regionais_declaradas)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["analise"] = {"semana_trabalho": {
        "dias_uteis": ["seg", "ter", "qua", "qui"],
        "equipes": {
            "varejo": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                      "sex", "sab"]},
            "escritorio": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                          "sex"]}}}}
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 1, "dia": 9}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-05", "2026-01-09", "2026-01-10",
                            "2026-01-11"])  # seg, sex, sáb, dom
    calendario, _ = construir_calendario(
        datas, [], regionais=carregar_eventos_regionais(projeto, RAIZ),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto))
    cal = calendario.set_index("data")
    sex = pd.Timestamp("2026-01-09")
    sab = pd.Timestamp("2026-01-10")
    dom = pd.Timestamp("2026-01-11")
    # régua global seg-qui: sexta e sábado fora
    assert not cal.loc[sex, "dia_util"]
    assert not cal.loc[sab, "dia_util"]
    # SP trabalha sábado, mas sexta é feriado local
    assert cal.loc[sab, "dia_trabalho_sp"]
    assert cal.loc[sab, "dia_util_sp"]
    assert cal.loc[sex, "dia_trabalho_sp"]
    assert not cal.loc[sex, "dia_util_sp"]
    assert cal.loc[sex, "eh_feriado_sp"]
    # equipes: varejo sábado sim, domingo não; escritório sexta sim
    assert cal.loc[sab, "dia_util_equipe_varejo"]
    assert not cal.loc[dom, "dia_util_equipe_varejo"]
    assert cal.loc[sex, "dia_util_equipe_escritorio"]
    assert not cal.loc[sab, "dia_util_equipe_escritorio"]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": datas[:1], "sk_regiao": [1],
        "valor": [100.0], "custo": [40.0]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "dia_util_sp" in texto and "sábado" in texto
    assert "dia_util_equipe_varejo" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "dia_util_sp" in dax and "dia_util_equipe_varejo" in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    # régua regional/equipe igual à global: declaração inútil
    assert any("mesma régua" in p for p in problemas(
        lambda c: c["eventos"]["regionais"]["sp"].update(
            semana_trabalho={"dias_uteis": ["seg", "ter", "qua",
                                            "qui"]})))
    assert any("mesma régua" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"]["equipes"].update(
            varejo={"dias_uteis": ["seg", "ter", "qua", "qui"]})))
    assert any("dia desconhecido" in p for p in problemas(
        lambda c: c["eventos"]["regionais"]["sp"].update(
            semana_trabalho={"dias_uteis": ["seg", "feriado"]})))
    assert any("slug" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"]["equipes"].update(
            {"Varejo SP": {"dias_uteis": ["sab"]}})))
    assert any("campo desconhecido" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"]["equipes"][
            "varejo"].update(turno="noite")))


# --- Rodada 89: replicação de objetos entre buckets com retenção ---------

def test_rodada89_replicacao_objetos_preserva_retencao_e_falha_parcial(
        tmp_path, monkeypatch):
    # Antes, nuvem.replicacao_objetos era campo desconhecido: a
    # replicação existente republicava do disco local — objeto sob
    # legal hold copiado na mão para outro bucket chegava SEM a trava
    # (downgrade silencioso da retenção) e falha no meio deixava
    # manifesto apontando para cópia incompleta.
    import copy
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem,
                                  replicar_objetos)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {"replicacao_objetos": {
        "destino_env": "DATALAKE_NUVEM_OBJETOS",
        "preservar_retencao_legal": True}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("preservar_retencao_legal" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_objetos"].update(
            preservar_retencao_legal=False)))
    assert any("apagar" in p or "campo desconhecido" in p
               for p in problemas(
                   lambda c: c["nuvem"]["replicacao_objetos"].update(
                       apagar_origem=True)))
    assert any("OU" in p for p in problemas(
        lambda c: c["nuvem"].update(
            replicacao={"destino_env": "DATALAKE_NUVEM_REPLICA"})))
    assert any("DATALAKE_NUVEM" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_objetos"].update(
            destino_env="DATALAKE_NUVEM")))

    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto a", encoding="utf-8")
    (pasta / "b.txt").write_text("foto b", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-origem", "bucket-destino"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        origem = destino_nuvem("s3://bucket-origem/lake/loja")
        destino = destino_nuvem("s3://bucket-destino/lake/loja")
        publicado = publicar_na_nuvem(
            {"gold": pasta}, origem,
            retencao_legal={"modo": "legal_hold"})
        manifesto_origem = ler_manifesto(origem)

        resultado = replicar_objetos(origem, destino)
        assert resultado["estado"] == "replicada"
        assert resultado["objetos"] == 2
        assert resultado["versao_origem"] == publicado["versao"]
        manifesto_destino = ler_manifesto(destino)
        assert manifesto_destino["versao"] == publicado["versao"]
        assert manifesto_destino["replicacao_objetos"]["origem"] == \
            origem["endereco"]
        for relativo, entrada in manifesto_destino["arquivos"].items():
            assert entrada["chave"].startswith("lake/loja/versoes/")
            corpo = s3.get_object(Bucket="bucket-destino",
                                  Key=entrada["chave"])["Body"].read()
            assert corpo.decode() in ("foto a", "foto b")
            cabeca = s3.head_object(Bucket="bucket-destino",
                                    Key=entrada["chave"])
            # legal hold preservado na cópia, não downgrade silencioso
            assert cabeca["ObjectLockLegalHoldStatus"] == "ON"
        # origem intacta
        assert ler_manifesto(origem)["versao"] == publicado["versao"]

        # mesmo destino reprova antes de copiar
        with pytest.raises(ErroNuvem, match="mesmo"):
            replicar_objetos(origem, origem)

        # falha parcial: manifesto do destino NÃO troca, origem fica
        from motor_lake.nuvem import _cliente

        class ClienteQueFalha:
            def __init__(self, real):
                self.real = real
                self.puts = 0

            def __getattr__(self, nome):
                return getattr(self.real, nome)

            def put(self, chave, dados, **kw):
                self.puts += 1
                if self.puts == 2:
                    raise RuntimeError("rede caiu")
                return self.real.put(chave, dados, **kw)

        destino2 = destino_nuvem("s3://bucket-destino/outra/loja")
        with pytest.raises(ErroNuvem, match="parcial"):
            replicar_objetos(
                origem, destino2,
                cliente_destino=ClienteQueFalha(_cliente(destino2)))
        assert ler_manifesto(destino2) is None
        assert ler_manifesto(origem)["versao"] == publicado["versao"]

        # manifesto assinado sem assinatura declarada na cópia:
        # não copia assinatura que não confere nas chaves novas
        monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE",
                           "chave-de-teste-longa-e-aleatoria-0123")
        cfg_ass = {"algoritmo": "hmac_sha256",
                   "chave_env": "DATALAKE_ASSINATURA_CHAVE"}
        publicar_na_nuvem(
            {"gold": pasta}, origem,
            assinatura={**cfg_ass,
                        "aceitar_anterior_sem_assinatura": True})
        destino3 = destino_nuvem("s3://bucket-destino/assinada/loja")
        with pytest.raises(ErroNuvem, match="assinatura"):
            replicar_objetos(origem, destino3)
        assert ler_manifesto(destino3) is None
        replicar_objetos(origem, destino3, assinatura=cfg_ass)
        from motor_lake.assinatura import resolver, verificar
        assert verificar(ler_manifesto(destino3),
                         resolver(cfg_ass, "teste")) == "valida"
        assert json.dumps(manifesto_origem)


# --- Rodada 90: bateria final (sonda combinada 86-89 com LGPD) -----------

def test_rodada90_bateria_sonda_combinada_86_89_com_lgpd(
        tmp_path, monkeypatch):
    # Superfícies novas juntas no mesmo projeto com coluna mascarada:
    # OLS por papel, Ed25519, semana regional/de equipe e replicação
    # de objetos — nenhum dado pessoal nem chave privada pode vazar
    # para guia, arquivo de segurança, manifesto ou cópia.
    import json

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.assinatura import gerar_par_chaves, resolver, verificar
    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem, replicar_objetos)
    from motor_lake.semana_trabalho import (
        equipes_declaradas, semanas_regionais_declaradas)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["email"] = {"tipo": "texto"}
    projeto["privacidade"] = {"mascarar": ["email"]}
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "objetos_ocultos": ["fato_vendas.custo"]}}}
    projeto["analise"] = {"semana_trabalho": {
        "dias_uteis": ["seg", "ter", "qua", "qui"],
        "equipes": {"varejo": {"dias_uteis": ["seg", "ter", "qua",
                                              "qui", "sex", "sab"]}}}}
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 1, "dia": 9}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    projeto["nuvem"] = {
        "assinatura": {"algoritmo": "ed25519",
                       "chave_privada_env": "ASS_PRIVADA",
                       "chave_publica_env": "ASS_PUBLICA"},
        "replicacao_objetos": {"destino_env": "DATALAKE_OBJETOS",
                               "preservar_retencao_legal": True},
        "retencao_legal": {"modo": "legal_hold"}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-05", "2026-01-10"])
    calendario, _ = construir_calendario(
        datas, [], regionais=carregar_eventos_regionais(projeto, RAIZ),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto))
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": datas[:1], "sk_regiao": [1],
        "valor": [100.0], "custo": [40.0],
        "email": ["ana@empresa.com"]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    textos = guia.read_text(encoding="utf-8") + (
        tmp_path / "loja_seguranca_rls.md").read_text(encoding="utf-8")
    assert "objetos ocultos" in textos
    assert "dia_util_equipe_varejo" in textos
    assert "ana@empresa.com" not in textos

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("ASS_PRIVADA", privada)
    monkeypatch.setenv("ASS_PUBLICA", publica)
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "dados.txt").write_text("foto", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-a", "bucket-b"):
            s3.create_bucket(Bucket=bucket,
                             ObjectLockEnabledForBucket=True)
        origem = destino_nuvem("s3://bucket-a/lake/loja")
        destino = destino_nuvem("s3://bucket-b/lake/loja")
        publicar_na_nuvem(
            {"gold": pasta}, origem,
            assinatura=projeto["nuvem"]["assinatura"],
            retencao_legal={"modo": "legal_hold"})
        resultado = replicar_objetos(
            origem, destino,
            assinatura=projeto["nuvem"]["assinatura"])
        assert resultado["estado"] == "replicada"
        manifesto = ler_manifesto(destino)
        assert verificar(manifesto, resolver(
            projeto["nuvem"]["assinatura"], "teste",
            exigir_privada=False)) == "valida"
        bruto = json.dumps(manifesto)
        assert "PRIVATE KEY" not in bruto
        assert "ana@empresa.com" not in bruto
        entrada = next(iter(manifesto["arquivos"].values()))
        cabeca = s3.head_object(Bucket="bucket-b",
                                Key=entrada["chave"])
        assert cabeca["ObjectLockLegalHoldStatus"] == "ON"
