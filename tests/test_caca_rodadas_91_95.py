"""Caça a defeitos, rodadas 91-95: regressões de cada frente."""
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


# --- Rodada 91: segurança por medida declarada ---------------------------

def test_rodada91_medida_oculta_por_papel_e_vazamento_via_total(tmp_path):
    # Antes, medidas_ocultas era campo desconhecido: dava para ocultar
    # coluna/tabela, mas a medida oficial (Custo total, Margem %) seguia
    # visível para todo papel — e ninguém avisava que [Lucro] visível
    # referencia [Custo total] oculta e vaza a parcela por subtração.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.seguranca_modelo import montar_seguranca
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "descricao": "Não vê custo nem margem",
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "medidas_ocultas": ["Custo total"]}}}
    assert validar_projetos({"loja": projeto}) == []

    catalogo = {"medidas": [
        {"nome": "Valor total", "status": "oficial",
         "tabela": "fato_vendas", "dax": "Valor total = SUM(fato_vendas[valor])"},
        {"nome": "Custo total", "status": "oficial",
         "tabela": "fato_vendas", "dax": "Custo total = SUM(fato_vendas[custo])"},
        {"nome": "Lucro", "status": "oficial", "tabela": "fato_vendas",
         "dax": "Lucro = [Valor total] - [Custo total]"}]}
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "valor": [100.0], "custo": [40.0]})}
    seg = montar_seguranca("loja", projeto, dims, fatos,
                           catalogo=catalogo)
    papel = seg["papeis"][0]
    assert papel["medidas_ocultas"] == ["Custo total"]
    assert any("vazamento via total/DAX" in a and "Lucro" in a
               and "Custo total" in a for a in papel["avisos"])

    # medida inexistente no catálogo: avisa que não protege nada
    copia = copy.deepcopy(projeto)
    copia["seguranca"]["papeis"]["vendedor"]["medidas_ocultas"] = [
        "Margem bruta %"]
    seg2 = montar_seguranca("loja", copia, dims, fatos,
                            catalogo=catalogo)
    assert any("não protege nada" in a
               for a in seg2["papeis"][0]["avisos"])

    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    texto_seg = (tmp_path / "loja_seguranca_rls.md").read_text(
        encoding="utf-8")
    assert "Medidas ocultas para este papel" in texto_seg
    assert "`[Custo total]`" in texto_seg
    assert "medidas ocultas" in texto

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["seguranca"]["papeis"]["vendedor"])
        return validar_projetos({"loja": copia})

    # dinâmico por pessoa: recusado como o OLS dinâmico
    assert any("OLS é por papel" in p for p in problemas(
        lambda papel: papel.update(
            medidas_ocultas_dinamicas=["Custo total"])))
    # nome com colchete é referência DAX, não nome de medida
    assert any("não é nome de medida" in p for p in problemas(
        lambda papel: papel.update(
            medidas_ocultas=["[Custo total]"])))
    # repetida só mudando a caixa
    assert any("repetida" in p for p in problemas(
        lambda papel: papel.update(
            medidas_ocultas=["Custo total", "custo total"])))
    # lista vazia não declara nada
    assert any("1 a 50" in p for p in problemas(
        lambda papel: papel.update(medidas_ocultas=[])))


# --- Rodada 92: replicação bidirecional/conflito declarada ---------------

