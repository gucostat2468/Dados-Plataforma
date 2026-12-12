"""Caça a defeitos, rodadas 41-45: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 41: segurança de linha/coluna declarada (RLS/OLS) -----------

def test_rodada41_rls_ols_declarado_e_vazamento_artefatos(tmp_path):
    # Antes, 'seguranca:' era ignorado em silêncio (nem referência quebrada
    # reprovava): a pessoa achava que o gerente do Sul só via o Sul, sem
    # papel nenhum gerado e com relatório/HTML mostrando tudo.
    import pandas as pd

    from motor_lake.guia_modelo import gerar_guia
    from motor_lake.seguranca_modelo import montar_seguranca
    from motor_lake.validacao_config import validar_projetos

    projeto = {
        "tabelas": {"vendas": {"arquivos": "v.csv", "chave": "id", "colunas": {
            "id": {"tipo": "inteiro"}, "regiao": {"tipo": "texto"},
            "email_vendedor": {"tipo": "email"}, "valor": {"tipo": "numero"},
            "custo": {"tipo": "numero"}}}},
        "modelo": {
            "dimensoes": {
                "dim_loja": {"tabela": "vendas", "chave": ["regiao"],
                             "atributos": ["regiao"]},
                "dim_vendedor": {"tabela": "vendas", "chave": ["email_vendedor"],
                                 "atributos": ["email_vendedor"]},
                "dim_solta": {"tabela": "vendas", "chave": ["regiao"],
                              "atributos": ["regiao"]}},
            "fatos": {"fato_vendas": {
                "tabela": "vendas", "grao": ["id"],
                "dimensoes": ["dim_loja", "dim_vendedor"],
                "medidas": ["valor", "custo"]}}},
        "seguranca": {"papeis": {
            "gerente_sul": {
                "descricao": "Só o Sul, sem custo",
                "filtros": [
                    {"tabela": "dim_loja", "coluna": "regiao",
                     "valores": ["Sul", 'Norte "x"']},
                    {"tabela": "dim_vendedor", "coluna": "email_vendedor",
                     "usuario": True}],
                "colunas_ocultas": ["fato_vendas.custo"]}}}}
    assert validar_projetos({"loja": projeto}) == []

    dims = {"dim_loja": pd.DataFrame({"sk_loja": [-1, 1, 2],
                                      "regiao": ["Não informado", "Sul", "Norte"]}),
            "dim_vendedor": pd.DataFrame({
                "sk_vendedor": [-1, 1],
                "email_vendedor": ["Não informado", "ana@empresa.com"]})}
    fatos = {"fato_vendas": pd.DataFrame({
        "id": [1, 2], "sk_loja": [1, 2], "sk_vendedor": [1, 1],
        "valor": [100.0, 200.0], "custo": [60.0, 120.0]})}
    seg = montar_seguranca("loja", projeto, dims, fatos)
    papel = seg["papeis"][0]
    assert papel["filtros_dax"]["dim_loja"] == \
        '\'dim_loja\'[regiao] IN {"Sul", "Norte ""x"""}'
    assert papel["filtros_dax"]["dim_vendedor"] == \
        "'dim_vendedor'[email_vendedor] = USERPRINCIPALNAME()"
    # valor inexistente nos dados avisa (grafia errada = papel cego)
    assert any('Norte "x"' in a and "não existe" in a for a in papel["avisos"])

    guia = gerar_guia("loja", projeto, dims, fatos, pd.DataFrame(), {},
                      tmp_path, tmp_path / "loja_guia_power_bi.md")
    texto_guia = guia.read_text(encoding="utf-8")
    assert "gerente_sul" in texto_guia
    assert "sem filtro de papel" in texto_guia  # artefato não respeita RLS
    arquivo_seg = tmp_path / "loja_seguranca_rls.md"
    assert arquivo_seg.exists()
    texto_seg = arquivo_seg.read_text(encoding="utf-8")
    assert "USERPRINCIPALNAME()" in texto_seg
    assert "fato_vendas.custo" in texto_seg
    assert "todos os dados, sem filtro de papel" in texto_seg

    # configuração quebrada reprova nomeando o campo (antes passava tudo)
    quebrado = {"loja": {**projeto, "seguranca": {"papeis": {
        "Gerente": {"filtros": [{"tabela": "dim_inexistente", "coluna": "x",
                                 "valores": ["Sul"]}]},
        "gerente": {"filtros": [{"tabela": "dim_solta", "coluna": "regiao",
                                 "valores": ["Sul"], "usuario": True}],
                    "colunas_ocultas": ["dim_loja.sk_loja",
                                        "fato_vendas.inexistente"]},
        "vazio": {"filtros": [{"tabela": "dim_loja", "coluna": "regiao",
                               "valores": []}]}}}}}
    problemas = validar_projetos(quebrado)
    assert any("dim_inexistente" in p for p in problemas)
    assert any("só difere na caixa" in p for p in problemas)
    assert any("não está ligada a nenhum fato" in p for p in problemas)
    assert any("só um dos três" in p for p in problemas)
    assert any("chave de relacionamento" in p for p in problemas)
    assert any("inexistente" in p and "colunas_ocultas" in p for p in problemas)
    assert any("valores: lista não vazia" in p for p in problemas)


