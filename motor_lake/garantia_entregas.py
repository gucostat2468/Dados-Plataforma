"""Trava transversal de garantia das entregas (todas as esteiras).

Regra do Gustavo (2026-12-13): nenhuma entrega pode sair errada em
silêncio — em nenhum projeto, atual ou futuro, em planilha, SQL ou
qualquer esteira. Antes desta trava, relatório completo, erros/
governança, guia Power BI e star schema HTML falhavam como "aviso" e
os dados publicavam mesmo assim; o dicionário DAX tinha validador
(`validar_catalogo`) que só rodava em teste, nunca em produção.

Aqui fica a conferência automática que roda ANTES de publicar, em
todas as esteiras (arquivos, SQL e fontes):

- dicionário DAX auditado contra o modelo PUBLICADO daquela esteira
  (tabela/coluna existente, agregação declarada respeitada, formato
  presente, time intelligence só com calendário ligado ao fato,
  oficial × sugestão rotulado e contagens batendo);
- arquivo prometido existe e não está vazio; promessa de arquivo
  escrita dentro do artefato (guia/HTML) aponta para arquivo real;
- planilha abre, nenhuma aba vazia, gráfico com título e rótulo de
  dados visível;
- HTML/JSON íntegros (sem "None"/"nan"/"undefined" vazado);
- números do painel/Parquet iguais aos do publicado;
- ML declarado com baseline e backtest/teste declarados na aba.

Divergiu: `ErroGarantiaEntrega` reprova a publicação e a entrega
anterior fica intacta. O que não é automatizável fica declarado como
lacuna no manifesto `_garantia_entregas.json` publicado junto — nunca
fingido como conferido.
"""
import json
import re
from pathlib import Path

from motor_lake.dicionario_dax import (_citadas_dax, _limpar_dax,
                                       _refs_dax, _refs_sem_aspas,
                                       validar_catalogo)

# Funções de time intelligence: só fazem sentido com calendário ligado
# ao fato da medida. Sem relação, o número sai bonito e errado.
_FUNCOES_TEMPO = ("DATESMTD", "DATESQTD", "DATESYTD", "DATEADD",
                  "SAMEPERIODLASTYEAR", "DATESINPERIOD", "TOTALMTD",
                  "TOTALQTD", "TOTALYTD", "PARALLELPERIOD", "PREVIOUSMONTH",
                  "PREVIOUSQUARTER", "PREVIOUSYEAR", "NEXTMONTH",
                  "NEXTQUARTER", "NEXTYEAR", "STARTOFMONTH", "ENDOFMONTH")

# Agregação declarada -> funções DAX que a respeitam na medida oficial.
# Somar medida declarada média/distintos/mínimo/máximo/percentual é o
# defeito grave da auditoria: número oficial errado em silêncio.
_FUNCOES_POR_AGREGACAO = {
    "soma": {"SUM"},
    "media": {"AVERAGE", "AVERAGEX", "DIVIDE"},
    "minimo": {"MIN", "MINX"},
    "maximo": {"MAX", "MAXX"},
    "distintos": {"DISTINCTCOUNT"},
    "unico": {"DISTINCTCOUNT", "SELECTEDVALUE", "MAX", "MIN"},
    "contagem": {"COUNT", "COUNTROWS", "COUNTA"},
    "percentual": {"AVERAGE", "DIVIDE"},
}
_FUNCOES_AGREGACAO = {"SUM", "AVERAGE", "AVERAGEX", "MIN", "MINX", "MAX",
                      "MAXX", "DISTINCTCOUNT", "COUNT", "COUNTROWS",
                      "COUNTA"}

_FORMATOS_CONHECIDOS = ("número", "numero", "moeda", "percentual",
                       "inteiro", "decimal", "data", "texto", "r$",
                       "usd", "eur", "%", "#,##0", "0.0", "geral")

