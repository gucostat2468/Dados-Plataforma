"""
Transformação BRONZE -> SILVER: as validações e os indicadores da camada.

Quem roda os SQL, aplica as validações e decide se publica é o motor
genérico em transformacao/camada.py (o mesmo usado pelo gold).

Cada validação aponta para uma regra do catálogo (regras/catalogo.yaml).
"""

from pathlib import Path

from transformacao.camada import SCHEMAS_PADRAO, aplicar_schemas, executar_camada  # noqa: F401

PASTA_SQL = Path(__file__).resolve().parents[1] / "sql" / "silver"

# (regra do catálogo, descrição, consulta que CONTA problemas -> o certo é 0)
VALIDACOES = [
    ("R16", "Chave (pedido + item) repetida no silver",
     "SELECT count(*) - count(DISTINCT (pedido_id, item)) FROM silver.vendas_itens"),
    ("R18", "Linha do bronze sem destino (nem silver, nem quarentena, nem duplicada)",
     """SELECT count(*) FROM bronze.vendas b
        WHERE NOT EXISTS (SELECT 1 FROM silver.vendas_itens s WHERE s.linha_id_bronze = b.linha_id)
          AND NOT EXISTS (SELECT 1 FROM silver.quarentena_vendas q WHERE q.linha_id_bronze = b.linha_id)
          AND NOT EXISTS (SELECT 1 FROM silver.vendas_duplicadas_descartadas d WHERE d.linha_id_bronze = b.linha_id)"""),
    ("R15", "Conta que não fecha (quantidade x preço - desconto <> total)",
     """SELECT count(*) FROM silver.vendas_itens
        WHERE abs(quantidade * preco_unitario - valor_desconto - valor_total_item) > 0.02"""),
    ("R18", "Campos obrigatórios vazios no silver",
     """SELECT count(*) FROM silver.vendas_itens
        WHERE data_pedido IS NULL OR cliente_id IS NULL OR produto_id IS NULL OR loja_id IS NULL
           OR canal IS NULL OR quantidade IS NULL OR valor_total_item IS NULL"""),
    ("R13", "Venda apontando para cliente/produto/loja inexistente",
     """SELECT count(*) FROM silver.vendas_itens v
        WHERE NOT EXISTS (SELECT 1 FROM silver.clientes c WHERE c.cliente_id = v.cliente_id)
           OR NOT EXISTS (SELECT 1 FROM silver.produtos p WHERE p.produto_id = v.produto_id)
           OR NOT EXISTS (SELECT 1 FROM silver.lojas l WHERE l.loja_id = v.loja_id)"""),
    ("R08", "Cidade que não passou pelo de-para",
     "SELECT count(*) FROM silver.vendas_itens WHERE cidade_cliente IS NULL"),
    ("R11", "Cliente com e-mail repetido",
     "SELECT count(*) - count(DISTINCT email) FROM silver.clientes"),
    ("R08", "Produto sem categoria padronizada",
     "SELECT count(*) FROM silver.produtos WHERE categoria IS NULL OR preco_venda IS NULL"),
    ("R13", "Venda antes do cadastro do cliente",
     """SELECT count(*) FROM silver.vendas_itens v JOIN silver.clientes c USING (cliente_id)
        WHERE v.data_pedido::DATE < c.data_cadastro"""),
    ("R17", "Pedido com itens que discordam entre si (data, cliente, frete...)",
     "SELECT count(*) FROM silver.pedidos_inconsistentes"),
    ("R17", "Frete rateado dos itens não fecha com o frete do pedido",
     """SELECT count(*) FROM silver.pedidos p
        JOIN (SELECT pedido_id, sum(frete_rateado) AS rateado FROM silver.vendas_itens GROUP BY 1) i
          USING (pedido_id)
        WHERE abs(p.frete - i.rateado) > 0.001"""),
    ("R17", "Pedido sem item ou item sem pedido",
     """SELECT (SELECT count(*) FROM silver.pedidos p WHERE NOT EXISTS
                 (SELECT 1 FROM silver.vendas_itens i WHERE i.pedido_id = p.pedido_id))
             + (SELECT count(*) FROM silver.vendas_itens i WHERE NOT EXISTS
                 (SELECT 1 FROM silver.pedidos p WHERE p.pedido_id = i.pedido_id))"""),
]

INDICADORES = {
    "linhas_bronze": "SELECT count(*) FROM bronze.vendas",
    "linhas_silver": "SELECT count(*) FROM silver.vendas_itens",
    "pedidos": "SELECT count(*) FROM silver.pedidos",
    "duplicadas_descartadas": "SELECT count(*) FROM silver.vendas_duplicadas_descartadas",
    "quarentena": "SELECT count(*) FROM silver.quarentena_vendas",
    "quantidades_corrigidas": "SELECT count(*) FROM silver.vendas_itens WHERE quantidade_corrigida",
    "canais_deduzidos": "SELECT count(*) FROM silver.vendas_itens WHERE canal_inferido",
    "clientes_pelo_nome": "SELECT count(*) FROM silver.vendas_itens WHERE cliente_pelo_nome",
    "clientes_pelo_nome_e_cidade": "SELECT count(*) FROM silver.vendas_itens WHERE cliente_pelo_nome_e_cidade",
    "datas_sem_hora": "SELECT count(*) FROM silver.vendas_itens WHERE data_sem_hora",
    "cidades_distintas": "SELECT count(DISTINCT cidade_cliente) FROM silver.vendas_itens",
    "clientes": "SELECT count(*) FROM silver.clientes",
    "categorias": "SELECT count(DISTINCT categoria) FROM silver.produtos",
    "faturamento": "SELECT COALESCE(sum(valor_total_item), 0) FROM silver.vendas_itens",
    "frete": "SELECT COALESCE(sum(frete), 0) FROM silver.pedidos",
}


def transformar_silver(engine, schemas=None, validacoes=None):
    return executar_camada(engine, "silver", PASTA_SQL, VALIDACOES if validacoes is None else validacoes,
                           INDICADORES, schemas)
