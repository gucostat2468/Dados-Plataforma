"""Hierarquias e drillthrough declarados (Power BI).

Antes, declarar ``modelo.hierarquias`` ou ``modelo.drillthrough`` era
ignorado em silêncio: hierarquia com nível inexistente, repetido, na
ordem errada ou com coluna mascarada passava, página de detalhe
apontando para campo que não existe passava, nenhum guia saía e a
pessoa montava na mão — ou achava que o drillthrough mostrava o
detalhe filtrado quando a página nem existia.

Agora o declarado vira instrução conferida (anti-adivinhação: tabela,
nível, ordem e campo só valem se declarados e publicados):

.. code-block:: yaml

    modelo:
      hierarquias:
        geografia:
          descricao: Região até a cidade
          tabela: dim_regiao
          niveis: [regiao, cidade]        # ordem = do geral ao detalhe
        calendario:
          tabela: dim_calendario
          niveis: [ano, trimestre, nome_mes, data]
      drillthrough:
        detalhe_vendas:
          descricao: Linhas por trás do número clicado
          campos: [dim_regiao.regiao, dim_calendario.ano_mes]
          manter_filtros: true

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: hierarquia e drillthrough só existem no Power BI publicado
— Parquet, Excel, HTML, painel e as medidas DAX oficiais não mudam.
Hierarquia é ordem de navegação (drill down/up), não muda total nem
cria nível que o dado não tem: valor que aparece sob dois pais (ex.:
cidade homônima em duas regiões) aparece nos dois lugares no drill,
sem duplicar o total — o arquivo gerado avisa quando isso acontece
nesta foto. Drillthrough leva os filtros do clique para a página de
detalhe; ele **não fura segurança**: papel RLS/OLS continua valendo
na página de detalhe, e campo mascarado (LGPD) nunca é campo de
drillthrough nem nível de hierarquia.
"""
from pathlib import Path


def hierarquias_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    hierarquias = modelo.get("hierarquias")
    return hierarquias if isinstance(hierarquias, dict) else {}