# O que nenhuma trava automática prova hoje — declarado no artefato,
# com o motivo, em vez de fingido como conferido.
LACUNAS_DECLARADAS = {
    "dicionario_dax": (
        "Colar o DAX no Power BI Desktop e ele aceitar, e o comportamento "
        "visual da linha -1, só o Power BI do Gustavo confirma; a trava "
        "prova referência, agregação, formato e calendário ligado."),
    "relatorio_completo": (
        "A leitura de negócio (causa provável, recomendação) continua "
        "julgamento humano: a trava confere integridade, abas, gráficos "
        "com rótulo e números contra o publicado, não a interpretação."),
    "descritiva_decisao": (
        "Hipótese/causa e melhor caminho são interpretação: a trava "
        "garante que os números citados vêm do publicado, não que a "
        "conclusão de negócio está certa."),
    "machine_learning": (
        "A trava exige baseline e backtest/teste declarados na aba; se o "
        "modelo serve para a decisão do negócio é revisão humana."),
    "painel_web": (
        "O desenho final na tela (celular/navegador do Gustavo) não é "
        "provado aqui; a trava confere manifesto, dados e arquivos "
        "prometidos existindo e batendo com o publicado."),
    "star_schema_html": (
        "Réplica idêntica no Power BI Desktop (relações, cardinalidade, "
        "visual) só se confirma no Power BI; a trava confere o HTML "
        "contra o modelo publicado e as promessas de arquivo dele."),
    "guia_power_bi": (
        "Passo a passo seguido no Power BI Desktop é conferência humana; "
        "a trava confere que todo arquivo citado no guia existe."),
    "governanca": (
        "A trava reconcilia contagens recebidas/aproveitadas/rejeitadas; "
        "se a regra de negócio declarada é a certa, é decisão do dono "
        "do projeto."),
    "erros": (
        "A trava garante que o relatório de erros existe, abre e reconcilia "
        "com as contagens; corrigir a origem é ação humana."),
    "dashboard": (
        "Hierarquia visual e leitura no iPhone sem Excel são conferência "
        "humana na tela real; a trava confere abas, títulos e rótulos."),
}


class ErroGarantiaEntrega(ValueError):
    """Publicação reprovada: alguma entrega diverge do publicado."""

    def __init__(self, problemas, contexto=""):
        self.problemas = list(problemas)
        cabeca = (f"Garantia das entregas reprovou a publicação"
                  f"{' de ' + contexto if contexto else ''}: nenhuma "
                  "entrega sai errada em silêncio. A entrega anterior "
                  "fica intacta. Problemas:")
        super().__init__(cabeca + "\n- " + "\n- ".join(self.problemas))


def exigir_garantia(problemas, contexto=""):
    """Reprova a publicação se houver qualquer problema de entrega."""
    if problemas:
        raise ErroGarantiaEntrega(problemas, contexto)
    return True


def _fatos_da_medida(medida, por_nome, calendario, vistos=None):
    """Tabelas (fora o calendário) que a medida lê, seguindo citações."""
    vistos = vistos or set()
    if medida["nome"] in vistos:
        return set()
    vistos.add(medida["nome"])
    tabelas = {t for t, _ in _refs_dax(_limpar_dax(medida["dax"]))
               + _refs_sem_aspas(medida["dax"]) if t != calendario}
    for citada in _citadas_dax(medida["dax"]):
        if citada in por_nome:
            tabelas |= _fatos_da_medida(por_nome[citada], por_nome,
                                        calendario, vistos)
    return tabelas


