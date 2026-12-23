"""Regra permanente 2026-12-22: máximo visual/performance em todo projeto.

Todo painel usa o máximo que as bibliotecas JavaScript oferecem onde o
dado justificar: toolbox ECharts em português (recortar, restaurar,
baixar PNG), expandir cartão, baixar PNG por cartão, tooltip confinado,
visualMap calculável, animação com propósito e reduced-motion, hover/
foco no cartão e resize por rAF. Recurso declarado no manifesto sem
marcador no HTML reprova (promessa falsa).
"""
from pathlib import Path

from motor_lake.visualizacao_web import recursos_produto

TEMPLATE = (Path(__file__).resolve().parent.parent
            / "motor_lake" / "templates" / "painel.html")


def _html():
    return TEMPLATE.read_text(encoding="utf-8")


def test_toolbox_echarts_em_portugues_e_png_alta_resolucao():
    html = _html()
    for marcador in ("saveAsImage", "Baixar PNG", "Recortar área",
                     "Restaurar gráfico", "pixelRatio: 2"):
        assert marcador in html, marcador


def test_cartao_expande_e_baixa_png_com_aviso_honesto():
    html = _html()
    for marcador in ("botao-expandir", "botao-png", "baixarPngCartao",
                     "getDataURL", "não gera PNG aqui"):
        assert marcador in html, marcador
    # botão de tabela não pode voltar a ser o primeiro botão do cartão
    assert 'querySelector(".botao-tabela")' in html


def test_tooltip_confinado_visualmap_calculavel_e_reduced_motion():
    html = _html()
    assert "confine: true" in html
    assert "calculable: true" in html
    assert "calculable: false" not in html
    assert "prefers-reduced-motion" in html
    assert "animationEasing" in html


def test_recursos_maximos_declarados_no_manifesto():
    recursos = recursos_produto(
        [{"agrupar_por": ["cidade"]}], [],
        {"echarts": {"ativa": True}})
    assert recursos["maximo_visual"] is True
    assert recursos["expandir_cartao"] is True
    assert recursos["baixar_png_cartao"] is True
    assert recursos["toolbox_echarts"] is True
    sem_echarts = recursos_produto(
        [{"agrupar_por": ["cidade"]}], [], {"echarts": {"ativa": False}})
    assert sem_echarts["toolbox_echarts"] is False
