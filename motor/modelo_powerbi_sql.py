"""Hierarquias e segurança (RLS/OLS) declaradas na esteira SQL.

Antes, a esteira SQL não tinha onde declarar hierarquia nem papel de
segurança: quem replicava o modelo no Power BI decidia do zero, sem
nenhum aviso de que aquilo não existia. Declarar ``hierarquias:`` ou
``seguranca:`` no banco (``config/bancos.yaml``) era ignorado em
silêncio — o pior caso é o RLS: a pessoa acha que o gerente do Sul só
vê o Sul, enquanto o modelo publicado mostra tudo para qualquer um.

Agora o declarado é conferido contra as tabelas/colunas REALMENTE
publicadas na Gold (anti-adivinhação: tabela, nível e filtro só valem
se existirem no publicado) e vira instrução replicável no HTML do star
schema + artefato ``<banco>_hierarquias_seguranca.md`` ao lado dele.
Sem declaração, a ausência é declarada explicitamente no HTML e no
artefato, com o exemplo de como declarar.

Formato (o mesmo vocabulário da esteira de arquivos, para a pessoa não
aprender dois dialetos):

.. code-block:: yaml

    hierarquias:
      geografia:
        descricao: "UF até a cidade do cliente"
        tabela: dim_clientes
        niveis: [uf, cidade]          # ordem = do geral ao detalhe
      calendario:
        tabela: dim_calendario
        niveis: [ano, trimestre, nome_mes, data]
    seguranca:
      papeis:
        gerente_sul:
          descricao: "Só clientes do Sul"
          filtros:
            - {tabela: dim_clientes, coluna: uf, valores: [PR, SC, RS]}
            - {tabela: dim_vendedores, coluna: email, usuario: true}
          objetos_ocultos: [fato_pedidos.custo, dim_acesso]
          medidas_ocultas: ["Custo total"]

Limite honesto, repetido no HTML e no artefato: hierarquia e RLS/OLS
só existem DENTRO do Power BI publicado com os papéis configurados.
Excel, HTML, painel e Parquet gerados pela esteira contêm TODOS os
dados — não distribua esses artefatos para quem o papel restringe.
OLS (ocultar tabela/coluna por papel) não tem botão no Power BI
Desktop: exige Tabular Editor ou TMSL, e o artefato traz o trecho
pronto para colar.
"""

from __future__ import annotations


def _literal_dax(valor) -> str:
    if isinstance(valor, bool):
        return "TRUE()" if valor else "FALSE()"
    if isinstance(valor, (int, float)):
        return repr(valor)
    return '"' + str(valor).replace('"', '""') + '"'


def _ref_dax(tabela: str, coluna: str) -> str:
    tabela = str(tabela).replace("'", "''")
    coluna = str(coluna).replace("]", "]]")
    return f"'{tabela}'[{coluna}]"