def auditar_catalogo_dax(catalogo, modelo, relacoes=None,
                         agregacoes_declaradas=None,
                         calendario="dim_calendario",
                         relacoes_colunas=None):
    """Auditoria transversal do dicionário DAX contra o publicado.

    catalogo: saída de montar_catalogo/montar_catalogo_sql.
    modelo: {tabela: [colunas publicadas]} daquela esteira.
    relacoes: pares (fato, dimensao) ligados no modelo publicado
        (incluindo fato→calendário). Sem relacoes, time intelligence
        oficial não tem como ser provado e reprova.
    agregacoes_declaradas: {(tabela, coluna): agregacao} declarada no
        projeto; medida oficial que agrega a coluna com função que
        desrespeita a declaração reprova.
    relacoes_colunas: pares de ((tabela, coluna), (tabela, coluna))
        que existem como relacionamento (ativo ou inativo); quando
        informado, USERELATIONSHIP fora dele reprova.
    """
    problemas = [f"dicionário DAX: {p}"
                 for p in validar_catalogo(catalogo, modelo)]
    medidas = catalogo.get("medidas") or []
    oficiais = [m for m in medidas if m.get("status") == "oficial"]
    sugestoes = [m for m in medidas if m.get("status") != "oficial"]
    if catalogo.get("oficiais") != len(oficiais):
        problemas.append(
            f"dicionário DAX: contagem de oficiais declarada "
            f"({catalogo.get('oficiais')}) difere das medidas oficiais "
            f"({len(oficiais)})")
    if catalogo.get("sugestoes") != len(sugestoes):
        problemas.append(
            f"dicionário DAX: contagem de sugestões declarada "
            f"({catalogo.get('sugestoes')}) difere das sugestões "
            f"({len(sugestoes)})")
    for m in medidas:
        if m.get("status") not in ("oficial", "sugestao", "sugestão"):
            problemas.append(
                f"dicionário DAX: medida {m.get('nome')!r} sem rótulo "
                f"oficial/sugestão (status={m.get('status')!r})")
        if not str(m.get("formato") or "").strip():
            problemas.append(
                f"dicionário DAX: medida {m.get('nome')!r} sem formato "
                "sugerido — número sem formato sai errado no Power BI")
        elif not any(f in str(m["formato"]).lower()
                     for f in _FORMATOS_CONHECIDOS):
            problemas.append(
                f"dicionário DAX: medida {m.get('nome')!r} com formato "
                f"não reconhecido {m['formato']!r}")
        if m.get("status") == "oficial" and not str(
                m.get("responde") or "").strip():
            problemas.append(
                f"dicionário DAX: medida oficial {m.get('nome')!r} sem "
                "explicação do que responde")
    pares_relacao = {(str(f), str(d)) for f, d in (relacoes or [])}
    por_nome = {m["nome"]: m for m in oficiais}
    agregacoes = {(str(t), str(c)): str(a).lower()
                  for (t, c), a in (agregacoes_declaradas or {}).items()}
    for m in oficiais:
        corpo = _limpar_dax(m["dax"]).split("=", 1)[-1]
        # time intelligence só com calendário ligado ao fato da medida
        funcoes_tempo = [f for f in _FUNCOES_TEMPO
                         if re.search(rf"\b{f}\s*\(", corpo)]
        if funcoes_tempo:
            if calendario not in modelo:
                problemas.append(
                    f"dicionário DAX: medida oficial {m['nome']!r} usa "
                    f"{funcoes_tempo[0]} mas o modelo publicado não tem "
                    f"calendário ({calendario})")
            else:
                for fato in sorted(_fatos_da_medida(m, por_nome,
                                                    calendario)):
                    if (fato, calendario) not in pares_relacao:
                        problemas.append(
                            f"dicionário DAX: medida oficial {m['nome']!r} "
                            f"usa {funcoes_tempo[0]} mas o fato {fato!r} "
                            "não tem relação publicada com o calendário "
                            "— time intelligence sem calendário ligado "
                            "dá número bonito e errado")
        # agregação oficial respeita a agregação declarada da coluna
        for func in re.finditer(r"\b([A-Z]+)\s*\(\s*'?([^'(\[]+)'?"
                                r"\[([^\]]+)\]", corpo):
            nome_func, tabela, coluna = (func.group(1),
                                         func.group(2).strip(),
                                         func.group(3).replace("]]", "]"))
            declarada = agregacoes.get((tabela, coluna))
            if not declarada or nome_func not in _FUNCOES_AGREGACAO:
                continue
            # O grave é somar o que não se soma: SUM oficial sobre
            # coluna declarada média/distintos/mínimo/máximo/percentual
            # é número errado em silêncio, em qualquer família. As
            # auxiliares (menor/maior/preenchidos/média de coluna
            # somável) são perguntas legítimas distintas e não reprovam.
            nome_medida = m["nome"].lower()
            principal_errada = (
                nome_medida.startswith("total ")
                and nome_func not in _FUNCOES_POR_AGREGACAO.get(
                    declarada, set()))
            soma_nao_aditiva = nome_func == "SUM" and declarada != "soma"
            if soma_nao_aditiva or principal_errada:
                problemas.append(
                    f"dicionário DAX: medida oficial {m['nome']!r} usa "
                    f"{nome_func} em {tabela}[{coluna}], declarada "
                    f"'{declarada}' — agregação oficial errada em "
                    "silêncio")
        # USERELATIONSHIP só sobre relacionamento que existe (inativo)
        if relacoes_colunas is not None:
            pares_col = {frozenset(((str(a[0]), str(a[1])),
                                    (str(b[0]), str(b[1]))))
                         for a, b in relacoes_colunas}
            for uso in re.finditer(r"\bUSERELATIONSHIP\s*\(", corpo):
                trecho = corpo[uso.end():uso.end() + 300]
                refs = _refs_dax(trecho) + _refs_sem_aspas(trecho)
                if len(refs) >= 2 and frozenset(
                        (refs[0], refs[1])) not in pares_col:
                    problemas.append(
                        f"dicionário DAX: medida oficial {m['nome']!r} "
                        f"usa USERELATIONSHIP entre {refs[0]} e "
                        f"{refs[1]}, relacionamento que não existe no "
                        "modelo publicado — a medida dá erro no Power BI")
    return problemas


