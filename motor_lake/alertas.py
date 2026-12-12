"""Alertas de dados e assinaturas declarados (Power BI).

Antes, declarar ``modelo.alertas`` ou ``modelo.assinaturas`` era
ignorado em silêncio: alerta sobre a medida restrita (``Custo
total`` oculto para o papel vendedor) passava, e quem montava na
mão criava o aviso que entrega o valor restrito por e-mail/Teams
para quem o papel esconde — o alerta e a assinatura são justamente
as superfícies que **saem** do Power BI (foto do relatório e valor
da medida vão para a caixa de entrada), então furam a segurança por
medida sem passar pela tela. Assinatura com filtro sobre a coluna
por trás da medida oculta idem: a foto enviada gravava o recorte.

Agora o declarado vira instrução conferida (anti-adivinhação:
medida, papel destinatário e filtro só valem se declarados):

.. code-block:: yaml

    modelo:
      alertas:
        valor_alto:
          descricao: Avisar quando o valor do dia passar do limite
          medida: Valor total
          condicao: acima_de        # acima_de | abaixo_de
          limite: 100000
          papeis: [diretoria]       # papéis de seguranca.papeis
      assinaturas:
        resumo_semanal:
          descricao: Foto da visão geral toda semana
          pagina: Visão geral
          frequencia: semanal       # diaria | semanal | mensal
          papeis: [diretoria]
          medidas: [Valor total]    # o que a foto mostra (opcional)
          filtros:
            dim_regiao.regiao: [Sul]

Destinatário é **papel declarado**, nunca e-mail no YAML: endereço
pessoal no repositório é dado pessoal versionado e envelhece sem
avisar (pessoa sai da empresa e continua recebendo a foto); quem
recebe é resolvido no Power BI a partir do papel/grupo.

Limites honestos, repetidos no guia e no arquivo gerado: alerta e
assinatura só existem no Power BI publicado — Parquet, Excel, HTML,
painel e as medidas DAX oficiais não mudam. O valor/foto **sai** do
Power BI (e-mail, Teams, notificação): quem recebe pode encaminhar,
e a foto não carrega RLS/OLS junto — por isso alerta/assinatura
sobre medida oculta para o papel destinatário, ou filtro sobre a
coluna por trás dela ou objeto OLS oculto, reprovam na
configuração. Alerta só dispara na atualização dos dados (não é
tempo real) e assinatura fotografa a página do jeito que ela está
na hora do envio.
"""
from pathlib import Path


def alertas_declarados(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    alertas = modelo.get("alertas")
    return alertas if isinstance(alertas, dict) else {}


def assinaturas_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    assinaturas = modelo.get("assinaturas")
    return assinaturas if isinstance(assinaturas, dict) else {}


def montar_alertas(nome, projeto) -> dict:
    alertas = []
    for nome_a, cfg in alertas_declarados(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        alertas.append({
            "nome": str(nome_a),
            "descricao": str(cfg.get("descricao") or ""),
            "medida": str(cfg.get("medida") or ""),
            "condicao": str(cfg.get("condicao") or ""),
            "limite": cfg.get("limite"),
            "papeis": [str(p) for p in cfg.get("papeis") or []]})
    assinaturas = []
    for nome_s, cfg in assinaturas_declaradas(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        filtros = []
        bruto = cfg.get("filtros")
        if isinstance(bruto, dict):
            for campo, valores in bruto.items():
                tabela, _, coluna = str(campo).partition(".")
                if not isinstance(valores, list):
                    valores = [valores]
                filtros.append({"tabela": tabela, "coluna": coluna,
                                "valores": list(valores)})
        assinaturas.append({
            "nome": str(nome_s),
            "descricao": str(cfg.get("descricao") or ""),
            "pagina": str(cfg.get("pagina") or ""),
            "frequencia": str(cfg.get("frequencia") or ""),
            "papeis": [str(p) for p in cfg.get("papeis") or []],
            "medidas": [str(m) for m in cfg.get("medidas") or []],
            "filtros": filtros})
    return {"projeto": nome, "alertas": alertas,
            "assinaturas": assinaturas}


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Alertas de dados e assinaturas — "
              f"{estrutura['projeto']}", "",
              "Declarado em `modelo.alertas` / "
              "`modelo.assinaturas`. Os dois só existem no Power "
              "BI publicado: Parquet, Excel, HTML e painel não "
              "mudam e as medidas DAX oficiais também não.", "",
              "> ⚠ Em linguagem simples: alerta de dados é o "
              "**aviso automático** quando uma medida cruza o "
              "limite (ele só confere na atualização dos dados, "
              "não é tempo real); assinatura é a **foto da "
              "página enviada** por e-mail/Teams na frequência "
              "declarada. Nos dois casos o valor/foto **sai do "
              "Power BI** e pode ser encaminhado — a foto não "
              "carrega a segurança (RLS/OLS) junto. Por isso "
              "alerta ou assinatura sobre medida oculta para o "
              "papel destinatário, e filtro sobre a coluna por "
              "trás de medida oculta ou objeto OLS oculto, "
              "reprovam na configuração: o aviso não entrega o "
              "que o papel esconde. Destinatário é papel "
              "declarado, nunca e-mail no arquivo de "
              "configuração.", ""]
    for alerta in estrutura["alertas"]:
        linhas += [f"## Alerta `{alerta['nome']}`", ""]
        if alerta["descricao"]:
            linhas += [alerta["descricao"], ""]
        condicao = ("acima de" if alerta["condicao"] == "acima_de"
                    else "abaixo de")
        linhas += [
            "No Power BI: no visual/cartão da medida, crie o "
            "alerta de dados (… → Gerenciar alertas) com a regra "
            "abaixo e os destinatários do(s) papel(is) "
            "declarado(s).", "",
            f"- Medida: `{alerta['medida']}` {condicao} "
            f"**{alerta['limite']}**",
            "- Papel(is) destinatário(s): "
            + ", ".join(f"`{p}`" for p in alerta["papeis"]),
            "- ⚠ O alerta entrega o valor da medida fora do "
            "Power BI (e-mail/notificação) e só dispara depois "
            "da atualização dos dados.", ""]
    for assinatura in estrutura["assinaturas"]:
        linhas += [f"## Assinatura `{assinatura['nome']}` "
                   f"(página `{assinatura['pagina']}`)", ""]
        if assinatura["descricao"]:
            linhas += [assinatura["descricao"], ""]
        linhas += [
            "No Power BI: na página declarada, crie a assinatura "
            "(Assinar) com a frequência e os destinatários do(s) "
            "papel(is) abaixo.", "",
            f"- Frequência: **{assinatura['frequencia']}**",
            "- Papel(is) destinatário(s): "
            + ", ".join(f"`{p}`" for p in assinatura["papeis"])]
        if assinatura["medidas"]:
            linhas.append("- Medidas na foto: " + ", ".join(
                f"`{m}`" for m in assinatura["medidas"]))
        for filtro in assinatura["filtros"]:
            valores = ", ".join(repr(v) for v in filtro["valores"])
            linhas.append(f"- Filtro `{filtro['tabela']}"
                          f"[{filtro['coluna']}]` em: {valores}")
        linhas += [
            "- ⚠ A foto enviada pode ser encaminhada e não "
            "carrega RLS/OLS: confira se a página inteira pode "
            "sair para esse(s) papel(is).", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_alertas(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_alertas_assinaturas.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
