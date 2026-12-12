"""Caça a defeitos, rodadas 96-100: regressões de cada frente."""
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


# --- Rodada 96: segurança por medida em modelo composto ------------------

def test_rodada96_medida_oculta_com_tabela_remota_directquery(tmp_path):
    # Antes, a tabela remota declarada era "objeto inexistente" para a
    # segurança: não dava para ocultar a coluna sensível da origem nem
    # filtrar na remota, e a medida de exemplo dela (Linhas <remota>)
    # ocultada avisava "não existe no catálogo" — enquanto a tabela
    # visível deixava o papel agregar a coluna direto na origem.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.seguranca_modelo import montar_seguranca
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["modelo"]["remotas"] = {"dim_custo_remota": {
        "modo": "directquery", "origem": "ERP da empresa",
        "tabela": "dbo.custo",
        "colunas": ["produto_id", "custo_unitario"],
        "relacionamentos": [{"tabela_local": "fato_vendas",
                             "coluna_local": "id",
                             "coluna_remota": "produto_id"}]}}
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "descricao": "Não vê custo da origem",
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "objetos_ocultos": ["dim_custo_remota.custo_unitario"],
        "medidas_ocultas": ["Linhas dim_custo_remota"]}}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "valor": [100.0], "custo": [40.0]})}
    catalogo = {"medidas": [
        {"nome": "Valor total", "status": "oficial",
         "tabela": "fato_vendas",
         "dax": "Valor total = SUM(fato_vendas[valor])"}]}
    seg = montar_seguranca("loja", projeto, dims, fatos,
                           catalogo=catalogo)
    papel = seg["papeis"][0]
    # medida de exemplo da remota é reconhecida (não é inexistente)
    assert not any("não existe no catálogo" in a
                   for a in papel["avisos"])
    # mas ocultar só a medida com a remota visível vaza pela origem
    assert any("vazamento via DirectQuery" in a
               and "dim_custo_remota" in a for a in papel["avisos"])
    # objeto oculto remoto não fecha o banco de origem
    assert any("acesso direto ao banco de origem" in a
               for a in papel["avisos"])

    # ocultando a remota inteira, o vazamento some (vira redundância)
    copia = copy.deepcopy(projeto)
    copia["seguranca"]["papeis"]["vendedor"]["objetos_ocultos"] = [
        "dim_custo_remota"]
    assert validar_projetos({"loja": copia}) == []
    seg2 = montar_seguranca("loja", copia, dims, fatos,
                            catalogo=catalogo)
    assert not any("vazamento via DirectQuery" in a
                   for a in seg2["papeis"][0]["avisos"])
    assert any("redundância" in a for a in seg2["papeis"][0]["avisos"])

    # filtro RLS só na remota: válido, mas avisa que não propaga
    copia = copy.deepcopy(projeto)
    copia["seguranca"]["papeis"]["vendedor"] = {
        "filtros": [{"tabela": "dim_custo_remota",
                     "coluna": "produto_id", "valores": [1]}]}
    assert validar_projetos({"loja": copia}) == []
    seg3 = montar_seguranca("loja", copia, dims, fatos,
                            catalogo=catalogo)
    assert any("não se propaga para o fato local" in a
               for a in seg3["papeis"][0]["avisos"])
    assert "dim_custo_remota" in seg3["papeis"][0]["filtros_dax"]

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["seguranca"]["papeis"]["vendedor"])
        return validar_projetos({"loja": copia})

    # ocultar a chave do relacionamento remoto quebra a relação
    assert any("chave de relacionamento" in p for p in problemas(
        lambda papel: papel.update(
            objetos_ocultos=["dim_custo_remota.produto_id"])))
    # coluna remota inexistente continua reprovando
    assert any("não está em" in p for p in problemas(
        lambda papel: papel.update(
            objetos_ocultos=["dim_custo_remota.margem"])))
    # mapa de acesso dinâmico não pode morar na remota
    assert any("tabela remota" in p for p in problemas(
        lambda papel: papel.update(filtros=[{
            "tabela": "dim_regiao", "coluna": "regiao",
            "dinamico": {"tabela_acesso": "dim_custo_remota",
                         "coluna_identidade": "produto_id",
                         "coluna_valor": "custo_unitario",
                         "identidade": "usuario"}}])))

    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Segurança no modelo composto" in texto
    assert "vazamento via DirectQuery" in texto
    texto_seg = (tmp_path / "loja_seguranca_rls.md").read_text(
        encoding="utf-8")
    assert "`[Linhas dim_custo_remota]`" in texto_seg
    assert "dim_custo_remota.custo_unitario" in texto_seg