def conferir_ponte_papeis(catalogo, projeto, modelo):
    """Ponte M:N e papel de dimensão declarados no DAX oficial.

    Declarar ponte/papel e o catálogo sair sem a medida oficial
    (ponderada/TREATAS da ponte, USERELATIONSHIP do papel inativo)
    é entrega errada em silêncio: quem monta pelo dicionário soma
    o fato direto e duplica, ou cria duas relações ativas e cai
    no erro de ambiguidade. Reprova nomeando o que falta.
    """
    problemas = []
    modelo_cfg = (projeto or {}).get("modelo") or {}
    oficiais = [m for m in catalogo.get("medidas") or []
                if m.get("status") == "oficial"]
    textos = [str(m.get("dax") or "") for m in oficiais]
    for np_, pcfg in (modelo_cfg.get("pontes") or {}).items():
        pcfg = pcfg if isinstance(pcfg, dict) else {}
        if np_ not in modelo:
            problemas.append(
                f"ponte M:N {np_!r} declarada mas não publicada: "
                "sem tabela da ponte não há recorte M:N oficial")
            continue
        if not any(np_ in t for t in textos):
            problemas.append(
                f"dicionário DAX: ponte M:N {np_!r} publicada sem "
                "nenhuma medida oficial da ponte (linhas/membros/"
                "recorte) — somar o fato direto duplicaria")
        peso = pcfg.get("peso")
        if peso and not any(peso in t and np_ in t for t in textos):
            problemas.append(
                f"dicionário DAX: ponte {np_!r} tem peso "
                f"{peso!r} declarado mas nenhuma medida oficial "
                "ponderada usa o peso — a repartição sumiu do "
                "catálogo")
    for nf, fcfg in (modelo_cfg.get("fatos") or {}).items():
        fcfg = fcfg if isinstance(fcfg, dict) else {}
        dimensoes = fcfg.get("dimensoes") or []
        dimensoes = [dimensoes] if isinstance(dimensoes, str) \
            else list(dimensoes)
        ja_ligadas = set(dimensoes)
        for entrada in fcfg.get("papeis_dimensao") or []:
            if not isinstance(entrada, dict):
                continue
            nd, papel = entrada.get("dimensao"), entrada.get("papel")
            if not nd or not papel:
                continue
            cols_dim = modelo.get(nd) or []
            sk_papel = f"{cols_dim[0]}_{papel}" if cols_dim else None
            if not sk_papel or sk_papel not in (modelo.get(nf)
                                                or []):
                problemas.append(
                    f"papel de dimensão {papel!r} de {nd!r} em "
                    f"{nf!r} declarado mas a coluna do papel não "
                    "está publicada no fato")
                continue
            inativo = nd in ja_ligadas
            ja_ligadas.add(nd)
            if inativo and not any(
                    "USERELATIONSHIP" in t and sk_papel in t
                    for t in textos):
                problemas.append(
                    f"dicionário DAX: papel {papel!r} de {nd!r} "
                    f"({nf}[{sk_papel}]) é relação inativa mas "
                    "nenhuma medida oficial ativa com "
                    "USERELATIONSHIP — o papel some do recorte")
            if not inativo and not any(sk_papel in t
                                       for t in textos):
                problemas.append(
                    f"dicionário DAX: papel {papel!r} de {nd!r} "
                    f"({nf}[{sk_papel}]) sem medida oficial do "
                    "papel no catálogo")
    return problemas


