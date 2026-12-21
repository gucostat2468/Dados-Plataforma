"""Funcionalidades 1–6 do painel/produto (sem servidor vivo — item 7 fora).

Tudo aqui é genérico por projeto e declarativo no YAML:

1. Filtro cruzado completo + visão salva: o painel HTML aplica TODOS
   os filtros ativos (um por dimensão) a todos os cartões que têm a
   dimensão, e a visão (filtros + medida de cada cartão) fica na URL
   (#visao=...) e em localStorage — reabrir restaura do mesmo jeito.
2. Detalhe ao clicar: cada relatório publicado pode trazer as linhas
   por trás do agregado (amostra limitada e declarada, mascarada),
   para o clique abrir a investigação sem sair do painel.
3. Alerta de regra de negócio: regra declarada sobre métrica
   semântica gera aviso pronto (texto p/ WhatsApp + resumo do cartão).
   Nenhuma mensagem é enviada por conta própria.
4. Camada semântica: indicador definido uma vez (dono, fórmula,
   unidade, formato); painel, relatório, DAX e API leem a mesma
   definição e divergência reprova a publicação.
5. Agendamento com histórico: cron declarado + comparação com a
   rodada anterior; aviso só quando a variação passa do limiar.
6. API da camada gold: leitura dos números conferidos com token,
   paginação e erro padronizado. É uma API de leitura sobre os
   artefatos publicados — não é o painel vivo (item 7, fora).

Nenhum número é inventado: sem declaração, o recurso declara ausência.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuração declarativa (projeto.funcionalidades / metricas_semanticas /
# alertas_negocio / agendamento / api_gold)
# ---------------------------------------------------------------------------

LIMITE_DETALHE_PADRAO = 100
LIMITE_DETALHE_MAXIMO = 1000
FORMATOS = ("moeda", "percentual", "inteiro", "decimal")
AGREGACOES = ("soma", "media", "minimo", "maximo", "contagem", "distintos")
OPERADORES = (">", ">=", "<", "<=", "==", "!=")


def _mapa(valor):
    return valor if isinstance(valor, dict) else {}


def configuracao_funcionalidades(projeto) -> dict:
    """Lê ``funcionalidades`` do projeto com padrões declarados."""
    cfg = _mapa((projeto or {}).get("funcionalidades"))
    detalhe = cfg.get("detalhe_ao_clicar", True)
    if isinstance(detalhe, dict):
        detalhe_ativo = detalhe.get("ativo", True) is not False
        limite = detalhe.get("limite", LIMITE_DETALHE_PADRAO)
    else:
        detalhe_ativo = detalhe is not False
        limite = LIMITE_DETALHE_PADRAO
    if not isinstance(limite, int) or isinstance(limite, bool) \
            or limite < 1:
        limite = LIMITE_DETALHE_PADRAO
    return {
        "filtro_cruzado": cfg.get("filtro_cruzado", True) is not False,
        "visoes_salvas": cfg.get("visoes_salvas", True) is not False,
        "detalhe_ao_clicar": bool(detalhe_ativo),
        "limite_detalhe": min(limite, LIMITE_DETALHE_MAXIMO),
    }


def metricas_semanticas_declaradas(projeto) -> dict:
    bruto = _mapa((projeto or {}).get("metricas_semanticas"))
    return {str(nome): _mapa(cfg) for nome, cfg in bruto.items()}


def alertas_negocio_declarados(projeto) -> dict:
    bruto = _mapa((projeto or {}).get("alertas_negocio"))
    return {str(nome): _mapa(cfg) for nome, cfg in bruto.items()}


def agendamento_declarado(projeto) -> dict:
    return _mapa((projeto or {}).get("agendamento"))


def api_gold_declarada(projeto) -> dict:
    return _mapa((projeto or {}).get("api_gold"))


# ---------------------------------------------------------------------------
# 4. Camada semântica de métricas
# ---------------------------------------------------------------------------

def _numero(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool) \
        and math.isfinite(valor)


def agregar(valores, agregacao):
    """Agrega valores numéricos já publicados (nunca inventa número)."""
    nums = [float(v) for v in valores if _numero(v)]
    if agregacao == "contagem":
        return len(list(valores))
    if agregacao == "distintos":
        return len({str(v) for v in valores if v is not None})
    if not nums:
        return None
    if agregacao == "soma":
        return sum(nums)
    if agregacao == "media":
        return sum(nums) / len(nums)
    if agregacao == "minimo":
        return min(nums)
    if agregacao == "maximo":
        return max(nums)
    raise ValueError(f"agregação desconhecida: {agregacao!r}")


def formula_dax_metrica(nome, cfg) -> str:
    """DAX oficial da métrica semântica, da mesma definição do painel/API."""
    fato = str(cfg.get("fato") or "")
    coluna = str(cfg.get("coluna") or "")
    agg = str(cfg.get("agregacao") or "soma")
    rotulo = str(cfg.get("rotulo") or nome)
    tab = f"'{fato}'" if re.search(r"[^A-Za-z0-9_]", fato) else fato
    ref = f"{tab}[{coluna}]" if coluna else tab
    funcao = {"soma": f"SUM({ref})", "media": f"AVERAGE({ref})",
              "minimo": f"MIN({ref})", "maximo": f"MAX({ref})",
              "contagem": f"COUNTROWS({tab})",
              "distintos": f"DISTINCTCOUNT({ref})"}[agg]
    return f"{rotulo} = {funcao}"


def calcular_metricas_semanticas(projeto, relatorios_publicados,
                                 fatos_publicados=None) -> dict:
    """Valor de cada métrica semântica a partir do publicado.

    Fonte, nesta ordem: fato publicado (coluna declarada) ou relatório
    publicado que já traz a medida com o mesmo nome. Sem fonte, a
    métrica declara ausência com motivo — nunca um número inventado.
    """
    fatos_publicados = fatos_publicados or {}
    saida = {}
    for nome, cfg in metricas_semanticas_declaradas(projeto).items():
        agg = str(cfg.get("agregacao") or "soma")
        fato, coluna = cfg.get("fato"), cfg.get("coluna")
        valor, fonte, motivo = None, "", ""
        linhas_fato = fatos_publicados.get(fato) if fato else None
        if isinstance(linhas_fato, list) and coluna:
            if any(isinstance(l, dict) and coluna in l for l in linhas_fato):
                valores = [l.get(coluna) for l in linhas_fato
                           if isinstance(l, dict)]
                valor = agregar(valores, agg) \
                    if agg != "contagem" else len(linhas_fato)
                if valor is not None:
                    fonte = f"fato publicado {fato}.{coluna} ({agg})"
                elif any(isinstance(v, str) and "***" in v for v in valores):
                    # salario_* mascarado (LGPD) no publicado: ausência
                    # NOMEADA, e o relatório agregado ainda pode fechar
                    # o número abaixo — antes a fonte era marcada mesmo
                    # sem valor e a garantia reprovava sem apontar o
                    # mascaramento (A2)
                    motivo = (f"coluna {coluna!r} está mascarada por "
                              f"privacidade (LGPD) no fato publicado "
                              f"{fato!r}: o valor individual não é "
                              "publicado; agregue por um relatório "
                              "publicado ou declare a métrica sobre ele")
                else:
                    motivo = (f"coluna {coluna!r} sem valor numérico no "
                              f"fato publicado {fato!r}")
            else:
                motivo = f"coluna {coluna!r} não está no fato publicado {fato!r}"
        if valor is None and not fonte:
            for rel_id, rel in (relatorios_publicados or {}).items():
                linhas = (rel or {}).get("linhas") or []
                medidas = {m.get("nome") for m in (rel or {}).get("medidas") or []
                           if isinstance(m, dict)}
                if nome in medidas and linhas:
                    # relatório já agregado: só soma/contagem de medida
                    # aditiva fecha; média de médias seria número errado
                    if agg in ("soma", "contagem"):
                        valor = agregar([l.get(nome) for l in linhas
                                         if isinstance(l, dict)], agg)
                        if valor is not None:
                            fonte = f"relatório publicado {rel_id}.{nome} ({agg})"
                    else:
                        motivo = (f"métrica {agg} não pode ser recalculada de "
                                  f"relatório já agregado ({rel_id}); declare "
                                  "fato+coluna na definição")
                    break
            if valor is None and not motivo:
                motivo = ("sem fato+coluna publicado nem relatório com a "
                          "medida: valor não inventado")
        saida[nome] = {
            "nome": nome,
            "rotulo": str(cfg.get("rotulo") or nome),
            "descricao": str(cfg.get("descricao") or ""),
            "dono": str(cfg.get("dono") or ""),
            "unidade": str(cfg.get("unidade") or ""),
            "formato": cfg.get("formato") if cfg.get("formato") in FORMATOS
                       else "decimal",
            "agregacao": agg, "fato": fato, "coluna": coluna,
            "dimensoes": [str(d) for d in (cfg.get("dimensoes") or [])],
            "valor": valor, "fonte": fonte,
            "motivo_ausencia": "" if valor is not None else motivo,
            "dax": formula_dax_metrica(nome, cfg) if fato else "",
        }
    return saida


def conferir_camada_semantica(projeto, metricas, *, dax_texto="",
                              painel_manifesto=None) -> list:
    """Trava: painel, DAX e API leem a MESMA definição; divergiu, reprova."""
    problemas = []
    declaradas = metricas_semanticas_declaradas(projeto)
    for nome, cfg in declaradas.items():
        metrica = (metricas or {}).get(nome)
        if not isinstance(metrica, dict):
            problemas.append(f"camada semântica: métrica {nome!r} declarada "
                             "sem valor/ausência no artefato publicado")
            continue
        for campo in ("dono", "formato", "unidade"):
            if str(metrica.get(campo) or "") != str(cfg.get(campo) or "") \
                    and not (campo == "formato" and not cfg.get(campo)):
                problemas.append(
                    f"camada semântica: {nome}.{campo} diverge da definição "
                    f"({metrica.get(campo)!r} × {cfg.get(campo)!r})")
        if metrica.get("valor") is None and not metrica.get("motivo_ausencia"):
            problemas.append(f"camada semântica: {nome} sem valor e sem "
                             "motivo de ausência declarado")
        if dax_texto and metrica.get("dax") \
                and metrica["dax"] not in dax_texto:
            problemas.append(f"camada semântica: DAX de {nome!r} não está "
                             "no dicionário entregue (definição divergente)")
    if painel_manifesto is not None:
        no_painel = {m.get("nome"): m for m in
                     (painel_manifesto.get("metricas_semanticas") or [])
                     if isinstance(m, dict)}
        for nome, metrica in (metricas or {}).items():
            do_painel = no_painel.get(nome)
            if do_painel is None:
                problemas.append(f"camada semântica: {nome!r} fora do "
                                 "manifesto do painel")
            elif do_painel.get("valor") != metrica.get("valor"):
                problemas.append(
                    f"camada semântica: valor de {nome!r} no painel "
                    f"({do_painel.get('valor')!r}) diverge do publicado "
                    f"({metrica.get('valor')!r})")
    return problemas


# ---------------------------------------------------------------------------
# 3. Alerta de regra de negócio (mecanismo + prova, sem enviar nada)
# ---------------------------------------------------------------------------

def _comparar(valor, operador, limite):
    return {">": valor > limite, ">=": valor >= limite,
            "<": valor < limite, "<=": valor <= limite,
            "==": valor == limite, "!=": valor != limite}[operador]


def formatar_valor(valor, formato):
    if valor is None:
        return "sem valor publicado"
    if formato == "moeda":
        return f"R$ {valor:,.2f}".replace(",", "X").replace(".", ",") \
            .replace("X", ".")
    if formato == "percentual":
        return f"{valor * 100:.1f}%".replace(".", ",")
    if formato == "inteiro":
        return f"{valor:,.0f}".replace(",", ".")
    return f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def avaliar_alertas_negocio(projeto, metricas, *, projeto_nome="",
                            periodo="") -> list:
    """Avalia regras declaradas sobre as métricas semânticas publicadas.

    Devolve um aviso por regra disparada, com texto pronto para
    WhatsApp e resumo do cartão. NÃO envia mensagem: quem decide
    enviar é o Gustavo (ou o agendamento que ele aprovar).
    """
    avisos = []
    for nome, cfg in alertas_negocio_declarados(projeto).items():
        metrica_nome = str(cfg.get("metrica") or "")
        metrica = (metricas or {}).get(metrica_nome) or {}
        valor, limite = metrica.get("valor"), cfg.get("limite")
        operador = str(cfg.get("operador") or ">")
        if not _numero(valor) or not _numero(limite) \
                or operador not in OPERADORES:
            avisos.append({
                "alerta": nome, "disparado": False,
                "motivo": ("métrica sem valor publicado ou regra "
                           "incompleta: alerta não avaliado, sem chute"),
                "metrica": metrica_nome, "valor": valor, "limite": limite,
                "operador": operador})
            continue
        disparado = _comparar(float(valor), operador, float(limite))
        rotulo = metrica.get("rotulo") or metrica_nome
        formato = metrica.get("formato") or "decimal"
        titulo = str(cfg.get("titulo") or nome.replace("_", " "))
        texto = ""
        if disparado:
            texto = (
                f"⚠️ {titulo} — {projeto_nome or 'projeto'}\n"
                f"{rotulo}: {formatar_valor(valor, formato)} "
                f"(regra: {operador} {formatar_valor(limite, formato)}"
                f"{'; ' + periodo if periodo else ''}).\n"
                f"{cfg.get('mensagem') or 'Confira o cartão no painel antes de decidir.'}\n"
                "Resumo do cartão: abra o painel HTML do projeto, o "
                "filtro e o detalhe ao clicar mostram as linhas por "
                "trás do número.")
        avisos.append({
            "alerta": nome, "titulo": titulo, "disparado": disparado,
            "metrica": metrica_nome, "rotulo": rotulo, "valor": valor,
            "limite": limite, "operador": operador, "formato": formato,
            "severidade": str(cfg.get("severidade") or "alerta"),
            "texto_whatsapp": texto,
            "resumo_cartao": (f"{rotulo} = {formatar_valor(valor, formato)}"
                              if disparado else ""),
            "motivo": "" if disparado else "regra avaliada e não disparada",
        })
    return avisos


# ---------------------------------------------------------------------------
# 5. Agendamento com histórico (sem Airflow)
# ---------------------------------------------------------------------------

_CRON_CAMPO = re.compile(r"^(\*|\d+)([-/]\d+)?(,\d+([-/]\d+)?)*$")


def cron_valido(expressao) -> bool:
    partes = str(expressao or "").strip().split()
    return len(partes) == 5 and all(_CRON_CAMPO.match(p) for p in partes)


def comparar_rodadas(anterior, atual, *, limiar_percentual=5.0) -> dict:
    """Compara métricas da rodada atual com a anterior.

    Aviso só quando a variação relativa passa do limiar declarado
    (ou métrica nova/sumida). Sem rodada anterior, declara ausência.
    """
    anterior = _mapa(anterior)
    atual = _mapa(atual)
    mudancas = []
    for nome in sorted(set(anterior) | set(atual)):
        antes = (anterior.get(nome) or {}).get("valor") \
            if isinstance(anterior.get(nome), dict) else anterior.get(nome)
        agora = (atual.get(nome) or {}).get("valor") \
            if isinstance(atual.get(nome), dict) else atual.get(nome)
        if not _numero(antes) or not _numero(agora):
            if antes != agora:
                mudancas.append({"metrica": nome, "antes": antes,
                                 "agora": agora, "variacao_pct": None,
                                 "relevante": True,
                                 "motivo": "métrica nova, sumida ou sem "
                                           "valor comparável"})
            continue
        variacao = None if antes == 0 else (agora - antes) / abs(antes) * 100
        relevante = bool(variacao is None and agora != 0) or \
            (variacao is not None and abs(variacao) >= limiar_percentual)
        mudancas.append({"metrica": nome, "antes": antes, "agora": agora,
                         "variacao_pct": variacao, "relevante": relevante,
                         "motivo": ""})
    relevantes = [m for m in mudancas if m["relevante"]] if anterior else []
    return {"comparado": bool(anterior), "limiar_percentual": limiar_percentual,
            "mudancas": mudancas, "relevantes": relevantes,
            "avisar": bool(relevantes),
            "motivo_ausencia": "" if anterior else
            "sem rodada anterior registrada: comparação não inventada"}


def registrar_historico(caminho, registro) -> dict:
    """Acrescenta a rodada ao histórico JSONL e devolve a comparação."""
    caminho = Path(caminho)
    anterior = None
    if caminho.exists():
        linhas = [l for l in caminho.read_text(encoding="utf-8").splitlines()
                  if l.strip()]
        if linhas:
            try:
                anterior = json.loads(linhas[-1])
            except ValueError:
                anterior = None
    comparacao = comparar_rodadas(
        (anterior or {}).get("metricas"), registro.get("metricas"),
        limiar_percentual=float(registro.get("limiar_percentual") or 5.0))
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with open(caminho, "a", encoding="utf-8") as arquivo:
        arquivo.write(json.dumps(
            {**registro, "comparacao": comparacao},
            ensure_ascii=False, default=str) + "\n")
    return comparacao


def instrucao_agendamento(projeto, projeto_nome) -> dict:
    """Desenho do agendamento declarado (relógio do sistema/Muse)."""
    cfg = agendamento_declarado(projeto)
    cron = str(cfg.get("cron") or "")
    return {
        "projeto": projeto_nome, "cron": cron,
        "valido": cron_valido(cron) if cron else False,
        "comando": f"python lake.py rodar {projeto_nome}",
        "limiar_percentual": float(cfg.get("variacao_relevante_percentual")
                                   or 5.0),
        "avisar_somente_relevante": cfg.get(
            "avisar_somente_relevante", True) is not False,
        "motivo_ausencia": "" if cron else
        "sem agendamento declarado no YAML (agendamento.cron)",
        "nota": ("sem Airflow: use o relógio do sistema (cron/Task "
                 "Scheduler) ou o agendamento do Muse chamando o "
                 "comando acima; o histórico fica em "
                 "5_controle/historico_rodadas_<projeto>.jsonl e o "
                 "aviso só sai quando a variação passa do limiar"),
    }


# ---------------------------------------------------------------------------
# 6. API da camada gold (leitura, token, paginação, erro padronizado)
# ---------------------------------------------------------------------------

def erro_api(codigo, mensagem, status=400) -> dict:
    return {"erro": {"codigo": codigo, "mensagem": mensagem,
                     "status": status}}


def _token_confere(declarado_env, cabecalho):
    esperado = os.environ.get(str(declarado_env or ""), "")
    if not esperado:
        return False, erro_api(
            "api_sem_token_configurado",
            "token da API não configurado no .env "
            f"({declarado_env}): API fechada, sem acesso liberado", 503)
    recebido = ""
    texto = str(cabecalho or "")
    if texto.lower().startswith("bearer "):
        recebido = texto[7:].strip()
    if not recebido or not hmac.compare_digest(recebido, esperado):
        return False, erro_api("nao_autorizado",
                               "token ausente ou inválido", 401)
    return True, None


def paginar(linhas, *, pagina=1, tamanho=100, tamanho_maximo=500) -> dict:
    try:
        pagina, tamanho = int(pagina), int(tamanho)
    except (TypeError, ValueError):
        return erro_api("paginacao_invalida",
                        "pagina e tamanho precisam ser inteiros")
    if pagina < 1 or tamanho < 1:
        return erro_api("paginacao_invalida",
                        "pagina e tamanho começam em 1")
    tamanho = min(tamanho, tamanho_maximo)
    total = len(linhas)
    inicio = (pagina - 1) * tamanho
    return {"dados": linhas[inicio:inicio + tamanho],
            "paginacao": {"pagina": pagina, "tamanho": tamanho,
                          "total": total,
                          "paginas": math.ceil(total / tamanho) if total else 0,
                          "tem_proxima": inicio + tamanho < total}}


_COLUNAS_PESSOAIS_API = ("cpf", "email", "telefone", "celular", "nome_cliente",
                        "nome_paciente", "nome_aluno", "nome_funcionario")


def _sem_dado_pessoal(linhas):
    """API nunca devolve coluna pessoal crua, mesmo se o publicado tiver."""
    saida = []
    for linha in linhas or []:
        if not isinstance(linha, dict):
            continue
        saida.append({k: v for k, v in linha.items()
                      if str(k).lower() not in _COLUNAS_PESSOAIS_API})
    return saida


def atender_api_gold(projeto, *, caminho, parametros=None,
                     cabecalho_autorizacao="", metricas=None,
                     relatorios=None) -> tuple[int, dict]:
    """Núcleo puro da API gold (testável sem subir servidor).

    Rotas: /metricas, /metricas/<nome>, /relatorios,
    /relatorios/<id>/linhas?pagina=&tamanho=. Token Bearer vindo da
    variável declarada em api_gold.token_env — segredo nunca no YAML.
    """
    cfg = api_gold_declarada(projeto)
    if cfg.get("habilitada") is not True:
        return 404, erro_api(
            "api_nao_habilitada",
            "API gold não habilitada neste projeto "
            "(api_gold.habilitada: true no YAML)", 404)
    ok, erro = _token_confere(cfg.get("token_env"), cabecalho_autorizacao)
    if not ok:
        return erro["erro"]["status"], erro
    parametros = parametros or {}
    metricas = metricas or {}
    relatorios = relatorios or {}
    partes = [p for p in str(caminho or "").strip("/").split("/") if p]
    tamanho_maximo = cfg.get("limite_pagina") \
        if isinstance(cfg.get("limite_pagina"), int) else 500
    if partes == ["metricas"]:
        lista = [metricas[n] for n in sorted(metricas)]
        corpo = paginar(lista, pagina=parametros.get("pagina", 1),
                        tamanho=parametros.get("tamanho", 100),
                        tamanho_maximo=tamanho_maximo)
        return (400 if "erro" in corpo else 200), corpo
    if len(partes) == 2 and partes[0] == "metricas":
        metrica = metricas.get(partes[1])
        if metrica is None:
            return 404, erro_api("metrica_nao_encontrada",
                                 f"métrica {partes[1]!r} não declarada", 404)
        return 200, {"dados": metrica}
    if partes == ["relatorios"]:
        lista = [{"id": rid,
                  "medidas": [m.get("nome") for m in
                              (rel or {}).get("medidas") or []
                              if isinstance(m, dict)],
                  "agrupar_por": (rel or {}).get("agrupar_por") or [],
                  "linhas": len((rel or {}).get("linhas") or [])}
                 for rid, rel in sorted(relatorios.items())]
        corpo = paginar(lista, pagina=parametros.get("pagina", 1),
                        tamanho=parametros.get("tamanho", 100),
                        tamanho_maximo=tamanho_maximo)
        return (400 if "erro" in corpo else 200), corpo
    if len(partes) == 3 and partes[0] == "relatorios" \
            and partes[2] == "linhas":
        rel = relatorios.get(partes[1])
        if rel is None:
            return 404, erro_api("relatorio_nao_encontrado",
                                 f"relatório {partes[1]!r} não publicado",
                                 404)
        corpo = paginar(_sem_dado_pessoal(rel.get("linhas") or []),
                        pagina=parametros.get("pagina", 1),
                        tamanho=parametros.get("tamanho", 100),
                        tamanho_maximo=tamanho_maximo)
        return (400 if "erro" in corpo else 200), corpo
    return 404, erro_api(
        "rota_nao_encontrada",
        "rotas: /metricas, /metricas/<nome>, /relatorios, "
        "/relatorios/<id>/linhas", 404)


def documentacao_api_gold(projeto, projeto_nome) -> str:
    cfg = api_gold_declarada(projeto)
    return (
        f"# API da camada gold — {projeto_nome}\n\n"
        "Leitura dos números já conferidos e publicados. Não recalcula "
        "regra de negócio e nunca devolve coluna pessoal crua.\n\n"
        f"- Habilitada: {'sim' if cfg.get('habilitada') is True else 'não (api_gold.habilitada: true no YAML)'}\n"
        f"- Autenticação: `Authorization: Bearer <token>`; o token mora "
        f"na variável `{cfg.get('token_env') or 'API_GOLD_TOKEN'}` do "
        ".env, nunca no YAML.\n"
        "- Rotas: `GET /metricas`, `GET /metricas/<nome>`, "
        "`GET /relatorios`, `GET /relatorios/<id>/linhas`.\n"
        "- Paginação: `?pagina=1&tamanho=100` (tamanho limitado pelo "
        "declarado em `api_gold.limite_pagina`).\n"
        "- Erro padronizado: `{\"erro\": {\"codigo\", \"mensagem\", "
        "\"status\"}}`.\n"
        "- Subir localmente: `python lake.py api-gold <projeto> "
        "--porta 8765` (leitura; o painel continua sendo HTML que "
        "abre com dois cliques — painel vivo é frente separada).\n")


def impressao_digital(conteudo) -> str:
    return hashlib.sha256(json.dumps(
        conteudo, ensure_ascii=False, sort_keys=True,
        default=str).encode("utf-8")).hexdigest()[:16]


def agora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
