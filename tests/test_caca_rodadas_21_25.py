"""Caça a defeitos, rodadas 21-25: regressões de cada frente."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]


def _contraste(cor, fundo="#FFFFFF"):
    def lum(hex_cor):
        canais = [int(hex_cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        canais = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                  for c in canais]
        return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]
    la, lb = lum(cor), lum(fundo)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


# --- Rodada 21: acessibilidade profunda e leitura leiga ---

def test_rodada21_nenhuma_cor_fraca_de_texto_nos_artefatos():
    # A rodada 14 corrigiu a paleta de séries, mas cores fracas seguiam
    # em texto de verdade: componente do painel de qualidade (âmbar
    # 2,79:1), "não informado" (3,07:1), status ⚠ (3,25:1), paleta e
    # fluxo do painel HTML. Nenhuma pode voltar.
    fracas = {"#E07B39", "#BF8F00", "#B8860B", "#8A94A3", "#B7950B",
              "#16A085", "#A3ACB9"}
    for arquivo in list((RAIZ / "motor_lake").rglob("*.py")) + \
            list((RAIZ / "motor_lake").rglob("*.html")):
        texto = arquivo.read_text(encoding="utf-8").upper()
        achadas = fracas & set(re.findall(r"#[0-9A-F]{6}", texto))
        assert not achadas, (arquivo, achadas)
    # Paleta do painel HTML: toda cor com contraste AA sobre branco.
    painel = (RAIZ / "motor_lake/templates/painel.html").read_text(
        encoding="utf-8")
    paleta = re.search(r"const PALETA = \[([^\]]+)\]", painel).group(1)
    for cor in re.findall(r"#[0-9A-Fa-f]{6}", paleta):
        assert _contraste(cor) >= 4.5, cor
    # Selo de zona: texto branco só sobre fundo escuro o bastante —
    # zona clara configurada não pode apagar o rótulo.
    assert "corTextoSobre(z.cor)" in painel
    # Jargão sempre traduzido na primeira leitura.
    dax = (RAIZ / "motor_lake/dicionario_dax.py").read_text(encoding="utf-8")
    assert "teste com o passado (backtest)" in dax
    assert "aprovado no backtest" not in dax


# --- Rodada 22: compatibilidade (Excel/LibreOffice/Sheets, HTML, Parquet) ---

def test_rodada22_excel_acima_do_limite_de_linhas_nao_quebra(tmp_path):
    # 1.050.000 linhas estourava o limite físico da aba (1.048.576) com
    # ValueError cru do pandas — quarentena gigante derrubava a rodada.
    # Agora continua em aba seguinte, sem perder linha.
    import openpyxl
    import pandas as pd

    from motor_lake.motor import abas_que_cabem, escrever_excel
    caminho = tmp_path / "grande.xlsx"
    escrever_excel({"dados": pd.DataFrame({"id": range(1_050_000)})}, caminho)
    wb = openpyxl.load_workbook(caminho, read_only=True)
    assert wb.sheetnames == ["dados", "dados (2)"]
    total = sum(wb[n].max_row - 1 for n in wb.sheetnames)
    assert total == 1_050_000
    # Tabela que fica só no Parquet avisa na aba leia_me (não some calada)
    # e o arquivo nunca sai sem aba nenhuma.
    abas = abas_que_cabem({"enorme": pd.DataFrame({"id": range(1_000_001)})})
    assert list(abas) == ["leia_me"]
    assert "enorme" in abas["leia_me"]["aviso"][0]
    # Painel offline: botão sem função é desativado com rótulo honesto.
    painel = (RAIZ / "motor_lake/templates/painel.html").read_text(
        encoding="utf-8")
    assert "Tabela aberta (biblioteca não carregou)" in painel


# --- Rodada 23: ataque adversarial combinado ---

def test_rodada23_nome_malicioso_nao_sai_do_lake(tmp_path):
    # Projeto/tabela já tinham trava de segmento, mas dimensão, fato,
    # relatório, fonte e coluna não: "../../fora" virava Parquet fora da
    # pasta do modelo e quebrava o Excel com erro cru.
    import copy

    import pandas as pd

    from motor_lake.excel_saida import escrever_livro_modelo
    from motor_lake.motor import gravar_parquet
    from motor_lake.validacao_config import validar_projetos
    projeto = {"tabelas": {"vendas": {"arquivos": "v.csv", "chave": ["id"],
                                      "colunas": {"id": {"tipo": "inteiro"},
                                                  "canal": {"tipo": "texto"},
                                                  "valor": {"tipo": "numero"}}}},
               "modelo": {"dimensoes": {"dim_canal": {"tabela": "vendas",
                                                      "chave": "canal"}},
                          "fatos": {"fato_vendas": {"tabela": "vendas",
                                                    "grao": ["id"],
                                                    "dimensoes": ["dim_canal"],
                                                    "medidas": ["valor"]}}},
               "relatorios": {"resumo": {"fato": "fato_vendas", "medidas": {
                   "total": {"soma": "valor"}}}}}
    assert validar_projetos({"loja": projeto}) == []
    for mutacao in (
            lambda p: p["modelo"]["dimensoes"].update(
                {"../../fora": p["modelo"]["dimensoes"].pop("dim_canal")}),
            lambda p: p["modelo"]["fatos"].update(
                {"../../fora": p["modelo"]["fatos"].pop("fato_vendas")}),
            lambda p: p.update(relatorios={"../../fora": p["relatorios"]["resumo"]}),
            lambda p: p.update(fontes={"../../fora": {"tipo": "api",
                                                      "url": "https://x.com"}}),
            lambda p: p["tabelas"]["vendas"]["colunas"].update(
                {"../../fora": {"tipo": "texto"}})):
        atacado = copy.deepcopy(projeto)
        mutacao(atacado)
        assert any("inválido" in problema
                   for problema in validar_projetos({"loja": atacado}))
    # Defesa em profundidade no gravador e aba longa sem quebrar o livro.
    try:
        gravar_parquet(pd.DataFrame({"a": [1]}), tmp_path, "../../fora")
        raise AssertionError("gravou fora")
    except ValueError:
        pass
    assert not (tmp_path.parent / "fora.parquet").exists()
    dims = {"dim_" + "x" * 40: pd.DataFrame({"sk_x": [1], "canal": ["Loja"]})}
    escrever_livro_modelo(dims, {}, pd.DataFrame(), {"modelo": {}}, tmp_path / "m.xlsx")
    import openpyxl
    assert all(len(aba) <= 31
               for aba in openpyxl.load_workbook(tmp_path / "m.xlsx").sheetnames)


# --- Rodada 24: escala combinada ---

def test_rodada24_um_projeto_quebrado_nao_para_os_demais(tmp_path, monkeypatch):
    # "rodar todos" com muitos projetos: exceção num projeto (ou no
    # painel dele) parava todos os seguintes e o índice nunca saía.
    import json

    import lake
    from motor_lake.painel import gerar_indice_paineis
    projetos = {f"proj{i}": {} for i in range(5)}
    monkeypatch.setattr(lake, "raiz_do_lake", lambda: tmp_path)
    monkeypatch.setattr(lake.cfg, "carregar", lambda: projetos)
    monkeypatch.setattr(lake, "_validar_descoberta",
                        lambda raiz, p, alvo=None: (True, {"arquivos": 0, "relatorios": [],
                                                "relatorio_excel": None}, ""))
    rodados = []

    def processar_falso(nome, raiz_lake):
        rodados.append(nome)
        if nome == "proj2":
            raise RuntimeError("fonte fora do ar")
        return {"publicado": True, "segundos": 0.1}
    monkeypatch.setattr(lake, "processar", processar_falso)
    monkeypatch.setattr(lake, "gerar_painel",
                        lambda nome, p, raiz: (_ for _ in ()).throw(
                            RuntimeError("painel quebrou")) if nome == "proj3"
                        else None)
    indice = []
    monkeypatch.setattr(lake, "gerar_indice_paineis",
                        lambda raiz, *a: indice.append(raiz))
    try:
        lake.cmd_rodar("todos")
        raise AssertionError("saída devia ser ≠ 0 com projeto quebrado")
    except SystemExit as saida:
        assert saida.code == 1
    assert rodados == list(projetos)  # todos tentados, apesar das falhas
    assert indice  # e o índice foi gerado no fim
    # Manifesto ilegível de um painel não derruba o índice dos demais.
    for nome, manifesto in (("bom", {"projeto": "bom", "titulo": "Bom",
                                     "descricao": "", "gerado_em": "2026-01-01"}),
                            ("ruim", None)):
        pasta = tmp_path / "4_painel" / nome
        pasta.mkdir(parents=True)
        (pasta / "manifesto.json").write_text(
            json.dumps(manifesto) if manifesto else "{quebrado", encoding="utf-8")
    gerar_indice_paineis(tmp_path)
    lista = json.loads((tmp_path / "4_painel/paineis.json").read_text(
        encoding="utf-8"))
    assert [item["projeto"] for item in lista] == ["bom", "ruim"]
    assert "ilegível" in lista[1]["descricao"]


# --- Rodada 25: bateria de confirmação (2, 3, 13 e 16 inteiras) ---

def test_rodada25_erro_de_uso_continua_saindo_diferente_de_zero(tmp_path,
                                                                monkeypatch):
    # A bateria repetida pegou regressão da rodada 24: o isolamento por
    # projeto engolia "projeto não existe" e a CLI saía com código 0.
    import lake
    monkeypatch.setattr(lake, "raiz_do_lake", lambda: tmp_path)
    monkeypatch.setattr(lake.cfg, "carregar", lambda: {"loja": {}})
    try:
        lake.cmd_rodar("nao_existe")
        raise AssertionError("devia recusar")
    except SystemExit as saida:
        assert "não existe" in str(saida.code)
