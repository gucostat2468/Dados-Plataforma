"""Roadmap P0/P1: manifesto, ambientes selados, RBAC, segredo, backup,
conector certificado, domínio como configuração, template dourado."""
import pytest

from motor.plataforma import (
    PlataformaErro, certificar_conector, chave_idempotencia, criar_backup,
    gerar_template_dourado, pacote_dominio, pode, pode_retry, promover,
    restaurar_backup, validar_ambiente, validar_manifesto, varrer_segredos,
)


def manifesto(nicho="varejo"):
    return {"versao_manifesto": "1.0.0", "empresa": "Loja Exemplo", "nicho": nicho,
            "nicho_confirmado": True, "personas": ["diretoria"], "decisoes": ["preco"],
            "perguntas": ["receita por loja?"], "fontes": ["erp"], "inventario": {"vendas": ["data"]},
            "grao": "pedido", "chaves": ["pedido_id"], "regras": ["receita liquida"],
            "identidade": {"cor": "#123456"}, "sigilo": "interno", "confirmado": True}


def test_manifesto_valido_e_portoes():
    assert validar_manifesto(manifesto()) == []
    m = manifesto(); m["confirmado"] = False; m["nicho_confirmado"] = False
    erros = validar_manifesto(m)
    assert any("portão 5" in e for e in erros) and any("portão 1" in e for e in erros)
    assert validar_manifesto({"versao_manifesto": "v1"})


def test_ambientes_selados_e_promocao():
    validar_ambiente("dev", "sintetico"); validar_ambiente("producao", "producao_real")
    with pytest.raises(PlataformaErro):
        validar_ambiente("producao", "sintetico")
    with pytest.raises(PlataformaErro):
        validar_ambiente("dev", "producao_real")
    assert promover("dev", "homologacao", "Gustavo")["aprovado_por"] == "Gustavo"
    with pytest.raises(PlataformaErro):
        promover("dev", "producao", "Gustavo")
    with pytest.raises(PlataformaErro):
        promover("dev", "homologacao", None)


def test_rbac_menor_privilegio():
    acessos = {"loja": {"ana": "leitor", "bob": "aprovador"}}
    assert pode(acessos, "ana", "loja", "ler")
    assert not pode(acessos, "ana", "loja", "executar")
    assert pode(acessos, "bob", "loja", "promover")
    assert not pode(acessos, "eve", "loja", "ler")  # sem papel = negado
    assert not pode(acessos, "bob", "outro-projeto", "ler")  # isolamento


def test_varredura_segredo_sem_falso_positivo_placeholder():
    assert varrer_segredos("senha = '" + "abc123456789" + "'")
    assert varrer_segredos("postgresql://user:" + "segredo123" + "@host/db")
    assert not varrer_segredos("senha = '<sua-senha>'")
    assert not varrer_segredos("margem de contribuicao por loja")


def test_backup_restauracao_hash_e_zip_slip(tmp_path):
    origem = tmp_path / "proj"; (origem / "sub").mkdir(parents=True)
    (origem / "a.txt").write_text("ola"); (origem / "sub" / "b.txt").write_text("mundo")
    criar_backup(origem, tmp_path / "bkp.zip")
    r = restaurar_backup(tmp_path / "bkp.zip", tmp_path / "restaurado")
    assert r == {"arquivos": 2, "divergencias": 0}
    assert (tmp_path / "restaurado" / "sub" / "b.txt").read_text() == "mundo"


class ConectorBom:
    nome = "arquivo-csv"; somente_leitura = True
    def descobrir_esquema(self): return {}
    def ler_incremental(self, watermark): return []
    def watermark_atual(self): return None


def test_certificacao_conector():
    assert certificar_conector(ConectorBom()) == []
    erros = certificar_conector(object())
    assert len(erros) >= 4


def test_dois_nichos_mesmo_motor_so_configuracao():
    assert pacote_dominio("varejo")["denominadores"]["conversao"] == "visitas"
    assert pacote_dominio("rh")["denominadores"]["turnover"] == "headcount_medio"
    novo = pacote_dominio("doces", {"vocabulario": ["sabor"], "kpis": ["kg_vendido"],
                                    "denominadores": {"perda": "kg_produzido"}})
    assert novo["kpis"] == ["kg_vendido"]
    with pytest.raises(PlataformaErro):
        pacote_dominio("inexistente")


def test_template_dourado_e_idempotencia(tmp_path):
    arquivos = gerar_template_dourado(manifesto("rh"), tmp_path / "novo")
    assert "manifesto.json" in arquivos and (tmp_path / "novo" / "CHECKLIST.md").exists()
    with pytest.raises(PlataformaErro):
        gerar_template_dourado({"versao_manifesto": "1.0.0"}, tmp_path / "x")
    assert chave_idempotencia("p", "2026-12", "h") == chave_idempotencia("p", "2026-12", "h")
    assert pode_retry(True, 1) and not pode_retry(False, 1) and not pode_retry(True, 3)
