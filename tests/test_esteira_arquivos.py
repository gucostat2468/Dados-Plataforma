"""Testes da esteira de arquivos: limpeza, eventos, leitura e pastas do lake.

Estes testes protegem o núcleo herdado da plataforma. Eles usam somente dados
sintéticos pequenos, criados em memória ou em pastas temporárias, para poderem
rodar em qualquer instalação limpa sem banco externo e sem dados de cliente.
"""

import json
from datetime import date

import pandas as pd
import pytest

from ingestao.leitor import ArquivoIlegivel, ler_planilha
from motor_lake.caminhos import migrar_pastas_antigas
from motor_lake.limpeza import (
    CONVERSORES,
    chave_texto,
    de_para_por_frequencia,
    ponto_e_milhar,
)
from transformacao.eventos import (
    calcular_ocorrencias,
    tabela_de_ocorrencias,
    verificar,
)


def test_chave_texto_remove_acento_espacos_e_caixa():
    assert chave_texto("  São   Paulo ") == "sao paulo"
    assert chave_texto(None) == ""
    assert chave_texto(float("nan")) == ""


def test_de_para_escolhe_grafia_mais_frequente():
    serie = pd.Series(["São Paulo", "sao paulo", "São Paulo", "Curitiba", None, ""])

    assert de_para_por_frequencia(serie) == {
        "São Paulo": "São Paulo",
        "sao paulo": "São Paulo",
        "Curitiba": "Curitiba",
    }


@pytest.mark.parametrize(
    ("valores", "esperado"),
    [
        (["1.234,56", "2.500,00", "750"], True),
        (["1234.56", "2500.00", "750"], False),
        ([1234.56, None, ""], False),
    ],
)
def test_ponto_e_milhar_detecta_formato_brasileiro(valores, esperado):
    assert ponto_e_milhar(pd.Series(valores)) is esperado


@pytest.mark.parametrize(
    ("tipo", "valor", "esperado"),
    [
        ("texto", "  cliente   premium ", ("cliente premium", True)),
        ("numero", "R$ 1.234,56", (1234.56, True)),
        ("numero", "12,5%", (12.5, True)),
        ("numero", "1.234", (1234.0, True)),
        ("inteiro", "42,0", (42, True)),
        ("inteiro", "42,5", (None, False)),
        ("email", " Pessoa@Exemplo.COM ", ("pessoa@exemplo.com", True)),
        ("email", "sem-arroba", (None, False)),
        ("telefone", "+55 (11) 99999-0000", ("5511999990000", True)),
        ("cpf", "123.456.789-09", ("12345678909", True)),
        ("cpf", "123", (None, False)),
        ("booleano", "sim", (True, True)),
        ("booleano", "não", (False, True)),
        ("booleano", "talvez", (None, False)),
        ("numero", "N/A", (None, True)),
    ],
)
def test_conversores_de_limpeza(tipo, valor, esperado):
    assert CONVERSORES[tipo](valor) == esperado


def test_conversor_de_data_aceita_formato_brasileiro_e_iso():
    data_br, ok_br = CONVERSORES["data"]("05/11/2026")
    data_iso, ok_iso = CONVERSORES["data"]("2026-11-05")

    assert ok_br and ok_iso
    assert data_br == pd.Timestamp("2026-11-05")
    assert data_iso == pd.Timestamp("2026-11-05")
    assert CONVERSORES["data"]("data inválida") == (None, False)


def test_evento_mes_inteiro_respeita_ano_bissexto_e_janela():
    evento = {
        "evento": "Campanha de fevereiro",
        "tipo": "campanha",
        "prioridade": 1,
        "regra": {"tipo": "mes_inteiro", "mes": 2},
        "janela": {"dias_antes": 2, "dias_depois": 1},
    }

    assert calcular_ocorrencias(evento, 2024, 2025) == [
        (date(2024, 1, 30), date(2024, 3, 1)),
        (date(2025, 1, 30), date(2025, 3, 1)),
    ]


def test_evento_com_deslocamento_permite_regra_generica_de_data_movel():
    # Exemplo genérico: sexta-feira seguinte à 4ª quinta de novembro.
    # A regra fica declarada; o motor não conhece o nome comercial do evento.
    evento = {
        "evento": "Evento móvel de exemplo",
        "tipo": "promocional",
        "prioridade": 1,
        "regra": {
            "tipo": "dia_da_semana_do_mes",
            "mes": 11,
            "dia_semana": "quinta",
            "ocorrencia": 4,
            "deslocamento_dias": 1,
        },
        "janela": {"dias_antes": 3, "dias_depois": 2},
    }

    assert calcular_ocorrencias(evento, 2026, 2026) == [
        (date(2026, 11, 24), date(2026, 11, 29))
    ]


def test_evento_datas_fixas_respeita_ano_e_janela():
    evento = {
        "evento": "Ação pontual",
        "tipo": "campanha",
        "prioridade": 3,
        "regra": {"tipo": "datas_fixas", "inicio": "2026-06-10", "fim": "2026-06-12"},
        "janela": {"dias_antes": 1, "dias_depois": 1},
    }

    assert calcular_ocorrencias(evento, 2025, 2025) == []
    assert calcular_ocorrencias(evento, 2026, 2026) == [
        (date(2026, 6, 9), date(2026, 6, 13))
    ]


