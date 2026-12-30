"""Caça a defeitos, rodadas 1 a 5 (regressão completa, fuzzing, segurança,
bancos reais e DAX). Cada teste aqui nasceu de um defeito reproduzido."""
import re
from pathlib import Path

import pandas as pd
import pytest

RAIZ = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ rodada 1
def test_rodada1_links_relativos_dos_docs_existem():
    quebrados = []
    for md in RAIZ.rglob("*.md"):
        if ".venv" in md.parts or "datalake" in md.parts:
            continue
        for alvo in re.findall(r"\]\(([^)\s]+)\)", md.read_text(
                encoding="utf-8", errors="replace")):
            if alvo.startswith(("http://", "https://", "#", "mailto:")):
                continue
            if not (md.parent / alvo.split("#")[0]).resolve().exists():
                quebrados.append(f"{md.relative_to(RAIZ)} -> {alvo}")
    assert quebrados == []


def test_rodada1_todos_os_modulos_importam():
    import importlib

    modulos = []
    for py in RAIZ.rglob("*.py"):
        rel = py.relative_to(RAIZ)
        if ".venv" in rel.parts or rel.parts[0] == "tests":
            continue
        nome = ".".join(rel.with_suffix("").parts)
        modulos.append(nome.removesuffix(".__init__"))
    for nome in sorted(set(modulos)):
        importlib.import_module(nome)


# ------------------------------------------------------------------ rodada 2
def test_rodada2_json_cp1252_e_erro_leigo(tmp_path):
    from ingestao.leitor import ArquivoIlegivel, ler_planilha

    arquivo = tmp_path / "clientes.json"
    arquivo.write_bytes('[{"nome": "José"}]'.encode("cp1252"))
    lida = ler_planilha(arquivo)
    assert lida.linhas[0]["dados"]["nome"] == "José"
    assert lida.metadados["codificacao"] == "cp1252"

    quebrado = tmp_path / "quebrado.json"
    quebrado.write_bytes(b"{invalido")
    with pytest.raises(ArquivoIlegivel, match="não é JSON válido"):
        ler_planilha(quebrado)

    falso = tmp_path / "falso.xlsx"
    falso.write_bytes(b"nao e um zip" * 100)
    with pytest.raises(ArquivoIlegivel) as erro:
        ler_planilha(falso)
    assert "corrompido" in str(erro.value)
    assert len(str(erro.value)) < 400  # nunca despeja detalhe gigante/binário


def test_rodada2_yaml_duplicado_profundo_e_bomba(tmp_path):
    from motor_lake.yaml_seguro import YamlInvalido, carregar_yaml

    duplicado = tmp_path / "dup.yaml"
    duplicado.write_text("proj:\n  a: 1\nproj:\n  a: 2\n", encoding="utf-8")
    with pytest.raises(YamlInvalido, match="duas vezes"):
        carregar_yaml(duplicado)

    fundo = tmp_path / "fundo.yaml"
    fundo.write_text("a:\n" + "".join(
        " " * i + f"b{i}:\n" for i in range(2, 600, 2)), encoding="utf-8")
    with pytest.raises(YamlInvalido, match="fundo demais|aninhamento"):
        carregar_yaml(fundo)

    bomba = tmp_path / "bomba.yaml"
    bomba.write_text(
        'a: &a ["x","x","x","x","x","x","x","x","x"]\n'
        "b: &b [*a,*a,*a,*a,*a,*a,*a,*a,*a]\n"
        "c: &c [*b,*b,*b,*b,*b,*b,*b,*b,*b]\n"
        "d: &d [*c,*c,*c,*c,*c,*c,*c,*c,*c]\n"
        "e: &e [*d,*d,*d,*d,*d,*d,*d,*d,*d]\n"
        "f: &f [*e,*e,*e,*e,*e,*e,*e,*e,*e]\n"
        "g: [*f,*f,*f,*f,*f,*f,*f,*f,*f]\n", encoding="utf-8")
    with pytest.raises(YamlInvalido, match="âncoras"):
        carregar_yaml(bomba)

    # merge '<<' legítimo continua funcionando, com sobrescrita
    merge = tmp_path / "merge.yaml"
    merge.write_text("base: &b {a: 1, b: 2}\nproj: {<<: *b, b: 3}\n",
                     encoding="utf-8")
    assert carregar_yaml(merge)["proj"] == {"a": 1, "b": 3}

    sintaxe = tmp_path / "sintaxe.yaml"
    sintaxe.write_text("proj:\n\ttabelas: {}\n", encoding="utf-8")
    with pytest.raises(YamlInvalido, match="YAML inválido"):
        carregar_yaml(sintaxe)