def test_rodada92_bidirecional_conflito_sem_perder_dado(tmp_path):
    # Antes, nuvem.replicacao_bidirecional era campo desconhecido: dois
    # buckets escritos por lados diferentes divergiam em silêncio e a
    # cópia manual de um lado apagava a versão do outro sem registro.
    import copy

    import boto3
    from moto import mock_aws

    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {"replicacao_bidirecional": {
        "destino_env": "DATALAKE_NUVEM_BIDIRECIONAL",
        "resolucao": "manual", "preservar_conflito": True}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("resolucao" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_bidirecional"].pop(
            "resolucao")))
    assert any("preservar_conflito" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_bidirecional"].update(
            preservar_conflito=False)))
    assert any("nunca apaga" in p for p in problemas(
        lambda c: c["nuvem"]["replicacao_bidirecional"].update(
            apagar_perdedor=True)))
    assert any("OU" in p for p in problemas(
        lambda c: c["nuvem"].update(replicacao_objetos={
            "destino_env": "DATALAKE_NUVEM_OBJETOS"})))

    def pasta(nome, arquivos):
        caminho = tmp_path / nome
        caminho.mkdir()
        for arquivo, conteudo in arquivos.items():
            (caminho / arquivo).write_text(conteudo, encoding="utf-8")
        return caminho

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-a", "bucket-b"):
            s3.create_bucket(Bucket=bucket)
        lado_a = destino_nuvem("s3://bucket-a/lake/loja")
        lado_b = destino_nuvem("s3://bucket-b/lake/loja")
        publicar_na_nuvem({"gold": pasta("a", {
            "comum.txt": "versao A", "so_a.txt": "só A"})}, lado_a)
        publicar_na_nuvem({"gold": pasta("b", {
            "comum.txt": "versao B", "so_b.txt": "só B"})}, lado_b)

        def conteudo(bucket, manifesto, relativo):
            chave = manifesto["arquivos"][relativo]["chave"]
            return s3.get_object(Bucket=bucket, Key=chave)[
                "Body"].read().decode()

        # manual: sincroniza o que não conflita, não sobrescreve o
        # conflito e nomeia — nenhum dos dois perde a sua versão
        resultado = sincronizar_bidirecional(lado_a, lado_b,
                                             resolucao="manual")
        assert resultado["estado"] == "conflito"
        assert resultado["conflitos"] == ["gold/comum.txt"]
        man_a, man_b = ler_manifesto(lado_a), ler_manifesto(lado_b)
        assert set(man_a["arquivos"]) == {
            "gold/comum.txt", "gold/so_a.txt", "gold/so_b.txt"}
        assert set(man_b["arquivos"]) == set(man_a["arquivos"])
        assert conteudo("bucket-a", man_a, "gold/comum.txt") == \
            "versao A"
        assert conteudo("bucket-b", man_b, "gold/comum.txt") == \
            "versao B"
        assert man_a["sincronizacao"]["conflitos"] == ["gold/comum.txt"]

        # resolução declarada: primário vence, perdedor preservado
        # nos dois lados (nunca perder dado)
        resultado = sincronizar_bidirecional(
            lado_a, lado_b, resolucao="primario_vence")
        assert resultado["estado"] == "sincronizada"
        man_a, man_b = ler_manifesto(lado_a), ler_manifesto(lado_b)
        assert conteudo("bucket-b", man_b, "gold/comum.txt") == \
            "versao A"
        preservados = man_b["sincronizacao"]["conflitos_resolvidos"]
        assert len(preservados) == 1
        corpo = s3.get_object(
            Bucket="bucket-b",
            Key=preservados[0]["chave"])["Body"].read().decode()
        assert corpo == "versao B"
        assert man_a["sincronizacao"]["conflitos_resolvidos"]
        # convergido: sincronizar de novo não copia nada
        de_novo = sincronizar_bidirecional(lado_a, lado_b,
                                           resolucao="manual")
        assert de_novo["estado"] == "sincronizada"
        assert de_novo["copiados"] == []


# --- Rodada 93: rotação automática de chave de assinatura ----------------

def test_rodada93_rotacao_automatica_janela_e_manifesto_antigo(
        monkeypatch):
    # Antes, assinatura.rotacao era campo desconhecido: rotação era
    # manual (trocar a variável e declarar a anterior) e, sem trocar,
    # a mesma chave assinava para sempre sem época nem janela.
    import copy
    from datetime import date, timedelta

    from motor_lake.assinatura import (assinar, estado_rotacao,
                                       registro, resolver, verificar)
    from motor_lake.validacao_config import validar_projetos

    monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE",
                       "chave-mestra-de-teste-com-mais-de-32-caracteres")
    cfg = {"algoritmo": "hmac_sha256",
           "chave_env": "DATALAKE_ASSINATURA_CHAVE",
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
        lambda a: a["rotacao"].update(
            janela_sobreposicao_dias=91)))
    assert any("intervalo_dias" in p for p in problemas(
        lambda a: a["rotacao"].update(intervalo_dias=0)))
    assert any("uma régua" in p for p in problemas(
        lambda a: a.update(
            chave_env_anterior="DATALAKE_ASSINATURA_ANTIGA")))
    assert any("ed25519" in p for p in problemas(
        lambda a: a.update(algoritmo="ed25519")))

    dia0 = date(2026, 1, 1)
    resolvida0 = resolver(cfg, "teste", agora=dia0)
    manifesto = assinar({"versao": "v1", "arquivos": {}}, resolvida0)
    rot = manifesto["assinatura"]["rotacao"]
    assert rot["intervalo_dias"] == 90
    assert rot["proxima_rotacao_em"] > dia0.isoformat()
    assert verificar(manifesto, resolvida0) == "valida"
    assert estado_rotacao(manifesto, resolvida0) == "atual"
    # a chave-mestra nunca vai para o manifesto
    assert "chave-mestra" not in str(manifesto)
    assert registro(resolvida0)["rotacao"]["epoca"] == rot["epoca"]

    # época seguinte, dentro da janela: antigo verifica e pode ser base
    fim_epoca = date.fromisoformat(rot["proxima_rotacao_em"])
    dentro = resolver(cfg, "teste", agora=fim_epoca + timedelta(days=7))
    assert verificar(manifesto, dentro) == "valida"
    assert estado_rotacao(manifesto, dentro) == "anterior_na_janela"
    novo = assinar({"versao": "v2", "arquivos": {}}, dentro)
    assert novo["assinatura"]["rotacao"]["epoca"] == rot["epoca"] + 1
    assert novo["assinatura"]["valor"] != manifesto["assinatura"]["valor"]

    # fora da janela: continua verificável para leitura, mas não é
    # base de publicação (chave aposentada não vale para sempre)
    fora = resolver(cfg, "teste", agora=fim_epoca + timedelta(days=30))
    assert verificar(manifesto, fora) == "valida"
    assert estado_rotacao(manifesto, fora) == \
        "anterior_fora_da_janela"

    # adulterado continua inválido em qualquer época
    adulterado = copy.deepcopy(manifesto)
    adulterado["versao"] = "vX"
    assert verificar(adulterado, fora) == "invalida"


