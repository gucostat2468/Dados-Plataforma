"""Calculation groups e field parameters declarados (Power BI).

Antes, declarar ``modelo.grupos_calculo`` ou ``modelo.parametros_campo``
era ignorado em silêncio: nem item sem ``SELECTEDMEASURE()``, precedência
repetida (ordem de aplicação ambígua) ou campo inexistente/mascarado
reprovava, nenhum guia saía e a pessoa montava na mão — ou achava que o
seletor do relatório já trocava a medida/eixo, quando não trocava nada.

Agora o declarado vira instrução conferida (anti-adivinhação: item,
precedência e campo só valem se declarados e existentes):

.. code-block:: yaml

    modelo:
      grupos_calculo:
        variacao:
          precedencia: 10
          itens:
            Atual: "SELECTEDMEASURE()"
            Ano anterior: "CALCULATE(SELECTEDMEASURE(), SAMEPERIODLASTYEAR(dim_calendario[data]))"
      parametros_campo:
        eixo_recorte:
          campos:
            - {campo: dim_regiao.regiao, rotulo: Região}
            - {campo: dim_calendario.ano_mes, rotulo: Mês}

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: grupo de cálculo e parâmetro de campo só existem dentro do
Power BI publicado — Parquet, Excel, HTML e painel não mudam e as
medidas DAX oficiais também não (o grupo é aplicado por cima da medida
escolhida, via ``SELECTEDMEASURE()``). A precedência manda na ordem:
grupo de precedência maior é aplicado primeiro, então dois grupos com a
mesma precedência reprovam (a ordem ficaria ambígua e o número poderia
mudar sem ninguém mexer na medida). Parâmetro de campo troca o campo do
visual (eixo/legenda); ele não é filtro e não cria medida nova.

Segurança por medida em grupo de cálculo (rodada 101): item que
referencia ``[medida oculta]`` (``seguranca.papeis.<papel>.
medidas_ocultas``) reprova na configuração — o grupo é aplicado sobre
qualquer medida visível, então selecionar a visível com esse item e
subtrair deduziria a restrita por conta, furando a segurança por
medida pela receita.
"""
from pathlib import Path


def grupos_declarados(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    grupos = modelo.get("grupos_calculo")
    return grupos if isinstance(grupos, dict) else {}


def parametros_declarados(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    parametros = modelo.get("parametros_campo")
    return parametros if isinstance(parametros, dict) else {}


def _expressao_item(valor) -> str:
    if isinstance(valor, dict):
        return str(valor.get("expressao") or "")
    return str(valor or "")


def _campos_normalizados(cfg) -> list:
    campos = []
    for item in (cfg or {}).get("campos") or [] \
            if isinstance(cfg, dict) else []:
        if isinstance(item, dict):
            campo = str(item.get("campo") or "")
            rotulo = str(item.get("rotulo") or campo.rpartition(".")[2])
        else:
            campo = str(item or "")
            rotulo = campo.rpartition(".")[2]
        campos.append({"campo": campo, "rotulo": rotulo})
    return campos


def montar_grupos_parametros(nome, projeto) -> dict:
    grupos = []
    for nome_grupo, cfg in grupos_declarados(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        itens = [{"nome": str(item),
                  "expressao": _expressao_item(valor).strip()}
                 for item, valor in (cfg.get("itens") or {}).items()] \
            if isinstance(cfg.get("itens"), dict) else []
        grupos.append({"nome": str(nome_grupo),
                       "precedencia": cfg.get("precedencia"),
                       "itens": itens, "avisos": []})
    # precedência maior aplica primeiro: é a ordem que o guia mostra
    grupos.sort(key=lambda g: -(g["precedencia"]
                                if isinstance(g["precedencia"], int)
                                else 0))
    parametros = []
    for nome_param, cfg in parametros_declarados(projeto).items():
        parametros.append({"nome": str(nome_param),
                           "campos": _campos_normalizados(cfg),
                           "avisos": []})
    return {"projeto": nome, "grupos": grupos, "parametros": parametros}


def _dax_parametro(parametro) -> str:
    linhas = []
    for ordem, campo in enumerate(parametro["campos"]):
        tabela, _, coluna = campo["campo"].partition(".")
        rotulo = campo["rotulo"].replace('"', '""')
        linhas.append(f'    ("{rotulo}", NAMEOF(\'{tabela}\'[{coluna}]), '
                      f'{ordem})')
    return (f"{parametro['nome']} = {{\n"
            + ",\n".join(linhas) + "\n}")


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Grupos de cálculo e parâmetros de campo — "
              f"{estrutura['projeto']}", "",
              "Declarado em `modelo.grupos_calculo` / "
              "`modelo.parametros_campo`. Os dois só existem dentro do "
              "Power BI publicado: Parquet, Excel, HTML e painel não "
              "mudam e as medidas DAX oficiais também não.", "",
              "> ⚠ Em linguagem simples: o grupo de cálculo é uma "
              "receita aplicada por cima da medida que a pessoa "
              "escolheu no visual (`SELECTEDMEASURE()` é \"a medida "
              "escolhida\") — ele não cria medida nova nem muda a "
              "oficial. Quando dois grupos estão ativos, o de "
              "**precedência maior é aplicado primeiro**; por isso "
              "precedência repetida reprova na configuração. O "
              "parâmetro de campo troca o campo do visual (eixo ou "
              "legenda) por um seletor; ele **não é filtro** e não "
              "resume nada sozinho. Item que referencia medida "
              "oculta por papel reprova na configuração: aplicado "
              "sobre uma medida visível, ele vazaria a restrita "
              "por conta. Parâmetro de campo sobre a coluna por "
              "trás de medida oculta (ou sobre objeto OLS oculto) "
              "também reprova: o seletor somaria a coluna direto "
              "no visual, sem passar pela medida restrita.", ""]
    for grupo in estrutura["grupos"]:
        linhas += [f"## Grupo de cálculo `{grupo['nome']}` "
                   f"(precedência {grupo['precedencia']})", "",
                   "No Power BI (Modelagem → Novo grupo de cálculo, ou "
                   "Tabular Editor): crie o grupo com esta precedência "
                   "e um item para cada linha abaixo, colando a "
                   "expressão exatamente como está.", ""]
        for item in grupo["itens"]:
            linhas += [f"### Item `{item['nome']}`", "",
                       "```dax", item["expressao"], "```", ""]
    for parametro in estrutura["parametros"]:
        linhas += [f"## Parâmetro de campo `{parametro['nome']}`", "",
                   "No Power BI (Modelagem → Novo parâmetro → Campos) "
                   "escolha os campos na ordem abaixo, ou crie a "
                   "tabela calculada com este DAX:", "",
                   "```dax", _dax_parametro(parametro), "```", "",
                   "Use a coluna do parâmetro no eixo/legenda do "
                   "visual e a coluna de ordem para ordenar o seletor; "
                   "campo fora do declarado não entra sem declarar "
                   "aqui primeiro.", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_grupos_parametros(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_grupos_calculo_parametros.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