def montar_hierarquias(declaradas, tabelas_publicadas: dict) -> list[dict]:
    """Valida hierarquias declaradas contra o publicado; erro nomeado se quebrar.

    ``tabelas_publicadas``: {nome_gold: {"tipo": "DIM"|"FATO", "colunas": [...]}}
    """
    if declaradas is None:
        return []
    if not isinstance(declaradas, dict):
        raise ValueError("hierarquias: precisa ser um mapa nome -> {tabela, niveis}.")
    saida = []
    for nome, cfg in declaradas.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"hierarquia {nome}: precisa ser um mapa com tabela e niveis.")
        extras = set(cfg) - {"descricao", "tabela", "niveis"}
        if extras:
            raise ValueError(
                f"hierarquia {nome}: campo(s) desconhecido(s) {sorted(extras)}; "
                "use descricao, tabela e niveis (campo desconhecido não é ignorado em silêncio).")
        tabela = str(cfg.get("tabela") or "").strip()
        meta = tabelas_publicadas.get(tabela)
        if meta is None:
            raise ValueError(
                f"hierarquia {nome}: tabela {tabela!r} não está publicada na Gold "
                f"(publicadas: {', '.join(sorted(tabelas_publicadas))}). "
                "Hierarquia só pode apontar para tabela do modelo publicado.")
        if meta.get("tipo") != "DIM":
            raise ValueError(
                f"hierarquia {nome}: {tabela} é fato; hierarquia de navegação "
                "mora em dimensão (quem/o quê/onde/quando), não no fato.")
        niveis_brutos = cfg.get("niveis")
        if not isinstance(niveis_brutos, list) or len(niveis_brutos) < 2:
            raise ValueError(
                f"hierarquia {nome}: declare ao menos 2 níveis em niveis, "
                "do geral ao detalhe (ex.: [uf, cidade]).")
        niveis, rotulos = [], []
        for item in niveis_brutos:
            if isinstance(item, dict):
                coluna = str(item.get("coluna") or "").strip()
                rotulo = str(item.get("rotulo") or coluna).strip()
            else:
                coluna = rotulo = str(item).strip()
            if coluna not in (meta.get("colunas") or []):
                raise ValueError(
                    f"hierarquia {nome}: nível {coluna!r} não é coluna publicada de "
                    f"{tabela} (colunas: {', '.join(meta.get('colunas') or [])}). "
                    "Coluna cortada por LGPD ou inexistente não vira nível em silêncio.")
            if coluna.startswith("sk_"):
                raise ValueError(
                    f"hierarquia {nome}: nível {coluna!r} é chave substituta; "
                    "nível de hierarquia é o descritivo que a pessoa lê no gráfico.")
            if coluna in niveis:
                raise ValueError(f"hierarquia {nome}: nível {coluna!r} repetido.")
            niveis.append(coluna)
            rotulos.append(rotulo)
        saida.append({
            "nome": str(nome),
            "descricao": str(cfg.get("descricao") or "").strip(),
            "tabela": tabela,
            "niveis": niveis,
            "rotulos": rotulos,
        })
    return saida


_CAMPOS_PAPEL = {"descricao", "filtros", "objetos_ocultos",
                 "colunas_ocultas", "medidas_ocultas"}