# --- Rodada 42: API com cursor/GraphQL local -----------------------------

def test_rodada42_cursor_e_graphql(tmp_path):
    # Cursor opaco e GraphQL não existiam: 'graphql:' era ignorado (GET no
    # endpoint) e paginacao de cursor reprovava como campo desconhecido.
    # Erro parcial GraphQL (data + errors) publicaria metade em silêncio.
    import json
    import threading
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import pytest

    from motor_lake.fontes_sistema import ErroFonteSistema, _extrair_api
    from motor_lake.validacao_config import validar_projetos

    chamadas = []

    class Servidor(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, obj, code=200):
            corpo = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def do_GET(self):
            partes = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(partes.query)
            chamadas.append(self.path)
            if partes.path == "/cursor":
                cursor = (qs.get("after") or [None])[0]
                paginas = {
                    None: ([{"id": 1}, {"id": 2}], "c/2+opaco=", True),
                    "c/2+opaco=": ([{"id": 2}, {"id": 3}], "c3", True),
                    "c3": ([{"id": 4}], "c4", False)}
                dados, proximo, tem = paginas[cursor]
                self._json({"dados": dados, "page_info": {
                    "end_cursor": proximo, "has_next_page": tem}})
            elif partes.path == "/cursor-laco":
                # conteúdo muda (carimbo), cursor não: só a trava de
                # cursor repetido pega este laço
                n = sum(1 for c in chamadas if "cursor-laco" in str(c))
                self._json({"dados": [{"id": n}], "page_info": {
                    "end_cursor": "sempre", "has_next_page": True}})
            elif partes.path == "/cursor-sem-cursor":
                self._json({"dados": [{"id": 1}], "page_info": {
                    "end_cursor": None, "has_next_page": True}})

        def do_POST(self):
            corpo = json.loads(self.rfile.read(
                int(self.headers.get("Content-Length") or 0)))
            chamadas.append(corpo)
            variaveis = corpo.get("variables") or {}
            if "parcial" in corpo["query"]:
                self._json({"data": {"vendas": {"edges": [
                    {"node": {"id": 1}}], "pageInfo": {
                    "endCursor": None, "hasNextPage": False}}},
                    "errors": [{"message": "campo custo indisponível",
                                "path": ["vendas", "custo"]}]})
                return
            after = variaveis.get("after")
            paginas = {
                None: ([1, 2], "g2", True),
                "g2": ([3], "g3", False)}
            ids, proximo, tem = paginas[after]
            self._json({"data": {"vendas": {
                "edges": [{"node": {"id": i, "loja": variaveis.get("loja")}}
                          for i in ids],
                "pageInfo": {"endCursor": proximo, "hasNextPage": tem}}}})

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{servidor.server_address[1]}"
    try:
        # cursor REST opaco (com / + =) + duplicada entre páginas
        registros, detalhe = _extrair_api("api", {
            "tipo": "api", "url": f"{base}/cursor?tag=a&tag=b",
            "lista": "dados", "chave_registro": "id",
            "paginacao": {"parametro_cursor": "after",
                          "campo_cursor": "page_info.end_cursor",
                          "campo_tem_proxima": "page_info.has_next_page"}},
            tmp_path)
        assert [r["id"] for r in registros] == [1, 2, 3, 4]
        assert detalhe["paginas"] == 3
        assert detalhe["duplicados_entre_paginas"] == 1
        assert "tag=a&tag=b" in chamadas[1]  # filtro repetido preservado

        with pytest.raises(ErroFonteSistema, match="cursor.*repetiu"):
            _extrair_api("api", {
                "tipo": "api", "url": f"{base}/cursor-laco", "lista": "dados",
                "paginacao": {"parametro_cursor": "after",
                              "campo_cursor": "page_info.end_cursor",
                              "campo_tem_proxima": "page_info.has_next_page"}},
                tmp_path)
        with pytest.raises(ErroFonteSistema, match="não mandou cursor"):
            _extrair_api("api", {
                "tipo": "api", "url": f"{base}/cursor-sem-cursor",
                "lista": "dados",
                "paginacao": {"parametro_cursor": "after",
                              "campo_cursor": "page_info.end_cursor",
                              "campo_tem_proxima": "page_info.has_next_page"}},
                tmp_path)

        # GraphQL Relay: variáveis, edges/node, cursor na variável
        consulta = ("query($after: String, $first: Int, $loja: Int) "
                    "{ vendas(after: $after, first: $first, loja: $loja) "
                    "{ edges { node { id loja } } "
                    "pageInfo { endCursor hasNextPage } } }")
        fonte_gql = {
            "tipo": "api", "url": f"{base}/graphql",
            "lista": "data.vendas.edges",
            "graphql": {"consulta": consulta, "variaveis": {"loja": 7},
                        "campo_no": "node"},
            "paginacao": {"variavel_cursor": "after",
                          "variavel_tamanho": "first", "tamanho": 2,
                          "campo_cursor": "data.vendas.pageInfo.endCursor",
                          "campo_tem_proxima":
                              "data.vendas.pageInfo.hasNextPage"}}
        registros, detalhe = _extrair_api("api", fonte_gql, tmp_path)
        assert registros == [{"id": 1, "loja": 7}, {"id": 2, "loja": 7},
                             {"id": 3, "loja": 7}]
        assert detalhe["paginas"] == 2
        posts = [c for c in chamadas if isinstance(c, dict)]
        assert posts[0]["variables"] == {"loja": 7, "after": None, "first": 2}
        assert posts[1]["variables"]["after"] == "g2"

        # erro parcial: recusa por padrão; aceito só declarado e contado
        parcial = {**fonte_gql, "graphql": {
            "consulta": "query { parcial { id } }", "campo_no": "node"}}
        with pytest.raises(ErroFonteSistema, match="erro.*custo indisponível"):
            _extrair_api("api", parcial, tmp_path)
        aceito = {**parcial, "graphql": {**parcial["graphql"],
                                         "aceitar_erros_parciais": True}}
        registros, detalhe = _extrair_api("api", aceito, tmp_path)
        assert registros == [{"id": 1}]
        assert detalhe["erros_parciais_graphql"] == 1

        # mutation e profundidade: recusados antes de chamar
        with pytest.raises(ErroFonteSistema, match="só leitura"):
            _extrair_api("api", {**fonte_gql, "graphql": {
                "consulta": "mutation { apagar(id: 1) }"}}, tmp_path)
        profunda = "query { a { b { c { d { e { id } } } } } }"
        with pytest.raises(ErroFonteSistema, match="profundidade"):
            _extrair_api("api", {**fonte_gql, "graphql": {
                "consulta": profunda, "limite_profundidade": 3}}, tmp_path)
    finally:
        servidor.shutdown()

    # validação: combinação ambígua e campo chamado mutation (não é escrita)
    projeto = {"loja": {
        "tabelas": {"vendas": {"fonte": "api1", "chave": "id",
                               "colunas": {"id": {"tipo": "inteiro"}}}},
        "fontes": {"api1": {
            "tipo": "api", "url": "https://exemplo.com/graphql",
            "lista": "data.vendas.edges",
            "graphql": {"consulta": "query { mutation { id } }"},
            "paginacao": {"variavel_cursor": "after",
                          "campo_cursor": "data.vendas.pageInfo.endCursor"}}}}}
    assert validar_projetos(projeto) == []
    projeto["loja"]["fontes"]["api1"]["paginacao"]["parametro_pagina"] = "p"
    projeto["loja"]["fontes"]["api1"]["graphql"]["consulta"] = \
        "mutation { apagar }"
    problemas = validar_projetos(projeto)
    assert any("cursor OU" in p for p in problemas)
    assert any("só leitura" in p for p in problemas)


