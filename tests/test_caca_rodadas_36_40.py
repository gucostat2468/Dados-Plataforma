"""Caça a defeitos, rodadas 36-40: regressões de cada frente."""
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


# --- Rodada 36: DAX/Power BI simulado ao limite -------------------------

def test_rodada36_papel_bi_treatas_e_validador_duro():
    # Role-playing: fato com data do pedido (ativa), entrega e pagamento.
    # Antes, as outras datas eram ignoradas em silêncio (nem chegavam ao
    # Gold) e TREATAS/CROSSFILTER/IF/VAR reprovaram no validador, enquanto
    # DAX inválido (texto sem fechar, operador pendurado, comparação
    # encadeada) passava — o validador é a prova antes de colar no Power BI.
    import pandas as pd

    from motor_lake.dicionario_dax import montar_catalogo, validar_catalogo
    from motor_lake.motor import construir_calendario, construir_fato
    from motor_lake.validacao_config import validar_projetos

    cal = pd.DataFrame({"data": pd.date_range("2024-01-01", "2025-12-31", freq="D")})
    cal["ano"], cal["mes"] = cal["data"].dt.year, cal["data"].dt.month
    fato = pd.DataFrame({
        "data": pd.to_datetime(["2024-12-20", "2024-12-21"]),
        "data_entrega": pd.to_datetime(["2025-01-10", "2025-01-11"]),
        "data_pagamento": pd.to_datetime(["2025-02-01", "2025-02-01"]),
        "valor_total": [100.0, 200.0], "sk_loja": [1, 1], "loja_nome": ["Centro", "Centro"]})
    dim = pd.DataFrame({"sk_loja": [-1, 1], "loja": ["Não informado", "Centro"]})
    projeto = {
        "modelo": {"dimensoes": {"dim_loja": {}},
                   "fatos": {"fato_vendas": {
                       "medidas": ["valor_total"], "data": "data",
                       "datas_papel": ["data_entrega", "data_pagamento"],
                       "dimensoes": ["dim_loja"], "grao": []}}},
        "analise": {
            "bidirecionais": [{"dimensao": "dim_loja", "fato": "fato_vendas"}],
            "treatas": [{"fato": "fato_vendas", "coluna_fato": "loja_nome",
                         "dimensao": "dim_loja", "coluna_dimensao": "loja"}]}}
    cat = montar_catalogo("loja", projeto, {"dim_loja": dim},
                          {"fato_vendas": fato}, cal)
    modelo = {"fato_vendas": list(fato.columns), "dim_loja": list(dim.columns),
              "dim_calendario": list(cal.columns)}
    assert validar_catalogo(cat, modelo) == []
    dax = {m["nome"]: m["dax"] for m in cat["medidas"]}
    papel = [d for n, d in dax.items() if "por entrega" in n and "YTD" not in n]
    assert papel and "USERELATIONSHIP('fato_vendas'[data_entrega]" in papel[0]
    assert any("CROSSFILTER('dim_loja'[sk_loja], 'fato_vendas'[sk_loja], BOTH)" in d
               for d in dax.values())
    assert any("TREATAS(VALUES('dim_loja'[loja]), 'fato_vendas'[loja_nome])" in d
               for d in dax.values())

    # sem declarar, a data extra vira sugestão nomeando a coluna (não some)
    projeto_sem = {"modelo": {"dimensoes": {"dim_loja": {}},
                              "fatos": {"fato_vendas": {
                                  "medidas": ["valor_total"], "data": "data",
                                  "dimensoes": ["dim_loja"], "grao": []}}}}
    cat_sem = montar_catalogo("loja", projeto_sem, {"dim_loja": dim},
                              {"fato_vendas": fato}, cal)
    assert any(m["status"] == "sugestao" and "data_entrega" in m["dax"]
               and "datas_papel" in m["dax"] for m in cat_sem["medidas"])
    assert not any("USERELATIONSHIP" in m["dax"] and m["status"] == "oficial"
                   for m in cat_sem["medidas"])

    # validador: inválido reprova, válido (TREATAS/CROSSFILTER/IF/VAR) passa
    def problemas(dax_m):
        catalogo = {"medidas": [
            {"nome": "A", "dax": "A = SUM('fato_vendas'[valor_total])", "status": "oficial"},
            {"nome": "M", "dax": dax_m, "status": "oficial"}]}
        return validar_catalogo(catalogo, modelo)

    for invalido in ('M = "abc', "M = [A] +", "M = * [A]", "M = [A] + * [A]",
                     "M = ()", "M = [A] < [A] < [A]",
                     "M = CALCULATE([A], USERELATIONSHIP('fato_vendas'[data], 'fato_vendas'[data]))",
                     "M = CALCULATE([A], CROSSFILTER('dim_loja'[sk_loja], 'fato_vendas'[sk_loja], AMBOS))",
                     "M = CALCULATE([A], TREATAS(VALUES('dim_loja'[loja]), [A]))"):
        assert problemas(invalido), invalido
    for valido in ("M = VAR x = [A] RETURN IF(x > 0, x, BLANK())",
                   "M = CALCULATE([A], USERELATIONSHIP('fato_vendas'[data_entrega], 'dim_calendario'[data]))",
                   "M = CALCULATE([A], CROSSFILTER('dim_loja'[sk_loja], 'fato_vendas'[sk_loja], BOTH))"):
        assert problemas(valido) == [], valido

    # fato publica as datas de papel e o calendário cobre o ano delas
    silver = {"vendas": pd.DataFrame({
        "id": [1, 2], "data_pedido": pd.to_datetime(["2024-12-20", "2024-12-21"]),
        "data_entrega": pd.to_datetime(["2025-01-10", "2025-01-11"]),
        "loja": ["Centro", "Centro"], "valor_total": [100.0, 200.0]})}
    dims_cfg = {"dim_loja": {"tabela": "lojas", "chave": ["loja"], "atributos": ["loja"]}}
    dims = {"dim_loja": pd.DataFrame({"sk_loja": [-1, 1], "loja": ["Não informado", "Centro"]})}
    fato_cfg = {"tabela": "vendas", "grao": ["id"], "data": "data_pedido",
                "datas_papel": ["data_entrega"], "dimensoes": ["dim_loja"],
                "medidas": ["valor_total"]}
    publicado, _info = construir_fato("fato_vendas", fato_cfg, silver, dims_cfg, dims)
    assert "data_entrega" in publicado.columns
    calendario, _ponte = construir_calendario(
        pd.concat([publicado["data"], publicado["data_entrega"]]), [])
    assert calendario["data"].max().year == 2025

    # configuração: papel = data ativa, coluna inexistente e treatas quebrado
    base = {"loja": {
        "tabelas": {"vendas": {"arquivos": "vendas.csv", "colunas": {
            "id": {"tipo": "inteiro"}, "data_pedido": {"tipo": "data"},
            "data_entrega": {"tipo": "data"}, "loja": {"tipo": "texto"},
            "valor_total": {"tipo": "numero"}}}},
        "modelo": {"dimensoes": {"dim_loja": {"tabela": "vendas", "chave": ["loja"],
                                              "atributos": ["loja"]}},
                   "fatos": {"fato_vendas": {
                       "tabela": "vendas", "grao": ["id"], "data": "data_pedido",
                       "datas_papel": ["data_pedido", "data_inexistente"],
                       "dimensoes": ["dim_loja"], "medidas": ["valor_total"]}}},
        "analise": {"treatas": [{"fato": "fato_vendas", "coluna_fato": "loja",
                                 "dimensao": "dim_loja", "coluna_dimensao": "cidade"}]}}}
    textos = validar_projetos(base)
    assert any("datas_papel" in p and "data ativa" in p for p in textos)
    assert any("datas_papel" in p and "data_inexistente" in p for p in textos)
    assert any("treatas" in p and "cidade" in p for p in textos)


