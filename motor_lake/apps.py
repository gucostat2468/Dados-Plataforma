"""Apps e audiências declarados do Power BI.

Antes, declarar ``modelo.apps`` era ignorado em silêncio: app com
audiência sobre a medida restrita (``Custo total`` oculto para o
papel vendedor) passava, e quem montava na mão publicava o app que
mostra o valor restrito para quem o papel esconde. App é a
superfície de distribuição: audiência decide quem abre o quê, e
quem abre o app vê as páginas/medidas da audiência — audiência
**não é segurança** (não restringe linha nem coluna; quem tem o
app e o modelo por trás pode chegar ao dado), então audiência com
medida oculta para qualquer papel dela fura a segurança por
medida sem passar pela tela do relatório.

Agora o declarado vira instrução conferida (anti-adivinhação:
medida, página e papel só valem se declarados):

.. code-block:: yaml

    modelo:
      apps:
        app_vendas:                # app publicado
          descricao: App da equipe de vendas
          audiencias:
            equipe:                # quem abre esta audiência
              papeis: [vendedor]   # papéis de seguranca.papeis
              paginas: [Resumo]    # páginas visíveis
              medidas: [Valor total]  # nome exato do catálogo
              filtros:
                dim_regiao.regiao: [Sul]
            diretoria:
              papeis: [diretoria]
              medidas: [Valor total, Custo total]

Audiência é **papel declarado**, nunca e-mail/nome/grupo no YAML:
dado pessoal no repositório envelhece sem avisar (pessoa sai da
empresa e continua abrindo o app); quem entra é resolvido no
Power BI a partir do papel/grupo.

Limites honestos, repetidos no guia e no arquivo gerado: app só
existe no Power BI publicado — Parquet, Excel, HTML, painel e as
medidas DAX oficiais não mudam. Audiência **não é segurança**:
ela esconde página, não dado — RLS/OLS continua sendo a trava.
Por isso medida oculta para papel da audiência, campo cru
(``fato_vendas.custo``) e filtro sobre a coluna por trás de
medida oculta ou objeto OLS oculto reprovam na configuração.
"""
from pathlib import Path


def apps_declarados(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    apps = modelo.get("apps")
    return apps if isinstance(apps, dict) else {}


def montar_apps(nome, projeto) -> dict:
    apps = []
    for nome_a, cfg in apps_declarados(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        audiencias = []
        bruto = cfg.get("audiencias")
        if isinstance(bruto, dict):
            for nome_au, cfg_au in bruto.items():
                cfg_au = cfg_au if isinstance(cfg_au, dict) else {}
                filtros = []
                bruto_f = cfg_au.get("filtros")
                if isinstance(bruto_f, dict):
                    for campo, valores in bruto_f.items():
                        tabela, _, coluna = str(campo).partition(".")
                        if not isinstance(valores, list):
                            valores = [valores]
                        filtros.append({"tabela": tabela,
                                        "coluna": coluna,
                                        "valores": list(valores)})
                audiencias.append({
                    "nome": str(nome_au),
                    "descricao": str(cfg_au.get("descricao") or ""),
                    "papeis": [str(p) for p in
                               cfg_au.get("papeis") or []],
                    "paginas": [str(p) for p in
                                cfg_au.get("paginas") or []],
                    "medidas": [str(m) for m in
                                cfg_au.get("medidas") or []],
                    "filtros": filtros})
        apps.append({
            "nome": str(nome_a),
            "descricao": str(cfg.get("descricao") or ""),
            "audiencias": audiencias})
    return {"projeto": nome, "apps": apps}


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Apps e audiências — {estrutura['projeto']}", "",
              "Declarado em `modelo.apps`. App só existe no "
              "Power BI publicado: Parquet, Excel, HTML e "
              "painel não mudam e as medidas DAX oficiais "
              "também não.", "",
              "> ⚠ Em linguagem simples: app é o **pacote "
              "publicado** do relatório e audiência é quem "
              "abre cada parte dele. Audiência esconde "
              "página, **não é segurança**: não restringe "
              "linha nem coluna, e quem abre a audiência vê "
              "o valor das medidas dela. A trava continua "
              "sendo RLS/OLS. Por isso medida oculta para "
              "papel da audiência, campo cru e filtro sobre "
              "a coluna por trás de medida oculta ou objeto "
              "OLS oculto reprovam na configuração: o app "
              "não entrega o que o papel esconde. Audiência "
              "é papel declarado, nunca e-mail na "
              "configuração.", ""]
    for app in estrutura["apps"]:
        linhas += [f"## App `{app['nome']}`", ""]
        if app["descricao"]:
            linhas += [app["descricao"], ""]
        linhas += [
            "No Power BI: publique o app (Criar app) e monte "
            "cada audiência abaixo só com o(s) papel(is) "
            "declarado(s).", ""]
        for audiencia in app["audiencias"]:
            linhas += [f"### Audiência `{audiencia['nome']}`", ""]
            if audiencia["descricao"]:
                linhas += [audiencia["descricao"], ""]
            linhas += [
                "- Papel(is) que abre(m): "
                + ", ".join(f"`{p}`"
                            for p in audiencia["papeis"])]
            if audiencia["paginas"]:
                linhas.append(
                    "- Páginas visíveis: "
                    + ", ".join(f"`{p}`"
                                for p in audiencia["paginas"]))
            for medida in audiencia["medidas"]:
                linhas.append(f"- Medida: `{medida}`")
            for filtro in audiencia["filtros"]:
                valores = ", ".join(
                    repr(v) for v in filtro["valores"])
                linhas.append(
                    f"- Filtro `{filtro['tabela']}"
                    f"[{filtro['coluna']}]` em: {valores}")
            linhas += [
                "- ⚠ Quem abre a audiência vê o valor das "
                "medidas dela: confira se cada medida pode "
                "ser vista por esse(s) papel(is). Audiência "
                "não substitui RLS/OLS.", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_apps(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_apps_audiencias.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