# --- Rodada 43: lake em nuvem simulado (S3/ADLS) --------------------------

def test_rodada43_nuvem_s3_latencia_e_parcial(tmp_path, monkeypatch):
    # DATALAKE_PASTA=s3://... virava pasta LOCAL 's3:/...' em silêncio.
    # Agora recusa nomeando o DATALAKE_NUVEM, e o espelho sobe como versão
    # nova com manifesto por último: queda/latência não mistura versões.
    import hashlib

    import pytest
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")

    from motor_lake.caminhos import raiz_do_lake
    from motor_lake.nuvem import (ErroNuvem, _ClienteS3, destino_nuvem,
                                  ler_manifesto, publicar_na_nuvem)

    monkeypatch.setenv("DATALAKE_PASTA", "s3://meu-bucket/lake")
    with pytest.raises(ValueError, match="DATALAKE_NUVEM"):
        raiz_do_lake()
    monkeypatch.delenv("DATALAKE_PASTA")

    assert destino_nuvem("abfss://lake@conta.dfs.core.windows.net/prod") == {
        "provedor": "azure", "recipiente": "lake", "conta": "conta",
        "prefixo": "prod",
        "endereco": "abfss://lake@conta.dfs.core.windows.net/prod"}
    with pytest.raises(ErroNuvem, match="não reconhecido"):
        destino_nuvem("ftp://servidor/lake")

    gold = tmp_path / "3_gold" / "loja"
    (gold / "modelo").mkdir(parents=True)
    (gold / "modelo" / "fato.parquet").write_bytes(b"parquet-v1" * 100)
    (gold / "loja_relatorio.xlsx").write_bytes(b"excel-v1")

    with moto.mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(
            Bucket="meu-bucket")
        destino = destino_nuvem("s3://meu-bucket/lake")
        cliente = _ClienteS3(destino)

        r1 = publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)
        manifesto = ler_manifesto(destino, cliente=cliente)
        assert manifesto["versao"] == r1["versao"]
        entrada = manifesto["arquivos"]["3_gold/modelo/fato.parquet"]
        assert entrada["sha256"] == hashlib.sha256(b"parquet-v1" * 100).hexdigest()
        assert cliente.get(entrada["chave"]) == b"parquet-v1" * 100

        # latência/erro transitório: falha 2x, terceira passa (retry)
        class Lento:
            def __init__(self, real):
                self.real, self.falhas = real, 2

            def put(self, chave, dados):
                if self.falhas:
                    self.falhas -= 1
                    raise ConnectionError("timeout simulado")
                return self.real.put(chave, dados)

            def __getattr__(self, nome):
                return getattr(self.real, nome)

        (gold / "modelo" / "fato.parquet").write_bytes(b"parquet-v2" * 100)
        esperas = []
        r2 = publicar_na_nuvem({"3_gold": gold}, destino,
                               cliente=Lento(cliente), espera_base=0.01,
                               dormir=esperas.append)
        assert esperas  # esperou entre tentativas
        assert ler_manifesto(destino, cliente=cliente)["versao"] == r2["versao"]

        # arquivo parcial (chega truncado): manifesto NÃO troca
        class Parcial:
            def __init__(self, real):
                self.real = real

            def put(self, chave, dados):
                return self.real.put(chave, dados[:5])

            def __getattr__(self, nome):
                return getattr(self.real, nome)

        (gold / "modelo" / "fato.parquet").write_bytes(b"parquet-v3" * 100)
        with pytest.raises(ErroNuvem, match="parcial"):
            publicar_na_nuvem({"3_gold": gold}, destino,
                              cliente=Parcial(cliente))
        manifesto = ler_manifesto(destino, cliente=cliente)
        assert manifesto["versao"] == r2["versao"]  # anterior intacta
        entrada = manifesto["arquivos"]["3_gold/modelo/fato.parquet"]
        assert cliente.get(entrada["chave"]) == b"parquet-v2" * 100

        # terceira publicação limpa a versão mais antiga, mantém anterior
        r3 = publicar_na_nuvem({"3_gold": gold}, destino, cliente=cliente)
        versoes = {c.split("/")[2] for c in cliente.listar("lake/versoes/")}
        # rodada 48: limpeza só apaga versão mais antiga que a anterior
        # mantida (órfã da publicação parcial sai na próxima); r1 some,
        # vigente e anterior ficam
        assert {r2["versao"], r3["versao"]} <= versoes
        assert r1["versao"] not in versoes