# --- Rodada 97: bidirecional entre regiões declarada ---------------------

def test_rodada97_bidirecional_entre_regioes_conflito_e_atraso(tmp_path):
    # Antes, bidirecional era um destino só e regiões era cópia num
    # sentido só: três regiões escrevendo divergiam e a republicação
    # de uma apagava a versão da outra sem nome nem atraso medido.
    import copy

    import boto3
    from moto import mock_aws

    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional_regioes)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {"regiao": "sa-east-1",
                        "replicacao_bidirecional": {
                            "resolucao": "manual",
                            "preservar_conflito": True,
                            "regioes": [
                                {"regiao": "us-east-1",
                                 "destino_env": "DATALAKE_NUVEM_US",
                                 "atraso_maximo_minutos": 60},
                                {"regiao": "eu-west-1",
                                 "destino_env": "DATALAKE_NUVEM_EU"}]}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["nuvem"]["replicacao_bidirecional"])
        return validar_projetos({"loja": copia})

    assert any("OU regioes" in p for p in problemas(
        lambda c: c.update(destino_env="DATALAKE_NUVEM_BI")))
    assert any("ambígua" in p for p in problemas(
        lambda c: c.update(resolucao="secundario_vence")))
    assert any("região repetida" in p for p in problemas(
        lambda c: c["regioes"].append(
            {"regiao": "us-east-1",
             "destino_env": "DATALAKE_NUVEM_US2"})))
    assert any("primário" in p for p in problemas(
        lambda c: c["regioes"][0].update(regiao="sa-east-1")))
    assert any("atraso_maximo_minutos" in p for p in problemas(
        lambda c: c["regioes"][0].update(atraso_maximo_minutos=0)))

    def pasta(nome, arquivos):
        caminho = tmp_path / nome
        caminho.mkdir()
        for arquivo, conteudo in arquivos.items():
            (caminho / arquivo).write_text(conteudo, encoding="utf-8")
        return caminho

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa97", "bucket-us97", "bucket-eu97"):
            s3.create_bucket(Bucket=bucket)
        primario = destino_nuvem("s3://bucket-sa97/lake/loja")
        primario["regiao"] = "sa-east-1"
        us = destino_nuvem("s3://bucket-us97/lake/loja")
        us["regiao"] = "us-east-1"
        eu = destino_nuvem("s3://bucket-eu97/lake/loja")
        eu["regiao"] = "eu-west-1"
        publicar_na_nuvem({"gold": pasta("sa", {
            "comum.txt": "versao SA", "so_sa.txt": "só SA"})}, primario)
        publicar_na_nuvem({"gold": pasta("us", {
            "comum.txt": "versao US", "so_us.txt": "só US"})}, us)
        publicar_na_nuvem({"gold": pasta("eu", {
            "comum.txt": "versao EU", "so_eu.txt": "só EU"})}, eu)

        regioes = [
            {"regiao": "us-east-1", "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": 60, "destino": us},
            {"regiao": "eu-west-1", "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": None, "destino": eu},
            {"regiao": "ap-south-1",
             "destino_env": "DATALAKE_NUVEM_AP",
             "atraso_maximo_minutos": None, "destino": None}]
        # relógio falso: a primeira região "demora" 2h na sincronização
        relogio_falso = {"agora": 0.0, "chamadas": 0}

        def relogio():
            relogio_falso["chamadas"] += 1
            if relogio_falso["chamadas"] == 2:
                relogio_falso["agora"] = 7200.0
            return relogio_falso["agora"]

        estados = sincronizar_bidirecional_regioes(
            primario, regioes, resolucao="manual", relogio=relogio)
        por_regiao = {e["regiao"]: e for e in estados}
        # conflito entre regiões nomeado por região, sem sobrescrever
        assert por_regiao["us-east-1"]["estado"] == "conflito"
        assert por_regiao["us-east-1"]["conflitos"] == ["gold/comum.txt"]
        assert "atraso" in por_regiao["us-east-1"]["aviso"]
        assert por_regiao["eu-west-1"]["estado"] == "conflito"
        assert por_regiao["ap-south-1"]["estado"] == "nao_configurada"

        def conteudo(bucket, manifesto, relativo):
            chave = manifesto["arquivos"][relativo]["chave"]
            return s3.get_object(Bucket=bucket, Key=chave)[
                "Body"].read().decode()

        man_sa = ler_manifesto(primario)
        man_us = ler_manifesto(us)
        man_eu = ler_manifesto(eu)
        # o que não conflita convergiu nos três lados
        for manifesto in (man_sa, man_us, man_eu):
            assert {"gold/so_sa.txt", "gold/so_us.txt",
                    "gold/so_eu.txt"} <= set(manifesto["arquivos"])
        # nenhuma região perdeu a sua versão do conflito
        assert conteudo("bucket-sa97", man_sa, "gold/comum.txt") == \
            "versao SA"
        assert conteudo("bucket-us97", man_us, "gold/comum.txt") == \
            "versao US"
        assert conteudo("bucket-eu97", man_eu, "gold/comum.txt") == \
            "versao EU"
        # manifesto nomeia a região do outro lado da sincronização
        assert man_eu["sincronizacao"]["regiao_outro_lado"] == \
            "sa-east-1"

        # resolução declarada converge as três, perdedores preservados
        estados = sincronizar_bidirecional_regioes(
            primario, regioes[:2], resolucao="primario_vence")
        assert [e["estado"] for e in estados] == ["sincronizada"] * 2
        for bucket, destino in (("bucket-us97", us),
                                ("bucket-eu97", eu)):
            manifesto = ler_manifesto(destino)
            assert conteudo(bucket, manifesto, "gold/comum.txt") == \
                "versao SA"
            assert manifesto["sincronizacao"][
                "conflitos_resolvidos"]
        # convergido: de novo não copia nada
        estados = sincronizar_bidirecional_regioes(
            primario, regioes[:2], resolucao="manual")
        assert all(e["estado"] == "sincronizada" and not e["copiados"]
                   for e in estados)


