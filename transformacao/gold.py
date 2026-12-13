"""
Transformação SILVER -> GOLD (star schema, pronto para o Power BI).

Duas travas:
  1. o gold só roda se a ÚLTIMA execução do silver foi publicada
     (não se constrói o andar de cima sobre um andar reprovado);
  2. as validações do gold precisam aprovar para ele ser publicado.
"""

from pathlib import Path

from sqlalchemy import text

from transformacao import eventos as ev
from transformacao.camada import SCHEMAS_PADRAO, executar_camada, ultima_publicacao

PASTA_SQL = Path(__file__).resolve().parents[1] / "sql" / "gold"

# (regra do catálogo, descrição, consulta que CONTA problemas -> o certo é 0)
VALIDACOES = [
    ("R21", "Chave repetida nos fatos (grão quebrado)",
     """SELECT (SELECT count(*) - count(DISTINCT (pedido_id, item)) FROM gold.fato_vendas)
             + (SELECT count(*) - count(DISTINCT pedido_id) FROM gold.fato_pedidos)"""),
    ("R21", "Faturamento do gold diferente do silver (centavos)",
     """SELECT round(abs((SELECT coalesce(sum(valor_liquido),0) FROM gold.fato_vendas)
                       - (SELECT coalesce(sum(valor_total_item),0) FROM silver.vendas_itens)) * 100)"""),
    ("R21", "Frete do gold diferente do silver (centavos)",
     """SELECT round(abs((SELECT coalesce(sum(frete),0) FROM gold.fato_pedidos)
                       - (SELECT coalesce(sum(frete),0) FROM silver.pedidos)) * 100)"""),
    ("R21", "Itens e pedidos não fecham (valor ou frete rateado, em centavos)",
     """SELECT round(abs((SELECT coalesce(sum(valor_liquido),0) FROM gold.fato_vendas) - (SELECT coalesce(sum(valor_itens),0) FROM gold.fato_pedidos)) * 100)
             + round(abs((SELECT coalesce(sum(frete_rateado),0) FROM gold.fato_vendas) - (SELECT coalesce(sum(frete),0) FROM gold.fato_pedidos)) * 100)"""),
    ("R21", "Fato apontando para dimensão inexistente",
     """SELECT (SELECT count(*) FROM gold.fato_vendas f WHERE
                  NOT EXISTS (SELECT 1 FROM gold.dim_cliente d WHERE d.cliente_id = f.cliente_id)
               OR NOT EXISTS (SELECT 1 FROM gold.dim_produto d WHERE d.produto_id = f.produto_id)
               OR NOT EXISTS (SELECT 1 FROM gold.dim_loja d WHERE d.loja_id = f.loja_id)
               OR NOT EXISTS (SELECT 1 FROM gold.dim_calendario d WHERE d.data = f.data))
             + (SELECT count(*) FROM gold.fato_pedidos f WHERE
                  NOT EXISTS (SELECT 1 FROM gold.dim_cliente d WHERE d.cliente_id = f.cliente_id)
               OR NOT EXISTS (SELECT 1 FROM gold.dim_loja d WHERE d.loja_id = f.loja_id)
               OR NOT EXISTS (SELECT 1 FROM gold.dim_calendario d WHERE d.data = f.data))"""),
    ("R20", "Calendário com dia faltando ou repetido",
     """SELECT abs(count(*) - (max(data) - min(data) + 1)) + (count(*) - count(DISTINCT data))
        FROM gold.dim_calendario"""),
    ("R20", "Dia com dois eventos da mesma prioridade (empate sem vencedor)",
     """SELECT count(*) FROM (
            SELECT p.data FROM gold.ponte_calendario_evento p JOIN gold.dim_evento e USING (evento_id)
            WHERE e.prioridade = (SELECT min(e2.prioridade) FROM gold.ponte_calendario_evento p2
                                  JOIN gold.dim_evento e2 USING (evento_id) WHERE p2.data = p.data)
            GROUP BY p.data HAVING count(*) > 1) empates"""),
    ("R20", "Evento configurado sem nenhum dia no calendário",
     """SELECT count(*) FROM gold.dim_evento e
        WHERE NOT EXISTS (SELECT 1 FROM gold.ponte_calendario_evento p WHERE p.evento_id = e.evento_id)"""),
]

INDICADORES = {
    "fato_vendas": "SELECT count(*) FROM gold.fato_vendas",
    "fato_pedidos": "SELECT count(*) FROM gold.fato_pedidos",
    "dim_cliente": "SELECT count(*) FROM gold.dim_cliente",
    "dim_produto": "SELECT count(*) FROM gold.dim_produto",
    "dim_loja": "SELECT count(*) FROM gold.dim_loja",
    "dias_calendario": "SELECT count(*) FROM gold.dim_calendario",
    "eventos": "SELECT count(*) FROM gold.dim_evento",
    "faturamento_bruto": "SELECT sum(valor_liquido) FROM gold.fato_vendas",
    "receita_entregue": "SELECT sum(valor_liquido) FROM gold.fato_vendas WHERE conta_como_receita",
    "margem_entregue": "SELECT sum(margem_bruta) FROM gold.fato_vendas WHERE conta_como_receita",
    "frete": "SELECT sum(frete) FROM gold.fato_pedidos",
}


def _carregar_eventos(conn, schemas):
    """Calcula as datas dos eventos para os anos com vendas e grava em gold.eventos_ocorrencias."""
    configuracao = ev.carregar()
    problemas = ev.verificar(configuracao)
    if problemas:
        raise ValueError("Configuração de eventos com problemas: " + "; ".join(problemas))
    ano_ini, ano_fim = conn.execute(text(
        f"SELECT extract(YEAR FROM min(data_pedido))::INT, extract(YEAR FROM max(data_pedido))::INT "
        f"FROM {schemas['silver']}.pedidos")).one()
    # anos vizinhos: intervalo/janela que cruza o ano começa no ano
    # anterior (recesso 20/12-05/01) e o janeiro do primeiro ano precisa
    # da ocorrência dele
    ocorrencias = ev.tabela_de_ocorrencias(configuracao, ano_ini - 1, ano_fim + 1)
    g = schemas["gold"]
    conn.execute(text(f"DROP TABLE IF EXISTS {g}.eventos_ocorrencias CASCADE"))
    conn.execute(text(f"""CREATE TABLE {g}.eventos_ocorrencias (
            evento TEXT, tipo_evento TEXT, prioridade INT, ano INT, data_inicio DATE, data_fim DATE)"""))
    if len(ocorrencias):
        conn.execute(text(f"INSERT INTO {g}.eventos_ocorrencias VALUES "
                          f"(:evento, :tipo_evento, :prioridade, :ano, :data_inicio, :data_fim)"),
                     ocorrencias.to_dict("records"))


def transformar_gold(engine, schemas=None, validacoes=None):
    schemas = {**SCHEMAS_PADRAO, **(schemas or {})}
    if ultima_publicacao(engine, "silver", schemas) is not True:
        return {"publicado": False, "bloqueado": True,
                "motivo": "A última execução do silver não foi publicada. Rode o silver antes do gold."}
    return executar_camada(engine, "gold", PASTA_SQL, VALIDACOES if validacoes is None else validacoes,
                           INDICADORES, schemas, preparar=_carregar_eventos)
