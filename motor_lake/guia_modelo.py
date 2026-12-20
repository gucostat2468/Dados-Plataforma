"""Gera o guia Markdown (<projeto>_guia_power_bi.md) para montar o Star Schema no Power BI."""
from pathlib import Path

from motor_lake import config as cfg
from motor_lake.agregacoes import (agregacoes_declaradas,
                                   escrever_agregacoes, montar_agregacoes)
from motor_lake.dicionario_dax import escrever_dicionario, montar_catalogo
from motor_lake.grupos_calculo import (escrever_grupos_parametros,
                                       grupos_declarados,
                                       montar_grupos_parametros,
                                       parametros_declarados)
from motor_lake.incremental_refresh import (escrever_incremental,
                                            incremental_declarado,
                                            montar_incremental)
from motor_lake.modelo_composto import (escrever_composto, montar_composto,
                                        remotas_declaradas)
from motor_lake.perspectivas import (escrever_perspectivas,
                                     montar_perspectivas,
                                     pastas_declaradas,
                                     perspectivas_declaradas)
from motor_lake.seguranca_modelo import (escrever_seguranca,
                                         montar_seguranca, papeis_declarados)


def gerar_guia(nome, projeto, dims, fatos, calendario, relatorios, pasta_gold_final, caminho_md, pontes=None):
    linhas = [
        f"# Guia Power BI — {nome}",
        "",
        f"Pasta do modelo Parquet: `{pasta_gold_final / 'modelo'}`",
        "",
        "## Tabelas do Modelo",
    ]
    for nf, df in fatos.items():
        linhas.append(f"- **Fato `{nf}`**: {len(df):,} linhas".replace(",", "."))
    for nd, df in dims.items():
        linhas.append(f"- **Dimensão `{nd}`**: {max(0, len(df)-1):,} linhas (+ linha `-1` Não informado)".replace(",", "."))
    pontes = pontes or {}
    pontes_cfg = (projeto.get("modelo") or {}).get("pontes") or {}
    for np_, df in pontes.items():
        pcfg = pontes_cfg.get(np_) or {}
        linhas.append(
            f"- **Ponte M:N `{np_}`**: {len(df):,} linhas ligando "
            f"`{pcfg.get('fato')}` a `{pcfg.get('dimensao')}`"
            + (f", peso de alocação `{pcfg['peso']}`"
               if pcfg.get("peso") else ", sem peso")
            + " (órfã cai no `-1` da dimensão, contada)".replace(
                ",", "."))
    if len(calendario):
        # só manda marcar como Tabela de Datas com continuidade
        # comprovada: amplitude > 40 anos sai com buracos e o Power
        # BI recusaria a marcação
        from motor_lake.star_schema_html import _info_calendario
        info_cal = _info_calendario(calendario)
        dias_fmt = f"{len(calendario):,}".replace(",", ".")
        linhas.append(
            f"- **Calendário `dim_calendario`**: {dias_fmt} dias "
            + ("(marcar como Tabela de Datas)"
               if info_cal["marcar"] else
               f"(**não** marcar como Tabela de Datas: "
               f"{info_cal['motivo']})"))

    linhas += ["", "## Relacionamentos (1 : N, direção única)"]
    fatos_cfg = (projeto.get("modelo") or {}).get("fatos") or {}
    for nf, fcfg in fatos_cfg.items():
        for nd in cfg._lista(fcfg.get("dimensoes")):
            if nd in dims:
                sk = dims[nd].columns[0]
                linhas.append(f"- `{nd}[{sk}]` (1) → (*) `{nf}[{sk}]`")
        if fcfg.get("data") and len(calendario):
            linhas.append(f"- `dim_calendario[data]` (1) → (*) `{nf}[data]` (ativa)")
        for papel in cfg._lista(fcfg.get("datas_papel")):
            if len(calendario):
                linhas.append(f"- `dim_calendario[data]` (1) → (*) `{nf}[{papel}]` "
                              "(INATIVA, linha tracejada — ativada na medida com USERELATIONSHIP)")
        ja_ligadas = {nd for nd in cfg._lista(fcfg.get("dimensoes"))
                      if nd in dims}
        for entrada in cfg._lista(fcfg.get("papeis_dimensao")):
            if not isinstance(entrada, dict):
                continue
            nd, papel = entrada.get("dimensao"), entrada.get("papel")
            if nd not in dims or not papel:
                linhas.append(
                    f"- Papel `{papel}` de `{nd}` em `{nf}`: dimensão "
                    "não publicada — relação NÃO criada (registrado, "
                    "não some em silêncio)")
                continue
            sk_dim = dims[nd].columns[0]
            ativa = nd not in ja_ligadas
            ja_ligadas.add(nd)
            linhas.append(
                f"- `{nd}[{sk_dim}]` (1) → (*) "
                f"`{nf}[{sk_dim}_{papel}]` (papel de dimensão "
                f"`{papel}`"
                + (", ATIVA — única ligação com esta dimensão)"
                   if ativa else
                   ", INATIVA, linha tracejada — só uma relação por "
                   "par fato-dimensão pode ficar ativa; a medida "
                   "oficial ativa com USERELATIONSHIP)"))
    for np_, pcfg in pontes_cfg.items():
        pcfg = pcfg if isinstance(pcfg, dict) else {}
        nf_p, nd_p = pcfg.get("fato"), pcfg.get("dimensao")
        if np_ not in pontes:
            linhas.append(
                f"- Ponte M:N `{np_}` ({nf_p} × {nd_p}): tabela não "
                "publicada — relações NÃO criadas (registrado, não "
                "some em silêncio)")
            continue
        grao_p = cfg._lista((fatos_cfg.get(nf_p) or {}).get("grao"))
        sk_p = dims[nd_p].columns[0] if nd_p in dims else "sk"
        orfas_p = int((pontes[np_][sk_p] == -1).sum()) \
            if sk_p in pontes[np_] else 0
        linhas.append(
            f"- `{nf_p}[{' + '.join(grao_p)}]` (1) → (*) "
            f"`{np_}[{' + '.join(grao_p)}]` e `{nd_p}[{sk_p}]` (1) "
            f"→ (*) `{np_}[{sk_p}]` (ponte M:N, direção única nos "
            "dois lados; nunca bidirecional — o recorte do fato "
            "pela dimensão é pela medida oficial da ponte no "
            "dicionário DAX"
            + (f", ponderada pelo peso `{pcfg['peso']}`"
               if pcfg.get("peso") else ", via TREATAS")
            + f"; {orfas_p} linha(s) da ponte órfã(s) no `-1`)")
    analise_cfg = projeto.get("analise") or {}
    for bi in analise_cfg.get("bidirecionais") or []:
        if isinstance(bi, dict):
            linhas.append(f"- Bidirecional declarado `{bi.get('dimensao')}` ↔ `{bi.get('fato')}`: "
                          "NÃO mude a direção no modelo; a medida usa CROSSFILTER(..., BOTH)")
    for tr in analise_cfg.get("treatas") or []:
        if isinstance(tr, dict):
            linhas.append(f"- TREATAS declarado: `{tr.get('dimensao')}[{tr.get('coluna_dimensao')}]` "
                          f"filtra `{tr.get('fato')}[{tr.get('coluna_fato')}]` sem relacionamento")

    # dicionário DAX completo do projeto (.md para ler, .dax para colar)
    catalogo = montar_catalogo(nome, projeto, dims, fatos, calendario, pontes=pontes)
    # segurança de linha/coluna declarada: papel gerado + aviso de que os
    # artefatos da esteira NÃO são filtrados por papel (vazamento clássico:
    # achar que o Excel/HTML também respeita o RLS)
    if papeis_declarados(projeto):
        seguranca = montar_seguranca(nome, projeto, dims, fatos, calendario,
                                     catalogo=catalogo)
        arquivo_seg = escrever_seguranca(seguranca, Path(caminho_md).parent, nome)
        linhas += ["", "## Segurança de linha/coluna (RLS/OLS)", "",
                   f"{len(seguranca['papeis'])} papel(is) declarado(s): "
                   + ", ".join(f"`{p['nome']}`" for p in seguranca["papeis"])
                   + f". Expressões e passo a passo em `{arquivo_seg.name}`.",
                   "",
                   "> ⚠ Os papéis só valem dentro do Power BI publicado. "
                   "Excel, HTML, painel e Parquet gerados aqui contêm "
                   "**todos os dados, sem filtro de papel** — não distribua "
                   "esses arquivos para quem um papel restringe."]
        for papel in seguranca["papeis"]:
            for dinamico in papel.get("dinamicos") or []:
                linhas.append(
                    f"- Papel `{papel['nome']}` é **dinâmico**: o mapa "
                    f"`{dinamico['tabela_acesso']}` "
                    f"(`{dinamico['coluna_identidade']}` → "
                    f"`{dinamico['coluna_valor']}`) decide o que cada "
                    f"{'grupo' if dinamico['identidade'] == 'grupo' else 'usuário'} "
                    "vê; deixe o mapa sem relacionamento e oculto no "
                    "modelo, e quem não está no mapa não vê nenhuma "
                    "linha.")
            objetos_papel = (papel.get("tabelas_ocultas") or []) + \
                (papel.get("colunas_ocultas") or [])
            if objetos_papel:
                linhas.append(
                    f"- Papel `{papel['nome']}` tem objetos ocultos "
                    f"(OLS por papel): "
                    + ", ".join(f"`{o}`" for o in objetos_papel)
                    + ". OLS é por papel, não por pessoa: dentro do "
                    "mesmo papel todo mundo enxerga os mesmos objetos.")
            if papel.get("medidas_ocultas"):
                linhas.append(
                    f"- Papel `{papel['nome']}` tem medidas ocultas "
                    "(segurança por medida): "
                    + ", ".join(f"`[{m}]`"
                                for m in papel["medidas_ocultas"])
                    + ". Medida visível que referencia a oculta vaza "
                    "a parcela por conta — os avisos nomeiam esses "
                    "casos.")
            linhas += [f"- ⚠ Papel `{papel['nome']}`: {aviso}"
                       for aviso in papel["avisos"]]
    # modelo composto/DirectQuery declarado: a remota não está nos
    # artefatos nem nas medidas oficiais — guia nomeia o limite em
    # linguagem simples em vez de deixar a pessoa achar que está tudo
    # dentro do Parquet
    if remotas_declaradas(projeto):
        composto = montar_composto(nome, projeto, dims, fatos, calendario)
        arquivo_comp = escrever_composto(composto, Path(caminho_md).parent,
                                         nome)
        linhas += ["", "## Modelo composto / DirectQuery (tabela remota)", ""]
        for tab in composto["tabelas"]:
            linhas.append(
                f"- **Remota `{tab['nome']}`** (modo {tab['modo']}, origem "
                f"{tab['origem'] or 'não descrita'}, tabela "
                f"`{tab['tabela_origem']}`): conecte no Power BI e ligue "
                + (", ".join(
                    f"`{tab['nome']}[{r['coluna_remota']}]` (1) → (*) "
                    f"`{r['tabela_local']}[{r['coluna_local']}]`"
                    for r in tab["relacionamentos"])
                   or "sem relacionamento declarado (entra solta)")
                + ".")
            linhas += [f"  - ⚠ {aviso}" for aviso in tab["avisos"]]
        if papeis_declarados(projeto):
            linhas += ["",
                       "> ⚠ Segurança no modelo composto: papel pode "
                       "ocultar a tabela/coluna remota e a medida de "
                       "exemplo dela, mas medida oculta com a remota "
                       "**visível** não protege nada (quem vê a tabela "
                       "agrega a coluna direto, consultando a origem "
                       "na hora) e filtro RLS só na remota **não se "
                       "propaga** para o fato local (relação "
                       "limitada). Os avisos por papel estão na seção "
                       "de segurança acima e no arquivo de papéis."]
        linhas += ["",
                   f"Passo a passo e medidas de exemplo em "
                   f"`{arquivo_comp.name}`.",
                   "",
                   "> ⚠ A tabela remota **não está** no Parquet, Excel, "
                   "HTML nem painel, e as medidas DAX oficiais abaixo não "
                   "a usam. No DirectQuery cada clique consulta o banco "
                   "de origem na hora (lento/fora do ar = relatório "
                   "lento/erro), a relação com tabela local é limitada "
                   "(filtro não propaga como numa relação comum) e há "
                   "teto de 1 milhão de linhas por consulta do Power BI."]
    # incremental refresh/hybrid declarado: janela conferida contra os
    # dados e limite nomeado — correção antiga fora da janela não entra
    # e histórico além do arquivo sai do modelo, em linguagem simples
    if incremental_declarado(projeto):
        incremental = montar_incremental(nome, projeto, fatos)
        arquivo_inc = escrever_incremental(incremental,
                                           Path(caminho_md).parent, nome)
        linhas += ["", "## Incremental refresh / hybrid table", ""]
        for tab in incremental["tabelas"]:
            linhas.append(
                f"- **Fato `{tab['fato']}`** (coluna `{tab['coluna_data']}`): "
                f"arquivar {tab['arquivar'].get('quantidade')} "
                f"{tab['arquivar'].get('unidade')}, atualizar "
                f"{tab['atualizar'].get('quantidade')} "
                f"{tab['atualizar'].get('unidade')}"
                + (", hybrid (tempo real DirectQuery)" if tab["hibrido"]
                   else "")
                + (f", ~{tab['particoes_estimadas']} partições estimadas"
                   if tab["particoes_estimadas"] else "") + ".")
            linhas += [f"  - ⚠ {aviso}" for aviso in tab["avisos"]]
        linhas += ["",
                   f"Parâmetros RangeStart/RangeEnd, expressão M e passo "
                   f"a passo em `{arquivo_inc.name}`.",
                   "",
                   "> ⚠ O incremental só vale no Power BI publicado "
                   "(Service); Parquet, Excel, HTML e painel continuam "
                   "foto completa e as medidas DAX oficiais não mudam. "
                   "Correção em linha mais antiga que a janela de "
                   "atualização **não entra**, e linha mais velha que a "
                   "janela de arquivo **sai do modelo**. Hybrid exige "
                   "capacidade Premium/PPU."]
    # aggregation table/dual declarada: resumo conferido contra fato e
    # dimensões, com o tamanho real nesta foto — e o aviso de que quem
    # usa o resumo é o Power BI, não uma medida manual (contaria 2x)
    if agregacoes_declaradas(projeto):
        agregacoes = montar_agregacoes(nome, projeto, dims, fatos,
                                       calendario)
        arquivo_agg = escrever_agregacoes(agregacoes,
                                          Path(caminho_md).parent, nome)
        linhas += ["", "## Aggregation table / dual (resumo pré-somado)",
                   ""]
        for tab in agregacoes["tabelas"]:
            linhas.append(
                f"- **Agregação `{tab['nome']}`** (modo {tab['modo']}, "
                f"resume `{tab['fato']}` por "
                + ", ".join(f"`{g}`" for g in tab["granularidade"])
                + "; medidas "
                + ", ".join(f"`{c}` ({a})"
                            for c, a in tab["medidas"].items())
                + (f"; nesta foto {tab['linhas_agg']:,} linhas de "
                   f"resumo para {tab['linhas_fato']:,} do fato"
                   .replace(",", ".")
                   if tab["linhas_agg"] is not None else "")
                + ").")
            linhas += [f"  - ⚠ {aviso}" for aviso in tab["avisos"]]
        linhas += ["",
                   f"Passo a passo e mapeamento em `{arquivo_agg.name}`.",
                   "",
                   "> ⚠ A agregação **não é uma tabela nova no lake** e "
                   "as medidas DAX oficiais abaixo não mudam: quem usa "
                   "o resumo é o Power BI, sozinho, só na granularidade "
                   "declarada (fora dela volta ao fato inteiro, correto "
                   "e mais lento). Não some a tabela de agregação numa "
                   "medida manual junto com a oficial — contaria duas "
                   "vezes. Dual pode mostrar dado de minutos atrás."]
    # calculation groups/field parameters declarados: receita sobre a
    # medida escolhida e seletor de campo, só no Power BI — precedência
    # manda na ordem e parâmetro não é filtro
    if grupos_declarados(projeto) or parametros_declarados(projeto):
        estrutura_gc = montar_grupos_parametros(nome, projeto)
        arquivo_gc = escrever_grupos_parametros(
            estrutura_gc, Path(caminho_md).parent, nome)
        linhas += ["", "## Grupos de cálculo e parâmetros de campo", ""]
        for grupo in estrutura_gc["grupos"]:
            linhas.append(
                f"- **Grupo `{grupo['nome']}`** (precedência "
                f"{grupo['precedencia']}): itens "
                + ", ".join(f"`{i['nome']}`" for i in grupo["itens"])
                + ".")
        for parametro in estrutura_gc["parametros"]:
            linhas.append(
                f"- **Parâmetro `{parametro['nome']}`**: troca entre "
                + ", ".join(f"`{c['campo']}` ({c['rotulo']})"
                            for c in parametro["campos"]) + ".")
        linhas += ["",
                   f"Expressões DAX e passo a passo em "
                   f"`{arquivo_gc.name}`.",
                   "",
                   "> ⚠ Grupo de cálculo e parâmetro de campo só "
                   "existem no Power BI publicado: Parquet, Excel, "
                   "HTML, painel e as medidas DAX oficiais abaixo não "
                   "mudam. O grupo é aplicado por cima da medida "
                   "escolhida (`SELECTEDMEASURE()`); com dois grupos "
                   "ativos, o de **precedência maior é aplicado "
                   "primeiro**. Parâmetro de campo troca o campo do "
                   "visual (eixo/legenda) — **não é filtro**."]
    # perspectivas/pastas de exibição declaradas: organização de
    # tela conferida — perspectiva não é segurança e oculto continua
    # no modelo, em linguagem simples
    if perspectivas_declaradas(projeto) or pastas_declaradas(projeto):
        estrutura_pv = montar_perspectivas(nome, projeto,
                                           fatos_cfg=fatos_cfg)
        arquivo_pv = escrever_perspectivas(
            estrutura_pv, Path(caminho_md).parent, nome)
        linhas += ["", "## Perspectivas e pastas de exibição", ""]
        for perspectiva in estrutura_pv["perspectivas"]:
            linhas.append(
                f"- **Perspectiva `{perspectiva['nome']}`**: "
                + ", ".join(
                    f"`{o['tabela']}`"
                    + (f" ({', '.join(o['colunas'])})"
                       if o["colunas"] else "")
                    for o in perspectiva["objetos"]) + ".")
            if perspectiva.get("medidas"):
                linhas.append(
                    "  - Medidas da perspectiva (só estas): "
                    + ", ".join(f"`[{m}]`"
                                for m in perspectiva["medidas"])
                    + ".")
            linhas += [f"  - ⚠ {aviso}"
                       for aviso in perspectiva["avisos"]]
        for pasta_pv in estrutura_pv["pastas"]:
            ocultas = [i["coluna"] for i in pasta_pv["itens"]
                       if i["oculta"]]
            linhas.append(
                f"- **Pastas de `{pasta_pv['tabela']}`**: "
                + ", ".join(
                    f"`{i['coluna']}`"
                    + (f" em `{i['pasta']}`" if i["pasta"] else "")
                    + (f" (ordem {i['ordem']})"
                       if i["ordem"] is not None else "")
                    for i in pasta_pv["itens"] if not i["oculta"])
                + (f"; ocultas: {', '.join(ocultas)}"
                   if ocultas else "") + ".")
        linhas += ["",
                   f"Passo a passo em `{arquivo_pv.name}`.",
                   "",
                   "> ⚠ Perspectiva e pasta só organizam o painel de "
                   "campos do Power BI publicado: Parquet, Excel, "
                   "HTML, painel e as medidas DAX oficiais abaixo "
                   "não mudam. **Perspectiva não é segurança** — "
                   "quem tem acesso ao modelo vê tudo fora dela; "
                   "restrição de verdade é papel de segurança "
                   "(RLS/OLS). Objeto **oculto continua no modelo** "
                   "e a medida que usa a coluna oculta continua "
                   "funcionando."]
    # hierarquias/drillthrough declarados: escada de navegação e
    # página de detalhe conferidas — drill não fura segurança e
    # nível não muda total, em linguagem simples
    from motor_lake.hierarquias import (drillthrough_declarado,
                                        escrever_hierarquias,
                                        hierarquias_declaradas,
                                        montar_hierarquias)
    if hierarquias_declaradas(projeto) or \
            drillthrough_declarado(projeto):
        estrutura_hi = montar_hierarquias(
            nome, projeto,
            tabelas={**dims, **fatos, "dim_calendario": calendario})
        arquivo_hi = escrever_hierarquias(
            estrutura_hi, Path(caminho_md).parent, nome)
        linhas += ["", "## Hierarquias e drillthrough (página de "
                   "detalhe)", ""]
        for hierarquia in estrutura_hi["hierarquias"]:
            linhas.append(
                f"- **Hierarquia `{hierarquia['nome']}`** "
                f"(`{hierarquia['tabela']}`): "
                + " → ".join(f"`{n['coluna']}`"
                             for n in hierarquia["niveis"]) + ".")
            linhas += [f"  - ⚠ {aviso}"
                       for aviso in hierarquia["avisos"]]
        for pagina in estrutura_hi["paginas"]:
            linhas.append(
                f"- **Página de detalhe `{pagina['nome']}`**: "
                "drillthrough por "
                + ", ".join(f"`{c['tabela']}[{c['coluna']}]`"
                            for c in pagina["campos"])
                + ("; manter todos os filtros do clique."
                   if pagina["manter_filtros"] else
                   "; só os campos de drillthrough filtram."))
        linhas += ["",
                   f"Passo a passo em `{arquivo_hi.name}`.",
                   "",
                   "> ⚠ Hierarquia e drillthrough só existem no "
                   "Power BI publicado: Parquet, Excel, HTML, painel "
                   "e as medidas DAX oficiais abaixo não mudam. "
                   "Hierarquia é ordem de navegação — descer de "
                   "região para cidade **não muda nenhum total**. "
                   "Drillthrough leva o filtro do clique para a "
                   "página de detalhe e **não fura segurança**: "
                   "papel RLS/OLS continua valendo nela, e campo "
                   "mascarado (LGPD) nunca é nível nem campo de "
                   "detalhe."]
    # bookmarks e relatório paginado declarados: estado salvo da
    # tela e relatório de impressão conferidos — bookmark não é
    # segurança e valor gravado envelhece, em linguagem simples
    from motor_lake.bookmarks import (bookmarks_declarados,
                                      escrever_bookmarks,
                                      montar_bookmarks,
                                      paginado_declarado)
    if bookmarks_declarados(projeto) or paginado_declarado(projeto):
        estrutura_bk = montar_bookmarks(
            nome, projeto,
            tabelas={**dims, **fatos, "dim_calendario": calendario})
        arquivo_bk = escrever_bookmarks(
            estrutura_bk, Path(caminho_md).parent, nome)
        linhas += ["", "## Bookmarks e relatório paginado", ""]
        for bookmark in estrutura_bk["bookmarks"]:
            linhas.append(
                f"- **Bookmark `{bookmark['nome']}`** (página "
                f"`{bookmark['pagina']}`): "
                + "; ".join(
                    f"`{f['tabela']}[{f['coluna']}]` em "
                    + ", ".join(repr(v) for v in f["valores"])
                    for f in bookmark["filtros"]) + ".")
            linhas += [f"  - ⚠ {aviso}"
                       for aviso in bookmark["avisos"]]
        for paginado in estrutura_bk["paginados"]:
            linhas.append(
                f"- **Relatório paginado `{paginado['nome']}`**: "
                f"{len(paginado['campos'])} campo(s), "
                f"{len(paginado['parametros'])} parâmetro(s)"
                + ("; agrupado por " + ", ".join(
                    f"`{c['tabela']}[{c['coluna']}]`"
                    for c in paginado["agrupar_por"])
                   if paginado["agrupar_por"] else "") + ".")
        linhas += ["",
                   f"Passo a passo em `{arquivo_bk.name}`.",
                   "",
                   "> ⚠ Bookmark e relatório paginado só existem no "
                   "Power BI publicado: Parquet, Excel, HTML, painel "
                   "e as medidas DAX oficiais abaixo não mudam. "
                   "Bookmark é a **foto do estado da tela** e "
                   "**não é segurança** — quem recebe o relatório "
                   "tira o filtro e vê o resto; restrição de "
                   "verdade é papel RLS/OLS. Valor gravado no "
                   "bookmark envelhece (categoria renomeada, ano "
                   "novo) e ele pode abrir vazio sem avisar. "
                   "Paginado é o relatório de impressão com "
                   "parâmetro: lê o mesmo modelo, não cria número "
                   "novo e parâmetro não restringe acesso. Filtro, "
                   "campo, agrupamento e parâmetro sobre a coluna "
                   "por trás de medida oculta ou objeto OLS oculto "
                   "reprovam na configuração: estado gravado e "
                   "impressão não reabrem o que o papel esconde."]
    # alertas de dados e assinaturas declarados: o valor/foto sai
    # do Power BI (e-mail/Teams) sem RLS/OLS junto — medida oculta
    # para o papel destinatário reprova na configuração
    from motor_lake.alertas import (alertas_declarados,
                                    assinaturas_declaradas,
                                    escrever_alertas,
                                    montar_alertas)
    if alertas_declarados(projeto) or \
            assinaturas_declaradas(projeto):
        estrutura_al = montar_alertas(nome, projeto)
        arquivo_al = escrever_alertas(
            estrutura_al, Path(caminho_md).parent, nome)
        linhas += ["", "## Alertas de dados e assinaturas", ""]
        for alerta in estrutura_al["alertas"]:
            linhas.append(
                f"- **Alerta `{alerta['nome']}`**: "
                f"`{alerta['medida']}` "
                + ("acima de" if alerta["condicao"]
                   == "acima_de" else "abaixo de")
                + f" {alerta['limite']} → papel(is) "
                + ", ".join(f"`{p}`" for p in alerta["papeis"])
                + ".")
        for assinatura in estrutura_al["assinaturas"]:
            linhas.append(
                f"- **Assinatura `{assinatura['nome']}`** "
                f"(página `{assinatura['pagina']}`, "
                f"{assinatura['frequencia']}) → papel(is) "
                + ", ".join(f"`{p}`"
                            for p in assinatura["papeis"])
                + ".")
        linhas += ["",
                   f"Passo a passo em `{arquivo_al.name}`.",
                   "",
                   "> ⚠ Alerta e assinatura só existem no Power "
                   "BI publicado: Parquet, Excel, HTML, painel e "
                   "as medidas DAX oficiais abaixo não mudam. O "
                   "valor/foto **sai do Power BI** (e-mail, "
                   "Teams, notificação) e pode ser encaminhado "
                   "— a foto não carrega RLS/OLS junto. Alerta "
                   "só dispara na atualização dos dados (não é "
                   "tempo real). Medida oculta para o papel "
                   "destinatário e filtro sobre a coluna por "
                   "trás dela ou objeto OLS oculto reprovam na "
                   "configuração: o aviso não entrega o que o "
                   "papel esconde. Destinatário é papel "
                   "declarado, nunca e-mail na configuração."]
    # métricas/goals (scorecards) declarados: quem vê o painel
    # vê valor e atingimento da medida, e o check-in sai do
    # Power BI sem RLS/OLS junto — medida oculta para papel que
    # vê ou responde reprova na configuração
    from motor_lake.metricas import (escrever_metricas,
                                     metricas_declaradas,
                                     montar_metricas)
    if metricas_declaradas(projeto):
        estrutura_me = montar_metricas(nome, projeto)
        arquivo_me = escrever_metricas(
            estrutura_me, Path(caminho_md).parent, nome)
        linhas += ["", "## Métricas e goals (scorecards)", ""]
        for scorecard in estrutura_me["scorecards"]:
            linhas.append(
                f"- **Scorecard `{scorecard['nome']}`** → "
                "papel(is) "
                + ", ".join(f"`{p}`"
                            for p in scorecard["papeis"])
                + ":")
            for objetivo in scorecard["objetivos"]:
                linhas.append(
                    f"  - Objetivo `{objetivo['nome']}`: "
                    f"`{objetivo['medida']}` alvo "
                    f"{objetivo['alvo']} "
                    + ("(maior é melhor)"
                       if objetivo["direcao"] == "maior_melhor"
                       else "(menor é melhor)")
                    + f", responsável "
                      f"`{objetivo['responsavel_papel']}`.")
        linhas += ["",
                   f"Passo a passo em `{arquivo_me.name}`.",
                   "",
                   "> ⚠ Métrica/goal só existe no Power BI "
                   "publicado: Parquet, Excel, HTML, painel e "
                   "as medidas DAX oficiais abaixo não mudam. "
                   "Scorecard **não é segurança**: quem vê o "
                   "objetivo vê o valor e o atingimento da "
                   "medida, e o check-in/status pode sair por "
                   "e-mail/Teams sem RLS/OLS junto. Objetivo "
                   "sobre medida oculta para papel que vê o "
                   "painel ou para o papel responsável, campo "
                   "cru e filtro sobre a coluna por trás de "
                   "medida oculta ou objeto OLS oculto "
                   "reprovam na configuração: o painel de "
                   "metas não entrega o que o papel esconde. "
                   "Responsável é papel declarado, nunca "
                   "e-mail na configuração."]
    # apps e audiências declarados: audiência esconde página,
    # não é segurança — medida oculta para papel da audiência
    # reprova na configuração
    from motor_lake.apps import (apps_declarados, escrever_apps,
                                 montar_apps)
    if apps_declarados(projeto):
        estrutura_ap = montar_apps(nome, projeto)
        arquivo_ap = escrever_apps(
            estrutura_ap, Path(caminho_md).parent, nome)
        linhas += ["", "## Apps e audiências", ""]
        for app in estrutura_ap["apps"]:
            linhas.append(f"- **App `{app['nome']}`**:")
            for audiencia in app["audiencias"]:
                linhas.append(
                    f"  - Audiência `{audiencia['nome']}` → "
                    "papel(is) "
                    + ", ".join(f"`{p}`"
                                for p in audiencia["papeis"])
                    + "; medidas "
                    + ", ".join(f"`{m}`"
                                for m in audiencia["medidas"])
                    + ".")
        linhas += ["",
                   f"Passo a passo em `{arquivo_ap.name}`.",
                   "",
                   "> ⚠ App só existe no Power BI publicado: "
                   "Parquet, Excel, HTML, painel e as medidas "
                   "DAX oficiais abaixo não mudam. Audiência "
                   "**não é segurança**: esconde página, não "
                   "restringe linha nem coluna — a trava "
                   "continua sendo RLS/OLS. Quem abre a "
                   "audiência vê o valor das medidas dela. "
                   "Medida oculta para papel da audiência, "
                   "campo cru e filtro sobre a coluna por "
                   "trás de medida oculta ou objeto OLS "
                   "oculto reprovam na configuração: o app "
                   "não entrega o que o papel esconde. "
                   "Audiência é papel declarado, nunca "
                   "e-mail na configuração."]
    # chave de partição declarada: dataset Hive em vez de arquivo
    # único, leitura com poda; número nenhum muda
    from motor_lake.particoes import particoes_declaradas
    particoes_guia = particoes_declaradas(projeto)
    if particoes_guia:
        linhas += ["", "## Partições do Parquet (chave declarada)", ""]
        for tabela_pt, colunas_pt in particoes_guia.items():
            linhas.append(
                f"- **Tabela `{tabela_pt}`** particionada por "
                + ", ".join(f"`{c}`" for c in colunas_pt)
                + f": sai como pasta `modelo/{tabela_pt}/"
                + "/".join(f"{c}=<valor>" for c in colunas_pt)
                + "/dados.parquet` (padrão Hive), não como arquivo "
                "único. No Power BI, conecte pela pasta do dataset; "
                "em Python, `ler_particionado(pasta, filtros={...})` "
                "só abre as partições do filtro (poda).")
        linhas += ["",
                   "> ⚠ Partição só organiza o Parquet: Excel, HTML, "
                   "painel, números e medidas DAX oficiais não mudam. "
                   "O valor da chave vai no nome da pasta — por isso "
                   "coluna mascarada (LGPD) nunca é partição. Chave "
                   "quase única vira milhares de arquivinhos e a "
                   "leitura fica mais lenta, não mais rápida."]
    # calendário fiscal 4-4-5 declarado: período não é mês civil e
    # ano de 53 semanas pede comparativo de mesmas semanas
    from motor_lake.calendario_fiscal import declarado as _fiscal
    fiscal_cfg = _fiscal(projeto)
    if fiscal_cfg and len(calendario) and \
            "ano_fiscal" in calendario.columns:
        anos53 = sorted({int(a) for a, n in zip(
            calendario["ano_fiscal"],
            calendario["semanas_ano_fiscal"]) if n == 53})
        linhas += ["", "## Calendário fiscal 4-4-5 e semanas ISO", "",
                   f"- Tipo **{fiscal_cfg.get('tipo') or '4-4-5'}**, ano "
                   f"fiscal começando em {fiscal_cfg.get('inicio')}: "
                   "colunas `ano_fiscal`, `trimestre_fiscal`, "
                   "`periodo_fiscal`, `semana_fiscal`, "
                   "`rotulo_periodo_fiscal` (ordenar por "
                   "`ano_periodo_fiscal_numero`) no `dim_calendario`, "
                   "ao lado do mês civil. Semana ISO em `ano_iso`/"
                   "`semana_iso`/`ano_semana_iso`.",
                   "",
                   "> ⚠ Período fiscal **não é mês civil**: tem 28 ou "
                   "35 dias e atravessa dois meses — não compare "
                   "período fiscal com mês civil na mesma régua. "
                   + (f"Nesta foto, ano(s) fiscal(is) com 53 semanas: "
                      f"{anos53} — contra ano de 52 o comparativo "
                      "infla ~2%; use a medida de mesmas semanas "
                      "fiscais para o comparativo justo."
                      if anos53 else
                      "Ano fiscal de 53 semanas contra ano de 52 "
                      "infla o comparativo em ~2%; use a medida de "
                      "mesmas semanas fiscais para o comparativo "
                      "justo.")]
    # semana de trabalho customizada declarada: dia útil segue os
    # dias declarados; fim_de_semana continua o civil
    from motor_lake.semana_trabalho import (
        declarado as _semana_decl, dias_declarados as _dias_st,
        rotulo_dias as _rotulo_st)
    dias_st_guia = _dias_st(_semana_decl(projeto))
    from motor_lake.semana_trabalho import (
        equipes_declaradas as _equipes_guia,
        semanas_regionais_declaradas as _semanas_reg_guia)
    equipes_guia = _equipes_guia(projeto)
    semanas_reg_guia = _semanas_reg_guia(projeto)
    rotulo_semana_guia = (
        f"semana de trabalho declarada ({_rotulo_st(dias_st_guia)})"
        if dias_st_guia else "segunda a sexta")
    if dias_st_guia and len(calendario):
        linhas += ["", "## Semana de trabalho", "",
                   f"- Dias de trabalho declarados: "
                   f"**{_rotulo_st(dias_st_guia)}** — coluna "
                   "`dia_trabalho` no `dim_calendario`, e `dia_util` "
                   "é dia de trabalho fora de feriado (vale também "
                   "para o dia útil local regional).",
                   "- `fim_de_semana` continua sendo o civil "
                   "(sábado/domingo): são réguas diferentes — "
                   "medida \"por dia útil\" usa a semana declarada.",
                   "",
                   "> ⚠ A semana declarada é a régua combinada da "
                   "operação, não o ponto real: feriado/emenda só "
                   "sai do dia útil se declarado em `eventos`."]
    if equipes_guia and len(calendario):
        if not dias_st_guia:
            linhas += ["", "## Semana de trabalho por equipe", ""]
        for slug_eq, dias_eq in equipes_guia.items():
            linhas.append(
                f"- Equipe `{slug_eq}`: trabalha "
                f"**{_rotulo_st(dias_eq)}** — colunas "
                f"`dia_trabalho_equipe_{slug_eq}` e "
                f"`dia_util_equipe_{slug_eq}` (fora do feriado "
                "nacional) no `dim_calendario`. Régua da equipe "
                "não é a global: compare cada equipe na régua dela.")
    # feriados regionais/municipais declarados: dia útil local tem
    # coluna própria; nacional continua existindo ao lado
    from motor_lake.config import regionais_declarados
    regionais_guia = regionais_declarados(projeto)
    if regionais_guia and len(calendario):
        linhas += ["", "## Feriados regionais e dia útil local", "",
                   "- Calendário nacional: `eh_feriado` e `dia_util` "
                   f"({rotulo_semana_guia} fora de feriado) no "
                   "`dim_calendario`."]
        for slug, cfg_regiao in regionais_guia.items():
            nome_regiao = (cfg_regiao or {}).get("nome") or slug
            linhas.append(
                f"- **{nome_regiao}** (`{slug}`): colunas "
                f"`feriado_{slug}` (nome do feriado local), "
                f"`eh_feriado_{slug}` e `dia_util_{slug}` — feriado "
                "local soma sobre o nacional, e `remover` tira "
                "feriado da base só nesta região.")
            if slug in semanas_reg_guia:
                linhas.append(
                    f"  - Semana de trabalho de {nome_regiao}: "
                    f"**{_rotulo_st(semanas_reg_guia[slug])}** — "
                    f"coluna `dia_trabalho_{slug}`, e "
                    f"`dia_util_{slug}` é dia de trabalho regional "
                    "fora do feriado local (régua diferente da "
                    "global).")
        linhas += ["",
                   "> ⚠ Dia útil local **não é** o nacional: use a "
                   "coluna da região no recorte daquela cidade/estado "
                   "(medidas DAX de dias úteis locais já saem no "
                   "dicionário). Ponto facultativo e emenda só contam "
                   "como não úteis se forem declarados como feriado "
                   "local."]
    from motor_lake.semana_trabalho import (
        compostas_declaradas as _compostas_guia)
    compostas_guia = _compostas_guia(projeto)
    if compostas_guia and len(calendario):
        linhas += ["", "## Semana composta (região + equipe + turno)",
                   ""]
        for slug_cp, componentes_cp in compostas_guia.items():
            linhas.append(
                f"- Régua composta `{slug_cp}` ("
                + " + ".join(f"{campo} `{valor}`"
                             for campo, valor in
                             componentes_cp.items())
                + f"): coluna `dia_util_composto_{slug_cp}` no "
                "`dim_calendario` — dia de trabalho da "
                "equipe/região, fora do feriado local (que já soma "
                "o nacional) e só no dia de trabalho da escala de "
                "turno. É a régua de quem trabalha naquela "
                "cidade, naquela equipe e naquela escala: nenhuma "
                "coluna simples (regional, da equipe ou escala) "
                "sozinha responde por ela; a medida DAX de dias "
                "úteis da régua composta já sai no dicionário."
                + (" Com escala de turno, a medida lê a "
                   "`data_operacional` do fato (dia em que o turno "
                   "começou): turno da noite da véspera cruzando o "
                   "feriado local conta inteiro na véspera, e o "
                   "turno começado no feriado não entra pela "
                   "madrugada do dia seguinte."
                   if componentes_cp.get("escala") else ""))
    # turnos/escala declarados: data operacional e trabalha/folga
    # por equipe, com o limite de que escala não é ponto real
    from motor_lake.turnos import intervalos as _intervalos_turnos
    from motor_lake.turnos import turnos_declarados as _turnos_guia
    cfg_turnos_guia = _turnos_guia(projeto)
    if cfg_turnos_guia:
        linhas += ["", "## Turnos e escala", ""]
        for nome_turno, ini, fim, cruza in _intervalos_turnos(
                cfg_turnos_guia):
            linhas.append(
                f"- **Turno `{nome_turno}`**: "
                f"{ini // 60:02d}:{ini % 60:02d}–"
                f"{fim // 60:02d}:{fim % 60:02d}"
                + (" (cruza a meia-noite)" if cruza else "") + ".")
        escala_guia = cfg_turnos_guia.get("escala") or {}
        if escala_guia:
            linhas.append(
                f"- **Escala {escala_guia.get('tipo')}** a partir de "
                f"{escala_guia.get('ancora')}: colunas "
                + ", ".join(f"`escala_{e}`" for e in
                            (escala_guia.get("equipes") or {}))
                + " no `dim_calendario` (true = trabalha).")
        linhas += ["",
                   "> ⚠ O fato ganha `turno` e `data_operacional`: a "
                   "madrugada do turno da noite pertence ao dia em "
                   "que o turno **começou**, não ao dia civil "
                   "seguinte — compare turno pela data operacional. "
                   "Registro fora de turno declarado sai como "
                   "'Fora de turno', nunca é chutado para o mais "
                   "perto. A escala é o padrão declarado, **não o "
                   "ponto real** (troca de plantão/falta não está "
                   "aqui), e as medidas DAX por turno já saem no "
                   "dicionário. Na **virada de mês/ano fiscal**, "
                   "MTD, YTD fiscal e acumulado 4-4-5 civis leem a "
                   "data civil e a madrugada do dia 1º abriria o "
                   "período novo: use as variantes **(data "
                   "operacional)** do dicionário, que contam o "
                   "turno inteiro no mês/período/ano fiscal em que "
                   "ele começou. O mesmo vale na **virada de "
                   "semana ISO** (turno de domingo: a madrugada de "
                   "segunda não abre a semana nova), na **virada "
                   "de trimestre/ano civil** (QTD/YTD: a madrugada "
                   "de 01/04 ou 01/01 não abre o trimestre/ano "
                   "novo), na **virada de semestre civil** "
                   "(30/06 → 01/07: a madrugada não abre o "
                   "semestre novo), na **virada de "
                   "quadrimestre/quinzena civil** "
                   "(30/04 → 01/05 e 15 → 16 ou fim do mês "
                   "→ 01: a madrugada não abre o "
                   "quadrimestre nem a quinzena novos), na "
                   "**virada de década/ano bissexto** "
                   "(31/12/2029 → 01/01/2030: a madrugada não "
                   "abre a década nova; 29/02 só existe no ano "
                   "bissexto — `ano_bissexto` no calendário "
                   "marca o ano de 366 dias e a data "
                   "operacional conta o turno de 28/02 → "
                   "29/02 e de 29/02 → 01/03 no dia em que "
                   "começou) e na "
                   "**virada do ano "
                   "operacional/letivo e do período do ciclo "
                   "(bimestre letivo)** (acumulado do ciclo, "
                   "acumulado no período e mesmo período): as "
                   "variantes (data operacional) contam o turno "
                   "na semana/trimestre/semestre/"
                   "quadrimestre/quinzena/década/ano/"
                   "período/ciclo em que ele começou."]
    # ano letivo/safra/calendário operacional declarado: período
    # próprio ao lado do mês civil, comparativo na mesma fase
    from motor_lake.calendario_operacional import (
        declarado as _operacional_guia, nome_do_ciclo)
    operacional_cfg = _operacional_guia(projeto)
    if operacional_cfg and len(calendario) and \
            "ano_operacional" in calendario.columns:
        nome_ciclo = nome_do_ciclo(operacional_cfg)
        linhas += ["", f"## Calendário operacional — {nome_ciclo}",
                   "",
                   f"- Ciclo de **{nome_ciclo}** começando em "
                   f"{operacional_cfg.get('inicio')} (MM-DD): "
                   "colunas `ano_operacional`, "
                   "`rotulo_ano_operacional`, "
                   "`periodo_operacional`, "
                   "`numero_periodo_operacional`, "
                   "`rotulo_periodo_operacional` (ordenar por "
                   "`ano_periodo_operacional_numero`), "
                   "`dia_no_ano_operacional` e "
                   "`dia_no_periodo_operacional` no "
                   "`dim_calendario`, ao lado do mês civil.",
                   "- Períodos na ordem do ciclo: "
                   + " → ".join(
                       f"`{p.get('nome')}` (desde {p.get('inicio')})"
                       for p in operacional_cfg.get("periodos")
                       or []) + ".",
                   "",
                   "> ⚠ Período operacional **não é mês civil** "
                   "nem trimestre: comparar colheita com o mesmo "
                   "mês civil do ano anterior mistura fases do "
                   "ciclo. Use as medidas DAX de mesmo período "
                   "operacional, de acumulado no período do "
                   "ciclo (bimestre letivo) e de mesmo dia do "
                   "ciclo para o comparativo justo. Recesso, feriado e férias "
                   "só entram se declarados em `eventos` — o ciclo "
                   "não adivinha calendário escolar nem clima."]
    modelo_publicado = {t: [str(c) for c in df.columns]
                        for t, df in {**fatos, **dims,
                                      **pontes}.items()}
    if len(calendario):
        modelo_publicado["dim_calendario"] = [str(c) for c in calendario.columns]
    arquivos = escrever_dicionario(catalogo, Path(caminho_md).parent, nome,
                                   modelo=modelo_publicado)
    linhas += ["", "## Dicionário DAX completo", "",
               f"{catalogo['oficiais']} medidas oficiais geradas do modelo publicado"
               + (f" e {catalogo['sugestoes']} sugestão(ões) a confirmar." if catalogo["sugestoes"] else "."),
               f"- Ler e buscar: `{arquivos['md'].name}` (nome leigo, o que responde, formato, exemplo e cuidado)",
               f"- Colar no Power BI: `{arquivos['dax'].name}` (só medidas oficiais)",
               "- No desenho interativo (`_star_schema.html`), aba **Dicionário DAX**: busca, filtro por família e copiar com um clique.",
               "", "Medidas por família:"]
    linhas += [f"- {familia}: {qtd}" for familia, qtd in catalogo["contagem_por_familia"].items()]
    # roteiro do que levantar no Power BI, espelhando o relatório
    from motor_lake.cobertura_perspectivas import roteiro_power_bi
    linhas += ["", roteiro_power_bi(catalogo, projeto, dims)]

    Path(caminho_md).write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return Path(caminho_md)
