"""Bookmarks e relatório paginado declarados (Power BI).

Antes, declarar ``modelo.bookmarks`` ou ``modelo.relatorio_paginado``
era ignorado em silêncio: bookmark filtrando campo que não existe (ou
coluna mascarada, com valor pessoal gravado no estado), página vazia,
parâmetro paginado com padrão de outro tipo e agrupamento por campo
inexistente passavam, nenhum guia saía e a pessoa montava na mão — ou
achava que o bookmark era um recorte protegido quando ele é só um
estado salvo da tela.

Agora o declarado vira instrução conferida (anti-adivinhação: página,
campo, valor e parâmetro só valem se declarados e publicados):

.. code-block:: yaml

    modelo:
      bookmarks:
        sul_2026:
          descricao: Visão do Sul em 2026
          pagina: Visão geral
          filtros:
            dim_regiao.regiao: [Sul]
            dim_calendario.ano: [2026]
          capturar_dados: true       # filtros/segmentações do estado
          capturar_exibicao: true    # mostrar/ocultar visuais
          pagina_atual: true         # abrir na página do bookmark
      relatorio_paginado:
        vendas_por_regiao:
          descricao: Lista impressa para a reunião
          parametros:
            regiao: {tipo: texto, padrao: Sul,
                     campo: dim_regiao.regiao}
            ano: {tipo: inteiro, padrao: 2026}
          campos: [dim_regiao.regiao, dim_calendario.ano_mes,
                   fato_vendas.valor]
          agrupar_por: [dim_regiao.regiao]

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: bookmark e relatório paginado só existem no Power BI
publicado — Parquet, Excel, HTML, painel e as medidas DAX oficiais
não mudam. Bookmark é **foto do estado da tela** (filtros, página,
visuais): ele **não é segurança** — quem recebe o relatório tira o
filtro e vê o resto; restrição de verdade é RLS/OLS. Valor de filtro
gravado no bookmark envelhece: categoria renomeada ou ano novo fazem
o bookmark abrir vazio sem avisar, por isso o arquivo gerado avisa
quando um valor declarado não aparece nesta foto. Relatório paginado
é o relatório de impressão (Report Builder, página por página com
parâmetro): ele lê o mesmo modelo, não cria número novo e parâmetro
não é filtro de segurança.
"""
from pathlib import Path


