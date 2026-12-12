"""Caça a defeitos, rodadas 61-65: regressões de cada frente."""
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


# --- Rodada 61: calculation groups/field parameters declarados ----------

def test_rodada61_grupos_parametros_conferidos_guia_e_limite(tmp_path):
    # Antes, modelo.grupos_calculo/parametros_campo eram ignorados em
    # silêncio: item sem SELECTEDMEASURE(), precedência repetida e campo
    # inexistente/mascarado passavam e nenhum guia saía.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["modelo"]["grupos_calculo"] = {
        "variacao": {"precedencia": 10, "itens": {
            "Atual": "SELECTEDMEASURE()",
            "Ano anterior": "CALCULATE(SELECTEDMEASURE(), "
                            "SAMEPERIODLASTYEAR(dim_calendario[data]))"}},
        "escala": {"precedencia": 20, "itens": {
            "Em milhares": "DIVIDE(SELECTEDMEASURE(), 1000)"}}}
    projeto["modelo"]["parametros_campo"] = {
        "eixo_recorte": {"campos": [
            {"campo": "dim_regiao.regiao", "rotulo": "Região"},
            {"campo": "dim_calendario.ano_mes", "rotulo": "Mês"}]}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2026-01-05", "2026-02-02"]),
        "sk_regiao": [1, 1], "valor": [100.0, 50.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Grupos de cálculo" in texto and "precedência maior" in texto
    assert "não é filtro" in texto
    arquivo = tmp_path / "loja_grupos_calculo_parametros.md"
    texto_gc = arquivo.read_text(encoding="utf-8")
    # precedência maior primeiro na ordem do arquivo
    assert texto_gc.index("`escala`") < texto_gc.index("`variacao`")
    assert "SELECTEDMEASURE()" in texto_gc
    assert "NAMEOF('dim_regiao'[regiao])" in texto_gc
    # DAX oficial coerente: grupo/parâmetro não viram medida oficial
    dax_oficial = (tmp_path / "loja_medidas.dax").read_text(
        encoding="utf-8")
    assert "variacao" not in dax_oficial
    assert "eixo_recorte" not in dax_oficial

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    # item sem SELECTEDMEASURE (inclusive só dentro de texto) reprova
    assert any("SELECTEDMEASURE" in p for p in problemas(
        lambda c: c["modelo"]["grupos_calculo"]["variacao"]["itens"]
        .update(Atual="SUM(fato_vendas[valor])")))
    assert any("SELECTEDMEASURE" in p for p in problemas(
        lambda c: c["modelo"]["grupos_calculo"]["variacao"]["itens"]
        .update(Atual='"SELECTEDMEASURE()"')))
    # precedência repetida/ausente reprova nomeando a ambiguidade
    assert any("ambígua" in p for p in problemas(
        lambda c: c["modelo"]["grupos_calculo"]["escala"]
        .update(precedencia=10)))
    assert any("precedencia" in p for p in problemas(
        lambda c: c["modelo"]["grupos_calculo"]["escala"]
        .pop("precedencia")))
    # colisão com tabela e campo quebrado/mascarado/chave reprovam
    assert any("colide" in p for p in problemas(
        lambda c: c["modelo"].update(parametros_campo={
            "fato_vendas": {"campos": ["dim_regiao.regiao",
                                       "dim_calendario.ano_mes"]}})))
    assert any("não está na tabela publicada" in p for p in problemas(
        lambda c: c["modelo"]["parametros_campo"]["eixo_recorte"]
        .update(campos=["dim_regiao.cidade", "dim_calendario.ano_mes"])))
    assert any("mascarada" in p for p in problemas(
        lambda c: c.update(privacidade={"mascarar": ["regiao"]})))
    assert any("chave de relacionamento" in p for p in problemas(
        lambda c: c["modelo"]["parametros_campo"]["eixo_recorte"]
        .update(campos=["dim_regiao.sk_regiao",
                        "dim_calendario.ano_mes"])))
    assert any("pelo menos 2" in p for p in problemas(
        lambda c: c["modelo"]["parametros_campo"]["eixo_recorte"]
        .update(campos=["dim_regiao.regiao"])))


# --- Rodada 62: Object Lock/legal hold na fonte e no espelho ------------

def test_rodada62_retencao_legal_fonte_espelho_e_limpeza(tmp_path,
                                                         monkeypatch):
    # Antes, retencao_legal era ignorado em silêncio: fonte baixava
    # objeto destravado achando que estava sob legal hold e o espelho
    # subia sem trava, com a limpeza podendo apagar a versão retida.
    import os
    import time

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  publicar_na_nuvem)
    from motor_lake.retencao import aplicar_retencao
    from motor_lake.validacao_config import validar_projetos

    def projeto_com(fonte):
        return {"fontes": {"arquivo_nuvem": fonte},
                "tabelas": {"vendas": {
                    "fonte": "arquivo_nuvem", "chave": "id",
                    "colunas": {"id": {"tipo": "inteiro"},
                                "valor": {"tipo": "numero"}}}}}

    base = {"tipo": "nuvem",
            "endereco": "s3://bucket-lock/entrada/vendas.csv"}
    assert validar_projetos({"loja": projeto_com(
        {**base, "retencao_legal": {"modo": "legal_hold"}})}) == []
    assert validar_projetos({"loja": {
        **projeto_com(base),
        "nuvem": {"retencao_legal": {"modo": "conformidade",
                                     "dias": 365}}}}) == []
    # prazo ambíguo/ausente e legal_hold com prazo reprovam
    assert validar_projetos({"loja": projeto_com(
        {**base, "retencao_legal": {"modo": "conformidade"}})}) != []
    assert validar_projetos({"loja": projeto_com(
        {**base, "retencao_legal": {"modo": "legal_hold",
                                    "dias": 30}})}) != []
    assert validar_projetos({"loja": projeto_com(
        {"tipo": "api", "url": "https://exemplo.com/dados",
         "retencao_legal": {"modo": "legal_hold"}})}) != []

    csv = b"id,valor\n1,10\n2,20\n"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-lock",
                         ObjectLockEnabledForBucket=True)
        # objeto destravado + legal hold declarado: não vira foto
        s3.put_object(Bucket="bucket-lock", Key="entrada/vendas.csv",
                      Body=csv)
        projeto = projeto_com(
            {**base, "retencao_legal": {"modo": "legal_hold"}})
        with pytest.raises(ErroFonteSistema, match="retenção legal"):
            extrair_fontes(projeto, tmp_path / "bronze", RAIZ)
        # com a trava no objeto, baixa e registra na linhagem
        s3.put_object(Bucket="bucket-lock", Key="entrada/vendas.csv",
                      Body=csv, ObjectLockLegalHoldStatus="ON")
        registros = extrair_fontes(projeto, tmp_path / "bronze", RAIZ)
        assert registros[0]["retencao_legal"]["modo"] == \
            "legal_hold"

        # espelho com conformidade: objetos e manifesto travados
        pasta = tmp_path / "gold"
        pasta.mkdir()
        (pasta / "dados.txt").write_text("conteudo", encoding="utf-8")
        destino = destino_nuvem("s3://bucket-lock/lake")
        resultado = publicar_na_nuvem(
            {"gold": pasta}, destino,
            retencao_legal={"modo": "conformidade", "dias": 365})
        assert resultado["retencao_legal"]["modo"] == "conformidade"
        chave = f"lake/versoes/{resultado['versao']}/gold/dados.txt"
        head = s3.head_object(Bucket="bucket-lock", Key=chave)
        assert head["ObjectLockMode"] == "COMPLIANCE"
        assert s3.head_object(Bucket="bucket-lock",
                              Key="lake/_manifesto.json")[
            "ObjectLockMode"] == "COMPLIANCE"

        # limpeza nunca apaga versão sob retenção vigente: publica
        # mais duas versões sem trava e a primeira continua lá,
        # nomeada na auditoria da limpeza
        for i in range(2):
            (pasta / "dados.txt").write_text(f"conteudo {i}",
                                             encoding="utf-8")
            ultimo = publicar_na_nuvem({"gold": pasta}, destino)
        assert s3.head_object(Bucket="bucket-lock", Key=chave)
        retidos = ultimo["limpeza"].get("retidos_legalmente") or []
        assert chave in retidos

        # bucket sem Object Lock: erro claro nomeando a trava
        s3.create_bucket(Bucket="bucket-sem-lock")
        with pytest.raises(ErroNuvem, match="Object Lock"):
            publicar_na_nuvem(
                {"gold": pasta},
                destino_nuvem("s3://bucket-sem-lock/lake"),
                retencao_legal={"modo": "legal_hold"})

    # retenção local do Bronze não apaga foto de fonte com retenção
    # legal declarada, mesmo vencida
    bronze = tmp_path / "bronze_local"
    pasta_fonte = bronze / "arquivo_nuvem"
    pasta_fonte.mkdir(parents=True)
    antiga = pasta_fonte / "arquivo_nuvem_20200101_000000.csv"
    recente = pasta_fonte / "arquivo_nuvem_20260101_000000.csv"
    for caminho in (antiga, recente):
        caminho.write_bytes(csv)
        velho = time.time() - 400 * 86400
        os.utime(caminho, (velho, velho))
    projeto_local = {
        "retencao": {"bronze_acumulado_dias": 90},
        "fontes": {"arquivo_nuvem": {
            "tipo": "nuvem", "modo": "acumular",
            "endereco": "s3://bucket-lock/entrada/vendas.csv",
            "retencao_legal": {"modo": "legal_hold"}}},
        "tabelas": {}}
    registro = aplicar_retencao("loja", projeto_local, bronze,
                                tmp_path / "controle")
    assert antiga.exists() and recente.exists()
    assert registro["bronze_apagados"] == []
    assert registro["bronze_retidos_legalmente"] == ["arquivo_nuvem"]


