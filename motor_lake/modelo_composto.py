"""Modelo composto / DirectQuery declarado (tabela remota no Power BI).

Antes, declarar uma tabela remota em ``modelo.remotas`` era ignorado em
silêncio: nenhum guia, nenhuma validação, e a pessoa montava o modelo
composto na mão achando que a esteira tinha conferido a ligação — ou,
pior, achava que a tabela remota estava dentro do Parquet/Excel/painel.

Agora o declarado vira instrução conferida (anti-adivinhação: tabela,
colunas e relacionamentos só valem se declarados):

.. code-block:: yaml

    modelo:
      remotas:
        dim_produto_remota:
          modo: directquery        # directquery | dual
          origem: "SQL Server da empresa"   # descrição, nunca credencial
          tabela: dbo.produto      # nome na origem
          colunas: [produto_id, nome, categoria]
          relacionamentos:
            - {tabela_local: fato_vendas, coluna_local: produto_id,
               coluna_remota: produto_id}

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: a tabela remota NÃO é copiada para o lake — Excel, HTML, painel
e Parquet não a contêm e as medidas DAX oficiais não a usam (medida que
a usa é exemplo à parte, para colar depois de conectar). No Power BI,
cada clique no relatório consulta o banco de origem na hora
(DirectQuery): se o banco estiver lento ou fora do ar, o relatório fica
lento ou quebra; relacionamento entre tabela local e remota é
"limitado" (o Power BI não garante linha em branco para chave sem par
nem propaga filtro como numa relação comum); e há teto de linhas por
consulta do Power BI (1 milhão) — recorte grande demais volta erro em
vez de número. ``dual`` guarda cópia em cache e consulta a origem
quando precisa: mais rápido, mas pode mostrar dado de minutos atrás.
"""
from pathlib import Path

from motor_lake.dicionario_dax import _col, _tab

MODOS = ("directquery", "dual")


def remotas_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    remotas = modelo.get("remotas")
    return remotas if isinstance(remotas, dict) else {}


