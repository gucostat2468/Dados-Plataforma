"""Segurança de linha/coluna declarada (RLS/OLS) do modelo Power BI.

Antes, declarar ``seguranca:`` no projeto era ignorado em silêncio: nem
referência quebrada reprovava, nenhum papel era gerado e a pessoa achava
que o gerente do Sul só via o Sul — enquanto relatório, painel e modelo
publicados mostravam tudo para qualquer um com acesso aos arquivos.

Agora o declarado vira papel de verdade, só a partir da configuração
(anti-adivinhação: filtro que não foi declarado não é inventado):

.. code-block:: yaml

    seguranca:
      papeis:
        gerente_sul:
          descricao: "Só a região Sul"
          filtros:
            - {tabela: dim_loja, coluna: regiao, valores: [Sul]}
            - {tabela: dim_vendedor, coluna: email, usuario: true}
          objetos_ocultos: [fato_vendas.custo, dim_acesso]
          medidas_ocultas: ["Custo total", "Margem %"]

- ``filtros`` (RLS): uma expressão DAX por tabela do papel; ``valores``
  é a lista permitida e ``usuario: true`` compara a coluna com
  ``USERPRINCIPALNAME()`` (quem está logado no Power BI).
- RLS **dinâmico** (rodada 81): ``dinamico: {tabela_acesso,
  coluna_identidade, coluna_valor, identidade: usuario|grupo}`` — o
  mapa usuário/grupo → valores permitidos mora numa tabela publicada
  desconectada e a expressão DAX consulta esse mapa para quem está
  logado (``USERPRINCIPALNAME()``) ou para o grupo passado pelo app
  embutido (``CUSTOMDATA()``; o Power BI não expõe grupo do Entra ID
  em DAX). Quem não está no mapa vê **nada** (``sem_acesso: tudo`` é
  recusado: seria o vazamento clássico do papel dinâmico).
- ``colunas_ocultas`` (OLS/CLS): colunas que o papel não enxerga.
- ``objetos_ocultos`` (OLS por papel, rodada 86): tabela inteira
  (``dim_acesso``) ou coluna (``fato_vendas.custo``) que o papel não
  enxerga. **OLS é por papel, não por pessoa**: não existe coluna que
  some só para uma pessoa dentro do mesmo papel no Power BI — visão
  diferente pede papel diferente (atribua grupos) e linha diferente
  pede RLS (inclusive o dinâmico). Declarar ``ols_dinamico`` reprova
  nomeando esse limite, em vez de prometer o que o Power BI não faz.

- ``medidas_ocultas`` (segurança por medida, rodada 91): medida
  oficial do catálogo DAX que o papel não enxerga, pelo nome exato.
  Ocultar a medida não basta se uma medida **visível** a referencia
  (``[Lucro] = [Valor total] - [Custo total]``: quem vê Lucro e Valor
  deduz o Custo por subtração) — esse vazamento via total/DAX é
  avisado nomeando as duas medidas, e medida que não existe no
  catálogo avisa que não protege nada.

- Modelo composto/DirectQuery (rodada 96): tabela remota declarada
  em ``modelo.remotas`` também é objeto do papel — dá para ocultar a
  remota/coluna dela (``objetos_ocultos``), filtrar nela (RLS) e
  ocultar a medida de exemplo dela (``Linhas <remota>``/``Chaves
  <remota>``). Antes ela era "objeto inexistente" na validação e a
  coluna sensível da origem ficava visível para todo papel. Dois
  vazamentos são avisados nomeando o caso: medida de exemplo oculta
  com a tabela remota **visível** não protege nada (quem vê a tabela
  conta/agrega a coluna direto no visual, consultando a origem na
  hora) e filtro RLS só na remota **não se propaga** para o fato
  local (relação limitada) — o fato continua visível inteiro sem
  filtro local próprio. OLS/RLS também não fecha a origem: quem tem
  acesso direto ao banco de origem (ou à credencial fixa do
  DirectQuery) lê a tabela fora do Power BI.

Limite honesto, repetido no guia e no arquivo gerado: RLS/OLS só vale
DENTRO do Power BI publicado com os papéis configurados. Excel, HTML,
painel e Parquet gerados pela esteira contêm TODOS os dados — não
distribua esses artefatos para quem o papel restringe.
"""
from pathlib import Path