def test_rodada2_regras_nunca_quebram_com_dado_sujo():
    from motor_lake.qualidade import avaliar_regras, validar_regras

    df = pd.DataFrame({"valor": ["abc", 10.0], "qtd": [1, 2],
                       "preco": [2.0, 3.0], "txt": ["ok", "x"],
                       "data": ["2026-01-01", "2026-02-01"]})
    regras = [
        {"tipo": "formula", "tabela": "t", "coluna": "valor",
         "expressao": "qtd * preco", "tolerancia": "abc"},
        {"tipo": "formato", "tabela": "t", "coluna": "txt",
         "padrao": "[invalido"},
        {"tipo": "frescor", "tabela": "t", "coluna": "data",
         "max_dias": "abc"},
        {"tipo": "formula", "tabela": "t", "coluna": "valor",
         "expressao": "1+" * 5000 + "1"},
    ]
    violacoes = avaliar_regras({"t": df}, regras)  # sem traceback
    assert any(v["tipo_regra"] == "formula" for v in violacoes)
    # validação aponta tolerância e expressão longa antes de rodar
    problemas = validar_regras(regras)
    assert any("tolerancia" in p for p in problemas)
    assert any("longa demais" in p for p in problemas)


def test_rodada2_regex_redos_por_alternacao():
    from motor_lake.qualidade import avaliar_regras, validar_regras

    for padrao in (r"(a|aa)+$", r"(a|a)*$", r"((a+))+$"):
        problemas = validar_regras([{"tipo": "formato", "tabela": "t",
                                     "coluna": "v", "padrao": padrao}])
        assert any("complexo demais" in p for p in problemas), padrao
    for padrao in (r"(sim|nao)", r"(abc)+", r"^\d{3}\.\d{3}$"):
        assert validar_regras([{"tipo": "formato", "tabela": "t",
                                "coluna": "v", "padrao": padrao}]) == []
    # mesmo furando a validação, a avaliação não trava (ReDoS)
    df = pd.DataFrame({"v": ["a" * 40 + "!"]})
    assert avaliar_regras({"t": df}, [{"tipo": "formato", "tabela": "t",
                                       "coluna": "v",
                                       "padrao": r"(a|aa)+$"}]) == []


# ------------------------------------------------------------------ rodada 3
def test_rodada3_funcoes_sql_perigosas():
    from motor.fontes import problema_consulta

    for consulta in (
            "SELECT writefile('/tmp/x', 'pwn')",
            "SELECT readfile('/etc/passwd')",
            "SELECT pg_read_binary_file('/etc/passwd')",
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity",
            "SELECT set_config('search_path', 'x', false)",
            "SELECT GET_LOCK('a', 100)",
            "SELECT reflect('java.lang.Runtime', 'getRuntime')",
            "SELECT lo_create(0)"):
        assert problema_consulta(consulta), consulta
    assert problema_consulta("SELECT valor FROM vendas WHERE status = 'delete'") is None