# --- Rodada 44: formato colunar/migração (Parquet/Delta) ------------------

def test_rodada44_parquet_particao_delta_e_evolucao(tmp_path):
    # Partição Hive: coluna só no caminho chegava ausente (quarentena).
    # Delta: sem ler o _delta_log, linha removida na origem ressuscitava.
    # Lista Parquet (ndarray) derrubava o tratamento com TypeError cru e
    # coluna de tipo misto derrubava a gravação com ArrowInvalid cru.
    import json
    from decimal import Decimal

    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    from motor_lake.motor import gravar_parquet, ler_tabela, tratar_tabela

    # particionado ano=/regiao= (com default partition)
    for ano, regiao, ids in [(2024, "Sul", [1, 2]), (2025, "Norte", [3]),
                             (2025, "__HIVE_DEFAULT_PARTITION__", [4])]:
        pasta = tmp_path / "vendas" / f"ano={ano}" / f"regiao={regiao}"
        pasta.mkdir(parents=True)
        pd.DataFrame({"id": ids, "valor": [10.0] * len(ids)}).to_parquet(
            pasta / "part-0.parquet", index=False)
    tabela = {"arquivos": "vendas/**/*.parquet", "chave": "id", "colunas": {
        "id": {"tipo": "inteiro"}, "ano": {"tipo": "inteiro",
                                           "obrigatoria": True},
        "regiao": {"tipo": "texto"}, "valor": {"tipo": "numero"}}}
    bruto, info = ler_tabela(tmp_path, "vendas", tabela)
    silver, quarentena, *_ = tratar_tabela(bruto, tabela)
    assert len(quarentena) == 0
    assert sorted(silver["ano"].tolist()) == [2024, 2024, 2025, 2025]
    assert silver.loc[silver["id"] == 4, "regiao"].iloc[0] is None

    # Delta: add a+b, remove a, re-add a (vale), remove b (some)
    delta = tmp_path / "delta"
    (delta / "_delta_log").mkdir(parents=True)
    pd.DataFrame({"id": [1, 2]}).to_parquet(delta / "part-a.parquet",
                                            index=False)
    pd.DataFrame({"id": [3]}).to_parquet(delta / "part-b.parquet",
                                         index=False)
    acoes = [
        {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}},
        {"metaData": {"id": "x", "partitionColumns": []}},
        {"add": {"path": "part-a.parquet", "partitionValues": {}}},
        {"add": {"path": "part-b.parquet", "partitionValues": {}}},
        {"remove": {"path": "part-a.parquet"}},
        {"add": {"path": "part-a.parquet", "partitionValues": {}}},
        {"remove": {"path": "part-b.parquet"}}]
    (delta / "_delta_log" / "00000000000000000000.json").write_text(
        "\n".join(json.dumps(a) for a in acoes), encoding="utf-8")
    tabela_delta = {"arquivos": "delta/**/*.parquet", "chave": "id",
                    "colunas": {"id": {"tipo": "inteiro"}}}
    bruto, _info = ler_tabela(tmp_path, "vendas", tabela_delta)
    assert sorted(bruto["id"].tolist()) == [1, 2]  # id 3 removido não volta

    # protocolo não suportado: dataset não é lido pela metade, sai nomeado
    (delta / "_delta_log" / "00000000000000000001.json").write_text(
        json.dumps({"protocol": {"minReaderVersion": 3}}), encoding="utf-8")
    bruto, info = ler_tabela(tmp_path, "vendas", tabela_delta)
    assert len(bruto) == 0
    assert any("não suportado" in i["motivo"] for i in info["ilegiveis"])

    # evolução de schema entre arquivos + tipos exóticos
    evo = tmp_path / "evo"
    evo.mkdir()
    pd.DataFrame({"id": [123], "valor": [1.0]}).to_parquet(
        evo / "a.parquet", index=False)
    pq.write_table(pa.table({
        "id": ["00124"],
        "valor": pa.array([Decimal("2.50")], type=pa.decimal128(10, 2)),
        "tags": pa.array([["x", "y"]]),
        "novo": [9]}), evo / "b.parquet")
    tabela_evo = {"arquivos": "evo/*.parquet", "chave": "id", "colunas": {
        "id": {"tipo": "texto"}, "valor": {"tipo": "numero"},
        "tags": {"tipo": "texto"}}}
    bruto, info = ler_tabela(tmp_path, "vendas", tabela_evo)
    silver, quarentena, *_ = tratar_tabela(bruto, tabela_evo)
    assert sorted(silver["id"].tolist()) == ["00124", "123"]
    assert silver.loc[silver["id"] == "00124", "valor"].iloc[0] == 2.5
    assert silver.loc[silver["id"] == "00124", "tags"].iloc[0] == '["x", "y"]'
    assert any("novo" in a["colunas_ignoradas"] for a in info["avisos"])

    # gravar tipo misto: sai texto, sem ArrowInvalid cru
    gravar_parquet(pd.DataFrame({"a": [1, "dois", 3.5]}), tmp_path / "out",
                   "misto")
    assert pd.read_parquet(tmp_path / "out" / "misto.parquet")["a"].tolist() \
        == ["1", "dois", "3.5"]