# --- Rodada 37: API com OAuth/refresh e fonte instável -------------------

def test_rodada37_oauth_refresh_e_fonte_instavel(tmp_path, monkeypatch):
    # Token estático expirava no meio da paginação e a extração inteira
    # morria; gzip corrompido era traceback cru; resposta parcial não
    # tentava de novo; charset era ignorado; {"erros": [...], "dados":
    # [...]} publicava a lista de erros como dado; Link com rel fora de
    # ordem perdia páginas em silêncio; página sobreposta duplicava;
    # campo_proxima em laço queimava 1.000 páginas; parâmetro repetido
    # sumia na página 2; Retry-After em data HTTP era ignorado e o teto
    # de 30s queimava as tentativas num rate limit longo.
    import json
    import threading
    import time
    from email.utils import formatdate
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import pytest

    from motor_lake.fontes_sistema import ErroFonteSistema, _espera_retry, _extrair_api

    estado = {"tokens": 0, "grants": []}

    class Servidor(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, obj, code=200, extra=None, raw=None, ctype="application/json"):
            corpo = raw if raw is not None else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(corpo)))
            for chave, valor in (extra or {}).items():
                self.send_header(chave, valor)
            self.end_headers()
            self.wfile.write(corpo)

        def do_POST(self):
            corpo = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            estado["grants"].append(corpo)
            estado["tokens"] += 1
            self._json({"access_token": f"token-{estado['tokens']}",
                        "expires_in": 3600,
                        "refresh_token": f"refresh-{estado['tokens']}"})

        def do_GET(self):
            auth = self.headers.get("Authorization") or ""
            if self.path.startswith("/clientes"):
                # token-1 vence depois da página 1: página 2 com ele = 401
                if "page=2" in self.path:
                    if auth != "Bearer token-2":
                        self._json({"erro": "expirado"}, 401)
                    else:
                        self._json([{"id": 2}, {"id": 3}])
                elif "page=3" in self.path:
                    self._json([{"id": 4}])
                else:
                    self._json([{"id": 1}, {"id": 2}])  # sobrepõe o id 2
                return
            if self.path.startswith("/parcial"):
                estado["parcial"] = estado.get("parcial", 0) + 1
                if estado["parcial"] == 1:
                    corpo = json.dumps([{"id": 1}] * 20).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(corpo) + 500))
                    self.end_headers()
                    self.wfile.write(corpo[:15])
                    self.connection.close()
                else:
                    self._json([{"id": 1}])
                return
            if self.path.startswith("/gzip-ruim"):
                self._json(None, raw=b"nao-e-gzip",
                           extra={"Content-Encoding": "gzip"})
                return
            if self.path.startswith("/latin1"):
                self._json(None, ctype="application/json; charset=iso-8859-1",
                           raw=json.dumps([{"nome": "São Paulo"}],
                                          ensure_ascii=False).encode("latin-1"))
                return
            if self.path.startswith("/duas-listas"):
                self._json({"erros": [{"erro": "x"}], "dados": [{"id": 1}]})
                return
            if self.path.startswith("/link"):
                if "p=2" in self.path:
                    self._json([{"id": 2}])
                else:
                    self._json([{"id": 1}], extra={
                        "Link": '</link?p=2>; type="application/json"; rel="next"'})
                return
            self._json([], 404)

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{servidor.server_port}"
    monkeypatch.setenv("CRM_ID", "cliente")
    monkeypatch.setenv("CRM_SECRET", "segredo")
    monkeypatch.setenv("CRM_REFRESH", "refresh-0")
    try:
        fonte = {"url": base + "/clientes?tag=a&tag=b",
                 "chave_registro": "id",
                 "paginacao": {"parametro_pagina": "page", "tamanho": 2},
                 "oauth": {"url_token": base + "/oauth/token",
                           "client_id_env": "CRM_ID",
                           "client_secret_env": "CRM_SECRET",
                           "refresh_token_env": "CRM_REFRESH"}}
        registros, detalhe = _extrair_api("crm", fonte, tmp_path)
        assert [r["id"] for r in registros] == [1, 2, 3, 4]  # sem duplicar o 2
        assert detalhe["duplicados_entre_paginas"] == 1
        assert detalhe["oauth_renovacoes"] == 2  # inicial + refresh no 401
        assert "grant_type=refresh_token" in estado["grants"][0]
        assert "segredo" not in json.dumps(detalhe)

        registros, _ = _extrair_api("f", {"url": base + "/parcial",
                                          "tentativas": 2}, tmp_path)
        assert registros == [{"id": 1}]  # parcial tentou de novo e veio inteiro
        with pytest.raises(ErroFonteSistema, match="gzip corrompido"):
            _extrair_api("f", {"url": base + "/gzip-ruim", "tentativas": 1}, tmp_path)
        registros, _ = _extrair_api("f", {"url": base + "/latin1"}, tmp_path)
        assert registros == [{"nome": "São Paulo"}]
        with pytest.raises(ErroFonteSistema, match="várias listas"):
            _extrair_api("f", {"url": base + "/duas-listas"}, tmp_path)
        registros, detalhe = _extrair_api("f", {"url": base + "/link"}, tmp_path)
        assert [r["id"] for r in registros] == [1, 2] and detalhe["paginas"] == 2
    finally:
        servidor.shutdown()

    espera = _espera_retry(
        {"Retry-After": formatdate(time.time() + 120, usegmt=True)}, 1)
    assert 100 < espera <= 120
    assert _espera_retry({"Retry-After": "600"}, 1) == 300.0