# --- Rodada 63: chave de partição declarada no lake ---------------------

def test_rodada63_particao_poda_schema_evolution_e_guia(tmp_path):
    # Antes, modelo.particoes era ignorado em silêncio: arquivo único,
    # sem poda de leitura e coluna mascarada como partição passava
    # (valor pessoal iria para o nome da pasta).
    import copy

    import pandas as pd
    import pytest

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario, gravar_parquet
    from motor_lake.particoes import ErroParticao, ler_particionado
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["modelo"]["particoes"] = {"fato_vendas": ["ano"],
                                      "dim_regiao": ["regiao"]}
    assert validar_projetos({"loja": projeto}) == []

    fato = pd.DataFrame({
        "id": [1, 2, 3],
        "data": pd.to_datetime(["2025-06-01", "2026-01-05",
                                "2026-02-02"]),
        "sk_regiao": [1, 1, 1], "valor": [10.0, 100.0, 50.0]})
    info = gravar_parquet(fato, tmp_path / "modelo", "fato_vendas",
                          particoes=["ano"])
    assert info["linhas"] == 3 and len(info["arquivos"]) == 2
    assert (tmp_path / "modelo" / "fato_vendas" / "ano=2026"
            / "dados.parquet").exists()
    assert not (tmp_path / "modelo" / "fato_vendas.parquet").exists()

    # poda: partição fora do filtro nem é aberta (corrompida de
    # propósito, a leitura de 2026 continua íntegra)
    (tmp_path / "modelo" / "fato_vendas" / "ano=2025"
     / "dados.parquet").write_bytes(b"lixo")
    lido = ler_particionado(tmp_path / "modelo" / "fato_vendas",
                            filtros={"ano": 2026})
    assert sorted(lido["id"]) == [2, 3]
    assert set(lido["ano"]) == {2026}
    assert lido["valor"].sum() == 150.0

    # schema evolution: partição nova com coluna a mais une com
    # vazio na antiga; tipo conflitante reprova nomeando a coluna
    evoluido = pd.DataFrame({
        "id": [4], "data": pd.to_datetime(["2027-01-10"]),
        "sk_regiao": [1], "valor": [70.0], "canal": ["online"]})
    gravar_parquet(pd.concat([fato, evoluido], ignore_index=True),
                   tmp_path / "modelo2", "fato_vendas",
                   particoes=["ano"])
    tudo = ler_particionado(tmp_path / "modelo2" / "fato_vendas")
    assert len(tudo) == 4 and "canal" in tudo.columns
    assert tudo.loc[tudo["id"] == 4, "canal"].iloc[0] == "online"
    assert pd.isna(tudo.loc[tudo["id"] == 1, "canal"].iloc[0])
    conflito = tmp_path / "modelo2" / "fato_vendas" / "ano=2028"
    conflito.mkdir(parents=True)
    pd.DataFrame({"id": [5], "valor": ["muito"]}).to_parquet(
        conflito / "dados.parquet", index=False)
    with pytest.raises(ErroParticao, match="valor"):
        ler_particionado(tmp_path / "modelo2" / "fato_vendas")

    # valor de partição com caminho não sai da pasta da tabela
    dim = pd.DataFrame({"sk_regiao": [1, 2],
                        "regiao": ["Sul", "../../fora"]})
    gravar_parquet(dim, tmp_path / "modelo", "dim_regiao",
                   particoes=["regiao"])
    assert not (tmp_path / "fora").exists()
    lido_dim = ler_particionado(tmp_path / "modelo" / "dim_regiao",
                                filtros={"regiao": "../../fora"})
    assert list(lido_dim["sk_regiao"]) == [2]

    # guia nomeia dataset e limite
    dims = {"dim_regiao": dim}
    fatos = {"fato_vendas": fato}
    calendario, _ = construir_calendario(fato["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Partições do Parquet" in texto and "ano=<valor>" in texto
    assert "nome da pasta" in texto

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("mascarada" in p and "NOME DA PASTA" in p
               for p in problemas(
                   lambda c: c.update(
                       privacidade={"mascarar": ["regiao"]})))
    assert any("medida" in p for p in problemas(
        lambda c: c["modelo"].update(
            particoes={"fato_vendas": ["valor"]})))
    assert any("uma pasta por dia" in p for p in problemas(
        lambda c: c["modelo"].update(
            particoes={"fato_vendas": ["data"]})))
    assert any("não é dimensão/fato" in p for p in problemas(
        lambda c: c["modelo"].update(
            particoes={"fato_x": ["ano"]})))
    assert any("chave de relacionamento" in p for p in problemas(
        lambda c: c["modelo"].update(
            particoes={"fato_vendas": ["sk_regiao"]})))


# --- Rodada 64: feriados regionais/municipais e dia útil local ----------

def test_rodada64_feriado_regional_dia_util_local_e_dax(tmp_path):
    # Antes, eventos.regionais era ignorado em silêncio e nem dia útil
    # nacional existia (só fim_de_semana): feriado contava como dia de
    # trabalho e o dia útil de cada cidade era o mesmo.
    import copy

    import pandas as pd

    from motor_lake import config as cfg
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    # 25/01 aniversário de SP (feriado municipal), 09/07 feriado
    # estadual; Corpus Christi removido só na região (exemplo de
    # remoção da base)
    projeto["eventos"] = {
        "feriados_br": True,
        "regionais": {"sp_capital": {
            "nome": "São Paulo (capital)",
            "remover": ["Corpus Christi"],
            "feriados": [
                {"evento": "Aniversário de São Paulo",
                 "regra": {"tipo": "data_fixa_anual", "mes": 1,
                           "dia": 25}},
                {"evento": "Revolução Constitucionalista",
                 "regra": {"tipo": "data_fixa_anual", "mes": 7,
                           "dia": 9}}]}}}
    assert validar_projetos({"loja": projeto}) == []

    datas = pd.to_datetime(["2026-01-25", "2026-06-04", "2026-07-09",
                            "2026-07-10"])
    calendario, _ = construir_calendario(
        datas, cfg.carregar_eventos(projeto, RAIZ),
        regionais=cfg.carregar_eventos_regionais(projeto, RAIZ))
    por_data = calendario.set_index("data")
    # 25/01/2026 é domingo: feriado local registrado, não útil
    assert por_data.loc["2026-01-25", "feriado_sp_capital"] == \
        "Aniversário de São Paulo"
    assert not por_data.loc["2026-01-25", "dia_util_sp_capital"]
    assert not por_data.loc["2026-01-25", "eh_feriado"]
    # Corpus Christi 04/06/2026 (quinta): feriado nacional, mas
    # removido na região -> dia útil local, não útil nacional
    assert por_data.loc["2026-06-04", "eh_feriado"]
    assert not por_data.loc["2026-06-04", "dia_util"]
    assert por_data.loc["2026-06-04", "dia_util_sp_capital"]
    # 09/07/2026 (quinta): feriado só em SP
    assert por_data.loc["2026-07-09", "dia_util"]
    assert not por_data.loc["2026-07-09", "dia_util_sp_capital"]
    assert por_data.loc["2026-07-09", "feriado_sp_capital"] == \
        "Revolução Constitucionalista"
    # sexta comum é útil nos dois
    assert por_data.loc["2026-07-10", "dia_util"]
    assert por_data.loc["2026-07-10", "dia_util_sp_capital"]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "data": pd.to_datetime(["2026-07-09",
                                              "2026-07-10"]),
        "sk_regiao": [1, 1], "valor": [100.0, 50.0]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Feriados regionais" in texto
    assert "dia_util_sp_capital" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "em dias úteis" in dax and "por dia útil" in dax
    assert "dia_util_sp_capital" in dax
    assert "sp capital" in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("slug" in p for p in problemas(
        lambda c: c["eventos"].update(
            regionais={"SP Capital": c["eventos"]["regionais"]
                       ["sp_capital"]})))
    assert any("lista não vazia" in p for p in problemas(
        lambda c: c["eventos"]["regionais"]["sp_capital"]
        .update(feriados=[])))
    assert any("tipo feriado" in p for p in problemas(
        lambda c: c["eventos"]["regionais"]["sp_capital"]["feriados"]
        [0].update(tipo="promocional")))
    assert any("regra" in p for p in problemas(
        lambda c: c["eventos"]["regionais"]["sp_capital"]["feriados"]
        [0].update(regra={"tipo": "inventada"})))


# --- Rodada 65: bateria de confirmação 5 --------------------------------
# Frentes duras repetidas inteiras fora da suíte (ataque combinado 23,
# concorrência 27, LGPD 13, invariantes 16: arquivos 11-15, 16-20,
# 21-25 e 26-30, 36 aprovados) + sonda combinada das superfícies
# 61-64 com LGPD no mesmo projeto.

def test_rodada65_sonda_combinada_61_64_com_lgpd(tmp_path):
    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake import config as cfg
    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario, gravar_parquet
    from motor_lake.nuvem import destino_nuvem, publicar_na_nuvem
    from motor_lake.particoes import ler_particionado
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = \
        {"tipo": "texto"}
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["eventos"] = {
        "feriados_br": True,
        "regionais": {"sp_capital": {
            "nome": "São Paulo (capital)",
            "feriados": [{"evento": "Aniversário de São Paulo",
                          "regra": {"tipo": "data_fixa_anual",
                                    "mes": 1, "dia": 25}}]}}}
    projeto["modelo"]["grupos_calculo"] = {
        "variacao": {"precedencia": 10,
                     "itens": {"Atual": "SELECTEDMEASURE()"}}}
    projeto["modelo"]["parametros_campo"] = {
        "eixo": {"campos": ["dim_regiao.regiao",
                            "dim_calendario.dia_util_sp_capital"]}}
    projeto["modelo"]["particoes"] = {"fato_vendas": ["ano"]}
    projeto["nuvem"] = {"retencao_legal": {"modo": "legal_hold"}}
    assert validar_projetos({"loja": projeto}) == []

    # LGPD nas superfícies novas: coluna mascarada não entra em
    # parâmetro de campo nem em partição (nome da pasta)
    import copy
    for mutacao in (
            lambda c: c["modelo"].update(parametros_campo={
                "eixo": {"campos": ["dim_regiao.regiao",
                                    "fato_vendas.cliente"]}}),
            lambda c: c["modelo"].update(
                particoes={"dim_regiao": ["cliente"]})):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        # cliente não é atributo publicado da dimensão: reprova de
        # qualquer forma, nunca entra em silêncio
        assert validar_projetos({"loja": copia}) != []

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2026-01-25", "2026-01-26"]),
        "sk_regiao": [1, 1], "valor": [100.0, 50.0]})}
    calendario, _ = construir_calendario(
        fatos["fato_vendas"]["data"],
        cfg.carregar_eventos(projeto, RAIZ),
        regionais=cfg.carregar_eventos_regionais(projeto, RAIZ))
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    textos = {p.name: p.read_text(encoding="utf-8")
              for p in tmp_path.iterdir() if p.is_file()}
    junto = "\n".join(textos.values())
    for marcador in ("Grupos de cálculo", "Partições do Parquet",
                     "Feriados regionais", "dia_util_sp_capital",
                     "em dias úteis"):
        assert marcador in junto, marcador
    # nenhum dado pessoal nas superfícies novas
    assert "Maria" not in junto and "123.456" not in junto

    # partição + espelho travado juntos: dataset sobe com legal hold
    # e a poda continua valendo na cópia local
    info = gravar_parquet(fatos["fato_vendas"], tmp_path / "modelo",
                          "fato_vendas", particoes=["ano"])
    assert info["arquivos"] == ["ano=2026/dados.parquet"]
    lido = ler_particionado(tmp_path / "modelo" / "fato_vendas",
                            filtros={"ano": 2026})
    assert lido["valor"].sum() == 150.0
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-lock",
                         ObjectLockEnabledForBucket=True)
        resultado = publicar_na_nuvem(
            {"modelo": tmp_path / "modelo"},
            destino_nuvem("s3://bucket-lock/lake"),
            retencao_legal={"modo": "legal_hold"})
        chave = (f"lake/versoes/{resultado['versao']}/modelo/"
                 "fato_vendas/ano=2026/dados.parquet")
        head = s3.head_object(Bucket="bucket-lock", Key=chave)
        assert head["ObjectLockLegalHoldStatus"] == "ON"
        manifesto = s3.get_object(
            Bucket="bucket-lock",
            Key="lake/_manifesto.json")["Body"].read().decode()
        assert "legal_hold" in manifesto
        assert "Maria" not in manifesto
