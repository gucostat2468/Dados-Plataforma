"""Fontes públicas reais: catálogo, analisadores e prova sem rede.

As fixtures são mínimas e no formato de cada fonte (transporte falso, o
dublê da rede): provam a lógica sem chave, sem gasto e sem depender do
site estar no ar. O download real é a execução manual do módulo, que
grava relatório/manifesto fora do repositório.
"""
import io
import json
import zipfile

from motor_lake.entregas import criar_estrutura_entrega
from motor_lake.fontes_publicas_reais import (
    CATALOGO_FONTES_PUBLICAS,
    analisar_banco_mundial,
    analisar_bcb_ipca,
    analisar_ibge_estados,
    analisar_sec_apple,
    analisar_uci_vinho,
    catalogo_fontes_publicas,
    executar_prova_fontes_publicas,
)


def test_catalogo_mais_de_5_frentes_com_licenca_e_atribuicao():
    catalogo = catalogo_fontes_publicas()
    assert len(catalogo) > 5
    assert len({f["dominio"] for f in catalogo}) == len(catalogo)
    for fonte in catalogo:
        assert fonte["url"].startswith("https://")
        assert fonte["licenca"] and fonte["atribuicao"]
        assert fonte["pergunta"] and fonte["limite"] and fonte["onde_buscar_nova"]


def test_bcb_ipca_acumula_12_meses_e_backtest():
    dados = json.dumps(
        [{"data": f"01/{mes:02d}/2025", "valor": "1.00"} for mes in range(1, 13)]
        + [{"data": f"01/{mes:02d}/2026", "valor": "0.50"} for mes in range(1, 9)]
    ).encode()
    resultado = analisar_bcb_ipca(dados)
    assert resultado["acumulado_12_meses_pct"] == round((1.005 ** 8 * 1.01 ** 4 - 1) * 100, 2)
    assert resultado["janelas_backtest"] > 0
    assert "erro médio" in resultado["leitura_leiga"]


def test_banco_mundial_ultimo_valor_e_variacao():
    linhas = [{"date": str(ano), "value": 1000.0 * (ano - 2000)}
              for ano in range(2015, 2025)]
    dados = json.dumps([{"page": 1}, linhas]).encode()
    resultado = analisar_banco_mundial(dados)
    assert resultado["ultimo_ano"] == 2024
    assert resultado["pib_per_capita_usd"] == 24000.0


def test_ibge_conta_estados_por_regiao():
    dados = json.dumps([
        {"id": 35, "sigla": "SP", "nome": "São Paulo",
         "regiao": {"id": 3, "sigla": "SE", "nome": "Sudeste"}},
        {"id": 33, "sigla": "RJ", "nome": "Rio de Janeiro",
         "regiao": {"id": 3, "sigla": "SE", "nome": "Sudeste"}},
        {"id": 29, "sigla": "BA", "nome": "Bahia",
         "regiao": {"id": 2, "sigla": "NE", "nome": "Nordeste"}},
    ]).encode()
    resultado = analisar_ibge_estados(dados)
    assert resultado["estados_por_regiao"] == {"Nordeste": 1, "Sudeste": 2}


def test_sec_apple_receita_anual_sem_duplicar():
    bruto = {"entityName": "Apple Inc.", "units": {"USD": [
        {"end": "2024-09-28", "val": 391035000000, "form": "10-K", "fp": "FY",
         "frame": "CY2024"},
        {"end": "2025-09-27", "val": 416161000000, "form": "10-K", "fp": "FY",
         "frame": "CY2025"},
        {"end": "2025-09-27", "val": 416161000000, "form": "10-K", "fp": "FY",
         "frame": "CY2025"},
        {"end": "2025-06-28", "val": 94036000000, "form": "10-Q", "fp": "Q3"},
    ]}}
    resultado = analisar_sec_apple(json.dumps(bruto).encode())
    assert resultado["registros_anuais"] == 2
    assert resultado["crescimento_pct"] == 6.4


