"""Validação de entrada dos YAMLs de configuração (Fase 3).

A configuração é a porta de entrada de cada demanda nova: um erro de YAML
precisa falhar em segundos, apontando o campo exato, e não no meio da
execução depois de processar metade dos dados.

Princípios:
- Erros são devolvidos como lista de textos com o caminho completo do campo
  (ex.: ``projetos.aurora_vendas.tabelas.vendas.colunas.valor.tipo``).
- Chave desconhecida em projeto, modelo, dimensão ou fato REPROVA
  nomeando chave e caminho e listando as conhecidas: declarar
  ``scd:``/``snowflake:``/``ponte:`` no lugar errado (ou qualquer
  chave que o motor não lê) não pode sumir em silêncio fingindo que
  a regra vale. Nos demais níveis, campo quase igual a um conhecido
  reprova como erro de digitação provável.
- Valida-se também estrutura, tipo, valores permitidos e referências
  entre blocos (dimensão aponta para tabela existente, relatório aponta
  para fato existente etc.).
- Nenhuma regra de negócio de um projeto específico mora aqui: os valores
  permitidos são os do motor, e projeto novo entra só com configuração.
"""
import ast
import difflib
import math
import re

TIPOS_COLUNA = {"texto", "numero", "inteiro", "data", "email", "telefone", "cpf", "booleano"}
GRAFICOS = {"linha", "barras", "heatmap", "tabela", "empilhado", "mapa",
            "sankey", "calendario", "treemap", "chord", "paralelas",
            "arvore", "trips", "heatmap_geo", "colunas3d", "mapa_ruas",
            "mapa_leve", "cena3d", "especificacao", "vega", "exploracao",
            "animacao", "mudanca"}
FORMATOS = {"moeda", "percentual", "inteiro", "decimal"}
AGREGACOES = {"soma", "media", "minimo", "maximo", "contagem", "distintos", "percentual",
              "unico", "semiaditiva"}
TIPOS_FONTE = {"banco", "api", "nuvem"}
MODOS_FONTE = {"foto", "acumular"}
MODELOS_ANALITICOS = {"auto", "estrela", "relacional"}
PAPEIS_TABELA_SQL = {"FATO", "DIM"}
_IDENT = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]*$")


class ConfiguracaoInvalida(ValueError):
    """Configuração reprovada na validação de entrada, com todos os problemas."""

    def __init__(self, origem, problemas):
        self.origem = origem
        self.problemas = list(problemas)
        super().__init__(
            f"Configuração inválida em {origem} ({len(self.problemas)} problema(s)):\n- "
            + "\n- ".join(self.problemas))


# Credencial no YAML vaza para o Git: além dos nomes óbvios (senha/token),
# as variantes que a caça a defeitos achou passando (api_key, dsn,
# connection_string, senha_banco...) e URL com usuário/senha ou segredo
# na query (?password=...), em qualquer campo da fonte/banco.
_PARTES_SEGREDO = {"senha", "password", "passwd", "pwd", "secret", "segredo",
                   "token", "credencial", "credential", "credentials",
                   "bearer", "dsn", "auth", "authorization", "cookie"}
_CHAVES_SEGREDO = {"apikey", "privatekey", "accesskey", "secretkey",
                   "connectionstring", "conexaourl", "databaseurl"}
_URL_COM_CREDENCIAL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^/\s@]+@")
_QUERY_SEGREDO = re.compile(
    r"[?&;](password|senha|passwd|pwd|token|api[_-]?key|secret|"
    r"access[_-]?key|access[_-]?token|refresh[_-]?token|sig)=[^&\s]+",
    re.IGNORECASE)


def _medidas_ocultas_por_papel(projeto) -> dict:
    """Medida oculta (segurança por medida) -> papéis que não a veem.

    Cruzamento das rodadas 91/101: perspectiva e grupo de cálculo não
    podem reabrir, pela tela ou pela receita, a medida que o papel
    esconde."""
    resultado = {}
    papeis = ((projeto or {}).get("seguranca") or {}).get("papeis") \
        if isinstance((projeto or {}).get("seguranca"), dict) else {}
    if isinstance(papeis, dict):
        for nome_papel, papel in papeis.items():
            if not isinstance(papel, dict):
                continue
            for medida in papel.get("medidas_ocultas") or []:
                resultado.setdefault(str(medida).strip(), []).append(
                    str(nome_papel))
    return resultado


def _objetos_ocultos_por_papel(projeto) -> dict:
    """Coluna/tabela oculta (OLS) -> papéis que não a veem.

    Rodada 106: parâmetro de campo, hierarquia e drillthrough
    apontando para objeto OLS oculto mandavam montar no Power BI um
    seletor/escada/página sobre campo que o papel não enxerga — e
    parâmetro sobre a coluna da medida restrita somava a coluna
    direto no visual, furando a segurança por medida."""
    resultado = {}
    papeis = ((projeto or {}).get("seguranca") or {}).get("papeis") \
        if isinstance((projeto or {}).get("seguranca"), dict) else {}
    if isinstance(papeis, dict):
        for nome_papel, papel in papeis.items():
            if not isinstance(papel, dict):
                continue
            for campo in ("colunas_ocultas", "objetos_ocultos"):
                for objeto in papel.get(campo) or []:
                    resultado.setdefault(str(objeto).strip(), []) \
                        .append(str(nome_papel))
    return resultado


def _problema_campo_restrito(projeto, fatos, tabela, coluna,
                             caminho, rotulo) -> list:
    """Parâmetro/hierarquia/drillthrough sobre campo restrito."""
    problemas = []
    ocultos = _objetos_ocultos_por_papel(projeto)
    for objeto in (f"{tabela}.{coluna}", tabela):
        if objeto in ocultos:
            problemas.append(
                f"{caminho}: '{tabela}.{coluna}' é objeto oculto "
                f"(OLS) para o(s) papel(is) "
                f"{', '.join(sorted(set(ocultos[objeto])))} — "
                f"{rotulo} sobre campo que o papel não enxerga "
                "quebra o visual dele e expõe o nome do campo "
                "restrito no seletor; tire o campo ou não oculte "
                "o objeto")
            break
    fato = fatos.get(tabela) if isinstance(fatos, dict) else None
    medidas = fato.get("medidas") if isinstance(fato, dict) else None
    nomes = list(medidas) if isinstance(medidas, dict) \
        else _lista(medidas)
    if coluna in nomes:
        legivel = coluna.replace("_", " ").casefold()
        for oculta, papeis in _medidas_ocultas_por_papel(
                projeto).items():
            if legivel in oculta.casefold():
                problemas.append(
                    f"{caminho}: '{tabela}.{coluna}' é a coluna "
                    f"por trás da medida oculta '{oculta}' "
                    f"(papel(is) {', '.join(papeis)}) — {rotulo} "
                    "exporia/somaria a coluna direto (visual, "
                    "estado gravado ou impressão) e vazaria "
                    "a restrita sem passar pela medida; troque "
                    "por atributo ou não oculte a medida")
    return problemas


def problemas_segredos(obj, caminho: str) -> list[str]:
    """Segredos declarados no YAML (chave suspeita ou URL com credencial)."""
    problemas = []
    if isinstance(obj, dict):
        for chave, valor in obj.items():
            nome = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_",
                          str(chave)).lower()
            partes = [p for p in re.split(r"[^a-z0-9]+", nome) if p]
            # *_env guarda o NOME da variável, não o segredo: valor que
            # não é nome de variável é segredo disfarçado
            if nome.endswith("_env") and isinstance(valor, str) and valor \
                    and not re.fullmatch(r"[A-Z][A-Z0-9_]*", valor):
                problemas.append(
                    f"{caminho}.{chave}: campo *_env guarda o NOME da "
                    "variável (MAIÚSCULAS), nunca o valor do segredo")
            if not nome.endswith("_env") and (
                    set(partes) & _PARTES_SEGREDO
                    or nome.replace("_", "").replace("-", "") in _CHAVES_SEGREDO
                    or ("key" in partes
                        and set(partes) & {"api", "private", "access", "secret"})):
                problemas.append(
                    f"{caminho}.{chave}: credencial não vai no YAML; use o "
                    "nome da variável de ambiente (campo *_env) com o valor no .env")
            problemas += problemas_segredos(valor, f"{caminho}.{chave}")
    elif isinstance(obj, list):
        for i, valor in enumerate(obj):
            problemas += problemas_segredos(valor, f"{caminho}[{i}]")
    elif isinstance(obj, str) and ("-----BEGIN" in obj and "PRIVATE KEY-----" in obj
                                   or _URL_COM_CREDENCIAL.search(obj)
                                   or _QUERY_SEGREDO.search(obj)
                                   or re.search(r"\bBearer\s+\S+", obj)
                                   or re.search(
                                       r"\b(password|senha|sslpassword|pwd)"
                                       r"\s*=\s*\S+", obj, re.IGNORECASE)):
        problemas.append(
            f"{caminho}: URL com usuário/senha ou segredo na query não vai "
            "no YAML; use o nome da variável de ambiente com o valor no .env")
    return problemas


def _eh_numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _lista(v):
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _mapa(problemas, caminho, valor):
    """Mapa de configuração ou problema claro (nunca AttributeError cru)."""
    if valor is None:
        return {}
    if not isinstance(valor, dict):
        problemas.append(f"{caminho}: precisa ser um mapa de configurações")
        return {}
    return valor


# Nome de projeto/tabela vira pasta/arquivo no lake: nada de '/', '..' ou
# caminho absoluto, senão a publicação escreveria/apagaria fora do lake.
_SEGMENTO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _checar_segmento(problemas, caminho, nome, rotulo="nome"):
    texto = str(nome)
    if not _SEGMENTO.match(texto) or ".." in texto:
        problemas.append(f"{caminho}: {rotulo} inválido: {nome!r} (use letras, números, "
                         "'_', '-' ou '.', sem '/' nem '..')")
    elif len(texto) > 80:
        # o nome vira pasta e prefixo de arquivo (<nome>_relatorio_completo
        # .xlsx, .tmp_<nome>_...): nome gigante estoura o limite de 255
        # bytes do componente e o caminho longo do Windows/OneDrive
        problemas.append(f"{caminho}: {rotulo} longo demais ({len(texto)} "
                         "caracteres; máximo 80 para caber nos nomes de "
                         "pasta/arquivo do lake)")


def _checar_colisao_caixa(problemas, caminho, nomes, rotulo):
    """'Vendas' e 'vendas' são o mesmo nome no Windows/OneDrive (sistema
    de arquivos que ignora caixa): duas pastas virariam uma só e um
    projeto sobrescreveria o outro."""
    vistos = {}
    for nome in nomes:
        chave = str(nome).casefold()
        if chave in vistos and vistos[chave] != nome:
            problemas.append(
                f"{caminho}: {rotulo} '{vistos[chave]}' e '{nome}' só diferem "
                "na caixa — no Windows/OneDrive são a mesma pasta/arquivo e "
                "um sobrescreveria o outro; renomeie um deles")
        vistos[chave] = nome


def _checar_nome_coluna(problemas, caminho, nome):
    texto = str(nome)
    if "/" in texto or "\\" in texto or ".." in texto or texto.startswith("."):
        problemas.append(f"{caminho}: nome de coluna inválido: {nome!r} "
                         "(sem '/', '\\' nem '..')")


def _checar_pct(problemas, caminho, valor):
    if valor is not None and (not _eh_numero(valor) or not 0 <= valor <= 100):
        problemas.append(f"{caminho}: precisa ser um número entre 0 e 100 (veio {valor!r})")



def _problemas_criptografia(problemas, caminho, cfg):
    """Criptografia em repouso declarada: modo + chave só pelo ambiente."""
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(f"{caminho}: declare {{modo: provedor}} ou "
                         "{modo: kms, chave_env: NOME_NO_ENV}")
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave not in ("modo", "chave_env"):
            problemas.append(f"{caminho}.{chave}: campo desconhecido "
                             "(use modo, chave_env — id/credencial da "
                             "chave nunca vão no YAML)")
    modo = cfg.get("modo", "provedor")
    if modo not in ("provedor", "kms"):
        problemas.append(f"{caminho}.modo: use 'provedor' (SSE gerenciado "
                         f"pelo provedor) ou 'kms' (chave do cliente); "
                         f"veio {modo!r}")
    elif modo == "kms":
        if not _ENV.match(str(cfg.get("chave_env") or "")):
            problemas.append(f"{caminho}.chave_env: modo kms pede o NOME "
                             "da variável no .env com o id da chave "
                             "(ex.: AWS_KMS_KEY_ID), nunca o id/credencial "
                             "no YAML")
    elif cfg.get("chave_env") is not None:
        problemas.append(f"{caminho}.chave_env: só vale com modo kms "
                         "(com provedor seria ignorado em silêncio)")

