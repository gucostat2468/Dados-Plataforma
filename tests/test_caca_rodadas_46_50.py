"""Caça a defeitos, rodadas 46-50: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 46: DirectQuery/modelo composto declarado -------------------

def test_rodada46_directquery_declarado_guia_dax_e_limite(tmp_path):
    # Antes, modelo.remotas era ignorado em silêncio: nem referência
    # quebrada reprovava, nenhum guia saía e a pessoa achava que a tabela
    # remota estava conferida (ou dentro do Parquet/Excel/painel).
    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.modelo_composto import montar_composto
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id", "colunas": {
            "id": {"tipo": "inteiro"}, "produto_id": {"tipo": "inteiro"},
            "valor": {"tipo": "numero"}}}},
        "modelo": {
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"],
                "degeneradas": ["produto_id"], "medidas": ["valor"]}},
            "remotas": {"dim_produto_remota": {
                "modo": "directquery", "origem": "SQL Server da empresa",
                "tabela": "dbo.produto",
                "colunas": ["produto_id", "nome", "categoria"],
                "relacionamentos": [{
                    "tabela_local": "fato_vendas",
                    "coluna_local": "produto_id",
                    "coluna_remota": "produto_id"}]}}}}
    assert validar_projetos({"loja": projeto}) == []

    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2, 3], "produto_id": [10.0, None, 20.0],
        "valor": [100.0, 50.0, 200.0]})}
    composto = montar_composto("loja", projeto, {}, fatos)
    tab = composto["tabelas"][0]
    assert tab["dax_exemplos"][0]["dax"] == \
        "COUNTROWS('dim_produto_remota')"
    # chave local vazia avisa: na relação limitada o recorte some
    assert any("sem chave" in a for a in tab["avisos"])

    guia = gerar_guia("loja", projeto, {}, fatos, pd.DataFrame(), {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto = guia.read_text(encoding="utf-8")
    assert "dim_produto_remota" in texto and "DirectQuery" in texto
    assert "não está" in texto and "1 milhão" in texto
    arquivo = tmp_path / "loja_modelo_composto.md"
    assert arquivo.exists()
    texto_comp = arquivo.read_text(encoding="utf-8")
    assert "dbo.produto" in texto_comp
    assert "COUNTROWS('dim_produto_remota')" in texto_comp
    assert "não são copiadas" in texto_comp
    # DAX oficial não referencia a remota (ela não está no modelo local)
    dax_oficial = (tmp_path / "loja_medidas.dax").read_text(encoding="utf-8")
    assert "dim_produto_remota" not in dax_oficial

    # configuração quebrada reprova nomeando o campo (antes passava tudo)
    quebrado = {"loja": {**projeto, "modelo": {
        **projeto["modelo"],
        "remotas": {
            "fato_vendas": {"modo": "import", "origem": "",
                            "tabela": "dbo.x", "colunas": ["a", "a"],
                            "relacionamentos": [{
                                "tabela_local": "fato_inexistente",
                                "coluna_local": "produto_id",
                                "coluna_remota": "inexistente"}]},
            "FATO_VENDAS": {"modo": "dual",
                            "origem": "Server=x;Password=segredo123",
                            "tabela": "dbo.y", "colunas": ["b"],
                            "campo_inventado": 1}}}}}
    problemas = validar_projetos(quebrado)
    assert any("colide com a tabela local" in p for p in problemas)
    assert any("só difere na caixa" in p for p in problemas)
    assert any(".modo:" in p for p in problemas)
    assert any(".origem:" in p for p in problemas)
    assert any("coluna repetida" in p for p in problemas)
    assert any("fato_inexistente" in p for p in problemas)
    assert any("coluna_remota" in p for p in problemas)
    assert any("campo_inventado" in p for p in problemas)
    assert any("segredo" in p.lower() or "senha" in p.lower()
               or "credencial" in p.lower() for p in problemas)


# --- Rodada 47: Bronze vindo da nuvem (S3 simulado) ---------------------

def test_rodada47_bronze_da_nuvem_parcial_corrompido_e_versao_antiga(
        tmp_path, monkeypatch):
    # Antes, fonte tipo nuvem nem existia ('use api ou banco'): arquivo
    # que chega em bucket S3/ADLS tinha que ser baixado na mão para o
    # Bronze, sem conferência de parcial/corrompido nem foto preservada.
    import hashlib

    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes
    from motor_lake.validacao_config import validar_projetos

    csv_bom = b"id,valor\n1,100\n2,200\n"
    projeto = {
        "fontes": {"arquivo_nuvem": {
            "tipo": "nuvem",
            "endereco": "s3://meu-bucket/entrada/vendas.csv"}},
        "tabelas": {"vendas": {"fonte": "arquivo_nuvem", "chave": "id",
                               "colunas": {"id": {"tipo": "inteiro"},
                                           "valor": {"tipo": "numero"}}}}}
    assert validar_projetos({"loja": projeto}) == []

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    bronze = tmp_path / "bronze"
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas.csv",
                      Body=csv_bom)
        registros = extrair_fontes(projeto, bronze, tmp_path)
        foto = bronze / "arquivo_nuvem" / "arquivo_nuvem.csv"
        assert foto.read_bytes() == csv_bom
        assert registros[0]["sha256"] == hashlib.sha256(csv_bom).hexdigest()
        assert "teste" not in str(registros)  # credencial não vaza

        # objeto corrompido (binário com extensão csv) não troca a foto
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas.csv",
                      Body=b"\x00\x01\x02binario")
        with pytest.raises(ErroFonteSistema, match="foto anterior"):
            extrair_fontes(projeto, bronze, tmp_path)
        assert foto.read_bytes() == csv_bom

        # objeto sumiu: erro nomeado, foto anterior intacta
        s3.delete_object(Bucket="meu-bucket", Key="entrada/vendas.csv")
        with pytest.raises(ErroFonteSistema, match="não encontrado"):
            extrair_fontes(projeto, bronze, tmp_path)
        assert foto.read_bytes() == csv_bom

        # acumular: versão antiga idêntica não vira duplicada
        s3.put_object(Bucket="meu-bucket", Key="entrada/vendas.csv",
                      Body=csv_bom)
        acumular = {"fontes": {"arquivo_nuvem": {
                        **projeto["fontes"]["arquivo_nuvem"],
                        "modo": "acumular"}},
                    "tabelas": projeto["tabelas"]}
        r1 = extrair_fontes(acumular, bronze, tmp_path)
        r2 = extrair_fontes(acumular, bronze, tmp_path)
        assert r2[0].get("repetido") is True
        assert r1[0]["arquivo"] == r2[0]["arquivo"]

    # download parcial persistente (cliente dublê): tenta de novo e a
    # foto boa continua; sha256 declarado divergente também barra
    class ClienteParcial:
        def tamanho(self, chave):
            return 100

        def get(self, chave):
            return b"id,valor\n1,1"  # truncado

    foto = bronze / "arquivo_nuvem" / "arquivo_nuvem.csv"
    with pytest.raises(ErroFonteSistema, match="parcial|tentativas"):
        extrair_fontes(projeto, bronze, tmp_path,
                       cliente_nuvem=ClienteParcial())
    assert foto.read_bytes() == csv_bom

    class ClienteInteiro:
        def tamanho(self, chave):
            return len(csv_bom)

        def get(self, chave):
            return csv_bom

    com_sha = {"fontes": {"arquivo_nuvem": {
                   **projeto["fontes"]["arquivo_nuvem"],
                   "sha256": "0" * 64}},
               "tabelas": projeto["tabelas"]}
    with pytest.raises(ErroFonteSistema, match="sha256"):
        extrair_fontes(com_sha, bronze, tmp_path,
                       cliente_nuvem=ClienteInteiro())
    assert foto.read_bytes() == csv_bom

    # configuração quebrada reprova (credencial/link assinado no YAML)
    quebrado = {"loja": {"fontes": {"x": {
                    "tipo": "nuvem",
                    "endereco": "s3://bucket/v.csv?token=abc",
                    "sha256": "curto", "consulta": "select 1"}},
                "tabelas": {"v": {"fonte": "x", "chave": "id",
                                  "colunas": {"id": {"tipo": "inteiro"}}}}}}
    problemas = validar_projetos(quebrado)
    assert any("query" in p for p in problemas)
    assert any(".sha256:" in p for p in problemas)
    assert any(".consulta:" in p for p in problemas)


# --- Rodada 48: concorrência do espelho em nuvem ------------------------

def test_rodada48_espelho_concorrente_manifesto_e_limpeza(tmp_path,
                                                         monkeypatch):
    # Antes: duas publicações simultâneas trocavam o manifesto sem
    # condição (a última sobrescrevia, mesmo com conteúdo mais velho) e
    # a limpeza de uma apagava os arquivos da versão da outra — manifesto
    # apontando para arquivo inexistente. Dois projetos no mesmo
    # DATALAKE_NUVEM dividiam manifesto e um apagava o espelho do outro.
    import boto3
    import pytest
    from moto import mock_aws

    from motor_lake.nuvem import (ErroNuvem, _ClienteS3, destino_do_projeto,
                                  destino_nuvem, ler_manifesto,
                                  publicar_na_nuvem)

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    gold = tmp_path / "3_gold" / "loja"
    gold.mkdir(parents=True)
    (gold / "fato.parquet").write_bytes(b"v1" * 50)

    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(
            Bucket="meu-bucket")
        destino = destino_nuvem("s3://meu-bucket/lake")
        cliente = _ClienteS3(destino)
        r1 = publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)

        # publicação B inteira no meio do upload de A: A perde nomeando o
        # conflito, manifesto e arquivos de B intactos, anterior (r1)
        # preservada como rollback
        gold_b = tmp_path / "3_gold_b" / "loja"
        gold_b.mkdir(parents=True)
        (gold_b / "fato.parquet").write_bytes(b"v2-vencedora" * 50)
        resultado_b = {}

        class Concorrente:
            def __init__(self, real):
                self.real, self.disparou = real, False

            def put(self, chave, dados):
                saida = self.real.put(chave, dados)
                if not self.disparou and "/versoes/" in chave:
                    self.disparou = True
                    resultado_b.update(publicar_na_nuvem(
                        {"3_gold": gold_b}, destino, cliente=self.real))
                return saida

            def __getattr__(self, nome):
                return getattr(self.real, nome)

        (gold / "fato.parquet").write_bytes(b"v2-perdedora" * 50)
        with pytest.raises(ErroNuvem, match="outra publicação"):
            publicar_na_nuvem({"3_gold": gold}, destino,
                              cliente=Concorrente(cliente))
        manifesto = ler_manifesto(destino, cliente=cliente)
        assert manifesto["versao"] == resultado_b["versao"]
        entrada = manifesto["arquivos"]["3_gold/fato.parquet"]
        assert cliente.get(entrada["chave"]) == b"v2-vencedora" * 50
        versoes = {c.split("/")[2] for c in cliente.listar("lake/versoes/")}
        assert r1["versao"] in versoes  # anterior preservada

        # limpeza não apaga versão mais nova (publicação simultânea que
        # ainda vai trocar o manifesto), mas apaga a antiga de verdade
        cliente.put("lake/versoes/29990101T000000-aaaaaaaa/3_gold/x",
                    b"futura")
        cliente.put("lake/versoes/20000101T000000-bbbbbbbb/3_gold/x",
                    b"antiga")
        (gold / "fato.parquet").write_bytes(b"v3" * 50)
        publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)
        chaves = cliente.listar("lake/versoes/")
        assert any("29990101" in c for c in chaves)
        assert not any("20000101" in c for c in chaves)

        # manifesto ilegível: publica, avisa e não apaga versão nenhuma
        cliente.put("lake/_manifesto.json", b"{corrompido")
        antes = set(cliente.listar("lake/versoes/"))
        r = publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)
        assert "ilegível" in r["aviso"]
        assert antes <= set(cliente.listar("lake/versoes/"))
        assert ler_manifesto(destino, cliente=cliente)["versao"] == \
            r["versao"]

        # dois projetos, mesmo DATALAKE_NUVEM: manifestos separados
        d_loja = destino_do_projeto(destino, "loja")
        d_outra = destino_do_projeto(destino, "outra")
        publicar_na_nuvem({"3_gold": gold}, d_loja, cliente=cliente)
        publicar_na_nuvem({"3_gold": gold}, d_outra, cliente=cliente)
        assert ler_manifesto(d_loja, cliente=cliente) is not None
        assert ler_manifesto(d_outra, cliente=cliente) is not None


# --- Rodada 49: leitor de tela/semântica HTML profunda ------------------

def test_rodada49_semantica_html_painel_e_star_schema(tmp_path):
    # Antes: abas do star schema eram role=tab sem aria-controls/painel,
    # sem setas do teclado e todas focáveis; cartões/relações do desenho
    # só respondiam ao mouse (o CSS .card:focus era código morto, sem
    # tabindex) e o redesenho roubaria o foco; tabelas sem scope/caption;
    # gráfico/mapa/régua/fluxo com aria-label só com o título; botão
    # "Ver tabela" sem aria-expanded; sem link de pular; rodapé dentro
    # do <main>.
    import re
    import shutil
    import subprocess

    painel = (RAIZ / "motor_lake/templates/painel.html").read_text(
        encoding="utf-8")
    indice = (RAIZ / "motor_lake/templates/indice.html").read_text(
        encoding="utf-8")
    for texto in (painel, indice):
        assert 'class="pular"' in texto and "Pular para" in texto
        assert "<th>" not in texto and '<th class=' not in texto
    assert '<main id="conteudo" tabindex="-1">' in painel
    assert painel.index("</main>") < painel.index('<footer id="rodape">')
    assert 'scope="col"' in painel and "<caption>" in painel
    assert painel.count('aria-expanded="false"') >= 3  # gráfico/fluxo/mapa
    assert 'setAttribute("aria-expanded"' in painel
    assert "Os números completos estão no botão Ver tabela" in painel
    assert "textoFluxo(fluxo).replace" in painel  # fluxo com leitura

    import pandas as pd

    from motor_lake.star_schema_html import escrever_star_schema_html
    contexto = {
        "nome": "loja", "projeto": {},
        "dims": {"dim_loja": pd.DataFrame(
            {"sk_loja": [-1, 1], "regiao": ["Não informado", "Sul"]})},
        "fatos": {"fato_vendas": pd.DataFrame(
            {"sk_loja": [1, 1], "valor": [100.0, 200.0]})},
        "calendario": pd.DataFrame(
            {"data": pd.date_range("2024-01-01", periods=31)}),
        "silver": {}}
    caminho = tmp_path / "star.html"
    escrever_star_schema_html(contexto, caminho)
    html = caminho.read_text(encoding="utf-8")
    assert 'role="tablist" aria-label=' in html
    for aba in ("desenho", "pbi", "dax", "entenda"):
        assert f'id="tab-{aba}" aria-controls="{aba}"' in html
        assert f'id="{aba}" role="tabpanel" aria-labelledby="tab-{aba}"' \
            in html
    assert "ArrowRight" in html and "ArrowLeft" in html
    assert "x.tabIndex = x === b ? 0 : -1" in html  # roving tabindex
    assert 'tabindex="0" role="button" aria-label="Tabela ' in html
    assert 'tabindex="0" role="button" aria-label="Relação ' in html
    assert 'aria-live="polite"' in html
    assert "focoTabela" in html  # redesenho devolve o foco
    assert "<th>" not in html and '<th class=' not in html

    # JS dos dois HTML continua sintaticamente válido
    node = shutil.which("node")
    if node:
        for nome, texto in (("painel", painel), ("star", html)):
            scripts = re.findall(r"<script>(.*?)</script>", texto, re.S)
            for i, script in enumerate(scripts):
                if "__DADOS__" in script:
                    script = script.replace("__DADOS__", "{}")
                arquivo = tmp_path / f"{nome}_{i}.js"
                arquivo.write_text(script, encoding="utf-8")
                subprocess.run([node, "--check", str(arquivo)],
                               check=True, capture_output=True, text=True)


# --- Rodada 50: bateria final completa ----------------------------------

def test_rodada50_bateria_final_schema_e_seguranca():
    # Bateria: suíte inteira, domínios/artefatos (testes das rodadas
    # anteriores), segurança (pip-audit limpo, nenhum segredo
    # versionado), performance e bancos reais rápidos (PostgreSQL 16 e
    # MariaDB 10.11, 50 mil linhas cada pela fonte banco, soma idêntica
    # nos dois e no esperado). A bateria pegou regressão da rodada 49:
    # o aria-label do gráfico interpolava ${rel.titulo} cru e a trava
    # anti-XSS da rodada 3 reprovou — setAttribute não interpreta HTML,
    # mas a invariante "dado nunca entra cru em template" ficou de pé
    # com a montagem por join.
    import json
    import re
    import subprocess

    painel = (RAIZ / "motor_lake/templates/painel.html").read_text(
        encoding="utf-8")
    assert "${rel.titulo}" not in painel

    # schema do editor cobre os campos novos das rodadas 46-47
    from motor_lake.validacao_config import _CAMPOS
    schema = json.loads((RAIZ / "config/projetos.schema.json")
                        .read_text(encoding="utf-8"))
    projeto = schema["additionalProperties"]["properties"]
    modelo = projeto["modelo"]["properties"]
    assert set(_CAMPOS["modelo"]) <= set(modelo)
    remota = modelo["remotas"]["additionalProperties"]["properties"]
    assert set(_CAMPOS["remota"]) <= set(remota)
    fonte = projeto["fontes"]["additionalProperties"]["properties"]
    assert set(_CAMPOS["fonte"]) <= set(fonte)

    # nenhum segredo versionado
    arquivos = subprocess.run(["git", "ls-files"], cwd=RAIZ,
                              capture_output=True, text=True).stdout.splitlines()
    assert not [a for a in arquivos
                if re.search(r"(^|/)\.env$|credential|\.pem$|\.key$", a)]
    for arquivo in arquivos:
        if arquivo.endswith((".py", ".yaml", ".yml", ".md", ".json")):
            conteudo = (RAIZ / arquivo).read_text(
                encoding="utf-8", errors="ignore")
            assert not re.search(
                r"(?i)(api[_-]?key|client_secret|password)\s*[:=]\s*"
                r"[\"'][A-Za-z0-9_\-]{16,}[\"']", conteudo), arquivo
