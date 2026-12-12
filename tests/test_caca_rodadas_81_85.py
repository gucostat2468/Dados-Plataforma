"""Caça a defeitos, rodadas 81-85: regressões de cada frente."""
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


# --- Rodada 81: RLS dinâmico por função DAX declarada -------------------

def test_rodada81_rls_dinamico_usuario_grupo_validador_e_guia(tmp_path):
    # Antes, filtro dinamico era campo desconhecido: RLS por mapa
    # usuário->região não existia e a saída era papel estático por
    # pessoa (e-mail nomeado no YAML/arquivo) ou nada.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["acessos"] = {
        "arquivos": "a.csv", "chave": "email",
        "colunas": {"email": {"tipo": "texto"},
                    "grupo": {"tipo": "texto"},
                    "regiao": {"tipo": "texto"}}}
    projeto["modelo"]["dimensoes"]["dim_acesso"] = {
        "tabela": "acessos", "chave": "email",
        "atributos": ["email", "grupo", "regiao"]}
    projeto["seguranca"] = {"papeis": {
        "gerente_regional": {
            "descricao": "Cada gerente vê a sua região",
            "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                         "dinamico": {
                             "tabela_acesso": "dim_acesso",
                             "coluna_identidade": "email",
                             "coluna_valor": "regiao",
                             "identidade": "usuario"}}]},
        "grupo_regional": {
            "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                         "dinamico": {
                             "tabela_acesso": "dim_acesso",
                             "coluna_identidade": "grupo",
                             "coluna_valor": "regiao",
                             "identidade": "grupo"}}]}}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {
        "dim_regiao": pd.DataFrame({
            "sk_regiao": [1, 2, -1],
            "regiao": ["Sul", "Norte", "Não informado"]}),
        "dim_acesso": pd.DataFrame({
            "sk_acesso": [1, 2, -1],
            "email": ["ana@empresa.com", "bia@empresa.com",
                      "Não informado"],
            "grupo": ["gerentes_sul", "gerentes_norte",
                      "Não informado"],
            "regiao": ["Sul", "Oeste", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "valor": [100.0]})}
    calendario, _ = construir_calendario(fatos["fato_vendas"]["data"], [])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "dinâmico" in texto and "dim_acesso" in texto
    assert "não vê nenhuma linha" in texto
    # valor do mapa que não existe na dimensão avisa (Oeste)
    assert "não existem em 'dim_regiao.regiao'" in texto
    arquivo = tmp_path / "loja_seguranca_rls.md"
    texto_seg = arquivo.read_text(encoding="utf-8")
    assert "USERPRINCIPALNAME()" in texto_seg
    assert "CUSTOMDATA()" in texto_seg
    assert "SELECTCOLUMNS(FILTER('dim_acesso'" in texto_seg
    assert "sem relacionamento" in texto_seg
    assert "não vê nenhuma linha" in texto_seg
    # vazamento: identidade do mapa não é nomeada no guia/arquivo
    assert "ana@empresa.com" not in texto + texto_seg
    assert "bia@empresa.com" not in texto + texto_seg
    # DAX oficial não muda: RLS dinâmico não vira medida
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "USERPRINCIPALNAME" not in dax and "CUSTOMDATA" not in dax

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    def din(copia):
        return copia["seguranca"]["papeis"]["gerente_regional"][
            "filtros"][0]["dinamico"]

    assert any("sem_acesso" in p and "vazamento" in p
               for p in problemas(
                   lambda c: din(c).update(sem_acesso="tudo")))
    assert any("ligada a um fato" in p for p in problemas(
        lambda c: c["modelo"]["fatos"]["fato_vendas"].update(
            dimensoes=["dim_regiao", "dim_acesso"])))
    assert any("própria tabela filtrada" in p for p in problemas(
        lambda c: din(c).update(tabela_acesso="dim_regiao")))
    assert any("mascarada" in p for p in problemas(
        lambda c: c.update(privacidade={"mascarar": ["email"]})))
    assert any("identidade" in p for p in problemas(
        lambda c: din(c).update(identidade="cargo")))
    assert any("campo desconhecido" in p for p in problemas(
        lambda c: din(c).update(coluna_usuario="email")))
    assert any("só um dos três" in p for p in problemas(
        lambda c: c["seguranca"]["papeis"]["gerente_regional"][
            "filtros"][0].update(valores=["Sul"])))
    assert any("não está em 'dim_acesso'" in p for p in problemas(
        lambda c: din(c).update(coluna_valor="bairro")))


# --- Rodada 82: assinatura/atestação do manifesto -----------------------

def test_rodada82_assinatura_manifesto_adulteracao_e_chave_no_ambiente(
        tmp_path, monkeypatch):
    # Antes, nuvem.assinatura era campo desconhecido: hash por arquivo
    # existia, mas manifesto adulterado (ponteiro trocado na mão) era
    # aceito como base de rollback/limpeza.
    import copy
    import json

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.assinatura import resolver, verificar
    from motor_lake.nuvem import (ErroNuvem, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["nuvem"] = {"assinatura": {
        "algoritmo": "hmac_sha256",
        "chave_env": "DATALAKE_ASSINATURA_CHAVE"}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("chave_env" in p for p in problemas(
        lambda c: c["nuvem"]["assinatura"].update(
            chave="segredo-no-yaml-12345678901234567890")))
    assert any("algoritmo" in p for p in problemas(
        lambda c: c["nuvem"]["assinatura"].update(algoritmo="md5")))
    assert any("DATALAKE_NUVEM" in p for p in problemas(
        lambda c: c["nuvem"]["assinatura"].update(
            chave_env="DATALAKE_NUVEM")))

    cfg = projeto["nuvem"]["assinatura"]
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "dados.txt").write_text("foto boa", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket-lake")
        destino = destino_nuvem("s3://bucket-lake/lake/loja")

        # sem chave no ambiente / chave curta: nada sobe
        monkeypatch.delenv("DATALAKE_ASSINATURA_CHAVE", raising=False)
        with pytest.raises(ErroNuvem, match="não está definida"):
            publicar_na_nuvem({"gold": pasta}, destino,
                              assinatura=cfg)
        monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE", "curta")
        with pytest.raises(ErroNuvem, match="curta demais"):
            publicar_na_nuvem({"gold": pasta}, destino,
                              assinatura=cfg)
        assert ler_manifesto(destino) is None

        chave = "chave-de-teste-longa-e-aleatoria-0123456789"
        monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE", chave)
        primeira = publicar_na_nuvem({"gold": pasta}, destino,
                                     assinatura=cfg)
        manifesto = ler_manifesto(destino)
        assert manifesto["assinatura"]["algoritmo"] == "hmac_sha256"
        assert manifesto["assinatura"]["chave_env"] == \
            "DATALAKE_ASSINATURA_CHAVE"
        # chave nunca vai para manifesto nem resultado
        assert chave not in json.dumps(manifesto)
        assert chave not in json.dumps(primeira)
        assert verificar(manifesto, resolver(cfg, "teste")) == "valida"

        # adulteração: ponteiro/hash editado na mão é detectado e a
        # publicação seguinte para sem apagar nem trocar nada
        adulterado = copy.deepcopy(manifesto)
        adulterado["versao"] = "19990101T000000000000-deadbeef"
        s3.put_object(Bucket="bucket-lake",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(adulterado).encode())
        with pytest.raises(ErroNuvem, match="NÃO confere"):
            publicar_na_nuvem({"gold": pasta}, destino,
                              assinatura=cfg)
        assert ler_manifesto(destino)["versao"] == \
            "19990101T000000000000-deadbeef"

        # restaura o manifesto bom; rotação de chave verifica a
        # anterior e assina com a atual
        s3.put_object(Bucket="bucket-lake",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(manifesto).encode())
        monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE_ANTIGA", chave)
        monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE",
                           "outra-chave-longa-e-aleatoria-9876543210")
        cfg_rotacao = {**cfg, "chave_env_anterior":
                       "DATALAKE_ASSINATURA_CHAVE_ANTIGA"}
        segunda = publicar_na_nuvem({"gold": pasta}, destino,
                                    assinatura=cfg_rotacao)
        manifesto2 = ler_manifesto(destino)
        assert manifesto2["versao"] == segunda["versao"]
        assert verificar(manifesto2,
                         resolver(cfg_rotacao, "teste")) == "valida"

        # manifesto sem assinatura: só entra com adoção declarada
        sem_assinatura = {k: v for k, v in manifesto2.items()
                          if k != "assinatura"}
        s3.put_object(Bucket="bucket-lake",
                      Key="lake/loja/_manifesto.json",
                      Body=json.dumps(sem_assinatura).encode())
        with pytest.raises(ErroNuvem, match="SEM assinatura"):
            publicar_na_nuvem({"gold": pasta}, destino,
                              assinatura=cfg_rotacao)
        adocao = publicar_na_nuvem(
            {"gold": pasta}, destino,
            assinatura={**cfg_rotacao,
                        "aceitar_anterior_sem_assinatura": True})
        assert "aviso" in adocao["assinatura"]
        assert ler_manifesto(destino)["assinatura"]["valor"]


# --- Rodada 83: semana de trabalho customizada declarada ----------------

def test_rodada83_semana_trabalho_dia_util_feriado_e_dax(tmp_path):
    # Antes, analise.semana_trabalho era ignorado: dia útil era sempre
    # segunda a sexta, mesmo em operação de 4 dias ou varejo de sábado.
    import copy

    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["analise"] = {"semana_trabalho": {
        "dias_uteis": ["seg", "ter", "qua", "qui"]}}
    assert validar_projetos({"loja": projeto}) == []

    def problemas(mutacao):
        copia = copy.deepcopy(projeto)
        mutacao(copia)
        return validar_projetos({"loja": copia})

    assert any("já é o padrão" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"].update(
            dias_uteis=["seg", "ter", "qua", "qui", "sex"])))
    assert any("repetido" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"].update(
            dias_uteis=["seg", "segunda"])))
    assert any("desconhecido" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"].update(
            dias_uteis=["seg", "feriado"])))
    assert any("pelo menos um" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"].update(
            dias_uteis=[])))
    assert any("campo desconhecido" in p for p in problemas(
        lambda c: c["analise"]["semana_trabalho"].update(
            folga=["sex"])))

    # 2026-01-05 é segunda; feriado fixo na quarta 07/01
    evento = {"evento": "Feriado da casa", "tipo": "feriado",
              "prioridade": 1,
              "regra": {"tipo": "data_fixa_anual", "mes": 1, "dia": 7}}
    datas = pd.to_datetime(["2026-01-05"])
    calendario, _ = construir_calendario(
        datas, [evento],
        semana_trabalho=projeto["analise"]["semana_trabalho"])
    por_data = calendario.set_index(
        calendario["data"].dt.strftime("%Y-%m-%d"))
    assert bool(por_data.loc["2026-01-05", "dia_util"])       # seg
    assert not bool(por_data.loc["2026-01-07", "dia_util"])   # qua feriado
    assert bool(por_data.loc["2026-01-07", "dia_trabalho"])
    assert not bool(por_data.loc["2026-01-09", "dia_util"])   # sex folga
    assert not bool(por_data.loc["2026-01-09", "dia_trabalho"])
    assert not bool(por_data.loc["2026-01-09", "fim_de_semana"])
    assert bool(por_data.loc["2026-01-10", "fim_de_semana"])  # sáb civil
    # sem declaração, a sexta volta a ser dia útil (padrão intacto)
    padrao, _ = construir_calendario(datas, [evento])
    por_padrao = padrao.set_index(padrao["data"].dt.strftime("%Y-%m-%d"))
    assert bool(por_padrao.loc["2026-01-09", "dia_util"])
    assert "dia_trabalho" not in padrao.columns

    dims = {"dim_regiao": pd.DataFrame({
        "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": datas, "sk_regiao": [1], "valor": [100.0]})}
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "Semana de trabalho" in texto
    assert "segunda, terça, quarta e quinta" in texto
    assert "dia_trabalho" in texto
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "por dia útil" in dax
    assert "semana de trabalho declarada" in dax
    assert "segunda a sexta fora de feriado" not in dax