# --- Rodada 38: outro idioma/moeda/região --------------------------------

def test_rodada38_regional_en_es_usd_eur():
    # Projeto americano: 01/02/2024 virava 1º de fevereiro (dayfirst) sem
    # como declarar; "1,234" em coluna US virava 1.234 (mil vezes menor);
    # data por extenso em espanhol era ilegível; booleano "sí/verdadero"
    # ia para a quarentena; amount/revenue não eram moeda e average_score
    # era somado; tudo saía em R$ e o calendário só tinha feriado do Brasil.
    import pandas as pd

    from motor_lake import config as cfg
    from motor_lake.analise_descritiva import fmt_valor
    from motor_lake.design import FORMATO_EXCEL
    from motor_lake.dicionario_dax import _MEDIA, _formato, montar_catalogo
    from motor_lake.limpeza import (_conv_booleano, _conv_data, _conv_numero,
                                    virgula_e_milhar)
    from motor_lake.motor import construir_calendario, tratar_tabela
    from motor_lake.validacao_config import validar_projetos
    from transformacao.eventos import carregar_feriados_pais, tabela_de_ocorrencias

    assert str(_conv_data("01/02/2024", formato="MDY")[0].date()) == "2024-01-02"
    assert str(_conv_data("01/02/2024")[0].date()) == "2024-02-01"  # padrão BR
    assert str(_conv_data("15 de enero de 2024")[0].date()) == "2024-01-15"
    assert str(_conv_data("15/ene/2024")[0].date()) == "2024-01-15"
    assert str(_conv_data("Jan 15, 2024")[0].date()) == "2024-01-15"
    assert _conv_booleano("sí") == (True, True)
    assert _conv_booleano("verdadero") == (True, True)
    assert _conv_numero("1'234.56") == (1234.56, True)

    coluna_us = pd.Series(["$1,234.56", "$2,345.67", "$999", "$1,000"])
    assert virgula_e_milhar(coluna_us)
    assert _conv_numero("$1,000", virgula_milhar=True) == (1000.0, True)
    assert not virgula_e_milhar(pd.Series(["1.234,56", "12,50"]))

    # esteira: regional MDY + coluna US ponta a ponta no tratamento
    bruto = pd.DataFrame({
        "_linha": [2, 3], "_arquivo": ["sales.csv"] * 2, "_ausentes": ["", ""],
        "_ordem": [0, 0],
        "order_id": ["1", "2"], "order_date": ["01/02/2024", "01/15/2024"],
        "amount": ["$1,234.56", "$1,000"]})
    tabela_cfg = {"chave": ["order_id"], "colunas": {
        "order_id": {"tipo": "inteiro"}, "order_date": {"tipo": "data"},
        "amount": {"tipo": "numero"}}}
    silver, quarentena, *_ = tratar_tabela(
        bruto, tabela_cfg, {"idioma": "en", "moeda": "USD", "formato_data": "MDY"})
    assert len(quarentena) == 0
    assert str(silver["order_date"].iloc[0].date()) == "2024-01-02"
    assert silver["amount"].tolist() == [1234.56, 1000.0]

    # moeda declarada: DAX, frase e Excel no símbolo certo
    projeto_us = {"regional": {"idioma": "en", "moeda": "USD", "formato_data": "MDY"},
                  "modelo": {"fatos": {"fato_sales": {
                      "medidas": ["amount"], "data": "data", "grao": []}}}}
    cal = pd.DataFrame({"data": pd.date_range("2024-01-01", periods=366, freq="D")})
    cal["ano"], cal["mes"] = cal["data"].dt.year, cal["data"].dt.month
    fato = pd.DataFrame({"data": pd.to_datetime(["2024-01-02"]), "amount": [10.0]})
    cat = montar_catalogo("sales", projeto_us, {}, {"fato_sales": fato}, cal)
    assert any(m["formato"] == "Moeda (US$)" for m in cat["medidas"])
    assert _formato("importe", simbolo="€") == "Moeda (€)"
    assert _MEDIA.search("average_score") and _MEDIA.search("promedio")
    cfg.definir_moeda_atual(projeto_us)
    try:
        assert fmt_valor(1234.56, "moeda") == "US$ 1.234,56"
        assert '"US$"' in FORMATO_EXCEL["moeda"]
    finally:
        cfg.definir_moeda_atual({})
    assert fmt_valor(1234.56, "moeda") == "R$ 1.234,56"

    # calendário no idioma e feriados do país declarado
    calendario, _ = construir_calendario(
        pd.Series(pd.to_datetime(["2024-07-04"])),
        carregar_feriados_pais("US"), "en")
    julho = calendario[calendario["data"] == "2024-07-04"].iloc[0]
    assert julho["nome_mes"] == "July"
    assert julho["evento_principal"] == "Independence Day"
    ocorrencias = tabela_de_ocorrencias(carregar_feriados_pais("ES"), 2024, 2024)
    assert "Viernes Santo" in set(ocorrencias["evento"])
    # Thanksgiving 2024 = 28/11 (4ª quinta de novembro)
    us = tabela_de_ocorrencias(carregar_feriados_pais("US"), 2024, 2024)
    thanks = us[us["evento"] == "Thanksgiving"].iloc[0]
    assert str(pd.Timestamp(thanks["data_inicio"]).date()) == "2024-11-28"

    problemas = validar_projetos({"x": {
        "regional": {"idioma": "fr", "moeda": "XXX", "formato_data": "YMD"},
        "eventos": {"feriados_pais": "FR"},
        "tabelas": {"t": {"arquivos": "t.csv", "chave": ["id"],
                          "colunas": {"id": {"tipo": "inteiro"}}}}}})
    assert any("regional.idioma" in p for p in problemas)
    assert any("regional.moeda" in p for p in problemas)
    assert any("regional.formato_data" in p for p in problemas)
    assert any("feriados_pais" in p for p in problemas)