# --- Rodada 98: rotação Ed25519 assistida declarada ----------------------

def test_rodada98_rotacao_ed25519_assistida_janela_e_antigo(
        tmp_path, monkeypatch):
    # Antes, rotacao com ed25519 reprovava e a troca do par era só
    # manual sem época nem janela: o mesmo par assinava para sempre
    # sem ninguém ser avisado, e a pública anterior confiável também.
    import copy
    import json
    from datetime import date, timedelta

    import boto3
    from moto import mock_aws

    from motor_lake.assinatura import (assinar, estado_rotacao,
                                       gerar_par_chaves, registro,
                                       resolver, verificar)
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    privada1, publica1 = gerar_par_chaves()
    privada2, publica2 = gerar_par_chaves()
    monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada1)
    monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica1)
    cfg = {"algoritmo": "ed25519",
           "chave_privada_env": "DATALAKE_ASSINATURA_PRIVADA",
           "chave_publica_env": "DATALAKE_ASSINATURA_PUBLICA",
           "rotacao": {"intervalo_dias": 90,
                       "janela_sobreposicao_dias": 14}}
    projeto = _projeto_base()
    projeto["nuvem"] = {"assinatura": copy.deepcopy(cfg)}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["nuvem"]["assinatura"])
        return validar_projetos({"loja": copia})

    assert any("janela_sobreposicao_dias" in p for p in problemas(
        lambda a: a["rotacao"].update(janela_sobreposicao_dias=91)))
    assert any("chave_env" in p for p in problemas(
        lambda a: a.update(
            chave_env_anterior="DATALAKE_ASSINATURA_ANTIGA")))

    dia0 = date(2026, 1, 1)
    resolvida0 = resolver(cfg, "teste", agora=dia0)
    manifesto = assinar({"versao": "v1", "arquivos": {}}, resolvida0)
    rot = manifesto["assinatura"]["rotacao"]
    assert rot["modo"] == "assistida" and rot["intervalo_dias"] == 90
    assert rot["proxima_rotacao_em"] > dia0.isoformat()
    assert verificar(manifesto, resolvida0) == "valida"
    assert estado_rotacao(manifesto, resolvida0) == "atual"
    # privada nunca vai para o manifesto nem para o registro
    assert "PRIVATE KEY" not in json.dumps(manifesto)
    assert registro(resolvida0)["rotacao"]["modo"] == "assistida"
    assert "PRIVATE KEY" not in json.dumps(registro(resolvida0))

    fim_epoca = date.fromisoformat(rot["proxima_rotacao_em"])
    # época vencida com o MESMO par: rotação devida (assistida avisa)
    devida = resolver(cfg, "teste", agora=fim_epoca + timedelta(days=7))
    assert verificar(manifesto, devida) == "valida"
    assert estado_rotacao(manifesto, devida) == "rotacao_devida"

    # par trocado + pública anterior declarada: antigo verificável e,
    # dentro da janela, pode ser base de publicação
    monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada2)
    monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica2)
    monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA_ANTIGA", publica1)
    cfg2 = {**cfg,
            "chave_publica_env_anterior":
                "DATALAKE_ASSINATURA_PUBLICA_ANTIGA"}
    dentro = resolver(cfg2, "teste",
                      agora=fim_epoca + timedelta(days=7))
    assert verificar(manifesto, dentro) == "valida"
    assert estado_rotacao(manifesto, dentro) == "anterior_na_janela"
    novo = assinar({"versao": "v2", "arquivos": {}}, dentro)
    assert novo["assinatura"]["impressao_digital"] != \
        manifesto["assinatura"]["impressao_digital"]
    assert novo["assinatura"]["rotacao"]["epoca"] == rot["epoca"] + 1

    # fora da janela: antigo continua verificável (leitura), mas não
    # vira base de publicação; adulterado continua inválido
    fora = resolver(cfg2, "teste",
                    agora=fim_epoca + timedelta(days=30))
    assert verificar(manifesto, fora) == "valida"
    assert estado_rotacao(manifesto, fora) == \
        "anterior_fora_da_janela"
    adulterado = copy.deepcopy(manifesto)
    adulterado["versao"] = "vX"
    assert verificar(adulterado, fora) == "invalida"
    # sem declarar a anterior, o antigo não verifica com o par novo
    sem_anterior = resolver(cfg, "teste",
                            agora=fim_epoca + timedelta(days=7))
    assert verificar(manifesto, sem_anterior) == "invalida"
    # auditor só com a pública anterior verifica sem segredo
    auditor = resolver(
        {"algoritmo": "ed25519",
         "chave_publica_env": "DATALAKE_ASSINATURA_PUBLICA",
         "chave_publica_env_anterior":
             "DATALAKE_ASSINATURA_PUBLICA_ANTIGA",
         "rotacao": cfg["rotacao"]},
        "auditoria", exigir_privada=False,
        agora=fim_epoca + timedelta(days=30))
    assert verificar(manifesto, auditor) == "valida"

    # ponta a ponta no espelho: publica, manifesto registra a
    # rotação assistida e a privada não aparece
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-98")
        destino = destino_nuvem("s3://bucket-98/lake/loja")
        resultado = publicar_na_nuvem({"gold": pasta}, destino,
                                      assinatura=cfg2)
        manifesto_nuvem = ler_manifesto(destino)
        assert manifesto_nuvem["assinatura"]["rotacao"]["modo"] == \
            "assistida"
        assert "PRIVATE KEY" not in json.dumps(manifesto_nuvem)
        assert resultado["assinatura"]["rotacao"]["modo"] == \
            "assistida"


