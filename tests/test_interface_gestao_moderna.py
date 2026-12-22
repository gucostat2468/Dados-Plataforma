"""Regressões da interface de gestão moderna e sem corte no celular.

Defeito original (prints de 21/12/2026): tabela de 623px numa tela de
375px, nome de coluna cru, estado em inglês e data sem formatar.
"""
from motor_lake import uap


def _dados():
    return {
        "projetos": [{"project_id": "PRJ-VENDAS-2026-ABC12345",
                      "nome": "vendas", "status": "ativo",
                      "criado_em": "2026-12-21T21:45:00+00:00"}],
        "execucoes": [
            {"run_id": "RUN-VENDAS-1", "project_id": "PRJ-VENDAS-2026-ABC12345",
             "confiabilidade": "VALIDATED",
             "iniciado_em": "2026-12-21T21:45:00+00:00",
             "terminado_em": "2026-12-21T21:50:00+00:00"},
            {"run_id": "RUN-VENDAS-2", "project_id": "PRJ-VENDAS-2026-ABC12345",
             "confiabilidade": "VALIDATED",
             "iniciado_em": "2026-12-21", "terminado_em": None},
            {"run_id": "RUN-VENDAS-3", "project_id": "PRJ-VENDAS-2026-ABC12345",
             "confiabilidade": "VALIDATED_WITH_LIMITATIONS",
             "iniciado_em": "2026-12-21", "terminado_em": None},
            {"run_id": "RUN-VENDAS-4", "project_id": "PRJ-VENDAS-2026-ABC12345",
             "confiabilidade": "BLOCKED",
             "iniciado_em": "2026-12-21", "terminado_em": None},
        ],
        "regras": [{"rule_id": "RUL-FATURAMENTO-1", "versao": 1,
                    "nome": "faturamento", "dono": "Gustavo",
                    "status": "pendente_homologacao"}],
        "entregaveis": [],
        "aprovacoes": [],
    }


def _pagina(tmp_path, dados=None):
    destino = uap.gerar_interface(dados or _dados(),
                                  tmp_path / "index.html")
    return destino.read_text(encoding="utf-8")


def test_sem_nome_de_coluna_cru_nem_estado_em_ingles(tmp_path):
    pagina = _pagina(tmp_path)
    for cru in ("project_id", "run_id", "criado_em", "VALIDATED",
                "BLOCKED", "pendente_homologacao"):
        assert cru not in pagina
    for legivel in ("Código do projeto", "Validado", "Bloqueado",
                    "Aguardando homologação", "Ativo"):
        assert legivel in pagina


def test_data_formatada_em_pt_br_fuso_sao_paulo(tmp_path):
    pagina = _pagina(tmp_path)
    # 21:45 UTC = 18:45 em São Paulo (UTC-3).
    assert "21/12/2026 às 18:45" in pagina
    assert "2026-12-21T" not in pagina
    assert "não registrado" in pagina  # término ausente, sem inventar


def test_percentual_sobre_o_total_e_ranking_maior_primeiro(tmp_path):
    pagina = _pagina(tmp_path)
    assert "2 de 4 (50,0%)" in pagina
    assert "1 de 4 (25,0%)" in pagina
    assert pagina.index("2 de 4") < pagina.index("1 de 4")
    assert pagina.index("Legenda") < pagina.index('class="linha"')


def test_estado_e_proxima_acao_primeiro(tmp_path):
    pagina = _pagina(tmp_path)
    assert "Precisa de atenção" in pagina  # há execução bloqueada
    assert "Próxima ação:" in pagina
    assert pagina.index("Estado geral") < pagina.index('class="kpis"')


def test_celular_kpi_2x2_e_tabela_empilhada_sem_corte(tmp_path):
    pagina = _pagina(tmp_path)
    assert "grid-template-columns:repeat(2,minmax(0,1fr))" in pagina
    assert "content:attr(data-rotulo)" in pagina
    assert 'data-rotulo="Código do projeto"' in pagina
    assert "box-sizing:border-box" in pagina
    assert "overflow-wrap:anywhere" in pagina
    # Nenhuma largura fixa maior que a tela do celular.
    assert "623px" not in pagina and "min-width:6" not in pagina


def test_estado_vazio_explica_e_selo_em_cada_visual(tmp_path):
    pagina = _pagina(tmp_path)
    assert "Nenhuma entrega registrada ainda." in pagina
    assert "Nenhuma aprovação registrada ainda." in pagina
    assert pagina.count("Biblioteca: HTML/CSS") >= 5


def test_sem_execucoes_nao_inventa_numero(tmp_path):
    pagina = _pagina(tmp_path, {"projetos": [], "execucoes": [],
                                "regras": [], "entregaveis": [],
                                "aprovacoes": []})
    assert "Sem execuções ainda" in pagina
    assert "Nenhuma execução registrada ainda." in pagina
    assert "(100" not in pagina
