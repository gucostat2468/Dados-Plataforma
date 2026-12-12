"""Caça a defeitos, rodadas 66-70: regressões de cada frente."""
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


# --- Rodada 66: perspectivas e pastas de exibição declaradas -----------

def test_rodada66_perspectivas_pastas_ocultos_guia_e_limite(tmp_path):
    # Antes, modelo.perspectivas/pastas_exibicao eram ignorados em
    # silêncio: objeto inexistente/mascarado, pasta vazia e ordem
    # repetida passavam e a pessoa achava que a perspectiva escondia
    # dado de quem não devia ver.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["modelo"]["perspectivas"] = {
        "executiva": {"descricao": "Visão da diretoria",
                      "objetos": {
                          "fato_vendas": ["data", "valor"],
                          "dim_regiao": ["regiao"],
                          "dim_calendario": ["ano_mes", "dia_util"]}},
        "operacao": {"objetos": ["fato_vendas", "dim_regiao"]}}
    projeto["modelo"]["pastas_exibicao"] = {
        "dim_regiao": {
            "regiao": {"pasta": "Geografia", "ordem": 1},
            "sk_regiao": {"oculta": True}},
        "fato_vendas": {
            "valor": {"pasta": "Resultado\\Receita", "ordem": 1},
            "data": {"pasta": "Resultado", "ordem": 2}}}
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
    assert "Perspectivas e pastas de exibição" in texto
    assert "Perspectiva não é segurança" in texto
    assert "oculto continua no modelo" in texto
    # perspectiva com fato e sem calendário avisa no guia
    assert "sem dim_calendario" in texto
    arquivo = tmp_path / "loja_perspectivas_pastas.md"
    texto_pv = arquivo.read_text(encoding="utf-8")
    assert "executiva" in texto_pv and "Geografia" in texto_pv
    assert "oculta" in texto_pv and "RLS/OLS" in texto_pv
    # DAX oficial coerente: perspectiva/pasta não viram medida oficial
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "executiva" not in dax and "Geografia" not in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("não é dimensão/fato" in p for p in problemas(
        lambda c: c["modelo"]["perspectivas"]["executiva"]["objetos"]
        .update(fato_x=["valor"])))
    assert any("não está na tabela publicada" in p for p in problemas(
        lambda c: c["modelo"]["perspectivas"]["executiva"]["objetos"]
        .update(dim_regiao=["cidade"])))
    assert any("mascarada" in p for p in problemas(
        lambda c: c.update(privacidade={"mascarar": ["regiao"]})))
    assert any("ordem" in p and "ambígua" in p for p in problemas(
        lambda c: c["modelo"]["pastas_exibicao"]["fato_vendas"]
        .update(data={"pasta": "Resultado\\Receita", "ordem": 1})))
    assert any("pasta" in p for p in problemas(
        lambda c: c["modelo"]["pastas_exibicao"]["dim_regiao"]
        .update(regiao={"pasta": "A\\B\\C\\D"})))
    assert any("oculta" in p for p in problemas(
        lambda c: c["modelo"]["pastas_exibicao"]["dim_regiao"]
        .update(regiao={"oculta": "sim"})))
    assert any("não está na tabela publicada" in p for p in problemas(
        lambda c: c["modelo"]["pastas_exibicao"]
        .update(dim_regiao={"cidade": {"pasta": "Geografia"}})))


# --- Rodada 67: replicação entre buckets declarada ----------------------