# --- Rodada 99: composto com turno noturno cruzando feriado local --------

def test_rodada99_composto_turno_noturno_cruzando_feriado_local(tmp_path):
    # Antes, a medida de dias úteis da régua composta filtrava o
    # calendário pela data CIVIL do fato: o turno da noite começado
    # na véspera útil e cruzando o feriado local tinha a madrugada
    # excluída, e o turno começado no feriado entrava pela madrugada
    # do dia útil seguinte — o dia útil composto é do dia em que o
    # turno começou (data operacional).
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
                                "mes": 1, "dia": 9}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    projeto["analise"] = {
        "semana_trabalho": {
            "equipes": {"varejo": {"dias_uteis": [
                "seg", "ter", "qua", "qui", "sex", "sab"]}},
            "compostas": {"sp_varejo_a": {
                "regiao": "sp", "equipe": "varejo",
                "escala": "equipe_a"}}},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}},
            # âncora 06: equipe_a trabalha 08 (véspera), folga 09
            "escala": {"tipo": "12x36", "ancora": "2026-01-06",
                       "equipes": {
                           "equipe_a": {"deslocamento_dias": 0},
                           "equipe_b": {"deslocamento_dias": 1}}}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-08", "2026-01-09", "2026-01-10"])
    calendario, _ = construir_calendario(
        datas, [],
        regionais=carregar_eventos_regionais(projeto, RAIZ),
        turnos=turnos_declarados(projeto),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto),
        compostas=compostas_declaradas(projeto))
    cal = calendario.set_index("data")
    coluna = "dia_util_composto_sp_varejo_a"
    # qui 08: varejo/SP trabalham, escala trabalha, sem feriado
    assert cal.loc[pd.Timestamp("2026-01-08"), coluna]
    # sex 09: feriado local (e folga da escala) -> não útil composto
    assert cal.loc[pd.Timestamp("2026-01-09"), "eh_feriado_sp"]
    assert not cal.loc[pd.Timestamp("2026-01-09"), coluna]

    # turno da noite da véspera: 23:30 do dia 08 e 02:30 do feriado
    # pertencem ao mesmo dia operacional 08 (útil composto)
    fato = pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2026-01-08", "2026-01-09"]),
        "hora_registro": ["23:30", "02:30"], "valor": [100.0, 50.0]})
    aplicado = aplicar_no_fato(fato, turnos_declarados(projeto))
    assert list(aplicado["turno"]) == ["noite", "noite"]
    assert list(aplicado["data_operacional"]) == [
        pd.Timestamp("2026-01-08")] * 2

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": fato["data"], "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": fato["hora_registro"],
        "turno": aplicado["turno"],
        "data_operacional": aplicado["data_operacional"]})}
    catalogo = montar_catalogo("loja", projeto, dims, fatos, calendario)
    compostas_dax = [m for m in catalogo["medidas"]
                     if coluna in m["dax"]]
    assert compostas_dax
    em_dias = [m for m in compostas_dax
               if "em dias úteis (composto" in m["nome"]]
    assert em_dias
    for medida in em_dias:
        # lê a data operacional, não a civil via calendário
        assert "TREATAS" in medida["dax"]
        assert "data_operacional" in medida["dax"]
        assert "REMOVEFILTERS" in medida["dax"]
        assert "data operacional" in medida["responde"]
    por_dia = [m for m in catalogo["medidas"]
               if "por dia útil (composto" in m["nome"]]
    assert por_dia and all(coluna in m["dax"] for m in por_dia)

    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "data_operacional" in texto
    assert "cruzando o feriado local" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "TREATAS" in dax and coluna in dax