def montar_composto(nome, projeto, dims, fatos, calendario=None) -> dict:
    """Estrutura conferida das remotas + avisos a partir dos dados locais."""
    locais = {**{k: list(v.columns) for k, v in (dims or {}).items()},
              **{k: list(v.columns) for k, v in (fatos or {}).items()}}
    if calendario is not None and len(getattr(calendario, "columns", [])):
        locais["dim_calendario"] = list(calendario.columns)
    tabelas = []
    for nome_remota, cfg in remotas_declaradas(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        colunas = [str(c) for c in cfg.get("colunas") or []]
        relacionamentos = []
        avisos = []
        for rel in cfg.get("relacionamentos") or []:
            if not isinstance(rel, dict):
                continue
            relacionamentos.append({
                "tabela_local": rel.get("tabela_local"),
                "coluna_local": rel.get("coluna_local"),
                "coluna_remota": rel.get("coluna_remota")})
            # chave local com vazio: na relação limitada o Power BI não
            # cria a linha "em branco" garantida — o vazio some do recorte
            df = (fatos or {}).get(rel.get("tabela_local"))
            if df is None:
                df = (dims or {}).get(rel.get("tabela_local"))
            coluna = rel.get("coluna_local")
            if df is not None and coluna in df.columns and len(df):
                vazios = int(df[coluna].isna().sum())
                if vazios:
                    avisos.append(
                        f"{rel['tabela_local']}[{coluna}] tem {vazios} "
                        "linha(s) sem chave: na relação limitada com a "
                        "remota esse recorte pode sumir do relatório em "
                        "vez de aparecer como 'em branco'")
        if not relacionamentos:
            avisos.append(
                "sem relacionamento declarado: a tabela remota entra no "
                "modelo solta e nenhum filtro local a alcança")
        # DAX de exemplo coerente: só referencia a própria remota (a
        # oficial do dicionário não a conhece); colar depois de conectar
        dax = []
        if colunas:
            dax.append({
                "nome": f"Linhas {nome_remota}",
                "dax": f"COUNTROWS({_tab(str(nome_remota))})",
                "explicacao": "quantas linhas a origem devolve agora "
                              "(consulta o banco na hora)"})
            dax.append({
                "nome": f"Chaves {nome_remota}",
                "dax": (f"DISTINCTCOUNT({_tab(str(nome_remota))}"
                        f"{_col(colunas[0])})"),
                "explicacao": f"quantos valores diferentes de "
                              f"{colunas[0]} existem na origem"})
        tabelas.append({
            "nome": str(nome_remota),
            "modo": cfg.get("modo") or "directquery",
            "origem": cfg.get("origem") or "",
            "tabela_origem": cfg.get("tabela") or "",
            "colunas": colunas,
            "relacionamentos": relacionamentos,
            "avisos": avisos,
            "dax_exemplos": dax,
            "locais": sorted(locais),
        })
    return {"projeto": nome, "tabelas": tabelas}


def renderizar_md(composto: dict) -> str:
    linhas = [f"# Modelo composto / DirectQuery — {composto['projeto']}", "",
              "Tabela(s) remota(s) declarada(s) em `modelo.remotas`. Elas "
              "**não são copiadas** para o lake: Excel, HTML, painel e "
              "Parquet gerados aqui **não as contêm**, e as medidas DAX "
              "oficiais do dicionário não as usam. A ligação é feita no "
              "Power BI, seguindo os passos abaixo.", "",
              "> ⚠ Em linguagem simples: no modo DirectQuery, cada clique "
              "no relatório pergunta ao banco de origem na hora. Se o "
              "banco estiver lento ou fora do ar, o relatório fica lento "
              "ou mostra erro. Há teto de 1 milhão de linhas por "
              "consulta do Power BI: recorte grande demais volta erro, "
              "não número parcial. Relacionamento entre tabela local e "
              "remota é **limitado**: filtro não se propaga como numa "
              "relação comum e chave sem par pode sumir do recorte em "
              "vez de aparecer como 'em branco'. No modo dual, o Power "
              "BI guarda cópia em cache: responde rápido, mas pode "
              "mostrar dado de minutos atrás.", ""]
    for tab in composto["tabelas"]:
        linhas += [f"## `{tab['nome']}` — modo {tab['modo']}", "",
                   f"- Origem: {tab['origem'] or '(não descrita)'}",
                   f"- Tabela na origem: `{tab['tabela_origem']}`",
                   "- Colunas declaradas: "
                   + ", ".join(f"`{c}`" for c in tab["colunas"]),
                   f"- No Power BI: Obter dados → conecte na origem, "
                   f"escolha `{tab['tabela_origem']}`, modo de "
                   f"armazenamento **{tab['modo']}**, renomeie para "
                   f"`{tab['nome']}` e mantenha só as colunas declaradas "
                   "(coluna a mais na origem não entra sem declarar aqui)."]
        for rel in tab["relacionamentos"]:
            linhas.append(
                f"- Relacionamento (limitado): `{tab['nome']}"
                f"[{rel['coluna_remota']}]` (1) → (*) "
                f"`{rel['tabela_local']}[{rel['coluna_local']}]`, direção "
                "única da remota para a local.")
        for aviso in tab["avisos"]:
            linhas.append(f"- ⚠ {aviso}")
        if tab["dax_exemplos"]:
            linhas += ["", "Medidas de exemplo (colar só depois de "
                       "conectar a remota; não fazem parte do dicionário "
                       "oficial):", ""]
            for ex in tab["dax_exemplos"]:
                linhas += [f"```dax", f"{ex['nome']} = {ex['dax']}", "```",
                           f"_{ex['explicacao']}._", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_composto(composto: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_modelo_composto.md"
    caminho.write_text(renderizar_md(composto), encoding="utf-8")
    return caminho
