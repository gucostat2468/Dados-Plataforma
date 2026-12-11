"""Fase 5: ingestão flexível (CSV/Excel/JSON) e registro de linhagem."""
import json

import pandas as pd

from ingestao.leitor import ler_planilha
from ingestao.linhagem import gravar_linhagem, ler_linhagem, registro_de_leitura


def test_csv_pipe_e_latin1(tmp_path):
    arquivo = tmp_path / "clientes.csv"
    arquivo.write_bytes("nome|cidade\nJosé|São Paulo\nAna|Belém\n".encode("latin-1"))
    lida = ler_planilha(arquivo)
    assert lida.colunas == ["nome", "cidade"]
    assert lida.linhas[0]["dados"] == {"nome": "José", "cidade": "São Paulo"}
    assert lida.metadados["separador"] == "|"
    assert lida.metadados["sha256"] and lida.metadados["linhas_lidas"] == 2


def test_csv_virgula_nao_confunde_com_ponto_e_virgula(tmp_path):
    arquivo = tmp_path / "vendas.csv"
    arquivo.write_text("produto,valor\nTeclado,199.90\nMouse,89.90\n", encoding="utf-8")
    lida = ler_planilha(arquivo)
    assert lida.metadados["separador"] == ","
    assert lida.linhas[1]["dados"]["produto"] == "Mouse"


def test_excel_aba_por_nome_cabecalho_deslocado_e_linha_total(tmp_path):
    arquivo = tmp_path / "relatorio.xlsx"
    with pd.ExcelWriter(arquivo) as writer:
        pd.DataFrame([["Relatório de vendas", None], ["produto", "valor"],
                      ["Teclado", 199.9], ["Mouse", 89.9], ["Total geral", 289.8]]).to_excel(
            writer, sheet_name="Vendas", header=False, index=False)
        pd.DataFrame([["x"]]).to_excel(writer, sheet_name="Outra", header=False, index=False)
    lida = ler_planilha(arquivo, aba="Vendas", cabecalho_linha=2, remover_linha_total=True)
    assert lida.colunas == ["produto", "valor"]
    assert [l["dados"]["produto"] for l in lida.linhas] == ["Teclado", "Mouse"]
    assert lida.metadados["linhas_total_removidas"] == 1
    sem_remover = ler_planilha(arquivo, aba="Vendas", cabecalho_linha=2)
    assert len(sem_remover.linhas) == 3  # comportamento antigo preservado


def test_json_caminho_da_lista_e_ndjson(tmp_path):
    arquivo = tmp_path / "api.json"
    arquivo.write_text(json.dumps({"dados": {"itens": [{"id": 1}, {"id": 2}]}}),
                       encoding="utf-8")
    assert [l["dados"]["id"] for l in ler_planilha(arquivo, lista="dados.itens").linhas] == [1, 2]

    ndjson = tmp_path / "eventos.jsonl"
    ndjson.write_text('{"id": 1}\n{"id": 2}\n', encoding="utf-8")
    lida = ler_planilha(ndjson)
    assert [l["dados"]["id"] for l in lida.linhas] == [1, 2]
    assert lida.metadados["formato_json"] == "ndjson"


def test_linhagem_registra_origem_regra_e_hash(tmp_path):
    arquivo = tmp_path / "vendas.csv"
    arquivo.write_text("produto;valor\nTeclado;10\n", encoding="utf-8")
    lida = ler_planilha(arquivo)
    registro = registro_de_leitura(lida.metadados, tabela="vendas",
                                   regra="arquivos=*.csv", projeto="loja")
    assert registro["projeto"] == "loja" and registro["tabela"] == "vendas"
    assert registro["origem"]["arquivo"] == "vendas.csv"
    assert len(registro["origem"]["sha256"]) == 64
    assert registro["linhas_lidas"] == 1 and registro["lido_em"]

    controle = tmp_path / "5_controle"
    gravar_linhagem(controle, [registro])
    gravar_linhagem(controle, [registro])  # anexa, não reescreve o passado
    assert len(ler_linhagem(controle)) == 2
