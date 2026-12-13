"""Perspectivas e pastas de exibição declaradas (Power BI).

Antes, declarar ``modelo.perspectivas`` ou ``modelo.pastas_exibicao``
era ignorado em silêncio: perspectiva apontando para tabela/coluna
inexistente ou mascarada, pasta vazia, ordem repetida e objeto oculto
declarado errado passavam, nenhum guia saía e a pessoa montava na mão
— ou pior, achava que a perspectiva ESCONDIA dado de quem não devia
ver, quando perspectiva é só organização de tela (quem tem acesso ao
modelo continua vendo tudo; restrição de verdade é RLS/OLS).

Segurança por medida em perspectiva (rodada 101): ``medidas`` declara
quais medidas a perspectiva mostra — sem declarar, quem monta marca a
tabela e pode incluir a medida restrita (``Custo total``) achando que
a perspectiva a esconde de quem não deve ver. Medida declarada que um
papel esconde (``seguranca.papeis.<papel>.medidas_ocultas``) é avisada
nomeando medida e papel: perspectiva não libera o que o OLS esconde,
e quem não tem o papel continua vendo a medida fora da perspectiva.

Agora o declarado vira instrução conferida (anti-adivinhação: objeto,
coluna, pasta e ordem só valem se declarados e existentes):

.. code-block:: yaml

    modelo:
      perspectivas:
        executiva:
          descricao: Visão da diretoria
          objetos:
            fato_vendas: [data, valor]
            dim_regiao: [regiao]
            dim_calendario: [ano_mes, dia_util]
          medidas: ["Valor total", "Quantidade de vendas"]
      pastas_exibicao:
        dim_regiao:
          regiao: {pasta: Geografia, ordem: 1}
          sk_regiao: {oculta: true}
        fato_vendas:
          valor: {pasta: "Resultado\\Receita", ordem: 1}

Limites honestos, repetidos no guia e no arquivo gerado, em linguagem
simples: perspectiva e pasta só organizam o painel de campos do
Power BI publicado — Parquet, Excel, HTML e painel não mudam, as
medidas DAX oficiais também não, e objeto oculto continua no modelo
(a medida que usa coluna oculta continua funcionando; ocultar não é
apagar nem proteger). Perspectiva NÃO é segurança: para restringir
quem vê o quê, declare papéis de segurança (RLS/OLS).
"""
from pathlib import Path


def perspectivas_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    perspectivas = modelo.get("perspectivas")
    return perspectivas if isinstance(perspectivas, dict) else {}


def pastas_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    pastas = modelo.get("pastas_exibicao")
    return pastas if isinstance(pastas, dict) else {}


def _objetos_normalizados(cfg) -> list:
    objetos = []
    bruto = (cfg or {}).get("objetos") if isinstance(cfg, dict) else None
    if isinstance(bruto, dict):
        for tabela, colunas in bruto.items():
            objetos.append({
                "tabela": str(tabela),
                # string única é UMA coluna declarada; virar [] ampliaria
                # a perspectiva para "todas as colunas" em silêncio
                "colunas": [str(c) for c in colunas]
                if isinstance(colunas, list)
                else [str(colunas)] if isinstance(colunas, str) and colunas.strip()
                else []})
    elif isinstance(bruto, list):
        for tabela in bruto:
            objetos.append({"tabela": str(tabela), "colunas": []})
    return objetos