def test_verificar_eventos_aponta_duplicidade_e_regra_invalida():
    eventos = [
        {
            "evento": "Natal",
            "tipo": "sazonal",
            "prioridade": 2,
            "regra": {"tipo": "intervalo_anual", "inicio": "12-15", "fim": "12-25"},
        },
        {
            "evento": "Natal",
            "tipo": "desconhecido",
            "prioridade": 2,
            "regra": {"tipo": "regra_que_nao_existe"},
        },
    ]

    problemas = verificar(eventos)

    assert any("evento repetido: Natal" in problema for problema in problemas)
    assert any("tipo 'desconhecido' inválido" in problema for problema in problemas)
    assert any("tipo de regra 'regra_que_nao_existe' inválido" in problema for problema in problemas)


def test_tabela_de_ocorrencias_mantem_contrato_de_colunas():
    eventos = [
        {
            "evento": "Dia das Mães",
            "tipo": "sazonal",
            "prioridade": 2,
            "regra": {
                "tipo": "dia_da_semana_do_mes",
                "mes": 5,
                "dia_semana": "domingo",
                "ocorrencia": 2,
            },
            "janela": {"dias_antes": 7, "dias_depois": 0},
        }
    ]

    tabela = tabela_de_ocorrencias(eventos, 2026, 2026)

    assert list(tabela.columns) == [
        "evento",
        "tipo_evento",
        "prioridade",
        "ano",
        "data_inicio",
        "data_fim",
    ]
    assert tabela.iloc[0].to_dict() == {
        "evento": "Dia das Mães",
        "tipo_evento": "sazonal",
        "prioridade": 2,
        "ano": 2026,
        "data_inicio": date(2026, 5, 3),
        "data_fim": date(2026, 5, 10),
    }


def test_leitor_csv_com_ponto_e_virgula_e_cabecalho_deslocado(tmp_path):
    arquivo = tmp_path / "vendas.csv"
    arquivo.write_text(
        "Relatório exportado pelo sistema\n"
        "produto;valor\n"
        "Teclado;199,90\n"
        "Mouse;89,90\n",
        encoding="utf-8",
    )

    lida = ler_planilha(arquivo, cabecalho_linha=2)

    assert lida.colunas == ["produto", "valor"]
    assert lida.linhas == [
        {"linha_origem": 3, "dados": {"produto": "Teclado", "valor": "199,90"}},
        {"linha_origem": 4, "dados": {"produto": "Mouse", "valor": "89,90"}},
    ]


def test_leitor_json_aceita_lista_dentro_de_objeto(tmp_path):
    arquivo = tmp_path / "clientes.json"
    arquivo.write_text(
        json.dumps({"clientes": [{"nome": "Ana", "idade": 31}, {"nome": "Beto", "idade": 42}]}),
        encoding="utf-8",
    )

    lida = ler_planilha(arquivo)

    assert lida.colunas == ["nome", "idade"]
    assert [linha["dados"] for linha in lida.linhas] == [
        {"nome": "Ana", "idade": 31},
        {"nome": "Beto", "idade": 42},
    ]


def test_leitor_rejeita_extensao_nao_suportada_e_cabecalho_invalido(tmp_path):
    arquivo = tmp_path / "dados.txt"
    arquivo.write_text("produto;valor\nMouse;10\n", encoding="utf-8")

    with pytest.raises(ArquivoIlegivel, match="Extensão não suportada"):
        ler_planilha(arquivo)
    with pytest.raises(ArquivoIlegivel, match="cabecalho_linha precisa ser 1 ou maior"):
        ler_planilha(arquivo, cabecalho_linha=0)


def test_migrar_pastas_antigas_renomeia_sem_perder_conteudo(tmp_path):
    bronze = tmp_path / "bronze" / "projeto"
    bronze.mkdir(parents=True)
    (bronze / "fonte.csv").write_text("a;b\n1;2\n", encoding="utf-8")
    (tmp_path / "_controle").mkdir()

    mensagens = migrar_pastas_antigas(tmp_path)

    assert (tmp_path / "1_bronze" / "projeto" / "fonte.csv").exists()
    assert (tmp_path / "5_controle").is_dir()
    assert not (tmp_path / "bronze").exists()
    assert any("bronze" in mensagem and "1_bronze" in mensagem for mensagem in mensagens)


def test_migrar_pastas_antigas_nao_mexe_quando_ha_conflito(tmp_path):
    antiga = tmp_path / "gold"
    nova = tmp_path / "3_gold"
    antiga.mkdir()
    nova.mkdir()
    (antiga / "antigo.txt").write_text("antigo", encoding="utf-8")
    (nova / "novo.txt").write_text("novo", encoding="utf-8")

    mensagens = migrar_pastas_antigas(tmp_path)

    # rodada 28: sem colisão, mescla (o histórico não fica órfão na pasta
    # antiga); o que colide continua sem ser mexido e vira [AVISO]
    assert (nova / "antigo.txt").read_text(encoding="utf-8") == "antigo"
    assert (nova / "novo.txt").exists()
    assert not antiga.exists()
    (antiga).mkdir()
    (antiga / "novo.txt").write_text("versão antiga", encoding="utf-8")
    mensagens = migrar_pastas_antigas(tmp_path)
    assert (antiga / "novo.txt").read_text(encoding="utf-8") == "versão antiga"
    assert (nova / "novo.txt").read_text(encoding="utf-8") == "novo"
    assert any(mensagem.startswith("[AVISO]") for mensagem in mensagens)