def _problemas_retencao_legal(problemas, caminho, cfg):
    """Object Lock/legal hold declarado: modo + prazo coerentes."""
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(f"{caminho}: declare {{modo: legal_hold}} ou "
                         "{modo: governanca|conformidade, dias: N} / "
                         "{modo: ..., ate: AAAA-MM-DD}")
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave not in ("modo", "dias", "ate"):
            problemas.append(f"{caminho}.{chave}: campo desconhecido "
                             "(use modo, dias, ate)")
    modo = cfg.get("modo", "legal_hold")
    if modo not in ("legal_hold", "governanca", "conformidade"):
        problemas.append(f"{caminho}.modo: use 'legal_hold' (trava "
                         "jurídica sem prazo), 'governanca' (guarda até "
                         "o prazo, permissão especial apaga) ou "
                         "'conformidade' (ninguém apaga antes do prazo); "
                         f"veio {modo!r}")
        return
    if modo == "legal_hold":
        if cfg.get("dias") is not None or cfg.get("ate") is not None:
            problemas.append(f"{caminho}: legal_hold não tem prazo "
                             "(dias/ate seriam ignorados em silêncio); "
                             "para prazo use governanca/conformidade")
        return
    dias, ate = cfg.get("dias"), cfg.get("ate")
    if (dias is None) == (ate is None):
        problemas.append(f"{caminho}: modo {modo} pede UM prazo: dias "
                         "(inteiro positivo, renovado a cada "
                         "publicação) OU ate (data fixa AAAA-MM-DD)")
    if dias is not None and (not isinstance(dias, int)
                             or isinstance(dias, bool) or dias <= 0):
        problemas.append(f"{caminho}.dias: inteiro positivo de dias "
                         f"(veio {dias!r})")
    if ate is not None:
        texto = str(ate)
        valido = bool(re.fullmatch(
            r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", texto))
        if valido:
            from datetime import date as _date
            try:
                _date.fromisoformat(texto)
            except ValueError:
                valido = False
        if not valido:
            problemas.append(f"{caminho}.ate: data existente em "
                             f"AAAA-MM-DD (veio {ate!r})")

def _problemas_vacuum(problemas, caminho, cfg):
    """Vacuum declarado (retencao ou região bidirecional)."""
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(
            f"{caminho}: declare {{manter_versoes: N, "
            "idade_minima_dias: D, simulacao: false}}")
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave not in ("manter_versoes", "idade_minima_dias",
                         "simulacao"):
            if "rollback" in str(chave) or any(
                    p_ in str(chave) for p_ in
                    ("apag", "expir", "delet")):
                problemas.append(
                    f"{caminho}.{chave}: vacuum nunca apaga a "
                    "vigente nem o rollback (versão anterior); "
                    "ele só limpa versão antiga além do manter "
                    "declarado e da idade mínima")
            else:
                problemas.append(
                    f"{caminho}.{chave}: campo desconhecido "
                    "(use manter_versoes, idade_minima_dias, "
                    "simulacao)")
    manter = cfg.get("manter_versoes")
    if manter is not None and (
            not isinstance(manter, int)
            or isinstance(manter, bool) or manter < 2):
        problemas.append(
            f"{caminho}.manter_versoes: inteiro de 2 para cima "
            f"(vigente + rollback; veio {manter!r})")
    idade = cfg.get("idade_minima_dias")
    if idade is not None and (
            not isinstance(idade, int)
            or isinstance(idade, bool) or idade < 0):
        problemas.append(
            f"{caminho}.idade_minima_dias: inteiro de 0 para "
            f"cima (veio {idade!r})")
    simulacao = cfg.get("simulacao")
    if simulacao is not None and not isinstance(simulacao, bool):
        problemas.append(
            f"{caminho}.simulacao: true (só audita o que "
            f"apagaria) ou false (veio {simulacao!r})")


def _problemas_compaction_espelho(problemas, caminho, cfg):
    """Compaction do espelho declarada (primário ou região)."""
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(
            f"{caminho}: declare {{minimo_arquivos: N, "
            "tamanho_maximo_kb: K, simulacao: false}}")
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave not in ("minimo_arquivos", "tamanho_maximo_kb",
                         "simulacao"):
            if any(p_ in str(chave) for p_ in
                   ("apag", "expir", "delet", "remov")):
                problemas.append(
                    f"{caminho}.{chave}: compaction nunca apaga "
                    "o arquivo original nem sai do manifesto — "
                    "apagar é vacuum, com idade mínima e "
                    "rollback preservado")
            else:
                problemas.append(
                    f"{caminho}.{chave}: campo desconhecido "
                    "(use minimo_arquivos, tamanho_maximo_kb, "
                    "simulacao)")
    minimo = cfg.get("minimo_arquivos")
    if minimo is not None and (
            not isinstance(minimo, int)
            or isinstance(minimo, bool) or minimo < 2):
        problemas.append(
            f"{caminho}.minimo_arquivos: inteiro de 2 para "
            f"cima (veio {minimo!r}) — consolidar 1 arquivo "
            "não consolida nada")
    tamanho = cfg.get("tamanho_maximo_kb")
    if tamanho is not None and (
            not isinstance(tamanho, int)
            or isinstance(tamanho, bool)
            or not 1 <= tamanho <= 1048576):
        problemas.append(
            f"{caminho}.tamanho_maximo_kb: inteiro de 1 a "
            f"1048576 (veio {tamanho!r}) — arquivo grande não "
            "é arquivo pequeno")
    simulacao = cfg.get("simulacao")
    if simulacao is not None and not isinstance(simulacao, bool):
        problemas.append(
            f"{caminho}.simulacao: true (só audita o que "
            f"consolidaria) ou false (veio {simulacao!r})")


def _problemas_assinatura_regiao(problemas, caminho, cfg):
    """Assinatura do outro lado/região (rodada 127): chave é por
    região — mesma régua de ``nuvem.assinatura`` (chave só pelo
    ambiente, nunca literal no YAML)."""
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(
            f"{caminho}: declare {{algoritmo: ed25519, "
            "chave_privada_env: NOME_NO_ENV, chave_publica_env: "
            "NOME_NO_ENV} com a chave DESTA região (a chave "
            "nunca vai no YAML)")
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave not in ("algoritmo", "chave_env",
                         "chave_env_anterior", "chave_privada_env",
                         "chave_publica_env",
                         "chave_publica_env_anterior",
                         "chaves_publicas_env_anteriores",
                         "aceitar_anterior_sem_assinatura",
                         "rotacao"):
            problemas.append(
                f"{caminho}.{chave}: campo desconhecido (use "
                "algoritmo, chave_env/chave_env_anterior no "
                "hmac_sha256 ou chave_privada_env/"
                "chave_publica_env/chave_publica_env_anterior "
                "no ed25519, rotacao; a chave de assinatura "
                "mora só no .env)")
    algoritmo = cfg.get("algoritmo", "hmac_sha256")
    if algoritmo not in ("hmac_sha256", "ed25519"):
        problemas.append(
            f"{caminho}.algoritmo: use hmac_sha256 ou ed25519 "
            f"(veio {algoritmo!r})")
        return

    def _env(campo, exemplo, obrigatorio=True):
        valor = cfg.get(campo)
        if valor is None and not obrigatorio:
            return None
        if not (isinstance(valor, str)
                and re.fullmatch(r"[A-Z][A-Z0-9_]*", valor or "")):
            problemas.append(
                f"{caminho}.{campo}: nome de variável de "
                "ambiente em maiúsculas com a chave de "
                f"assinatura desta região (ex.: {exemplo}), "
                f"veio {valor!r} — a chave em si mora só no "
                ".env, nunca no YAML")
            return None
        return valor

    if algoritmo == "ed25519":
        if "chave_env" in cfg or "chave_env_anterior" in cfg:
            problemas.append(
                f"{caminho}: chave_env/chave_env_anterior são "
                "do hmac_sha256; com ed25519 declare "
                "chave_privada_env e chave_publica_env")
        privada = _env("chave_privada_env",
                       "DATALAKE_ASSINATURA_US_PRIVADA")
        publica = _env("chave_publica_env",
                       "DATALAKE_ASSINATURA_US_PUBLICA")
        if privada and privada == publica:
            problemas.append(
                f"{caminho}.chave_publica_env: precisa ser "
                "variável diferente de chave_privada_env "
                "(privada e pública são chaves diferentes)")
        _env("chave_publica_env_anterior",
             "DATALAKE_ASSINATURA_US_PUBLICA_ANTIGA",
             obrigatorio=False)
        historicas = cfg.get("chaves_publicas_env_anteriores")
        if historicas is not None and (
                not isinstance(historicas, list)
                or not 1 <= len(historicas) <= 20
                or any(not isinstance(h, str)
                       or not re.fullmatch(r"[A-Z][A-Z0-9_]*", h)
                       for h in historicas)):
            problemas.append(
                f"{caminho}.chaves_publicas_env_anteriores: "
                "lista de 1 a 20 nomes de variável com as "
                "públicas históricas desta região")
    else:
        if any(campo in cfg for campo in (
                "chave_privada_env", "chave_publica_env",
                "chave_publica_env_anterior",
                "chaves_publicas_env_anteriores")):
            problemas.append(
                f"{caminho}: chave_privada_env/"
                "chave_publica_env são do ed25519; com "
                "hmac_sha256 declare só chave_env")
        chave = _env("chave_env", "DATALAKE_ASSINATURA_US_CHAVE")
        anterior = _env("chave_env_anterior",
                        "DATALAKE_ASSINATURA_US_CHAVE_ANTIGA",
                        obrigatorio=False)
        if anterior and anterior == chave:
            problemas.append(
                f"{caminho}.chave_env_anterior: outra "
                "variável (a chave antiga da rotação), "
                "diferente de chave_env")
    rotacao = cfg.get("rotacao")
    if rotacao is not None:
        if not isinstance(rotacao, dict) or not rotacao:
            problemas.append(
                f"{caminho}.rotacao: declare "
                "{intervalo_dias: 90, "
                "janela_sobreposicao_dias: 14, "
                "prazo_graca_dias: 30}")
        else:
            problemas += problemas_segredos(
                rotacao, f"{caminho}.rotacao")
            for chave in rotacao:
                if chave not in ("intervalo_dias",
                                 "janela_sobreposicao_dias",
                                 "prazo_graca_dias"):
                    problemas.append(
                        f"{caminho}.rotacao.{chave}: campo "
                        "desconhecido (use intervalo_dias, "
                        "janela_sobreposicao_dias, "
                        "prazo_graca_dias)")
            for campo in ("intervalo_dias",
                          "janela_sobreposicao_dias",
                          "prazo_graca_dias"):
                valor = rotacao.get(campo)
                if valor is not None and (
                        not isinstance(valor, int)
                        or isinstance(valor, bool) or valor < 0):
                    problemas.append(
                        f"{caminho}.rotacao.{campo}: inteiro "
                        f"de 0 para cima (veio {valor!r})")


def _problemas_arquivamento(problemas, caminho, cfg, lado):
    """Lifecycle/arquivamento frio declarado: classe + restauração.

    Arquivar nunca apaga: expiração/apagar reprovam aqui — apagar
    versão antiga é retenção/vacuum declarado à parte, com auditoria.
    Restauração só faz sentido na fonte (objeto que vai baixar)."""
    from motor_lake.arquivamento import (CLASSES, VELOCIDADES,
                                         precisa_restauracao)
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(
            f"{caminho}: declare {{classe: frequente|infrequente|"
            "fria|arquivo|arquivo_profundo}}"
            + (" e, em classe de arquivo, restauracao: {dias, "
               "velocidade}" if lado in ("fonte", "bidirecional")
               else ""))
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave not in ("classe", "restauracao"):
            if any(p in str(chave) for p in
                   ("apag", "expir", "delet", "remov")):
                problemas.append(
                    f"{caminho}.{chave}: arquivamento nunca apaga "
                    "— expiração não existe nesta declaração; "
                    "apagar versão antiga é retenção/vacuum "
                    "declarado à parte, com auditoria e rollback "
                    "preservado")
            else:
                problemas.append(
                    f"{caminho}.{chave}: campo desconhecido (use "
                    "classe, restauracao)")
    classe = cfg.get("classe")
    if classe not in CLASSES:
        problemas.append(
            f"{caminho}.classe: use uma de {list(CLASSES)} "
            f"(veio {classe!r}); frequente/infrequente/fria leem na "
            "hora, arquivo/arquivo_profundo pedem restauração antes")
        return
    restauracao = cfg.get("restauracao")
    if restauracao is not None:
        if lado not in ("fonte", "bidirecional"):
            problemas.append(
                f"{caminho}.restauracao: restauração é da fonte/"
                "bidirecional (objeto que vai baixar/sincronizar); "
                "no espelho a classe só "
                "diz como a foto sobe — para ler foto arquivada, "
                "restaure antes do rollback")
        elif not precisa_restauracao(classe):
            problemas.append(
                f"{caminho}.restauracao: classe {classe} lê na "
                "hora e não pede restauração (seria ignorada em "
                "silêncio); restauração é de arquivo/"
                "arquivo_profundo")
        if not isinstance(restauracao, dict) or not restauracao:
            problemas.append(
                f"{caminho}.restauracao: declare {{dias: N, "
                "velocidade: expressa|padrao|massa}}")
        else:
            for chave in restauracao:
                if chave not in ("dias", "velocidade"):
                    problemas.append(
                        f"{caminho}.restauracao.{chave}: campo "
                        "desconhecido (use dias, velocidade)")
            dias = restauracao.get("dias")
            if dias is not None and (
                    not isinstance(dias, int)
                    or isinstance(dias, bool)
                    or not 1 <= dias <= 365):
                problemas.append(
                    f"{caminho}.restauracao.dias: inteiro de 1 a "
                    f"365 (veio {dias!r})")
            velocidade = restauracao.get("velocidade")
            if velocidade is not None \
                    and velocidade not in VELOCIDADES:
                problemas.append(
                    f"{caminho}.restauracao.velocidade: use uma de "
                    f"{list(VELOCIDADES)} (veio {velocidade!r}); "
                    "expressa é a mais rápida e cara, massa a mais "
                    "lenta e barata")

def _checar_faixas(problemas, caminho, faixas):
    if not isinstance(faixas, list) or not faixas:
        problemas.append(f"{caminho}: precisa ser uma lista de faixas não vazia")
        return
    anterior = None
    rotulos = set()
    for i, faixa in enumerate(faixas):
        if not isinstance(faixa, dict) or not faixa.get("rotulo"):
            problemas.append(f"{caminho}[{i}]: faixa precisa de 'rotulo'")
            continue
        if faixa.get("rotulo") in rotulos:
            problemas.append(f"{caminho}[{i}].rotulo: rótulo repetido {faixa.get('rotulo')!r}")
        rotulos.add(faixa.get("rotulo"))
        if faixa.get("cor") is not None and not _COR_HEX.match(str(faixa["cor"])):
            problemas.append(f"{caminho}[{i}].cor: cor precisa ser #RRGGBB (veio {faixa['cor']!r})")
        de = faixa.get("de")
        if de is not None and (not _eh_numero(de) or not math.isfinite(de)):
            problemas.append(f"{caminho}[{i}].de: precisa ser número finito (veio {de!r})")
        ate = faixa.get("ate")
        if _eh_numero(de) and _eh_numero(ate) and de > ate:
            problemas.append(f"{caminho}[{i}]: faixa impossível, 'de' ({de}) maior que 'ate' ({ate})")
        if ate is not None:
            if not _eh_numero(ate) or not math.isfinite(ate):
                problemas.append(f"{caminho}[{i}].ate: precisa ser número (veio {ate!r})")
            elif anterior is not None and ate <= anterior:
                problemas.append(f"{caminho}[{i}].ate: faixas precisam estar em ordem crescente")
            else:
                anterior = ate


# Campo QUASE igual a um conhecido é erro de digitação quase certo:
# 'tippo', 'mascarar_automaticoo', 'limite_quarentena' (sem _pct)
# passavam em silêncio e a regra simplesmente não valia. Nos níveis
# estritos (projeto/modelo/dimensão/fato) QUALQUER chave fora do
# inventário _CAMPOS reprova: 'scd:', 'snowflake:' ou 'ponte:' no
# lugar errado não têm efeito nenhum no motor, e aceitar calado
# fazia a pessoa acreditar que tinha declarado histórico/papel/M:N.
_CAMPOS = {
    "projeto": {"nome_exibicao", "descricao", "limite_quarentena_pct", "eventos",
                "fontes", "tabelas", "modelo", "ml", "relatorios", "zonas",
                "privacidade", "analise", "metas", "regras", "regional",
                "seguranca", "retencao", "nuvem", "objetivo_analise",
                "perguntas_negocio", "responsavel", "titulo_modelagem", "visualizacao_web",
                "identidade", "funcionalidades", "metricas_semanticas",
                "alertas_negocio", "agendamento", "api_gold",
                "tipo_modelagem", "descricao_modelagem"},
    "tabela": {"arquivos", "fonte", "chave", "colunas", "derivadas", "aba",
               "cabecalho_linha", "remover_linha_total", "lista", "regras",
               "compaction", "membro_zip"},
    "coluna": {"origem", "tipo", "obrigatoria", "padronizar", "mapa",
               "maiusculas", "valores", "minimo", "maximo", "fuso",
               "formato_data"},
    "fonte": {"tipo", "modo", "url", "conexao", "consulta", "lista",
              "token_env", "cabecalhos", "regras", "tabelas", "privacidade",
              "paginacao", "timeout_segundos", "tentativas", "oauth",
              "chave_registro", "graphql", "endereco", "sha256", "padrao",
              "versao", "criptografia", "retencao_legal", "arquivamento"},
    "modelo": {"dimensoes", "fatos", "pontes", "remotas", "incremental",
               "agregacoes", "grupos_calculo", "parametros_campo",
               "particoes", "perspectivas", "pastas_exibicao",
               "hierarquias", "drillthrough", "bookmarks",
               "relatorio_paginado", "alertas", "assinaturas",
               "metricas", "apps", "ano_fiscal_fim"},
    "agregacao": {"fato", "modo", "granularidade", "medidas"},
    "grupo_calculo": {"precedencia", "itens"},
    "parametro_campo": {"campos"},
    "perspectiva": {"descricao", "objetos", "medidas"},
    "pasta_exibicao": {"pasta", "ordem", "oculta"},
    "hierarquia": {"descricao", "tabela", "niveis"},
    "drillthrough": {"descricao", "campos", "manter_filtros"},
    "bookmark": {"descricao", "pagina", "filtros", "capturar_dados",
                 "capturar_exibicao", "pagina_atual"},
    "relatorio_paginado": {"descricao", "parametros", "campos",
                           "agrupar_por"},
    "parametro_paginado": {"tipo", "padrao", "campo"},
    "alerta": {"descricao", "medida", "condicao", "limite", "papeis"},
    "assinatura_dados": {"descricao", "pagina", "frequencia",
                         "papeis", "medidas", "filtros"},
    "scorecard": {"descricao", "papeis", "objetivos"},
    "objetivo": {"descricao", "medida", "alvo", "direcao",
                 "responsavel_papel", "filtros"},
    "app": {"descricao", "audiencias"},
    "audiencia": {"descricao", "papeis", "paginas", "medidas",
                  "filtros"},
    "remota": {"modo", "origem", "tabela", "colunas", "relacionamentos"},
    "incremental": {"coluna_data", "arquivar", "atualizar", "hibrido",
                    "detectar_mudancas"},
    "dimensao": {"tabela", "chave", "atributos", "enriquecer", "scd"},
    "fato": {"tabela", "grao", "data", "dimensoes", "papeis_dimensao",
             "medidas", "degeneradas", "limite_orfas_pct", "datas_papel",
             "pesos"},
    "scd": {"tipo", "vigencia_de", "vigencia_ate"},
    "papel_dimensao": {"dimensao", "papel", "coluna", "colunas"},
    "ponte": {"tabela", "fato", "dimensao", "coluna_dimensao",
              "colunas_dimensao", "peso"},
    "relatorio": {"fato", "filtro", "agrupar_por", "medidas", "calculadas",
                  "titulo", "descricao", "aba", "grafico", "principal",
                  "cores", "cor", "cor_por", "ordem", "base_minima", "meta"},
    "privacidade": {"mascarar_automatico", "mascarar", "nao_mascarar"},
    "visualizacao_web": {"echarts", "d3", "deck_gl", "maplibre", "three",
                         "vega_lite", "gsap", "leaflet", "observable_plot"},
    "identidade": {"cor_primaria", "cor_secundaria", "logo_arquivo", "logo_origem"},
    "funcionalidades": {"filtro_cruzado", "visoes_salvas",
                        "detalhe_ao_clicar"},
    "detalhe_ao_clicar": {"ativo", "limite"},
    "metrica_semantica": {"rotulo", "descricao", "dono", "unidade",
                          "formato", "agregacao", "fato", "coluna",
                          "dimensoes"},
    "alerta_negocio": {"titulo", "metrica", "operador", "limite",
                       "severidade", "mensagem"},
    "agendamento": {"cron", "variacao_relevante_percentual",
                    "avisar_somente_relevante"},
    "api_gold": {"habilitada", "token_env", "limite_pagina"},
    "eventos": {"herdar", "feriados_br", "feriados_pais", "remover", "eventos",
               "regionais"},
    "analise": {"destaques", "fluxo", "qualidade", "descritiva", "decisao", "resultado",
                "metas", "razoes", "condicoes", "personas", "dax",
                "ano_fiscal_fim", "nome_exibicao", "bidirecionais", "treatas",
                "calendario_fiscal", "turnos", "calendario_operacional",
                "semana_trabalho"},
    "ml": {"serie", "classificacao", "segmentacao", "anomalias", "texto",
           "monitoramento", "alvo", "tabela", "data"},
    "banco": {"descricao", "conexao_origem_env", "conexao_destino_env",
              "conexao_env", "schema_origem", "schema_silver", "schema_gold",
              "modelo_analitico", "tabelas", "regras_tabelas",
              "relacionamentos", "relatorios", "regras", "ignorar",
              "particionar_fato_acima_de", "tamanho_lote_extracao",
              "limite_amostra_relatorio", "limite_detalhes_governanca",
              "quarentena_max_linhas_iqr", "max_colunas_iqr_por_tabela",
              "quarentena_fator_iqr", "pasta_datalake",
              "tratamento_chaves_sem_correspondencia",
              "exigir_metadados_semanticos", "objetivo_analise",
              "perguntas_negocio", "responsavel", "privacidade",
              "calendario", "hierarquias", "seguranca", "visualizacao_web"},
}
_COR_HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")
_CAMPOS_CALENDARIO = {"data", "ano", "semestre", "bimestre",
                      "quadrimestre", "quinzena",
                      "ano_quinzena_numero", "decada",
                      "ano_bissexto",
                      "trimestre", "mes", "nome_mes", "ano_mes",
                      "ano_mes_numero", "dia", "dia_semana_numero",
                      "nome_dia_semana", "fim_de_semana", "em_evento",
                      "eh_feriado", "dia_util", "dia_trabalho",
                      "evento_principal", "tipo_evento",
                      "ano_iso", "semana_iso", "ano_semana_iso",
                      "ano_fiscal", "trimestre_fiscal", "periodo_fiscal",
                      "semana_fiscal", "semana_no_periodo",
                      "rotulo_periodo_fiscal",
                      "ano_periodo_fiscal_numero", "semanas_ano_fiscal",
                      "ano_operacional", "rotulo_ano_operacional",
                      "periodo_operacional",
                      "numero_periodo_operacional",
                      "rotulo_periodo_operacional",
                      "ano_periodo_operacional_numero",
                      "dia_no_ano_operacional",
                      "dia_no_periodo_operacional"}



def _colunas_regionais(projeto) -> set:
    """Colunas do calendário geradas pelos regionais declarados."""
    eventos = (projeto or {}).get("eventos")
    regionais = eventos.get("regionais") \
        if isinstance(eventos, dict) else None
    if not isinstance(regionais, dict):
        return set()
    return {f"{prefixo}_{slug}" for slug in regionais
            for prefixo in ("eh_feriado", "dia_util", "feriado",
                            "dia_trabalho")}


def _colunas_equipes(projeto) -> set:
    """Colunas do calendário geradas pelas equipes declaradas."""
    analise = (projeto or {}).get("analise")
    semana = analise.get("semana_trabalho") \
        if isinstance(analise, dict) else None
    equipes = semana.get("equipes") if isinstance(semana, dict) else None
    if not isinstance(equipes, dict):
        return set()
    return {f"{prefixo}_equipe_{slug}" for slug in equipes
            for prefixo in ("dia_trabalho", "dia_util")}


def _colunas_compostas(projeto) -> set:
    """Colunas do calendário geradas pelas réguas compostas."""
    analise = (projeto or {}).get("analise")
    semana = analise.get("semana_trabalho") \
        if isinstance(analise, dict) else None
    compostas = semana.get("compostas") \
        if isinstance(semana, dict) else None
    if not isinstance(compostas, dict):
        return set()
    return {f"dia_util_composto_{slug}" for slug in compostas}


def _dias_semana_global(projeto) -> list:
    """Régua global declarada ou o padrão segunda a sexta."""
    from motor_lake.semana_trabalho import declarado, dias_declarados
    return dias_declarados(declarado(projeto)) or [1, 2, 3, 4, 5]


def _problemas_dias_semana(problemas, caminho, cfg, dias_global,
                           rotulo):
    """Valida {dias_uteis} de região/equipe contra a régua global."""
    if not isinstance(cfg, dict) or not cfg:
        problemas.append(
            f"{caminho}: declare {{dias_uteis: [seg, ter, qua, qui, "
            f"sex, sab]}} (dias de trabalho {rotulo})")
        return
    problemas += problemas_segredos(cfg, caminho)
    for chave in cfg:
        if chave != "dias_uteis":
            problemas.append(
                f"{caminho}.{chave}: campo desconhecido (use "
                "dias_uteis; feriado continua em eventos)")
    dias = cfg.get("dias_uteis")
    if not isinstance(dias, list) or not dias:
        problemas.append(
            f"{caminho}.dias_uteis: lista com pelo menos um dia de "
            "trabalho ([seg, sab] ou [1, 6]; 1=segunda, 7=domingo)")
        return
    from motor_lake.semana_trabalho import numero_do_dia
    numeros = [numero_do_dia(d) for d in dias]
    invalidos = [d for d, n in zip(dias, numeros) if n is None]
    if invalidos:
        problemas.append(
            f"{caminho}.dias_uteis: dia desconhecido {invalidos!r} "
            "(use seg/ter/qua/qui/sex/sab/dom, o nome do dia ou 1 a "
            "7, 1=segunda)")
    elif len(set(numeros)) != len(numeros):
        problemas.append(
            f"{caminho}.dias_uteis: dia repetido {dias!r} — cada "
            "dia de trabalho entra uma vez")
    elif sorted(numeros) == sorted(dias_global):
        problemas.append(
            f"{caminho}.dias_uteis: mesma régua da semana global "
            f"do projeto — declaração inútil esconde que ninguém "
            f"conferiu a régua {rotulo}; tire a declaração ou "
            "declare os dias reais")

def _colunas_escala(projeto) -> set:
    """Colunas do calendário geradas pela escala declarada."""
    analise = (projeto or {}).get("analise")
    turnos = analise.get("turnos") if isinstance(analise, dict) else None
    escala = turnos.get("escala") if isinstance(turnos, dict) else None
    equipes = escala.get("equipes") if isinstance(escala, dict) else None
    if not isinstance(equipes, dict):
        return set()
    return {f"escala_{equipe}" for equipe in equipes}


# Dica de lugar certo para as declarações que mais aparecem no nível
# errado: a mensagem nomeia a chave, o caminho e onde ela mora.
_DICAS_CHAVE = {
    "scd": "SCD mora na dimensão: modelo.dimensoes.<dimensao>.scd "
           "{tipo: 1} ou {tipo: 2, vigencia_de: <coluna de data>}",
    "ponte": "ponte muitos-para-muitos mora em modelo.pontes."
             "<nome>: {tabela, fato, dimensao}",
    "pontes": "pontes moram em modelo.pontes.<nome>: "
              "{tabela, fato, dimensao}",
    "snowflake": "snowflake (dimensão ligada em dimensão) não é "
                 "declaração suportada na esteira de arquivos: ligue "
                 "cada dimensão direto no fato ou complete atributos "
                 "com enriquecer — declarar e ignorar reatribuiria "
                 "o histórico em silêncio",
    "papeis_dimensao": "papel de dimensão (origem/destino, "
                       "vendedor/gerente) mora no fato: "
                       "modelo.fatos.<fato>.papeis_dimensao",
    "role_playing": "papel de dimensão mora no fato: "
                    "modelo.fatos.<fato>.papeis_dimensao "
                    "[{dimensao, papel, coluna}]",
}


def _typos(problemas, caminho, obj, nivel, estrito=False):
    if not isinstance(obj, dict):
        return
    conhecidos = _CAMPOS[nivel]
    for chave in obj:
        nome = str(chave)
        if nome in conhecidos or nome.startswith("_"):
            continue
        perto = difflib.get_close_matches(nome, conhecidos, n=1, cutoff=0.72)
        if not perto:
            perto = [c for c in conhecidos
                     if len(nome) >= 4 and (c.startswith(nome) or nome.startswith(c))]
        if estrito:
            dica = _DICAS_CHAVE.get(nome)
            problemas.append(
                f"{caminho}.{nome}: chave desconhecida em {nivel} — "
                "o motor não lê essa chave e ela seria ignorada em "
                f"silêncio; conhecidas: {', '.join(sorted(conhecidos))}"
                + (f"; você quis dizer '{perto[0]}'?" if perto else "")
                + (f"; {dica}" if dica else ""))
        elif perto:
            problemas.append(f"{caminho}.{nome}: campo desconhecido; você quis "
                             f"dizer '{perto[0]}'? (como está, ele é ignorado)")


def _nomes_expr(problemas, caminho, expr):
    """Nomes usados numa expressão/filtro; sintaxe quebrada reprova aqui."""
    if not isinstance(expr, str) or not expr.strip():
        problemas.append(f"{caminho}: precisa ser uma expressão em texto")
        return None
    try:
        arvore = ast.parse(expr, mode="eval")
    except SyntaxError:
        problemas.append(f"{caminho}: expressão inválida: {expr!r}")
        return None
    return {n.id for n in ast.walk(arvore) if isinstance(n, ast.Name)}



def _validar_regras(problemas, caminho, regras, tabelas=None):
    """Regras declarativas (anti-adivinhação): estrutura validada antes de rodar."""
    if regras is None:
        return
    from motor_lake.qualidade import validar_regras
    problemas += validar_regras(regras, tabelas=tabelas, caminho=caminho)


def _problemas_scd(problemas, caminho, dim, cols_tabela, tipos_tabela):
    """SCD declarado na dimensão: tipo 1 (sobrescreve, histórico
    reatribuído de propósito) ou tipo 2 (versões com vigência; o fato
    liga na versão vigente na data dele). Qualquer outra forma
    reprova nomeada — SCD declarado e ignorado é o defeito original."""
    scd = dim.get("scd")
    if scd is None:
        return
    if not isinstance(scd, dict) or not scd:
        problemas.append(
            f"{caminho}.scd: declare {{tipo: 1}} (sobrescreve o "
            "atributo; o histórico passa a valer pelo valor atual) ou "
            "{tipo: 2, vigencia_de: <coluna de data>} (guarda cada "
            "versão com vigência e o fato liga na versão da data dele)")
        return
    _typos(problemas, f"{caminho}.scd", scd, "scd", estrito=True)
    tipo = scd.get("tipo")
    if tipo not in (1, 2):
        problemas.append(
            f"{caminho}.scd.tipo: use 1 (sobrescreve) ou 2 (versões "
            f"com vigência); veio {tipo!r} — outro tipo não é "
            "suportado e não pode ser ignorado em silêncio")
        return
    for campo in ("vigencia_de", "vigencia_ate"):
        coluna = scd.get(campo)
        if coluna is None:
            continue
        if coluna not in cols_tabela:
            problemas.append(
                f"{caminho}.scd.{campo}: '{coluna}' não é coluna de "
                f"'{dim.get('tabela')}'")
        elif tipos_tabela.get(coluna, "data") != "data":
            problemas.append(
                f"{caminho}.scd.{campo}: '{coluna}' precisa ser "
                f"coluna do tipo data (está "
                f"{tipos_tabela.get(coluna)!r})")
        if coluna in _lista(dim.get("chave")):
            problemas.append(
                f"{caminho}.scd.{campo}: '{coluna}' já é a chave da "
                "dimensão; vigência é a data em que a versão do "
                "atributo passou a valer")
    if tipo == 2 and not scd.get("vigencia_de"):
        problemas.append(
            f"{caminho}.scd.vigencia_de: tipo 2 pede a coluna de "
            "data em que cada versão do atributo passou a valer "
            "(sem ela não há como saber qual versão valia na data "
            "do fato)")
    if tipo == 1 and scd.get("vigencia_ate"):
        problemas.append(
            f"{caminho}.scd.vigencia_ate: só vale no tipo 2 (no "
            "tipo 1 seria ignorada em silêncio)")


def _ligacoes_fato(fato):
    """Ligações fato→dimensão declaradas: [(rotulo, dimensao, mapa)]
    onde mapa = {coluna_da_chave_da_dimensao: coluna_no_fato} ou
    None quando a coluna do fato é a própria chave (ligação comum).
    Papel (role-playing) traz o mapa explícito."""
    ligacoes = [(str(nd), nd, None)
                for nd in _lista(fato.get("dimensoes"))]
    for entrada in _lista(fato.get("papeis_dimensao")):
        if not isinstance(entrada, dict):
            continue
        nd, papel = entrada.get("dimensao"), entrada.get("papel")
        if isinstance(entrada.get("colunas"), dict):
            mapa = dict(entrada["colunas"])
        elif entrada.get("coluna"):
            mapa = {"__coluna__": entrada["coluna"]}
        else:
            mapa = {}
        ligacoes.append((f"{nd} (papel {papel})", nd, mapa))
    return ligacoes


def _validar_visualizacao_web(problemas, base, projeto):
    viz = (projeto or {}).get("visualizacao_web")
    if viz is None:
        return
    if not isinstance(viz, dict):
        problemas.append(f"{base}.visualizacao_web: precisa ser um mapa "
                         "(as 9 bibliotecas: echarts, d3, deck_gl, maplibre, three, "
            "vega_lite, gsap, leaflet, observable_plot: true/false)")
        return
    _typos(problemas, f"{base}.visualizacao_web", viz,
           "visualizacao_web", estrito=True)
    for chave, valor in viz.items():
        if chave in ("echarts", "d3", "deck_gl", "maplibre", "three",
                     "vega_lite", "gsap", "leaflet",
                     "observable_plot") and not isinstance(valor, bool):
            problemas.append(
                f"{base}.visualizacao_web.{chave}: true ou false "
                f"(veio {valor!r})")


def _validar_identidade(problemas, base, projeto):
    ident = (projeto or {}).get("identidade")
    if ident is None:
        return
    if not isinstance(ident, dict):
        problemas.append(f"{base}.identidade: precisa ser um mapa "
                         "(cor_primaria, cor_secundaria, logo_arquivo, logo_origem)")
        return
    _typos(problemas, f"{base}.identidade", ident, "identidade", estrito=True)
    for chave in ("cor_primaria", "cor_secundaria"):
        valor = ident.get(chave)
        if valor is not None and not (isinstance(valor, str)
                                      and _COR_HEX.match(valor)):
            problemas.append(f"{base}.identidade.{chave}: cor #RRGGBB "
                             f"(veio {valor!r})")
    if ident.get("logo_arquivo") and not ident.get("logo_origem"):
        problemas.append(f"{base}.identidade.logo_origem: obrigatória com "
                         "logo_arquivo (procedência da biblioteca de originais)")


def _validar_funcionalidades(problemas, base, projeto):
    """Itens 1–6: filtro/detalhe, camada semântica, alertas,
    agendamento e API gold — declarativo e validado, sem segredo."""
    from motor_lake.funcionalidades import (AGREGACOES as _AGG_SEM,
                                            FORMATOS as _FMT_SEM,
                                            OPERADORES, cron_valido)
    func = (projeto or {}).get("funcionalidades")
    if func is not None:
        if not isinstance(func, dict):
            problemas.append(f"{base}.funcionalidades: precisa ser um mapa")
        else:
            _typos(problemas, f"{base}.funcionalidades", func,
                   "funcionalidades", estrito=True)
            for chave in ("filtro_cruzado", "visoes_salvas"):
                if chave in func and not isinstance(func[chave], bool):
                    problemas.append(
                        f"{base}.funcionalidades.{chave}: true ou false")
            detalhe = func.get("detalhe_ao_clicar")
            if isinstance(detalhe, dict):
                _typos(problemas,
                       f"{base}.funcionalidades.detalhe_ao_clicar",
                       detalhe, "detalhe_ao_clicar", estrito=True)
                limite = detalhe.get("limite")
                if limite is not None and (
                        not isinstance(limite, int)
                        or isinstance(limite, bool)
                        or not 1 <= limite <= 1000):
                    problemas.append(
                        f"{base}.funcionalidades.detalhe_ao_clicar.limite: "
                        "inteiro de 1 a 1000 (limite declarado de linhas)")
            elif detalhe is not None and not isinstance(detalhe, bool):
                problemas.append(
                    f"{base}.funcionalidades.detalhe_ao_clicar: true/false "
                    "ou {ativo, limite}")
    metricas = (projeto or {}).get("metricas_semanticas")
    nomes_metricas = set()
    if metricas is not None:
        if not isinstance(metricas, dict):
            problemas.append(f"{base}.metricas_semanticas: precisa ser um mapa")
        else:
            for nome, cfg in metricas.items():
                nomes_metricas.add(str(nome))
                caminho = f"{base}.metricas_semanticas.{nome}"
                if not isinstance(cfg, dict):
                    problemas.append(f"{caminho}: precisa ser um mapa")
                    continue
                _typos(problemas, caminho, cfg, "metrica_semantica",
                       estrito=True)
                for campo in ("dono", "unidade", "formato"):
                    if not cfg.get(campo):
                        problemas.append(
                            f"{caminho}.{campo}: obrigatório na camada "
                            "semântica (indicador com dono e formato)")
                if cfg.get("formato") and cfg["formato"] not in _FMT_SEM:
                    problemas.append(
                        f"{caminho}.formato: use um de {sorted(_FMT_SEM)}")
                agg = cfg.get("agregacao") or "soma"
                if agg not in _AGG_SEM:
                    problemas.append(
                        f"{caminho}.agregacao: use uma de {sorted(_AGG_SEM)}")
                if bool(cfg.get("fato")) != bool(cfg.get("coluna")) \
                        and agg != "contagem":
                    problemas.append(
                        f"{caminho}: declare fato E coluna (ou nenhum, "
                        "para ler do relatório publicado)")
    alertas = (projeto or {}).get("alertas_negocio")
    if alertas is not None:
        if not isinstance(alertas, dict):
            problemas.append(f"{base}.alertas_negocio: precisa ser um mapa")
        else:
            for nome, cfg in alertas.items():
                caminho = f"{base}.alertas_negocio.{nome}"
                if not isinstance(cfg, dict):
                    problemas.append(f"{caminho}: precisa ser um mapa")
                    continue
                _typos(problemas, caminho, cfg, "alerta_negocio",
                       estrito=True)
                if not cfg.get("metrica"):
                    problemas.append(f"{caminho}.metrica: obrigatória")
                elif nomes_metricas and str(cfg["metrica"]) not in nomes_metricas:
                    problemas.append(
                        f"{caminho}.metrica: {cfg['metrica']!r} não está em "
                        "metricas_semanticas (alerta lê a mesma definição)")
                if (cfg.get("operador") or ">") not in OPERADORES:
                    problemas.append(
                        f"{caminho}.operador: use um de {list(OPERADORES)}")
                if not _eh_numero(cfg.get("limite")):
                    problemas.append(f"{caminho}.limite: número obrigatório")
    agendamento = (projeto or {}).get("agendamento")
    if agendamento is not None:
        if not isinstance(agendamento, dict):
            problemas.append(f"{base}.agendamento: precisa ser um mapa")
        else:
            _typos(problemas, f"{base}.agendamento", agendamento,
                   "agendamento", estrito=True)
            if agendamento.get("cron") and not cron_valido(
                    agendamento["cron"]):
                problemas.append(
                    f"{base}.agendamento.cron: expressão cron de 5 campos "
                    f"inválida ({agendamento['cron']!r})")
            limiar = agendamento.get("variacao_relevante_percentual")
            if limiar is not None and (not _eh_numero(limiar) or limiar < 0):
                problemas.append(
                    f"{base}.agendamento.variacao_relevante_percentual: "
                    "número >= 0")
    api = (projeto or {}).get("api_gold")
    if api is not None:
        if not isinstance(api, dict):
            problemas.append(f"{base}.api_gold: precisa ser um mapa")
        else:
            _typos(problemas, f"{base}.api_gold", api, "api_gold",
                   estrito=True)
            if "habilitada" in api and not isinstance(api["habilitada"], bool):
                problemas.append(f"{base}.api_gold.habilitada: true ou false")
            if api.get("habilitada") is True and not api.get("token_env"):
                problemas.append(
                    f"{base}.api_gold.token_env: obrigatório com a API "
                    "habilitada (nome da variável no .env; segredo nunca "
                    "no YAML)")
            if api.get("token_env") and not _ENV.match(str(api["token_env"])):
                problemas.append(
                    f"{base}.api_gold.token_env: nome de variável do .env "
                    "em maiúsculas")
            limite = api.get("limite_pagina")
            if limite is not None and (not isinstance(limite, int)
                                       or isinstance(limite, bool)
                                       or limite < 1):
                problemas.append(
                    f"{base}.api_gold.limite_pagina: inteiro >= 1")


def _validar_cruzado(problemas, base, projeto, tabelas, fontes):
    """Referências entre blocos e contradições que só aparecem cruzando o YAML.

    Sem isto, coluna digitada errada no modelo/relatório/ML/privacidade só
    quebrava no meio da esteira (KeyError cru) — ou pior, mascaramento de
    coluna inexistente passava e o dado pessoal ia publicado.
    """
    _typos(problemas, base, projeto, "projeto", estrito=True)
    regional = projeto.get("regional")
    if regional is not None:
        if not isinstance(regional, dict):
            problemas.append(f"{base}.regional: precisa ser um mapa "
                             "(idioma, moeda, formato_data)")
        else:
            from motor_lake.config import IDIOMAS, MOEDAS
            for chave in regional:
                if chave not in ("idioma", "moeda", "formato_data"):
                    problemas.append(f"{base}.regional.{chave}: campo desconhecido "
                                     "(use idioma, moeda, formato_data)")
            if regional.get("idioma") and regional["idioma"] not in IDIOMAS:
                problemas.append(f"{base}.regional.idioma: use um de "
                                 f"{sorted(IDIOMAS)} (veio {regional['idioma']!r})")
            if regional.get("moeda") and \
                    str(regional["moeda"]).upper() not in MOEDAS:
                problemas.append(f"{base}.regional.moeda: use um de "
                                 f"{sorted(MOEDAS)} (veio {regional['moeda']!r})")
            formato_data = regional.get("formato_data")
            if formato_data and str(formato_data).upper() not in ("DMY", "MDY") \
                    and "%" not in str(formato_data):
                problemas.append(f"{base}.regional.formato_data: use DMY, MDY ou "
                                 f"strftime (ex.: %m/%d/%Y), veio {formato_data!r}")
    for campo in ("nome_exibicao", "descricao"):
        if campo in projeto and not isinstance(projeto[campo], str):
            problemas.append(f"{base}.{campo}: precisa ser texto (veio {projeto[campo]!r})")
    for nf, fonte in (fontes or {}).items():
        if isinstance(fonte, dict):
            _typos(problemas, f"{base}.fontes.{nf}", fonte, "fonte")
            url = fonte.get("url")
            if fonte.get("tipo") == "api" and url and not str(url).startswith(("http://", "https://")):
                problemas.append(f"{base}.fontes.{nf}.url: fonte de API precisa de endereço http(s) (veio {url!r})")
    cols = {}       # tabela -> colunas declaradas + derivadas
    tipos = {}
    for nt, tabela in tabelas.items():
        if not isinstance(tabela, dict):
            continue
        ct = f"{base}.tabelas.{nt}"
        _typos(problemas, ct, tabela, "tabela")
        if tabela.get("arquivos") and tabela.get("fonte"):
            problemas.append(f"{ct}: declare 'arquivos' OU 'fonte', não os dois "
                             "(a esteira leria só um e o outro seria ignorado)")
        aba = tabela.get("aba")
        if aba is not None and not (isinstance(aba, str) and aba.strip()
                                    or isinstance(aba, int) and not isinstance(aba, bool) and aba >= 0):
            problemas.append(f"{ct}.aba: precisa ser o nome da aba ou índice >= 0 (veio {aba!r})")
        compaction = tabela.get("compaction")
        if compaction is not None:
            # compaction declarada: mínimo errado consolidaria cedo
            # demais ou nunca, em silêncio
            if not isinstance(compaction, dict) or not compaction:
                problemas.append(f"{ct}.compaction: declare "
                                 "{minimo_arquivos: N} (a partir de "
                                 "quantos arquivos pequenos "
                                 "consolidar)")
            else:
                for chave_c in compaction:
                    if chave_c != "minimo_arquivos":
                        problemas.append(
                            f"{ct}.compaction.{chave_c}: campo "
                            "desconhecido (use minimo_arquivos; "
                            "originais nunca são apagados)")
                minimo_c = compaction.get("minimo_arquivos")
                if minimo_c is not None and (
                        not isinstance(minimo_c, int)
                        or isinstance(minimo_c, bool)
                        or minimo_c < 2 or minimo_c > 100_000):
                    problemas.append(
                        f"{ct}.compaction.minimo_arquivos: inteiro "
                        f"de 2 a 100000 (veio {minimo_c!r})")
        chave = _lista(tabela.get("chave"))
        if len(chave) != len(set(map(str, chave))):
            problemas.append(f"{ct}.chave: coluna repetida na chave {chave!r}")
        declaradas = tabela.get("colunas") if isinstance(tabela.get("colunas"), dict) else {}
        derivadas = tabela.get("derivadas") if isinstance(tabela.get("derivadas"), dict) else {}
        cols[nt] = set(declaradas) | set(derivadas)
        tipos[nt] = {nc: (c or {}).get("tipo", "texto") if isinstance(c, dict) else "texto"
                     for nc, c in declaradas.items()}
        for nc, coluna in declaradas.items():
            if not isinstance(coluna, dict):
                continue
            cc = f"{ct}.colunas.{nc}"
            _typos(problemas, cc, coluna, "coluna")
            origem = coluna.get("origem")
            if origem is not None:
                origens = _lista(origem)
                if (not origens or any(not isinstance(o, str) or not o.strip() for o in origens)
                        or len(origens) != len(set(origens))):
                    problemas.append(f"{cc}.origem: precisa ser o nome da coluna na fonte "
                                     f"(ou lista de nomes sem repetir); veio {origem!r}")
            if "mapa" in coluna and not isinstance(coluna["mapa"], dict):
                problemas.append(f"{cc}.mapa: precisa ser um mapa de-para {{valor: novo}}")
            if "valores" in coluna and isinstance(coluna["valores"], list):
                valores = coluna["valores"]
                if not valores:
                    problemas.append(f"{cc}.valores: lista vazia reprovaria todas as linhas; "
                                     "declare os valores permitidos ou tire o campo")
                elif len({repr(v) for v in valores}) != len(valores):
                    problemas.append(f"{cc}.valores: valor repetido na lista {valores!r}")
            for campo in ("minimo", "maximo"):
                valor = coluna.get(campo)
                if valor is not None and _eh_numero(valor) and not math.isfinite(valor):
                    problemas.append(f"{cc}.{campo}: precisa ser número finito (veio {valor!r})")
                if valor is not None and tipos[nt].get(nc) not in ("numero", "inteiro"):
                    problemas.append(f"{cc}.{campo}: faixa só vale para coluna numero/inteiro "
                                     f"(esta é {tipos[nt].get(nc)!r})")
    modelo = projeto.get("modelo") if isinstance(projeto.get("modelo"), dict) else {}
    _typos(problemas, f"{base}.modelo", modelo, "modelo", estrito=True)
    dimensoes = modelo.get("dimensoes") if isinstance(modelo.get("dimensoes"), dict) else {}
    fatos = modelo.get("fatos") if isinstance(modelo.get("fatos"), dict) else {}
    dim_cols = {}
    for nd, dim in dimensoes.items():
        cd = f"{base}.modelo.dimensoes.{nd}"
        if isinstance(dim, dict):
            _typos(problemas, cd, dim, "dimensao", estrito=True)
        if not isinstance(dim, dict) or dim.get("tabela") not in cols:
            continue
        disponiveis = set(cols[dim["tabela"]])
        for parte in _lista(dim.get("chave")):
            if parte not in disponiveis:
                problemas.append(f"{cd}.chave: '{parte}' não é coluna de '{dim['tabela']}'")
        for atributo in _lista(dim.get("atributos")):
            if atributo not in disponiveis:
                problemas.append(f"{cd}.atributos: '{atributo}' não é coluna de '{dim['tabela']}'")
        enr = dim.get("enriquecer") if isinstance(dim.get("enriquecer"), dict) else {}
        if enr:
            ligar = enr.get("ligar") if isinstance(enr.get("ligar"), dict) else {}
            if enr.get("ligar") is not None and not isinstance(enr["ligar"], dict):
                problemas.append(f"{cd}.enriquecer.ligar: precisa ser um mapa {{coluna: coluna}}")
            for de, para in ligar.items():
                if de not in disponiveis:
                    problemas.append(f"{cd}.enriquecer.ligar: '{de}' não é coluna de '{dim['tabela']}'")
                if enr.get("tabela") in cols and para not in cols[enr["tabela"]]:
                    problemas.append(f"{cd}.enriquecer.ligar: '{para}' não é coluna de '{enr['tabela']}'")
            for trazer in _lista(enr.get("trazer")):
                if enr.get("tabela") in cols and trazer not in cols[enr["tabela"]]:
                    problemas.append(f"{cd}.enriquecer.trazer: '{trazer}' não é coluna de '{enr['tabela']}'")
            disponiveis |= set(_lista(enr.get("trazer")))
        _problemas_scd(problemas, cd, dim, cols[dim["tabela"]],
                       tipos.get(dim["tabela"], {}))
        if isinstance(dim.get("scd"), dict) \
                and dim["scd"].get("tipo") == 2:
            disponiveis |= {"vigencia_de", "vigencia_ate", "vigente"}
        dim_cols[nd] = disponiveis | {f"sk_{nd[4:] if nd.startswith('dim_') else nd}"}
    fato_cols = {}
    for nf, fato in fatos.items():
        cf = f"{base}.modelo.fatos.{nf}"
        if isinstance(fato, dict):
            _typos(problemas, cf, fato, "fato", estrito=True)
        if not isinstance(fato, dict) or fato.get("tabela") not in cols:
            continue
        da_tabela = cols[fato["tabela"]]
        for campo in ("grao", "degeneradas"):
            for parte in _lista(fato.get(campo)):
                if parte not in da_tabela:
                    problemas.append(f"{cf}.{campo}: '{parte}' não é coluna de '{fato['tabela']}'")
        data_col = fato.get("data")
        if data_col is not None:
            if data_col not in da_tabela:
                problemas.append(f"{cf}.data: '{data_col}' não é coluna de '{fato['tabela']}'")
            elif tipos[fato["tabela"]].get(data_col, "data") != "data":
                problemas.append(f"{cf}.data: '{data_col}' precisa ser coluna do tipo data "
                                 f"(está {tipos[fato['tabela']].get(data_col)!r})")
        medidas_fato = fato.get("medidas")
        nomes_medidas = list(medidas_fato) if isinstance(medidas_fato, dict) else _lista(medidas_fato)
        if isinstance(medidas_fato, dict):
            for nm, agg in medidas_fato.items():
                if agg == "percentual":
                    problemas.append(
                        f"{cf}.medidas.{nm}: percentual é medida de "
                        "relatório, não agregação do fato")
                elif agg not in AGREGACOES:
                    problemas.append(f"{cf}.medidas.{nm}: agregação precisa ser uma de "
                                     f"{sorted(AGREGACOES)} (veio {agg!r})")
                if agg != "contagem" and nm not in da_tabela:
                    problemas.append(f"{cf}.medidas: '{nm}' não é coluna de '{fato['tabela']}'")
        else:
            for nm in nomes_medidas:
                if nm not in da_tabela:
                    problemas.append(f"{cf}.medidas: '{nm}' não é coluna de '{fato['tabela']}'")
        # pesos da média ponderada: pesos: {nota: quantidade} — a chave
        # precisa ser medida declarada e o peso, coluna da tabela; peso
        # errado em silêncio viraria média simples rotulada de ponderada
        pesos = fato.get("pesos")
        if pesos is not None:
            if not isinstance(pesos, dict):
                problemas.append(f"{cf}.pesos: precisa ser um mapa "
                                 "{medida: coluna_peso}")
            else:
                for nm, peso in pesos.items():
                    if nm not in nomes_medidas:
                        problemas.append(
                            f"{cf}.pesos.{nm}: '{nm}' não é medida "
                            f"declarada deste fato")
                    if peso not in da_tabela:
                        problemas.append(
                            f"{cf}.pesos.{nm}: peso '{peso}' não é coluna "
                            f"de '{fato['tabela']}'")
                    elif peso == nm:
                        problemas.append(
                            f"{cf}.pesos.{nm}: peso não pode ser a própria "
                            "medida")
        # Ligações fato→dimensão: comum (dimensoes: [dim_x], a coluna
        # do fato é a chave da dimensão) e papel/role-playing
        # (papeis_dimensao: [{dimensao, papel, coluna}] — a mesma
        # dimensão entra duas vezes com colunas e sk distintos, ex.:
        # cidade de origem e de destino). Mesma coluna do fato
        # alimentando duas ligações resolvia as duas do mesmo valor
        # em silêncio: agora reprova nomeando coluna e ligações.
        declaradas = _lista(fato.get("dimensoes"))
        if len(declaradas) != len(set(map(str, declaradas))):
            problemas.append(
                f"{cf}.dimensoes: dimensão repetida {declaradas!r} — "
                "a mesma dimensão em dois papéis (origem/destino, "
                "vendedor/gerente) se declara em papeis_dimensao: "
                "[{dimensao, papel, coluna}], com uma coluna do fato "
                "para cada papel")
        for nd in declaradas:
            if not isinstance(nd, str):
                problemas.append(
                    f"{cf}.dimensoes: entrada {nd!r} não é nome de "
                    "dimensão; papel se declara em papeis_dimensao: "
                    "[{dimensao, papel, coluna}]")
            elif nd in fatos:
                problemas.append(
                    f"{cf}.dimensoes: '{nd}' é outro FATO, não "
                    "dimensão — fato ligado direto em fato (M:N) não "
                    "é suportado; declare a ponte em modelo.pontes."
                    "<nome>: {tabela, fato, dimensao} com a tabela "
                    "que liga os dois lados")
            elif nd not in dimensoes:
                problemas.append(
                    f"{cf}.dimensoes: dimensão '{nd}' não declarada")
        papeis_dim = fato.get("papeis_dimensao")
        if papeis_dim is not None and not isinstance(papeis_dim, list):
            problemas.append(
                f"{cf}.papeis_dimensao: lista de papéis "
                "[{dimensao, papel, coluna}]")
            papeis_dim = []
        sks_vistos = {f"sk_{nd[4:] if str(nd).startswith('dim_') else nd}"
                      for nd in declaradas if isinstance(nd, str)}
        papeis_vistos = set()
        for i, entrada in enumerate(papeis_dim or []):
            cp = f"{cf}.papeis_dimensao[{i}]"
            if not isinstance(entrada, dict) or not entrada:
                problemas.append(
                    f"{cp}: declare {{dimensao: dim_x, papel: "
                    "origem, coluna: cidade_origem}}")
                continue
            _typos(problemas, cp, entrada, "papel_dimensao",
                   estrito=True)
            nd, papel = entrada.get("dimensao"), entrada.get("papel")
            if nd in fatos:
                problemas.append(
                    f"{cp}.dimensao: '{nd}' é outro FATO — fato-fato "
                    "direto não é suportado; declare modelo.pontes."
                    "<nome>: {tabela, fato, dimensao}")
            elif nd not in dimensoes:
                problemas.append(
                    f"{cp}.dimensao: dimensão '{nd}' não declarada")
            if not isinstance(papel, str) or not re.fullmatch(
                    r"[a-z][a-z0-9_]*", papel or ""):
                problemas.append(
                    f"{cp}.papel: nome do papel em minúsculas com "
                    f"underscore (ele vira a coluna sk_..._{papel}); "
                    f"veio {papel!r}")
            elif (nd, papel) in papeis_vistos:
                problemas.append(
                    f"{cp}: papel '{papel}' repetido para '{nd}' — "
                    "cada papel entra uma vez, com a coluna dele")
            papeis_vistos.add((nd, papel))
            sk_papel = (f"sk_{str(nd)[4:] if str(nd).startswith('dim_') else nd}"
                        f"_{papel}")
            if sk_papel in sks_vistos:
                problemas.append(
                    f"{cp}: a coluna '{sk_papel}' colidiria com "
                    "outra ligação deste fato; troque o nome do papel")
            sks_vistos.add(sk_papel)
            coluna, colunas_mapa = entrada.get("coluna"), \
                entrada.get("colunas")
            if bool(coluna) == bool(colunas_mapa):
                problemas.append(
                    f"{cp}: declare UMA forma de ligar: coluna "
                    "(chave simples da dimensão) OU colunas: "
                    "{chave_da_dimensao: coluna_do_fato} (chave "
                    "composta)")
            elif coluna and coluna not in da_tabela:
                problemas.append(
                    f"{cp}.coluna: '{coluna}' não é coluna de "
                    f"'{fato['tabela']}'")
            elif colunas_mapa:
                if not isinstance(colunas_mapa, dict):
                    problemas.append(
                        f"{cp}.colunas: mapa {{chave_da_dimensao: "
                        "coluna_do_fato}}")
                else:
                    chave_dim = _lista(
                        (dimensoes.get(nd) or {}).get("chave")) \
                        if isinstance(dimensoes.get(nd), dict) else []
                    if chave_dim and set(colunas_mapa) != set(chave_dim):
                        problemas.append(
                            f"{cp}.colunas: precisa mapear toda a "
                            f"chave de '{nd}' {chave_dim!r} (veio "
                            f"{sorted(colunas_mapa)!r})")
                    for de, para in colunas_mapa.items():
                        if para not in da_tabela:
                            problemas.append(
                                f"{cp}.colunas.{de}: '{para}' não é "
                                f"coluna de '{fato['tabela']}'")
        coluna_ligacao = {}
        for rotulo, nd, mapa in _ligacoes_fato(fato):
            dim = dimensoes.get(nd) \
                if isinstance(dimensoes.get(nd), dict) else {}
            if not dim:
                continue
            chave_dim = _lista(dim.get("chave"))
            if mapa is None:
                pares = [(parte, parte) for parte in chave_dim]
                for parte in chave_dim:
                    if parte not in da_tabela:
                        problemas.append(
                            f"{cf}.dimensoes: a chave '{parte}' de "
                            f"'{nd}' não existe em '{fato['tabela']}', "
                            "então o fato não liga na dimensão — se a "
                            "coluna do fato tem outro nome, declare o "
                            "papel em papeis_dimensao: [{dimensao, "
                            "papel, coluna}]")
            elif "__coluna__" in mapa:
                if len(chave_dim) != 1:
                    problemas.append(
                        f"{cf}.papeis_dimensao: '{nd}' tem chave "
                        f"composta {chave_dim!r}; ligue com colunas: "
                        "{chave_da_dimensao: coluna_do_fato}, não "
                        "com coluna única")
                pares = [(chave_dim[0], mapa["__coluna__"])] \
                    if chave_dim else []
            else:
                pares = [(parte, mapa.get(parte)) for parte in chave_dim]
            for _parte, coluna_fato in pares:
                if not coluna_fato:
                    continue
                if coluna_fato in coluna_ligacao:
                    problemas.append(
                        f"{cf}: a coluna '{coluna_fato}' de "
                        f"'{fato['tabela']}' alimenta duas ligações "
                        f"({coluna_ligacao[coluna_fato]} e {rotulo}) "
                        "— as duas resolveriam do mesmo valor em "
                        "silêncio; cada papel/dimensão precisa da "
                        "sua coluna no fato (declare papeis_dimensao "
                        "com colunas distintas) ou tire uma ligação")
                coluna_ligacao[coluna_fato] = rotulo
            scd_dim = dim.get("scd") if isinstance(
                dim.get("scd"), dict) else {}
            if scd_dim.get("tipo") == 2 and not data_col:
                problemas.append(
                    f"{cf}.data: '{nd}' é SCD tipo 2 e o fato não "
                    "declara 'data' — sem a data do fato não há "
                    "como escolher a versão vigente da dimensão")
        # datas de papel (role-playing: entrega/pagamento ao lado da data
        # ativa do pedido): relação INATIVA com o calendário, medida via
        # USERELATIONSHIP. Declarar a data ativa de novo aqui criaria duas
        # relações ativas — o Power BI recusa e a medida sairia errada.
        papeis = _lista(fato.get("datas_papel"))
        if len(papeis) != len(set(map(str, papeis))):
            problemas.append(f"{cf}.datas_papel: coluna repetida {papeis!r}")
        for papel in papeis:
            if papel not in da_tabela:
                problemas.append(f"{cf}.datas_papel: '{papel}' não é coluna de "
                                 f"'{fato['tabela']}'")
            elif papel == data_col:
                problemas.append(f"{cf}.datas_papel: '{papel}' já é a data ativa "
                                 "do fato; papel é para as OUTRAS datas")
            elif tipos[fato["tabela"]].get(papel, "data") != "data":
                problemas.append(f"{cf}.datas_papel: '{papel}' precisa ser coluna "
                                 f"do tipo data (está {tipos[fato['tabela']].get(papel)!r})")
        fato_cols[nf] = (set(_lista(fato.get("grao"))) | set(_lista(fato.get("degeneradas")))
                         | set(papeis)
                         | set(nomes_medidas) | ({"data", data_col} if data_col else set())
                         | {f"sk_{nd[4:] if str(nd).startswith('dim_') else nd}"
                            for nd in _lista(fato.get("dimensoes"))
                            if isinstance(nd, str)}
                         | {f"sk_{str(e.get('dimensao'))[4:] if str(e.get('dimensao')).startswith('dim_') else e.get('dimensao')}_{e.get('papel')}"
                            for e in _lista(fato.get("papeis_dimensao"))
                            if isinstance(e, dict) and e.get("papel")})
    # Pontes muitos-para-muitos (modelo.pontes): tabela que liga o
    # grão do fato à chave da dimensão (pedido × categorias). Sem
    # declaração válida a ponte não existe — declarar e ignorar era
    # o defeito; fato-fato direto reprova acima, nomeado.
    pontes = modelo.get("pontes")
    if pontes is not None and not isinstance(pontes, dict):
        problemas.append(
            f"{base}.modelo.pontes: mapa de pontes "
            "{nome: {tabela, fato, dimensao}}")
        pontes = {}
    for np_, ponte in (pontes or {}).items():
        cp = f"{base}.modelo.pontes.{np_}"
        _checar_segmento(problemas, cp, np_, "nome de ponte")
        if not isinstance(ponte, dict) or not ponte:
            problemas.append(
                f"{cp}: declare {{tabela: <tabela que liga>, fato: "
                "<fato>, dimensao: <dimensão>}}")
            continue
        _typos(problemas, cp, ponte, "ponte", estrito=True)
        tabela_ponte = ponte.get("tabela")
        if tabela_ponte not in cols:
            problemas.append(
                f"{cp}.tabela: precisa apontar para uma tabela "
                f"declarada (veio {tabela_ponte!r})")
            continue
        da_ponte = cols[tabela_ponte]
        fato_ponte = fatos.get(ponte.get("fato")) \
            if isinstance(fatos.get(ponte.get("fato")), dict) else None
        if ponte.get("fato") in dimensoes:
            problemas.append(
                f"{cp}.fato: '{ponte.get('fato')}' é dimensão; a "
                "ponte liga um FATO a uma dimensão")
        elif fato_ponte is None:
            problemas.append(
                f"{cp}.fato: fato '{ponte.get('fato')}' não "
                "declarado no modelo")
        else:
            for parte in _lista(fato_ponte.get("grao")):
                if parte not in da_ponte:
                    problemas.append(
                        f"{cp}: a tabela '{tabela_ponte}' não tem "
                        f"'{parte}' (grão de '{ponte['fato']}'), "
                        "então a ponte não liga no fato")
        dim_ponte = dimensoes.get(ponte.get("dimensao")) \
            if isinstance(dimensoes.get(ponte.get("dimensao")),
                          dict) else None
        if ponte.get("dimensao") in fatos:
            problemas.append(
                f"{cp}.dimensao: '{ponte.get('dimensao')}' é outro "
                "FATO — fato-fato direto não é suportado; a ponte "
                "liga fato a dimensão (M:N fato×dimensão)")
        elif dim_ponte is None:
            problemas.append(
                f"{cp}.dimensao: dimensão "
                f"'{ponte.get('dimensao')}' não declarada")
        else:
            chave_dim = _lista(dim_ponte.get("chave"))
            coluna_dim = ponte.get("coluna_dimensao")
            colunas_dim = ponte.get("colunas_dimensao")
            if bool(coluna_dim) == bool(colunas_dim) \
                    and (coluna_dim or colunas_dim):
                problemas.append(
                    f"{cp}: declare UMA forma de ligar na "
                    "dimensão: coluna_dimensao OU colunas_dimensao: "
                    "{chave_da_dimensao: coluna_da_ponte}")
            elif coluna_dim:
                if len(chave_dim) != 1:
                    problemas.append(
                        f"{cp}.coluna_dimensao: "
                        f"'{ponte['dimensao']}' tem chave composta "
                        f"{chave_dim!r}; use colunas_dimensao")
                elif coluna_dim not in da_ponte:
                    problemas.append(
                        f"{cp}.coluna_dimensao: '{coluna_dim}' não "
                        f"é coluna de '{tabela_ponte}'")
            elif colunas_dim:
                if not isinstance(colunas_dim, dict) \
                        or set(colunas_dim) != set(chave_dim):
                    problemas.append(
                        f"{cp}.colunas_dimensao: precisa mapear "
                        f"toda a chave de '{ponte['dimensao']}' "
                        f"{chave_dim!r}")
                else:
                    for de, para in colunas_dim.items():
                        if para not in da_ponte:
                            problemas.append(
                                f"{cp}.colunas_dimensao.{de}: "
                                f"'{para}' não é coluna de "
                                f"'{tabela_ponte}'")
            else:
                for parte in chave_dim:
                    if parte not in da_ponte:
                        problemas.append(
                            f"{cp}: a tabela '{tabela_ponte}' não "
                            f"tem a chave '{parte}' de "
                            f"'{ponte['dimensao']}'; declare "
                            "coluna_dimensao com o nome que ela tem "
                            "na ponte")
            scd_ponte = dim_ponte.get("scd") if isinstance(
                dim_ponte.get("scd"), dict) else {}
            if scd_ponte.get("tipo") == 2:
                problemas.append(
                    f"{cp}.dimensao: '{ponte['dimensao']}' é SCD "
                    "tipo 2 e a ponte não tem data para escolher a "
                    "versão vigente; ligue a dimensão direto no "
                    "fato (com data) ou declare tipo 1")
        peso = ponte.get("peso")
        if peso is not None and peso not in da_ponte:
            problemas.append(
                f"{cp}.peso: '{peso}' não é coluna de "
                f"'{tabela_ponte}'")
    for nr, rel in (projeto.get("relatorios") or {}).items() \
            if isinstance(projeto.get("relatorios"), dict) else []:
        if not isinstance(rel, dict):
            continue
        cr = f"{base}.relatorios.{nr}"
        _typos(problemas, cr, rel, "relatorio")
        if not rel.get("fato"):
            problemas.append(f"{cr}.fato: relatório precisa declarar de qual fato lê")
            continue
        if rel["fato"] not in fatos:
            problemas.append(f"{cr}.fato: fato '{rel['fato']}' não declarado no modelo")
            continue
        disponiveis = fato_cols.get(rel["fato"], set())
        agrupar = _lista(rel.get("agrupar_por"))
        for grupo in agrupar:
            texto = str(grupo)
            if "." in texto:
                prefixo, _, campo = texto.partition(".")
                if prefixo == "calendario":
                    if campo not in _CAMPOS_CALENDARIO:
                        problemas.append(f"{cr}.agrupar_por: 'calendario.{campo}' não existe "
                                         f"(campos: {sorted(_CAMPOS_CALENDARIO)})")
                elif prefixo in dim_cols:
                    if campo not in dim_cols[prefixo]:
                        problemas.append(f"{cr}.agrupar_por: '{texto}' não é atributo de '{prefixo}'")
                elif any(prefixo == f"{e.get('dimensao')}_{e.get('papel')}"
                         for e in _lista((fatos.get(rel["fato"]) or {})
                                         .get("papeis_dimensao"))
                         if isinstance(e, dict)):
                    # papel: dim_cidade_origem.cidade_origem
                    nd_papel = next(
                        e["dimensao"] for e in _lista(
                            (fatos.get(rel["fato"]) or {})
                            .get("papeis_dimensao"))
                        if isinstance(e, dict)
                        and prefixo == f"{e.get('dimensao')}_"
                        f"{e.get('papel')}")
                    if campo not in dim_cols.get(nd_papel, set()):
                        problemas.append(
                            f"{cr}.agrupar_por: '{texto}' não é "
                            f"atributo de '{nd_papel}' (papel)")
                else:
                    problemas.append(f"{cr}.agrupar_por: '{texto}' — '{prefixo}' não é dimensão "
                                     "declarada, papel dela nem 'calendario'")
            elif texto not in disponiveis:
                problemas.append(f"{cr}.agrupar_por: '{texto}' não está no fato '{rel['fato']}'")
        if len(agrupar) != len(set(map(str, agrupar))):
            problemas.append(f"{cr}.agrupar_por: agrupamento repetido {agrupar!r}")
        medidas = rel.get("medidas") if isinstance(rel.get("medidas"), dict) else {}
        calculadas = rel.get("calculadas") if isinstance(rel.get("calculadas"), dict) else {}
        for nm, medida in medidas.items():
            if not isinstance(medida, dict):
                problemas.append(f"{cr}.medidas.{nm}: precisa ser um mapa com a agregação")
                continue
            preenchidas = [k for k in medida if k in AGREGACOES and medida[k] not in (None, False)]
            if len(preenchidas) > 1:
                problemas.append(f"{cr}.medidas.{nm}: declare UMA agregação, não {preenchidas} "
                                 "(só a primeira valeria, em silêncio)")
            for agg in preenchidas:
                alvo = medida[agg]
                if agg in ("unico", "semiaditiva"):
                    problemas.append(
                        f"{cr}.medidas.{nm}.{agg}: {agg} é agregação do "
                        "fato (valor do grão/foto), não de relatório; no "
                        "relatório use soma/media/minimo/maximo/contagem/"
                        "distintos/percentual sobre o fato publicado")
                elif agg == "percentual":
                    nomes = _nomes_expr(problemas, f"{cr}.medidas.{nm}.percentual", alvo)
                    for nome in sorted((nomes or set()) - disponiveis - {"True", "False"}):
                        problemas.append(f"{cr}.medidas.{nm}.percentual: '{nome}' não está "
                                         f"no fato '{rel['fato']}'")
                elif agg != "contagem" and str(alvo) not in disponiveis:
                    problemas.append(f"{cr}.medidas.{nm}.{agg}: '{alvo}' não está no fato "
                                     f"'{rel['fato']}'")
        for nm, calc in calculadas.items():
            if not isinstance(calc, dict) or not calc.get("expressao"):
                problemas.append(f"{cr}.calculadas.{nm}: precisa declarar 'expressao'")
                continue
            nomes = _nomes_expr(problemas, f"{cr}.calculadas.{nm}.expressao", calc["expressao"])
            for nome in sorted((nomes or set()) - set(medidas) - set(calculadas)):
                problemas.append(f"{cr}.calculadas.{nm}.expressao: '{nome}' não é medida "
                                 "deste relatório")
            if calc.get("formato") and calc["formato"] not in FORMATOS:
                problemas.append(f"{cr}.calculadas.{nm}.formato: use um de {sorted(FORMATOS)}")
        if rel.get("filtro"):
            nomes = _nomes_expr(problemas, f"{cr}.filtro", rel["filtro"])
            for nome in sorted((nomes or set()) - disponiveis - {"True", "False", "and", "or", "not"}):
                problemas.append(f"{cr}.filtro: '{nome}' não está no fato '{rel['fato']}'")
        if rel.get("principal") and rel["principal"] not in set(medidas) | set(calculadas):
            problemas.append(f"{cr}.principal: '{rel['principal']}' não é medida deste relatório")
        base_min = rel.get("base_minima")
        if base_min is not None:
            if not isinstance(base_min, dict):
                problemas.append(f"{cr}.base_minima: precisa ser {{medida: ..., minimo: ...}}")
            else:
                if base_min.get("medida") not in set(medidas) | set(calculadas):
                    problemas.append(f"{cr}.base_minima.medida: '{base_min.get('medida')}' não é "
                                     "medida deste relatório")
                minimo = base_min.get("minimo")
                if not _eh_numero(minimo) or not math.isfinite(minimo) or minimo < 0:
                    problemas.append(f"{cr}.base_minima.minimo: número >= 0 (veio {minimo!r})")
        if rel.get("ordem") and rel["ordem"] not in ("valor", "categoria"):
            problemas.append(f"{cr}.ordem: use 'valor' ou 'categoria' (veio {rel['ordem']!r})")
        if rel.get("cor") and not _COR_HEX.match(str(rel["cor"])):
            problemas.append(f"{cr}.cor: cor precisa ser #RRGGBB (veio {rel['cor']!r})")
        for valor, cor in (rel.get("cores") or {}).items() if isinstance(rel.get("cores"), dict) else []:
            if not _COR_HEX.match(str(cor)):
                problemas.append(f"{cr}.cores.{valor}: cor precisa ser #RRGGBB (veio {cor!r})")
        if rel.get("cor_por") and rel["cor_por"] not in [str(g).split(".")[-1] for g in agrupar]:
            problemas.append(f"{cr}.cor_por: '{rel['cor_por']}' precisa ser um dos agrupamentos")
    privacidade = projeto.get("privacidade") if isinstance(projeto.get("privacidade"), dict) else {}
    _typos(problemas, f"{base}.privacidade", privacidade, "privacidade")
    todas_cols = set().union(*cols.values()) if cols else set()
    mascarar = privacidade.get("mascarar") if isinstance(privacidade.get("mascarar"), list) else []
    for coluna in mascarar:
        if coluna not in todas_cols:
            problemas.append(f"{base}.privacidade.mascarar: '{coluna}' não é coluna de nenhuma "
                             "tabela — o mascaramento NÃO protegeria nada")
    if len(mascarar) != len(set(map(str, mascarar))):
        problemas.append(f"{base}.privacidade.mascarar: coluna repetida {mascarar!r}")
    nao_mascarar = privacidade.get("nao_mascarar") \
        if isinstance(privacidade.get("nao_mascarar"), list) else []
    for coluna in nao_mascarar:
        if coluna not in todas_cols:
            problemas.append(f"{base}.privacidade.nao_mascarar: '{coluna}' não é "
                             "coluna de nenhuma tabela — a declaração não "
                             "protegeria nem liberaria nada")
    if set(map(str, mascarar)) & set(map(str, nao_mascarar)):
        problemas.append(f"{base}.privacidade: coluna em mascarar E nao_mascarar "
                         "ao mesmo tempo — declare uma coisa só")
    eventos = projeto.get("eventos")
    _lista_eventos = eventos if isinstance(eventos, list) else \
        (eventos.get("eventos") if isinstance(eventos, dict) else None)
    if isinstance(_lista_eventos, list) and _lista_eventos:
        from transformacao.eventos import verificar as _verificar_inline
        problemas += [f"{base}.eventos: {p}"
                      for p in _verificar_inline(_lista_eventos)]
    if isinstance(eventos, dict):
        _typos(problemas, f"{base}.eventos", eventos, "eventos")
        if eventos.get("herdar") is not None and not isinstance(eventos["herdar"], str):
            problemas.append(f"{base}.eventos.herdar: precisa ser o caminho do arquivo (texto)")
        if "feriados_br" in eventos and not isinstance(eventos["feriados_br"], bool):
            problemas.append(f"{base}.eventos.feriados_br: precisa ser true ou false")
        if eventos.get("feriados_pais") and \
                str(eventos["feriados_pais"]).upper() not in ("BR", "US", "ES"):
            problemas.append(f"{base}.eventos.feriados_pais: calendário nacional "
                             "disponível para BR, US e ES (outro país: declare os "
                             "feriados como eventos do projeto)")
        if isinstance(eventos.get("remover"), list) and \
                any(not isinstance(r, str) for r in eventos["remover"]):
            problemas.append(f"{base}.eventos.remover: lista de nomes de eventos (texto)")
        # feriados regionais/municipais declarados: antes,
        # eventos.regionais era ignorado em silêncio e o dia útil
        # local era o nacional (cidade parada contava como útil)
        regionais = eventos.get("regionais")
        if regionais is not None:
            crg = f"{base}.eventos.regionais"
            if not isinstance(regionais, dict) or not regionais:
                problemas.append(f"{crg}: declare pelo menos uma "
                                 "região {slug: {nome, feriados: "
                                 "[...]}}")
                regionais = {}
            from transformacao.eventos import verificar as _verificar_ev
            for slug, cfg_regiao in regionais.items():
                cr = f"{crg}.{slug}"
                if not re.fullmatch(r"[a-z][a-z0-9_]*", str(slug)):
                    problemas.append(
                        f"{cr}: slug da região em minúsculas com "
                        "letras/números/underscore (ele vira coluna "
                        f"dia_util_{slug} no calendário)")
                if not isinstance(cfg_regiao, dict):
                    problemas.append(f"{cr}: precisa ser um mapa "
                                     "(nome, feriados, remover)")
                    continue
                for chave in cfg_regiao:
                    if chave not in ("nome", "feriados", "remover",
                                     "semana_trabalho"):
                        problemas.append(f"{cr}.{chave}: campo "
                                         "desconhecido (use nome, "
                                         "feriados, remover, "
                                         "semana_trabalho)")
                if cfg_regiao.get("semana_trabalho") is not None:
                    _problemas_dias_semana(
                        problemas, f"{cr}.semana_trabalho",
                        cfg_regiao.get("semana_trabalho"),
                        _dias_semana_global(projeto),
                        f"da região '{slug}'")
                if cfg_regiao.get("nome") is not None and not \
                        isinstance(cfg_regiao["nome"], str):
                    problemas.append(f"{cr}.nome: nome legível da "
                                     "região em texto")
                feriados_locais = cfg_regiao.get("feriados")
                if not isinstance(feriados_locais, list) \
                        or not feriados_locais:
                    problemas.append(
                        f"{cr}.feriados: lista não vazia de feriados "
                        "locais (região sem feriado próprio é só o "
                        "calendário nacional com outro nome)")
                    feriados_locais = []
                normalizados = []
                for i, feriado in enumerate(feriados_locais):
                    if not isinstance(feriado, dict):
                        problemas.append(f"{cr}.feriados[{i}]: "
                                         "precisa ser um mapa "
                                         "{evento, regra}")
                        continue
                    if feriado.get("tipo") not in (None, "feriado"):
                        problemas.append(
                            f"{cr}.feriados[{i}].tipo: feriado local "
                            "é tipo feriado (evento local de outro "
                            "tipo vai em eventos.eventos, não no "
                            "calendário regional)")
                    normalizados.append({"tipo": "feriado",
                                         "prioridade": 5, **feriado})
                for problema in _verificar_ev(normalizados):
                    problemas.append(f"{cr}.feriados: {problema}")
                if isinstance(cfg_regiao.get("remover"), list) and \
                        any(not isinstance(r, str)
                            for r in cfg_regiao["remover"]):
                    problemas.append(f"{cr}.remover: lista de nomes "
                                     "de feriados da base (texto)")
    analise = projeto.get("analise") if isinstance(projeto.get("analise"), dict) else {}
    _typos(problemas, f"{base}.analise", analise, "analise")
    # ano fiscal inválido era ignorado em silêncio no dicionário DAX (a
    # pessoa achava que tinha configurado e as medidas saíam sem fiscal)
    for origem_fiscal, bloco in (("analise", analise),
                                 ("modelo", projeto.get("modelo")
                                  if isinstance(projeto.get("modelo"), dict) else {})):
        fiscal = bloco.get("ano_fiscal_fim")
        if fiscal is None:
            continue
        texto = str(fiscal).strip()
        valido = bool(re.fullmatch(r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", texto))
        if valido:
            mes, dia = int(texto[:2]), int(texto[3:])
            valido = dia <= (28 if mes == 2 else 30 if mes in (4, 6, 9, 11) else 31)
        if not valido:
            problemas.append(f"{base}.{origem_fiscal}.ano_fiscal_fim: use MM-DD "
                             f"existente todo ano (ex.: 06-30), veio {fiscal!r}")
    # calendário fiscal 4-4-5 declarado: antes era ignorado em
    # silêncio e o comparativo saía por mês civil, régua diferente
    calendario_fiscal = analise.get("calendario_fiscal")
    if calendario_fiscal is not None:
        cfi = f"{base}.analise.calendario_fiscal"
        if not isinstance(calendario_fiscal, dict) or not calendario_fiscal:
            problemas.append(f"{cfi}: declare {{tipo: 4-4-5, inicio: "
                             "AAAA-MM-DD} (primeiro dia do ano fiscal)")
        else:
            for chave in calendario_fiscal:
                if chave not in ("tipo", "inicio"):
                    problemas.append(f"{cfi}.{chave}: campo desconhecido "
                                     "(use tipo, inicio)")
            if calendario_fiscal.get("tipo", "4-4-5") not in (
                    "4-4-5", "4-5-4", "5-4-4"):
                problemas.append(
                    f"{cfi}.tipo: use 4-4-5, 4-5-4 ou 5-4-4 (semanas "
                    f"por período, 13 por trimestre); veio "
                    f"{calendario_fiscal.get('tipo')!r}")
            inicio_fiscal = str(calendario_fiscal.get("inicio") or "")
            valido_inicio = bool(re.fullmatch(
                r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])",
                inicio_fiscal))
            if valido_inicio:
                from datetime import date as _date
                try:
                    _date.fromisoformat(inicio_fiscal)
                    valido_inicio = not inicio_fiscal.endswith("-02-29")
                except ValueError:
                    valido_inicio = False
            if not valido_inicio:
                problemas.append(
                    f"{cfi}.inicio: declare o primeiro dia do ano "
                    f"fiscal em AAAA-MM-DD existente todo ano (29/02 "
                    f"não vale); veio "
                    f"{calendario_fiscal.get('inicio')!r}")
            if analise.get("ano_fiscal_fim") or \
                    (projeto.get("modelo") or {}).get("ano_fiscal_fim") \
                    if isinstance(projeto.get("modelo"), dict) else \
                    analise.get("ano_fiscal_fim"):
                problemas.append(
                    f"{cfi}: calendário 4-4-5 e ano_fiscal_fim (ano "
                    "fiscal de mês civil) são réguas diferentes "
                    "declaradas juntas — escolha uma, senão o "
                    "comparativo mistura as duas")
    # ano letivo/safra/calendário operacional declarado: antes era
    # ignorado em silêncio e o comparativo saía por mês civil,
    # misturando fases diferentes do ciclo
    calendario_operacional = analise.get("calendario_operacional")
    if calendario_operacional is not None:
        cop = f"{base}.analise.calendario_operacional"
        if not isinstance(calendario_operacional, dict) \
                or not calendario_operacional:
            problemas.append(
                f"{cop}: declare {{tipo: ano_letivo|safra|"
                "operacional, inicio: MM-DD, periodos: [{nome, "
                "inicio}]}}")
        else:
            problemas += problemas_segredos(calendario_operacional,
                                            cop)
            for chave in calendario_operacional:
                if chave not in ("tipo", "nome", "inicio", "periodos"):
                    problemas.append(
                        f"{cop}.{chave}: campo desconhecido (use "
                        "tipo, nome, inicio, periodos)")
            from motor_lake.calendario_operacional import TIPOS as _TIPOS_OP
            if calendario_operacional.get("tipo") not in _TIPOS_OP:
                problemas.append(
                    f"{cop}.tipo: use ano_letivo, safra ou "
                    f"operacional (veio "
                    f"{calendario_operacional.get('tipo')!r})")
            nome_op = calendario_operacional.get("nome")
            if nome_op is not None and (
                    not isinstance(nome_op, str)
                    or not nome_op.strip() or len(nome_op) > 60):
                problemas.append(
                    f"{cop}.nome: nome do ciclo em texto de até 60 "
                    f"caracteres (veio {nome_op!r})")

            def _mes_dia_valido(valor):
                texto = str(valor or "").strip()
                if not re.fullmatch(
                        r"(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])",
                        texto):
                    return None
                mes, dia = int(texto[:2]), int(texto[3:])
                limite = 28 if mes == 2 else \
                    30 if mes in (4, 6, 9, 11) else 31
                return (mes, dia) if dia <= limite else None

            inicio_op = _mes_dia_valido(
                calendario_operacional.get("inicio"))
            if inicio_op is None:
                problemas.append(
                    f"{cop}.inicio: primeiro dia do ciclo em MM-DD "
                    "existente todo ano (29/02 não vale); veio "
                    f"{calendario_operacional.get('inicio')!r}")
            periodos_op = calendario_operacional.get("periodos")
            if not isinstance(periodos_op, list) \
                    or not 2 <= len(periodos_op) <= 24:
                problemas.append(
                    f"{cop}.periodos: lista de 2 a 24 períodos "
                    "[{nome, inicio: MM-DD}] na ordem do ciclo")
                periodos_op = periodos_op if isinstance(
                    periodos_op, list) else []
            nomes_op = {}
            deslocamentos_op = []
            for i, periodo_op in enumerate(periodos_op):
                cp_op = f"{cop}.periodos[{i}]"
                if not isinstance(periodo_op, dict):
                    problemas.append(
                        f"{cp_op}: precisa ser {{nome, inicio}}")
                    continue
                for chave in periodo_op:
                    if chave not in ("nome", "inicio"):
                        problemas.append(
                            f"{cp_op}.{chave}: campo desconhecido "
                            "(use nome, inicio)")
                nome_periodo = periodo_op.get("nome")
                if not isinstance(nome_periodo, str) \
                        or not nome_periodo.strip() \
                        or len(nome_periodo) > 60:
                    problemas.append(
                        f"{cp_op}.nome: nome do período em texto "
                        f"de até 60 caracteres (veio "
                        f"{nome_periodo!r})")
                elif nome_periodo.casefold() in nomes_op:
                    problemas.append(
                        f"{cp_op}.nome: '{nome_periodo}' repetido "
                        "no ciclo — período com mesmo nome mistura "
                        "fases diferentes no comparativo")
                else:
                    nomes_op[nome_periodo.casefold()] = nome_periodo
                inicio_periodo = _mes_dia_valido(
                    periodo_op.get("inicio"))
                if inicio_periodo is None:
                    problemas.append(
                        f"{cp_op}.inicio: MM-DD existente todo ano "
                        f"(29/02 não vale); veio "
                        f"{periodo_op.get('inicio')!r}")
                elif inicio_op is not None:
                    # deslocamento dentro do ciclo: período fora de
                    # ordem ou com mesmo início que outro reprova
                    from datetime import date as _date_op
                    base_op = _date_op(2025, *inicio_op)
                    data_periodo = _date_op(
                        2025 if inicio_periodo >= inicio_op else 2026,
                        *inicio_periodo)
                    deslocamentos_op.append(
                        (data_periodo - base_op).days)
            if deslocamentos_op:
                if deslocamentos_op[0] != 0:
                    problemas.append(
                        f"{cop}.periodos: o primeiro período "
                        "precisa começar no inicio do ciclo "
                        f"({calendario_operacional.get('inicio')!r}) "
                        "— senão o começo do ciclo fica sem período")
                if any(b <= a for a, b in zip(
                        deslocamentos_op, deslocamentos_op[1:])):
                    problemas.append(
                        f"{cop}.periodos: períodos fora da ordem "
                        "do ciclo ou com o mesmo inicio — declare "
                        "na ordem em que acontecem, do inicio do "
                        "ciclo em diante")
    # semana de trabalho customizada declarada: antes era ignorada e
    # dia útil era sempre segunda a sexta, mesmo em operação de
    # 4 dias ou varejo de sábado
    semana_trabalho = analise.get("semana_trabalho")
    if semana_trabalho is not None:
        cst = f"{base}.analise.semana_trabalho"
        if not isinstance(semana_trabalho, dict) \
                or not semana_trabalho:
            problemas.append(
                f"{cst}: declare {{dias_uteis: [seg, ter, qua, "
                "qui]}} (dias de trabalho da operação; sem "
                "declaração vale segunda a sexta)")
        else:
            problemas += problemas_segredos(semana_trabalho, cst)
            for chave in semana_trabalho:
                if chave not in ("dias_uteis", "equipes",
                                 "compostas"):
                    problemas.append(
                        f"{cst}.{chave}: campo desconhecido (use "
                        "dias_uteis, equipes, compostas; feriado "
                        "continua em eventos)")
            equipes_st = semana_trabalho.get("equipes")
            if equipes_st is not None:
                if not isinstance(equipes_st, dict) or not equipes_st \
                        or len(equipes_st) > 10:
                    problemas.append(
                        f"{cst}.equipes: mapa de 1 a 10 equipes "
                        "{slug: {dias_uteis: [...]}} (varejo × "
                        "escritório no mesmo projeto)")
                    equipes_st = {}
                for slug_eq, cfg_eq in equipes_st.items():
                    ceq = f"{cst}.equipes.{slug_eq}"
                    if not re.fullmatch(r"[a-z][a-z0-9_]*",
                                        str(slug_eq)):
                        problemas.append(
                            f"{ceq}: slug da equipe em minúsculas "
                            "com letras/números/underscore (ele vira "
                            f"coluna dia_util_equipe_{slug_eq} no "
                            "calendário)")
                    _problemas_dias_semana(
                        problemas, ceq, cfg_eq,
                        _dias_semana_global(projeto),
                        f"da equipe '{slug_eq}'")
            compostas_st = semana_trabalho.get("compostas")
            if compostas_st is not None:
                # régua composta região+equipe+escala: referência
                # quebrada viraria coluna que nunca é dia útil
                eventos_st = projeto.get("eventos")
                regionais_st = eventos_st.get("regionais") \
                    if isinstance(eventos_st, dict) else None
                turnos_st = analise.get("turnos")
                escala_st = turnos_st.get("escala") \
                    if isinstance(turnos_st, dict) else None
                equipes_escala_st = escala_st.get("equipes") \
                    if isinstance(escala_st, dict) else None
                if not isinstance(compostas_st, dict) \
                        or not compostas_st \
                        or len(compostas_st) > 10:
                    problemas.append(
                        f"{cst}.compostas: mapa de 1 a 10 réguas "
                        "{slug: {regiao, equipe, escala}} "
                        "combinando pelo menos duas réguas "
                        "declaradas")
                    compostas_st = {}
                combinacoes_vistas = {}
                for slug_cp, cfg_cp in compostas_st.items():
                    ccp = f"{cst}.compostas.{slug_cp}"
                    if not re.fullmatch(r"[a-z][a-z0-9_]*",
                                        str(slug_cp)):
                        problemas.append(
                            f"{ccp}: slug da régua composta em "
                            "minúsculas com letras/números/"
                            "underscore (ele vira coluna "
                            f"dia_util_composto_{slug_cp})")
                    if not isinstance(cfg_cp, dict) or not cfg_cp:
                        problemas.append(
                            f"{ccp}: declare {{regiao: sp, "
                            "equipe: varejo, escala: equipe_a}} "
                            "com pelo menos dois componentes")
                        continue
                    problemas += problemas_segredos(cfg_cp, ccp)
                    for chave in cfg_cp:
                        if chave not in ("regiao", "equipe",
                                         "escala"):
                            problemas.append(
                                f"{ccp}.{chave}: campo "
                                "desconhecido (use regiao, "
                                "equipe, escala)")
                    componentes = {campo: cfg_cp.get(campo)
                                   for campo in ("regiao", "equipe",
                                                 "escala")
                                   if cfg_cp.get(campo)}
                    if len(componentes) < 2:
                        problemas.append(
                            f"{ccp}: régua composta combina pelo "
                            "menos duas de regiao/equipe/escala — "
                            "uma só já tem coluna própria "
                            "(dia_util_<regiao>, "
                            "dia_util_equipe_<equipe> ou "
                            "escala_<equipe>)")
                    if componentes.get("regiao") and not (
                            isinstance(regionais_st, dict)
                            and componentes["regiao"]
                            in regionais_st):
                        problemas.append(
                            f"{ccp}.regiao: "
                            f"'{componentes['regiao']}' não está "
                            "em eventos.regionais — feriado local "
                            "de região não declarada não existe")
                    if componentes.get("equipe") and not (
                            isinstance(equipes_st, dict)
                            and componentes["equipe"]
                            in equipes_st):
                        problemas.append(
                            f"{ccp}.equipe: "
                            f"'{componentes['equipe']}' não está "
                            "em semana_trabalho.equipes — declare "
                            "a semana da equipe antes de compor")
                    if componentes.get("escala") and not (
                            isinstance(equipes_escala_st, dict)
                            and componentes["escala"]
                            in equipes_escala_st):
                        problemas.append(
                            f"{ccp}.escala: "
                            f"'{componentes['escala']}' não está "
                            "em analise.turnos.escala.equipes — "
                            "declare a escala de turno antes de "
                            "compor")
                    combinacao = tuple(sorted(
                        componentes.items()))
                    if combinacao in combinacoes_vistas:
                        problemas.append(
                            f"{ccp}: mesma combinação de "
                            f"'{combinacoes_vistas[combinacao]}' "
                            "— duas colunas idênticas com nomes "
                            "diferentes escondem qual régua vale")
                    combinacoes_vistas[combinacao] = slug_cp
            dias_st = semana_trabalho.get("dias_uteis")
            so_equipes = dias_st is None and bool(equipes_st or compostas_st)
            if so_equipes:
                dias_st = []  # só equipes: global segue seg-sex
            if not so_equipes and (not isinstance(dias_st, list)
                                   or not dias_st):
                problemas.append(
                    f"{cst}.dias_uteis: lista com pelo menos um "
                    "dia de trabalho ([seg, ter, qua, qui] ou "
                    "[1, 2, 3, 4]; 1=segunda, 7=domingo)")
            else:
                from motor_lake.semana_trabalho import numero_do_dia
                numeros_st = [numero_do_dia(d) for d in dias_st]
                invalidos_st = [d for d, n in zip(dias_st,
                                                  numeros_st)
                                if n is None]
                if invalidos_st:
                    problemas.append(
                        f"{cst}.dias_uteis: dia desconhecido "
                        f"{invalidos_st!r} (use seg/ter/qua/qui/sex/"
                        "sab/dom, o nome do dia ou 1 a 7, "
                        "1=segunda)")
                elif len(set(numeros_st)) != len(numeros_st):
                    problemas.append(
                        f"{cst}.dias_uteis: dia repetido "
                        f"{dias_st!r} — cada dia de trabalho entra "
                        "uma vez")
                elif sorted(numeros_st) == [1, 2, 3, 4, 5]:
                    problemas.append(
                        f"{cst}.dias_uteis: segunda a sexta já é o "
                        "padrão sem declaração — tire "
                        "semana_trabalho ou declare os dias reais "
                        "da operação")
    destaques = analise.get("destaques")
    if destaques is not None:
        if not isinstance(destaques, list):
            problemas.append(f"{base}.analise.destaques: precisa ser uma lista de colunas")
        else:
            conhecidas = todas_cols | set().union(*dim_cols.values()) if dim_cols else todas_cols
            for destaque in destaques:
                if destaque not in conhecidas:
                    problemas.append(f"{base}.analise.destaques: '{destaque}' não é coluna/atributo "
                                     "deste projeto")
    qualidade = analise.get("qualidade") if isinstance(analise.get("qualidade"), dict) else {}
    verde, ambar = qualidade.get("limiar_verde"), qualidade.get("limiar_ambar")
    for campo, valor in (("limiar_verde", verde), ("limiar_ambar", ambar)):
        if valor is not None and (not _eh_numero(valor) or not 0 <= valor <= 100):
            problemas.append(f"{base}.analise.qualidade.{campo}: número entre 0 e 100 (veio {valor!r})")
    if _eh_numero(verde) and _eh_numero(ambar) and ambar >= verde:
        problemas.append(f"{base}.analise.qualidade: limiar_ambar ({ambar}) precisa ser menor "
                         f"que limiar_verde ({verde}), senão o semáforo nunca fica âmbar")
    fluxo = analise.get("fluxo") if isinstance(analise.get("fluxo"), dict) else {}
    if fluxo:
        if fluxo.get("tabela") not in cols:
            problemas.append(f"{base}.analise.fluxo.tabela: '{fluxo.get('tabela')}' não é tabela declarada")
        else:
            for campo in ("entrada", "saida"):
                if fluxo.get(campo) and fluxo[campo] not in cols[fluxo["tabela"]]:
                    problemas.append(f"{base}.analise.fluxo.{campo}: '{fluxo[campo]}' não é coluna "
                                     f"de '{fluxo['tabela']}'")
            for recorte in _lista(fluxo.get("recortes")):
                if recorte not in cols[fluxo["tabela"]]:
                    problemas.append(f"{base}.analise.fluxo.recortes: '{recorte}' não é coluna "
                                     f"de '{fluxo['tabela']}'")
    # filtro bidirecional e TREATAS declarados: só viram medida oficial se
    # dimensão/fato/colunas existirem neste projeto (anti-adivinhação)
    for i, bi in enumerate(analise.get("bidirecionais") or []
                           if isinstance(analise.get("bidirecionais"), list) else []):
        cb = f"{base}.analise.bidirecionais[{i}]"
        if not isinstance(bi, dict):
            problemas.append(f"{cb}: precisa ser {{dimensao: ..., fato: ...}}")
            continue
        if bi.get("dimensao") not in dimensoes:
            problemas.append(f"{cb}.dimensao: '{bi.get('dimensao')}' não é dimensão declarada")
        if bi.get("fato") not in fatos:
            problemas.append(f"{cb}.fato: '{bi.get('fato')}' não é fato declarado")
        elif bi.get("dimensao") in dimensoes and \
                bi["dimensao"] not in _lista((fatos[bi["fato"]] or {}).get("dimensoes")):
            problemas.append(f"{cb}: '{bi['dimensao']}' não está ligada a "
                             f"'{bi['fato']}' (declare em modelo.fatos.{bi['fato']}.dimensoes)")
    if analise.get("bidirecionais") is not None and \
            not isinstance(analise.get("bidirecionais"), list):
        problemas.append(f"{base}.analise.bidirecionais: precisa ser uma lista")
    for i, tr in enumerate(analise.get("treatas") or []
                           if isinstance(analise.get("treatas"), list) else []):
        ct = f"{base}.analise.treatas[{i}]"
        if not isinstance(tr, dict):
            problemas.append(f"{ct}: precisa ser {{fato, coluna_fato, dimensao, coluna_dimensao}}")
            continue
        if tr.get("fato") not in fatos:
            problemas.append(f"{ct}.fato: '{tr.get('fato')}' não é fato declarado")
        elif tr.get("coluna_fato") not in fato_cols.get(tr["fato"], set()):
            problemas.append(f"{ct}.coluna_fato: '{tr.get('coluna_fato')}' não está no "
                             f"fato publicado '{tr['fato']}' (declare como degenerada/grão)")
        if tr.get("dimensao") not in dimensoes:
            problemas.append(f"{ct}.dimensao: '{tr.get('dimensao')}' não é dimensão declarada")
        elif tr.get("coluna_dimensao") not in dim_cols.get(tr["dimensao"], set()):
            problemas.append(f"{ct}.coluna_dimensao: '{tr.get('coluna_dimensao')}' não é "
                             f"atributo de '{tr['dimensao']}'")
    if analise.get("treatas") is not None and not isinstance(analise.get("treatas"), list):
        problemas.append(f"{base}.analise.treatas: precisa ser uma lista")
    # turnos/escala declarados: antes, analise.turnos era ignorado em
    # silêncio — madrugada caía no dia civil seguinte, partindo o
    # turno da noite em dois dias, e a escala 12x36 não existia
    turnos_cfg = analise.get("turnos")
    if turnos_cfg is not None:
        ctn = f"{base}.analise.turnos"
        if not isinstance(turnos_cfg, dict) or not turnos_cfg:
            problemas.append(f"{ctn}: declare {{coluna_hora, turnos: "
                             "{nome: {inicio, fim}}, escala: {tipo, "
                             "ancora, equipes}}}")
            turnos_cfg = {}
        problemas += problemas_segredos(turnos_cfg, ctn)
        for chave in turnos_cfg:
            if chave not in ("coluna_hora", "turnos", "escala"):
                problemas.append(f"{ctn}.{chave}: campo desconhecido "
                                 "(use coluna_hora, turnos, escala)")
        coluna_hora = turnos_cfg.get("coluna_hora")
        todas_cols_tn = set().union(*cols.values()) if cols else set()
        if coluna_hora is not None and coluna_hora not in todas_cols_tn:
            problemas.append(f"{ctn}.coluna_hora: '{coluna_hora}' não "
                             "é coluna de nenhuma tabela — o turno "
                             "não teria de onde sair")
        if coluna_hora in mascarar:
            problemas.append(f"{ctn}.coluna_hora: coluna mascarada "
                             "não classifica turno")
        turnos_decl = turnos_cfg.get("turnos")
        if turnos_decl is not None:
            if not isinstance(turnos_decl, dict) or not turnos_decl:
                problemas.append(f"{ctn}.turnos: mapa não vazio "
                                 "{nome: {inicio: HH:MM, fim: HH:MM}}")
                turnos_decl = {}
            ocupados = {}
            for nome_turno, turno in turnos_decl.items():
                ct_tn = f"{ctn}.turnos.{nome_turno}"
                if not re.fullmatch(r"[a-z][a-z0-9_]*",
                                    str(nome_turno)):
                    problemas.append(f"{ct_tn}: nome do turno em "
                                     "minúsculas com letras/números/"
                                     "underscore (ele vira valor da "
                                     "coluna turno e medida DAX)")
                if not isinstance(turno, dict):
                    problemas.append(f"{ct_tn}: precisa ser um mapa "
                                     "(inicio, fim)")
                    continue
                for chave in turno:
                    if chave not in ("inicio", "fim"):
                        problemas.append(f"{ct_tn}.{chave}: campo "
                                         "desconhecido (use inicio, "
                                         "fim)")
                from motor_lake.turnos import _minutos
                inicio_tn = _minutos(turno.get("inicio"))
                fim_tn = _minutos(turno.get("fim"))
                if inicio_tn is None or fim_tn is None:
                    problemas.append(f"{ct_tn}: inicio/fim em HH:MM "
                                     f"(veio {turno.get('inicio')!r} "
                                     f"a {turno.get('fim')!r})")
                    continue
                if inicio_tn == fim_tn:
                    problemas.append(f"{ct_tn}: inicio igual ao fim "
                                     "não é turno (24h ou nada?); "
                                     "declare o intervalo real")
                    continue
                minutos_tn = range(inicio_tn, fim_tn) \
                    if fim_tn > inicio_tn else \
                    list(range(inicio_tn, 1440)) + list(range(fim_tn))
                for minuto in minutos_tn:
                    if minuto in ocupados:
                        problemas.append(
                            f"{ct_tn}: sobrepõe o turno "
                            f"'{ocupados[minuto]}' às "
                            f"{minuto // 60:02d}:{minuto % 60:02d} — "
                            "registro nesse horário teria dois "
                            "turnos; ajuste os intervalos")
                        break
                    ocupados[minuto] = nome_turno
        escala_cfg = turnos_cfg.get("escala")
        if escala_cfg is not None:
            ces = f"{ctn}.escala"
            if not isinstance(escala_cfg, dict) or not escala_cfg:
                problemas.append(f"{ces}: declare {{tipo: 12x36|6x1|"
                                 "5x2, ancora: AAAA-MM-DD, equipes: "
                                 "{nome: {deslocamento_dias}}}}")
            else:
                for chave in escala_cfg:
                    if chave not in ("tipo", "ancora", "equipes"):
                        problemas.append(f"{ces}.{chave}: campo "
                                         "desconhecido (use tipo, "
                                         "ancora, equipes)")
                from motor_lake.turnos import ESCALAS
                tipo_escala = str(escala_cfg.get("tipo") or "")
                if tipo_escala not in ESCALAS:
                    problemas.append(f"{ces}.tipo: use 12x36, 6x1 "
                                     f"ou 5x2 (veio "
                                     f"{escala_cfg.get('tipo')!r})")
                from datetime import date as _date_escala
                try:
                    _date_escala.fromisoformat(
                        str(escala_cfg.get("ancora")))
                except ValueError:
                    problemas.append(f"{ces}.ancora: data do "
                                     "primeiro dia de trabalho em "
                                     "AAAA-MM-DD (veio "
                                     f"{escala_cfg.get('ancora')!r})")
                equipes = escala_cfg.get("equipes")
                if not isinstance(equipes, dict) or not equipes:
                    problemas.append(f"{ces}.equipes: mapa não "
                                     "vazio {equipe: "
                                     "{deslocamento_dias}}")
                else:
                    ciclo = ESCALAS.get(tipo_escala, 7)
                    for equipe, cfg_equipe in equipes.items():
                        ce = f"{ces}.equipes.{equipe}"
                        if not re.fullmatch(r"[a-z][a-z0-9_]*",
                                            str(equipe)):
                            problemas.append(
                                f"{ce}: nome da equipe em "
                                "minúsculas com letras/números/"
                                "underscore (ele vira coluna "
                                f"escala_{equipe})")
                        deslocamento = (cfg_equipe or {}).get(
                            "deslocamento_dias", 0) \
                            if isinstance(cfg_equipe, dict) else None
                        if not isinstance(deslocamento, int) \
                                or isinstance(deslocamento, bool) \
                                or not 0 <= deslocamento < ciclo:
                            problemas.append(
                                f"{ce}.deslocamento_dias: inteiro "
                                f"de 0 a {ciclo - 1} no ciclo "
                                f"{tipo_escala} (veio "
                                f"{deslocamento!r})")
    # modelo composto/DirectQuery declarado: antes, modelo.remotas era
    # ignorado em silêncio — nem referência quebrada reprovava e a pessoa
    # achava que a tabela remota estava conferida (ou dentro do Parquet)
    remotas = modelo.get("remotas")
    if remotas is not None:
        crm = f"{base}.modelo.remotas"
        if not isinstance(remotas, dict) or not remotas:
            problemas.append(f"{crm}: declare pelo menos uma tabela remota "
                             "{nome: {modo, origem, tabela, colunas, "
                             "relacionamentos}}")
            remotas = {}
        problemas += problemas_segredos(remotas, crm)
        publicadas_rm = {**dim_cols, **fato_cols,
                         "dim_calendario": set(_CAMPOS_CALENDARIO)
                         | _colunas_regionais(projeto) | _colunas_equipes(projeto) | _colunas_compostas(projeto)
                         | _colunas_escala(projeto)}
        nomes_locais = {str(n).casefold(): n for n in
                        list(dimensoes) + list(fatos) + ["dim_calendario"]}
        vistos_remota = {}
        for nome_remota, remota in remotas.items():
            cr = f"{crm}.{nome_remota}"
            caixa = str(nome_remota).casefold()
            if not str(nome_remota).strip() or len(str(nome_remota)) > 100 \
                    or any(c in str(nome_remota) for c in "/\\[]"):
                problemas.append(f"{cr}: nome de tabela remota vazio, longo "
                                 "demais ou com caractere que o Power BI "
                                 "recusa (/ \\ [ ])")
            if caixa in nomes_locais:
                problemas.append(f"{cr}: '{nome_remota}' colide com a tabela "
                                 f"local '{nomes_locais[caixa]}' — no Power "
                                 "BI seriam a mesma tabela")
            if caixa in vistos_remota:
                problemas.append(f"{cr}: '{vistos_remota[caixa]}' só difere "
                                 "na caixa — o Power BI trataria como a "
                                 "mesma tabela")
            vistos_remota[caixa] = nome_remota
            if not isinstance(remota, dict):
                problemas.append(f"{cr}: precisa ser um mapa (modo, origem, "
                                 "tabela, colunas, relacionamentos)")
                continue
            _typos(problemas, cr, remota, "remota")
            for chave in remota:
                if chave not in _CAMPOS["remota"]:
                    problemas.append(f"{cr}.{chave}: campo desconhecido "
                                     "(use modo, origem, tabela, colunas, "
                                     "relacionamentos)")
            if remota.get("modo", "directquery") not in ("directquery", "dual"):
                problemas.append(f"{cr}.modo: use 'directquery' (consulta a "
                                 "origem a cada clique) ou 'dual' (cache + "
                                 f"origem); veio {remota.get('modo')!r}")
            for campo in ("origem", "tabela"):
                if not isinstance(remota.get(campo), str) \
                        or not remota[campo].strip():
                    problemas.append(f"{cr}.{campo}: declare em texto "
                                     + ("de onde a tabela vem (descrição, "
                                        "nunca credencial)"
                                        if campo == "origem" else
                                        "o nome da tabela na origem"))
            colunas_rm = remota.get("colunas")
            if not isinstance(colunas_rm, list) or not colunas_rm \
                    or any(not isinstance(c, str) or not c.strip()
                           for c in colunas_rm):
                problemas.append(f"{cr}.colunas: lista não vazia com as "
                                 "colunas que a remota expõe")
                colunas_rm = []
            if len(colunas_rm) != len(set(colunas_rm)):
                problemas.append(f"{cr}.colunas: coluna repetida "
                                 f"{colunas_rm!r}")
            rels = remota.get("relacionamentos")
            if rels is not None and not isinstance(rels, list):
                problemas.append(f"{cr}.relacionamentos: precisa ser uma "
                                 "lista de {tabela_local, coluna_local, "
                                 "coluna_remota}")
                rels = []
            for i, rel in enumerate(rels or []):
                cl = f"{cr}.relacionamentos[{i}]"
                if not isinstance(rel, dict):
                    problemas.append(f"{cl}: precisa ser {{tabela_local, "
                                     "coluna_local, coluna_remota}}")
                    continue
                for chave in rel:
                    if chave not in ("tabela_local", "coluna_local",
                                     "coluna_remota"):
                        problemas.append(f"{cl}.{chave}: campo desconhecido "
                                         "(use tabela_local, coluna_local, "
                                         "coluna_remota)")
                if rel.get("tabela_local") not in publicadas_rm:
                    problemas.append(f"{cl}.tabela_local: "
                                     f"'{rel.get('tabela_local')}' não é "
                                     "dimensão/fato publicado (a remota "
                                     "liga numa tabela local do modelo)")
                elif rel.get("coluna_local") not in \
                        publicadas_rm[rel["tabela_local"]]:
                    problemas.append(f"{cl}.coluna_local: "
                                     f"'{rel.get('coluna_local')}' não está "
                                     f"no '{rel['tabela_local']}' publicado "
                                     "(declare como degenerada/grão/"
                                     "atributo para ela existir)")
                if rel.get("coluna_remota") not in colunas_rm:
                    problemas.append(f"{cl}.coluna_remota: "
                                     f"'{rel.get('coluna_remota')}' não está "
                                     f"em {cr}.colunas {colunas_rm!r}")
    # incremental refresh/hybrid declarado: antes, modelo.incremental era
    # ignorado em silêncio — nem fato inexistente reprovava e a pessoa
    # ligava a política na mão achando que a janela tinha sido conferida
    incremental = modelo.get("incremental")
    if incremental is not None:
        from motor_lake.incremental_refresh import dias_da_janela
        ci = f"{base}.modelo.incremental"
        if not isinstance(incremental, dict) or not incremental:
            problemas.append(f"{ci}: declare pelo menos um fato "
                             "{fato: {arquivar, atualizar}}")
            incremental = {}
        for nome_fato, politica in incremental.items():
            cp = f"{ci}.{nome_fato}"
            if nome_fato not in fatos:
                problemas.append(f"{cp}: '{nome_fato}' não é fato declarado "
                                 "no modelo (a política particiona um fato)")
                continue
            if not isinstance(politica, dict):
                problemas.append(f"{cp}: precisa ser um mapa (coluna_data, "
                                 "arquivar, atualizar, hibrido)")
                continue
            _typos(problemas, cp, politica, "incremental")
            for chave in politica:
                if chave not in _CAMPOS["incremental"]:
                    problemas.append(f"{cp}.{chave}: campo desconhecido "
                                     "(use coluna_data, arquivar, "
                                     "atualizar, hibrido, "
                                     "detectar_mudancas)")
            fato_cfg = fatos[nome_fato] if isinstance(fatos[nome_fato], dict) \
                else {}
            tabela_fato = fato_cfg.get("tabela")
            coluna_data = politica.get("coluna_data") or fato_cfg.get("data")
            if not coluna_data:
                problemas.append(f"{cp}.coluna_data: declare a coluna de "
                                 "data que particiona o fato (o fato não "
                                 "tem data ativa declarada)")
            elif tabela_fato in cols and coluna_data not in cols[tabela_fato]:
                problemas.append(f"{cp}.coluna_data: '{coluna_data}' não é "
                                 f"coluna de '{tabela_fato}'")
            elif tabela_fato in tipos and \
                    tipos[tabela_fato].get(coluna_data, "data") != "data":
                problemas.append(f"{cp}.coluna_data: '{coluna_data}' "
                                 "precisa ser coluna do tipo data (está "
                                 f"{tipos[tabela_fato].get(coluna_data)!r}); "
                                 "partição por texto/número corta errado")
            detectar = politica.get("detectar_mudancas")
            if detectar is not None and nome_fato in fato_cols and \
                    detectar not in fato_cols[nome_fato]:
                problemas.append(f"{cp}.detectar_mudancas: '{detectar}' não "
                                 f"está no fato publicado '{nome_fato}' "
                                 "(declare como degenerada/grão para ela "
                                 "existir no modelo)")
            if politica.get("hibrido") is not None and \
                    not isinstance(politica["hibrido"], bool):
                problemas.append(f"{cp}.hibrido: use true/false (veio "
                                 f"{politica['hibrido']!r})")
            janelas = {}
            for campo in ("arquivar", "atualizar"):
                janela = politica.get(campo)
                cj = f"{cp}.{campo}"
                if not isinstance(janela, dict):
                    problemas.append(f"{cj}: declare {{quantidade, unidade}} "
                                     "(ex.: {quantidade: 5, unidade: anos} "
                                     "para arquivar, {quantidade: 30, "
                                     "unidade: dias} para atualizar)")
                    continue
                for chave in janela:
                    if chave not in ("quantidade", "unidade"):
                        problemas.append(f"{cj}.{chave}: campo desconhecido "
                                         "(use quantidade, unidade)")
                quantidade = janela.get("quantidade")
                if not isinstance(quantidade, int) \
                        or isinstance(quantidade, bool) or quantidade <= 0:
                    problemas.append(f"{cj}.quantidade: inteiro positivo "
                                     f"(veio {quantidade!r})")
                if janela.get("unidade") not in ("anos", "meses", "dias"):
                    problemas.append(f"{cj}.unidade: use anos, meses ou "
                                     f"dias (veio {janela.get('unidade')!r})")
                janelas[campo] = dias_da_janela(janela)
            if janelas.get("arquivar") and janelas.get("atualizar") and \
                    janelas["atualizar"] > janelas["arquivar"]:
                problemas.append(f"{cp}.atualizar: janela de atualização "
                                 "maior que a de arquivo não faz sentido "
                                 "(relê mais do que o modelo guarda); "
                                 "aumente arquivar ou reduza atualizar")
    # aggregation table/dual declarada: antes, modelo.agregacoes era
    # ignorado em silêncio — nem fato inexistente reprovava, nenhum guia
    # saía e média/distinto pré-agregados (número errado) passavam
    agregacoes = modelo.get("agregacoes")
    if agregacoes is not None:
        cag = f"{base}.modelo.agregacoes"
        if not isinstance(agregacoes, dict) or not agregacoes:
            problemas.append(f"{cag}: declare pelo menos uma agregação "
                             "{nome: {fato, modo, granularidade, medidas}}")
            agregacoes = {}
        problemas += problemas_segredos(agregacoes, cag)
        nomes_locais_ag = {str(n).casefold(): n for n in
                           list(dimensoes) + list(fatos)
                           + ["dim_calendario"]
                           + list(modelo.get("remotas") or {}
                                  if isinstance(modelo.get("remotas"), dict)
                                  else {})}
        vistos_agg = {}
        for nome_agg, agg_cfg in agregacoes.items():
            ca = f"{cag}.{nome_agg}"
            caixa = str(nome_agg).casefold()
            if not str(nome_agg).strip() or len(str(nome_agg)) > 100 \
                    or any(c in str(nome_agg) for c in "/\\[]"):
                problemas.append(f"{ca}: nome de agregação vazio, longo "
                                 "demais ou com caractere que o Power BI "
                                 "recusa (/ \\ [ ])")
            if caixa in nomes_locais_ag:
                problemas.append(f"{ca}: '{nome_agg}' colide com a tabela "
                                 f"'{nomes_locais_ag[caixa]}' — no Power "
                                 "BI seriam a mesma tabela")
            if caixa in vistos_agg:
                problemas.append(f"{ca}: '{vistos_agg[caixa]}' só difere "
                                 "na caixa — o Power BI trataria como a "
                                 "mesma tabela")
            vistos_agg[caixa] = nome_agg
            if not isinstance(agg_cfg, dict):
                problemas.append(f"{ca}: precisa ser um mapa (fato, modo, "
                                 "granularidade, medidas)")
                continue
            _typos(problemas, ca, agg_cfg, "agregacao")
            for chave in agg_cfg:
                if chave not in _CAMPOS["agregacao"]:
                    problemas.append(f"{ca}.{chave}: campo desconhecido "
                                     "(use fato, modo, granularidade, "
                                     "medidas)")
            if agg_cfg.get("modo", "dual") not in ("dual", "directquery"):
                problemas.append(f"{ca}.modo: use 'dual' (resumo em cache "
                                 "+ origem) ou 'directquery' (pergunta à "
                                 f"origem a cada clique); veio "
                                 f"{agg_cfg.get('modo')!r}")
            fato_agg = agg_cfg.get("fato")
            if fato_agg not in fatos:
                problemas.append(f"{ca}.fato: '{fato_agg}' não é fato "
                                 "declarado no modelo (a agregação resume "
                                 "um fato)")
                continue
            fato_cfg_agg = fatos[fato_agg] \
                if isinstance(fatos[fato_agg], dict) else {}
            dims_ligadas_agg = set(_lista(fato_cfg_agg.get("dimensoes")))
            granularidade = agg_cfg.get("granularidade")
            if not isinstance(granularidade, list) or not granularidade \
                    or any(not isinstance(g, str) or "." not in g
                           for g in granularidade):
                problemas.append(f"{ca}.granularidade: lista não vazia de "
                                 "'tabela.coluna' (ex.: "
                                 "['dim_regiao.regiao', "
                                 "'dim_calendario.ano_mes'])")
                granularidade = []
            if len(granularidade) != len(set(granularidade)):
                problemas.append(f"{ca}.granularidade: item repetido "
                                 f"{granularidade!r}")
            for item in granularidade:
                tabela_g, _, coluna_g = str(item).partition(".")
                if tabela_g == fato_agg:
                    if coluna_g not in fato_cols.get(fato_agg, set()):
                        problemas.append(
                            f"{ca}.granularidade: '{item}' não está no "
                            f"fato publicado '{fato_agg}' (declare como "
                            "degenerada/grão para ela existir)")
                    elif coluna_g.startswith("sk_"):
                        problemas.append(
                            f"{ca}.granularidade: '{item}' é chave de "
                            "relacionamento; agrupe pelo atributo da "
                            "dimensão (ex.: 'dim_x.nome'), não pelo número "
                            "da chave")
                elif tabela_g == "dim_calendario":
                    if coluna_g not in _CAMPOS_CALENDARIO \
                            and coluna_g not in \
                            _colunas_regionais(projeto) | _colunas_equipes(projeto) | _colunas_compostas(projeto):
                        problemas.append(
                            f"{ca}.granularidade: '{item}' não é coluna "
                            f"do calendário (campos: "
                            f"{sorted(_CAMPOS_CALENDARIO)})")
                    elif not fato_cfg_agg.get("data"):
                        problemas.append(
                            f"{ca}.granularidade: '{item}' pede "
                            "calendário, mas o fato não tem data ativa "
                            "declarada para ligar nele")
                elif tabela_g in dimensoes:
                    if tabela_g not in dims_ligadas_agg:
                        problemas.append(
                            f"{ca}.granularidade: '{tabela_g}' não está "
                            f"ligada a '{fato_agg}' (declare em "
                            f"modelo.fatos.{fato_agg}.dimensoes), então o "
                            "resumo não alcança esse recorte")
                    elif coluna_g not in dim_cols.get(tabela_g, set()):
                        problemas.append(
                            f"{ca}.granularidade: '{item}' não é "
                            f"atributo de '{tabela_g}'")
                    elif coluna_g.startswith("sk_"):
                        problemas.append(
                            f"{ca}.granularidade: '{item}' é chave de "
                            "relacionamento; agrupe pelo atributo da "
                            "dimensão, não pelo número da chave")
                else:
                    problemas.append(
                        f"{ca}.granularidade: '{item}' — '{tabela_g}' não "
                        "é dimensão ligada ao fato, o próprio fato nem "
                        "'dim_calendario'")
                if coluna_g in mascarar:
                    problemas.append(
                        f"{ca}.granularidade: '{item}' é coluna mascarada "
                        "(privacidade.mascarar) — o resumo agruparia pelo "
                        "valor mascarado, não pelo real; tire a coluna da "
                        "granularidade ou do mascaramento")
            medidas_agg = agg_cfg.get("medidas")
            if not isinstance(medidas_agg, dict) or not medidas_agg:
                problemas.append(f"{ca}.medidas: mapa não vazio "
                                 "{coluna_do_fato: soma|contagem|minimo|"
                                 "maximo}")
                medidas_agg = {}
            medidas_fato_agg = fato_cfg_agg.get("medidas")
            nomes_medidas_agg = list(medidas_fato_agg) \
                if isinstance(medidas_fato_agg, dict) \
                else _lista(medidas_fato_agg)
            for coluna_m, agg_m in medidas_agg.items():
                if agg_m not in ("soma", "contagem", "minimo", "maximo"):
                    problemas.append(
                        f"{ca}.medidas.{coluna_m}: '{agg_m}' não se "
                        "recompõe a partir do resumo (média de médias e "
                        "distinto de distintos dão número errado); use "
                        "soma, contagem, minimo ou maximo — média sai de "
                        "soma/contagem na medida oficial")
                elif agg_m == "contagem":
                    if coluna_m not in fato_cols.get(fato_agg, set()):
                        problemas.append(
                            f"{ca}.medidas.{coluna_m}: coluna não está "
                            f"no fato publicado '{fato_agg}' para contar")
                elif coluna_m not in nomes_medidas_agg:
                    problemas.append(
                        f"{ca}.medidas.{coluna_m}: não é medida declarada "
                        f"de '{fato_agg}' (medidas: "
                        f"{nomes_medidas_agg!r}); o resumo só pré-soma "
                        "medida que o fato já declara")
    # calculation groups/field parameters declarados: antes,
    # modelo.grupos_calculo e modelo.parametros_campo eram ignorados em
    # silêncio — nem item sem SELECTEDMEASURE(), precedência repetida
    # (ordem ambígua) ou campo inexistente/mascarado reprovava
    grupos_calculo = modelo.get("grupos_calculo")
    parametros_campo = modelo.get("parametros_campo")
    if grupos_calculo is not None or parametros_campo is not None:
        nomes_modelo_gc = {str(n).casefold(): n for n in
                           list(dimensoes) + list(fatos)
                           + ["dim_calendario"]
                           + list(modelo.get("remotas") or {}
                                  if isinstance(modelo.get("remotas"), dict)
                                  else {})
                           + list(modelo.get("agregacoes") or {}
                                  if isinstance(modelo.get("agregacoes"),
                                                dict) else {})}
        vistos_gc = {}
        precedencias = {}
        if grupos_calculo is not None:
            cgc = f"{base}.modelo.grupos_calculo"
            if not isinstance(grupos_calculo, dict) or not grupos_calculo:
                problemas.append(f"{cgc}: declare pelo menos um grupo "
                                 "{nome: {precedencia, itens}}")
                grupos_calculo = {}
            problemas += problemas_segredos(grupos_calculo, cgc)
            for nome_grupo, grupo_cfg in grupos_calculo.items():
                cg = f"{cgc}.{nome_grupo}"
                caixa = str(nome_grupo).casefold()
                if not str(nome_grupo).strip() \
                        or len(str(nome_grupo)) > 100 \
                        or any(c in str(nome_grupo) for c in "/\\[]"):
                    problemas.append(f"{cg}: nome de grupo vazio, longo "
                                     "demais ou com caractere que o "
                                     "Power BI recusa (/ \\ [ ])")
                if caixa in nomes_modelo_gc:
                    problemas.append(f"{cg}: '{nome_grupo}' colide com a "
                                     f"tabela '{nomes_modelo_gc[caixa]}' "
                                     "— no Power BI seriam a mesma "
                                     "tabela")
                if caixa in vistos_gc:
                    problemas.append(f"{cg}: '{vistos_gc[caixa]}' só "
                                     "difere na caixa — o Power BI "
                                     "trataria como o mesmo grupo")
                vistos_gc[caixa] = nome_grupo
                if not isinstance(grupo_cfg, dict):
                    problemas.append(f"{cg}: precisa ser um mapa "
                                     "(precedencia, itens)")
                    continue
                _typos(problemas, cg, grupo_cfg, "grupo_calculo")
                for chave in grupo_cfg:
                    if chave not in _CAMPOS["grupo_calculo"]:
                        problemas.append(f"{cg}.{chave}: campo "
                                         "desconhecido (use precedencia, "
                                         "itens)")
                precedencia = grupo_cfg.get("precedencia")
                if not isinstance(precedencia, int) \
                        or isinstance(precedencia, bool) \
                        or precedencia < 0:
                    problemas.append(f"{cg}.precedencia: inteiro de 0 "
                                     "para cima, declarado de propósito "
                                     "(a maior é aplicada primeiro; sem "
                                     f"declarar a ordem fica ambígua); "
                                     f"veio {precedencia!r}")
                elif precedencia in precedencias:
                    problemas.append(
                        f"{cg}.precedencia: {precedencia} já é a do "
                        f"grupo '{precedencias[precedencia]}' — dois "
                        "grupos com a mesma precedência têm ordem de "
                        "aplicação ambígua e o número pode mudar sem "
                        "ninguém mexer na medida; declare precedências "
                        "diferentes")
                else:
                    precedencias[precedencia] = nome_grupo
                itens = grupo_cfg.get("itens")
                if not isinstance(itens, dict) or not itens:
                    problemas.append(f"{cg}.itens: mapa não vazio "
                                     "{item: expressão DAX com "
                                     "SELECTEDMEASURE()}")
                    itens = {}
                vistos_item = {}
                for nome_item, valor_item in itens.items():
                    ci_item = f"{cg}.itens.{nome_item}"
                    caixa_item = str(nome_item).casefold()
                    if not str(nome_item).strip() \
                            or any(c in str(nome_item) for c in "/\\[]"):
                        problemas.append(f"{ci_item}: nome de item vazio "
                                         "ou com caractere que o Power "
                                         "BI recusa (/ \\ [ ])")
                    if caixa_item in vistos_item:
                        problemas.append(f"{ci_item}: "
                                         f"'{vistos_item[caixa_item]}' só "
                                         "difere na caixa — o seletor "
                                         "mostraria dois itens iguais")
                    vistos_item[caixa_item] = nome_item
                    if isinstance(valor_item, dict):
                        for chave in valor_item:
                            if chave != "expressao":
                                problemas.append(
                                    f"{ci_item}.{chave}: campo "
                                    "desconhecido (use expressao)")
                        expressao = valor_item.get("expressao")
                    else:
                        expressao = valor_item
                    if not isinstance(expressao, str) \
                            or not expressao.strip():
                        problemas.append(f"{ci_item}: expressão DAX em "
                                         "texto, com SELECTEDMEASURE()")
                        continue
                    # SELECTEDMEASURE dentro de texto não conta: é
                    # rótulo, não a medida escolhida
                    sem_texto = re.sub(r'"(?:[^"]|"")*"', '""', expressao)
                    if not re.search(r"\bSELECTEDMEASURE\s*\(\s*\)"
                                     r"|\bSELECTEDMEASURENAME\s*\(\s*\)",
                                     sem_texto, re.IGNORECASE):
                        problemas.append(
                            f"{ci_item}: a expressão não usa "
                            "SELECTEDMEASURE() — item de grupo de "
                            "cálculo é receita aplicada sobre a medida "
                            "escolhida; sem isso ele devolve sempre o "
                            "mesmo número, qualquer que seja a medida "
                            "do visual")
                    if sem_texto.count("(") != sem_texto.count(")") \
                            or sem_texto.count("[") != \
                            sem_texto.count("]"):
                        problemas.append(f"{ci_item}: parênteses/colchetes"
                                         " desbalanceados na expressão "
                                         "DAX")
                    # segurança por medida (rodada 101): item que
                    # referencia [medida oculta] entrega o valor a
                    # quem só pode usar medida visível — selecionar
                    # [Valor total] + item e subtrair deduz a oculta
                    for oculta_gc, papeis_gc in \
                            _medidas_ocultas_por_papel(projeto).items():
                        if re.search(r"\[" + re.escape(oculta_gc)
                                     + r"\]", sem_texto):
                            problemas.append(
                                f"{ci_item}: a expressão referencia "
                                f"[{oculta_gc}], medida oculta para "
                                f"o(s) papel(is) "
                                f"{', '.join(papeis_gc)} — grupo de "
                                "cálculo é aplicado sobre qualquer "
                                "medida visível e vazaria a restrita "
                                "por conta; tire a referência ou "
                                "não oculte a medida")
        if parametros_campo is not None:
            cpc = f"{base}.modelo.parametros_campo"
            if not isinstance(parametros_campo, dict) \
                    or not parametros_campo:
                problemas.append(f"{cpc}: declare pelo menos um "
                                 "parâmetro {nome: {campos: [...]}}")
                parametros_campo = {}
            problemas += problemas_segredos(parametros_campo, cpc)
            publicadas_pc = {**dim_cols, **fato_cols,
                             "dim_calendario": set(_CAMPOS_CALENDARIO)
                             | _colunas_regionais(projeto) | _colunas_equipes(projeto) | _colunas_compostas(projeto)
                         | _colunas_escala(projeto)}
            for nome_param, param_cfg in parametros_campo.items():
                cp_param = f"{cpc}.{nome_param}"
                caixa = str(nome_param).casefold()
                if not str(nome_param).strip() \
                        or len(str(nome_param)) > 100 \
                        or any(c in str(nome_param) for c in "/\\[]"):
                    problemas.append(f"{cp_param}: nome de parâmetro "
                                     "vazio, longo demais ou com "
                                     "caractere que o Power BI recusa "
                                     "(/ \\ [ ])")
                if caixa in nomes_modelo_gc:
                    problemas.append(f"{cp_param}: '{nome_param}' colide "
                                     f"com a tabela "
                                     f"'{nomes_modelo_gc[caixa]}' — no "
                                     "Power BI seriam a mesma tabela")
                if caixa in vistos_gc:
                    problemas.append(f"{cp_param}: '{vistos_gc[caixa]}' "
                                     "só difere na caixa ou já é grupo/"
                                     "parâmetro declarado — o Power BI "
                                     "trataria como a mesma tabela")
                vistos_gc[caixa] = nome_param
                if not isinstance(param_cfg, dict):
                    problemas.append(f"{cp_param}: precisa ser um mapa "
                                     "(campos)")
                    continue
                _typos(problemas, cp_param, param_cfg,
                       "parametro_campo")
                for chave in param_cfg:
                    if chave not in _CAMPOS["parametro_campo"]:
                        problemas.append(f"{cp_param}.{chave}: campo "
                                         "desconhecido (use campos)")
                campos = param_cfg.get("campos")
                if not isinstance(campos, list) or len(campos) < 2:
                    problemas.append(f"{cp_param}.campos: lista com "
                                     "pelo menos 2 campos "
                                     "'tabela.coluna' (parâmetro de um "
                                     "campo só não troca nada)")
                    campos = campos if isinstance(campos, list) else []
                vistos_campo, vistos_rotulo = set(), set()
                for i, item_campo in enumerate(campos):
                    cc_campo = f"{cp_param}.campos[{i}]"
                    if isinstance(item_campo, dict):
                        for chave in item_campo:
                            if chave not in ("campo", "rotulo"):
                                problemas.append(
                                    f"{cc_campo}.{chave}: campo "
                                    "desconhecido (use campo, rotulo)")
                        campo = item_campo.get("campo")
                        rotulo = item_campo.get("rotulo")
                    else:
                        campo, rotulo = item_campo, None
                    if not isinstance(campo, str) or "." not in campo:
                        problemas.append(f"{cc_campo}: declare "
                                         "'tabela.coluna' (ex.: "
                                         "'dim_regiao.regiao')")
                        continue
                    if campo in vistos_campo:
                        problemas.append(f"{cc_campo}: campo repetido "
                                         f"'{campo}' no seletor")
                    vistos_campo.add(campo)
                    rotulo_final = str(rotulo or
                                       campo.rpartition(".")[2])
                    if rotulo_final.casefold() in vistos_rotulo:
                        problemas.append(f"{cc_campo}: rótulo repetido "
                                         f"'{rotulo_final}' — o seletor "
                                         "mostraria duas opções iguais")
                    vistos_rotulo.add(rotulo_final.casefold())
                    tabela_c, _, coluna_c = campo.partition(".")
                    if tabela_c not in publicadas_pc:
                        problemas.append(
                            f"{cc_campo}: '{tabela_c}' não é dimensão/"
                            "fato publicado nem 'dim_calendario'")
                    elif coluna_c not in publicadas_pc[tabela_c]:
                        problemas.append(
                            f"{cc_campo}: '{campo}' não está na tabela "
                            f"publicada '{tabela_c}' (declare como "
                            "atributo/degenerada/grão para ela existir)")
                    elif coluna_c.startswith("sk_"):
                        problemas.append(
                            f"{cc_campo}: '{campo}' é chave de "
                            "relacionamento; o seletor deve trocar "
                            "pelo atributo legível da dimensão, não "
                            "pelo número da chave")
                    if coluna_c in mascarar:
                        problemas.append(
                            f"{cc_campo}: '{campo}' é coluna mascarada "
                            "(privacidade.mascarar) — o seletor "
                            "agruparia pelo valor mascarado, não pelo "
                            "real")
                    problemas += _problema_campo_restrito(
                        projeto, fatos, tabela_c, coluna_c, cc_campo,
                        "o parâmetro de campo")
    # chave de partição declarada no lake: antes, modelo.particoes era
    # ignorado em silêncio — arquivo único, sem poda, e coluna
    # mascarada como partição (valor pessoal no nome da pasta) passava
    particoes = modelo.get("particoes")
    if particoes is not None:
        cpt = f"{base}.modelo.particoes"
        if not isinstance(particoes, dict) or not particoes:
            problemas.append(f"{cpt}: declare pelo menos uma tabela "
                             "{tabela: [coluna_de_particao]}")
            particoes = {}
        problemas += problemas_segredos(particoes, cpt)
        publicadas_pt = {**dim_cols, **fato_cols,
                         "dim_calendario": set(_CAMPOS_CALENDARIO)
                         | _colunas_regionais(projeto) | _colunas_equipes(projeto) | _colunas_compostas(projeto)
                         | _colunas_escala(projeto)}
        for tabela_pt, cfg_pt in particoes.items():
            cp_pt = f"{cpt}.{tabela_pt}"
            if tabela_pt not in publicadas_pt:
                problemas.append(f"{cp_pt}: '{tabela_pt}' não é "
                                 "dimensão/fato publicado nem "
                                 "'dim_calendario'")
                continue
            if isinstance(cfg_pt, dict):
                for chave in cfg_pt:
                    if chave != "colunas":
                        problemas.append(f"{cp_pt}.{chave}: campo "
                                         "desconhecido (use colunas)")
                colunas_pt = cfg_pt.get("colunas")
            else:
                colunas_pt = cfg_pt
            if not isinstance(colunas_pt, list) or not colunas_pt \
                    or len(colunas_pt) > 3 \
                    or any(not isinstance(c, str) or not c.strip()
                           for c in colunas_pt):
                problemas.append(f"{cp_pt}: lista de 1 a 3 colunas de "
                                 "partição (mais que isso vira pasta "
                                 "demais e leitura mais lenta)")
                colunas_pt = colunas_pt if isinstance(
                    colunas_pt, list) else []
            if len(colunas_pt) != len(set(map(str, colunas_pt))):
                problemas.append(f"{cp_pt}: coluna repetida "
                                 f"{colunas_pt!r}")
            fato_pt = fatos.get(tabela_pt) \
                if isinstance(fatos.get(tabela_pt), dict) else {}
            medidas_pt = fato_pt.get("medidas")
            nomes_medidas_pt = list(medidas_pt) \
                if isinstance(medidas_pt, dict) \
                else _lista(medidas_pt)
            for coluna_pt in colunas_pt:
                if coluna_pt in ("ano", "ano_mes", "mes") \
                        and tabela_pt in fatos:
                    if not fato_pt.get("data"):
                        problemas.append(
                            f"{cp_pt}: '{coluna_pt}' deriva da data, "
                            "mas o fato não tem data ativa declarada")
                    continue
                if coluna_pt not in publicadas_pt[tabela_pt]:
                    problemas.append(
                        f"{cp_pt}: '{coluna_pt}' não está na tabela "
                        f"publicada '{tabela_pt}' (partição por ano/"
                        "ano_mes/mes deriva da data do fato; atributo "
                        "de dimensão particiona a dimensão)")
                elif coluna_pt.startswith("sk_"):
                    problemas.append(
                        f"{cp_pt}: '{coluna_pt}' é chave de "
                        "relacionamento; particione por ano/ano_mes "
                        "ou atributo legível, não pelo número da "
                        "chave (pasta sem significado e quase única)")
                elif coluna_pt == "data" or coluna_pt == \
                        fato_pt.get("data"):
                    problemas.append(
                        f"{cp_pt}: particionar pela data crua cria "
                        "uma pasta por dia; use ano ou ano_mes")
                elif coluna_pt in nomes_medidas_pt:
                    problemas.append(
                        f"{cp_pt}: '{coluna_pt}' é medida (valor "
                        "quase único por linha); partição pede chave "
                        "com poucos valores (ano, região...)")
                if coluna_pt in mascarar:
                    problemas.append(
                        f"{cp_pt}: '{coluna_pt}' é coluna mascarada "
                        "(privacidade.mascarar) — o valor da partição "
                        "vai no NOME DA PASTA, fora do mascaramento; "
                        "dado pessoal nunca é chave de partição")
    # perspectivas e pastas de exibição declaradas: antes,
    # modelo.perspectivas/pastas_exibicao eram ignorados em silêncio —
    # objeto inexistente/mascarado, pasta vazia e ordem repetida
    # passavam e a pessoa achava que a perspectiva escondia dado
    perspectivas = modelo.get("perspectivas")
    pastas_exibicao = modelo.get("pastas_exibicao")
    if perspectivas is not None or pastas_exibicao is not None:
        publicadas_pv = {**dim_cols, **fato_cols,
                         "dim_calendario": set(_CAMPOS_CALENDARIO)
                         | _colunas_regionais(projeto) | _colunas_equipes(projeto) | _colunas_compostas(projeto)
                         | _colunas_escala(projeto)}
        nomes_vistos_pv = {}
        if perspectivas is not None:
            cpv = f"{base}.modelo.perspectivas"
            if not isinstance(perspectivas, dict) or not perspectivas:
                problemas.append(f"{cpv}: declare pelo menos uma "
                                 "perspectiva {nome: {objetos: "
                                 "{tabela: [coluna]}}}")
                perspectivas = {}
            problemas += problemas_segredos(perspectivas, cpv)
            for nome_pv, cfg_pv in perspectivas.items():
                cp = f"{cpv}.{nome_pv}"
                caixa = str(nome_pv).casefold()
                if not str(nome_pv).strip() \
                        or len(str(nome_pv)) > 100 \
                        or any(c in str(nome_pv) for c in "/\\[]"):
                    problemas.append(f"{cp}: nome de perspectiva "
                                     "vazio, longo demais ou com "
                                     "caractere que o Power BI recusa "
                                     "(/ \\ [ ])")
                if caixa in nomes_vistos_pv:
                    problemas.append(f"{cp}: "
                                     f"'{nomes_vistos_pv[caixa]}' só "
                                     "difere na caixa — o Power BI "
                                     "trataria como a mesma "
                                     "perspectiva")
                nomes_vistos_pv[caixa] = nome_pv
                if not isinstance(cfg_pv, dict):
                    problemas.append(f"{cp}: precisa ser um mapa "
                                     "(descricao, objetos)")
                    continue
                _typos(problemas, cp, cfg_pv, "perspectiva")
                for chave in cfg_pv:
                    if chave not in _CAMPOS["perspectiva"]:
                        problemas.append(f"{cp}.{chave}: campo "
                                         "desconhecido (use descricao, "
                                         "objetos, medidas)")
                if cfg_pv.get("descricao") is not None and not \
                        isinstance(cfg_pv["descricao"], str):
                    problemas.append(f"{cp}.descricao: descrição em "
                                     "texto")
                # medidas da perspectiva (rodada 101): sem declarar,
                # quem monta marca a tabela e pode incluir a medida
                # restrita achando que a perspectiva a esconde
                medidas_pv = cfg_pv.get("medidas")
                if medidas_pv is not None:
                    if not isinstance(medidas_pv, list) \
                            or not medidas_pv or len(medidas_pv) > 100 \
                            or any(not isinstance(m, str)
                                   or not m.strip()
                                   or any(c in m for c in "[]")
                                   for m in medidas_pv):
                        problemas.append(
                            f"{cp}.medidas: lista de 1 a 100 nomes "
                            "exatos de medida do catálogo, sem "
                            "colchetes (ex.: 'Valor total')")
                    elif len({m.strip() for m in medidas_pv}) != \
                            len(medidas_pv):
                        problemas.append(
                            f"{cp}.medidas: medida repetida "
                            f"{medidas_pv!r}")
                objetos = cfg_pv.get("objetos")
                if isinstance(objetos, list):
                    objetos = {str(t): [] for t in objetos}
                if not isinstance(objetos, dict) or not objetos:
                    problemas.append(f"{cp}.objetos: mapa não vazio "
                                     "{tabela: [coluna]} (perspectiva "
                                     "sem objeto não mostra nada)")
                    objetos = {}
                for tabela_pv, colunas_pv in objetos.items():
                    co = f"{cp}.objetos.{tabela_pv}"
                    if tabela_pv not in publicadas_pv:
                        problemas.append(
                            f"{co}: '{tabela_pv}' não é dimensão/"
                            "fato publicado nem 'dim_calendario' — "
                            "a perspectiva apontaria para objeto "
                            "que não existe no modelo")
                        continue
                    if colunas_pv in (None, "*"):
                        colunas_pv = []
                    if not isinstance(colunas_pv, list) or any(
                            not isinstance(c, str) or not c.strip()
                            for c in colunas_pv):
                        problemas.append(f"{co}: lista de colunas "
                                         "publicadas (vazia = todas)")
                        colunas_pv = []
                    if len(colunas_pv) != len(set(colunas_pv)):
                        problemas.append(f"{co}: coluna repetida "
                                         f"{colunas_pv!r}")
                    for coluna_pv in colunas_pv:
                        if coluna_pv not in publicadas_pv[tabela_pv]:
                            problemas.append(
                                f"{co}: '{coluna_pv}' não está na "
                                f"tabela publicada '{tabela_pv}'")
                        elif coluna_pv in mascarar:
                            problemas.append(
                                f"{co}: '{coluna_pv}' é coluna "
                                "mascarada (privacidade.mascarar) — "
                                "perspectiva não é segurança e o "
                                "recorte agruparia pelo valor "
                                "mascarado, não pelo real")
        if pastas_exibicao is not None:
            cpe = f"{base}.modelo.pastas_exibicao"
            if not isinstance(pastas_exibicao, dict) \
                    or not pastas_exibicao:
                problemas.append(f"{cpe}: declare pelo menos uma "
                                 "tabela {tabela: {coluna: {pasta, "
                                 "ordem, oculta}}}")
                pastas_exibicao = {}
            problemas += problemas_segredos(pastas_exibicao, cpe)
            for tabela_pe, colunas_pe in pastas_exibicao.items():
                ct_pe = f"{cpe}.{tabela_pe}"
                if tabela_pe not in publicadas_pv:
                    problemas.append(
                        f"{ct_pe}: '{tabela_pe}' não é dimensão/"
                        "fato publicado nem 'dim_calendario'")
                    continue
                if not isinstance(colunas_pe, dict) or not colunas_pe:
                    problemas.append(f"{ct_pe}: mapa não vazio "
                                     "{coluna: {pasta, ordem, "
                                     "oculta}}")
                    continue
                ordens_pe = {}
                for coluna_pe, cfg_pe in colunas_pe.items():
                    cc_pe = f"{ct_pe}.{coluna_pe}"
                    if coluna_pe not in publicadas_pv[tabela_pe]:
                        problemas.append(
                            f"{cc_pe}: '{coluna_pe}' não está na "
                            f"tabela publicada '{tabela_pe}'")
                    if isinstance(cfg_pe, str):
                        cfg_pe = {"pasta": cfg_pe}
                    if not isinstance(cfg_pe, dict) or not cfg_pe:
                        problemas.append(f"{cc_pe}: declare pasta, "
                                         "ordem e/ou oculta")
                        continue
                    _typos(problemas, cc_pe, cfg_pe, "pasta_exibicao")
                    for chave in cfg_pe:
                        if chave not in _CAMPOS["pasta_exibicao"]:
                            problemas.append(f"{cc_pe}.{chave}: "
                                             "campo desconhecido "
                                             "(use pasta, ordem, "
                                             "oculta)")
                    pasta_pe = cfg_pe.get("pasta")
                    if pasta_pe is not None:
                        segmentos = str(pasta_pe).split("\\")
                        if not isinstance(pasta_pe, str) \
                                or not pasta_pe.strip() \
                                or len(segmentos) > 3 or any(
                                    not seg.strip()
                                    for seg in segmentos):
                            problemas.append(
                                f"{cc_pe}.pasta: caminho de pasta "
                                "com até 3 níveis separados por "
                                "\\, sem nível vazio (veio "
                                f"{pasta_pe!r})")
                    ordem_pe = cfg_pe.get("ordem")
                    if ordem_pe is not None:
                        if not isinstance(ordem_pe, int) \
                                or isinstance(ordem_pe, bool) \
                                or ordem_pe < 0:
                            problemas.append(
                                f"{cc_pe}.ordem: inteiro de 0 para "
                                f"cima (veio {ordem_pe!r})")
                        else:
                            chave_ordem = (str(pasta_pe or ""),
                                           ordem_pe)
                            if chave_ordem in ordens_pe:
                                problemas.append(
                                    f"{cc_pe}.ordem: {ordem_pe} já "
                                    "é a ordem de "
                                    f"'{ordens_pe[chave_ordem]}' na "
                                    "mesma pasta — ordem repetida "
                                    "deixa a posição na tela "
                                    "ambígua; declare ordens "
                                    "diferentes")
                            ordens_pe[chave_ordem] = coluna_pe
                    oculta_pe = cfg_pe.get("oculta")
                    if oculta_pe is not None and not \
                            isinstance(oculta_pe, bool):
                        problemas.append(f"{cc_pe}.oculta: true ou "
                                         f"false (veio {oculta_pe!r})")
                    if oculta_pe and coluna_pe in mascarar:
                        problemas.append(
                            f"{cc_pe}: ocultar coluna mascarada "
                            "não protege nada — oculta continua no "
                            "modelo e na medida; proteção é "
                            "mascaramento/RLS, não pasta")
    # hierarquias e drillthrough declarados: antes,
    # modelo.hierarquias/drillthrough eram ignorados em silêncio —
    # nível inexistente/repetido/mascarado e página de detalhe
    # apontando para campo que não existe passavam, nenhum guia saía
    hierarquias = modelo.get("hierarquias")
    drillthrough = modelo.get("drillthrough")
    bookmarks = modelo.get("bookmarks")
    paginado = modelo.get("relatorio_paginado")
    alertas_cfg = modelo.get("alertas")
    assinaturas_cfg = modelo.get("assinaturas")
    metricas_cfg = modelo.get("metricas")
    apps_cfg = modelo.get("apps")
    if hierarquias is not None or drillthrough is not None \
            or bookmarks is not None or paginado is not None \
            or alertas_cfg is not None \
            or assinaturas_cfg is not None \
            or metricas_cfg is not None \
            or apps_cfg is not None:
        publicadas_hi = {**dim_cols, **fato_cols,
                         "dim_calendario": set(_CAMPOS_CALENDARIO)
                         | _colunas_regionais(projeto) | _colunas_equipes(projeto) | _colunas_compostas(projeto)
                         | _colunas_escala(projeto)}
        if hierarquias is not None:
            chi = f"{base}.modelo.hierarquias"
            if not isinstance(hierarquias, dict) or not hierarquias:
                problemas.append(
                    f"{chi}: declare pelo menos uma hierarquia "
                    "{nome: {tabela, niveis: [coluna, ...]}} na ordem "
                    "do geral para o detalhe")
                hierarquias = {}
            problemas += problemas_segredos(hierarquias, chi)
            vistos_hi = {}
            for nome_hi, cfg_hi in hierarquias.items():
                ch = f"{chi}.{nome_hi}"
                caixa = str(nome_hi).casefold()
                if not str(nome_hi).strip() \
                        or len(str(nome_hi)) > 100 \
                        or any(c in str(nome_hi) for c in "/\\[]"):
                    problemas.append(
                        f"{ch}: nome de hierarquia vazio, longo "
                        "demais ou com caractere que o Power BI "
                        "recusa (/ \\ [ ])")
                if caixa in vistos_hi:
                    problemas.append(
                        f"{ch}: '{vistos_hi[caixa]}' só difere na "
                        "caixa — o Power BI trataria como a mesma "
                        "hierarquia")
                vistos_hi[caixa] = nome_hi
                if not isinstance(cfg_hi, dict):
                    problemas.append(
                        f"{ch}: precisa ser um mapa (descricao, "
                        "tabela, niveis)")
                    continue
                _typos(problemas, ch, cfg_hi, "hierarquia")
                for chave in cfg_hi:
                    if chave not in _CAMPOS["hierarquia"]:
                        problemas.append(
                            f"{ch}.{chave}: campo desconhecido (use "
                            "descricao, tabela, niveis)")
                if cfg_hi.get("descricao") is not None and not \
                        isinstance(cfg_hi["descricao"], str):
                    problemas.append(f"{ch}.descricao: descrição em "
                                     "texto")
                tabela_hi = cfg_hi.get("tabela")
                if tabela_hi not in publicadas_hi:
                    problemas.append(
                        f"{ch}.tabela: '{tabela_hi}' não é "
                        "dimensão/fato publicado nem "
                        "'dim_calendario' — a hierarquia apontaria "
                        "para tabela que não existe no modelo")
                    continue
                if caixa in {c.casefold()
                             for c in publicadas_hi[tabela_hi]}:
                    problemas.append(
                        f"{ch}: o nome da hierarquia colide com uma "
                        f"coluna de '{tabela_hi}' — no Power BI "
                        "seriam o mesmo campo; renomeie a hierarquia")
                from motor_lake.hierarquias import niveis_normalizados
                niveis_hi = niveis_normalizados(cfg_hi)
                if not 2 <= len(niveis_hi) <= 8:
                    problemas.append(
                        f"{ch}.niveis: de 2 a 8 níveis na ordem do "
                        f"geral para o detalhe (veio "
                        f"{len(niveis_hi)}); hierarquia de um nível "
                        "não é escada e nível demais ninguém navega")
                colunas_hi = [n["coluna"] for n in niveis_hi]
                if len(colunas_hi) != len(set(colunas_hi)):
                    problemas.append(
                        f"{ch}.niveis: nível repetido {colunas_hi!r} "
                        "— a escada voltaria para o mesmo degrau")
                rotulos_hi = [n["rotulo"] for n in niveis_hi]
                if len(rotulos_hi) != len(set(rotulos_hi)) or any(
                        not r.strip() for r in rotulos_hi):
                    problemas.append(
                        f"{ch}.niveis: rótulo de nível vazio ou "
                        f"repetido {rotulos_hi!r}")
                fato_hi = fatos.get(tabela_hi) \
                    if isinstance(fatos.get(tabela_hi), dict) else {}
                medidas_hi = fato_hi.get("medidas")
                nomes_medidas_hi = list(medidas_hi) \
                    if isinstance(medidas_hi, dict) \
                    else _lista(medidas_hi)
                for coluna_hi in colunas_hi:
                    if coluna_hi not in publicadas_hi[tabela_hi]:
                        problemas.append(
                            f"{ch}.niveis: '{coluna_hi}' não está "
                            f"na tabela publicada '{tabela_hi}'")
                    elif coluna_hi.startswith("sk_"):
                        problemas.append(
                            f"{ch}.niveis: '{coluna_hi}' é chave de "
                            "relacionamento; nível de hierarquia é "
                            "atributo legível (região, cidade...), "
                            "não o número da chave")
                    elif coluna_hi in nomes_medidas_hi:
                        problemas.append(
                            f"{ch}.niveis: '{coluna_hi}' é medida "
                            "(valor somado); hierarquia navega por "
                            "atributo, não por medida")
                    if coluna_hi in mascarar:
                        problemas.append(
                            f"{ch}.niveis: '{coluna_hi}' é coluna "
                            "mascarada (privacidade.mascarar) — o "
                            "drill agruparia pelo valor mascarado, "
                            "não pelo real, e expõe o recorte")
                    problemas += _problema_campo_restrito(
                        projeto, fatos, tabela_hi, coluna_hi,
                        f"{ch}.niveis", "a hierarquia")
        if drillthrough is not None:
            cdr = f"{base}.modelo.drillthrough"
            if not isinstance(drillthrough, dict) or not drillthrough:
                problemas.append(
                    f"{cdr}: declare pelo menos uma página de "
                    "detalhe {nome: {campos: ['tabela.coluna'], "
                    "manter_filtros: true}}")
                drillthrough = {}
            problemas += problemas_segredos(drillthrough, cdr)
            vistos_dr = {}
            for nome_dr, cfg_dr in drillthrough.items():
                cd = f"{cdr}.{nome_dr}"
                caixa = str(nome_dr).casefold()
                if not str(nome_dr).strip() \
                        or len(str(nome_dr)) > 100 \
                        or any(c in str(nome_dr) for c in "/\\[]"):
                    problemas.append(
                        f"{cd}: nome da página de detalhe vazio, "
                        "longo demais ou com caractere que o Power "
                        "BI recusa (/ \\ [ ])")
                if caixa in vistos_dr:
                    problemas.append(
                        f"{cd}: '{vistos_dr[caixa]}' só difere na "
                        "caixa — seriam a mesma página de detalhe")
                vistos_dr[caixa] = nome_dr
                if not isinstance(cfg_dr, dict):
                    problemas.append(
                        f"{cd}: precisa ser um mapa (descricao, "
                        "campos, manter_filtros)")
                    continue
                _typos(problemas, cd, cfg_dr, "drillthrough")
                for chave in cfg_dr:
                    if chave not in _CAMPOS["drillthrough"]:
                        problemas.append(
                            f"{cd}.{chave}: campo desconhecido (use "
                            "descricao, campos, manter_filtros)")
                if cfg_dr.get("descricao") is not None and not \
                        isinstance(cfg_dr["descricao"], str):
                    problemas.append(f"{cd}.descricao: descrição em "
                                     "texto")
                manter = cfg_dr.get("manter_filtros")
                if manter is not None and not isinstance(manter, bool):
                    problemas.append(
                        f"{cd}.manter_filtros: true ou false (veio "
                        f"{manter!r})")
                from motor_lake.hierarquias import campos_normalizados
                campos_dr = campos_normalizados(cfg_dr)
                if not 1 <= len(campos_dr) <= 10:
                    problemas.append(
                        f"{cd}.campos: de 1 a 10 campos de "
                        "drillthrough 'tabela.coluna' (veio "
                        f"{len(campos_dr)}); sem campo a página de "
                        "detalhe não recebe o clique")
                pares_dr = [(c["tabela"], c["coluna"])
                            for c in campos_dr]
                if len(pares_dr) != len(set(pares_dr)):
                    problemas.append(
                        f"{cd}.campos: campo repetido {pares_dr!r}")
                for campo_dr in campos_dr:
                    tabela_dr, coluna_dr = (campo_dr["tabela"],
                                            campo_dr["coluna"])
                    if tabela_dr not in publicadas_hi:
                        problemas.append(
                            f"{cd}.campos: '{tabela_dr}' não é "
                            "dimensão/fato publicado nem "
                            "'dim_calendario' (use 'tabela.coluna')")
                    elif coluna_dr not in publicadas_hi[tabela_dr]:
                        problemas.append(
                            f"{cd}.campos: '{coluna_dr}' não está "
                            f"na tabela publicada '{tabela_dr}' — a "
                            "página de detalhe nunca receberia esse "
                            "filtro")
                    elif coluna_dr.startswith("sk_"):
                        problemas.append(
                            f"{cd}.campos: '{coluna_dr}' é chave de "
                            "relacionamento; campo de drillthrough "
                            "é o atributo que a pessoa clicou "
                            "(região, mês...), não o número da chave")
                    if coluna_dr in mascarar:
                        problemas.append(
                            f"{cd}.campos: '{coluna_dr}' é coluna "
                            "mascarada (privacidade.mascarar) — "
                            "página de detalhe por dado pessoal "
                            "mascarado não filtra pelo real e "
                            "expõe o recorte")
                    problemas += _problema_campo_restrito(
                        projeto, fatos, tabela_dr, coluna_dr,
                        f"{cd}.campos", "o drillthrough")
        # bookmarks e relatório paginado declarados: antes,
        # modelo.bookmarks/relatorio_paginado eram ignorados em
        # silêncio — filtro em campo inexistente/mascarado (valor
        # pessoal gravado no estado), página vazia e parâmetro com
        # padrão de outro tipo passavam, nenhum guia saía
        def _campo_publicado(caminho, tabela_c, coluna_c, rotulo):
            if tabela_c not in publicadas_hi:
                problemas.append(
                    f"{caminho}: '{tabela_c}' não é dimensão/fato "
                    "publicado nem 'dim_calendario' (use "
                    "'tabela.coluna')")
                return False
            if coluna_c not in publicadas_hi[tabela_c]:
                problemas.append(
                    f"{caminho}: '{coluna_c}' não está na tabela "
                    f"publicada '{tabela_c}' — {rotulo} apontaria "
                    "para campo que não existe no modelo")
                return False
            if coluna_c.startswith("sk_"):
                problemas.append(
                    f"{caminho}: '{coluna_c}' é chave de "
                    f"relacionamento; {rotulo} usa o atributo "
                    "legível, não o número da chave")
                return False
            if coluna_c in mascarar:
                problemas.append(
                    f"{caminho}: '{coluna_c}' é coluna mascarada "
                    f"(privacidade.mascarar) — {rotulo} gravaria/"
                    "agruparia pelo valor mascarado, não pelo "
                    "real, e expõe o recorte")
                return False
            # rodada 111: bookmark/paginado sobre a coluna por trás
            # de medida oculta ou objeto OLS oculto passava — o
            # estado gravava o filtro sobre o custo e o paginado
            # imprimia a coluna restrita linha a linha, furando a
            # segurança por medida que a rodada 106 fechou no
            # parâmetro/hierarquia/drillthrough
            restritos = _problema_campo_restrito(
                projeto, fatos, tabela_c, coluna_c, caminho, rotulo)
            if restritos:
                problemas.extend(restritos)
                return False
            return True

        if bookmarks is not None:
            cbk = f"{base}.modelo.bookmarks"
            if not isinstance(bookmarks, dict) or not bookmarks:
                problemas.append(
                    f"{cbk}: declare pelo menos um bookmark "
                    "{nome: {pagina, filtros: "
                    "{'tabela.coluna': [valor]}}}")
                bookmarks = {}
            problemas += problemas_segredos(bookmarks, cbk)
            vistos_bk = {}
            for nome_bk, cfg_bk in bookmarks.items():
                cb = f"{cbk}.{nome_bk}"
                caixa = str(nome_bk).casefold()
                if not str(nome_bk).strip() \
                        or len(str(nome_bk)) > 100 \
                        or any(c in str(nome_bk) for c in "/\\[]"):
                    problemas.append(
                        f"{cb}: nome de bookmark vazio, longo "
                        "demais ou com caractere que o Power BI "
                        "recusa (/ \\ [ ])")
                if caixa in vistos_bk:
                    problemas.append(
                        f"{cb}: '{vistos_bk[caixa]}' só difere na "
                        "caixa — seriam o mesmo bookmark")
                vistos_bk[caixa] = nome_bk
                if not isinstance(cfg_bk, dict):
                    problemas.append(
                        f"{cb}: precisa ser um mapa (descricao, "
                        "pagina, filtros, capturar_dados, "
                        "capturar_exibicao, pagina_atual)")
                    continue
                _typos(problemas, cb, cfg_bk, "bookmark")
                for chave in cfg_bk:
                    if chave not in _CAMPOS["bookmark"]:
                        problemas.append(
                            f"{cb}.{chave}: campo desconhecido "
                            "(use descricao, pagina, filtros, "
                            "capturar_dados, capturar_exibicao, "
                            "pagina_atual)")
                if cfg_bk.get("descricao") is not None and not \
                        isinstance(cfg_bk["descricao"], str):
                    problemas.append(f"{cb}.descricao: descrição "
                                     "em texto")
                pagina_bk = cfg_bk.get("pagina")
                if not isinstance(pagina_bk, str) \
                        or not pagina_bk.strip() \
                        or len(pagina_bk) > 100:
                    problemas.append(
                        f"{cb}.pagina: nome da página do relatório "
                        f"em texto (veio {pagina_bk!r}) — bookmark "
                        "sem página não sabe onde abrir")
                for campo_bool in ("capturar_dados",
                                   "capturar_exibicao",
                                   "pagina_atual"):
                    valor_bool = cfg_bk.get(campo_bool)
                    if valor_bool is not None and not isinstance(
                            valor_bool, bool):
                        problemas.append(
                            f"{cb}.{campo_bool}: true ou false "
                            f"(veio {valor_bool!r})")
                if cfg_bk.get("capturar_dados") is False \
                        and cfg_bk.get("filtros"):
                    problemas.append(
                        f"{cb}: capturar_dados false com filtros "
                        "declarados — o bookmark não guardaria os "
                        "filtros e abriria sem o recorte; tire os "
                        "filtros ou capture os dados")
                from motor_lake.bookmarks import filtros_normalizados
                filtros_bk = filtros_normalizados(cfg_bk)
                if cfg_bk.get("filtros") is not None and not \
                        isinstance(cfg_bk["filtros"], dict):
                    problemas.append(
                        f"{cb}.filtros: mapa "
                        "{'tabela.coluna': [valor, ...]}")
                if len(filtros_bk) > 20:
                    problemas.append(
                        f"{cb}.filtros: no máximo 20 campos de "
                        f"filtro (veio {len(filtros_bk)})")
                for filtro_bk in filtros_bk:
                    cf_bk = (f"{cb}.filtros.{filtro_bk['tabela']}."
                             f"{filtro_bk['coluna']}")
                    _campo_publicado(cf_bk, filtro_bk["tabela"],
                                     filtro_bk["coluna"],
                                     "o filtro do bookmark")
                    valores_bk = filtro_bk["valores"]
                    if not valores_bk or len(valores_bk) > 50:
                        problemas.append(
                            f"{cf_bk}: de 1 a 50 valores de filtro "
                            f"(veio {len(valores_bk)}); lista vazia "
                            "abriria o bookmark sem recorte")
                    if any(isinstance(v, (dict, list))
                           or v is None for v in valores_bk):
                        problemas.append(
                            f"{cf_bk}: valor de filtro precisa ser "
                            "texto, número ou true/false (veio "
                            f"{valores_bk!r})")
                    if len({str(v) for v in valores_bk}) != \
                            len(valores_bk):
                        problemas.append(
                            f"{cf_bk}: valor de filtro repetido "
                            f"{valores_bk!r}")
        if paginado is not None:
            cpg = f"{base}.modelo.relatorio_paginado"
            if not isinstance(paginado, dict) or not paginado:
                problemas.append(
                    f"{cpg}: declare pelo menos um relatório "
                    "paginado {nome: {campos: ['tabela.coluna'], "
                    "parametros: {nome: {tipo, padrao}}}}")
                paginado = {}
            problemas += problemas_segredos(paginado, cpg)
            vistos_pg = {}
            for nome_pg, cfg_pg in paginado.items():
                cp_pg = f"{cpg}.{nome_pg}"
                caixa = str(nome_pg).casefold()
                if not str(nome_pg).strip() \
                        or len(str(nome_pg)) > 100 \
                        or any(c in str(nome_pg) for c in "/\\[]"):
                    problemas.append(
                        f"{cp_pg}: nome de relatório paginado "
                        "vazio, longo demais ou com caractere que "
                        "o Power BI recusa (/ \\ [ ])")
                if caixa in vistos_pg:
                    problemas.append(
                        f"{cp_pg}: '{vistos_pg[caixa]}' só difere "
                        "na caixa — seriam o mesmo paginado")
                vistos_pg[caixa] = nome_pg
                if not isinstance(cfg_pg, dict):
                    problemas.append(
                        f"{cp_pg}: precisa ser um mapa (descricao, "
                        "parametros, campos, agrupar_por)")
                    continue
                _typos(problemas, cp_pg, cfg_pg,
                       "relatorio_paginado")
                for chave in cfg_pg:
                    if chave not in _CAMPOS["relatorio_paginado"]:
                        problemas.append(
                            f"{cp_pg}.{chave}: campo desconhecido "
                            "(use descricao, parametros, campos, "
                            "agrupar_por)")
                if cfg_pg.get("descricao") is not None and not \
                        isinstance(cfg_pg["descricao"], str):
                    problemas.append(
                        f"{cp_pg}.descricao: descrição em texto")
                from motor_lake.bookmarks import campos_paginado
                campos_pg = campos_paginado(cfg_pg)
                if not 1 <= len(campos_pg) <= 50:
                    problemas.append(
                        f"{cp_pg}.campos: de 1 a 50 campos "
                        "'tabela.coluna' (veio "
                        f"{len(campos_pg)}); paginado sem campo "
                        "imprime página em branco")
                pares_pg = [(c["tabela"], c["coluna"])
                            for c in campos_pg]
                if len(pares_pg) != len(set(pares_pg)):
                    problemas.append(
                        f"{cp_pg}.campos: campo repetido "
                        f"{pares_pg!r}")
                for campo_pg in campos_pg:
                    _campo_publicado(
                        f"{cp_pg}.campos", campo_pg["tabela"],
                        campo_pg["coluna"], "o campo do paginado")
                agrupar_pg = campos_paginado(cfg_pg, "agrupar_por")
                if len(agrupar_pg) > 5:
                    problemas.append(
                        f"{cp_pg}.agrupar_por: no máximo 5 níveis "
                        f"de grupo (veio {len(agrupar_pg)})")
                for grupo_pg in agrupar_pg:
                    _campo_publicado(
                        f"{cp_pg}.agrupar_por", grupo_pg["tabela"],
                        grupo_pg["coluna"],
                        "o agrupamento do paginado")
                    if (grupo_pg["tabela"], grupo_pg["coluna"]) \
                            not in pares_pg:
                        problemas.append(
                            f"{cp_pg}.agrupar_por: "
                            f"'{grupo_pg['tabela']}."
                            f"{grupo_pg['coluna']}' não está em "
                            "campos — agrupar por campo que a "
                            "tabela não mostra esconde o subtotal")
                parametros_pg = cfg_pg.get("parametros")
                if parametros_pg is not None:
                    if not isinstance(parametros_pg, dict) \
                            or not parametros_pg \
                            or len(parametros_pg) > 20:
                        problemas.append(
                            f"{cp_pg}.parametros: mapa de 1 a 20 "
                            "parâmetros {nome: {tipo, padrao, "
                            "campo}}")
                        parametros_pg = {}
                    for nome_par, cfg_par in parametros_pg.items():
                        cpar = f"{cp_pg}.parametros.{nome_par}"
                        if not isinstance(cfg_par, dict):
                            problemas.append(
                                f"{cpar}: precisa ser um mapa "
                                "(tipo, padrao, campo)")
                            continue
                        _typos(problemas, cpar, cfg_par,
                               "parametro_paginado")
                        for chave in cfg_par:
                            if chave not in _CAMPOS[
                                    "parametro_paginado"]:
                                problemas.append(
                                    f"{cpar}.{chave}: campo "
                                    "desconhecido (use tipo, "
                                    "padrao, campo)")
                        tipo_par = cfg_par.get("tipo", "texto")
                        if tipo_par not in ("texto", "inteiro",
                                            "numero", "data",
                                            "booleano"):
                            problemas.append(
                                f"{cpar}.tipo: use texto, inteiro, "
                                f"numero, data ou booleano (veio "
                                f"{tipo_par!r})")
                            tipo_par = "texto"
                        padrao_par = cfg_par.get("padrao")
                        if padrao_par is not None:
                            confere = {
                                "texto": isinstance(
                                    padrao_par, str),
                                "inteiro": isinstance(
                                    padrao_par, int) and not
                                isinstance(padrao_par, bool),
                                "numero": isinstance(
                                    padrao_par, (int, float))
                                and not isinstance(
                                    padrao_par, bool),
                                "booleano": isinstance(
                                    padrao_par, bool),
                                "data": isinstance(
                                    padrao_par, str) and bool(
                                    re.fullmatch(
                                        r"\d{4}-\d{2}-\d{2}",
                                        padrao_par)),
                            }[tipo_par]
                            if not confere:
                                problemas.append(
                                    f"{cpar}.padrao: padrão "
                                    f"{padrao_par!r} não é do tipo "
                                    f"declarado '{tipo_par}' — o "
                                    "paginado abriria com parâmetro "
                                    "inválido")
                        campo_par = cfg_par.get("campo")
                        if campo_par is not None:
                            tab_par, _, col_par = str(
                                campo_par).partition(".")
                            _campo_publicado(
                                f"{cpar}.campo", tab_par, col_par,
                                "o parâmetro do paginado")
        # alertas de dados e assinaturas declarados (rodada 116):
        # antes, modelo.alertas/assinaturas eram ignorados em
        # silêncio — alerta sobre a medida restrita entregava o
        # valor oculto por e-mail/Teams para o papel que não a
        # vê, e a foto da assinatura gravava o recorte sobre a
        # coluna por trás dela; são as superfícies que SAEM do
        # Power BI, sem RLS/OLS junto
        def _papeis_destinatarios(caminho, cfg, rotulo):
            papeis = cfg.get("papeis")
            if not isinstance(papeis, list) or not papeis \
                    or len(papeis) > 20 or any(
                        not isinstance(p, str) or not p.strip()
                        for p in papeis):
                problemas.append(
                    f"{caminho}.papeis: lista de 1 a 20 papéis "
                    "destinatários de seguranca.papeis (e-mail "
                    "pessoal não vai no YAML: é dado pessoal "
                    "versionado e envelhece sem avisar)")
                return []
            if len(set(papeis)) != len(papeis):
                problemas.append(
                    f"{caminho}.papeis: papel repetido {papeis!r}")
            declarados = ((projeto.get("seguranca") or {})
                          .get("papeis")
                          if isinstance(projeto.get("seguranca"),
                                        dict) else None)
            declarados = declarados if isinstance(
                declarados, dict) else {}
            for papel in papeis:
                if papel not in declarados:
                    problemas.append(
                        f"{caminho}.papeis: papel '{papel}' não "
                        "está declarado em seguranca.papeis — "
                        f"{rotulo} para papel que não existe "
                        "entregaria para ninguém (ou para quem "
                        "montar na mão); declare o papel antes")
            return list(papeis)

        def _medida_para_papeis(caminho, medida, papeis, rotulo):
            if not isinstance(medida, str) or not medida.strip() \
                    or len(medida) > 100 \
                    or any(c in medida for c in "[]"):
                problemas.append(
                    f"{caminho}: nome exato da medida do "
                    f"catálogo em texto, sem colchetes (veio "
                    f"{medida!r})")
                return
            if "." in medida:
                tabela_m, _, coluna_m = medida.partition(".")
                problemas.extend(_problema_campo_restrito(
                    projeto, fatos, tabela_m, coluna_m, caminho,
                    rotulo))
                problemas.append(
                    f"{caminho}: '{medida}' é campo "
                    "'tabela.coluna'; declare o nome da medida "
                    "do catálogo (ex.: 'Valor total') — campo "
                    "cru somaria a coluna direto, sem passar "
                    "pela medida")
                return
            ocultas = _medidas_ocultas_por_papel(projeto)
            for papel in papeis:
                if papel in ocultas.get(medida.strip(), []):
                    problemas.append(
                        f"{caminho}: a medida '{medida}' é "
                        f"oculta para o papel '{papel}' "
                        "(seguranca.papeis.medidas_ocultas) — "
                        f"{rotulo} entregaria o valor restrito "
                        "fora do Power BI (e-mail/Teams/foto) "
                        "para quem o papel esconde, sem RLS/OLS "
                        "junto; tire o papel ou não oculte a "
                        "medida")

        def _nome_superficie(caminho, nome_s, vistos, rotulo):
            caixa = str(nome_s).casefold()
            if not str(nome_s).strip() or len(str(nome_s)) > 100 \
                    or any(c in str(nome_s) for c in "/\\[]"):
                problemas.append(
                    f"{caminho}: nome de {rotulo} vazio, longo "
                    "demais ou com caractere que o Power BI "
                    "recusa (/ \\ [ ])")
            if caixa in vistos:
                problemas.append(
                    f"{caminho}: '{vistos[caixa]}' só difere na "
                    f"caixa — seriam o mesmo {rotulo}")
            vistos[caixa] = nome_s

        if alertas_cfg is not None:
            cal = f"{base}.modelo.alertas"
            if not isinstance(alertas_cfg, dict) \
                    or not alertas_cfg:
                problemas.append(
                    f"{cal}: declare pelo menos um alerta "
                    "{nome: {medida, condicao: acima_de|"
                    "abaixo_de, limite, papeis: [papel]}}")
                alertas_cfg = {}
            problemas += problemas_segredos(alertas_cfg, cal)
            vistos_al = {}
            for nome_al, cfg_al in alertas_cfg.items():
                ca = f"{cal}.{nome_al}"
                _nome_superficie(ca, nome_al, vistos_al, "alerta")
                if not isinstance(cfg_al, dict):
                    problemas.append(
                        f"{ca}: precisa ser um mapa (descricao, "
                        "medida, condicao, limite, papeis)")
                    continue
                _typos(problemas, ca, cfg_al, "alerta")
                for chave in cfg_al:
                    if chave not in _CAMPOS["alerta"]:
                        problemas.append(
                            f"{ca}.{chave}: campo desconhecido "
                            "(use descricao, medida, condicao, "
                            "limite, papeis; destinatário é "
                            "papel declarado, e-mail não vai "
                            "no YAML)")
                if cfg_al.get("descricao") is not None and not \
                        isinstance(cfg_al["descricao"], str):
                    problemas.append(
                        f"{ca}.descricao: descrição em texto")
                if cfg_al.get("condicao") not in (
                        "acima_de", "abaixo_de"):
                    problemas.append(
                        f"{ca}.condicao: declare acima_de ou "
                        f"abaixo_de (veio "
                        f"{cfg_al.get('condicao')!r}) — alerta "
                        "sem direção dispararia ao contrário")
                limite_al = cfg_al.get("limite")
                if not _eh_numero(limite_al) or limite_al != \
                        limite_al or limite_al in (
                            float("inf"), float("-inf")):
                    problemas.append(
                        f"{ca}.limite: número finito do limite "
                        f"da medida (veio {limite_al!r})")
                papeis_al = _papeis_destinatarios(
                    ca, cfg_al, "o alerta")
                _medida_para_papeis(
                    f"{ca}.medida", cfg_al.get("medida"),
                    papeis_al, "o alerta")
        if assinaturas_cfg is not None:
            cas = f"{base}.modelo.assinaturas"
            if not isinstance(assinaturas_cfg, dict) \
                    or not assinaturas_cfg:
                problemas.append(
                    f"{cas}: declare pelo menos uma assinatura "
                    "{nome: {pagina, frequencia: diaria|"
                    "semanal|mensal, papeis: [papel]}}")
                assinaturas_cfg = {}
            problemas += problemas_segredos(assinaturas_cfg, cas)
            vistos_as = {}
            for nome_as, cfg_as in assinaturas_cfg.items():
                cs = f"{cas}.{nome_as}"
                _nome_superficie(cs, nome_as, vistos_as,
                                 "assinatura")
                if not isinstance(cfg_as, dict):
                    problemas.append(
                        f"{cs}: precisa ser um mapa (descricao, "
                        "pagina, frequencia, papeis, medidas, "
                        "filtros)")
                    continue
                _typos(problemas, cs, cfg_as, "assinatura_dados")
                for chave in cfg_as:
                    if chave not in _CAMPOS["assinatura_dados"]:
                        problemas.append(
                            f"{cs}.{chave}: campo desconhecido "
                            "(use descricao, pagina, frequencia, "
                            "papeis, medidas, filtros; "
                            "destinatário é papel declarado, "
                            "e-mail não vai no YAML)")
                if cfg_as.get("descricao") is not None and not \
                        isinstance(cfg_as["descricao"], str):
                    problemas.append(
                        f"{cs}.descricao: descrição em texto")
                pagina_as = cfg_as.get("pagina")
                if not isinstance(pagina_as, str) \
                        or not pagina_as.strip() \
                        or len(pagina_as) > 100:
                    problemas.append(
                        f"{cs}.pagina: nome da página do "
                        f"relatório em texto (veio "
                        f"{pagina_as!r}) — assinatura sem "
                        "página não sabe o que fotografar")
                if cfg_as.get("frequencia") not in (
                        "diaria", "semanal", "mensal"):
                    problemas.append(
                        f"{cs}.frequencia: declare diaria, "
                        f"semanal ou mensal (veio "
                        f"{cfg_as.get('frequencia')!r})")
                papeis_as = _papeis_destinatarios(
                    cs, cfg_as, "a assinatura")
                medidas_as = cfg_as.get("medidas")
                if medidas_as is not None:
                    if not isinstance(medidas_as, list) \
                            or not medidas_as \
                            or len(medidas_as) > 50:
                        problemas.append(
                            f"{cs}.medidas: lista de 1 a 50 "
                            "nomes exatos de medida que a foto "
                            "mostra")
                        medidas_as = []
                    if len({str(m) for m in medidas_as}) != \
                            len(medidas_as):
                        problemas.append(
                            f"{cs}.medidas: medida repetida "
                            f"{medidas_as!r}")
                    for medida_as in medidas_as:
                        _medida_para_papeis(
                            f"{cs}.medidas", medida_as,
                            papeis_as, "a assinatura")
                filtros_as = cfg_as.get("filtros")
                if filtros_as is not None:
                    if not isinstance(filtros_as, dict) \
                            or len(filtros_as) > 20:
                        problemas.append(
                            f"{cs}.filtros: mapa de até 20 "
                            "campos {'tabela.coluna': [valor]}")
                        filtros_as = {}
                    for campo_as, valores_as in \
                            filtros_as.items():
                        tabela_as, _, coluna_as = str(
                            campo_as).partition(".")
                        cf_as = (f"{cs}.filtros.{tabela_as}."
                                 f"{coluna_as}")
                        _campo_publicado(
                            cf_as, tabela_as, coluna_as,
                            "o filtro da assinatura")
                        if not isinstance(valores_as, list):
                            valores_as = [valores_as]
                        if not valores_as \
                                or len(valores_as) > 50 \
                                or any(isinstance(
                                    v, (dict, list))
                                    or v is None
                                    for v in valores_as):
                            problemas.append(
                                f"{cf_as}: de 1 a 50 valores "
                                "de filtro em texto, número "
                                "ou true/false")
        # métricas/goals (scorecards) declarados (rodada 121):
        # antes, modelo.metricas era ignorado em silêncio —
        # scorecard sobre a medida restrita mostrava valor e
        # atingimento para papel que não a vê, e o check-in
        # entregava o status fora do Power BI, sem RLS/OLS junto
        if metricas_cfg is not None:
            cme = f"{base}.modelo.metricas"
            if not isinstance(metricas_cfg, dict) \
                    or not metricas_cfg:
                problemas.append(
                    f"{cme}: declare pelo menos um scorecard "
                    "{nome: {papeis: [papel], objetivos: "
                    "{nome: {medida, alvo, direcao: "
                    "maior_melhor|menor_melhor, "
                    "responsavel_papel}}}}")
                metricas_cfg = {}
            problemas += problemas_segredos(metricas_cfg, cme)
            vistos_me = {}
            for nome_me, cfg_me in metricas_cfg.items():
                cm = f"{cme}.{nome_me}"
                _nome_superficie(cm, nome_me, vistos_me,
                                 "scorecard")
                if not isinstance(cfg_me, dict):
                    problemas.append(
                        f"{cm}: precisa ser um mapa (descricao, "
                        "papeis, objetivos)")
                    continue
                _typos(problemas, cm, cfg_me, "scorecard")
                for chave in cfg_me:
                    if chave not in _CAMPOS["scorecard"]:
                        problemas.append(
                            f"{cm}.{chave}: campo desconhecido "
                            "(use descricao, papeis, objetivos; "
                            "quem vê e quem responde é papel "
                            "declarado, e-mail não vai no YAML)")
                if cfg_me.get("descricao") is not None and not \
                        isinstance(cfg_me["descricao"], str):
                    problemas.append(
                        f"{cm}.descricao: descrição em texto")
                papeis_me = _papeis_destinatarios(
                    cm, cfg_me, "o scorecard")
                objetivos_me = cfg_me.get("objetivos")
                if not isinstance(objetivos_me, dict) \
                        or not objetivos_me \
                        or len(objetivos_me) > 50:
                    problemas.append(
                        f"{cm}.objetivos: mapa de 1 a 50 "
                        "objetivos {nome: {medida, alvo, "
                        "direcao, responsavel_papel}}")
                    objetivos_me = {}
                vistos_ob = {}
                for nome_ob, cfg_ob in objetivos_me.items():
                    co = f"{cm}.objetivos.{nome_ob}"
                    _nome_superficie(co, nome_ob, vistos_ob,
                                     "objetivo")
                    if not isinstance(cfg_ob, dict):
                        problemas.append(
                            f"{co}: precisa ser um mapa "
                            "(descricao, medida, alvo, direcao, "
                            "responsavel_papel, filtros)")
                        continue
                    _typos(problemas, co, cfg_ob, "objetivo")
                    for chave in cfg_ob:
                        if chave not in _CAMPOS["objetivo"]:
                            problemas.append(
                                f"{co}.{chave}: campo "
                                "desconhecido (use descricao, "
                                "medida, alvo, direcao, "
                                "responsavel_papel, filtros; "
                                "responsável é papel declarado, "
                                "e-mail/nome não vai no YAML)")
                    if cfg_ob.get("descricao") is not None \
                            and not isinstance(
                                cfg_ob["descricao"], str):
                        problemas.append(
                            f"{co}.descricao: descrição em "
                            "texto")
                    if cfg_ob.get("direcao") not in (
                            "maior_melhor", "menor_melhor"):
                        problemas.append(
                            f"{co}.direcao: declare "
                            "maior_melhor ou menor_melhor "
                            f"(veio {cfg_ob.get('direcao')!r}) "
                            "— objetivo sem direção pinta de "
                            "verde o desvio errado")
                    alvo_ob = cfg_ob.get("alvo")
                    if not _eh_numero(alvo_ob) \
                            or alvo_ob != alvo_ob \
                            or alvo_ob in (float("inf"),
                                           float("-inf")):
                        problemas.append(
                            f"{co}.alvo: número finito do "
                            f"alvo (veio {alvo_ob!r}) — alvo "
                            "é número declarado, não medida: "
                            "meta que muda sozinha com o dado "
                            "esconde o desvio")
                    responsavel_ob = cfg_ob.get(
                        "responsavel_papel")
                    papeis_ob = list(papeis_me)
                    if not isinstance(responsavel_ob, str) \
                            or not responsavel_ob.strip():
                        problemas.append(
                            f"{co}.responsavel_papel: papel "
                            "responsável de seguranca.papeis "
                            "(e-mail/nome pessoal não vai no "
                            "YAML: é dado pessoal versionado "
                            "e envelhece sem avisar)")
                    else:
                        declarados_ob = (
                            (projeto.get("seguranca") or {})
                            .get("papeis")
                            if isinstance(
                                projeto.get("seguranca"), dict)
                            else None)
                        declarados_ob = declarados_ob \
                            if isinstance(declarados_ob,
                                          dict) else {}
                        if responsavel_ob not in declarados_ob:
                            problemas.append(
                                f"{co}.responsavel_papel: "
                                f"papel '{responsavel_ob}' não "
                                "está declarado em "
                                "seguranca.papeis — objetivo "
                                "de papel que não existe fica "
                                "sem dono (ou com quem montar "
                                "na mão); declare o papel "
                                "antes")
                        elif responsavel_ob not in papeis_ob:
                            papeis_ob.append(responsavel_ob)
                    _medida_para_papeis(
                        f"{co}.medida", cfg_ob.get("medida"),
                        papeis_ob, "o scorecard")
                    filtros_ob = cfg_ob.get("filtros")
                    if filtros_ob is not None:
                        if not isinstance(filtros_ob, dict) \
                                or len(filtros_ob) > 20:
                            problemas.append(
                                f"{co}.filtros: mapa de até "
                                "20 campos {'tabela.coluna': "
                                "[valor]}")
                            filtros_ob = {}
                        for campo_ob, valores_ob in \
                                filtros_ob.items():
                            tabela_ob, _, coluna_ob = str(
                                campo_ob).partition(".")
                            cf_ob = (f"{co}.filtros."
                                     f"{tabela_ob}.{coluna_ob}")
                            _campo_publicado(
                                cf_ob, tabela_ob, coluna_ob,
                                "o filtro do objetivo")
                            if not isinstance(valores_ob,
                                              list):
                                valores_ob = [valores_ob]
                            if not valores_ob \
                                    or len(valores_ob) > 50 \
                                    or any(isinstance(
                                        v, (dict, list))
                                        or v is None
                                        for v in valores_ob):
                                problemas.append(
                                    f"{cf_ob}: de 1 a 50 "
                                    "valores de filtro em "
                                    "texto, número ou "
                                    "true/false")
        # apps e audiências declarados (rodada 126): antes,
        # modelo.apps era ignorado em silêncio — audiência sobre
        # a medida restrita mostrava o valor oculto para papel
        # que não a vê; audiência esconde página, não é
        # segurança (RLS/OLS continua sendo a trava)
        if apps_cfg is not None:
            cap = f"{base}.modelo.apps"
            if not isinstance(apps_cfg, dict) or not apps_cfg:
                problemas.append(
                    f"{cap}: declare pelo menos um app "
                    "{nome: {audiencias: {nome: {papeis: "
                    "[papel], paginas: [pagina], medidas: "
                    "['nome exato do catálogo']}}}}")
                apps_cfg = {}
            problemas += problemas_segredos(apps_cfg, cap)
            vistos_ap = {}
            for nome_ap, cfg_ap in apps_cfg.items():
                ca2 = f"{cap}.{nome_ap}"
                _nome_superficie(ca2, nome_ap, vistos_ap, "app")
                if not isinstance(cfg_ap, dict):
                    problemas.append(
                        f"{ca2}: precisa ser um mapa "
                        "(descricao, audiencias)")
                    continue
                _typos(problemas, ca2, cfg_ap, "app")
                for chave in cfg_ap:
                    if chave not in _CAMPOS["app"]:
                        problemas.append(
                            f"{ca2}.{chave}: campo desconhecido "
                            "(use descricao, audiencias; quem "
                            "abre é papel declarado na "
                            "audiência, e-mail não vai no YAML)")
                if cfg_ap.get("descricao") is not None \
                        and not isinstance(cfg_ap["descricao"],
                                           str):
                    problemas.append(
                        f"{ca2}.descricao: descrição em texto")
                audiencias_ap = cfg_ap.get("audiencias")
                if not isinstance(audiencias_ap, dict) \
                        or not audiencias_ap \
                        or len(audiencias_ap) > 50:
                    problemas.append(
                        f"{ca2}.audiencias: mapa de 1 a 50 "
                        "audiências {nome: {papeis: [papel], "
                        "paginas, medidas}} — app sem "
                        "audiência publica para todo mundo")
                    audiencias_ap = {}
                vistos_au = {}
                for nome_au, cfg_au in audiencias_ap.items():
                    cu = f"{ca2}.audiencias.{nome_au}"
                    _nome_superficie(cu, nome_au, vistos_au,
                                     "audiência")
                    if not isinstance(cfg_au, dict):
                        problemas.append(
                            f"{cu}: precisa ser um mapa "
                            "(descricao, papeis, paginas, "
                            "medidas, filtros)")
                        continue
                    _typos(problemas, cu, cfg_au, "audiencia")
                    for chave in cfg_au:
                        if chave not in _CAMPOS["audiencia"]:
                            problemas.append(
                                f"{cu}.{chave}: campo "
                                "desconhecido (use descricao, "
                                "papeis, paginas, medidas, "
                                "filtros; audiência é papel "
                                "declarado, e-mail/nome/grupo "
                                "não vai no YAML)")
                    if cfg_au.get("descricao") is not None \
                            and not isinstance(
                                cfg_au["descricao"], str):
                        problemas.append(
                            f"{cu}.descricao: descrição em "
                            "texto")
                    papeis_au = _papeis_destinatarios(
                        cu, cfg_au, "a audiência")
                    paginas_au = cfg_au.get("paginas")
                    if paginas_au is not None:
                        if not isinstance(paginas_au, list) \
                                or not paginas_au \
                                or len(paginas_au) > 50 \
                                or any(not isinstance(pg, str)
                                       or not pg.strip()
                                       or len(pg) > 100
                                       for pg in paginas_au):
                            problemas.append(
                                f"{cu}.paginas: lista de 1 a "
                                "50 nomes de página em texto")
                            paginas_au = []
                        if len({str(pg).casefold()
                                for pg in paginas_au}) != \
                                len(paginas_au):
                            problemas.append(
                                f"{cu}.paginas: página "
                                f"repetida {paginas_au!r}")
                    medidas_au = cfg_au.get("medidas")
                    if not isinstance(medidas_au, list) \
                            or not medidas_au \
                            or len(medidas_au) > 50:
                        problemas.append(
                            f"{cu}.medidas: lista de 1 a 50 "
                            "nomes exatos de medida que a "
                            "audiência vê — audiência sem "
                            "medida declarada não diz o que "
                            "entrega")
                        medidas_au = []
                    if len({str(m) for m in medidas_au}) != \
                            len(medidas_au):
                        problemas.append(
                            f"{cu}.medidas: medida repetida "
                            f"{medidas_au!r}")
                    for medida_au in medidas_au:
                        _medida_para_papeis(
                            f"{cu}.medidas", medida_au,
                            papeis_au, "o app")
                    filtros_au = cfg_au.get("filtros")
                    if filtros_au is not None:
                        if not isinstance(filtros_au, dict) \
                                or len(filtros_au) > 20:
                            problemas.append(
                                f"{cu}.filtros: mapa de até "
                                "20 campos {'tabela.coluna': "
                                "[valor]}")
                            filtros_au = {}
                        for campo_au, valores_au in \
                                filtros_au.items():
                            tabela_au, _, coluna_au = str(
                                campo_au).partition(".")
                            cf_au = (f"{cu}.filtros."
                                     f"{tabela_au}.{coluna_au}")
                            _campo_publicado(
                                cf_au, tabela_au, coluna_au,
                                "o filtro da audiência")
                            if not isinstance(valores_au,
                                              list):
                                valores_au = [valores_au]
                            if not valores_au \
                                    or len(valores_au) > 50 \
                                    or any(isinstance(
                                        v, (dict, list))
                                        or v is None
                                        for v in valores_au):
                                problemas.append(
                                    f"{cf_au}: de 1 a 50 "
                                    "valores de filtro em "
                                    "texto, número ou "
                                    "true/false")
    # segurança de linha/coluna declarada (RLS/OLS): antes, o bloco inteiro
    # era ignorado em silêncio — nem referência quebrada reprovava e a
    # pessoa achava que o papel restringia, sem papel nenhum gerado
    # criptografia em repouso do espelho declarada: antes,
    # nuvem.criptografia era ignorado em silêncio e o espelho subia com
    # o padrão do bucket (que pode ser nenhum)
    nuvem_cfg = projeto.get("nuvem")
    if nuvem_cfg is not None:
        cnu = f"{base}.nuvem"
        if not isinstance(nuvem_cfg, dict) or not nuvem_cfg:
            problemas.append(f"{cnu}: declare {{criptografia: {{modo, "
                             "chave_env}}}}, {{retencao_legal: "
                             "{modo, dias}}}, {{replicacao: "
                             "{destino_env}}}, {{regiao: sa-east-1, "
                             "replicacao_regioes: [{regiao, "
                             "destino_env, atraso_maximo_minutos}]} "
                             "e/ou {{arquivamento: {classe}}} (os "
                             "endereços do espelho e das réplicas "
                             "continuam no .env)")
        else:
            for chave in nuvem_cfg:
                if chave not in ("criptografia", "retencao_legal",
                                 "replicacao", "arquivamento",
                                 "regiao", "replicacao_regioes",
                                 "assinatura", "replicacao_objetos",
                                 "replicacao_bidirecional",
                                 "compaction"):
                    problemas.append(f"{cnu}.{chave}: campo desconhecido "
                                     "(use criptografia, retencao_legal, "
                                     "replicacao, arquivamento, regiao, "
                                     "replicacao_regioes, assinatura, "
                                     "replicacao_objetos, "
                                     "replicacao_bidirecional, "
                                     "compaction; "
                                     "endereço e credencial do espelho "
                                     "moram no .env)")
            if nuvem_cfg.get("compaction") is not None:
                # compaction do espelho primário (rodada 122):
                # regra desta região; a do outro lado vai em
                # replicacao_bidirecional[.regioes[]].compaction
                _problemas_compaction_espelho(
                    problemas, f"{cnu}.compaction",
                    nuvem_cfg.get("compaction"))
            if "assinatura" in nuvem_cfg:
                # assinatura/atestação do manifesto declarada: chave
                # só pelo ambiente — chave literal no YAML assinaria
                # para quem lê o repositório
                cas = f"{cnu}.assinatura"
                assinatura_cfg = nuvem_cfg.get("assinatura")
                if not isinstance(assinatura_cfg, dict) \
                        or not assinatura_cfg:
                    problemas.append(
                        f"{cas}: declare {{algoritmo: hmac_sha256, "
                        "chave_env: DATALAKE_ASSINATURA_CHAVE} (nome "
                        "da variável do .env com a chave; a chave "
                        "nunca vai no YAML)")
                else:
                    problemas += problemas_segredos(assinatura_cfg,
                                                    cas)
                    for chave in assinatura_cfg:
                        if chave not in (
                                "algoritmo", "chave_env",
                                "chave_env_anterior",
                                "chave_privada_env",
                                "chave_publica_env",
                                "chave_publica_env_anterior",
                                "chaves_publicas_env_anteriores",
                                "aceitar_anterior_sem_assinatura",
                                "rotacao"):
                            problemas.append(
                                f"{cas}.{chave}: campo desconhecido "
                                "(use algoritmo, chave_env/"
                                "chave_env_anterior no hmac_sha256 ou "
                                "chave_privada_env/chave_publica_env/"
                                "chave_publica_env_anterior no "
                                "ed25519, "
                                "aceitar_anterior_sem_assinatura; a "
                                "chave de assinatura mora só no "
                                ".env)")
                    algoritmo_as = assinatura_cfg.get(
                        "algoritmo", "hmac_sha256")
                    if algoritmo_as not in ("hmac_sha256", "ed25519"):
                        problemas.append(
                            f"{cas}.algoritmo: use hmac_sha256 ou "
                            f"ed25519 (veio {algoritmo_as!r})")
                    def _env_ass(campo, exemplo):
                        valor = assinatura_cfg.get(campo)
                        if not (isinstance(valor, str)
                                and re.fullmatch(r"[A-Z][A-Z0-9_]*",
                                                 valor or "")):
                            problemas.append(
                                f"{cas}.{campo}: nome de variável "
                                "de ambiente em maiúsculas com a "
                                f"chave de assinatura (ex.: {exemplo}), "
                                f"veio {valor!r} — a chave em si mora "
                                "só no .env, nunca no YAML")
                            return None
                        if valor == "DATALAKE_NUVEM":
                            problemas.append(
                                f"{cas}.{campo}: DATALAKE_NUVEM é o "
                                "endereço do espelho, não a chave de "
                                "assinatura; declare outra variável")
                        return valor
                    if algoritmo_as == "ed25519":
                        if "chave_env" in assinatura_cfg or \
                                "chave_env_anterior" in assinatura_cfg:
                            problemas.append(
                                f"{cas}: chave_env/chave_env_anterior "
                                "são do hmac_sha256; com ed25519 "
                                "declare chave_privada_env e "
                                "chave_publica_env (par assimétrico: "
                                "privada assina, pública verifica)")
                        privada_as = _env_ass(
                            "chave_privada_env",
                            "DATALAKE_ASSINATURA_PRIVADA")
                        publica_as = _env_ass(
                            "chave_publica_env",
                            "DATALAKE_ASSINATURA_PUBLICA")
                        if privada_as and privada_as == publica_as:
                            problemas.append(
                                f"{cas}.chave_publica_env: precisa "
                                "ser variável diferente de "
                                "chave_privada_env (privada e pública "
                                "são chaves diferentes do par)")
                        historicas_as = assinatura_cfg.get(
                            "chaves_publicas_env_anteriores")
                        if historicas_as is not None:
                            if not isinstance(historicas_as, list) \
                                    or not 1 <= len(
                                        historicas_as) <= 20:
                                problemas.append(
                                    f"{cas}."
                                    "chaves_publicas_env_anteriores: "
                                    "lista de 1 a 20 nomes de "
                                    "variável com as públicas "
                                    "históricas (só verificação do "
                                    "manifesto retido antigo)")
                            else:
                                for nome_hist in historicas_as:
                                    if not (isinstance(nome_hist, str)
                                            and re.fullmatch(
                                                r"[A-Z][A-Z0-9_]*",
                                                nome_hist or "")):
                                        problemas.append(
                                            f"{cas}."
                                            "chaves_publicas_env_"
                                            "anteriores: nome de "
                                            "variável em maiúsculas "
                                            f"(veio {nome_hist!r}); a "
                                            "chave mora só no .env")
                                if len(set(map(str, historicas_as))) \
                                        != len(historicas_as):
                                    problemas.append(
                                        f"{cas}."
                                        "chaves_publicas_env_"
                                        "anteriores: variável "
                                        "repetida na lista histórica")
                        anterior_pub_as = assinatura_cfg.get(
                            "chave_publica_env_anterior")
                        if anterior_pub_as is not None:
                            anterior_pub_as = _env_ass(
                                "chave_publica_env_anterior",
                                "DATALAKE_ASSINATURA_PUBLICA_ANTIGA")
                            if anterior_pub_as and anterior_pub_as in (
                                    privada_as, publica_as):
                                problemas.append(
                                    f"{cas}.chave_publica_env_anterior: "
                                    "outra variável (a pública antiga "
                                    "da rotação), diferente de "
                                    "chave_privada_env/chave_publica_env")
                    else:
                        if any(campo in assinatura_cfg for campo in (
                                "chave_privada_env",
                                "chave_publica_env",
                                "chave_publica_env_anterior",
                                "chaves_publicas_env_anteriores")):
                            problemas.append(
                                f"{cas}: chave_privada_env/"
                                "chave_publica_env são do ed25519; "
                                "com hmac_sha256 declare só chave_env")
                        chave_env_as = _env_ass(
                            "chave_env", "DATALAKE_ASSINATURA_CHAVE")
                        anterior_as = assinatura_cfg.get(
                            "chave_env_anterior")
                        if anterior_as is not None and (
                                not (isinstance(anterior_as, str)
                                     and re.fullmatch(
                                         r"[A-Z][A-Z0-9_]*",
                                         anterior_as or ""))
                                or anterior_as == chave_env_as):
                            problemas.append(
                                f"{cas}.chave_env_anterior: outra "
                                "variável de ambiente (a chave antiga "
                                "da rotação), diferente de chave_env; "
                                f"veio {anterior_as!r}")
                    rotacao_as = assinatura_cfg.get("rotacao")
                    if rotacao_as is not None:
                        crt_as = f"{cas}.rotacao"

                        if "chave_env_anterior" in assinatura_cfg:
                            problemas.append(
                                f"{crt_as}: junto de "
                                "chave_env_anterior (rotação "
                                "manual) — declare uma régua de "
                                "rotação só")
                        if not isinstance(rotacao_as, dict) \
                                or not rotacao_as:
                            problemas.append(
                                f"{crt_as}: declare "
                                "{intervalo_dias: 90, "
                                "janela_sobreposicao_dias: 14}")
                        else:
                            problemas += problemas_segredos(
                                rotacao_as, crt_as)
                            for chave in rotacao_as:
                                if chave not in (
                                        "intervalo_dias",
                                        "janela_sobreposicao_dias",
                                        "prazo_graca_dias"):
                                    problemas.append(
                                        f"{crt_as}.{chave}: campo "
                                        "desconhecido (use "
                                        "intervalo_dias, "
                                        "janela_sobreposicao_dias, "
                                        "prazo_graca_dias)")
                            intervalo_as = rotacao_as.get(
                                "intervalo_dias")
                            janela_as = rotacao_as.get(
                                "janela_sobreposicao_dias", 0)
                            graca_as = rotacao_as.get(
                                "prazo_graca_dias")
                            if graca_as is not None and \
                                    assinatura_cfg.get(
                                        "algoritmo") != "ed25519":
                                problemas.append(
                                    f"{crt_as}.prazo_graca_dias: "
                                    "é da rotação assistida "
                                    "Ed25519 (troca manual do par "
                                    "com prazo); no HMAC a rotação "
                                    "é automática e não há troca "
                                    "pendente para dar graça")
                            if not isinstance(intervalo_as, int) \
                                    or isinstance(intervalo_as,
                                                  bool) \
                                    or not 1 <= intervalo_as <= 3650:
                                problemas.append(
                                    f"{crt_as}.intervalo_dias: "
                                    "inteiro de 1 a 3650 (veio "
                                    f"{intervalo_as!r})")
                            elif not isinstance(janela_as, int) \
                                    or isinstance(janela_as, bool) \
                                    or not 0 <= janela_as \
                                    <= intervalo_as:
                                problemas.append(
                                    f"{crt_as}."
                                    "janela_sobreposicao_dias: "
                                    "inteiro de 0 até o intervalo "
                                    f"({intervalo_as}; veio "
                                    f"{janela_as!r}) — janela maior "
                                    "que o intervalo aceitaria "
                                    "chave aposentada para sempre")
                            if graca_as is not None and (
                                    not isinstance(graca_as, int)
                                    or isinstance(graca_as, bool)
                                    or not 0 <= graca_as
                                    <= (intervalo_as
                                        if isinstance(
                                            intervalo_as, int)
                                        and not isinstance(
                                            intervalo_as, bool)
                                        else 0)):
                                problemas.append(
                                    f"{crt_as}.prazo_graca_dias: "
                                    "inteiro de 0 até o intervalo "
                                    f"(veio {graca_as!r}) — graça "
                                    "maior que o intervalo "
                                    "empurraria a troca para a "
                                    "época seguinte")
                    aceitar_as = assinatura_cfg.get(
                        "aceitar_anterior_sem_assinatura")
                    if aceitar_as is not None and not isinstance(
                            aceitar_as, bool):
                        problemas.append(
                            f"{cas}."
                            "aceitar_anterior_sem_assinatura: true "
                            "só na adoção (manifesto anterior ainda "
                            f"sem assinatura) ou false (veio "
                            f"{aceitar_as!r})")
            if "criptografia" in nuvem_cfg:
                _problemas_criptografia(
                    problemas, f"{cnu}.criptografia",
                    nuvem_cfg.get("criptografia"))
            if "retencao_legal" in nuvem_cfg:
                _problemas_retencao_legal(
                    problemas, f"{cnu}.retencao_legal",
                    nuvem_cfg.get("retencao_legal"))
            if "arquivamento" in nuvem_cfg:
                _problemas_arquivamento(
                    problemas, f"{cnu}.arquivamento",
                    nuvem_cfg.get("arquivamento"), "espelho")
            if "replicacao" in nuvem_cfg:
                # replicação entre buckets declarada: destino
                # secundário só pelo ambiente — endereço/credencial
                # no YAML e "apagar origem" reprovam
                crp = f"{cnu}.replicacao"
                replicacao = nuvem_cfg.get("replicacao")
                if not isinstance(replicacao, dict) or not replicacao:
                    problemas.append(
                        f"{crp}: declare {{destino_env: "
                        "DATALAKE_NUVEM_REPLICA}} (nome da variável "
                        "do .env com o endereço do bucket "
                        "secundário)")
                else:
                    problemas += problemas_segredos(replicacao, crp)
                    for chave in replicacao:
                        if chave != "destino_env":
                            problemas.append(
                                f"{crp}.{chave}: campo desconhecido "
                                "(use destino_env; endereço e "
                                "credencial da réplica moram no "
                                ".env e a replicação nunca apaga a "
                                "origem)")
                    destino_env = replicacao.get("destino_env")
                    if destino_env is not None and not (
                            isinstance(destino_env, str)
                            and re.fullmatch(r"[A-Z][A-Z0-9_]*",
                                             destino_env)):
                        problemas.append(
                            f"{crp}.destino_env: nome de variável "
                            "de ambiente em maiúsculas (ex.: "
                            f"DATALAKE_NUVEM_REPLICA), veio "
                            f"{destino_env!r}")
                    elif destino_env == "DATALAKE_NUVEM":
                        problemas.append(
                            f"{crp}.destino_env: DATALAKE_NUVEM é o "
                            "espelho primário — réplica no mesmo "
                            "destino apagaria o rollback na "
                            "limpeza; declare outra variável")
            if "regiao" in nuvem_cfg:
                regiao_primaria = nuvem_cfg.get("regiao")
                if not isinstance(regiao_primaria, str) or not \
                        re.fullmatch(r"[a-z0-9][a-z0-9-]{2,30}",
                                     regiao_primaria or ""):
                    problemas.append(
                        f"{cnu}.regiao: região do espelho primário "
                        "em minúsculas com hífen (ex.: sa-east-1, "
                        f"eastus), veio {regiao_primaria!r}")
            if "replicacao_regioes" in nuvem_cfg:
                # replicação entre regiões declarada: destino e
                # região por réplica, atraso máximo nomeado; mesma
                # região do primário, região/destino repetidos e
                # apagar origem reprovam
                crg77 = f"{cnu}.replicacao_regioes"
                regioes77 = nuvem_cfg.get("replicacao_regioes")
                if "replicacao" in nuvem_cfg:
                    problemas.append(
                        f"{crg77}: declare replicacao (uma réplica) "
                        "OU replicacao_regioes (várias regiões), "
                        "não os dois — um dos dois seria ignorado")
                if not isinstance(regioes77, list) \
                        or not 1 <= len(regioes77) <= 5:
                    problemas.append(
                        f"{crg77}: lista de 1 a 5 regiões "
                        "[{regiao, destino_env, "
                        "atraso_maximo_minutos}] (endereço de cada "
                        "região só no .env)")
                    regioes77 = []
                problemas += problemas_segredos(regioes77, crg77)
                regioes_vistas = {}
                destinos_vistos = {}
                for indice77, cfg_regiao in enumerate(regioes77):
                    cr77 = f"{crg77}[{indice77}]"
                    if not isinstance(cfg_regiao, dict) \
                            or not cfg_regiao:
                        problemas.append(
                            f"{cr77}: mapa {{regiao, destino_env, "
                            "atraso_maximo_minutos}}")
                        continue
                    for chave in cfg_regiao:
                        if chave not in ("regiao", "destino_env",
                                         "atraso_maximo_minutos"):
                            problemas.append(
                                f"{cr77}.{chave}: campo "
                                "desconhecido (use regiao, "
                                "destino_env, "
                                "atraso_maximo_minutos; endereço e "
                                "credencial da região moram no "
                                ".env e a replicação nunca apaga a "
                                "origem)")
                    regiao77 = cfg_regiao.get("regiao")
                    if not isinstance(regiao77, str) or not \
                            re.fullmatch(r"[a-z0-9][a-z0-9-]{2,30}",
                                         regiao77 or ""):
                        problemas.append(
                            f"{cr77}.regiao: região em minúsculas "
                            "com hífen (ex.: us-east-1, westeurope), "
                            f"veio {regiao77!r}")
                    else:
                        if regiao77 == nuvem_cfg.get("regiao"):
                            problemas.append(
                                f"{cr77}.regiao: '{regiao77}' é a "
                                "região do espelho primário "
                                "(nuvem.regiao) — réplica na mesma "
                                "região não protege da queda dela; "
                                "declare outra região")
                        if regiao77 in regioes_vistas:
                            problemas.append(
                                f"{cr77}.regiao: região repetida "
                                f"'{regiao77}'")
                        regioes_vistas[regiao77] = indice77
                    destino_env77 = cfg_regiao.get("destino_env")
                    if not (isinstance(destino_env77, str) and
                            re.fullmatch(r"[A-Z][A-Z0-9_]*",
                                         destino_env77 or "")):
                        problemas.append(
                            f"{cr77}.destino_env: nome de variável "
                            "de ambiente em maiúsculas com o "
                            "endereço do bucket da região (ex.: "
                            f"DATALAKE_NUVEM_US), veio "
                            f"{destino_env77!r}")
                    elif destino_env77 == "DATALAKE_NUVEM":
                        problemas.append(
                            f"{cr77}.destino_env: DATALAKE_NUVEM é "
                            "o espelho primário — réplica no mesmo "
                            "destino apagaria o rollback na "
                            "limpeza; declare outra variável")
                    elif destino_env77 in destinos_vistos:
                        problemas.append(
                            f"{cr77}.destino_env: variável "
                            f"'{destino_env77}' repetida — duas "
                            "regiões no mesmo destino se "
                            "sobrescreveriam")
                    else:
                        destinos_vistos[destino_env77] = indice77
                    atraso77 = cfg_regiao.get(
                        "atraso_maximo_minutos")
                    if atraso77 is not None and (
                            not isinstance(atraso77, int)
                            or isinstance(atraso77, bool)
                            or not 1 <= atraso77 <= 10080):
                        problemas.append(
                            f"{cr77}.atraso_maximo_minutos: "
                            "inteiro de 1 a 10080 minutos (veio "
                            f"{atraso77!r}) — atraso máximo é o "
                            "combinado de quanto a réplica pode "
                            "ficar na foto anterior")
            if "replicacao_objetos" in nuvem_cfg:
                # replicação de objetos entre buckets: cópia objeto a
                # objeto preservando retenção legal; apagar origem e
                # copiar sem trava reprovam
                cro = f"{cnu}.replicacao_objetos"
                if "replicacao" in nuvem_cfg or \
                        "replicacao_regioes" in nuvem_cfg:
                    problemas.append(
                        f"{cro}: declare replicacao_objetos (cópia "
                        "objeto a objeto) OU replicacao/"
                        "replicacao_regioes (republica a foto), não "
                        "os dois — um deles seria ignorado")
                cfg_obj = nuvem_cfg.get("replicacao_objetos")
                if not isinstance(cfg_obj, dict) or not cfg_obj:
                    problemas.append(
                        f"{cro}: declare {{destino_env: "
                        "DATALAKE_NUVEM_OBJETOS, "
                        "preservar_retencao_legal: true}} (nome da "
                        "variável do .env com o endereço do bucket "
                        "de destino)")
                else:
                    problemas += problemas_segredos(cfg_obj, cro)
                    for chave in cfg_obj:
                        if chave not in ("destino_env",
                                         "preservar_retencao_legal"):
                            problemas.append(
                                f"{cro}.{chave}: campo desconhecido "
                                "(use destino_env, "
                                "preservar_retencao_legal; endereço "
                                "e credencial do destino moram no "
                                ".env e a replicação nunca apaga a "
                                "origem)")
                    destino_env_obj = cfg_obj.get("destino_env")
                    if destino_env_obj is not None and not (
                            isinstance(destino_env_obj, str)
                            and re.fullmatch(r"[A-Z][A-Z0-9_]*",
                                             destino_env_obj)):
                        problemas.append(
                            f"{cro}.destino_env: nome de variável "
                            "de ambiente em maiúsculas (ex.: "
                            "DATALAKE_NUVEM_OBJETOS), veio "
                            f"{destino_env_obj!r}")
                    elif destino_env_obj == "DATALAKE_NUVEM":
                        problemas.append(
                            f"{cro}.destino_env: DATALAKE_NUVEM é o "
                            "espelho primário — cópia para o mesmo "
                            "destino não replica nada; declare "
                            "outra variável")
                    preservar = cfg_obj.get(
                        "preservar_retencao_legal", True)
                    if preservar is not True:
                        problemas.append(
                            f"{cro}.preservar_retencao_legal: só "
                            "true é aceito — copiar objeto sob legal "
                            "hold/conformidade sem a trava seria "
                            "downgrade silencioso da retenção legal; "
                            "para cópia sem trava, tire a retenção "
                            "da origem de propósito, fora da esteira")
            if "replicacao_bidirecional" in nuvem_cfg:
                # sincronização nos dois sentidos: conflito de versão
                # do mesmo arquivo precisa de resolução DECLARADA —
                # sem ela, um lado sobrescrevia o outro em silêncio
                cbi = f"{cnu}.replicacao_bidirecional"
                if any(k in nuvem_cfg for k in
                       ("replicacao", "replicacao_regioes",
                        "replicacao_objetos")):
                    problemas.append(
                        f"{cbi}: declare replicacao_bidirecional "
                        "(sincroniza os dois lados) OU replicacao/"
                        "replicacao_regioes/replicacao_objetos "
                        "(cópia num sentido só), não os dois — um "
                        "deles seria ignorado")
                cfg_bi = nuvem_cfg.get("replicacao_bidirecional")
                if not isinstance(cfg_bi, dict) or not cfg_bi:
                    problemas.append(
                        f"{cbi}: declare {{destino_env: "
                        "DATALAKE_NUVEM_BIDIRECIONAL, resolucao: "
                        "manual|mais_recente|primario_vence|"
                        "secundario_vence}} (resolução de conflito "
                        "declarada; a cópia perdedora é preservada, "
                        "nunca apagada)")
                else:
                    problemas += problemas_segredos(cfg_bi, cbi)
                    for chave in cfg_bi:
                        if chave not in ("destino_env", "resolucao",
                                         "preservar_conflito",
                                         "preservar_retencao_legal",
                                         "criptografia", "regioes",
                                         "arquivamento", "vacuum",
                                         "compaction",
                                         "assinatura"):
                            if any(t in str(chave) for t in
                                   ("apag", "expir", "delet",
                                    "sobrescrev")):
                                problemas.append(
                                    f"{cbi}.{chave}: replicação "
                                    "bidirecional nunca apaga nem "
                                    "sobrescreve sem preservar — a "
                                    "cópia perdedora do conflito "
                                    "fica em conflitos/ nos dois "
                                    "lados")
                            else:
                                problemas.append(
                                    f"{cbi}.{chave}: campo "
                                    "desconhecido (use destino_env OU "
                                    "regioes, resolucao, "
                                    "preservar_conflito, "
                                    "preservar_retencao_legal, "
                                    "criptografia, arquivamento, "
                                    "vacuum, compaction, "
                                    "assinatura; endereço e "
                                    "credencial moram no .env)")
                    destino_env_bi = cfg_bi.get("destino_env")
                    if destino_env_bi is not None and not (
                            isinstance(destino_env_bi, str)
                            and re.fullmatch(r"[A-Z][A-Z0-9_]*",
                                             destino_env_bi)):
                        problemas.append(
                            f"{cbi}.destino_env: nome de variável "
                            "de ambiente em maiúsculas (ex.: "
                            "DATALAKE_NUVEM_BIDIRECIONAL), veio "
                            f"{destino_env_bi!r}")
                    elif destino_env_bi == "DATALAKE_NUVEM":
                        problemas.append(
                            f"{cbi}.destino_env: DATALAKE_NUVEM é o "
                            "espelho primário — sincronizar consigo "
                            "mesmo não replica nada; declare outra "
                            "variável")
                    if cfg_bi.get("preservar_retencao_legal",
                                  True) is not True:
                        problemas.append(
                            f"{cbi}.preservar_retencao_legal: só "
                            "true — sincronizar objeto sob legal "
                            "hold/conformidade sem a trava criaria "
                            "cópia apagável do dado retido na outra "
                            "região (downgrade silencioso)")
                    if cfg_bi.get("criptografia") is not None:
                        # KMS do OUTRO lado (rodada 107): chave é
                        # por região; sem declarar, a cópia sairia
                        # com o padrão do bucket ou a chave errada
                        if cfg_bi.get("regioes") is not None:
                            problemas.append(
                                f"{cbi}.criptografia: com regioes, "
                                "declare a criptografia dentro de "
                                "cada região (chave KMS é por "
                                "região); aqui seria ignorada")
                        _problemas_criptografia(
                            problemas, f"{cbi}.criptografia",
                            cfg_bi.get("criptografia"))
                    if cfg_bi.get("arquivamento") is not None:
                        # classe fria do OUTRO lado (rodada 112):
                        # sem declarar, a cópia sincronizada
                        # sairia quente afirmando a classe antiga
                        if cfg_bi.get("regioes") is not None:
                            problemas.append(
                                f"{cbi}.arquivamento: com regioes, "
                                "declare o arquivamento dentro de "
                                "cada região (classe fria é por "
                                "região); aqui seria ignorado")
                        _problemas_arquivamento(
                            problemas, f"{cbi}.arquivamento",
                            cfg_bi.get("arquivamento"),
                            "bidirecional")
                    if cfg_bi.get("vacuum") is not None:
                        # vacuum do OUTRO lado (rodada 117):
                        # regra de limpeza é por região; sem
                        # declarar, a região nunca limpava
                        if cfg_bi.get("regioes") is not None:
                            problemas.append(
                                f"{cbi}.vacuum: com regioes, "
                                "declare o vacuum dentro de "
                                "cada região (a regra de "
                                "limpeza é por região); aqui "
                                "seria ignorado")
                        _problemas_vacuum(
                            problemas, f"{cbi}.vacuum",
                            cfg_bi.get("vacuum"))
                    if cfg_bi.get("compaction") is not None:
                        # compaction do OUTRO lado (rodada 122):
                        # regra é por região; sem declarar, a
                        # região nunca consolidava arquivo
                        # pequeno e o manifesto afirmava a regra
                        if cfg_bi.get("regioes") is not None:
                            problemas.append(
                                f"{cbi}.compaction: com "
                                "regioes, declare a compaction "
                                "dentro de cada região (a regra "
                                "de consolidação é por região); "
                                "aqui seria ignorada")
                        _problemas_compaction_espelho(
                            problemas, f"{cbi}.compaction",
                            cfg_bi.get("compaction"))
                    if cfg_bi.get("assinatura") is not None:
                        # assinatura do OUTRO lado (rodada 127):
                        # chave é por região; sem declarar, o
                        # manifesto do outro lado não verificava
                        # com a chave do primário (ou era
                        # re-assinado com ela)
                        if cfg_bi.get("regioes") is not None:
                            problemas.append(
                                f"{cbi}.assinatura: com "
                                "regioes, declare a assinatura "
                                "dentro de cada região (a chave "
                                "é por região); aqui seria "
                                "ignorada")
                        _problemas_assinatura_regiao(
                            problemas, f"{cbi}.assinatura",
                            cfg_bi.get("assinatura"))
                    resolucao_bi = cfg_bi.get("resolucao")
                    if resolucao_bi not in (
                            "manual", "mais_recente",
                            "primario_vence", "secundario_vence"):
                        problemas.append(
                            f"{cbi}.resolucao: declare manual, "
                            "mais_recente, primario_vence ou "
                            f"secundario_vence (veio "
                            f"{resolucao_bi!r}) — conflito de versão "
                            "sem resolução declarada seria um lado "
                            "sobrescrevendo o outro em silêncio")
                    # bidirecional entre regiões (rodada 97): lista
                    # de regiões que também escrevem, cada uma com
                    # destino/atraso próprios; destino_env único
                    # junto da lista seria uma régua ignorada
                    regioes_bi = cfg_bi.get("regioes")
                    if regioes_bi is not None:
                        crb = f"{cbi}.regioes"
                        if cfg_bi.get("destino_env") is not None:
                            problemas.append(
                                f"{crb}: declare destino_env (um "
                                "outro lado) OU regioes (várias "
                                "regiões que escrevem), não os dois "
                                "— um deles seria ignorado")
                        if resolucao_bi == "secundario_vence":
                            problemas.append(
                                f"{cbi}.resolucao: secundario_vence "
                                "com regioes é ambígua (cada região "
                                "venceria o primário por vez e a "
                                "última apagaria a resolução das "
                                "outras); declare manual, "
                                "mais_recente ou primario_vence")
                        if not isinstance(regioes_bi, list) \
                                or not 1 <= len(regioes_bi) <= 5:
                            problemas.append(
                                f"{crb}: lista de 1 a 5 regiões "
                                "[{regiao, destino_env, "
                                "atraso_maximo_minutos}] (endereço "
                                "de cada região só no .env)")
                            regioes_bi = []
                        problemas += problemas_segredos(
                            regioes_bi, crb)
                        regioes_vistas_bi = {}
                        destinos_vistos_bi = {}
                        for indice_bi, cfg_reg_bi in enumerate(
                                regioes_bi):
                            cr_bi = f"{crb}[{indice_bi}]"
                            if not isinstance(cfg_reg_bi, dict) \
                                    or not cfg_reg_bi:
                                problemas.append(
                                    f"{cr_bi}: mapa {{regiao, "
                                    "destino_env, "
                                    "atraso_maximo_minutos}}")
                                continue
                            for chave in cfg_reg_bi:
                                if chave not in (
                                        "regiao", "destino_env",
                                        "atraso_maximo_minutos",
                                        "criptografia",
                                        "arquivamento", "vacuum",
                                        "compaction",
                                        "assinatura"):
                                    problemas.append(
                                        f"{cr_bi}.{chave}: campo "
                                        "desconhecido (use regiao, "
                                        "destino_env, "
                                        "atraso_maximo_minutos, "
                                        "criptografia, "
                                        "arquivamento, vacuum, "
                                        "compaction, assinatura; a "
                                        "sincronização nunca apaga "
                                        "nem sobrescreve sem "
                                        "preservar o conflito)")
                            regiao_bi = cfg_reg_bi.get("regiao")
                            if not isinstance(regiao_bi, str) or \
                                    not re.fullmatch(
                                        r"[a-z0-9][a-z0-9-]{2,30}",
                                        regiao_bi or ""):
                                problemas.append(
                                    f"{cr_bi}.regiao: região em "
                                    "minúsculas com hífen (ex.: "
                                    f"us-east-1), veio {regiao_bi!r}")
                            else:
                                if regiao_bi == nuvem_cfg.get(
                                        "regiao"):
                                    problemas.append(
                                        f"{cr_bi}.regiao: "
                                        f"'{regiao_bi}' é a região "
                                        "do espelho primário "
                                        "(nuvem.regiao) — sincronizar "
                                        "consigo mesmo não converge "
                                        "região nenhuma")
                                if regiao_bi in regioes_vistas_bi:
                                    problemas.append(
                                        f"{cr_bi}.regiao: região "
                                        f"repetida '{regiao_bi}'")
                                regioes_vistas_bi[regiao_bi] = \
                                    indice_bi
                            destino_bi = cfg_reg_bi.get(
                                "destino_env")
                            if not (isinstance(destino_bi, str)
                                    and re.fullmatch(
                                        r"[A-Z][A-Z0-9_]*",
                                        destino_bi or "")):
                                problemas.append(
                                    f"{cr_bi}.destino_env: nome de "
                                    "variável de ambiente em "
                                    "maiúsculas com o endereço do "
                                    "bucket da região (ex.: "
                                    "DATALAKE_NUVEM_US), veio "
                                    f"{destino_bi!r}")
                            elif destino_bi == "DATALAKE_NUVEM":
                                problemas.append(
                                    f"{cr_bi}.destino_env: "
                                    "DATALAKE_NUVEM é o espelho "
                                    "primário — declare outra "
                                    "variável")
                            elif destino_bi in destinos_vistos_bi:
                                problemas.append(
                                    f"{cr_bi}.destino_env: variável "
                                    f"'{destino_bi}' repetida — "
                                    "duas regiões no mesmo destino "
                                    "esconderiam o conflito entre "
                                    "elas")
                            else:
                                destinos_vistos_bi[destino_bi] = \
                                    indice_bi
                            if cfg_reg_bi.get(
                                    "criptografia") is not None:
                                _problemas_criptografia(
                                    problemas,
                                    f"{cr_bi}.criptografia",
                                    cfg_reg_bi.get("criptografia"))
                            if cfg_reg_bi.get(
                                    "arquivamento") is not None:
                                _problemas_arquivamento(
                                    problemas,
                                    f"{cr_bi}.arquivamento",
                                    cfg_reg_bi.get("arquivamento"),
                                    "bidirecional")
                            if cfg_reg_bi.get("vacuum") is not None:
                                _problemas_vacuum(
                                    problemas,
                                    f"{cr_bi}.vacuum",
                                    cfg_reg_bi.get("vacuum"))
                            if cfg_reg_bi.get(
                                    "compaction") is not None:
                                _problemas_compaction_espelho(
                                    problemas,
                                    f"{cr_bi}.compaction",
                                    cfg_reg_bi.get("compaction"))
                            if cfg_reg_bi.get(
                                    "assinatura") is not None:
                                _problemas_assinatura_regiao(
                                    problemas,
                                    f"{cr_bi}.assinatura",
                                    cfg_reg_bi.get(
                                        "assinatura"))
                            atraso_bi = cfg_reg_bi.get(
                                "atraso_maximo_minutos")
                            if atraso_bi is not None and (
                                    not isinstance(atraso_bi, int)
                                    or isinstance(atraso_bi, bool)
                                    or not 1 <= atraso_bi <= 10080):
                                problemas.append(
                                    f"{cr_bi}."
                                    "atraso_maximo_minutos: inteiro "
                                    "de 1 a 10080 minutos (veio "
                                    f"{atraso_bi!r})")
                    if cfg_bi.get("preservar_conflito", True) \
                            is not True:
                        problemas.append(
                            f"{cbi}.preservar_conflito: só true é "
                            "aceito — resolver conflito apagando a "
                            "cópia perdedora perde dado sem volta")
    # retenção/limpeza declarada: antes, retencao: era ignorado em
    # silêncio — espelho sempre com 2 versões e foto acumulada (com
    # dado pessoal) para sempre no Bronze, ou apagada na mão sem trilha
    retencao = projeto.get("retencao")
    if retencao is not None:
        crt = f"{base}.retencao"
        if not isinstance(retencao, dict) or not retencao:
            problemas.append(f"{crt}: declare versoes_nuvem, "
                             "bronze_acumulado_dias, vacuum e/ou "
                             "time_travel")
        else:
            for chave in retencao:
                if chave not in ("versoes_nuvem",
                                 "bronze_acumulado_dias", "vacuum",
                                 "time_travel"):
                    problemas.append(f"{crt}.{chave}: campo desconhecido "
                                     "(use versoes_nuvem, "
                                     "bronze_acumulado_dias, vacuum, "
                                     "time_travel)")
            versoes = retencao.get("versoes_nuvem")
            if versoes is not None and (
                    not isinstance(versoes, int)
                    or isinstance(versoes, bool) or versoes < 2):
                problemas.append(f"{crt}.versoes_nuvem: inteiro de 2 "
                                 "para cima (vigente + anterior, que é "
                                 f"o rollback; veio {versoes!r}) — "
                                 "retenção não apaga o rollback")
            dias = retencao.get("bronze_acumulado_dias")
            if dias is not None and (
                    not isinstance(dias, int)
                    or isinstance(dias, bool) or dias <= 0):
                problemas.append(f"{crt}.bronze_acumulado_dias: inteiro "
                                 f"positivo de dias (veio {dias!r})")
            # vacuum de versões antigas declarado: limpeza com
            # idade mínima/simulação e rollback preservado; apagar
            # rollback ou idade negativa reprovam
            vacuum_cfg = retencao.get("vacuum")
            if vacuum_cfg is not None:
                cvc = f"{crt}.vacuum"
                if not isinstance(vacuum_cfg, dict) or not vacuum_cfg:
                    problemas.append(
                        f"{cvc}: declare {{manter_versoes: N, "
                        "idade_minima_dias: D, simulacao: false}}")
                else:
                    problemas += problemas_segredos(vacuum_cfg, cvc)
                    for chave in vacuum_cfg:
                        if chave not in ("manter_versoes",
                                         "idade_minima_dias",
                                         "simulacao"):
                            if "rollback" in str(chave) or any(
                                    p in str(chave) for p in
                                    ("apag", "expir", "delet")):
                                problemas.append(
                                    f"{cvc}.{chave}: vacuum nunca "
                                    "apaga a vigente nem o rollback "
                                    "(versão anterior); ele só limpa "
                                    "versão antiga além do manter "
                                    "declarado e da idade mínima")
                            else:
                                problemas.append(
                                    f"{cvc}.{chave}: campo "
                                    "desconhecido (use "
                                    "manter_versoes, "
                                    "idade_minima_dias, simulacao)")
                    manter_vc = vacuum_cfg.get("manter_versoes")
                    if manter_vc is not None and (
                            not isinstance(manter_vc, int)
                            or isinstance(manter_vc, bool)
                            or manter_vc < 2):
                        problemas.append(
                            f"{cvc}.manter_versoes: inteiro de 2 "
                            "para cima (vigente + rollback, que é "
                            f"a volta atrás; veio {manter_vc!r})")
                    idade_vc = vacuum_cfg.get("idade_minima_dias")
                    if idade_vc is not None and (
                            not isinstance(idade_vc, int)
                            or isinstance(idade_vc, bool)
                            or idade_vc < 0):
                        problemas.append(
                            f"{cvc}.idade_minima_dias: inteiro de "
                            "0 para cima (só apaga versão mais "
                            f"velha que isso; veio {idade_vc!r})")
                    simulacao_vc = vacuum_cfg.get("simulacao")
                    if simulacao_vc is not None and not isinstance(
                            simulacao_vc, bool):
                        problemas.append(
                            f"{cvc}.simulacao: true (só audita o "
                            f"que apagaria) ou false (veio "
                            f"{simulacao_vc!r})")
                    if manter_vc is not None and versoes is not None \
                            and manter_vc != versoes:
                        problemas.append(
                            f"{cvc}.manter_versoes: {manter_vc} "
                            f"contradiz retencao.versoes_nuvem "
                            f"({versoes}) — duas réguas de quantas "
                            "versões ficam; declare um número só")
            # time travel declarado: voltar foto anterior com
            # auditoria; apagar a vigente ou restaurar sem motivo
            # declarado reprovam
            tt_cfg = retencao.get("time_travel")
            if tt_cfg is not None:
                ctt = f"{crt}.time_travel"
                if not isinstance(tt_cfg, dict) or not tt_cfg:
                    problemas.append(
                        f"{ctt}: declare {{permitido: true, "
                        "exigir_motivo: true}} (restaurar versão "
                        "anterior do espelho com auditoria; a "
                        "vigente vira rollback, nunca é apagada)")
                else:
                    problemas += problemas_segredos(tt_cfg, ctt)
                    for chave in tt_cfg:
                        if chave not in (
                                "permitido", "exigir_motivo",
                                "manter_vigente_como_rollback"):
                            if any(palavra in str(chave) for palavra
                                   in ("apag", "expir", "delet",
                                         "sobrescrev")):
                                problemas.append(
                                    f"{ctt}.{chave}: restauração "
                                    "nunca apaga nem sobrescreve a "
                                    "versão vigente — ela vira "
                                    "rollback e a tentativa fica "
                                    "na auditoria")
                            else:
                                problemas.append(
                                    f"{ctt}.{chave}: campo "
                                    "desconhecido (use permitido, "
                                    "exigir_motivo, "
                                    "manter_vigente_como_rollback)")
                    for campo_tt in ("permitido", "exigir_motivo"):
                        valor_tt = tt_cfg.get(campo_tt)
                        if valor_tt is not None and not isinstance(
                                valor_tt, bool):
                            problemas.append(
                                f"{ctt}.{campo_tt}: true ou false "
                                f"(veio {valor_tt!r})")
                    manter_tt = tt_cfg.get(
                        "manter_vigente_como_rollback")
                    if manter_tt is not None and manter_tt is not True:
                        problemas.append(
                            f"{ctt}.manter_vigente_como_rollback: "
                            "precisa ser true (veio "
                            f"{manter_tt!r}) — restaurar nunca "
                            "perde a vigente sem registro")
            if dias and not any(
                    isinstance(f, dict) and f.get("modo") == "acumular"
                    for f in (projeto.get("fontes") or {}).values()
                    if isinstance(projeto.get("fontes"), dict)):
                problemas.append(f"{crt}.bronze_acumulado_dias: nenhuma "
                                 "fonte em modo acumular — a limpeza "
                                 "não teria o que apagar (declare a "
                                 "fonte ou tire a retenção)")
    seguranca = projeto.get("seguranca")
    if seguranca is not None:
        cs = f"{base}.seguranca"
        if not isinstance(seguranca, dict):
            problemas.append(f"{cs}: precisa ser um mapa {{papeis: {{...}}}}")
        else:
            for chave in seguranca:
                if chave != "papeis":
                    problemas.append(f"{cs}.{chave}: campo desconhecido "
                                     "(use papeis)")
            papeis = seguranca.get("papeis")
            if not isinstance(papeis, dict) or not papeis:
                problemas.append(f"{cs}.papeis: declare pelo menos um papel "
                                 "{nome: {filtros: [...], colunas_ocultas: [...]}}")
                papeis = {}
            # modelo composto (rodada 96): tabela remota declarada
            # também é objeto do modelo no Power BI — papel precisa
            # poder ocultar/filtrar a remota e a medida de exemplo
            # dela; antes ela era "objeto inexistente" e a coluna
            # sensível da origem ficava visível para todo papel
            remotas_seg = {}
            chaves_remotas_seg = set()
            modelo_seg = projeto.get("modelo") \
                if isinstance(projeto.get("modelo"), dict) else {}
            for nome_rm, cfg_rm in (modelo_seg.get("remotas")
                                    or {}).items() \
                    if isinstance(modelo_seg.get("remotas"),
                                  dict) else []:
                if isinstance(cfg_rm, dict) and isinstance(
                        cfg_rm.get("colunas"), list):
                    remotas_seg[str(nome_rm)] = {
                        str(c) for c in cfg_rm["colunas"]}
                    for rel_rm in cfg_rm.get("relacionamentos") or []:
                        if isinstance(rel_rm, dict) and \
                                rel_rm.get("coluna_remota"):
                            chaves_remotas_seg.add(
                                (str(nome_rm),
                                 str(rel_rm["coluna_remota"])))
            publicadas = {**dim_cols, **fato_cols,
                          "dim_calendario": set(_CAMPOS_CALENDARIO),
                          **remotas_seg}
            dims_ligadas = set()
            for fato_cfg in fatos.values():
                if isinstance(fato_cfg, dict):
                    dims_ligadas |= set(_lista(fato_cfg.get("dimensoes")))
            vistos_papel = {}
            for nome_papel, papel in papeis.items():
                cp = f"{cs}.papeis.{nome_papel}"
                if not str(nome_papel).strip() or len(str(nome_papel)) > 100:
                    problemas.append(f"{cp}: nome de papel vazio ou longo demais")
                chave_caixa = str(nome_papel).casefold()
                if chave_caixa in vistos_papel:
                    problemas.append(f"{cp}: papel '{vistos_papel[chave_caixa]}' "
                                     "só difere na caixa — o Power BI trataria "
                                     "como o mesmo papel")
                vistos_papel[chave_caixa] = nome_papel
                if not isinstance(papel, dict):
                    problemas.append(f"{cp}: precisa ser um mapa "
                                     "(descricao, filtros, colunas_ocultas, "
                                     "objetos_ocultos)")
                    continue
                for chave in papel:
                    if chave in ("ols_dinamico",
                                 "colunas_ocultas_dinamicas", "dinamico",
                                 "medidas_ocultas_dinamicas"):
                        # OLS dinâmico/por pessoa não existe no Power
                        # BI: prometer coluna que some só para uma
                        # pessoa dentro do papel é vazamento anunciado
                        problemas.append(
                            f"{cp}.{chave}: OLS é por papel, não "
                            "dinâmico por pessoa — não existe coluna "
                            "que some só para uma pessoa dentro do "
                            "mesmo papel no Power BI; visão diferente "
                            "pede papel diferente (objetos_ocultos por "
                            "papel, atribua grupos) e linha diferente "
                            "pede filtros (RLS, inclusive dinamico)")
                    elif chave not in ("descricao", "filtros",
                                       "colunas_ocultas",
                                       "objetos_ocultos",
                                       "medidas_ocultas"):
                        problemas.append(f"{cp}.{chave}: campo desconhecido "
                                         "(use descricao, filtros, "
                                         "colunas_ocultas, objetos_ocultos, "
                                         "medidas_ocultas)")
                if papel.get("descricao") is not None and \
                        not isinstance(papel["descricao"], str):
                    problemas.append(f"{cp}.descricao: precisa ser texto")
                ocultas = papel.get("colunas_ocultas")
                if ocultas is not None and not isinstance(ocultas, list):
                    problemas.append(f"{cp}.colunas_ocultas: precisa ser uma "
                                     "lista ['tabela.coluna', ...]")
                    ocultas = []
                ocultas_pares = set()
                for oculta in ocultas or []:
                    texto = str(oculta)
                    tabela = next((t for t in sorted(publicadas, key=len,
                                                     reverse=True)
                                   if texto.startswith(t + ".")), None)
                    if tabela is None:
                        problemas.append(
                            f"{cp}.colunas_ocultas: '{texto}' não é "
                            "'tabela.coluna' de dimensão/fato publicado "
                            f"(tabelas: {sorted(publicadas)})")
                        continue
                    coluna = texto[len(tabela) + 1:]
                    if coluna not in publicadas[tabela]:
                        problemas.append(
                            f"{cp}.colunas_ocultas: '{coluna}' não está em "
                            f"'{tabela}' — ocultar coluna inexistente não "
                            "protege nada")
                        continue
                    if coluna.startswith("sk_") or coluna == "data" \
                            or (tabela, coluna) in chaves_remotas_seg:
                        problemas.append(
                            f"{cp}.colunas_ocultas: '{texto}' é chave de "
                            "relacionamento/data do modelo; ocultar quebra "
                            "a relação para este papel")
                    ocultas_pares.add((tabela, coluna))
                # OLS por papel: tabela inteira ou coluna oculta.
                # Objeto inexistente não protege nada; coluna dentro
                # de tabela já oculta é redundância que esconde erro
                objetos = papel.get("objetos_ocultos")
                if objetos is not None and not isinstance(objetos, list):
                    problemas.append(f"{cp}.objetos_ocultos: precisa ser "
                                     "uma lista ['tabela' ou "
                                     "'tabela.coluna', ...]")
                    objetos = []
                tabelas_ocultas = set()
                objetos_vistos = set()
                for objeto in objetos or []:
                    texto = str(objeto)
                    if texto in objetos_vistos:
                        problemas.append(
                            f"{cp}.objetos_ocultos: '{texto}' repetido")
                        continue
                    objetos_vistos.add(texto)
                    if texto in publicadas:
                        if texto == "dim_calendario":
                            problemas.append(
                                f"{cp}.objetos_ocultos: ocultar "
                                "'dim_calendario' inteira quebra as "
                                "medidas de tempo deste papel; oculte "
                                "colunas dela (dim_calendario.<coluna>) "
                                "se for o caso")
                        tabelas_ocultas.add(texto)
                        continue
                    tabela = next((t for t in sorted(publicadas, key=len,
                                                     reverse=True)
                                   if texto.startswith(t + ".")), None)
                    if tabela is None:
                        problemas.append(
                            f"{cp}.objetos_ocultos: '{texto}' não é "
                            "tabela publicada nem 'tabela.coluna' — "
                            "ocultar objeto inexistente não protege "
                            f"nada (tabelas: {sorted(publicadas)})")
                        continue
                    coluna = texto[len(tabela) + 1:]
                    if coluna not in publicadas[tabela]:
                        problemas.append(
                            f"{cp}.objetos_ocultos: '{coluna}' não "
                            f"está em '{tabela}' — ocultar coluna "
                            "inexistente não protege nada")
                        continue
                    if coluna.startswith("sk_") or coluna == "data" \
                            or (tabela, coluna) in chaves_remotas_seg:
                        problemas.append(
                            f"{cp}.objetos_ocultos: '{texto}' é chave "
                            "de relacionamento/data do modelo; ocultar "
                            "quebra a relação para este papel")
                    if (tabela, coluna) in ocultas_pares:
                        problemas.append(
                            f"{cp}.objetos_ocultos: '{texto}' já está "
                            "oculta em colunas_ocultas — declare uma "
                            "vez só")
                    ocultas_pares.add((tabela, coluna))
                for tabela_oculta in tabelas_ocultas:
                    redundantes = sorted(
                        f"{t}.{c}" for t, c in ocultas_pares
                        if t == tabela_oculta)
                    if redundantes:
                        problemas.append(
                            f"{cp}.objetos_ocultos: "
                            f"{', '.join(redundantes)} já está oculta "
                            f"porque a tabela '{tabela_oculta}' inteira "
                            "está oculta — tire a coluna ou a tabela")
                if tabelas_ocultas and \
                        tabelas_ocultas >= set(publicadas):
                    problemas.append(
                        f"{cp}.objetos_ocultos: o papel esconde todas "
                        "as tabelas publicadas e fica com nada "
                        "visível — provável erro de declaração")
                # segurança por medida: nome da medida oficial do
                # catálogo DAX que o papel não enxerga. Nome com
                # colchete/igual é referência DAX, não nome — e
                # repetida (mesmo só na caixa) esconde erro de digitação
                medidas_oc = papel.get("medidas_ocultas")
                if medidas_oc is not None:
                    if not isinstance(medidas_oc, list) or not medidas_oc \
                            or len(medidas_oc) > 50:
                        problemas.append(
                            f"{cp}.medidas_ocultas: lista de 1 a 50 "
                            "nomes de medida oficial do catálogo DAX "
                            "(ex.: ['Custo total'])")
                    else:
                        vistas_med = {}
                        for medida_oc in medidas_oc:
                            texto_med = str(medida_oc).strip()
                            if not texto_med or len(texto_med) > 120 \
                                    or any(c in texto_med
                                           for c in "[]="):
                                problemas.append(
                                    f"{cp}.medidas_ocultas: "
                                    f"{medida_oc!r} não é nome de "
                                    "medida (sem colchetes nem '='); "
                                    "copie o nome exato do dicionário "
                                    "DAX")
                                continue
                            chave_med = texto_med.casefold()
                            if chave_med in vistas_med:
                                problemas.append(
                                    f"{cp}.medidas_ocultas: "
                                    f"'{texto_med}' repetida — declare "
                                    "uma vez só")
                            vistas_med[chave_med] = texto_med
                filtros = papel.get("filtros")
                if filtros is not None and not isinstance(filtros, list):
                    problemas.append(f"{cp}.filtros: precisa ser uma lista "
                                     "de {tabela, coluna, valores|usuario}")
                    filtros = []
                for i, filtro in enumerate(filtros or []):
                    cf = f"{cp}.filtros[{i}]"
                    if not isinstance(filtro, dict):
                        problemas.append(f"{cf}: precisa ser "
                                         "{tabela, coluna, valores} ou "
                                         "{tabela, coluna, usuario: true}")
                        continue
                    for chave in filtro:
                        if chave not in ("tabela", "coluna", "valores",
                                         "usuario", "dinamico"):
                            problemas.append(f"{cf}.{chave}: campo desconhecido "
                                             "(use tabela, coluna, valores, "
                                             "usuario, dinamico)")
                    tabela, coluna = filtro.get("tabela"), filtro.get("coluna")
                    if tabela not in publicadas:
                        problemas.append(f"{cf}.tabela: '{tabela}' não é "
                                         "dimensão/fato publicado "
                                         f"(tabelas: {sorted(publicadas)})")
                    elif coluna not in publicadas[tabela]:
                        problemas.append(f"{cf}.coluna: '{coluna}' não está "
                                         f"em '{tabela}' — o filtro não "
                                         "restringiria nada")
                    elif tabela in dimensoes and dims_ligadas and \
                            tabela not in dims_ligadas:
                        problemas.append(
                            f"{cf}: '{tabela}' não está ligada a nenhum fato "
                            "(declare em modelo.fatos.<fato>.dimensoes), "
                            "então o filtro não se propaga e o papel veria tudo")
                    if (tabela, coluna) in ocultas_pares or \
                            tabela in tabelas_ocultas:
                        problemas.append(f"{cf}: '{tabela}.{coluna}' está "
                                         "oculta e filtrada no mesmo papel — "
                                         "contradição")
                    tem_valores = filtro.get("valores") is not None
                    tem_usuario = bool(filtro.get("usuario"))
                    tem_dinamico = filtro.get("dinamico") is not None
                    if sum((tem_valores, tem_usuario,
                            tem_dinamico)) != 1:
                        problemas.append(f"{cf}: declare 'valores', "
                                         "'usuario: true' OU 'dinamico' "
                                         "(mapa de acesso), só um dos "
                                         "três")
                    if tem_dinamico:
                        # RLS dinâmico declarado: mapa usuário/grupo ->
                        # valor numa tabela desconectada. Mapa ligado a
                        # fato, coluna mascarada (não casa com quem
                        # acessa) e sem_acesso: tudo (quem não está no
                        # mapa veria tudo) são o vazamento clássico
                        cd = f"{cf}.dinamico"
                        dinamico = filtro.get("dinamico")
                        if not isinstance(dinamico, dict) \
                                or not dinamico:
                            problemas.append(
                                f"{cd}: declare {{tabela_acesso, "
                                "coluna_identidade, coluna_valor, "
                                "identidade: usuario|grupo}}")
                            dinamico = {}
                        problemas += problemas_segredos(dinamico, cd)
                        for chave in dinamico:
                            if chave not in ("tabela_acesso",
                                             "coluna_identidade",
                                             "coluna_valor",
                                             "identidade", "sem_acesso"):
                                problemas.append(
                                    f"{cd}.{chave}: campo desconhecido "
                                    "(use tabela_acesso, "
                                    "coluna_identidade, coluna_valor, "
                                    "identidade, sem_acesso)")
                        acesso = dinamico.get("tabela_acesso")
                        if acesso in remotas_seg:
                            problemas.append(
                                f"{cd}.tabela_acesso: '{acesso}' é "
                                "tabela remota (DirectQuery) — o mapa "
                                "de acesso precisa estar publicado no "
                                "modelo local; mapa remoto consultaria "
                                "a origem a cada clique e a relação "
                                "limitada não garante o filtro")
                        col_id = dinamico.get("coluna_identidade")
                        col_valor = dinamico.get("coluna_valor")
                        if acesso not in publicadas:
                            problemas.append(
                                f"{cd}.tabela_acesso: '{acesso}' não é "
                                "dimensão/fato publicado (tabelas: "
                                f"{sorted(publicadas)}) — o mapa de "
                                "acesso precisa estar no modelo")
                        else:
                            if acesso == tabela:
                                problemas.append(
                                    f"{cd}.tabela_acesso: o mapa não "
                                    "pode ser a própria tabela "
                                    f"filtrada ('{tabela}') — o filtro "
                                    "se consultaria a si mesmo")
                            if acesso in remotas_seg:
                                pass  # já nomeado acima
                            elif acesso not in dimensoes:
                                problemas.append(
                                    f"{cd}.tabela_acesso: '{acesso}' "
                                    "não é dimensão; o mapa de acesso "
                                    "é uma dimensão desconectada "
                                    "(declare em modelo.dimensoes, sem "
                                    "ligar a nenhum fato)")
                            elif acesso in dims_ligadas:
                                problemas.append(
                                    f"{cd}.tabela_acesso: '{acesso}' "
                                    "está ligada a um fato — mapa de "
                                    "acesso ligado propaga filtro e "
                                    "esconde o próprio mapa; tire de "
                                    "modelo.fatos.<fato>.dimensoes")
                            for rotulo, col_acesso in (
                                    ("coluna_identidade", col_id),
                                    ("coluna_valor", col_valor)):
                                if col_acesso not in \
                                        publicadas[acesso]:
                                    problemas.append(
                                        f"{cd}.{rotulo}: "
                                        f"'{col_acesso}' não está em "
                                        f"'{acesso}' — o mapa não "
                                        "casaria com ninguém")
                                elif str(col_acesso).startswith("sk_"):
                                    problemas.append(
                                        f"{cd}.{rotulo}: "
                                        f"'{col_acesso}' é chave "
                                        "substituta do modelo, não "
                                        "identidade/valor de acesso")
                                elif col_acesso in mascarar:
                                    problemas.append(
                                        f"{cd}.{rotulo}: "
                                        f"'{col_acesso}' é coluna "
                                        "mascarada "
                                        "(privacidade.mascarar) — o "
                                        "valor publicado é o mascarado "
                                        "e nunca casa com quem acessa/"
                                        "com o valor real; tire do "
                                        "mascaramento ou do mapa")
                            if col_id is not None \
                                    and col_id == col_valor:
                                problemas.append(
                                    f"{cd}: coluna_identidade e "
                                    "coluna_valor são a mesma coluna "
                                    f"('{col_id}') — o mapa precisa "
                                    "de quem acessa E do valor "
                                    "liberado")
                        if coluna in mascarar:
                            problemas.append(
                                f"{cf}.coluna: '{coluna}' é coluna "
                                "mascarada (privacidade.mascarar) — o "
                                "RLS dinâmico compararia o valor "
                                "mascarado com o mapa e ninguém "
                                "veria as linhas certas")
                        identidade = dinamico.get("identidade",
                                                  "usuario")
                        if identidade not in ("usuario", "grupo"):
                            problemas.append(
                                f"{cd}.identidade: use usuario "
                                "(USERPRINCIPALNAME, quem está "
                                "logado) ou grupo (CUSTOMDATA, grupo "
                                f"passado pelo app embutido); veio "
                                f"{identidade!r}")
                        sem_acesso = dinamico.get("sem_acesso", "nada")
                        if sem_acesso != "nada":
                            problemas.append(
                                f"{cd}.sem_acesso: só 'nada' é "
                                "aceito (veio "
                                f"{sem_acesso!r}) — quem não está "
                                "no mapa ver tudo é o vazamento "
                                "clássico do RLS dinâmico; para "
                                "acesso total declare um papel "
                                "separado sem filtro")
                    if tem_valores:
                        valores = filtro["valores"]
                        if not isinstance(valores, list) or not valores:
                            problemas.append(f"{cf}.valores: lista não vazia "
                                             "de valores permitidos")
                        elif any(not isinstance(v, (str, int, float, bool))
                                 or isinstance(v, float)
                                 and not math.isfinite(v) for v in valores):
                            problemas.append(f"{cf}.valores: só texto, número "
                                             "finito ou true/false")
                        elif len({repr(v) for v in valores}) != len(valores):
                            problemas.append(f"{cf}.valores: valor repetido "
                                             f"{valores!r}")
                    if "usuario" in filtro and \
                            not isinstance(filtro["usuario"], bool):
                        problemas.append(f"{cf}.usuario: precisa ser true "
                                         "ou false")
    ml = projeto.get("ml") if isinstance(projeto.get("ml"), dict) else {}
    _typos(problemas, f"{base}.ml", ml, "ml")
    def _cols_de(nome):
        return fato_cols.get(nome) or cols.get(nome)
    for secao, campos in (("serie", ("data", "valor")), ("anomalias", ("data", "valor")),
                          ("segmentacao", ("cliente", "data", "valor")),
                          ("texto", ("coluna",)), ("monitoramento", ("previsto", "realizado"))):
        cfg = ml.get(secao) if isinstance(ml.get(secao), dict) else None
        if not cfg:
            continue
        disponiveis = _cols_de(cfg.get("tabela"))
        if cfg.get("tabela") and disponiveis is None:
            problemas.append(f"{base}.ml.{secao}.tabela: '{cfg['tabela']}' não é tabela nem fato declarado")
        elif disponiveis is not None:
            for campo in campos:
                if cfg.get(campo) and cfg[campo] not in disponiveis:
                    problemas.append(f"{base}.ml.{secao}.{campo}: '{cfg[campo]}' não está em "
                                     f"'{cfg.get('tabela')}'")
    classif = ml.get("classificacao") if isinstance(ml.get("classificacao"), dict) else {}
    if classif:
        disponiveis = _cols_de(classif.get("tabela")) if classif.get("tabela") else None
        if classif.get("tabela") and disponiveis is None:
            problemas.append(f"{base}.ml.classificacao.tabela: '{classif['tabela']}' não é tabela nem fato")
        elif disponiveis is not None and classif.get("alvo") and classif["alvo"] not in disponiveis:
            problemas.append(f"{base}.ml.classificacao.alvo: '{classif['alvo']}' não está em "
                             f"'{classif.get('tabela')}'")
        for campo in ("custo_fn", "custo_fp"):
            valor = classif.get(campo)
            if valor is not None and (not _eh_numero(valor) or not math.isfinite(valor) or valor < 0):
                problemas.append(f"{base}.ml.classificacao.{campo}: número >= 0 (veio {valor!r})")
        limiar = classif.get("limiar")
        if limiar is not None and (not _eh_numero(limiar) or not 0 <= limiar <= 1):
            problemas.append(f"{base}.ml.classificacao.limiar: número entre 0 e 1 (veio {limiar!r})")


def validar_projetos(projetos) -> list[str]:
    """Valida o conteúdo de config/projetos.yaml. Devolve lista de problemas."""
    problemas = []
    if not isinstance(projetos, dict) or not projetos:
        return ["projetos: precisa ser um mapa de projetos não vazio"]
    _checar_colisao_caixa(problemas, "projetos", projetos, "projetos")
    for nome, projeto in projetos.items():
        base = f"projetos.{nome}"
        _checar_segmento(problemas, base, nome, "nome de projeto")
        if not isinstance(projeto, dict):
            problemas.append(f"{base}: projeto precisa ser um mapa de configurações")
            continue
        _checar_pct(problemas, f"{base}.limite_quarentena_pct",
                    projeto.get("limite_quarentena_pct"))
        fontes = projeto.get("fontes") or {}
        if not isinstance(fontes, dict):
            problemas.append(f"{base}.fontes: precisa ser um mapa de fontes")
            fontes = {}
        for nf, fonte in fontes.items():
            cf = f"{base}.fontes.{nf}"
            _checar_segmento(problemas, cf, nf, "nome de fonte")
            if not isinstance(fonte, dict):
                problemas.append(f"{cf}: fonte precisa ser um mapa")
                continue
            if fonte.get("tipo") not in TIPOS_FONTE:
                problemas.append(f"{cf}.tipo: use um de {sorted(TIPOS_FONTE)} "
                                 f"(veio {fonte.get('tipo')!r})")
            if fonte.get("modo", "foto") not in MODOS_FONTE:
                problemas.append(f"{cf}.modo: use um de {sorted(MODOS_FONTE)}")
            if fonte.get("tipo") == "banco" and not (fonte.get("url") or fonte.get("conexao")):
                problemas.append(f"{cf}: fonte de banco precisa de 'url' ou 'conexao' (nome no .env)")
            if fonte.get("tipo") == "api" and not fonte.get("url"):
                problemas.append(f"{cf}.url: fonte de API precisa de 'url'")
            if fonte.get("tipo") == "nuvem":
                # arquivo na nuvem como Bronze: endereço do objeto, sem
                # credencial (ela vem só do ambiente do provedor)
                endereco = str(fonte.get("endereco") or "")
                if not endereco:
                    problemas.append(f"{cf}.endereco: fonte de nuvem precisa "
                                     "do endereço do arquivo, ex.: "
                                     "s3://bucket/pasta/vendas.csv")
                elif not endereco.startswith(
                        ("s3://", "abfss://", "abfs://", "az://")):
                    problemas.append(f"{cf}.endereco: use s3://bucket/"
                                     "pasta/arquivo.csv ou abfss://"
                                     "container@conta.dfs.core.windows."
                                     f"net/pasta/arquivo.csv (veio "
                                     f"{endereco!r})")
                else:
                    resto = endereco.split("://", 1)[1]
                    recipiente, _, chave = resto.partition("/")
                    padrao = fonte.get("padrao")
                    if not recipiente:
                        problemas.append(f"{cf}.endereco: falta o bucket/"
                                         "container no endereço")
                    elif padrao is not None or chave.endswith("/"):
                        # vários arquivos: prefixo + padrão de nomes; sem
                        # padrão não baixa o prefixo inteiro no escuro
                        if not chave.endswith("/"):
                            problemas.append(
                                f"{cf}.endereco: com 'padrao', o endereço "
                                "é o prefixo e termina em '/' (ex.: "
                                "s3://bucket/pasta/)")
                        if not isinstance(padrao, str) or not padrao.strip():
                            problemas.append(
                                f"{cf}.padrao: endereço de prefixo pede o "
                                "padrão de nomes (ex.: 'vendas_*.csv'); "
                                "sem padrão a esteira não baixa a pasta "
                                "inteira no escuro")
                        elif ".." in padrao.split("/") or \
                                padrao.startswith("/") or "\\" in padrao:
                            problemas.append(
                                f"{cf}.padrao: padrão não pode sair do "
                                f"prefixo ('..', '/' inicial ou '\\'): "
                                f"{padrao!r}")
                        else:
                            ext = padrao.rsplit(".", 1)[-1].lower() \
                                if "." in padrao.rsplit("/", 1)[-1] else ""
                            if ext and "*" not in ext and "?" not in ext \
                                    and f".{ext}" not in (
                                        ".xlsx", ".xlsm", ".xls", ".xltx",
                                        ".xltm", ".csv", ".tsv", ".parquet",
                                        ".json", ".jsonl", ".ndjson", ".zip"):
                                problemas.append(
                                    f"{cf}.padrao: extensão .{ext} não é "
                                    "lida pela esteira (.csv, .parquet, "
                                    ".xlsx, .json...)")
                        if fonte.get("sha256") is not None:
                            problemas.append(
                                f"{cf}.sha256: hash declarado é de UM "
                                "arquivo; com padrao/vários arquivos ele "
                                "não vale (seria ignorado em silêncio)")
                        if fonte.get("versao") is not None:
                            problemas.append(
                                f"{cf}.versao: versão declarada é de UM "
                                "objeto; com padrao/vários arquivos cada "
                                "objeto tem a sua versão (seria ignorada "
                                "em silêncio)")
                    elif not chave:
                        problemas.append(f"{cf}.endereco: falta o caminho "
                                         "do arquivo depois do bucket/"
                                         "container")
                    elif "." not in chave.rsplit("/", 1)[-1]:
                        problemas.append(f"{cf}.endereco: o arquivo precisa "
                                         "de extensão conhecida (.csv, "
                                         ".parquet, .xlsx, .json...) "
                                         "— ou termine em '/' e declare "
                                         "'padrao' para vários arquivos")
                    if "?" in endereco or "#" in endereco:
                        problemas.append(f"{cf}.endereco: endereço com "
                                         "query/fragmento não vai no YAML "
                                         "(link assinado expira e vaza "
                                         "credencial; a credencial vem do "
                                         "ambiente AWS_*/AZURE_*)")
                    if endereco.startswith("s3://") and "@" in resto:
                        problemas.append(f"{cf}.endereco: credencial não "
                                         "vai no endereço; ela vem do "
                                         "ambiente (AWS_*)")
                if fonte.get("sha256") is not None and not re.fullmatch(
                        r"[0-9a-fA-F]{64}", str(fonte["sha256"])):
                    problemas.append(f"{cf}.sha256: precisa ser o hash "
                                     "hexadecimal de 64 caracteres do "
                                     "arquivo esperado")
                # versão específica do bucket versionado: id do objeto,
                # nunca link assinado nem credencial
                versao_fonte = fonte.get("versao")
                if versao_fonte is not None and (
                        not isinstance(versao_fonte, str)
                        or not versao_fonte.strip()
                        or any(c in versao_fonte for c in " \t?#&=")):
                    problemas.append(
                        f"{cf}.versao: declare o id da versão do objeto "
                        "no bucket versionado (texto sem espaço/query; "
                        f"veio {versao_fonte!r}) — sem declaração vale a "
                        "versão atual")
                if fonte.get("criptografia") is not None:
                    _problemas_criptografia(
                        problemas, f"{cf}.criptografia",
                        fonte.get("criptografia"))
                if fonte.get("retencao_legal") is not None:
                    _problemas_retencao_legal(
                        problemas, f"{cf}.retencao_legal",
                        fonte.get("retencao_legal"))
                if fonte.get("arquivamento") is not None:
                    _problemas_arquivamento(
                        problemas, f"{cf}.arquivamento",
                        fonte.get("arquivamento"), "fonte")
                for campo in ("url", "consulta", "conexao", "token_env",
                              "paginacao", "graphql", "oauth"):
                    if fonte.get(campo) is not None:
                        problemas.append(f"{cf}.{campo}: campo de fonte "
                                         "api/banco não vale para fonte de "
                                         "nuvem (seria ignorado em silêncio)")
            elif fonte.get("endereco") is not None or \
                    fonte.get("sha256") is not None or \
                    fonte.get("padrao") is not None or \
                    fonte.get("versao") is not None or \
                    fonte.get("criptografia") is not None or \
                    fonte.get("retencao_legal") is not None or \
                    fonte.get("arquivamento") is not None:
                problemas.append(f"{cf}: 'endereco'/'sha256'/'padrao'/"
                                 "'versao'/'criptografia'/"
                                 "'retencao_legal'/'arquivamento' só "
                                 "valem para fonte tipo nuvem "
                                 "(seriam ignorados)")
            problemas += problemas_segredos(fonte, cf)
            for campo in ("conexao", "token_env"):
                if fonte.get(campo) and not _ENV.match(str(fonte[campo])):
                    problemas.append(f"{cf}.{campo}: precisa ser o NOME da variável no .env "
                                     "(maiúsculas), nunca a senha/URL com segredo")
            if fonte.get("tipo") == "banco":
                if not fonte.get("consulta"):
                    problemas.append(f"{cf}.consulta: fonte de banco precisa declarar a "
                                     "consulta de leitura (SELECT ...)")
                else:
                    from motor.fontes import problema_consulta
                    problema = problema_consulta(fonte["consulta"])
                    if problema:
                        problemas.append(f"{cf}.consulta: {problema}")
            for campo in ("timeout_segundos", "tentativas"):
                valor = fonte.get(campo)
                if valor is not None and (not _eh_numero(valor)
                                          or not math.isfinite(valor) or valor <= 0):
                    problemas.append(f"{cf}.{campo}: precisa ser número positivo "
                                     f"(veio {valor!r})")
            paginacao = fonte.get("paginacao")
            if paginacao is not None:
                if not isinstance(paginacao, dict):
                    problemas.append(f"{cf}.paginacao: precisa ser um mapa "
                                     "(parametro_pagina/campo_proxima/tamanho)")
                else:
                    conhecidos = {"parametro_pagina", "parametro_tamanho",
                                  "tamanho", "campo_proxima", "pagina_inicial",
                                  "maximo_paginas", "parametro_cursor",
                                  "campo_cursor", "campo_tem_proxima",
                                  "variavel_cursor", "variavel_tamanho"}
                    for chave in paginacao:
                        if chave not in conhecidos:
                            problemas.append(f"{cf}.paginacao.{chave}: campo "
                                             f"desconhecido (use {sorted(conhecidos)})")
                    for campo in ("tamanho", "pagina_inicial", "maximo_paginas"):
                        valor = paginacao.get(campo)
                        if valor is not None and (not isinstance(valor, int)
                                                  or isinstance(valor, bool)
                                                  or valor < 1):
                            problemas.append(f"{cf}.paginacao.{campo}: inteiro >= 1")
                    # cursor opaco: um modo só de paginação, senão um deles
                    # seria ignorado em silêncio e a extração truncaria
                    tem_cursor = bool(paginacao.get("campo_cursor"))
                    if paginacao.get("campo_tem_proxima") and not tem_cursor:
                        problemas.append(f"{cf}.paginacao.campo_tem_proxima: "
                                         "só vale com campo_cursor")
                    if tem_cursor:
                        destinos = [c for c in ("parametro_cursor",
                                                "variavel_cursor")
                                    if paginacao.get(c)]
                        if len(destinos) != 1:
                            problemas.append(
                                f"{cf}.paginacao: cursor precisa de UM destino "
                                "(parametro_cursor no REST ou variavel_cursor "
                                "no GraphQL)")
                        if paginacao.get("parametro_pagina") or \
                                paginacao.get("campo_proxima"):
                            problemas.append(
                                f"{cf}.paginacao: declare cursor OU "
                                "parametro_pagina/campo_proxima, não os dois")
                    elif paginacao.get("parametro_cursor") or \
                            paginacao.get("variavel_cursor"):
                        problemas.append(f"{cf}.paginacao.campo_cursor: "
                                         "obrigatório com cursor (caminho do "
                                         "cursor na resposta)")
            graphql = fonte.get("graphql")
            if graphql is not None:
                if fonte.get("tipo") != "api":
                    problemas.append(f"{cf}.graphql: só vale em fonte tipo api")
                if not isinstance(graphql, dict):
                    problemas.append(f"{cf}.graphql: precisa ser um mapa "
                                     "(consulta, variaveis, campo_no)")
                else:
                    conhecidos_gql = {"consulta", "variaveis", "campo_no",
                                      "limite_profundidade",
                                      "aceitar_erros_parciais"}
                    for chave in graphql:
                        if chave not in conhecidos_gql:
                            problemas.append(f"{cf}.graphql.{chave}: campo "
                                             f"desconhecido (use "
                                             f"{sorted(conhecidos_gql)})")
                    consulta = graphql.get("consulta")
                    if not isinstance(consulta, str) or not consulta.strip():
                        problemas.append(f"{cf}.graphql.consulta: obrigatória "
                                         "(a query GraphQL em texto)")
                    else:
                        from motor_lake.fontes_sistema import (
                            operacao_graphql, profundidade_graphql)
                        if operacao_graphql(consulta) != "query":
                            problemas.append(
                                f"{cf}.graphql.consulta: fonte é só leitura "
                                "(query); mutation/subscription não entram")
                        limite = graphql.get("limite_profundidade") or 15
                        if not isinstance(limite, int) \
                                or isinstance(limite, bool) \
                                or not 1 <= limite <= 50:
                            problemas.append(
                                f"{cf}.graphql.limite_profundidade: inteiro "
                                "entre 1 e 50")
                        elif profundidade_graphql(consulta) > limite:
                            problemas.append(
                                f"{cf}.graphql.consulta: profundidade "
                                f"{profundidade_graphql(consulta)} passa do "
                                f"limite {limite}")
                    if graphql.get("variaveis") is not None and \
                            not isinstance(graphql["variaveis"], dict):
                        problemas.append(f"{cf}.graphql.variaveis: precisa "
                                         "ser um mapa nome -> valor "
                                         "(segredo como {NOME_NO_ENV})")
                    if graphql.get("campo_no") is not None and \
                            not isinstance(graphql["campo_no"], str):
                        problemas.append(f"{cf}.graphql.campo_no: nome do "
                                         "campo do registro (ex.: node)")
                    if "aceitar_erros_parciais" in graphql and not isinstance(
                            graphql["aceitar_erros_parciais"], bool):
                        problemas.append(
                            f"{cf}.graphql.aceitar_erros_parciais: true ou false")
                    pag = fonte.get("paginacao") or {}
                    if isinstance(pag, dict) and pag.get("parametro_cursor"):
                        problemas.append(f"{cf}.paginacao.parametro_cursor: "
                                         "no GraphQL o cursor vai em "
                                         "variavel_cursor")
            elif isinstance(fonte.get("paginacao"), dict) and \
                    (fonte["paginacao"].get("variavel_cursor") or
                     fonte["paginacao"].get("variavel_tamanho")):
                problemas.append(f"{cf}.paginacao: variavel_cursor/"
                                 "variavel_tamanho só valem com graphql")
            oauth = fonte.get("oauth")
            if oauth is not None:
                if not isinstance(oauth, dict):
                    problemas.append(f"{cf}.oauth: precisa ser um mapa "
                                     "(url_token, client_id_env, client_secret_env)")
                else:
                    conhecidos_oauth = {"url_token", "client_id_env",
                                        "client_secret_env",
                                        "refresh_token_env", "escopo"}
                    for chave in oauth:
                        if chave not in conhecidos_oauth:
                            problemas.append(f"{cf}.oauth.{chave}: campo "
                                             f"desconhecido (use {sorted(conhecidos_oauth)})")
                    url_token = str(oauth.get("url_token") or "")
                    if not url_token.startswith(("https://", "http://127.0.0.1",
                                                 "http://localhost")):
                        problemas.append(f"{cf}.oauth.url_token: precisa ser "
                                         "https:// (o segredo trafega nela)")
                    for campo in ("client_id_env", "client_secret_env",
                                  "refresh_token_env"):
                        if oauth.get(campo) and not _ENV.match(str(oauth[campo])):
                            problemas.append(f"{cf}.oauth.{campo}: precisa ser o "
                                             "NOME da variável no .env (maiúsculas)")
                    for campo in ("client_id_env", "client_secret_env"):
                        if not oauth.get(campo):
                            problemas.append(f"{cf}.oauth.{campo}: campo obrigatório do OAuth")
                    if fonte.get("token_env"):
                        problemas.append(f"{cf}: declare token_env OU oauth, não os "
                                         "dois (um dos dois seria ignorado em silêncio)")
            chave_registro = fonte.get("chave_registro")
            if chave_registro is not None and not (
                    isinstance(chave_registro, str) and chave_registro.strip()
                    or isinstance(chave_registro, list) and chave_registro
                    and all(isinstance(c, str) and c.strip() for c in chave_registro)):
                problemas.append(f"{cf}.chave_registro: nome da coluna-chave do "
                                 "registro (ou lista de colunas) para deduplicar "
                                 "páginas sobrepostas")
            cabecalhos = fonte.get("cabecalhos")
            if cabecalhos is not None:
                if not isinstance(cabecalhos, dict):
                    problemas.append(f"{cf}.cabecalhos: precisa ser um mapa "
                                     "nome -> valor")
                else:
                    for chave, valor in cabecalhos.items():
                        if str(chave).lower() in ("authorization", "x-api-key") \
                                and not re.search(r"\{[A-Z][A-Z0-9_]*\}", str(valor)):
                            problemas.append(
                                f"{cf}.cabecalhos.{chave}: segredo não vai no YAML; "
                                "use {NOME_NO_ENV} ou token_env")
        ml = projeto.get("ml") or {}
        if not isinstance(ml, dict):
            problemas.append(f"{base}.ml: precisa ser um mapa")
        else:
            for secao, obrigatorios in {
                    "serie": ("tabela", "data", "valor"),
                    "classificacao": ("alvo",),
                    "segmentacao": ("tabela", "cliente", "data", "valor"),
                    "anomalias": ("tabela", "data", "valor"),
                    "texto": ("tabela", "coluna"),
                    "monitoramento": ("tabela", "previsto", "realizado")}.items():
                cfg_secao = ml.get(secao)
                if cfg_secao is None:
                    continue
                if not isinstance(cfg_secao, dict):
                    problemas.append(f"{base}.ml.{secao}: precisa ser um mapa")
                    continue
                for campo in obrigatorios:
                    if not cfg_secao.get(campo):
                        problemas.append(f"{base}.ml.{secao}.{campo}: obrigatório")
            serie_ml = ml.get("serie")
            for campo in ("horizonte", "periodo"):
                valor = serie_ml.get(campo) if isinstance(serie_ml, dict) else None
                if valor is not None and (not isinstance(valor, int) or isinstance(valor, bool) or valor < 1):
                    problemas.append(f"{base}.ml.serie.{campo}: inteiro >= 1")
        _validar_visualizacao_web(problemas, base, projeto)
        _validar_identidade(problemas, base, projeto)
        _validar_funcionalidades(problemas, base, projeto)
        tabelas = projeto.get("tabelas")
        if not isinstance(tabelas, dict) or not tabelas:
            problemas.append(f"{base}.tabelas: projeto precisa declarar pelo menos uma tabela")
            continue
        _checar_colisao_caixa(problemas, f"{base}.tabelas", tabelas, "tabelas")
        _checar_colisao_caixa(problemas, f"{base}.fontes", fontes, "fontes")
        for nt, tabela in tabelas.items():
            ct = f"{base}.tabelas.{nt}"
            _checar_segmento(problemas, ct, nt, "nome de tabela")
            if not isinstance(tabela, dict):
                problemas.append(f"{ct}: tabela precisa ser um mapa")
                continue
            if tabela.get("fonte") and tabela["fonte"] not in fontes:
                problemas.append(f"{ct}.fonte: fonte '{tabela['fonte']}' não declarada em fontes")
            if not tabela.get("fonte") and not tabela.get("arquivos"):
                problemas.append(f"{ct}: tabela precisa de 'arquivos' ou de 'fonte'")
            for padrao in _lista(tabela.get("arquivos")):
                texto_padrao = str(padrao)
                # Windows: '..\\' e 'C:\\' também saem da pasta (o glob
                # de lá trata barra invertida como separador)
                normalizado = texto_padrao.replace("\\", "/")
                if (normalizado.startswith(("/", "~"))
                        or re.match(r"^[A-Za-z]:", normalizado)
                        or ".." in normalizado.split("/")):
                    problemas.append(f"{ct}.arquivos: padrão {padrao!r} sai da pasta do "
                                     "projeto no Bronze; use só o nome/padrão do arquivo")
            if "remover_linha_total" in tabela and not isinstance(tabela["remover_linha_total"], bool):
                problemas.append(f"{ct}.remover_linha_total: precisa ser true ou false")
            if "lista" in tabela and not isinstance(tabela["lista"], str):
                problemas.append(f"{ct}.lista: precisa ser o caminho da lista no JSON (texto)")
            if "membro_zip" in tabela and (
                    not isinstance(tabela["membro_zip"], str)
                    or not tabela["membro_zip"].strip()):
                problemas.append(
                    f"{ct}.membro_zip: precisa ser o nome/padrão do membro "
                    "dentro do ZIP (ex.: '*DRE*.csv')")
            cab = tabela.get("cabecalho_linha", 1)
            if not isinstance(cab, int) or isinstance(cab, bool) or cab < 1:
                problemas.append(f"{ct}.cabecalho_linha: precisa ser inteiro >= 1 (veio {cab!r})")
            colunas = tabela.get("colunas")
            if not isinstance(colunas, dict) or not colunas:
                problemas.append(f"{ct}.colunas: tabela precisa declarar colunas")
                continue
            chave = _lista(tabela.get("chave"))
            if any(not isinstance(parte, str) for parte in chave):
                problemas.append(f"{ct}.chave: precisa ser o nome da coluna (ou lista de nomes)")
                chave = [parte for parte in chave if isinstance(parte, str)]
            if not chave:
                problemas.append(f"{ct}.chave: tabela precisa declarar a chave")
            for parte in chave:
                if parte not in colunas:
                    problemas.append(f"{ct}.chave: '{parte}' não está declarada em colunas")
            for nc, coluna in colunas.items():
                cc = f"{ct}.colunas.{nc}"
                _checar_nome_coluna(problemas, cc, nc)
                coluna = coluna or {}
                if not isinstance(coluna, dict):
                    problemas.append(f"{cc}: coluna precisa ser um mapa (ou vazia)")
                    continue
                if coluna.get("tipo", "texto") not in TIPOS_COLUNA:
                    problemas.append(f"{cc}.tipo: use um de {sorted(TIPOS_COLUNA)} "
                                     f"(veio {coluna.get('tipo')!r})")
                for campo in ("obrigatoria", "padronizar", "maiusculas"):
                    if campo in coluna and not isinstance(coluna[campo], bool):
                        problemas.append(f"{cc}.{campo}: precisa ser true ou false")
                minimo, maximo = coluna.get("minimo"), coluna.get("maximo")
                for campo, valor in (("minimo", minimo), ("maximo", maximo)):
                    if valor is not None and not _eh_numero(valor):
                        problemas.append(f"{cc}.{campo}: precisa ser número")
                if _eh_numero(minimo) and _eh_numero(maximo) and minimo > maximo:
                    problemas.append(f"{cc}: minimo maior que maximo")
                if "valores" in coluna and not isinstance(coluna["valores"], list):
                    problemas.append(f"{cc}.valores: precisa ser uma lista de valores permitidos")
                if coluna.get("fuso") is not None:
                    if coluna.get("tipo", "texto") != "data":
                        problemas.append(f"{cc}.fuso: só vale em coluna tipo data")
                    else:
                        try:
                            from zoneinfo import ZoneInfo
                            ZoneInfo(str(coluna["fuso"]))
                        except Exception:  # noqa: BLE001 - nome de fuso inválido
                            problemas.append(
                                f"{cc}.fuso: fuso desconhecido {coluna['fuso']!r} "
                                "(use nome IANA, ex.: America/Sao_Paulo)")
            for nd, derivada in _mapa(problemas, f"{ct}.derivadas",
                                      tabela.get("derivadas")).items():
                cd = f"{ct}.derivadas.{nd}"
                _checar_nome_coluna(problemas, cd, nd)
                if not isinstance(derivada, dict) or not derivada.get("coluna"):
                    problemas.append(f"{cd}: derivada precisa declarar 'coluna'")
                    continue
                if derivada["coluna"] not in colunas:
                    problemas.append(f"{cd}.coluna: '{derivada['coluna']}' não está em colunas")
                _checar_faixas(problemas, f"{cd}.faixas", derivada.get("faixas"))
        modelo = _mapa(problemas, f"{base}.modelo", projeto.get("modelo"))
        dimensoes = _mapa(problemas, f"{base}.modelo.dimensoes", modelo.get("dimensoes"))
        fatos = _mapa(problemas, f"{base}.modelo.fatos", modelo.get("fatos"))
        _checar_colisao_caixa(problemas, f"{base}.modelo.dimensoes",
                              dimensoes, "dimensões")
        _checar_colisao_caixa(problemas, f"{base}.modelo.fatos", fatos, "fatos")
        for nd, dim in dimensoes.items():
            cd = f"{base}.modelo.dimensoes.{nd}"
            _checar_segmento(problemas, cd, nd, "nome de dimensão")
            if not isinstance(dim, dict) or dim.get("tabela") not in tabelas:
                problemas.append(f"{cd}.tabela: precisa apontar para uma tabela declarada "
                                 f"(veio {(dim or {}).get('tabela')!r})")
                continue
            if not dim.get("chave"):
                problemas.append(f"{cd}.chave: dimensão precisa declarar a chave")
            enr = dim.get("enriquecer") or {}
            if enr and enr.get("tabela") not in tabelas:
                problemas.append(f"{cd}.enriquecer.tabela: precisa apontar para tabela declarada")
            if enr:
                _checar_pct(problemas, f"{cd}.enriquecer.limite_sem_par_pct",
                            enr.get("limite_sem_par_pct"))
        for nf, fato in fatos.items():
            cf = f"{base}.modelo.fatos.{nf}"
            _checar_segmento(problemas, cf, nf, "nome de fato")
            if not isinstance(fato, dict) or fato.get("tabela") not in tabelas:
                problemas.append(f"{cf}.tabela: precisa apontar para uma tabela declarada "
                                 f"(veio {(fato or {}).get('tabela')!r})")
                continue
            if not _lista(fato.get("grao")):
                problemas.append(f"{cf}.grao: fato precisa declarar o grão (o que é uma linha)")
            for dim in _lista(fato.get("dimensoes")):
                # nome de outro fato e entrada não-texto ganham a
                # mensagem específica (fato-fato/papel) no cruzado
                if isinstance(dim, str) and dim not in dimensoes \
                        and dim not in fatos:
                    problemas.append(f"{cf}.dimensoes: dimensão '{dim}' não declarada")
            _checar_pct(problemas, f"{cf}.limite_orfas_pct", fato.get("limite_orfas_pct"))
        for nr, relatorio in _mapa(problemas, f"{base}.relatorios",
                                   projeto.get("relatorios")).items():
            cr = f"{base}.relatorios.{nr}"
            _checar_segmento(problemas, cr, nr, "nome de relatório")
            if not isinstance(relatorio, dict):
                problemas.append(f"{cr}: relatório precisa ser um mapa")
                continue
            if relatorio.get("fato") and relatorio["fato"] not in fatos:
                problemas.append(f"{cr}.fato: fato '{relatorio['fato']}' não declarado no modelo")
            if relatorio.get("grafico") and relatorio["grafico"] not in GRAFICOS:
                problemas.append(f"{cr}.grafico: use um de {sorted(GRAFICOS)}")
            meta = relatorio.get("meta")
            if meta is not None:
                valor = meta.get("valor") if isinstance(meta, dict) else None
                if not isinstance(meta, dict) or not _eh_numero(valor) \
                        or not math.isfinite(valor):
                    problemas.append(
                        f"{cr}.meta: declare {{medida, valor, rotulo}} com "
                        f"valor numérico finito (meta do painel nunca é inventada)")
            for nm, medida in _mapa(problemas, f"{cr}.medidas",
                                    relatorio.get("medidas")).items():
                if isinstance(medida, dict):
                    agregacoes = [k for k in medida if k in AGREGACOES]
                    if not agregacoes:
                        problemas.append(f"{cr}.medidas.{nm}: declare a agregação "
                                         f"(uma de {sorted(AGREGACOES)})")
                    if medida.get("formato") and medida["formato"] not in FORMATOS:
                        problemas.append(f"{cr}.medidas.{nm}.formato: use um de {sorted(FORMATOS)}")
        zonas = _mapa(problemas, f"{base}.zonas", projeto.get("zonas"))
        if zonas:
            if not zonas.get("medida"):
                problemas.append(f"{base}.zonas.medida: zonas precisam declarar a medida")
            _checar_faixas(problemas, f"{base}.zonas.faixas", zonas.get("faixas"))
        privacidade = projeto.get("privacidade") or {}
        if privacidade:
            if not isinstance(privacidade, dict):
                problemas.append(f"{base}.privacidade: precisa ser um mapa")
            else:
                if "mascarar_automatico" in privacidade and \
                        not isinstance(privacidade["mascarar_automatico"], bool):
                    problemas.append(f"{base}.privacidade.mascarar_automatico: true ou false")
                if "mascarar" in privacidade and not isinstance(privacidade["mascarar"], list):
                    problemas.append(f"{base}.privacidade.mascarar: precisa ser lista de colunas")
                if "nao_mascarar" in privacidade and \
                        not isinstance(privacidade["nao_mascarar"], list):
                    problemas.append(f"{base}.privacidade.nao_mascarar: precisa ser lista de colunas")
        eventos = projeto.get("eventos")
        if eventos is not None and not isinstance(eventos, (str, list, dict)):
            problemas.append(f"{base}.eventos: precisa ser caminho, lista ou mapa de herança")
        if isinstance(eventos, dict):
            for campo in ("remover", "eventos"):
                if campo in eventos and not isinstance(eventos[campo], list):
                    problemas.append(f"{base}.eventos.{campo}: precisa ser uma lista")
        analise = _mapa(problemas, f"{base}.analise", projeto.get("analise"))
        for fonte_metas in (projeto.get("metas"), analise.get("metas")):
            for alvo, valor in _mapa(problemas, f"{base}.metas", fonte_metas).items():
                numero = valor.get("valor") if isinstance(valor, dict) else valor
                if not _eh_numero(numero) or not math.isfinite(numero) or numero < 0:
                    problemas.append(f"{base}.metas.{alvo}: meta precisa ser número "
                                     f"finito maior ou igual a zero (veio {numero!r})")
        for secao in ("razoes", "condicoes", "fluxo", "personas", "dax", "decisao"):
            _mapa(problemas, f"{base}.analise.{secao}", analise.get(secao))
        dax_cfg = analise.get("dax") if isinstance(analise.get("dax"), dict) else {}
        limite_rank = dax_cfg.get("limite_rankings_por_fato")
        if limite_rank is not None and (not isinstance(limite_rank, int)
                                        or isinstance(limite_rank, bool)
                                        or limite_rank < 0):
            problemas.append(f"{base}.analise.dax.limite_rankings_por_fato: inteiro "
                             f"maior ou igual a zero (veio {limite_rank!r})")
        # derivadas são colunas reais do silver: regra sobre faixa_nota
        # é válida, não fantasma
        tabelas_conhecidas = {
            nt: (list((t or {}).get("colunas") or {})
                 + list((t or {}).get("derivadas") or {}))
            if isinstance(t, dict) else []
            for nt, t in tabelas.items()}
        _validar_regras(problemas, f"{base}.regras", projeto.get("regras"),
                        tabelas_conhecidas)
        for nt, tabela in tabelas.items():
            if isinstance(tabela, dict) and tabela.get("regras"):
                regras_tab = [dict(r, tabela=nt) if isinstance(r, dict) else r
                              for r in tabela["regras"]] \
                    if isinstance(tabela["regras"], list) else tabela["regras"]
                _validar_regras(problemas, f"{base}.tabelas.{nt}.regras",
                                regras_tab, tabelas_conhecidas)
        _validar_cruzado(problemas, base, projeto, tabelas, fontes)
    return problemas


def validar_bancos(bancos) -> list[str]:
    """Valida o conteúdo de config/bancos.yaml (mapa já extraído de 'bancos')."""
    problemas = []
    if not isinstance(bancos, dict) or not bancos:
        return ["bancos: precisa ser um mapa de bancos não vazio"]
    for nome, banco in bancos.items():
        base = f"bancos.{nome}"
        _checar_segmento(problemas, base, nome, "nome de banco")
        if not isinstance(banco, dict):
            problemas.append(f"{base}: banco precisa ser um mapa de configurações")
            continue
        problemas += problemas_segredos(banco, base)
        _typos(problemas, base, banco, "banco")
        _validar_visualizacao_web(problemas, base, banco)
        _validar_identidade(problemas, base, banco)
        if banco.get("schema_silver") and banco.get("schema_silver") == banco.get("schema_gold"):
            problemas.append(f"{base}: schema_silver e schema_gold iguais ({banco['schema_silver']!r}) "
                             "misturariam a camada tratada com a publicada")
        if banco.get("schema_origem") and banco["schema_origem"] in (
                banco.get("schema_silver"), banco.get("schema_gold")):
            problemas.append(f"{base}: schema_origem não pode ser o mesmo da Silver/Gold "
                             "(a esteira escreveria por cima da origem)")
        for campo in ("conexao_origem_env", "conexao_destino_env", "conexao_env"):
            if banco.get(campo) and not _ENV.match(str(banco[campo])):
                problemas.append(f"{base}.{campo}: precisa ser o NOME da variável no .env "
                                 "(maiúsculas), nunca a URL com senha")
        if banco.get("conexao_origem_env") and \
                banco.get("conexao_origem_env") == banco.get("conexao_destino_env"):
            problemas.append(f"{base}: origem e destino não podem usar a mesma variável de conexão")
        for campo in ("schema_origem", "schema_silver", "schema_gold"):
            if banco.get(campo) and not _IDENT.match(str(banco[campo])):
                problemas.append(f"{base}.{campo}: identificador SQL inválido {banco[campo]!r}")
        # O staging é '<schema>_stg_<carimbo+pid>' (32 caracteres de sufixo) e
        # o PostgreSQL corta identificador em 63 SEM avisar: schema silver/gold
        # com mais de 31 caracteres faria duas rodadas colidirem no mesmo
        # staging truncado (o pid, que separa as rodadas, é o que cai fora).
        for campo in ("schema_silver", "schema_gold"):
            if banco.get(campo) and len(str(banco[campo])) > 31:
                problemas.append(
                    f"{base}.{campo}: nome longo demais ({len(str(banco[campo]))} caracteres; "
                    "máximo 31 para o schema de staging caber nos 63 do PostgreSQL "
                    "sem truncamento silencioso)")
        if banco.get("modelo_analitico", "auto") not in MODELOS_ANALITICOS:
            problemas.append(f"{base}.modelo_analitico: use um de {sorted(MODELOS_ANALITICOS)}")
        tabelas = banco.get("tabelas") or []
        if tabelas and not (isinstance(tabelas, list)
                            and all(isinstance(t, str) and _IDENT.match(t) for t in tabelas)):
            problemas.append(f"{base}.tabelas: precisa ser lista de nomes de tabela válidos")
        for campo in ("particionar_fato_acima_de", "tamanho_lote_extracao",
                      "limite_amostra_relatorio", "limite_detalhes_governanca",
                      "quarentena_max_linhas_iqr", "max_colunas_iqr_por_tabela",
                      "quarentena_fator_iqr"):
            valor = banco.get(campo)
            if valor is not None and (not _eh_numero(valor) or not math.isfinite(valor) or valor <= 0):
                problemas.append(f"{base}.{campo}: precisa ser número positivo (veio {valor!r})")
        regras = banco.get("regras_tabelas") or {}
        if not isinstance(regras, dict):
            problemas.append(f"{base}.regras_tabelas: precisa ser um mapa por tabela")
            regras = {}
        for nt, regra in regras.items():
            ct = f"{base}.regras_tabelas.{nt}"
            if tabelas and nt not in tabelas:
                problemas.append(f"{ct}: tabela fora do escopo declarado em 'tabelas'")
            if not isinstance(regra, dict):
                problemas.append(f"{ct}: regra precisa ser um mapa")
                continue
            if regra.get("papel") and regra["papel"] not in PAPEIS_TABELA_SQL:
                problemas.append(f"{ct}.papel: use um de {sorted(PAPEIS_TABELA_SQL)}")
            colunas = regra.get("colunas") or {}
            if colunas and not isinstance(colunas, dict):
                problemas.append(f"{ct}.colunas: precisa ser um mapa por coluna")
                colunas = {}
            for campo in ("obrigatorias", "positivas"):
                for coluna in _lista(regra.get(campo)):
                    if colunas and coluna not in colunas:
                        problemas.append(f"{ct}.{campo}: coluna '{coluna}' não declarada em colunas")
        tabelas_banco = {t: [] for t in tabelas} or None
        _validar_regras(problemas, f"{base}.regras", banco.get("regras"), tabelas_banco)
        for nt, regra in regras.items():
            if isinstance(regra, dict) and regra.get("regras"):
                regras_tab = [dict(r, tabela=nt) if isinstance(r, dict) else r
                              for r in regra["regras"]] \
                    if isinstance(regra["regras"], list) else regra["regras"]
                _validar_regras(problemas, f"{base}.regras_tabelas.{nt}.regras",
                                regras_tab, tabelas_banco)
        relacionamentos = banco.get("relacionamentos") or []
        if not isinstance(relacionamentos, list):
            problemas.append(f"{base}.relacionamentos: precisa ser uma lista")
            relacionamentos = []
        for i, rel in enumerate(relacionamentos):
            cr = f"{base}.relacionamentos[{i}]"
            if not isinstance(rel, dict):
                problemas.append(f"{cr}: relacionamento precisa ser um mapa")
                continue
            for campo in ("tabela_origem", "coluna_origem", "tabela_destino", "coluna_destino"):
                if not rel.get(campo):
                    problemas.append(f"{cr}.{campo}: campo obrigatório do relacionamento")
            for campo in ("tabela_origem", "tabela_destino"):
                if tabelas and rel.get(campo) and rel[campo] not in tabelas:
                    problemas.append(f"{cr}.{campo}: tabela '{rel[campo]}' fora do escopo declarado")
            if (rel.get("tabela_origem") and rel.get("tabela_origem") == rel.get("tabela_destino")
                    and rel.get("coluna_origem") == rel.get("coluna_destino")):
                problemas.append(f"{cr}: relacionamento da tabela/coluna com ela mesma não liga nada")
    return problemas


def validar_eventos(eventos) -> list[str]:
    """Valida a lista de eventos (regras/eventos.yaml ou lista inline do projeto)."""
    if eventos is None:
        return []
    if not isinstance(eventos, list):
        return ["eventos: precisa ser uma lista de eventos"]
    # A validação detalhada de cada regra mora no motor de eventos.
    from transformacao.eventos import verificar
    return [f"eventos.{p}" if not p.startswith("evento") else f"eventos: {p}"
            for p in verificar(eventos)]


def garantir(origem, problemas):
    """Levanta ConfiguracaoInvalida se houver problema; senão devolve None."""
    if problemas:
        raise ConfiguracaoInvalida(origem, problemas)
