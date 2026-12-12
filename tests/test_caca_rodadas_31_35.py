"""Caça a defeitos, rodadas 31-35: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 31: esteira SQL origem→destino em escala e concorrência ---

def test_rodada31_auditoria_sem_nested_loop_e_trava_por_schema():
    # Provado ao vivo: PostgreSQL origem 300 mil linhas + MariaDB 300 mil
    # -> destino PostgreSQL. A auditoria silver x gold usava
    # 'IS NOT DISTINCT FROM' no predicado da chave, que o PostgreSQL só
    # resolve com nested loop: >173s preso na 1ª checagem (morto na mão);
    # com '=' (hash join) a esteira inteira publica em ~20s, soma idêntica
    # à origem nos dois servidores. Duas cargas simultâneas de bancos com
    # nomes diferentes mas mesmos schemas de destino também publicavam
    # juntas e um sobrescrevia o Gold do outro.
    texto = (RAIZ / "motor/auditoria.py").read_text(encoding="utf-8")
    assert "IS NOT DISTINCT FROM g." not in texto

    from rodar_sql import chave_da_trava
    # quem compartilha schema compartilha a trava, chame o banco como chamar
    assert chave_da_trava("destino", "dw_silver", "dw_gold") == \
        chave_da_trava("destino", "dw_silver", "dw_gold")
    assert chave_da_trava("destino", "dw_silver", "dw_gold") != \
        chave_da_trava("destino", "outro_silver", "outro_gold")
    assert chave_da_trava("destino", "dw_silver", "dw_gold") != \
        chave_da_trava("outro_destino", "dw_silver", "dw_gold")

    # schema silver/gold longo: staging '<schema>_stg_<carimbo+pid>' passa
    # dos 63 do PostgreSQL e trunca em silêncio (o pid é o que cai fora,
    # duas rodadas colidem no mesmo staging)
    from motor_lake.validacao_config import validar_bancos
    longo = "dw_silver_" + "x" * 30
    problemas = validar_bancos({"b": {"schema_silver": longo,
                                      "schema_gold": "dw_gold"}})
    assert any("schema_silver" in p and "31" in p for p in problemas)
    assert validar_bancos({"b": {"schema_silver": "s" * 31,
                                 "schema_gold": "dw_gold"}}) == [] or \
        not any("31" in p for p in validar_bancos(
            {"b": {"schema_silver": "s" * 31, "schema_gold": "dw_gold"}}))


def test_rodada31_destino_divergente_nao_apaga_em_silencio():
    # Tabela guardada à mão no schema publicado e view de outro schema
    # apontando para ele sumiam no DROP SCHEMA ... CASCADE da troca.
    import pytest

    from motor.gold_sql import _conferir_schema_destino

    class Resultado:
        def __init__(self, valores):
            self._valores = valores

        def scalars(self):
            return self

        def all(self):
            return self._valores

    class ConexaoFalsa:
        def __init__(self, extras, dependentes):
            self.respostas = [extras, dependentes]

        def execute(self, _sql, _params=None):
            return Resultado(self.respostas.pop(0))

    _conferir_schema_destino(ConexaoFalsa([], []), "dw_gold", "dw_gold_stg_x")
    with pytest.raises(ValueError, match="tabela_manual"):
        _conferir_schema_destino(
            ConexaoFalsa(["tabela_manual"], []), "dw_gold", "dw_gold_stg_x")
    with pytest.raises(ValueError, match=r"public\.vw_fato"):
        _conferir_schema_destino(
            ConexaoFalsa([], ["public.vw_fato"]), "dw_gold", "dw_gold_stg_x")


def test_rodada31_bronze_parquet_lotes_com_schema_consistente(tmp_path):
    # Coluna esparsa (nula no 1º lote, valor depois) gerava parts Parquet
    # com tipos divergentes (null x int) e o Bronze inteiro ficava
    # ilegível como conjunto. Os lotes saem na representação textual do
    # snapshot, igual à tabela TEXT do destino.
    import pandas as pd

    from motor.snapshot_sql import _gravar_parquet_bronze

    linhas = [(1, None), (2, None), (3, 30), (4, 40)]
    for numero, lote in enumerate((linhas[:2], linhas[2:])):
        _gravar_parquet_bronze(lote, ["id", "extra"],
                               tmp_path / f"part-{numero:05d}.parquet")
    junto = pd.read_parquet(tmp_path)
    assert len(junto) == 4
    assert junto["extra"].tolist()[2:] == ["30", "40"]


# --- Rodada 32: fonte HTTP/API real local (+ banco) ---

def test_rodada32_fonte_api_e_banco_extraem_para_o_bronze(tmp_path, monkeypatch):
    # A configuração sempre prometeu fonte de sistema ("a esteira busca
    # sozinha"), mas o buscador não existia: projeto só de fonte caía em
    # "sem planilhas" e projeto misto lia foto velha em silêncio.
    # Servidor HTTP local com paginação por parâmetro, autenticação,
    # 500/429 transitórios, timeout, JSON aninhado e página repetida.
    import json
    import sqlite3
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlsplit

    import pytest

    from motor_lake.fontes_sistema import ErroFonteSistema, extrair_fontes

    contador = {}

    class Manipulador(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, obj, codigo=200, cabecalhos=None):
            corpo = json.dumps(obj).encode()
            self.send_response(codigo)
            for k, v in (cabecalhos or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def do_GET(self):
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            contador[u.path] = contador.get(u.path, 0) + 1
            if u.path == "/pedidos":
                if self.headers.get("Authorization") != "Bearer segredo":
                    return self._json({"erro": "sem token"}, 401)
                pagina = int(q.get("pagina", ["1"])[0])
                todos = [{"id": i, "cliente": {"uf": "SP"}} for i in range(1, 8)]
                return self._json({"dados": {"itens":
                                              todos[(pagina - 1) * 2:pagina * 2]}})
            if u.path == "/instavel":
                if contador[u.path] == 1:
                    return self._json({"erro": "boom"}, 500)
                if contador[u.path] == 2:
                    return self._json({"erro": "calma"}, 429,
                                      {"Retry-After": "0"})
                return self._json([{"id": 1}])
            if u.path == "/loop":
                return self._json([{"id": 1}, {"id": 2}])
            return self._json({"erro": "nada"}, 404)

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manipulador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{servidor.server_port}"
    monkeypatch.setenv("TOKEN_RODADA32", "segredo")

    def projeto(fonte):
        return {"fontes": {"f": fonte}, "tabelas": {"t": {"fonte": "f"}}}

    try:
        registros = extrair_fontes(projeto({
            "tipo": "api", "url": f"{base}/pedidos", "lista": "dados.itens",
            "token_env": "TOKEN_RODADA32",
            "paginacao": {"parametro_pagina": "pagina", "tamanho": 2},
        }), tmp_path / "bronze", tmp_path)
        dados = json.loads((tmp_path / "bronze/f/f.json").read_text())
        assert [d["id"] for d in dados] == list(range(1, 8))
        assert dados[0]["cliente"]["uf"] == "SP"  # aninhado preservado
        assert registros[0]["paginas"] == 4

        # 500 -> 429 -> 200: retry resolve sem intervenção
        extrair_fontes(projeto({"tipo": "api", "url": f"{base}/instavel"}),
                       tmp_path / "bronze2", tmp_path)
        assert contador["/instavel"] == 3

        # sem token: 401 nomeado, foto anterior preservada
        foto_antes = (tmp_path / "bronze/f/f.json").read_text()
        with pytest.raises(ErroFonteSistema, match="401"):
            extrair_fontes(projeto({"tipo": "api", "url": f"{base}/pedidos",
                                    "lista": "dados.itens"}),
                           tmp_path / "bronze", tmp_path)
        assert (tmp_path / "bronze/f/f.json").read_text() == foto_antes

        # paginação que não avança é recusada, não vira laço infinito
        with pytest.raises(ErroFonteSistema, match="não está avançando"):
            extrair_fontes(projeto({
                "tipo": "api", "url": f"{base}/loop",
                "paginacao": {"parametro_pagina": "pagina", "tamanho": 2}}),
                tmp_path / "bronze3", tmp_path)
    finally:
        servidor.shutdown()

    # fonte banco: SQLite real, consulta de escrita recusada
    banco = tmp_path / "sac.db"
    con = sqlite3.connect(banco)
    con.execute("create table chamados(protocolo int, status text)")
    con.executemany("insert into chamados values(?,?)",
                    [(i, "aberto") for i in range(1, 51)])
    con.commit()
    con.close()
    extrair_fontes(projeto({"tipo": "banco", "url": f"sqlite:///{banco}",
                            "consulta": "SELECT * FROM chamados"}),
                   tmp_path / "bronze4", tmp_path)
    assert len(json.loads((tmp_path / "bronze4/f/f.json").read_text())) == 50
    with pytest.raises(ErroFonteSistema, match="recusada"):
        extrair_fontes(projeto({"tipo": "banco", "url": f"sqlite:///{banco}",
                                "consulta": "DELETE FROM chamados"}),
                       tmp_path / "bronze4", tmp_path)


# --- Rodada 33: calendário de eventos e fusos ---

def test_rodada33_evento_cruzando_ano_bissexto_e_fuso():
    # Recesso 20/12-05/01: o janeiro do primeiro ano dos dados saía
    # "Sem evento" (a ocorrência começa no ano anterior) e eh_feriado
    # dizia que 01/01 não era feriado. 29/02 era impossível de declarar,
    # 5ª ocorrência derrubava a rodada, ocorrência 0/-2 valiam em
    # silêncio com outro significado e vigência/janela/exceção malformadas
    # quebravam com erro cru. Ano fiscal inválido era ignorado no DAX.
    from datetime import date

    import pandas as pd

    from motor_lake.limpeza import _conv_data
    from motor_lake.motor import construir_calendario
    from motor_lake.validacao_config import validar_projetos
    from transformacao import eventos as ev

    def evento(regra, **kw):
        return {"evento": kw.pop("nome", "E"), "tipo": kw.pop("tipo", "sazonal"),
                "prioridade": 1, "regra": regra, **kw}

    recesso = evento({"tipo": "intervalo_anual", "inicio": "12-20",
                      "fim": "01-05"}, nome="Recesso")
    cal, _ = construir_calendario(
        pd.to_datetime(["2026-01-03", "2026-06-01"]), [recesso])
    janeiro = cal[cal["data"].dt.month == 1]
    assert (janeiro.head(5)["evento_principal"] == "Recesso").all()
    assert (janeiro.iloc[5]["evento_principal"] == "Sem evento")
    feriado = evento({"tipo": "intervalo_anual", "inicio": "12-24",
                      "fim": "01-02"}, nome="F", tipo="feriado")
    assert ev.eh_feriado(date(2026, 1, 1), [feriado])

    bissexto = evento({"tipo": "data_fixa_anual", "mes": 2, "dia": 29})
    assert ev.verificar([bissexto]) == []
    assert ev.calcular_ocorrencias(bissexto, 2023, 2025) == [
        (date(2024, 2, 29), date(2024, 2, 29))]

    quinta = evento({"tipo": "dia_da_semana_do_mes", "mes": 2,
                     "dia_semana": "segunda", "ocorrencia": 5})
    assert ev.verificar([quinta]) == []
    assert ev.calcular_ocorrencias(quinta, 2026, 2026) == []  # só 4 segundas
    for invalida in (0, -2, 6):
        e = evento({"tipo": "dia_da_semana_do_mes", "mes": 2,
                    "dia_semana": "segunda", "ocorrencia": invalida})
        assert ev.verificar([e]), invalida

    for quebrado in (
            evento({"tipo": "mes_inteiro", "mes": 5}, vigencia={"de": "abc"}),
            evento({"tipo": "mes_inteiro", "mes": 5}, janela="7 dias"),
            evento({"tipo": "data_fixa_anual", "mes": 5, "dia": 1},
                   excecoes={2026: "2026-05-02"}),
            evento({"tipo": "data_fixa_anual", "mes": 5, "dia": 1},
                   janela={"dias_antes": 10 ** 7})):
        assert ev.verificar([quebrado])

    # feriado municipal/estadual declarado sobre os nacionais
    from pathlib import Path

    from motor_lake.config import carregar_eventos
    eventos = carregar_eventos({"eventos": {
        "feriados_br": True, "remover": ["Corpus Christi"], "eventos": [
            {"evento": "Aniversário da Cidade", "tipo": "feriado",
             "prioridade": 5,
             "regra": {"tipo": "data_fixa_anual", "mes": 1, "dia": 25}}]}},
        Path("."))
    assert ev.eh_feriado(date(2026, 1, 25), eventos)
    assert not ev.eh_feriado(date(2026, 6, 4), eventos)  # removido

    # fuso declarado: instante UTC vira o dia local (com DST histórico);
    # sem fuso, vale o dia escrito (comportamento histórico)
    assert _conv_data("2026-01-15T01:30:00Z")[0] == pd.Timestamp("2026-01-15")
    assert _conv_data("2026-01-15T01:30:00Z",
                      "America/Sao_Paulo")[0] == pd.Timestamp("2026-01-14")
    assert _conv_data("2019-02-17T01:30:00Z",
                      "America/Sao_Paulo")[0] == pd.Timestamp("2019-02-16")

    projeto = {"p": {"analise": {"ano_fiscal_fim": "13-40"},
                     "tabelas": {"t": {"chave": ["id"], "colunas": {
                         "id": {"tipo": "inteiro"},
                         "data": {"tipo": "data", "fuso": "Marte/Olimpo"}}}}}}
    problemas = validar_projetos(projeto)
    assert any("ano_fiscal_fim" in p for p in problemas)
    assert any("fuso" in p for p in problemas)


# --- Rodada 34: lake em caminho difícil ---

def test_rodada34_caixa_extensoes_e_caminho(tmp_path, monkeypatch):
    # .ndjson/.jsonl/.tsv o leitor já lia, mas fora da lista de extensões
    # o arquivo era ignorado em silêncio; 'Vendas_2027.CSV' não casava com
    # 'vendas_*.csv' no Linux (no Windows casava); 'Vendas' x 'vendas'
    # viram a mesma pasta no OneDrive; DATALAKE_PASTA com %VAR% virava
    # pasta literal; publicar entre discos copiava direto para o destino
    # e uma queda no meio deixava destino parcial com o .antigo sendo
    # apagado na rodada seguinte.
    import os

    from motor_lake.caminhos import raiz_do_lake
    from motor_lake.motor import _casa_padrao, listar_arquivos, publicar
    from motor_lake.validacao_config import validar_projetos

    bronze = tmp_path / "bronze"
    bronze.mkdir()
    (bronze / "Vendas_2027.CSV").write_text("id,valor\n1,10\n")
    (bronze / "vendas_2026.csv").write_text("id,valor\n2,20\n")
    (bronze / "pedidos.ndjson").write_text('{"id": 1}\n')
    (bronze / "estoque.tsv").write_text("id\tvalor\n1\t10\n")
    nomes = {p.name for p in listar_arquivos(bronze, "vendas_*.csv")[0]}
    assert nomes == {"Vendas_2027.CSV", "vendas_2026.csv"}
    assert [p.name for p in listar_arquivos(bronze, "*.ndjson")[0]] == \
        ["pedidos.ndjson"]
    assert [p.name for p in listar_arquivos(bronze, "*.tsv")[0]] == \
        ["estoque.tsv"]
    assert _casa_padrao("fonte/extracao.json", "fonte/*")
    assert not _casa_padrao("sub/vendas_1.csv", "vendas_*.csv")
    assert _casa_padrao("sub/vendas_1.csv", "**/*.csv")

    tabela = {"arquivos": "*.csv", "chave": ["id"],
              "colunas": {"id": {"tipo": "inteiro"}}}
    problemas = validar_projetos({
        "Vendas": {"tabelas": {"t": tabela}},
        "vendas": {"tabelas": {"t": tabela}},
        "p": {"tabelas": {"Pedidos": tabela, "pedidos": tabela}},
        "x" * 100: {"tabelas": {"t": tabela}},
    })
    assert sum("só diferem na caixa" in p for p in problemas) == 2
    assert any("longo demais" in p for p in problemas)

    monkeypatch.setenv("DATALAKE_PASTA", "'$HOME/lake_teste_rodada34'")
    assert raiz_do_lake() == Path.home() / "lake_teste_rodada34"

    # publicar com temporária em outro filesystem (tmpfs x disco):
    # o destino recebe a versão nova inteira e nenhum staging sobra
    import tempfile
    destino = tmp_path / "3_gold" / "projeto"
    destino.mkdir(parents=True)
    (destino / "velho.txt").write_text("velho")
    with tempfile.TemporaryDirectory(dir="/var/tmp") as outro:
        temporaria = Path(outro) / "novo"
        temporaria.mkdir()
        (temporaria / "novo.txt").write_text("novo")
        publicar(temporaria, destino)
    assert (destino / "novo.txt").read_text() == "novo"
    assert not (destino / "velho.txt").exists()
    assert not list(destino.parent.glob(".tmp_publicar_*"))
    assert os.path.isdir(destino)


# --- Rodada 35: bateria de confirmação 2 ---

def test_rodada35_mascaramento_automatico_cobre_nome_de_pessoa():
    # Repetição das frentes duras (segurança/LGPD/invariantes/números)
    # inteiras + sondas novas nas superfícies das rodadas 31-34. A sonda
    # nova de LGPD (PII vinda de API, mascarar_automatico ligado) achou o
    # nome inteiro em Silver/Gold/regras sugeridas: o automático só
    # cobria cpf/email/telefone. Nome de produto/cidade não mascara.
    from motor_lake.privacidade import colunas_sensiveis

    projeto = {"privacidade": {"mascarar_automatico": True},
               "tabelas": {"t": {"colunas": {
                   "nome": {"tipo": "texto"},
                   "nome_cliente": {"tipo": "texto"},
                   "nome_produto": {"tipo": "texto"},
                   "nome_cidade": {"tipo": "texto"},
                   "endereco": {"tipo": "texto"},
                   "email": {"tipo": "email"},
                   "valor": {"tipo": "numero"}}}}}
    sensiveis = colunas_sensiveis(projeto)
    assert {"nome", "nome_cliente", "endereco", "email"} <= set(sensiveis)
    assert "nome_produto" not in sensiveis
    assert "nome_cidade" not in sensiveis
    assert "valor" not in sensiveis
    # LGPD por padrão (auditoria de maturidade): sem declaração mascara
    assert colunas_sensiveis({"tabelas": projeto["tabelas"]}) == sensiveis
    opt_out = {"privacidade": {"mascarar_automatico": False}, "tabelas": projeto["tabelas"]}
    assert colunas_sensiveis(opt_out) == {}