from motor_lake.dicionario_dax import (_col, _literal_numero_dax,
                                       _literal_texto_dax, _tab)


def papeis_declarados(projeto) -> dict:
    seguranca = (projeto or {}).get("seguranca")
    if not isinstance(seguranca, dict):
        return {}
    papeis = seguranca.get("papeis")
    return papeis if isinstance(papeis, dict) else {}


def _literal(valor) -> str:
    if isinstance(valor, bool):
        return "TRUE()" if valor else "FALSE()"
    if isinstance(valor, (int, float)):
        return _literal_numero_dax(valor)
    return _literal_texto_dax(str(valor))


def dinamico_declarado(filtro) -> dict | None:
    """Declaração ``dinamico`` de um filtro (ou None)."""
    if isinstance(filtro, dict) and isinstance(filtro.get("dinamico"), dict):
        return filtro["dinamico"]
    return None


def _expressao_filtro(filtro: dict) -> str:
    ref = f"{_tab(str(filtro['tabela']))}{_col(str(filtro['coluna']))}"
    dinamico = dinamico_declarado(filtro)
    if dinamico:
        acesso = str(dinamico.get("tabela_acesso") or "")
        identidade = str(dinamico.get("coluna_identidade") or "")
        valor = str(dinamico.get("coluna_valor") or "")
        funcao = ("CUSTOMDATA()"
                  if dinamico.get("identidade") == "grupo"
                  else "USERPRINCIPALNAME()")
        # mapa desconectado consultado para quem acessa: sem linha no
        # mapa, o IN é vazio e a pessoa vê nada (fail closed)
        return (f"{ref} IN SELECTCOLUMNS(FILTER({_tab(acesso)}, "
                f"{_tab(acesso)}{_col(identidade)} = {funcao}), "
                f"\"valor\", {_tab(acesso)}{_col(valor)})")
    if filtro.get("usuario"):
        return f"{ref} = USERPRINCIPALNAME()"
    valores = list(filtro.get("valores") or [])
    if len(valores) == 1:
        return f"{ref} = {_literal(valores[0])}"
    return f"{ref} IN {{{', '.join(_literal(v) for v in valores)}}}"