def test_rodada67_replicacao_destino_secundario_falha_parcial(tmp_path):
    # Antes, nuvem.replicacao era campo desconhecido/ignorado: a
    # pessoa achava que tinha cópia em outro bucket e só existia o
    # primário.
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_com_replica)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {"replicacao": {
        "destino_env": "DATALAKE_NUVEM_REPLICA"}}
    assert validar_projetos({"loja": projeto}) == []
    for declaracao in ({"endereco": "s3://outro/lake"},
                       {"destino_env": "DATALAKE_NUVEM"},
                       {"destino_env": "minuscula"},
                       {"apagar_origem": True}):
        copia = _projeto_base()
        copia["nuvem"] = {"replicacao": declaracao}
        assert validar_projetos({"loja": copia}) != [], declaracao

    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "dados.txt").write_text("foto um", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-primario")
        s3.create_bucket(Bucket="bucket-replica")
        primario = destino_nuvem("s3://bucket-primario/lake/loja")
        replica = destino_nuvem("s3://bucket-replica/lake/loja")

        # réplica igual ao primário reprova antes de publicar
        with pytest.raises(ErroNuvem, match="mesmo do espelho"):
            publicar_com_replica({"gold": pasta}, primario, primario)
        assert ler_manifesto(primario) is None

        resultado = publicar_com_replica({"gold": pasta}, primario,
                                         replica)
        assert resultado["replicacao"]["estado"] == "replicada"
        assert resultado["replicacao"]["versao_origem"] == \
            resultado["versao"]
        manifesto_replica = ler_manifesto(replica)
        assert manifesto_replica["replicacao"]["versao_origem"] == \
            resultado["versao"]
        chave_replica = list(
            manifesto_replica["arquivos"].values())[0]["chave"]
        corpo = s3.get_object(Bucket="bucket-replica",
                              Key=chave_replica)["Body"].read()
        assert corpo == b"foto um"

        # falha parcial: réplica fora do ar não desfaz o primário,
        # não troca o manifesto da réplica e não apaga a origem
        class ClienteQuebrado:
            def get_etag(self, chave):
                return None, None

            def put(self, *a, **k):
                raise RuntimeError("bucket secundário fora do ar")

            def tamanho(self, chave):
                return None

            def listar(self, prefixo):
                return []

            def apagar(self, chave):
                raise AssertionError("nunca apagar na falha parcial")

        (pasta / "dados.txt").write_text("foto dois", encoding="utf-8")
        parcial = publicar_com_replica(
            {"gold": pasta}, primario, replica,
            cliente_replica=ClienteQuebrado(), tentativas=1,
            dormir=lambda _: None)
        assert parcial["replicacao"]["estado"] == "falhou"
        assert "nada da origem foi apagado" in \
            parcial["replicacao"]["aviso"]
        # primário vigente é a foto nova; réplica continua na anterior
        manifesto_primario = ler_manifesto(primario)
        assert manifesto_primario["versao"] == parcial["versao"]
        chave_primario = list(
            manifesto_primario["arquivos"].values())[0]["chave"]
        assert s3.get_object(Bucket="bucket-primario",
                             Key=chave_primario)["Body"].read() == \
            b"foto dois"
        assert ler_manifesto(replica)["versao"] == \
            manifesto_replica["versao"]
        # manifesto da réplica continua JSON íntegro da foto anterior
        bruto = s3.get_object(Bucket="bucket-replica",
                              Key="lake/loja/_manifesto.json")
        assert json.loads(bruto["Body"].read())["versao"] == \
            manifesto_replica["versao"]


# --- Rodada 68: compaction de arquivos pequenos -------------------------

def test_rodada68_compaction_sem_perder_linhagem_nem_duplicar(tmp_path):
    # Antes, compaction declarado era ignorado: arquivinhos relidos
    # um a um, e consolidar na mão apagava a linhagem ou duplicava.
    import json

    from motor_lake.motor import ler_tabela
    from motor_lake.validacao_config import validar_projetos

    bronze = tmp_path / "bronze"
    bronze.mkdir()
    tabela = {"arquivos": "vendas_*.csv", "chave": "id",
              "compaction": {"minimo_arquivos": 5},
              "colunas": {"id": {"tipo": "inteiro"},
                          "valor": {"tipo": "numero"}}}
    projeto = _projeto_base()
    projeto["tabelas"]["vendas"].update(
        arquivos="vendas_*.csv", compaction={"minimo_arquivos": 5})
    assert validar_projetos({"loja": projeto}) == []
    for minimo in (0, 1, "cinco", True):
        copia = _projeto_base()
        copia["tabelas"]["vendas"]["compaction"] = {
            "minimo_arquivos": minimo}
        assert validar_projetos({"loja": copia}) != [], minimo

    esperado = {}
    for i in range(12):
        linhas = [f"{i * 10 + j},{(i * 10 + j) * 1.5}"
                  for j in range(1, 4)]
        (bronze / f"vendas_{i:02d}.csv").write_text(
            "id,valor\n" + "\n".join(linhas) + "\n", encoding="utf-8")
        for j in range(1, 4):
            esperado[i * 10 + j] = (f"vendas_{i:02d}.csv", j + 1)

    bruto, leitura = ler_tabela(bronze, "vendas", tabela)
    assert len(bruto) == 36
    assert "compaction" in leitura
    assert (bronze / "_compactado" / "vendas.parquet").exists()
    manifesto = json.loads(
        (bronze / "_compactado" / "vendas.manifesto.json")
        .read_text(encoding="utf-8"))
    assert len(manifesto["arquivos"]) == 12
    assert manifesto["linhas_total"] == 36
    assert all(len(a["sha256"]) == 64 for a in manifesto["arquivos"])
    # linhagem por linha: _arquivo/_linha originais preservados
    for _, linha in bruto.iterrows():
        assert esperado[int(linha["id"])] == (
            linha["_arquivo"], int(linha["_linha"]))
    # linhagem registrada por arquivo de origem, não só consolidado
    assert len(leitura["linhagem"]) == 12
    assert all(r["origem"]["formato"] == "compactado"
               for r in leitura["linhagem"])
    # originais intactos
    assert len(list(bronze.glob("vendas_*.csv"))) == 12

    # segunda leitura usa o consolidado e NÃO duplica
    bruto2, _ = ler_tabela(bronze, "vendas", tabela)
    assert len(bruto2) == 36
    assert sorted(bruto2["id"].astype(int)) == sorted(esperado)

    # arquivo novo entra ao lado, sem duplicar os cobertos
    (bronze / "vendas_99.csv").write_text(
        "id,valor\n999,1.0\n", encoding="utf-8")
    bruto3, _ = ler_tabela(bronze, "vendas", tabela)
    assert len(bruto3) == 37
    assert (bruto3["id"].astype(int) == 999).sum() == 1

    # origem removida: consolidado ignorado, linha não ressuscita
    (bronze / "vendas_00.csv").unlink()
    bruto4, _ = ler_tabela(bronze, "vendas", tabela)
    ids4 = set(bruto4["id"].astype(int))
    assert 1 not in ids4 and 999 in ids4 and len(bruto4) == 34

    # origem alterada: foto velha do consolidado não é lida
    (bronze / "vendas_01.csv").write_text(
        "id,valor\n11,777.0\n", encoding="utf-8")
    bruto5, _ = ler_tabela(bronze, "vendas", tabela)
    linha11 = bruto5[bruto5["id"].astype(int) == 11]
    assert len(linha11) == 1
    assert float(linha11["valor"].iloc[0]) == 777.0


# --- Rodada 69: turnos/escala declarados --------------------------------

def test_rodada69_turno_noturno_escala_12x36_data_operacional(tmp_path):
    # Antes, analise.turnos era ignorado: 02:00 caía no dia civil
    # seguinte partindo o turno da noite, e a escala 12x36 não existia.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.turnos import aplicar_no_fato, classificar
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["analise"] = {"turnos": {
        "coluna_hora": "hora_registro",
        "turnos": {"manha": {"inicio": "06:00", "fim": "14:00"},
                   "tarde": {"inicio": "14:00", "fim": "22:00"},
                   "noite": {"inicio": "22:00", "fim": "06:00"}},
        "escala": {"tipo": "12x36", "ancora": "2026-01-01",
                   "equipes": {
                       "equipe_a": {"deslocamento_dias": 0},
                       "equipe_b": {"deslocamento_dias": 1}}}}}
    assert validar_projetos({"loja": projeto}) == []
    cfg = projeto["analise"]["turnos"]

    # classificação: madrugada pertence ao turno que começou ontem
    assert classificar("02:00", cfg) == ("noite", -1)
    assert classificar("23:30", cfg) == ("noite", 0)
    assert classificar("06:00", cfg) == ("manha", 0)
    assert classificar("13:59", cfg) == ("manha", 0)
    assert classificar("14:00", cfg) == ("tarde", 0)
    assert classificar("lixo", cfg) == ("Fora de turno", 0)

    fato = pd.DataFrame({
        "id": [1, 2, 3],
        "data": pd.to_datetime(["2026-01-10", "2026-01-10",
                                "2026-01-10"]),
        "hora_registro": ["02:00", "23:30", "09:00"],
        "sk_regiao": [1, 1, 1], "valor": [100.0, 50.0, 25.0]})
    fato = aplicar_no_fato(fato, cfg)
    assert list(fato["turno"]) == ["noite", "noite", "manha"]
    assert str(fato["data_operacional"].iloc[0].date()) == "2026-01-09"
    assert str(fato["data_operacional"].iloc[1].date()) == "2026-01-10"
    # soma por data operacional: madrugada não infla o dia seguinte
    por_dia = fato.groupby("data_operacional")["valor"].sum()
    assert por_dia.loc["2026-01-09"] == 100.0
    assert por_dia.loc["2026-01-10"] == 75.0

    # escala 12x36: equipes alternam a partir da âncora
    calendario, _ = construir_calendario(
        pd.to_datetime(["2026-01-01", "2026-01-04"]), [],
        turnos=cfg)
    por_data = calendario.set_index("data")
    assert por_data.loc["2026-01-01", "escala_equipe_a"]
    assert not por_data.loc["2026-01-01", "escala_equipe_b"]
    assert not por_data.loc["2026-01-02", "escala_equipe_a"]
    assert por_data.loc["2026-01-02", "escala_equipe_b"]
    assert por_data.loc["2026-01-03", "escala_equipe_a"]

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    guia = gerar_guia("loja", projeto, dims, {"fato_vendas": fato},
                      calendario, {}, tmp_path,
                      tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Turnos e escala" in texto and "data_operacional" in texto
    assert "não o ponto real" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "turno noite" in dax and '[turno] = "noite"' in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("sobrepõe" in p for p in problemas(
        lambda c: c["analise"]["turnos"]["turnos"].update(
            madrugada={"inicio": "00:00", "fim": "04:00"})))
    assert any("HH:MM" in p for p in problemas(
        lambda c: c["analise"]["turnos"]["turnos"]["noite"]
        .update(inicio="25:00")))
    assert any("inicio igual ao fim" in p for p in problemas(
        lambda c: c["analise"]["turnos"]["turnos"]["noite"]
        .update(fim="22:00")))
    assert any("12x36" in p for p in problemas(
        lambda c: c["analise"]["turnos"]["escala"]
        .update(tipo="24x48")))
    assert any("ancora" in p for p in problemas(
        lambda c: c["analise"]["turnos"]["escala"]
        .update(ancora="01/01/2026")))
    assert any("deslocamento_dias" in p for p in problemas(
        lambda c: c["analise"]["turnos"]["escala"]["equipes"]
        ["equipe_a"].update(deslocamento_dias=2)))
    assert any("coluna_hora" in p for p in problemas(
        lambda c: c["analise"]["turnos"]
        .update(coluna_hora="nao_existe")))


# --- Rodada 70: bateria final completa ----------------------------------
# Suíte inteira, domínios, artefatos, segurança, performance e bancos
# reais rápidos rodados fora da suíte (registro em
# rodadas-caca-defeitos.md) + sonda combinada das superfícies 66-69
# com LGPD no mesmo projeto.

def test_rodada70_sonda_combinada_66_69_com_lgpd(tmp_path):
    import copy

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario, ler_tabela
    from motor_lake.nuvem import destino_nuvem, publicar_com_replica
    from motor_lake.turnos import aplicar_no_fato
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    projeto["tabelas"]["vendas"]["colunas"]["hora_registro"] = {
        "tipo": "texto"}
    projeto["tabelas"]["vendas"]["arquivos"] = "vendas_*.csv"
    projeto["tabelas"]["vendas"]["compaction"] = {
        "minimo_arquivos": 3}
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "hora_registro"]
    projeto["modelo"]["perspectivas"] = {"executiva": {"objetos": {
        "fato_vendas": ["data", "valor"],
        "dim_regiao": ["regiao"],
        "dim_calendario": ["ano_mes", "escala_equipe_a"]}}}
    projeto["modelo"]["pastas_exibicao"] = {
        "dim_regiao": {"sk_regiao": {"oculta": True},
                       "regiao": {"pasta": "Geografia", "ordem": 1}}}
    projeto["nuvem"] = {"replicacao": {
        "destino_env": "DATALAKE_NUVEM_REPLICA"}}
    projeto["analise"] = {"turnos": {
        "coluna_hora": "hora_registro",
        "turnos": {"dia": {"inicio": "06:00", "fim": "22:00"},
                   "noite": {"inicio": "22:00", "fim": "06:00"}},
        "escala": {"tipo": "12x36", "ancora": "2026-01-01",
                   "equipes": {"equipe_a": {
                       "deslocamento_dias": 0}}}}}
    assert validar_projetos({"loja": projeto}) == []

    # LGPD: coluna mascarada não entra em perspectiva nem vira oculta
    for mutacao in (
            lambda c: c["modelo"]["perspectivas"]["executiva"]
            ["objetos"].update(fato_vendas=["cliente"]),
            lambda c: c["modelo"]["pastas_exibicao"].update(
                fato_vendas={"cliente": {"oculta": True}})):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        assert validar_projetos({"loja": copia}) != []

    # compaction + turnos juntos na leitura real do Bronze
    bronze = tmp_path / "bronze"
    bronze.mkdir()
    for i in range(4):
        (bronze / f"vendas_{i}.csv").write_text(
            "id,data,regiao,valor,cliente,hora_registro\n"
            f"{i + 1},2026-01-0{i + 1},Sul,{10 * (i + 1)},"
            f"Maria Silva,02:00\n", encoding="utf-8")
    bruto, leitura = ler_tabela(bronze, "vendas",
                                projeto["tabelas"]["vendas"])
    assert len(bruto) == 4 and "compaction" in leitura

    fato = pd.DataFrame({
        "id": [1, 2],
        "data": pd.to_datetime(["2026-01-10", "2026-01-10"]),
        "hora_registro": ["02:00", "09:00"],
        "sk_regiao": [1, 1], "valor": [100.0, 50.0]})
    fato = aplicar_no_fato(fato, projeto["analise"]["turnos"])
    assert list(fato["turno"]) == ["noite", "dia"]
    calendario, _ = construir_calendario(
        fato["data"], [], turnos=projeto["analise"]["turnos"])
    assert "escala_equipe_a" in calendario.columns
    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    guia = gerar_guia("loja", projeto, dims, {"fato_vendas": fato},
                      calendario, {}, tmp_path,
                      tmp_path / "loja_guia_power_bi.md")
    textos = {p.name: p.read_text(encoding="utf-8")
              for p in tmp_path.iterdir() if p.is_file()}
    junto = "\n".join(textos.values())
    for marcador in ("Perspectivas e pastas de exibição",
                     "Perspectiva não é segurança",
                     "Turnos e escala", "data_operacional",
                     "turno noite"):
        assert marcador in junto, marcador
    assert "Maria Silva" not in junto

    # replicação da foto com as superfícies novas, sem dado pessoal
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "guia.md").write_text(textos["loja_guia_power_bi.md"],
                                   encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="primario70")
        s3.create_bucket(Bucket="replica70")
        resultado = publicar_com_replica(
            {"gold": pasta},
            destino_nuvem("s3://primario70/lake/loja"),
            destino_nuvem("s3://replica70/lake/loja"))
        assert resultado["replicacao"]["estado"] == "replicada"
        manifesto = s3.get_object(
            Bucket="replica70",
            Key="lake/loja/_manifesto.json")["Body"].read().decode()
        assert resultado["versao"] in manifesto
        assert "Maria Silva" not in manifesto