# --- Rodada 94: semana composta feriado local + equipe + turno -----------

def test_rodada94_semana_composta_regiao_equipe_turno(tmp_path):
    # Antes, semana_trabalho.compostas era campo desconhecido: varejo
    # de SP em escala 12x36 não tinha coluna de dia útil — a regional
    # ignorava a escala, a da equipe ignorava o feriado local e a
    # escala ignorava os dois; "por dia útil" saía com régua errada.
    import copy

    import pandas as pd

    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.semana_trabalho import (compostas_declaradas,
                                           equipes_declaradas,
                                           semanas_regionais_declaradas)
    from motor_lake.turnos import turnos_declarados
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
            "escala": {"tipo": "12x36", "ancora": "2026-01-05",
                       "equipes": {
                           "equipe_a": {"deslocamento_dias": 0},
                           "equipe_b": {"deslocamento_dias": 1}}}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-05", "2026-01-07", "2026-01-09",
                            "2026-01-10", "2026-01-11"])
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
    # seg 05: varejo trabalha, escala trabalha, sem feriado -> útil
    assert cal.loc[pd.Timestamp("2026-01-05"), coluna]
    # qua 07: idem
    assert cal.loc[pd.Timestamp("2026-01-07"), coluna]
    # sex 09: escala trabalha, mas é feriado local de SP -> não útil
    assert cal.loc[pd.Timestamp("2026-01-09"), "escala_equipe_a"]
    assert not cal.loc[pd.Timestamp("2026-01-09"), coluna]
    # sáb 10: varejo/SP trabalham, escala folga -> não útil
    assert cal.loc[pd.Timestamp("2026-01-10"),
                   "dia_util_equipe_varejo"]
    assert not cal.loc[pd.Timestamp("2026-01-10"), coluna]
    # dom 11: escala trabalha, varejo folga -> não útil
    assert cal.loc[pd.Timestamp("2026-01-11"), "escala_equipe_a"]
    assert not cal.loc[pd.Timestamp("2026-01-11"), coluna]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": datas[:1], "sk_regiao": [1],
        "valor": [100.0], "custo": [40.0],
        "hora_registro": ["23:30"]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Semana composta" in texto and coluna in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert coluna in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia["analise"]["semana_trabalho"]["compostas"]
                ["sp_varejo_a"])
        return validar_projetos({"loja": copia})

    assert any("eventos.regionais" in p for p in problemas(
        lambda c: c.update(regiao="rj")))
    assert any("equipes" in p for p in problemas(
        lambda c: c.update(equipe="atacado")))
    assert any("escala.equipes" in p for p in problemas(
        lambda c: c.update(escala="equipe_c")))
    assert any("pelo menos duas" in p for p in problemas(
        lambda c: c.update(equipe=None, escala=None)))


# --- Rodada 95: bateria de confirmação 8 ---------------------------------