def conferir_arquivo_prometido(caminho, entrega):
    caminho = Path(caminho)
    if not caminho.is_file():
        return [f"{entrega}: arquivo prometido não existe: {caminho.name}"]
    if caminho.stat().st_size == 0:
        return [f"{entrega}: arquivo prometido está vazio: {caminho.name}"]
    return []


_RE_PROMESSA = re.compile(
    r"`([^`\s]+\.(?:xlsx|md|dax|html|json|yaml|yml|parquet|csv|jsonl))`")


def conferir_promessas_no_texto(texto, pasta, entrega, ignorar=()):
    """Arquivo citado entre crases no artefato tem de existir na pasta.

    É a trava do HTML que prometia `_dicionario_dax.md`/`_medidas.dax`
    "na mesma pasta" sem a esteira nunca escrever os arquivos.
    """
    pasta = Path(pasta)
    problemas = []
    for citado in sorted(set(_RE_PROMESSA.findall(texto or ""))):
        nome = Path(citado).name
        if nome in ignorar or nome.startswith("_star_schema"):
            continue
        if not (pasta / nome).exists() and not any(
                pasta.rglob(nome)):
            problemas.append(
                f"{entrega}: promete o arquivo `{citado}` mas ele não "
                f"existe em {pasta.name}/ — promessa quebrada no "
                "artefato entregue")
    return problemas


def conferir_promessa_dax_no_html(texto, pasta, projeto, entrega):
    """O star HTML promete `<projeto>_dicionario_dax.md` e
    `<projeto>_medidas.dax` "na mesma pasta": os dois têm de existir
    na pasta entregue (era a promessa quebrada da esteira SQL)."""
    problemas = []
    pasta = Path(pasta)
    for sufixo in ("_dicionario_dax.md", "_medidas.dax"):
        if sufixo in (texto or ""):
            esperado = pasta / f"{projeto}{sufixo}"
            if not esperado.is_file() or esperado.stat().st_size == 0:
                problemas.append(
                    f"{entrega}: HTML promete `{projeto}{sufixo}` na "
                    "mesma pasta, mas o arquivo não foi entregue")
    return problemas


def _titulo_grafico(grafico):
    titulo = getattr(grafico, "title", None)
    if titulo is None:
        return ""
    try:
        textos = []
        for paragrafo in titulo.tx.rich.p:
            for trecho in paragrafo.r:
                textos.append(trecho.t or "")
        return "".join(textos).strip()
    except AttributeError:
        return str(titulo).strip()