# --- Rodada 84: versão + legal hold + arquivamento combinados -----------

def test_rodada84_versao_retencao_arquivamento_combinados(tmp_path):
    # Antes, as conferências combinadas rodavam na ordem cara->barata:
    # versão inexistente/sem legal hold com arquivamento pedia
    # restauração na origem (custo/estado) e o erro escondia a causa;
    # no Azure, restaurar ignorava a versão declarada e conferência
    # sem suporte a version_id lia a versão atual em silêncio.
    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import (ErroFonteSistema,
                                          _extrair_nuvem)
    from motor_lake.validacao_config import validar_projetos

    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket84",
                         ObjectLockEnabledForBucket=True)
        s3.put_bucket_versioning(
            Bucket="bucket84",
            VersioningConfiguration={"Status": "Enabled"})
        s3.put_object(Bucket="bucket84", Key="hist/vendas.csv",
                      Body=b"id,valor\n2,20\n")
        # versão declarada arquivada + legal hold (o moto ignora
        # VersionId na restauração e marca a atual, então a sonda
        # feliz usa a vigente; versão antiga baixada já foi provada
        # na frente de versionamento e os negativos abaixo provam a
        # ordem das conferências combinadas)
        v1 = s3.put_object(
            Bucket="bucket84", Key="hist/vendas.csv",
            Body=b"id,valor\n1,10\n", StorageClass="GLACIER",
            ObjectLockLegalHoldStatus="ON")["VersionId"]
        fonte = {"tipo": "nuvem",
                 "endereco": "s3://bucket84/hist/vendas.csv",
                 "versao": v1,
                 "arquivamento": {"classe": "arquivo",
                                  "restauracao": {
                                      "dias": 7,
                                      "velocidade": "padrao"}},
                 "retencao_legal": {"modo": "legal_hold"}}
        projeto = _projeto_base()
        projeto["fontes"] = {"historico": fonte}
        assert validar_projetos({"loja": projeto}) == []

        temporario = tmp_path / "foto.csv"
        extensao, detalhe = _extrair_nuvem("historico", fonte,
                                           temporario)
        assert extensao == ".csv"
        # baixa a versão declarada (arquivada + legal hold)
        assert temporario.read_bytes() == b"id,valor\n1,10\n"
        assert detalhe["versao"] == v1
        assert detalhe["arquivamento"]["classe"] == "arquivo"
        assert detalhe["retencao_legal"]["modo"] == "legal_hold"

        # versão inexistente: erro nomeia a versão, sem pedir
        # restauração na origem
        v2 = s3.put_object(
            Bucket="bucket84", Key="hist/outra.csv",
            Body=b"id,valor\n3,30\n", StorageClass="GLACIER",
            ObjectLockLegalHoldStatus="ON")["VersionId"]
        fonte_ruim = {**fonte, "endereco":
                      "s3://bucket84/hist/outra.csv",
                      "versao": "versao-que-nao-existe"}
        with pytest.raises(ErroFonteSistema,
                           match="versão declarada.*não encontrada"):
            _extrair_nuvem("historico", fonte_ruim, temporario)
        cabeca = s3.head_object(Bucket="bucket84",
                                Key="hist/outra.csv", VersionId=v2)
        assert "Restore" not in cabeca
        assert temporario.read_bytes() == b"id,valor\n1,10\n"

        # sem legal hold na versão arquivada: reprova nomeando a
        # retenção, também sem pedir restauração
        v3 = s3.put_object(
            Bucket="bucket84", Key="hist/semtrava.csv",
            Body=b"id,valor\n4,40\n",
            StorageClass="GLACIER")["VersionId"]
        fonte_sem_trava = {**fonte, "endereco":
                           "s3://bucket84/hist/semtrava.csv",
                           "versao": v3}
        with pytest.raises(ErroFonteSistema, match="retenção legal"):
            _extrair_nuvem("historico", fonte_sem_trava, temporario)
        cabeca = s3.head_object(Bucket="bucket84",
                                Key="hist/semtrava.csv", VersionId=v3)
        assert "Restore" not in cabeca
        assert temporario.read_bytes() == b"id,valor\n1,10\n"