def montar_seguranca(declarada, tabelas_publicadas: dict) -> list[dict]:
    """Valida papéis RLS/OLS declarados contra o publicado e gera o DAX.

    Retorna [{nome, descricao, filtros: [{tabela, coluna, expressao_dax}],
    objetos_ocultos: [...], medidas_ocultas: [...], avisos: [...]}].
    Referência quebrada é erro nomeado, nunca papel gerado pela metade.
    """
    if declarada is None:
        return []
    if not isinstance(declarada, dict):
        raise ValueError("seguranca: precisa ser um mapa com papeis.")
    extras = set(declarada) - {"papeis"}
    if extras:
        raise ValueError(
            f"seguranca: campo(s) desconhecido(s) {sorted(extras)}; use papeis.")
    papeis = declarada.get("papeis")
    if not isinstance(papeis, dict) or not papeis:
        raise ValueError("seguranca.papeis: declare ao menos um papel nomeado.")
    saida = []
    for nome, cfg in papeis.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"papel {nome}: precisa ser um mapa (descricao, filtros, ...).")
        extras = set(cfg) - _CAMPOS_PAPEL
        if extras:
            raise ValueError(
                f"papel {nome}: campo(s) desconhecido(s) {sorted(extras)}; "
                f"use {sorted(_CAMPOS_PAPEL)} (campo desconhecido não é ignorado em silêncio).")
        filtros = []
        for i, filtro in enumerate(cfg.get("filtros") or []):
            if not isinstance(filtro, dict):
                raise ValueError(f"papel {nome}, filtro {i}: precisa ser um mapa.")
            extras_f = set(filtro) - {"tabela", "coluna", "valores", "usuario"}
            if extras_f:
                raise ValueError(
                    f"papel {nome}, filtro {i}: campo(s) desconhecido(s) {sorted(extras_f)}; "
                    "use tabela, coluna, valores ou usuario.")
            tabela = str(filtro.get("tabela") or "").strip()
            coluna = str(filtro.get("coluna") or "").strip()
            meta = tabelas_publicadas.get(tabela)
            if meta is None or coluna not in (meta.get("colunas") or []):
                raise ValueError(
                    f"papel {nome}: filtro aponta para {tabela}.{coluna}, que não está "
                    "publicado na Gold. RLS sobre coluna inexistente não protege nada "
                    "e não passa em silêncio.")
            ref = _ref_dax(tabela, coluna)
            if filtro.get("usuario"):
                if filtro.get("valores"):
                    raise ValueError(
                        f"papel {nome}, filtro {tabela}.{coluna}: use valores OU "
                        "usuario: true, não os dois.")
                expressao = f"{ref} = USERPRINCIPALNAME()"
                descricao_filtro = "só as linhas em que a coluna é o e-mail de quem está logado"
            else:
                valores = filtro.get("valores")
                if not isinstance(valores, list) or not valores:
                    raise ValueError(
                        f"papel {nome}, filtro {tabela}.{coluna}: declare valores "
                        "(lista permitida) ou usuario: true.")
                if len(valores) == 1:
                    expressao = f"{ref} = {_literal_dax(valores[0])}"
                else:
                    expressao = f"{ref} IN {{{', '.join(_literal_dax(v) for v in valores)}}}"
                descricao_filtro = "só valores: " + ", ".join(str(v) for v in valores)
            filtros.append({"tabela": tabela, "coluna": coluna,
                            "expressao_dax": expressao,
                            "descricao": descricao_filtro})
        objetos = []
        for item in list(cfg.get("objetos_ocultos") or []) + list(cfg.get("colunas_ocultas") or []):
            item = str(item).strip()
            if "." in item:
                tabela, coluna = item.rsplit(".", 1)
                meta = tabelas_publicadas.get(tabela)
                if meta is None or coluna not in (meta.get("colunas") or []):
                    raise ValueError(
                        f"papel {nome}: objeto oculto {item!r} não está publicado na Gold.")
            elif item not in tabelas_publicadas:
                raise ValueError(
                    f"papel {nome}: objeto oculto {item!r} não é tabela publicada na Gold.")
            if item not in objetos:
                objetos.append(item)
        medidas = [str(m).strip() for m in (cfg.get("medidas_ocultas") or []) if str(m).strip()]
        avisos = []
        if medidas:
            avisos.append(
                "Medida oculta só protege se o nome for EXATAMENTE o do catálogo DAX "
                "e nenhuma medida visível a referenciar (quem vê o total e a outra "
                "parcela deduz a oculta por subtração). Confira nome a nome no "
                "dicionário DAX antes de publicar.")
        if not filtros and not objetos and not medidas:
            raise ValueError(
                f"papel {nome}: papel sem filtro, sem objeto oculto e sem medida "
                "oculta não restringe nada; declare a restrição ou apague o papel.")
        saida.append({
            "nome": str(nome),
            "descricao": str(cfg.get("descricao") or "").strip(),
            "filtros": filtros,
            "objetos_ocultos": objetos,
            "medidas_ocultas": medidas,
            "avisos": avisos,
        })
    return saida