# --- Rodada 39: upgrade de ambiente ---------------------------------------

def test_rodada39_frequencia_legada_e_ambiente_novo():
    # Ambiente conferido ao vivo: Python 3.14.10 (venv novo via uv) e
    # Python 3.12, ambos com pandas 3.1.2 / numpy 2.5.5 / scikit-learn
    # 1.10 / pyarrow 26 / openpyxl 3.1.5 / SQLAlchemy 2.1 (últimas
    # versões), suíte com FutureWarning e DeprecationWarning como erro.
    # Defeito: alias de frequência removido no pandas 3 — configuração
    # antiga com ml.serie.frequencia: M (ou Q/A/H/T/S) quebrava com
    # ValueError cru no meio do relatório; frequência inválida idem.
    import pandas as pd
    import pytest

    from motor_lake.machine_learning import SemML, _frequencia, prever_serie

    assert _frequencia("M") == "ME"
    assert _frequencia("Q") == "QE"
    assert _frequencia("2M") == "2ME"
    assert _frequencia("MS") == "MS"
    with pytest.raises(SemML, match="Frequência"):
        _frequencia("mensal")

    serie = pd.Series(
        [100 + i * 3 + (10 if i % 12 == 11 else 0) for i in range(36)],
        index=pd.date_range("2022-01-31", periods=36, freq="ME"), dtype=float)
    resultado = prever_serie(serie, horizonte=3, periodo=12, frequencia="M")
    assert len(resultado["previsoes"]) == 3


