"""Métricas/goals (scorecards) declarados do Power BI.

Antes, declarar ``modelo.metricas`` era ignorado em silêncio:
scorecard sobre a medida restrita (``Custo total`` oculto para o
papel vendedor) passava, e quem montava na mão criava o painel de
metas que mostra o valor restrito — e o atingimento dele — para
quem o papel esconde. Métrica/goal é superfície de leitura
compartilhada (scorecard abre para o time, check-in avisa por
e-mail/Teams e o status sai do relatório), então fura a segurança
por medida sem passar pela tela do relatório.

Agora o declarado vira instrução conferida (anti-adivinhação:
medida, papel que vê e papel responsável só valem se declarados):

.. code-block:: yaml

    modelo:
      metricas:
        painel_diretoria:          # scorecard
          descricao: Metas do trimestre da diretoria
          papeis: [diretoria]      # quem vê o scorecard
          objetivos:
            valor_do_trimestre:
              descricao: Valor vendido no trimestre
              medida: Valor total  # nome exato do catálogo
              alvo: 1000000        # número finito
              direcao: maior_melhor  # maior_melhor | menor_melhor
              responsavel_papel: diretoria
              filtros:
                dim_regiao.regiao: [Sul]

Responsável é **papel declarado**, nunca e-mail/nome no YAML:
dado pessoal no repositório envelhece sem avisar (pessoa sai da
empresa e continua dona da meta e recebendo check-in); quem é o
dono é resolvido no Power BI a partir do papel/grupo.

Limites honestos, repetidos no guia e no arquivo gerado: métrica/
goal só existe no Power BI publicado — Parquet, Excel, HTML,
painel e as medidas DAX oficiais não mudam. Scorecard **não é
segurança**: quem vê o objetivo vê o valor e o atingimento da
medida, e check-in/status pode sair por e-mail/Teams sem RLS/OLS
junto — por isso objetivo sobre medida oculta para qualquer
papel que vê o scorecard ou para o papel responsável, campo cru
(``fato_vendas.custo``) e filtro sobre a coluna por trás de
medida oculta ou objeto OLS oculto reprovam na configuração.
Alvo é número declarado, não medida: meta que muda sozinha com o
dado esconderia o desvio que o scorecard existe para mostrar.
"""
from pathlib import Path


def metricas_declaradas(projeto) -> dict:
    modelo = (projeto or {}).get("modelo")
    if not isinstance(modelo, dict):
        return {}
    metricas = modelo.get("metricas")
    return metricas if isinstance(metricas, dict) else {}


def montar_metricas(nome, projeto) -> dict:
    scorecards = []
    for nome_s, cfg in metricas_declaradas(projeto).items():
        cfg = cfg if isinstance(cfg, dict) else {}
        objetivos = []
        bruto = cfg.get("objetivos")
        if isinstance(bruto, dict):
            for nome_o, cfg_o in bruto.items():
                cfg_o = cfg_o if isinstance(cfg_o, dict) else {}
                filtros = []
                bruto_f = cfg_o.get("filtros")
                if isinstance(bruto_f, dict):
                    for campo, valores in bruto_f.items():
                        tabela, _, coluna = str(campo).partition(".")
                        if not isinstance(valores, list):
                            valores = [valores]
                        filtros.append({"tabela": tabela,
                                        "coluna": coluna,
                                        "valores": list(valores)})
                objetivos.append({
                    "nome": str(nome_o),
                    "descricao": str(cfg_o.get("descricao") or ""),
                    "medida": str(cfg_o.get("medida") or ""),
                    "alvo": cfg_o.get("alvo"),
                    "direcao": str(cfg_o.get("direcao") or ""),
                    "responsavel_papel": str(
                        cfg_o.get("responsavel_papel") or ""),
                    "filtros": filtros})
        scorecards.append({
            "nome": str(nome_s),
            "descricao": str(cfg.get("descricao") or ""),
            "papeis": [str(p) for p in cfg.get("papeis") or []],
            "objetivos": objetivos})
    return {"projeto": nome, "scorecards": scorecards}


def renderizar_md(estrutura: dict) -> str:
    linhas = [f"# Métricas e goals (scorecards) — "
              f"{estrutura['projeto']}", "",
              "Declarado em `modelo.metricas`. Scorecard só "
              "existe no Power BI publicado: Parquet, Excel, "
              "HTML e painel não mudam e as medidas DAX "
              "oficiais também não.", "",
              "> ⚠ Em linguagem simples: métrica/goal é a "
              "**meta acompanhada** num painel (scorecard): "
              "valor atual, alvo e atingimento de cada "
              "objetivo, com check-in de status. Quem vê o "
              "scorecard vê o valor da medida do objetivo, e "
              "o status pode sair por e-mail/Teams — sem a "
              "segurança (RLS/OLS) junto. Scorecard **não é "
              "segurança**. Por isso objetivo sobre medida "
              "oculta para papel que vê o painel ou para o "
              "papel responsável, campo cru e filtro sobre a "
              "coluna por trás de medida oculta ou objeto OLS "
              "oculto reprovam na configuração: o painel de "
              "metas não entrega o que o papel esconde. "
              "Responsável é papel declarado, nunca e-mail "
              "no arquivo de configuração.", ""]
    for scorecard in estrutura["scorecards"]:
        linhas += [f"## Scorecard `{scorecard['nome']}`", ""]
        if scorecard["descricao"]:
            linhas += [scorecard["descricao"], ""]
        linhas += [
            "No Power BI: crie o scorecard (Métricas → Novo "
            "scorecard) com os objetivos abaixo e compartilhe "
            "só com o(s) papel(is) declarado(s).", "",
            "- Papel(is) que vê(em): "
            + ", ".join(f"`{p}`" for p in scorecard["papeis"]),
            ""]
        for objetivo in scorecard["objetivos"]:
            direcao = ("maior é melhor"
                       if objetivo["direcao"] == "maior_melhor"
                       else "menor é melhor")
            linhas += [f"### Objetivo `{objetivo['nome']}`", ""]
            if objetivo["descricao"]:
                linhas += [objetivo["descricao"], ""]
            linhas += [
                f"- Medida: `{objetivo['medida']}`",
                f"- Alvo: **{objetivo['alvo']}** ({direcao})",
                "- Papel responsável: "
                f"`{objetivo['responsavel_papel']}`"]
            for filtro in objetivo["filtros"]:
                valores = ", ".join(
                    repr(v) for v in filtro["valores"])
                linhas.append(
                    f"- Filtro `{filtro['tabela']}"
                    f"[{filtro['coluna']}]` em: {valores}")
            linhas += [
                "- ⚠ Valor e atingimento aparecem para todo "
                "papel que vê o scorecard e o check-in pode "
                "sair do Power BI: confira se a medida pode "
                "ser vista por esse(s) papel(is).", ""]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_metricas(estrutura: dict, pasta, nome) -> Path:
    caminho = Path(pasta) / f"{nome}_metricas_goals.md"
    caminho.write_text(renderizar_md(estrutura), encoding="utf-8")
    return caminho