def test_rodada3_segredo_em_yaml_variantes():
    from motor.fontes import validar_config_fonte
    from motor_lake.validacao_config import validar_bancos, validar_projetos

    for chave in ("api_key", "dsn", "connection_string", "senha_banco",
                  "private_key", "credencial"):
        cfg = {"tipo": "postgresql", "conexao_env": "X_URL",
               "tabelas": ["vendas"], chave: "segredo"}
        assert validar_config_fonte("f", cfg), chave
    assert validar_bancos({"b": {"url": "postgresql://u:" + "p" + "@h/db",
                                 "tabelas": ["vendas"]}})
    proj = {"p": {"fontes": {"f": {"tipo": "api",
                                   "url": "https://api.x/d?token=segredo"}},
                  "tabelas": {"t": {"fonte": "f", "colunas": {"id": {}},
                                    "chave": "id"}}}}
    assert validar_projetos(proj)
    # nome da variável no .env continua legítimo
    cfg = {"tipo": "postgresql", "conexao_env": "X_URL", "tabelas": ["vendas"]}
    assert validar_config_fonte("f", cfg) == []


def test_rodada3_traversal_windows_e_symlink(tmp_path):
    from motor_lake.motor import listar_arquivos
    from motor_lake.validacao_config import validar_projetos

    for padrao in ("..\\segredo.csv", "C:\\Windows\\x.csv", "~/.ssh/id_rsa"):
        proj = {"p": {"tabelas": {"t": {"arquivos": padrao,
                                        "colunas": {"id": {}}, "chave": "id"}}}}
        assert validar_projetos(proj), padrao
    bronze = tmp_path / "proj"
    bronze.mkdir()
    (tmp_path / "segredo.csv").write_text("id\n1\n", encoding="utf-8")
    (bronze / "ok.csv").write_text("id\n2\n", encoding="utf-8")
    (bronze / "link.csv").symlink_to(tmp_path / "segredo.csv")
    arquivos, _ = listar_arquivos(bronze, "../*.csv")
    assert arquivos == []
    arquivos, _ = listar_arquivos(bronze, "*.csv")
    assert [a.name for a in arquivos] == ["ok.csv"]


def test_rodada3_xss_templates_e_dicionario(tmp_path):
    painel = (RAIZ / "motor_lake/templates/painel.html").read_text(encoding="utf-8")
    indice = (RAIZ / "motor_lake/templates/indice.html").read_text(encoding="utf-8")
    assert "const esc =" in painel and "esc(texto)" in painel
    assert "esc(p.titulo)" in indice
    # categoria maliciosa não entra crua: toda interpolação de dado usa esc(
    assert "${texto}</td>" not in painel and "${rel.titulo}" not in painel

    from motor.dicionario_dados import _escrever_html

    cat = {"banco": "b", "gerado_em": "hoje",
           "tabelas": [{"tabela": "x' onmouseover='alert(1)", "tipo": "FATO",
                        "linhas": 1, "qtd_colunas": 1, "pk": "id",
                        "origem": "o", "regra_negocio": "r", "descricao": "d"}],
           "colunas": [{"tabela": "x' onmouseover='alert(1)", "coluna": "c",
                        "papel": "p", "tipo_dado": "int", "descricao": "d"}],
           "relacionamentos": [], "lgpd": []}
    destino = tmp_path / "dic.html"
    _escrever_html(cat, destino)
    html = destino.read_text(encoding="utf-8")
    assert "onmouseover='alert(1)" not in html
    assert "&#x27;" in html or "&quot;" in html


def test_rodada3_link_excel_com_apostrofo():
    from motor_lake.excel_saida import _link_aba

    assert _link_aba("O'Brien") == "internal:'O''Brien'!A1"


