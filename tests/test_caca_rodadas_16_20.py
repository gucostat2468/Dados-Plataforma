"""Caça a defeitos, rodadas 16-20: regressões de cada frente."""
import hashlib
import random
import zipfile

import pandas as pd
import pytest
import yaml


def _projeto_loja():
    return {"loja": {
        "nome_exibicao": "Loja Invariante", "limite_quarentena_pct": 60,
        "privacidade": {"mascarar": ["cliente"], "mascarar_automatico": True},
        "tabelas": {"vendas": {"arquivos": "vendas*.csv", "chave": ["id"],
                               "colunas": {
                                   "id": {"tipo": "inteiro"},
                                   "cliente": {"tipo": "texto"},
                                   "data": {"tipo": "data", "obrigatoria": True},
                                   "canal": {"tipo": "texto",
                                             "valores": ["Loja", "Site", "App"]},
                                   "valor": {"tipo": "numero", "minimo": 0}}}},
        "modelo": {"dimensoes": {"dim_canal": {"tabela": "vendas",
                                               "chave": "canal"}},
                   "fatos": {"fato_vendas": {
                       "tabela": "vendas", "grao": ["id"], "data": "data",
                       "dimensoes": ["dim_canal"], "medidas": ["valor"],
                       "degeneradas": ["canal"]}}},
        "analise": {"destaques": ["canal"]},
        "relatorios": {
            "resumo": {"fato": "fato_vendas", "medidas": {
                "total": {"soma": "valor", "formato": "moeda"}}},
            "por_canal": {"fato": "fato_vendas",
                          "agrupar_por": ["dim_canal.canal"], "medidas": {
                              "total": {"soma": "valor", "formato": "moeda"}}}}}}


def _linhas_loja(n=240, seed=7):
    rng = random.Random(seed)
    return [[i, f"Cliente Secreto {rng.randint(1, 40)}",
             f"{rng.choice((2024, 2025))}-{rng.randint(1, 12):02d}-"
             f"{rng.randint(1, 28):02d}",
             rng.choice(["Loja", "Site", "App"]),
             f"{rng.randint(1, 999)},{rng.randint(0, 99):02d}"]
            for i in range(1, n + 1)]


def _rodar_loja(pasta, linhas):
    from motor_lake.motor import processar
    bronze = pasta / "lake" / "1_bronze" / "loja"
    bronze.mkdir(parents=True, exist_ok=True)
    (bronze / "vendas.csv").write_text(
        "id;cliente;data;canal;valor\n"
        + "\n".join(";".join(map(str, r)) for r in linhas) + "\n",
        encoding="utf-8")
    arquivo = pasta / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump(_projeto_loja(), allow_unicode=True),
                       encoding="utf-8")
    resultado = processar("loja", raiz_lake=str(pasta / "lake"),
                          arquivo_config=str(arquivo), raiz_projeto=pasta)
    assert resultado["publicado"], resultado.get("validacoes")
    return arquivo


def _fato_loja(pasta):
    return pd.read_parquet(pasta / "lake" / "3_gold" / "loja" / "modelo"
                           / "fato_vendas.parquet")


# --- Rodada 16: invariantes/propriedades ---

def test_rodada16_reprocesso_e_ordem_nao_mudam_o_gold(tmp_path):
    from motor_lake.motor import processar
    linhas = _linhas_loja()
    esperado = sum(float(r[4].replace(",", ".")) for r in linhas)
    pasta_a = tmp_path / "a"
    arquivo = _rodar_loja(pasta_a, linhas)

    def hashes(pasta):
        gold = pasta / "lake" / "3_gold" / "loja"
        return {str(f.relative_to(gold)): hashlib.sha256(f.read_bytes()).hexdigest()
                for f in sorted(gold.rglob("*"))
                if f.is_file() and f.suffix in (".parquet", ".md", ".dax",
                                                ".html", ".json")}
    antes = hashes(pasta_a)
    processar("loja", raiz_lake=str(pasta_a / "lake"),
              arquivo_config=str(arquivo), raiz_projeto=pasta_a)
    assert hashes(pasta_a) == antes  # idempotência: mesmo Gold byte a byte
    fato_a = _fato_loja(pasta_a)
    assert fato_a["valor"].sum() == pytest.approx(esperado)
    grupos = fato_a.groupby("canal")["valor"].sum()
    assert grupos.sum() == pytest.approx(fato_a["valor"].sum())  # partes = total

    embaralhadas = linhas[:]
    random.Random(99).shuffle(embaralhadas)
    pasta_b = tmp_path / "b"
    _rodar_loja(pasta_b, embaralhadas)
    fato_b = _fato_loja(pasta_b)
    assert fato_b["valor"].sum() == pytest.approx(esperado)
    assert fato_b.groupby("canal")["valor"].sum().sort_index().equals(
        grupos.sort_index())  # ordem de entrada não muda grupo nenhum

    # Mascaramento nunca vaza fora do Bronze (inclusive dentro do .xlsx).
    for f in (pasta_a / "lake").rglob("*"):
        if not f.is_file() or "1_bronze" in str(f):
            continue
        dados = f.read_bytes()
        if f.suffix == ".xlsx":
            with zipfile.ZipFile(f) as z:
                dados = b"".join(z.read(n) for n in z.namelist())
        assert b"Cliente Secreto" not in dados, f