# --- Rodada 85: bateria de confirmação 7 (sonda combinada 81-84) --------

def test_rodada85_sonda_combinada_superficies_81_84_com_lgpd(
        tmp_path, monkeypatch):
    # RLS dinâmico + assinatura do manifesto + semana de trabalho +
    # fonte nuvem versionada com retenção/arquivamento no mesmo
    # projeto com coluna mascarada: barrada nas superfícies novas,
    # sem dado pessoal em guia/arquivos/manifesto e guia/DAX
    # coerentes.
    import copy
    import json

    import boto3
    import pandas as pd
    from moto import mock_aws

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.motor import construir_calendario
    from motor_lake.nuvem import (destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)
    from motor_lake.validacao_config import validar_projetos

    projeto = _projeto_base()
    projeto["tabelas"]["vendas"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    projeto["modelo"]["fatos"]["fato_vendas"]["degeneradas"] = [
        "cliente"]
    projeto["privacidade"] = {"mascarar": ["cliente"]}
    projeto["tabelas"]["acessos"] = {
        "arquivos": "a.csv", "chave": "email",
        "colunas": {"email": {"tipo": "texto"},
                    "regiao": {"tipo": "texto"}}}
    projeto["modelo"]["dimensoes"]["dim_acesso"] = {
        "tabela": "acessos", "chave": "email",
        "atributos": ["email", "regiao"]}
    projeto["seguranca"] = {"papeis": {"gerente_regional": {
        "filtros": [{"tabela": "dim_regiao", "coluna": "regiao",
                     "dinamico": {
                         "tabela_acesso": "dim_acesso",
                         "coluna_identidade": "email",
                         "coluna_valor": "regiao",
                         "identidade": "usuario"}}]}}}
    projeto["analise"] = {"semana_trabalho": {
        "dias_uteis": ["seg", "ter", "qua", "qui", "sab"]}}
    projeto["nuvem"] = {"assinatura": {
        "algoritmo": "hmac_sha256",
        "chave_env": "DATALAKE_ASSINATURA_CHAVE"}}
    projeto["fontes"] = {"historico": {
        "tipo": "nuvem", "endereco": "s3://bucket85/hist/vendas.csv",
        "versao": "v1",
        "arquivamento": {"classe": "arquivo",
                         "restauracao": {"dias": 7,
                                         "velocidade": "padrao"}},
        "retencao_legal": {"modo": "legal_hold"}}}
    assert validar_projetos({"loja": projeto}) == []

    # coluna mascarada barrada na superfície nova (mapa dinâmico)
    copia = copy.deepcopy(projeto)
    copia["seguranca"]["papeis"]["gerente_regional"]["filtros"][0][
        "dinamico"]["coluna_identidade"] = "cliente"
    copia["tabelas"]["acessos"]["colunas"]["cliente"] = {
        "tipo": "texto"}
    copia["modelo"]["dimensoes"]["dim_acesso"]["atributos"].append(
        "cliente")
    assert any("mascarada" in p
               for p in validar_projetos({"loja": copia}))

    dims = {
        "dim_regiao": pd.DataFrame({
            "sk_regiao": [1, -1], "regiao": ["Sul", "Não informado"]}),
        "dim_acesso": pd.DataFrame({
            "sk_acesso": [1, -1],
            "email": ["ana@empresa.com", "Não informado"],
            "regiao": ["Sul", "Não informado"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1], "data": pd.to_datetime(["2026-01-05"]),
        "sk_regiao": [1], "cliente": ["Maria Silva"],
        "valor": [100.0]})}
    calendario, _ = construir_calendario(
        fatos["fato_vendas"]["data"], [],
        semana_trabalho=projeto["analise"]["semana_trabalho"])
    guia = gerar_guia("loja", projeto, dims, fatos, calendario, {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "dinâmico" in texto and "Semana de trabalho" in texto
    assert "segunda, terça, quarta, quinta e sábado" in texto
    arquivos = "".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in tmp_path.rglob("*") if p.is_file()
        and p.suffix in (".md", ".dax", ".json"))
    assert "ana@empresa.com" not in arquivos
    assert "Maria Silva" not in arquivos
    dax = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "semana de trabalho declarada" in dax
    assert "USERPRINCIPALNAME" not in dax

    # manifesto assinado sem dado pessoal nem chave
    chave = "chave-da-sonda-longa-e-aleatoria-0123456789"
    monkeypatch.setenv("DATALAKE_ASSINATURA_CHAVE", chave)
    pasta = tmp_path / "gold"
    pasta.mkdir()
    (pasta / "dados.txt").write_text("foto", encoding="utf-8")
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="bucket85")
        destino = destino_nuvem("s3://bucket85/lake/loja")
        publicar_na_nuvem(
            {"gold": pasta}, destino,
            assinatura=projeto["nuvem"]["assinatura"])
        manifesto = ler_manifesto(destino)
        assert manifesto["assinatura"]["valor"]
        texto_manifesto = json.dumps(manifesto)
        assert chave not in texto_manifesto
        assert "Maria Silva" not in texto_manifesto
        assert "ana@empresa.com" not in texto_manifesto