# ------------------------------------------------------------------ rodada 4
def test_rodada4_sqlite_blob_e_tabela_vazia(tmp_path):
    import sqlite3

    from motor.relatorio_fonte import gerar_relatorio_fonte

    db = tmp_path / "tipos.db"
    con = sqlite3.connect(db)
    con.executescript(
        "CREATE TABLE vendas(id INTEGER, data_venda TEXT, valor REAL, foto BLOB);"
        "CREATE TABLE vazia(id INTEGER, nome TEXT);")
    con.executemany("INSERT INTO vendas VALUES(?,?,?,?)", [
        (1, "2026-01-10", 10.0, b"\x89PNG\r\n"),
        (2, "2026-02-10", 20.0, None)])
    con.commit()
    con.close()
    cfg = {"tipo": "sqlite", "arquivo": str(db),
           "tabelas": {"vendas": {"papel": "FATO", "coluna_data": "data_venda"},
                       "vazia": {"papel": "DIM"}}}
    resultado = gerar_relatorio_fonte("tipos", cfg, tmp_path / "saida")
    assert resultado["tabelas"] == {"vendas": 2, "vazia": 0}


def test_rodada4_mongo_tipos_bson_e_aninhado(tmp_path):
    mongomock = pytest.importorskip("mongomock")
    from bson import Decimal128, ObjectId
    from openpyxl import load_workbook

    from motor.fontes import ConectorMongo
    from motor.relatorio_fonte import gerar_relatorio_fonte

    cliente = mongomock.MongoClient()
    cliente["loja"]["vendas"].insert_many([
        {"_id": ObjectId(), "data_venda": "2026-01-10",
         "valor": Decimal128("10.50"), "itens": [{"sku": "a"}],
         "cliente": {"nome": "Ana", "email": "ana@exemplo.com"}},
        {"_id": ObjectId(), "data_venda": "2026-02-10",
         "valor": Decimal128("20.00"), "itens": [],
         "cliente": {"nome": "Beto", "email": "beto@exemplo.com"}}])
    cfg = {"tipo": "mongodb", "conexao_env": "MONGO_URL", "banco": "loja",
           "tabelas": {"vendas": {"papel": "FATO", "coluna_data": "data_venda"}},
           "privacidade": {"mascarar": ["cliente"]}}
    resultado = gerar_relatorio_fonte(
        "mongo_tipos", cfg, tmp_path,
        conector=ConectorMongo(cliente, banco="loja"))
    wb = load_workbook(resultado["completo"])
    texto = " ".join(str(c.value) for ws in wb.worksheets
                     for row in ws.iter_rows() for c in row if c.value)
    assert '"Ana"' not in texto and "ana@exemplo.com" not in texto


def test_rodada4_databricks_duble_schema_e_citacao(tmp_path):
    import sqlite3

    from sqlalchemy import create_engine

    from motor.fontes import ConectorSQL

    db = tmp_path / "dbx.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE fato_vendas(id INTEGER, valor REAL)")
    con.executemany("INSERT INTO fato_vendas VALUES(?,?)", [(1, 10.0), (2, 20.0)])
    con.commit()
    con.close()
    # dublê fiel à interface: engine SQLAlchemy de verdade, dialeto
    # Databricks (citação com crase, sem transação somente-leitura)
    conector = ConectorSQL("databricks", engine=create_engine(f"sqlite:///{db}"),
                           schema=None)
    df = conector.ler("fato_vendas", {}, limite=1)
    assert len(df) == 1 and list(df.columns) == ["id", "valor"]
    assert conector._quote("fato_vendas") == "`fato_vendas`"


# ------------------------------------------------------------------ rodada 5
def _catalogo_loja(extra=None, fatos_extra=None):
    from motor_lake.dicionario_dax import montar_catalogo

    cal = pd.DataFrame({"data": pd.date_range("2025-01-01", "2026-12-31")})
    dims = {"dim_loja": pd.DataFrame({"sk_loja": [-1, 1],
                                      "loja": ["Não informado", "A"]})}
    fato = {"data": pd.to_datetime(["2026-01-01"]), "sk_loja": [1],
            "valor": [10.0], "quantidade": [2]}
    fato.update(fatos_extra or {})
    fatos = {"fato_vendas": pd.DataFrame(fato)}
    proj = {"modelo": {"fatos": {"fato_vendas": {
        "medidas": {"valor": "soma", "quantidade": "soma"},
        "grao": ["data"], "dimensoes": ["dim_loja"], "data": "data"}}}}
    proj.update(extra or {})
    modelo = {**{k: list(v.columns) for k, v in dims.items()},
              **{k: list(v.columns) for k, v in fatos.items()},
              "dim_calendario": ["data"]}
    return montar_catalogo("proj", proj, dims, fatos, cal), modelo