def test_rodada95_bateria_superficies_91_94_com_lgpd(tmp_path,
                                                      monkeypatch):
    # Sonda combinada das superfícies novas com LGPD no mesmo projeto:
    # medida oculta por papel + semana composta + rotação automática +
    # bidirecional manual, com coluna mascarada — nenhum dado pessoal
    # nem chave pode vazar para guia/arquivo/manifesto, e o conflito
    # manual não pode sobrescrever nenhum lado.
    import json

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.assinatura import assinar, resolver, verificar
    from motor_lake.config import carregar_eventos_regionais
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem,
                                  sincronizar_bidirecional)
    from motor_lake.semana_trabalho import (compostas_declaradas,
                                           equipes_declaradas,
                                           semanas_regionais_declaradas)
    from motor_lake.turnos import turnos_declarados
    from motor_lake.validacao_config import validar_projetos

    segredo = "chave-mestra-bateria-95-com-mais-de-32-caracteres"
    monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE", segredo)
    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["privacidade"] = {"mascarar": ["regiao"],
                              "mascarar_automatico": True}
    projeto["seguranca"] = {"papeis": {"vendedor": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "valores": ["Sul"]}],
        "medidas_ocultas": ["Custo total"]}}}
    projeto["eventos"] = {"regionais": {"sp": {
        "nome": "São Paulo",
        "feriados": [{"evento": "Feriado paulista",
                      "regra": {"tipo": "data_fixa_anual",
                                "mes": 1, "dia": 9}}]}}}
    projeto["analise"] = {
        "semana_trabalho": {
            "equipes": {"varejo": {"dias_uteis": [
                "seg", "ter", "qua", "qui", "sex", "sab"]}},
            "compostas": {"sp_varejo": {"regiao": "sp",
                                        "equipe": "varejo"}}},
        "turnos": {
            "coluna_hora": "hora_registro",
            "turnos": {"noite": {"inicio": "22:00", "fim": "06:00"}}}}
    projeto["nuvem"] = {
        "assinatura": {"algoritmo": "hmac_sha256",
                       "chave_env": "DATALAKE_ASSINATURA_CHAVE",
                       "rotacao": {"intervalo_dias": 90,
                                   "janela_sobreposicao_dias": 14}},
        "replicacao_bidirecional": {
            "destino_env": "DATALAKE_NUVEM_BIDIRECIONAL",
            "resolucao": "manual"}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-05", "2026-01-09"])
    calendario, _ = construir_calendario(
        datas, [],
        regionais=carregar_eventos_regionais(projeto, RAIZ),
        turnos=turnos_declarados(projeto),
        semana_trabalho=projeto["analise"]["semana_trabalho"],
        semanas_regionais=semanas_regionais_declaradas(projeto),
        equipes=equipes_declaradas(projeto),
        compostas=compostas_declaradas(projeto))
    assert "dia_util_composto_sp_varejo" in calendario.columns
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1],
        "regiao": ["***", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": datas[:1], "sk_regiao": [1],
        "valor": [100.0], "custo": [40.0],
        "hora_registro": ["23:30"]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    textos = guia.read_text(encoding="utf-8") + (
        tmp_path / "loja_seguranca_rls.md").read_text(
            encoding="utf-8")
    assert "Custo total" in textos
    assert "dia_util_composto_sp_varejo" in textos
    assert segredo not in textos

    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "a.txt").write_text("foto", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        for bucket in ("bucket-a95", "bucket-b95"):
            s3.create_bucket(Bucket=bucket)
        lado_a = destino_nuvem("s3://bucket-a95/lake/loja")
        lado_b = destino_nuvem("s3://bucket-b95/lake/loja")
        assinatura = projeto["nuvem"]["assinatura"]
        publicar_na_nuvem({"gold": pasta}, lado_a,
                          assinatura=assinatura)
        publicar_na_nuvem({"gold": pasta}, lado_b,
                          assinatura=assinatura)
        resultado = sincronizar_bidirecional(
            lado_a, lado_b, resolucao="manual",
            assinatura=assinatura)
        assert resultado["estado"] == "sincronizada"
        manifesto = ler_manifesto(lado_a)
        assert manifesto["assinatura"]["rotacao"]["epoca"] >= 0
        assert segredo not in json.dumps(manifesto)
        resolvida = resolver(assinatura, "bateria 95")
        assert verificar(manifesto, resolvida) == "valida"
        # adulterar o manifesto quebra a assinatura da época
        manifesto["versao"] = "adulterada"
        assert verificar(manifesto, resolvida) == "invalida"
    # assinar direto também não grava a chave
    assinado = assinar({"versao": "v"}, resolvida)
    assert segredo not in json.dumps(assinado)