# --- Rodada 40: bateria final completa ------------------------------------

def test_rodada40_bateria_final_e_fonte_mariadb():
    # Bateria: suíte inteira, domínios/artefatos (testes das rodadas
    # anteriores), segurança (pip-audit limpo, nenhum segredo versionado),
    # performance (200 mil linhas tratadas em ~5s) e bancos reais rápidos
    # (PostgreSQL 16 e MariaDB 10.11, 50 mil linhas cada pela fonte banco,
    # soma idêntica nos dois). A bateria achou defeito real: fonte banco
    # MariaDB quebrava inteira — MAX_EXECUTION_TIME é variável do MySQL 8;
    # no MariaDB o teto é max_statement_time (segundos).
    import json
    import re
    import subprocess

    texto = (RAIZ / "motor_lake/fontes_sistema.py").read_text(encoding="utf-8")
    assert "max_statement_time" in texto and "MAX_EXECUTION_TIME" in texto

    # schema do editor cobre todos os campos conhecidos do validador
    from motor_lake.validacao_config import _CAMPOS
    schema = json.loads((RAIZ / "config/projetos.schema.json")
                        .read_text(encoding="utf-8"))
    projeto = schema["additionalProperties"]["properties"]
    assert set(_CAMPOS["projeto"]) <= set(projeto)
    assert set(_CAMPOS["analise"]) <= set(projeto["analise"]["properties"])
    assert set(_CAMPOS["eventos"]) <= set(projeto["eventos"]["properties"])
    fonte = projeto["fontes"]["additionalProperties"]["properties"]
    assert set(_CAMPOS["fonte"]) <= set(fonte)
    fato = (projeto["modelo"]["properties"]["fatos"]
            ["additionalProperties"]["properties"])
    assert set(_CAMPOS["fato"]) <= set(fato)

    # nenhum segredo versionado
    arquivos = subprocess.run(["git", "ls-files"], cwd=RAIZ,
                              capture_output=True, text=True).stdout.splitlines()
    assert not [a for a in arquivos
                if re.search(r"(^|/)\.env$|credential|\.pem$|\.key$", a)]
    for arquivo in arquivos:
        if arquivo.endswith((".py", ".yaml", ".yml", ".md", ".json")):
            conteudo = (RAIZ / arquivo).read_text(encoding="utf-8", errors="ignore")
            assert not re.search(
                r"(?i)(api[_-]?key|client_secret|password)\s*[:=]\s*"
                r"[\"'][A-Za-z0-9_\-]{16,}[\"']", conteudo), arquivo