def _grafico_so_celulas_visiveis(caminho):
    """True se algum gráfico do arquivo tem plotVisOnly val=1."""
    import zipfile
    try:
        with zipfile.ZipFile(caminho) as z:
            for nome in z.namelist():
                if nome.startswith("xl/charts/") and nome.endswith(".xml"):
                    xml = z.read(nome).decode("utf-8", errors="replace")
                    if 'plotVisOnly val="1"' in xml:
                        return True
    except Exception:  # noqa: BLE001 - arquivo ilegível já reprova antes
        return False
    return False


def conferir_planilha(caminho, entrega, abas_esperadas=None):
    """Planilha abre, nenhuma aba vazia, gráfico com título e rótulo."""
    problemas = conferir_arquivo_prometido(caminho, entrega)
    if problemas:
        return problemas
    from openpyxl import load_workbook
    try:
        livro = load_workbook(caminho, data_only=True)
    except Exception as erro:  # noqa: BLE001 - vira problema nomeado
        return [f"{entrega}: planilha {Path(caminho).name} não abre "
                f"({type(erro).__name__}: {erro})"]
    if not livro.sheetnames:
        problemas.append(f"{entrega}: planilha {Path(caminho).name} "
                         "sem nenhuma aba")
    for aba in abas_esperadas or []:
        if aba not in livro.sheetnames:
            problemas.append(f"{entrega}: aba esperada {aba!r} não existe "
                             f"em {Path(caminho).name}")
    for ws in livro.worksheets:
        tem_valor = any(celula.value not in (None, "")
                        for linha in ws.iter_rows() for celula in linha)
        if not tem_valor:
            problemas.append(f"{entrega}: aba {ws.title!r} de "
                             f"{Path(caminho).name} está vazia")
        for grafico in getattr(ws, "_charts", []) or []:
            # título pode morar na célula acima do gráfico (bloco com
            # pergunta + leitura), padrão do relatório completo
            titulo_celula = ""
            ancora = getattr(grafico, "anchor", None)
            origem = getattr(ancora, "_from", None)
            if origem is not None:
                for linha in range(max(0, origem.row - 4), origem.row + 1):
                    for coluna in range(max(0, origem.col - 1),
                                        origem.col + 6):
                        valor = ws.cell(row=linha + 1,
                                        column=coluna + 1).value
                        if isinstance(valor, str) and len(valor.strip()) > 8:
                            titulo_celula = valor
            if not _titulo_grafico(grafico) and not titulo_celula:
                problemas.append(
                    f"{entrega}: gráfico sem título na aba {ws.title!r} "
                    f"de {Path(caminho).name} — título é a pergunta que "
                    "o gráfico responde")
            # série de apoio (ex.: média móvel) é sem rótulo de
            # propósito; o defeito é gráfico onde NENHUMA série mostra
            # número — aí o leitor adivinha todos os valores
            series = getattr(grafico, "series", []) or []
            alguma_visivel = False
            for serie in series:
                rotulos = getattr(serie, "dLbls", None)
                if rotulos is not None and any(
                        getattr(rotulos, campo, None)
                        for campo in ("showVal", "showPercent",
                                      "showCatName", "showSerName")):
                    alguma_visivel = True
                    break
                # rótulo customizado por ponto (linha sem amontoar)
                if rotulos is not None and getattr(rotulos, "dLbl", None):
                    alguma_visivel = True
                    break
            # frente C: título de série vazando repr técnico do
            # openpyxl ("<...SeriesLabel object>") reprova nomeando.
            # O texto real mora em title.v ou no cache do strRef —
            # str(title) sempre contém "object>", não serve de prova.
            for serie in series:
                titulo_serie = getattr(serie, "title", None)
                textos = [str(getattr(titulo_serie, "v", "") or "")]
                cache = getattr(getattr(titulo_serie, "strRef", None),
                                "strCache", None)
                for ponto in getattr(cache, "pt", []) or []:
                    textos.append(str(getattr(ponto, "v", "") or ""))
                if any("object>" in t or "Parameters:" in t
                       for t in textos):
                    problemas.append(
                        f"{entrega}: título de série com texto técnico "
                        f"vazado na aba {ws.title!r} de "
                        f"{Path(caminho).name} — atribuir strRef+cache "
                        "depois de criar a série")
            # fonte oculta: XlsxWriter show_hidden_data() omite o
            # <c:plotVisOnly>; com ele val=1 e coluna oculta na aba, o
            # gráfico nasce vazio no render (dispersão da frente C).
            # openpyxl não distingue ausência, então a prova é o XML.
            colunas_ocultas = [c for c, dim in
                               (ws.column_dimensions or {}).items()
                               if getattr(dim, "hidden", False)]
            if colunas_ocultas and _grafico_so_celulas_visiveis(caminho):
                problemas.append(
                    f"{entrega}: gráfico na aba {ws.title!r} de "
                    f"{Path(caminho).name} com coluna oculta na aba e "
                    "plotVisOnly ligado — fonte oculta esconde o "
                    "desenho no render; usar show_hidden_data() ou "
                    "fonte visível fora da impressão")
            if series and not alguma_visivel:
                problemas.append(
                    f"{entrega}: gráfico na aba {ws.title!r} de "
                    f"{Path(caminho).name} sem nenhum rótulo de dados "
                    "visível — número sem rótulo obriga o leitor a "
                    "adivinhar")
    livro.close()
    return problemas