def _zip_vinho_fixture() -> bytes:
    cabecalho = ('"fixed acidity";"volatile acidity";"citric acid";"residual sugar";'
                 '"chlorides";"free sulfur dioxide";"total sulfur dioxide";'
                 '"density";"pH";"sulphates";"alcohol";"quality"')
    linhas = [cabecalho]
    for i in range(240):
        qualidade = 8 if i % 3 == 0 else 5
        alcool = 12.5 if qualidade == 8 else 9.5
        linhas.append(f"7.0;0.5;0.3;2.0;0.08;15;40;0.996;3.3;0.6;{alcool};{qualidade}")
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w") as pacote:
        pacote.writestr("winequality-red.csv", "\n".join(linhas))
    return memoria.getvalue()


def test_uci_vinho_baseline_e_modelo_quando_disponivel():
    resultado = analisar_uci_vinho(_zip_vinho_fixture())
    assert resultado["registros"] == 240
    assert resultado["baseline_acuracia_pct"] >= 50
    if "modelo_acuracia_pct" in resultado:
        assert resultado["modelo_acuracia_pct"] >= resultado["baseline_acuracia_pct"]


def test_prova_completa_com_transporte_falso_grava_fora_do_repo(tmp_path):
    fixtures = {
        "bcb_ipca": json.dumps(
            [{"data": f"01/{(i % 12) + 1:02d}/2025", "valor": "0.40"}
             for i in range(20)]).encode(),
        "banco_mundial_pib_per_capita": json.dumps(
            [{"page": 1},
             [{"date": str(ano), "value": 8000.0 + ano} for ano in range(2015, 2025)]]).encode(),
        "ibge_estados": json.dumps([
            {"id": 35, "sigla": "SP", "nome": "São Paulo",
             "regiao": {"id": 3, "sigla": "SE", "nome": "Sudeste"}}]).encode(),
        "sec_apple_receita": json.dumps({"entityName": "Apple Inc.", "units": {"USD": [
            {"end": "2024-09-28", "val": 100, "form": "10-K", "fp": "FY", "frame": "CY2024"},
            {"end": "2025-09-27", "val": 110, "form": "10-K", "fp": "FY", "frame": "CY2025"},
        ]}}).encode(),
        "uci_vinho_qualidade": _zip_vinho_fixture(),
        "nyc_311_reclamacoes": json.dumps([
            {"complaint_type": "Illegal Parking", "n": "100"},
            {"complaint_type": "Noise", "n": "50"}]).encode(),
        "chicago_alvaras": json.dumps([
            {"permit_type": "PERMIT - RENOVATION", "n": "80"},
            {"permit_type": "PERMIT - NEW", "n": "20"}]).encode(),
    }
    por_url = {fonte.url: fixtures[fonte.chave] for fonte in CATALOGO_FONTES_PUBLICAS}
    entrega = criar_estrutura_entrega(
        "fontes-publicas-reais", "v1-teste", data="2027-01-02",
        ambiente={"ENTREGAS_DIR": str(tmp_path / "entregas")},
        repo_dir=tmp_path / "repo")
    prova = executar_prova_fontes_publicas(
        entrega, transporte=lambda url: por_url[url],
        acessado_em="2027-01-02T00:00:00+00:00")
    assert prova["fontes_ok"] == len(CATALOGO_FONTES_PUBLICAS) > 5
    assert prova["completa_mais_de_5"] is True
    assert (entrega.subpastas["evidencias"] / "resultados_fontes_publicas.json").exists()
    assert (entrega.subpastas["relatorio"] / "fontes_publicas_reais.md").exists()
    manifesto = json.loads((entrega.caminho / "manifesto.json").read_text(encoding="utf-8"))
    assert manifesto["detalhes"]["fontes_ok"] == prova["fontes_ok"]
    assert all(r["sha256_download"] for r in prova["resultados"])


def test_fonte_que_falha_fica_declarada_sem_derrubar_as_outras(tmp_path):
    entrega = criar_estrutura_entrega(
        "fontes-publicas-reais", "v1-falha", data="2027-01-02",
        ambiente={"ENTREGAS_DIR": str(tmp_path / "entregas")},
        repo_dir=tmp_path / "repo")

    def transporte(url):
        raise OSError("site fora do ar (fixture)")

    prova = executar_prova_fontes_publicas(entrega, transporte=transporte)
    assert prova["fontes_ok"] == 0
    assert prova["completa_mais_de_5"] is False
    assert all("erro" in r for r in prova["resultados"])