def test_rodada16_concentracao_com_poucas_categorias_nao_e_descoberta():
    # Com 3 categorias, "os 3 primeiros somam 100%" é verdade por
    # definição: não pode virar decisão de dependência nem "desenvolver
    # o 4º-6º" que não existem; e a premissa da estimativa tem que
    # bater com a fórmula (valor dos 3 primeiros constante).
    from motor_lake.analise_descritiva import descobertas
    from motor_lake.narrativa_decisao import _decisoes

    def ranking(categorias):
        total = sum(v for _, v in categorias)
        tabela = pd.DataFrame({
            "canal": [c for c, _ in categorias],
            "total": [v for _, v in categorias],
            "Participação": [v / total for _, v in categorias]})
        return {"relatorio": "por_canal", "titulo": "Por canal",
                "dimensao": "canal", "medida": "total", "formato": "moeda",
                "tabela": tabela, "total": float(total), "destaque": True,
                "top3_share": float(tabela.head(3)["total"].sum() / total),
                "oportunidade": None}

    score = {"nota": 100.0, "limiar_verde": 90.0, "limiar_ambar": 70.0,
             "quarentena": 0, "chegaram": 100, "cobertura": 1.0}
    tres = ranking([("Loja", 500.0), ("Site", 300.0), ("App", 200.0)])
    analise = {"score": score, "rankings": [tres], "tendencias": [],
               "fluxo": None}
    decisoes = _decisoes({}, analise, 30)
    assert not any("dependência" in d["titulo"] for d in decisoes)
    achados = descobertas({}, [tres], [], [], None, score)
    texto = " ".join(a["fato"] + a["recomendacao"] for a in achados)
    assert "3 primeiros somam" not in texto

    muitas = ranking([(f"C{i}", v) for i, v in enumerate(
        [500.0, 300.0, 200.0, 10.0, 10.0, 10.0, 10.0])])
    analise["rankings"] = [muitas]
    decisoes = _decisoes({}, analise, 30)
    dependencia = [d for d in decisoes if "dependência" in d["titulo"]]
    assert dependencia  # concentração de verdade continua sendo decisão
    impactos = " ".join(o["impacto_texto"] for o in dependencia[0]["opcoes"])
    assert "premissa: valor dos 3 primeiros constante" in impactos
    assert "total constante" not in impactos


# --- Rodada 17: dependências e upgrade ---

def test_rodada17_requirements_cobrem_imports_e_pisos_instalaveis():
    # Todo import de terceiro do código está declarado, o dev declara o
    # dublê do Mongo (senão o teste pula em silêncio na instalação nova)
    # e os pisos são instaláveis no Python 3.12 (pyyaml 6.0 e
    # psycopg2-binary < 2.9.9 não têm wheel e o build quebra).
    import ast
    import re
    import sys
    from pathlib import Path

    raiz = Path(__file__).resolve().parent.parent

    def declarados(nome):
        texto = (raiz / nome).read_text(encoding="utf-8")
        return {m.group(1).lower(): m.group(2) for m in re.finditer(
            r"^([A-Za-z0-9_.-]+)>=([0-9][0-9A-Za-z.]*)", texto, re.M)}

    principal = declarados("requirements.txt")
    dev = declarados("requirements-dev.txt")
    # Drivers de fonte são opcionais e preguiçosos: valem se declarados
    # no requirements-fontes.txt.
    todos = {**declarados("requirements-fontes.txt"), **principal}
    assert "mongomock" in dev and "pymongo" in dev
    assert tuple(map(int, principal["pyyaml"].split("."))) >= (6, 0, 1)
    assert tuple(map(int, principal["psycopg2-binary"].split("."))) >= (2, 9, 9)

    pacotes = {"yaml": "pyyaml", "dotenv": "python-dotenv",
               "sklearn": "scikit-learn", "azure": "azure-storage-blob"}
    internos = {"motor", "motor_lake", "ingestao", "transformacao",
                "descoberta", "gerador_sintetico"}
    for arquivo in raiz.rglob("*.py"):
        if any(p in arquivo.parts for p in (".venv", "tests", "datalake")):
            continue
        arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
        for no in ast.walk(arvore):
            if isinstance(no, ast.Import):
                modulos = [a.name.split(".")[0] for a in no.names]
            elif isinstance(no, ast.ImportFrom) and no.level == 0 and no.module:
                modulos = [no.module.split(".")[0]]
            else:
                continue
            for modulo in modulos:
                if modulo in sys.stdlib_module_names or modulo in internos:
                    continue
                assert pacotes.get(modulo, modulo) in todos, (
                    arquivo, modulo)


# --- Rodada 18: documentação com exemplos executáveis ---