def conferir_texto_entregue(caminho, entrega, textos_obrigatorios=()):
    """HTML/MD/JSON íntegro: existe, tem o prometido, sem vazamento."""
    problemas = conferir_arquivo_prometido(caminho, entrega)
    if problemas:
        return problemas
    texto = Path(caminho).read_text(encoding="utf-8", errors="replace")
    for obrigatorio in textos_obrigatorios:
        if obrigatorio not in texto:
            problemas.append(f"{entrega}: {Path(caminho).name} não contém "
                             f"{obrigatorio!r}")
    for vazado in ("[object Object]", ">None<", ">nan<", ">NaN<",
                   ": undefined", '"undefined"'):
        if vazado in texto:
            problemas.append(f"{entrega}: {Path(caminho).name} contém "
                             f"{vazado!r} vazado para o leitor")
    if Path(caminho).suffix == ".json":
        try:
            json.loads(texto)
        except ValueError as erro:
            problemas.append(f"{entrega}: JSON {Path(caminho).name} "
                             f"inválido ({erro})")
    return problemas


def conferir_contagens(entrega, esperado, achado):
    """Contagens reconciliadas: esperado (publicado) × achado (entrega)."""
    problemas = []
    for chave, valor in (esperado or {}).items():
        if (achado or {}).get(chave) != valor:
            problemas.append(
                f"{entrega}: contagem de {chave!r} diverge do publicado "
                f"(esperado {valor}, achado {(achado or {}).get(chave)})")
    return problemas


def escrever_manifesto_garantia(pasta, projeto, esteira, entregas):
    """Manifesto publicado junto: o que foi conferido e a lacuna honesta.

    entregas: {entrega: {"arquivos": [...], "checagens": [...]}}.
    """
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    manifesto = {
        "projeto": projeto,
        "esteira": esteira,
        "regra": ("nenhuma entrega sai errada em silêncio: divergência "
                  "reprova a publicação antes da troca"),
        "entregas": {
            nome: {**info, "lacuna_declarada": info.get(
                "lacuna_declarada") or LACUNAS_DECLARADAS.get(
                nome, "revisão humana do conteúdo de negócio")}
            for nome, info in entregas.items()},
    }
    caminho = pasta / "_garantia_entregas.json"
    caminho.write_text(json.dumps(manifesto, ensure_ascii=False, indent=2),
                       encoding="utf-8")
    return caminho