# --- Rodada 45: bateria de confirmação 3 ----------------------------------

def test_rodada45_bateria_confirmacao_combinada(tmp_path, monkeypatch):
    # Frentes duras repetidas inteiras (segurança/LGPD/invariantes/números:
    # arquivos 3, 11-15, 16-20, 21-25, 26-30) + ataque combinado nas
    # superfícies novas: RLS + LGPD + espelho na nuvem no mesmo projeto —
    # o que sobe para o S3 é o publicado mascarado, e o guia avisa que
    # artefato não respeita papel. A bateria também pegou o import novo
    # (azure) fora do mapa de requirements da rodada 17, já corrigido.
    import yaml

    import pytest
    boto3 = pytest.importorskip("boto3")
    moto = pytest.importorskip("moto")

    from motor_lake.motor import processar
    from motor_lake.seguranca_modelo import montar_seguranca
    import pandas as pd

    # filtro RLS nomeando pessoa avisa (PII no artefato/Git)
    seg = montar_seguranca("loja", {"seguranca": {"papeis": {"ana": {
        "filtros": [{"tabela": "dim_vendedor", "coluna": "email",
                     "valores": ["ana@empresa.com"]}]}}}},
        {"dim_vendedor": pd.DataFrame(
            {"sk_vendedor": [1], "email": ["ana@empresa.com"]})}, {})
    assert any("nomeia uma pessoa" in a for a in seg["papeis"][0]["avisos"])

    proj = {"limite_quarentena_pct": 60,
            "privacidade": {"mascarar_automatico": True, "mascarar": ["nome"]},
            "tabelas": {"vendas": {"arquivos": "vendas.csv", "chave": ["id"],
                                   "colunas": {
                                       "id": {"tipo": "inteiro"},
                                       "nome": {"tipo": "texto"},
                                       "email": {"tipo": "email"},
                                       "regiao": {"tipo": "texto"},
                                       "data": {"tipo": "data",
                                                "obrigatoria": True},
                                       "valor": {"tipo": "numero"},
                                       "custo": {"tipo": "numero"}}}},
            "modelo": {"dimensoes": {"dim_loja": {
                           "tabela": "vendas", "chave": "regiao",
                           "atributos": ["regiao"]}},
                       "fatos": {"fato_vendas": {
                           "tabela": "vendas", "grao": ["id"], "data": "data",
                           "dimensoes": ["dim_loja"],
                           "medidas": ["valor", "custo"],
                           "degeneradas": ["nome"]}}},
            "seguranca": {"papeis": {"gerente_sul": {
                "filtros": [{"tabela": "dim_loja", "coluna": "regiao",
                             "valores": ["Sul"]}],
                "colunas_ocultas": ["fato_vendas.custo"]}}}}
    linhas = [f"{i};Maria Secreta Silva;maria.secreta@empresa.com;"
              f"{'Sul' if i % 2 else 'Norte'};2024-{(i % 12) + 1:02d}-15;"
              f"{i * 10};{i * 6}" for i in range(1, 61)]
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump({"loja": proj}, allow_unicode=True),
                       encoding="utf-8")
    bronze = tmp_path / "lake" / "1_bronze" / "loja"
    bronze.mkdir(parents=True)
    (bronze / "vendas.csv").write_text(
        "id;nome;email;regiao;data;valor;custo\n" + "\n".join(linhas) + "\n",
        encoding="utf-8")

    monkeypatch.setenv("DATALAKE_NUVEM", "s3://meu-bucket/lake")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "teste")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "teste")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="meu-bucket")
        resultado = processar("loja", raiz_lake=str(tmp_path / "lake"),
                              arquivo_config=str(arquivo),
                              raiz_projeto=tmp_path)
        assert resultado["publicado"], resultado
        assert resultado.get("nuvem", {}).get("arquivos", 0) > 5, resultado
        assert "aviso_nuvem" not in resultado
        objetos = s3.list_objects_v2(Bucket="meu-bucket")["Contents"]
        chaves = [o["Key"] for o in objetos]
        assert "lake/loja/_manifesto.json" in chaves  # rodada 48: subprefixo por projeto
        assert any(c.endswith("loja_seguranca_rls.md") for c in chaves)
        for chave in chaves:
            dados = s3.get_object(Bucket="meu-bucket", Key=chave)["Body"].read()
            if chave.endswith(".xlsx"):
                import io
                import zipfile
                with zipfile.ZipFile(io.BytesIO(dados)) as z:
                    dados = b"".join(z.read(n) for n in z.namelist())
            assert b"Maria Secreta" not in dados, chave
            assert b"maria.secreta" not in dados, chave
    guia = (tmp_path / "lake" / "3_gold" / "loja"
            / "loja_guia_power_bi.md").read_text(encoding="utf-8")
    assert "gerente_sul" in guia and "sem filtro de papel" in guia