def test_rodada5_meta_sobre_razao_condicao_e_orfa():
    from motor_lake.dicionario_dax import validar_catalogo

    cat, modelo = _catalogo_loja({
        "analise": {
            "razoes": {"ticket": {"numerador": "Total Valor (Vendas)",
                                  "denominador": "Linhas Vendas",
                                  "rotulo": "Ticket Médio"}},
            "condicoes": {"grandes": {"fato": "fato_vendas", "coluna": "valor",
                                      "operador": ">", "valor": 5,
                                      "rotulo": "Vendas Grandes"}}},
        "metas": {"Ticket Médio": 50, "Vendas Grandes": 3,
                  "Medida Inexistente": 10}})
    nomes = {m["nome"] for m in cat["medidas"]}
    assert {"Meta Ticket Médio", "Meta Vendas Grandes"} <= nomes
    orfa = [m for m in cat["medidas"]
            if m["nome"] == "Meta Medida Inexistente (sugestão)"]
    assert orfa and orfa[0]["status"] != "oficial"
    assert validar_catalogo(cat, modelo) == []


def test_rodada5_colisao_referencia_nome_final():
    from motor_lake.dicionario_dax import validar_catalogo

    cat, modelo = _catalogo_loja(
        {"analise": {"condicoes": {"grandes": {
            "fato": "fato_vendas", "coluna": "valor", "operador": ">",
            "valor": 5, "rotulo": "Vendas Grandes"}}},
         "metas": {"Total Valor (Vendas)": 1000}},
        fatos_extra={"Meta Total Valor (Vendas)": [1], "Vendas Grandes": [1]})
    dax = {m["nome"]: m["dax"] for m in cat["medidas"]}
    assert "[Vendas Grandes (2)]" in dax["% Vendas Grandes"]
    assert "[Meta Total Valor (Vendas) (2)]" in dax[
        "Atingimento Total Valor (Vendas) %"]
    assert validar_catalogo(cat, modelo) == []


def test_rodada5_nomes_dificeis_e_literal():
    from motor_lake.dicionario_dax import montar_catalogo, validar_catalogo

    cal = pd.DataFrame({"data": pd.date_range("2026-01-01", "2026-12-31")})
    fatos = {"fato_vendas": pd.DataFrame({
        "data": pd.to_datetime(["2026-01-01"]),
        "valor=total": [10.0], "valor]total": [5.0]})}
    proj = {"modelo": {"fatos": {"fato_vendas": {
        "medidas": {"valor=total": "soma", "valor]total": "soma"},
        "data": "data"}}},
        "analise": {"condicoes": {"c": {
            "fato": "fato_vendas", "coluna": "valor=total", "operador": "=",
            "valor": "a\nb 'fato_x'[col]", "rotulo": "Cond"}}},
        "metas": {"Total Valor total (Vendas)": 1e20}}
    cat = montar_catalogo("p", proj, {}, fatos, cal)
    assert all("=" not in m["nome"] for m in cat["medidas"])
    cond = next(m for m in cat["medidas"] if m["nome"] == "Cond")
    assert "UNICHAR(10)" in cond["dax"] and "\n" not in cond["dax"]
    meta = next(m for m in cat["medidas"]
                if m["nome"].startswith("Meta Total Valor"))
    assert "e+" not in meta["dax"]
    modelo = {"fato_vendas": list(fatos["fato_vendas"].columns),
              "dim_calendario": ["data"]}
    assert validar_catalogo(cat, modelo) == []