# --- Rodada 100: bateria final completa ----------------------------------

def test_rodada100_bateria_superficies_96_99_com_lgpd(tmp_path,
                                                      monkeypatch):
    # Sonda combinada das superfícies novas com LGPD no mesmo projeto:
    # medida/objeto oculto em remota DirectQuery + bidirecional entre
    # regiões + rotação Ed25519 assistida + composta com turno
    # noturno cruzando feriado local, com coluna mascarada — nenhum
    # dado pessoal nem chave privada pode vazar para guia/arquivos/
    # manifesto, e as regiões convergem sem sobrescrever conflito.
    import json

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.assinatura import (gerar_par_chaves, resolver,
                                       verificar)
    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional_regioes)
    from motor_lake.semana_trabalho import (compostas_declaradas,
                                           equipes_declaradas,
                                           semanas_regionais_declaradas)
    from motor_lake.turnos import turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    privada, publica = gerar_par_chaves()
    monkeypatch.setenv("DATALAKE_ASSINATURA_PRIVADA", privada)
    monkeypatch.setenv("DATALAKE_ASSINATURA_PUBLICA", publica)
    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["modelo"]["remotas"] = {"dim_custo_remota": {
        "modo": "directquery", "origem": "ERP da empresa",
        "tabela": "dbo.custo",
        "colunas": ["produto_id", "custo_unitario"],
        "relacionamentos": [{"tabela_local": "fato_vendas",
                             "coluna_local": "id",
                             "coluna_remota": "produto_id"}]}}
    projeto["privacidade"] = {"mascarar": ["regiao"],
                              "mascarar_automatico": True}
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "objetos_ocultos": ["dim_custo_remota.custo_unitario"],
        "medidas_ocultas": ["Linhas dim_custo_remota"]}}}
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 1, "dia": 9}}],
        "semana_trabalho": {"dias_uteis": ["seg", "ter", "qua", "qui",
                                           "sex", "sab"]}}}}
    projeto["analise"] = {
        "semana_trabalho": {
            "equipes": {"varejo": {"dias_uteis": [
                "seg", "ter", "qua", "qui", "sex", "sab"]}},
            "compostas": {"sp_varejo_a": {
                "regiao": "sp", "equipe": "varejo",
                "escala": "equipe_a"}}},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}},
            "escala": {"tipo": "12x36", "ancora": "2026-01-06",
                       "equipes": {
                           "equipe_a": {"deslocamento_dias": 0},
                           "equipe_b": {"deslocamento_dias": 1}}}}}
    assinatura = {"algoritmo": "ed25519",
                  "chave_privada_env": "DATALAKE_ASSINATURA_PRIVADA",
                  "chave_publica_env": "DATALAKE_ASSINATURA_PUBLICA",
                  "rotacao": {"intervalo_dias": 90,
                              "janela_sobreposicao_dias": 14}}
    projeto["nuvem"] = {
        "regiao": "sa-east-1", "assinatura": assinatura,
        "replicacao_bidirecional": {
            "resolucao": "manual",
            "regioes": [{"regiao": "us-east-1",
                         "destino_env": "DATALAKE_NUVEM_US",
                         "atraso_maximo_minutos": 60},
                        {"regiao": "eu-west-1",
                         "destino_env": "DATALAKE_NUVEM_EU"}]}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-08", "2026-01-09"])
    calendario, _ = construir_calendario(
        datas, [],
        regionais=carregar_eventos_regionais(projeto, RAIZ),
        turnos=turnos_declarados(projeto),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto),
        compostas=compostas_declaradas(projeto))
    assert "dia_util_composto_sp_varejo_a" in calendario.columns
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["***", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": datas, "sk_regiao": [1, 1],
        "valor": [100.0, 50.0], "custo": [40.0, 20.0],
        "hora_registro": ["23:30", "02:30"],
        "turno": ["noite", "noite"],
        "data_operacional": [datas[0], datas[0]]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    textos = guia.read_text(encoding="utf-8") + (
        tmp_path / "loja_seguranca_rls.md").read_text(
            encoding="utf-8") + (
        tmp_path / "loja_modelo_composto.md").read_text(
            encoding="utf-8") + (
        tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "vazamento via DirectQuery" in textos
    assert "dia_util_composto_sp_varejo_a" in textos
    assert "data_operacional" in textos
    assert "PRIVATE KEY" not in textos
    assert privada.strip() not in textos

    def pasta(nome, conteudo):
        caminho = tmp_path / nome
        caminho.mkdir()
        (caminho / "a.txt").write_text(conteudo, encoding="utf-8")
        return caminho

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-sa100", "bucket-us100",
                       "bucket-eu100"):
            s3.create_bucket(Bucket=bucket)
        lados = {}
        for regiao, bucket, conteudo in (
                ("sa-east-1", "bucket-sa100", "foto SA"),
                ("us-east-1", "bucket-us100", "foto US"),
                ("eu-west-1", "bucket-eu100", "foto EU")):
            destino = destino_nuvem(f"s3://{bucket}/lake/loja")
            destino["regiao"] = regiao
            lados[regiao] = destino
            publicar_na_nuvem({"gold": pasta(regiao, conteudo)},
                              destino, assinatura=assinatura)
        regioes = [
            {"regiao": "us-east-1", "destino_env": "DATALAKE_NUVEM_US",
             "atraso_maximo_minutos": 60, "destino": lados["us-east-1"]},
            {"regiao": "eu-west-1", "destino_env": "DATALAKE_NUVEM_EU",
             "atraso_maximo_minutos": None,
             "destino": lados["eu-west-1"]}]
        estados = sincronizar_bidirecional_regioes(
            lados["sa-east-1"], regioes, resolucao="manual",
            assinatura=assinatura)
        # conflito nomeado nas duas regiões, nada sobrescrito
        assert [e["estado"] for e in estados] == ["conflito"] * 2
        resolvida = resolver(assinatura, "bateria 100")
        for regiao, destino in lados.items():
            manifesto = ler_manifesto(destino)
            assert manifesto["assinatura"]["rotacao"]["modo"] == \
                "assistida"
            assert "PRIVATE KEY" not in json.dumps(manifesto)
            assert verificar(manifesto, resolvida) == "valida"
            chave = manifesto["arquivos"]["gold/a.txt"]["chave"]
            corpo = s3.get_object(
                Bucket=f"bucket-{regiao[:2]}100",
                Key=chave)["Body"].read().decode()
            assert corpo == f"foto {regiao[:2].upper()}"
        # adulterar qualquer manifesto quebra a assinatura assistida
        manifesto = ler_manifesto(lados["sa-east-1"])
        manifesto["versao"] = "adulterada"
        assert verificar(manifesto, resolvida) == "invalida"
