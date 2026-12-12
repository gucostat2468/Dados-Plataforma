"""Rodada 4 de caça: acessibilidade (contraste WCAG AA) e impressão.

Defeitos achados: o âmbar do semáforo (#BF8F00) tinha contraste de 2,63:1
sobre o fundo claro e 2,94:1 com texto branco — ilegível para quem tem
baixa visão; faixas de família composição/dispersão/qualidade também
ficavam abaixo de 4,5:1 com texto branco. E o Excel do dicionário de
dados da esteira SQL era o único sem configuração de impressão.
"""
from pathlib import Path

from motor_lake.dashboards import FAMILIAS
from motor_lake.design import AMBAR, BRANCO, NAVY, VERDE, semaforo


def _luminancia(hexa: str) -> float:
    hexa = hexa.lstrip("#")
    canais = [int(hexa[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    canais = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
              for c in canais]
    return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]


def _contraste(a: str, b: str) -> float:
    la, lb = _luminancia(a), _luminancia(b)
    maior, menor = max(la, lb), min(la, lb)
    return (maior + 0.05) / (menor + 0.05)


def test_semaforo_contraste_aa_nos_tres_estados():
    for nota in (95, 80, 50):  # verde, âmbar, vermelho
        _icone, _texto, cor, fundo = semaforo(nota)
        assert _contraste(cor, fundo) >= 4.5, (nota, cor, fundo)
        # banner usa texto branco sobre a cor do estado
        assert _contraste(BRANCO, cor) >= 4.5, (nota, cor)


def test_faixas_de_familia_contraste_aa_com_texto_branco():
    for familia, (cor, _fundo) in FAMILIAS.items():
        assert _contraste(BRANCO, cor) >= 4.5, (familia, cor)


def test_cores_de_estado_contrastam_com_fundos_claros():
    assert _contraste(VERDE, "#E2EFDA") >= 4.5
    assert _contraste(AMBAR, "#FFF2CC") >= 4.5
    assert _contraste(NAVY, "#FFF2CC") >= 4.5


def test_dicionario_dados_excel_com_impressao_configurada(tmp_path: Path):
    from openpyxl import load_workbook

    from motor.dicionario_dados import _escrever_excel

    cat = {
        "banco": "treino", "gerado_em": "2026-12-11",
        "tabelas": [{"tabela": "fato_vendas", "tipo": "FATO", "linhas": 10,
                     "qtd_colunas": 3, "pk": "sk_id", "origem": "vendas",
                     "regra_negocio": "", "descricao": "Vendas"}],
        "colunas": [{"tabela": "fato_vendas", "tipo_tabela": "FATO", "coluna": "valor",
                     "papel": "Métrica", "tipo_dado": "numeric", "descricao": "Valor"}],
        "relacionamentos": [],
    }
    destino = _escrever_excel(cat, tmp_path / "dicionario_dados.xlsx")
    assert destino is not None and destino.exists()
    wb = load_workbook(destino)
    assert len(wb.sheetnames) == 3
    for nome in wb.sheetnames:
        ws = wb[nome]
        assert ws.page_setup.orientation == "landscape", nome
        assert str(ws.page_setup.paperSize) == str(ws.PAPERSIZE_A4), nome
        assert ws.sheet_properties.pageSetUpPr.fitToPage, nome
        # fitToWidth=1 é o padrão do formato e o xlsxwriter o omite
        assert ws.page_setup.fitToWidth in (None, 1), nome
        assert ws.page_setup.fitToHeight in (None, 0), nome
        assert ws.oddFooter.right.text and "&P" in ws.oddFooter.right.text, nome