def montar_seguranca(nome, projeto, dims, fatos, calendario=None,
                     catalogo=None) -> dict:
    """Papéis declarados -> expressões DAX por tabela + avisos conferidos
    contra os dados publicados (valor digitado errado = papel que não vê
    nada, e isso precisa aparecer, não passar em silêncio)."""
    tabelas = {**(dims or {}), **(fatos or {})}
    if calendario is not None and len(calendario):
        tabelas["dim_calendario"] = calendario
    fatos_cfg = ((projeto or {}).get("modelo") or {}).get("fatos") or {}
    dims_ligadas = set()
    for fcfg in fatos_cfg.values():
        if isinstance(fcfg, dict):
            ligadas = fcfg.get("dimensoes") or []
            dims_ligadas |= set(ligadas if isinstance(ligadas, list) else [ligadas])
    # coluna oculta que medida oficial usa: quem não tem acesso à coluna
    # pode ver erro na medida — avisa nomeando as medidas
    refs_medidas = {}
    if catalogo:
        from motor_lake.dicionario_dax import referencias
        for medida in catalogo.get("medidas", []):
            if medida.get("status") != "oficial":
                continue
            for tabela, coluna in referencias({"medidas": [medida]}):
                refs_medidas.setdefault((tabela, coluna), []).append(medida["nome"])

    # remotas declaradas (modelo composto): objeto do papel como
    # qualquer tabela do modelo, com as medidas de exemplo geradas
    from motor_lake.modelo_composto import (montar_composto,
                                            remotas_declaradas)
    remotas = remotas_declaradas(projeto)
    exemplos_remotas = {}
    if remotas:
        composto_seg = montar_composto(nome, projeto, dims, fatos,
                                       calendario)
        for tab_rm in composto_seg["tabelas"]:
            for exemplo_rm in tab_rm["dax_exemplos"]:
                exemplos_remotas[exemplo_rm["nome"]] = {
                    "nome": exemplo_rm["nome"], "status": "oficial",
                    "tabela": tab_rm["nome"],
                    "dax": f"{exemplo_rm['nome']} = "
                           f"{exemplo_rm['dax']}",
                    "remota": True}

    papeis = []
    for nome_papel, papel in papeis_declarados(projeto).items():
        papel = papel if isinstance(papel, dict) else {}
        avisos = []
        por_tabela: dict[str, list[str]] = {}
        dinamicos = []
        filtros = papel.get("filtros") if isinstance(papel.get("filtros"), list) else []
        for filtro in filtros:
            if not isinstance(filtro, dict) or not filtro.get("tabela") \
                    or not filtro.get("coluna"):
                continue
            tabela, coluna = str(filtro["tabela"]), str(filtro["coluna"])
            por_tabela.setdefault(tabela, []).append(_expressao_filtro(filtro))
            if tabela in remotas:
                avisos.append(
                    f"o filtro RLS em '{tabela}' (tabela remota/"
                    "DirectQuery) não se propaga para o fato local: "
                    "a relação entre remota e local é limitada e o "
                    "fato continua visível inteiro para este papel "
                    "sem um filtro local próprio — filtrar só a "
                    "remota não restringe a venda local")
            if tabela in (dims or {}) and dims_ligadas and tabela not in dims_ligadas:
                avisos.append(
                    f"o filtro em '{tabela}' não se propaga: a dimensão não "
                    "está ligada a nenhum fato (declare em "
                    "modelo.fatos.<fato>.dimensoes)")
            dinamico = dinamico_declarado(filtro)
            if dinamico:
                acesso = str(dinamico.get("tabela_acesso") or "")
                col_id = str(dinamico.get("coluna_identidade") or "")
                col_valor = str(dinamico.get("coluna_valor") or "")
                identidade = ("grupo"
                              if dinamico.get("identidade") == "grupo"
                              else "usuario")
                dinamicos.append({
                    "tabela": tabela, "coluna": coluna,
                    "tabela_acesso": acesso,
                    "coluna_identidade": col_id,
                    "coluna_valor": col_valor,
                    "identidade": identidade})
                df_acesso = tabelas.get(acesso)
                if df_acesso is not None and col_id in \
                        getattr(df_acesso, "columns", []) and \
                        col_valor in getattr(df_acesso, "columns", []):
                    # a linha -1 (Não informado) da dimensão não é
                    # acesso de ninguém
                    mapa = df_acesso.dropna(subset=[col_id, col_valor])
                    if "sk_" + acesso[4:] in mapa.columns \
                            if acesso.startswith("dim_") else False:
                        mapa = mapa[mapa["sk_" + acesso[4:]] != -1]
                    if not len(mapa):
                        avisos.append(
                            f"o mapa de acesso '{acesso}' está vazio "
                            "nesta foto: quem tiver este papel não vê "
                            "nenhuma linha (sem linha no mapa, o RLS "
                            "dinâmico fecha, não abre)")
                    else:
                        if identidade == "usuario" and not any(
                                "@" in str(v)
                                for v in mapa[col_id].unique()):
                            avisos.append(
                                f"'{acesso}.{col_id}' não parece guardar "
                                "o e-mail/login de quem acessa (nenhum "
                                "valor com '@'): USERPRINCIPALNAME() "
                                "pode não casar com ninguém e o papel "
                                "não vê nada")
                        df_alvo = tabelas.get(tabela)
                        if df_alvo is not None and coluna in \
                                getattr(df_alvo, "columns", []):
                            existentes_alvo = {
                                str(v) for v in
                                df_alvo[coluna].dropna().unique()}
                            fora = sorted({
                                str(v) for v in mapa[col_valor].unique()
                            } - existentes_alvo)
                            if fora:
                                avisos.append(
                                    f"o mapa '{acesso}.{col_valor}' tem "
                                    f"{len(fora)} valor(es) que não "
                                    f"existem em '{tabela}.{coluna}' "
                                    f"({', '.join(fora[:3])}"
                                    f"{'...' if len(fora) > 3 else ''}): "
                                    "grafia diferente? Essas linhas do "
                                    "mapa não liberam nada")
                continue
            df = tabelas.get(tabela)
            if df is None or coluna not in getattr(df, "columns", []):
                continue
            existentes = {str(v) for v in df[coluna].dropna().unique()}
            if filtro.get("usuario"):
                if existentes and not any("@" in v for v in existentes):
                    avisos.append(
                        f"'{tabela}.{coluna}' não parece guardar o e-mail/"
                        "login de quem acessa (nenhum valor com '@'): o "
                        "filtro por usuário pode não casar com ninguém")
            else:
                for valor in filtro.get("valores") or []:
                    if isinstance(valor, str) and "@" in valor:
                        # e-mail de pessoa no filtro vai para o arquivo de
                        # segurança e para o Git; usuario:true resolve sem
                        # nomear ninguém
                        avisos.append(
                            f"o filtro '{tabela}.{coluna}' nomeia uma pessoa "
                            f"({valor}): o valor vai para o arquivo de "
                            "segurança; prefira usuario: true (compara com "
                            "quem está logado, sem nomear ninguém)")
                    if str(valor) not in existentes:
                        avisos.append(
                            f"valor {valor!r} do filtro '{tabela}.{coluna}' "
                            "não existe nos dados publicados — grafia "
                            "diferente? Quem tiver este papel não vê essas "
                            "linhas")
        if not filtros:
            avisos.append("papel sem filtro de linha: quem tiver este papel "
                          "vê TODAS as linhas (só as colunas ocultas, se "
                          "houver, ficam fora)")
        ocultas = [str(c) for c in papel.get("colunas_ocultas") or []]
        tabelas_ocultas = []
        for objeto in papel.get("objetos_ocultos") or []:
            texto_objeto = str(objeto)
            if "." in texto_objeto:
                if texto_objeto not in ocultas:
                    ocultas.append(texto_objeto)
            elif texto_objeto not in tabelas_ocultas:
                tabelas_ocultas.append(texto_objeto)
        for tabela_oculta in tabelas_ocultas:
            medidas_tab = sorted({
                medida for (tab, _coluna), nomes in refs_medidas.items()
                if tab == tabela_oculta for medida in nomes})
            if medidas_tab:
                avisos.append(
                    f"a tabela oculta '{tabela_oculta}' é usada por "
                    f"medida(s) oficial(is) "
                    f"({', '.join(medidas_tab[:3])}"
                    f"{'...' if len(medidas_tab) > 3 else ''}): quem "
                    "não enxerga a tabela pode ver erro nessas "
                    "medidas — revise se a medida deve existir para "
                    "este papel")
        for oculta in ocultas:
            tabela, _, coluna = oculta.partition(".")
            medidas = refs_medidas.get((tabela, coluna)) or []
            if medidas:
                avisos.append(
                    f"a coluna oculta '{oculta}' é usada por medida(s) "
                    f"oficial(is) ({', '.join(medidas[:3])}"
                    f"{'...' if len(medidas) > 3 else ''}): quem não tem "
                    "acesso à coluna pode ver erro nessas medidas — "
                    "revise se a medida deve existir para este papel")
        medidas_ocultas = [str(m).strip()
                           for m in papel.get("medidas_ocultas") or []
                           if str(m).strip()]
        if medidas_ocultas and (catalogo or exemplos_remotas):
            import re as _re
            oficiais = {m["nome"]: m
                        for m in (catalogo or {}).get("medidas", [])
                        if m.get("status") == "oficial"}
            oficiais.update(exemplos_remotas)
            ocultas_set = set(medidas_ocultas)
            for nome_med in medidas_ocultas:
                if nome_med not in oficiais:
                    avisos.append(
                        f"a medida oculta '{nome_med}' não existe no "
                        "catálogo DAX oficial desta foto — ocultar "
                        "medida inexistente não protege nada; confira "
                        "o nome exato no dicionário DAX")
                elif oficiais[nome_med].get("tabela") in tabelas_ocultas:
                    avisos.append(
                        f"a medida oculta '{nome_med}' mora na tabela "
                        f"oculta '{oficiais[nome_med]['tabela']}' — "
                        "redundância que esconde erro de declaração; "
                        "tire um dos dois")
            for nome_med, medida in oficiais.items():
                if nome_med in ocultas_set:
                    continue
                dax = str(medida.get("dax") or "")
                for oculta_med in medidas_ocultas:
                    if _re.search(r"\[" + _re.escape(oculta_med)
                                  + r"\]", dax):
                        avisos.append(
                            f"vazamento via total/DAX: a medida "
                            f"visível '{nome_med}' referencia a "
                            f"oculta '{oculta_med}' — quem vê "
                            f"'{nome_med}' (e as outras parcelas) "
                            f"deduz '{oculta_med}' por conta; oculte "
                            f"'{nome_med}' também ou tire a parcela "
                            "da conta para este papel")
            for nome_med in medidas_ocultas:
                medida_rm = exemplos_remotas.get(nome_med)
                if medida_rm and medida_rm["tabela"] \
                        not in tabelas_ocultas:
                    avisos.append(
                        f"vazamento via DirectQuery: a medida "
                        f"oculta '{nome_med}' é de exemplo da "
                        f"tabela remota '{medida_rm['tabela']}', que "
                        "continua visível para este papel — quem vê "
                        "a tabela conta e agrega as colunas dela "
                        "direto no visual, consultando a origem na "
                        "hora; oculte a tabela/coluna remota "
                        "(objetos_ocultos), não só a medida")
            if oficiais and ocultas_set >= set(oficiais):
                avisos.append(
                    "o papel esconde todas as medidas oficiais do "
                    "catálogo e fica sem número visível — provável "
                    "erro de declaração")
        ocultos_remotos = sorted(
            {t for t in tabelas_ocultas if t in remotas}
            | {o.partition(".")[0] for o in ocultas
               if o.partition(".")[0] in remotas})
        if ocultos_remotos:
            avisos.append(
                "objeto oculto da tabela remota "
                + ", ".join(f"'{t}'" for t in ocultos_remotos)
                + " só vale dentro do Power BI: quem tem acesso "
                "direto ao banco de origem (ou à credencial fixa "
                "do DirectQuery) lê a tabela fora do papel — "
                "feche também o acesso na origem")
        papeis.append({
            "nome": str(nome_papel),
            "descricao": str(papel.get("descricao") or ""),
            "filtros_dax": {tabela: " && ".join(exprs)
                            for tabela, exprs in por_tabela.items()},
            "colunas_ocultas": ocultas,
            "tabelas_ocultas": tabelas_ocultas,
            "medidas_ocultas": medidas_ocultas,
            "dinamicos": dinamicos,
            "avisos": avisos,
        })
    return {"projeto": nome, "papeis": papeis}