def test_rodada5_calendario_sql_outro_nome_e_maiusculas():
    from motor_lake.dicionario_dax import montar_catalogo_sql, validar_catalogo

    # tempo oficial só com sk_tempo publicado e ligado ao calendário
    gold = {"tabelas": {
                "fato_v": {"tipo": "FATO",
                           "colunas": ["sk_tempo", "data", "VALOR_TOTAL"],
                           "coluna_data": "data"},
                "dim_tempo": {"tipo": "CALENDARIO",
                              "colunas": ["sk_tempo", "data", "ano"]}},
            "relacionamentos": [{"fato": "fato_v", "dim": "dim_tempo",
                                 "coluna_fato": "sk_tempo",
                                 "coluna_dim": "sk_tempo"}]}
    cat = montar_catalogo_sql("sql", gold)
    mtd = [m for m in cat["medidas"] if "(MTD)" in m["nome"]]
    assert mtd and all("'dim_tempo'[data]" in m["dax"] for m in mtd)
    assert any(m["nome"].startswith("Total VALOR TOTAL") for m in cat["medidas"])
    assert validar_catalogo(cat, {"fato_v": ["sk_tempo", "data", "VALOR_TOTAL"],
                                  "dim_tempo": ["sk_tempo", "data", "ano"]}) == []


def test_rodada5_validador_duro_e_render_seguro():
    from motor_lake.dicionario_dax import renderizar_dax, validar_catalogo

    modelo = {"fato_vendas": ["valor"]}
    cat = {"projeto": "p\nMedida Maliciosa = 1", "oficiais": 2, "sugestoes": 0,
           "medidas": [
               {"nome": "Boa", "familia": "Base", "status": "oficial",
                "dax": "Boa = SUM('fato_vendas'[valor])",
                "responde": "linha1\nMedida Maliciosa = 1", "formato": "Número"},
               {"nome": "Ruim", "familia": "Base", "status": "oficial",
                "dax": "Outra = SUMM('fato_vendas'[valor]) + coluna_solta",
                "responde": "x", "formato": "Número"}]}
    problemas = validar_catalogo(cat, modelo)
    assert any("difere do catálogo" in p for p in problemas)
    assert any("identificador desconhecido" in p for p in problemas)
    texto = renderizar_dax(cat)
    assert "\nMedida Maliciosa = 1" not in texto


def test_rodada4_url_crua_completa_driver(monkeypatch):
    from motor.conexao import _criar_engine

    monkeypatch.setenv("PG_CACA_TESTE", "postgresql://u:" + "p" + "@localhost:5432/db")
    engine = _criar_engine({"conexao_origem_env": "PG_CACA_TESTE"},
                           "conexao_origem_env")
    assert engine.dialect.driver == "psycopg2"
    engine.dispose()
    monkeypatch.setenv("MY_CACA_TESTE", "mysql://u:" + "p" + "@host:3306/db")
    engine = _criar_engine({"conexao_origem_env": "MY_CACA_TESTE"},
                           "conexao_origem_env")
    assert engine.dialect.driver == "pymysql"
    engine.dispose()


def test_rodada4_sem_bind_com_cast_dois_pontos():
    # ':dmin::date' quebra o bind do SQLAlchemy no PostgreSQL real
    for py in (RAIZ / "motor").glob("*.py"):
        assert not re.search(r":[a-z_]+::", py.read_text(encoding="utf-8")), py


def test_rodada4_normalizacao_de_tipos_de_banco():
    from decimal import Decimal
    from uuid import UUID

    from motor.fontes import _normalizar_tabela

    df = pd.DataFrame({
        "foto": [b"\x89PNG", None],
        "valor": [Decimal("10.50"), Decimal("2")],
        "detalhes": [{"canal": "site"}, ["a", "b"]],
        "id": [UUID(int=1), UUID(int=2)]})
    normalizado, colunas = _normalizar_tabela(df)
    assert set(colunas) == {"foto", "valor", "detalhes", "id"}
    assert normalizado["foto"].iloc[0] == "<binário: 4 bytes>"
    assert normalizado["valor"].iloc[0] == 10.5
    assert '"canal": "site"' in normalizado["detalhes"].iloc[0]