def gerar_artefato_hierarquias_seguranca(nome_banco: str, gold_info: dict) -> str:
    """Markdown replicável: hierarquias + papéis RLS/OLS, ou a ausência declarada."""
    hierarquias = gold_info.get("hierarquias") or []
    papeis = gold_info.get("seguranca") or []
    linhas = [
        f"# Hierarquias e segurança (RLS/OLS) — {nome_banco}",
        "",
        "Gerado pela esteira SQL a partir do modelo publicado na Gold. "
        "Hierarquia e papel de segurança só existem dentro do Power BI "
        "publicado: Excel, HTML, painel e Parquet desta execução contêm "
        "TODOS os dados. Não distribua esses artefatos para quem um papel restringe.",
        "",
        "## Hierarquias de navegação (drill down/up)",
        "",
    ]
    if hierarquias:
        linhas += [
            "No Power BI Desktop: **Exibição de modelo** → botão direito na "
            "tabela → **Nova hierarquia** → renomeie → arraste as colunas na "
            "ordem abaixo (do geral ao detalhe). Hierarquia é ordem de "
            "navegação: não muda total nem cria nível que o dado não tem.",
            "",
        ]
        for h in hierarquias:
            niveis = " → ".join(f"`{h['tabela']}[{n}]`" for n in h["niveis"])
            desc = f" — {h['descricao']}" if h["descricao"] else ""
            linhas.append(f"- **{h['nome']}** (`{h['tabela']}`){desc}: {niveis}")
        linhas.append("")
    else:
        linhas += [
            "**Nenhuma hierarquia declarada neste projeto.** Quem montar o "
            "Power BI decide a navegação do zero; nada foi gerado em silêncio. "
            "Para declarar, em `config/bancos.yaml`, no banco:",
            "",
            "```yaml",
            "hierarquias:",
            "  calendario:",
            "    tabela: dim_calendario",
            "    niveis: [ano, trimestre, nome_mes, data]",
            "```",
            "",
        ]
    linhas += ["## Segurança de linha/coluna (RLS/OLS)", ""]
    if papeis:
        linhas += [
            "No Power BI Desktop: **Modelagem** → **Gerenciar funções** → "
            "**Criar** → nome do papel → selecione a tabela do filtro → cole "
            "a expressão DAX. Depois **Modelagem** → **Exibir como** para "
            "testar como o papel, e atribua pessoas/grupos ao papel no "
            "serviço do Power BI (Desktop não atribui).",
            "",
        ]
        for papel in papeis:
            desc = f" — {papel['descricao']}" if papel["descricao"] else ""
            linhas.append(f"### Papel `{papel['nome']}`{desc}")
            linhas.append("")
            for filtro in papel["filtros"]:
                linhas += [
                    f"- Filtro em `{filtro['tabela']}` ({filtro['descricao']}):",
                    "",
                    "```dax",
                    filtro["expressao_dax"],
                    "```",
                    "",
                ]
            if papel["objetos_ocultos"]:
                linhas += [
                    "- Objetos ocultos para este papel (OLS): "
                    + ", ".join(f"`{o}`" for o in papel["objetos_ocultos"])
                    + ". OLS não tem botão no Power BI Desktop: aplique com o "
                    "Tabular Editor (papel → Object Level Security → None nos "
                    "objetos acima) ou TMSL equivalente, e confira com "
                    "**Exibir como** antes de publicar.",
                    "",
                ]
            if papel["medidas_ocultas"]:
                linhas += [
                    "- Medidas ocultas para este papel: "
                    + ", ".join(f"`{m}`" for m in papel["medidas_ocultas"])
                    + " (mesma via do OLS: Tabular Editor/TMSL).",
                    "",
                ]
            for aviso in papel["avisos"]:
                linhas += [f"> ⚠ {aviso}", ""]
    else:
        linhas += [
            "**Nenhum papel de segurança (RLS/OLS) declarado neste projeto.** "
            "Quem tiver acesso ao relatório publicado vê todos os dados do "
            "modelo. Para declarar, em `config/bancos.yaml`, no banco:",
            "",
            "```yaml",
            "seguranca:",
            "  papeis:",
            "    gerente_sul:",
            "      descricao: \"Só clientes do Sul\"",
            "      filtros:",
            "        - {tabela: dim_clientes, coluna: uf, valores: [PR, SC, RS]}",
            "```",
            "",
        ]
    return "\n".join(linhas).rstrip() + "\n"