def renderizar_md(seguranca: dict) -> str:
    linhas = [
        f"# Segurança de linha/coluna (RLS/OLS) — {seguranca['projeto']}",
        "",
        "> **Atenção:** estes papéis só valem dentro do Power BI publicado,",
        "> depois de criados e atribuídos às pessoas/grupos. Os arquivos",
        "> gerados pela esteira (Excel, HTML, painel e Parquet do modelo)",
        "> contêm **todos os dados, sem filtro de papel** — não distribua",
        "> esses artefatos para quem um papel restringe.",
        "",
        "## Como aplicar no Power BI",
        "",
        "1. **Modelagem → Gerenciar funções → Criar**: um papel por nome abaixo.",
        "2. Em cada papel, selecione a tabela e cole a expressão DAX dela.",
        "3. Objeto oculto (OLS): na **Exibição de modelo**, selecione a",
        "   tabela ou a coluna, painel **Propriedades → Segurança →",
        "   Ocultar para** o papel (requer modelo publicado; no Desktop,",
        "   confira com **Exibir como**). **OLS é por papel, não por",
        "   pessoa**: não existe coluna que some só para uma pessoa",
        "   dentro do mesmo papel — visão diferente pede papel diferente",
        "   (atribua grupos aos papéis) e linha diferente pede RLS.",
        "4. Publique e atribua pessoas/grupos aos papéis no serviço",
        "   (**Configurações do modelo semântico → Segurança de nível de linha**).",
        "5. Teste com **Modelagem → Exibir como** antes de liberar.",
        "",
    ]
    for papel in seguranca["papeis"]:
        linhas += [f"## Papel `{papel['nome']}`", ""]
        if papel["descricao"]:
            linhas += [papel["descricao"], ""]
        if papel["filtros_dax"]:
            linhas += ["Filtro de linha (RLS), uma expressão por tabela:", ""]
            for tabela, expressao in papel["filtros_dax"].items():
                linhas += [f"- Tabela `{tabela}`:", "", "  ```dax",
                           f"  {expressao}", "  ```", ""]
        else:
            linhas += ["Sem filtro de linha: vê todas as linhas.", ""]
        for dinamico in papel.get("dinamicos") or []:
            funcao = ("CUSTOMDATA() — o grupo que o aplicativo "
                      "embutido passa; o Power BI não expõe o grupo "
                      "do Entra ID em DAX, então grupo aqui só vale "
                      "com app embutido passando o nome do grupo"
                      if dinamico["identidade"] == "grupo" else
                      "USERPRINCIPALNAME() — o e-mail/login de quem "
                      "está acessando")
            linhas += [
                f"RLS dinâmico em `{dinamico['tabela']}`"
                f"[{dinamico['coluna']}]: o mapa é a tabela "
                f"`{dinamico['tabela_acesso']}` "
                f"(`{dinamico['coluna_identidade']}` → "
                f"`{dinamico['coluna_valor']}`), consultado com "
                f"{funcao}.",
                "",
                f"- Deixe `{dinamico['tabela_acesso']}` **sem "
                "relacionamento** com as outras tabelas e **oculta** "
                "no modelo (Exibição de modelo → Ocultar): o mapa "
                "nomeia quem acessa o quê.",
                "- Quem não tem linha no mapa **não vê nenhuma "
                "linha** (fecha, não abre). Uma pessoa pode ter "
                "várias linhas (vários valores liberados).",
                "- O mapa publicado nos artefatos (Parquet/Excel) "
                "contém as identidades de acesso: não distribua "
                "esses arquivos para quem o papel restringe.",
                ""]
        if papel.get("tabelas_ocultas"):
            linhas += ["Tabelas ocultas para este papel (OLS):", ""]
            linhas += [f"- `{tabela}`"
                       for tabela in papel["tabelas_ocultas"]]
            linhas += [""]
        if papel["colunas_ocultas"]:
            linhas += ["Colunas ocultas para este papel (OLS):", ""]
            linhas += [f"- `{oculta}`" for oculta in papel["colunas_ocultas"]]
            linhas += [""]
        if papel.get("medidas_ocultas"):
            linhas += ["Medidas ocultas para este papel "
                       "(segurança por medida):", ""]
            linhas += [f"- `[{medida}]`"
                       for medida in papel["medidas_ocultas"]]
            linhas += [""]
        for aviso in papel["avisos"]:
            linhas += [f"> ⚠ {aviso}", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_seguranca(seguranca: dict, pasta, nome):
    """Arquivo do projeto; sem papel declarado, nenhum arquivo (nada de
    prometer segurança que não foi declarada)."""
    if not seguranca.get("papeis"):
        return None
    caminho = Path(pasta) / f"{nome}_seguranca_rls.md"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(renderizar_md(seguranca), encoding="utf-8")
    return caminho