def drillthrough_declarado(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    drill = modelo.get("drillthrough")
    return drill if isinstance(drill, dict) else {}


def niveis_normalizados(cfg) -> list:
    """[{coluna, rotulo}] na ordem declarada (geral -> detalhe)."""
    niveis = []
    bruto = (cfg or {}).get("niveis") if isinstance(cfg, dict) else None
    if isinstance(bruto, list):
        for item in bruto:
            if isinstance(item, dict):
                coluna = str(item.get("coluna") or "")
                rotulo = str(item.get("rotulo") or coluna)
            else:
                coluna = rotulo = str(item)
            niveis.append({"coluna": coluna, "rotulo": rotulo})
    return niveis


def campos_normalizados(cfg) -> list:
    """[{tabela, coluna, rotulo}] dos campos de drillthrough."""
    campos = []
    bruto = (cfg or {}).get("campos") if isinstance(cfg, dict) else None
    if isinstance(bruto, list):
        for item in bruto:
            if isinstance(item, dict):
                tabela = str(item.get("tabela") or "")
                coluna = str(item.get("coluna") or "")
                rotulo = str(item.get("rotulo") or coluna)
            else:
                texto = str(item)
                tabela, _, coluna = texto.partition(".")
                rotulo = coluna
            campos.append({"tabela": tabela, "coluna": coluna,
                           "rotulo": rotulo})
    return campos


def _avisos_hierarquia(tabela, niveis, df) -> list:
    """Valor sob dois pais nesta foto: drill mostra nos dois lugares.

    Calendário fica de fora: trimestre/mês repetem todo ano por
    desenho. Nas outras tabelas, filho com mais de um caminho de pais
    costuma ser homônimo ou erro de cadastro — avisa, não reprova:
    o total não duplica, mas a leitura por nível pode enganar."""
    avisos = []
    if df is None or tabela == "dim_calendario" or len(niveis) < 2:
        return avisos
    colunas = list(dict.fromkeys(n["coluna"] for n in niveis))
    if any(c not in df.columns for c in colunas) or not len(df):
        return avisos
    for i in range(1, len(colunas)):
        pais, filho = colunas[:i], colunas[i]
        pares = df[pais + [filho]].drop_duplicates()
        caminhos = pares.groupby(filho, dropna=False).size()
        ambiguos = int((caminhos > 1).sum())
        if ambiguos:
            avisos.append(
                f"{ambiguos} valor(es) de '{filho}' aparecem sob "
                f"mais de um {'/'.join(pais)} nesta foto: no drill "
                "eles aparecem nos dois lugares (o total não "
                "duplica) — confira se é homônimo de verdade ou "
                "erro de cadastro antes de apresentar por este nível")
    return avisos


def montar_hierarquias(nome, projeto, tabelas=None) -> dict:
    tabelas = tabelas or {}
    hierarquias = []
    for nome_h, cfg in hierarquias_declaradas(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        tabela = str(cfg.get("tabela") or "")
        niveis = niveis_normalizados(cfg)
        hierarquias.append({
            "nome": str(nome_h),
            "descricao": str(cfg.get("descricao") or ""),
            "tabela": tabela, "niveis": niveis,
            "avisos": _avisos_hierarquia(
                tabela, niveis, tabelas.get(tabela))})
    paginas = []
    for nome_p, cfg in drillthrough_declarado(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        paginas.append({
            "nome": str(nome_p),
            "descricao": str(cfg.get("descricao") or ""),
            "campos": campos_normalizados(cfg),
            "manter_filtros": bool(cfg.get("manter_filtros", True))})
    return {"projeto": nome, "hierarquias": hierarquias,
            "paginas": paginas}


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Hierarquias e drillthrough — "
              f"{estrutura['projeto']}", "",
              "Declarado em `modelo.hierarquias` / "
              "`modelo.drillthrough`. Os dois só existem no Power "
              "BI publicado: Parquet, Excel, HTML e painel não "
              "mudam e as medidas DAX oficiais também não.", "",
              "> ⚠ Em linguagem simples: hierarquia é a **escada de "
              "navegação** do visual (região → cidade, ano → mês → "
              "dia): clicar desce um degrau, sem mudar nenhum "
              "total. Drillthrough é a **página de detalhe**: "
              "clicar com o botão direito num número leva para a "
              "página que mostra as linhas por trás dele, já "
              "filtrada pelo clique. Drillthrough **não fura "
              "segurança**: papel de segurança (RLS/OLS) continua "
              "valendo na página de detalhe, e campo mascarado "
              "(LGPD) nunca entra como nível nem como campo de "
              "detalhe. Nível/campo sobre objeto oculto (OLS) ou "
              "sobre a coluna de medida oculta reprova na "
              "configuração: a escada e a página de detalhe não "
              "reabrem o que o papel esconde.", ""]
    for hierarquia in estrutura["hierarquias"]:
        linhas += [f"## Hierarquia `{hierarquia['nome']}` "
                   f"(tabela `{hierarquia['tabela']}`)", ""]
        if hierarquia["descricao"]:
            linhas += [hierarquia["descricao"], ""]
        linhas += ["No Power BI (Modelagem → Nova hierarquia na "
                   "tabela): crie a hierarquia e arraste os campos "
                   "**nesta ordem**, do geral para o detalhe. Para "
                   "ordenar um nível por outro campo (ex.: nome do "
                   "mês pelo número do mês), use 'Classificar por "
                   "coluna' na coluna do nível.", ""]
        for ordem, nivel in enumerate(hierarquia["niveis"], 1):
            rotulo = (f" (rótulo '{nivel['rotulo']}')"
                      if nivel["rotulo"] != nivel["coluna"] else "")
            linhas.append(f"{ordem}. `{nivel['coluna']}`{rotulo}")
        linhas += [f"- ⚠ {aviso}" for aviso in hierarquia["avisos"]]
        linhas.append("")
    for pagina in estrutura["paginas"]:
        linhas += [f"## Página de detalhe (drillthrough) "
                   f"`{pagina['nome']}`", ""]
        if pagina["descricao"]:
            linhas += [pagina["descricao"], ""]
        linhas += ["No Power BI: crie a página, monte a tabela de "
                   "detalhe nela e, no painel de visualizações da "
                   "página, arraste os campos abaixo para a área "
                   "**Drill-through**. Depois, num visual de outra "
                   "página, botão direito no número → Drill-through "
                   f"→ `{pagina['nome']}`.", ""]
        for campo in pagina["campos"]:
            linhas.append(f"- `{campo['tabela']}[{campo['coluna']}]`")
        linhas += ["",
                   "- Manter todos os filtros do clique: "
                   + ("**sim** (a página abre com os filtros da "
                      "página de origem)"
                      if pagina["manter_filtros"] else
                      "**não** (só os campos de drillthrough "
                      "filtram a página)"),
                   "- ⚠ A página de detalhe mostra linha a linha: "
                   "confira se quem recebe o relatório pode ver "
                   "esse nível de detalhe (RLS/OLS continua "
                   "valendo, mas detalhe demais também é exposição "
                   "desnecessária).", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_hierarquias(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_hierarquias_drillthrough.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