def bookmarks_declarados(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    bookmarks = modelo.get("bookmarks")
    return bookmarks if isinstance(bookmarks, dict) else {}


def paginado_declarado(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    paginado = modelo.get("relatorio_paginado")
    return paginado if isinstance(paginado, dict) else {}


def filtros_normalizados(cfg) -> list:
    """[{tabela, coluna, valores}] dos filtros do bookmark."""
    filtros = []
    bruto = (cfg or {}).get("filtros") if isinstance(cfg, dict) else None
    if isinstance(bruto, dict):
        for campo, valores in bruto.items():
            tabela, _, coluna = str(campo).partition(".")
            if not isinstance(valores, list):
                valores = [valores]
            filtros.append({"tabela": tabela, "coluna": coluna,
                            "valores": list(valores)})
    return filtros


def campos_paginado(cfg, chave="campos") -> list:
    """[{tabela, coluna}] de campos/agrupar_por do paginado."""
    campos = []
    bruto = (cfg or {}).get(chave) if isinstance(cfg, dict) else None
    if isinstance(bruto, list):
        for item in bruto:
            tabela, _, coluna = str(item).partition(".")
            campos.append({"tabela": tabela, "coluna": coluna})
    return campos


def _avisos_bookmark(filtros, tabelas) -> list:
    """Valor de filtro que não aparece nesta foto: o bookmark abriria
    vazio sem avisar (categoria renomeada, ano que ainda não chegou).
    Avisa, não reprova — o valor pode existir na próxima foto."""
    avisos = []
    for filtro in filtros:
        df = (tabelas or {}).get(filtro["tabela"])
        if df is None or filtro["coluna"] not in df.columns \
                or not len(df):
            continue
        # valor não-hashável (lista/dict vindo de dado sujo) não derruba:
        # a comparação é pela forma em texto
        presentes = {str(v) for v in df[filtro["coluna"]].dropna().tolist()}
        ausentes = [v for v in filtro["valores"] if str(v) not in presentes]
        if ausentes:
            avisos.append(
                f"valor(es) {ausentes!r} de "
                f"'{filtro['tabela']}.{filtro['coluna']}' não "
                "aparecem nesta foto: o bookmark abre sem linha "
                "para esse filtro (categoria renomeada ou período "
                "que ainda não chegou) — confira antes de "
                "apresentar")
    return avisos


def montar_bookmarks(nome, projeto, tabelas=None) -> dict:
    bookmarks = []
    for nome_b, cfg in bookmarks_declarados(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        filtros = filtros_normalizados(cfg)
        bookmarks.append({
            "nome": str(nome_b),
            "descricao": str(cfg.get("descricao") or ""),
            "pagina": str(cfg.get("pagina") or ""),
            "filtros": filtros,
            "capturar_dados": bool(cfg.get("capturar_dados", True)),
            "capturar_exibicao": bool(
                cfg.get("capturar_exibicao", True)),
            "pagina_atual": bool(cfg.get("pagina_atual", True)),
            "avisos": _avisos_bookmark(filtros, tabelas)})
    paginados = []
    for nome_p, cfg in paginado_declarado(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        parametros = []
        bruto = cfg.get("parametros")
        if isinstance(bruto, dict):
            for nome_par, cfg_par in bruto.items():
                cfg_par = cfg_par if isinstance(cfg_par, dict) else {}
                parametros.append({
                    "nome": str(nome_par),
                    "tipo": str(cfg_par.get("tipo") or "texto"),
                    "padrao": cfg_par.get("padrao"),
                    "campo": str(cfg_par.get("campo") or "")})
        paginados.append({
            "nome": str(nome_p),
            "descricao": str(cfg.get("descricao") or ""),
            "parametros": parametros,
            "campos": campos_paginado(cfg),
            "agrupar_por": campos_paginado(cfg, "agrupar_por")})
    return {"projeto": nome, "bookmarks": bookmarks,
            "paginados": paginados}


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Bookmarks e relatório paginado — "
              f"{estrutura['projeto']}", "",
              "Declarado em `modelo.bookmarks` / "
              "`modelo.relatorio_paginado`. Os dois só existem no "
              "Power BI publicado: Parquet, Excel, HTML e painel "
              "não mudam e as medidas DAX oficiais também não.", "",
              "> ⚠ Em linguagem simples: bookmark é a **foto do "
              "estado da tela** (página, filtros e visuais do "
              "jeito que estavam quando foi salvo) — clicar nele "
              "volta a tela para aquele estado. Bookmark **não é "
              "segurança**: quem recebe o relatório tira o filtro "
              "e vê o resto; restrição de verdade é papel de "
              "segurança (RLS/OLS). Valor gravado no bookmark "
              "envelhece: categoria renomeada ou ano novo fazem "
              "ele abrir vazio sem avisar. Relatório paginado é o "
              "**relatório de impressão** (Report Builder): página "
              "por página, com parâmetro para escolher o recorte "
              "antes de imprimir/exportar — lê o mesmo modelo, "
              "não cria número novo e parâmetro também não é "
              "filtro de segurança. Filtro, campo, agrupamento e "
              "parâmetro sobre a coluna por trás de medida oculta "
              "ou objeto OLS oculto reprovam na configuração: o "
              "estado gravado e a impressão não reabrem o que o "
              "papel esconde.", ""]
    for bookmark in estrutura["bookmarks"]:
        linhas += [f"## Bookmark `{bookmark['nome']}` "
                   f"(página `{bookmark['pagina']}`)", ""]
        if bookmark["descricao"]:
            linhas += [bookmark["descricao"], ""]
        linhas += ["No Power BI: abra a página, aplique os filtros "
                   "abaixo, ajuste os visuais e crie o bookmark "
                   "(Exibir → Indicadores → Adicionar) com as "
                   "opções marcadas.", ""]
        for filtro in bookmark["filtros"]:
            valores = ", ".join(repr(v) for v in filtro["valores"])
            linhas.append(f"- Filtro `{filtro['tabela']}"
                          f"[{filtro['coluna']}]` em: {valores}")
        linhas += [
            "- Capturar dados (filtros/segmentações): "
            + ("**sim**" if bookmark["capturar_dados"] else "**não**"),
            "- Capturar exibição (mostrar/ocultar visuais): "
            + ("**sim**" if bookmark["capturar_exibicao"]
               else "**não**"),
            "- Abrir na página do bookmark: "
            + ("**sim**" if bookmark["pagina_atual"] else
               "**não** (aplica o estado na página atual)")]
        linhas += [f"- ⚠ {aviso}" for aviso in bookmark["avisos"]]
        linhas.append("")
    for paginado in estrutura["paginados"]:
        linhas += [f"## Relatório paginado `{paginado['nome']}`", ""]
        if paginado["descricao"]:
            linhas += [paginado["descricao"], ""]
        linhas += ["No Power BI Report Builder: conecte no mesmo "
                   "conjunto de dados publicado, crie os parâmetros "
                   "e a tabela com os campos abaixo (o paginado "
                   "não muda o modelo nem as medidas).", ""]
        for parametro in paginado["parametros"]:
            campo = (f", valores de `{parametro['campo']}`"
                     if parametro["campo"] else "")
            padrao = (f", padrão {parametro['padrao']!r}"
                      if parametro["padrao"] is not None else "")
            linhas.append(f"- Parâmetro `{parametro['nome']}` "
                          f"({parametro['tipo']}{padrao}{campo})")
        for campo in paginado["campos"]:
            linhas.append(f"- Campo `{campo['tabela']}"
                          f"[{campo['coluna']}]`")
        if paginado["agrupar_por"]:
            linhas.append(
                "- Agrupar por: " + ", ".join(
                    f"`{c['tabela']}[{c['coluna']}]`"
                    for c in paginado["agrupar_por"])
                + " (subtotal por grupo na impressão)")
        linhas += ["",
                   "- ⚠ Parâmetro escolhe o recorte da impressão, "
                   "não restringe acesso: quem pode abrir o "
                   "paginado pode trocar o parâmetro e ver outro "
                   "recorte (RLS/OLS continua valendo por trás).",
                   ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_bookmarks(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_bookmarks_paginado.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