def montar_perspectivas(nome, projeto, fatos_cfg=None) -> dict:
    perspectivas = []
    for nome_p, cfg in perspectivas_declaradas(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        objetos = _objetos_normalizados(cfg)
        medidas = [str(m).strip() for m in cfg.get("medidas") or []
                   if str(m).strip()] \
            if isinstance(cfg.get("medidas"), list) else []
        avisos = []
        papeis = ((projeto or {}).get("seguranca") or {}).get("papeis") \
            if isinstance((projeto or {}).get("seguranca"), dict) else {}
        ocultas_por_papel = {}
        if isinstance(papeis, dict):
            for nome_papel, papel in papeis.items():
                if isinstance(papel, dict):
                    for medida_oc in papel.get("medidas_ocultas") or []:
                        ocultas_por_papel.setdefault(
                            str(medida_oc).strip(), []).append(
                                str(nome_papel))
        for medida_pv in medidas:
            if medida_pv in ocultas_por_papel:
                avisos.append(
                    f"a medida '{medida_pv}' está nesta perspectiva "
                    f"e oculta para o(s) papel(is) "
                    f"{', '.join(ocultas_por_papel[medida_pv])} "
                    "(segurança por medida): perspectiva não libera "
                    "o que o papel esconde — se esta visão é para "
                    "esse papel, tire a medida daqui; quem não tem "
                    "o papel continua vendo a medida fora da "
                    "perspectiva")
        if ocultas_por_papel and not medidas and fatos_cfg and \
                any(o["tabela"] in fatos_cfg for o in objetos):
            avisos.append(
                "perspectiva com fato e sem medidas declaradas, "
                "havendo medida oculta por papel ("
                + ", ".join(sorted(ocultas_por_papel))
                + "): declare modelo.perspectivas.<nome>.medidas "
                "com só as medidas desta audiência — marcar a "
                "tabela na mão pode incluir a medida restrita "
                "achando que a perspectiva a esconde")
        tabelas = {o["tabela"] for o in objetos}
        # fato sem calendário na perspectiva: medida de tempo some da
        # tela e a pessoa acha que a medida não existe
        if fatos_cfg and any(t in fatos_cfg for t in tabelas) \
                and "dim_calendario" not in tabelas:
            avisos.append(
                "perspectiva com fato e sem dim_calendario: as "
                "medidas de tempo (mês, ano, dia útil) ficam sem o "
                "calendário na tela — inclua dim_calendario ou "
                "aceite a visão sem tempo de propósito")
        perspectivas.append({
            "nome": str(nome_p),
            "descricao": str(cfg.get("descricao") or ""),
            "objetos": objetos, "medidas": medidas,
            "avisos": avisos})
    pastas = []
    for tabela, colunas in pastas_declaradas(projeto).items():
        itens, avisos_pasta = [], []
        if isinstance(colunas, dict):
            for coluna, cfg_col in colunas.items():
                cfg_col = cfg_col if isinstance(cfg_col, dict) \
                    else {"pasta": cfg_col}
                ordem = cfg_col.get("ordem")
                if ordem is not None and (isinstance(ordem, bool)
                                          or not isinstance(ordem, int)):
                    avisos_pasta.append(
                        f"ordem de '{coluna}' precisa ser número inteiro "
                        f"(veio {ordem!r}); ignorada, a coluna vai para o "
                        "fim da pasta")
                    ordem = None
                itens.append({
                    "coluna": str(coluna),
                    "pasta": str(cfg_col.get("pasta") or ""),
                    "ordem": ordem,
                    "oculta": bool(cfg_col.get("oculta"))})
        # ordem declarada manda; sem ordem vai para o fim, por nome
        itens.sort(key=lambda i: (i["ordem"] is None,
                                  i["ordem"] if isinstance(
                                      i["ordem"], int) else 0,
                                  i["coluna"]))
        pastas.append({"tabela": str(tabela), "itens": itens,
                       "avisos": avisos_pasta})
    return {"projeto": nome, "perspectivas": perspectivas,
            "pastas": pastas}


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Perspectivas e pastas de exibição — "
              f"{estrutura['projeto']}", "",
              "Declarado em `modelo.perspectivas` / "
              "`modelo.pastas_exibicao`. Os dois só organizam o "
              "painel de campos do Power BI publicado: Parquet, "
              "Excel, HTML e painel não mudam e as medidas DAX "
              "oficiais também não.", "",
              "> ⚠ Em linguagem simples: perspectiva é uma **visão "
              "organizada** do modelo (só os objetos daquela "
              "audiência na tela) e pasta de exibição é a gaveta "
              "onde cada campo mora no painel. **Perspectiva não é "
              "segurança**: quem tem acesso ao modelo continua "
              "vendo tudo fora dela — para restringir de verdade, "
              "declare papéis de segurança (RLS/OLS). Objeto "
              "**oculto continua no modelo**: some da tela, mas a "
              "medida que usa a coluna oculta continua funcionando "
              "— ocultar não é apagar nem proteger.", ""]
    for perspectiva in estrutura["perspectivas"]:
        linhas += [f"## Perspectiva `{perspectiva['nome']}`", ""]
        if perspectiva["descricao"]:
            linhas += [perspectiva["descricao"], ""]
        linhas += ["No Power BI (Tabular Editor ou Modelagem → "
                   "Perspectivas): crie a perspectiva e marque só "
                   "os objetos abaixo, na ordem declarada.", ""]
        for objeto in perspectiva["objetos"]:
            colunas = ", ".join(f"`{c}`" for c in objeto["colunas"]) \
                or "todas as colunas publicadas"
            linhas.append(f"- **Tabela `{objeto['tabela']}`**: "
                          f"{colunas}")
        if perspectiva.get("medidas"):
            linhas.append("- **Medidas** (marque só estas; medida "
                          "fora da lista fica fora da perspectiva): "
                          + ", ".join(f"`[{m}]`"
                                      for m in perspectiva["medidas"]))
        linhas += [f"- ⚠ {aviso}" for aviso in perspectiva["avisos"]]
        linhas.append("")
    for pasta in estrutura["pastas"]:
        linhas += [f"## Pastas de exibição de `{pasta['tabela']}`", "",
                   "Em cada coluna (Propriedades → Pasta de "
                   "exibição / Ocultar), aplique:", ""]
        for item in pasta["itens"]:
            partes = []
            if item["pasta"]:
                partes.append(f"pasta `{item['pasta']}`")
            if item["ordem"] is not None:
                partes.append(f"ordem {item['ordem']}")
            if item["oculta"]:
                partes.append("**oculta** (some da tela, continua "
                              "no modelo)")
            linhas.append(f"- `{item['coluna']}`: "
                          + (", ".join(partes) or "sem pasta"))
        linhas += [f"- ⚠ {aviso}" for aviso in pasta.get("avisos") or []]
        linhas.append("")
    return "\n".join(linhas).rstrip() + "\n"


def escrever_perspectivas(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_perspectivas_pastas.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