def test_rodada18_exemplos_dos_docs_parseiam_e_comandos_existem():
    import re
    from pathlib import Path

    raiz = Path(__file__).resolve().parent.parent
    docs = [raiz / "README.md"] + sorted((raiz / "docs").glob("*.md"))
    comandos = []
    for doc in docs:
        texto = doc.read_text(encoding="utf-8")
        for lang, corpo in re.findall(r"```(\w*)\n(.*?)```", texto, re.S):
            if lang == "yaml":
                yaml.safe_load(corpo)  # exemplo YAML dos docs tem que parsear
        comandos += re.findall(r"python ([\w./]+\.py)", texto)
        comandos += re.findall(r"python -m ([\w.]+)", texto)
    for comando in set(comandos):
        if comando.endswith(".py"):
            assert (raiz / comando).exists(), comando
        elif comando not in ("pytest", "venv"):  # módulos da stdlib
            assert (raiz / (comando.replace(".", "/") + ".py")).exists(), comando
    # O README descreve o relatório completo com o número real de abas.
    from motor_lake.relatorio_completo import ABAS
    readme = (raiz / "README.md").read_text(encoding="utf-8")
    assert f"em {len(ABAS)} abas" in readme or "em doze abas" in readme
    assert "seis abas" not in readme


def test_rodada18_cli_sem_traceback_cru_em_erro_de_uso(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    raiz = Path(__file__).resolve().parent.parent
    ambiente = {k: v for k, v in os.environ.items()
                if not k.startswith(("PG_", "MYSQL_", "DATABRICKS_"))}
    casos = [
        [sys.executable, str(raiz / "rodar_sql.py"), "--banco", "treino_erp",
         "--listar"],
        [sys.executable, str(raiz / "criar_banco_treino.py")],
        [sys.executable, str(raiz / "lake.py"), "painel", "nao_existe"],
        [sys.executable, str(raiz / "lake.py"), "rodar", "nao_existe"],
        [sys.executable, str(raiz / "gerador_sintetico.py"), "varejo",
         "--linhas", "-5"],
    ]
    for comando in casos:
        resultado = subprocess.run(comando, cwd=raiz, env=ambiente,
                                   capture_output=True, text=True, timeout=120)
        saida = resultado.stdout + resultado.stderr
        assert resultado.returncode != 0, (comando, saida)
        assert "Traceback" not in saida, (comando, saida)


# --- Rodada 19: simulação de usuário leigo ponta a ponta ---

def test_rodada19_exemplo_completo_do_doc_valida_e_schema_existe():
    # O leigo copia o exemplo mínimo completo de negocio_novo.md: ele tem
    # que passar na validação de verdade, e o schema que o projetos.yaml
    # referencia para o editor tem que existir e cobrir os campos reais.
    import json
    import re
    from pathlib import Path

    from motor_lake.validacao_config import _CAMPOS, validar_projetos

    raiz = Path(__file__).resolve().parent.parent
    texto = (raiz / "docs" / "negocio_novo.md").read_text(encoding="utf-8")
    completos = [yaml.safe_load(c) for lang, c in
                 re.findall(r"```(\w*)\n(.*?)```", texto, re.S)
                 if lang == "yaml" and "tabelas:" in c]
    assert completos, "doc sem exemplo completo copiável"
    for exemplo in completos:
        assert validar_projetos(exemplo) == []

    schema = json.loads((raiz / "config" / "projetos.schema.json")
                        .read_text(encoding="utf-8"))
    projeto = schema["additionalProperties"]["properties"]
    assert set(_CAMPOS["projeto"]) <= set(projeto)
    tabela = projeto["tabelas"]["additionalProperties"]["properties"]
    assert set(_CAMPOS["tabela"]) <= set(tabela)
    coluna = tabela["colunas"]["additionalProperties"]["properties"]
    assert set(_CAMPOS["coluna"]) <= set(coluna)


# --- Rodada 20: bateria final (artefatos completos de um projeto) ---

def test_rodada20_todos_os_artefatos_saem_e_abrem(tmp_path):
    from openpyxl import load_workbook

    from motor_lake.relatorio_completo import ABAS
    _rodar_loja(tmp_path, _linhas_loja())
    gold = tmp_path / "lake" / "3_gold" / "loja"
    esperados = ["loja_relatorio_completo.xlsx", "loja_relatorios.xlsx",
                 "loja_relatorio_erros.xlsx", "loja_devolucao_erros.xlsx",
                 "loja_governanca_rastreabilidade.xlsx", "loja_modelo.xlsx",
                 "loja_dicionario_dax.md", "loja_medidas.dax",
                 "loja_guia_power_bi.md", "loja_star_schema.html",
                 "loja_regras_sugeridas.yaml", "loja_auditoria.jsonl"]
    for nome in esperados:
        arquivo = gold / nome
        assert arquivo.exists() and arquivo.stat().st_size > 0, nome
    for xlsx in gold.glob("*.xlsx"):
        wb = load_workbook(xlsx, read_only=True)
        assert wb.sheetnames, xlsx
        wb.close()
    completo = load_workbook(gold / "loja_relatorio_completo.xlsx",
                             read_only=True)
    assert completo.sheetnames == ABAS
    completo.close()
    for parquet in (gold / "modelo").glob("*.parquet"):
        assert len(pd.read_parquet(parquet)) > 0, parquet
