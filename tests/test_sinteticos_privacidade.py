"""Fase 6: gerador sintético reproduzível e mascaramento LGPD."""
import pandas as pd

from gerador_sintetico import DOMINIOS, gerar
from motor_lake.privacidade import colunas_sensiveis, mascarar_dataframe, mascarar_valor


def test_gerador_reproduzivel_e_multi_dominio():
    for dominio in DOMINIOS:
        a = gerar(dominio, linhas=50, semente=42)
        b = gerar(dominio, linhas=50, semente=42)
        assert a == b and len(a) == 50
        assert gerar(dominio, linhas=50, semente=7) != a


def test_gerador_sujeiras_injeta_duplicadas():
    limpo = gerar("varejo", linhas=200, semente=1)
    sujo = gerar("varejo", linhas=200, semente=1, sujeiras=True)
    assert len(sujo) > len(limpo)


def test_mascarar_valores_sensiveis():
    assert mascarar_valor("123.456.789-09", "cpf") == "***.***.***-09"
    assert mascarar_valor("maria.silva@empresa.com.br", "email") == "m***@empresa.com.br"
    assert mascarar_valor("(11) 98765-4321", "telefone") == "***-****-4321"
    assert mascarar_valor("Maria Silva") == "M*** S***"
    assert mascarar_valor(None) is None


def test_mascaramento_declarado_por_projeto():
    projeto = {"privacidade": {"mascarar_automatico": True, "mascarar": ["nome"]},
               "tabelas": {"clientes": {"colunas": {"cpf": {"tipo": "cpf"},
                                                   "valor": {"tipo": "dinheiro"}}}}}
    sensiveis = colunas_sensiveis(projeto)
    assert sensiveis == {"nome": None, "cpf": "cpf"}
    df = pd.DataFrame([{"nome": "Maria Silva", "cpf": "12345678909", "valor": 10.0}])
    mascarado = mascarar_dataframe(df, sensiveis)
    assert mascarado.iloc[0]["cpf"] == "***.***.***-09"
    assert mascarado.iloc[0]["valor"] == 10.0
    assert df.iloc[0]["cpf"] == "12345678909"  # original intacto
    # LGPD por padrão (auditoria 2026-12-12): sem declaração, coluna
    # pessoal conhecida mascara; desligar exige opt-out explícito
    sem_declaracao = {"tabelas": projeto["tabelas"]}
    assert colunas_sensiveis(sem_declaracao) == {"cpf": "cpf"}
    opt_out = {**sem_declaracao, "privacidade": {"mascarar_automatico": False}}
    assert colunas_sensiveis(opt_out) == {}
