"""Extração das fontes de sistema declaradas no projeto (banco, API, nuvem).

A configuração sempre prometeu: ``fontes: {nome: {tipo: api|banco|nuvem}}``
e a tabela lê com ``fonte: <nome>`` — "a esteira busca sozinha e grava a
foto em bronze/<projeto>/<fonte>/". O buscador, porém, não existia:
projeto só de fonte caía em "sem planilhas" e projeto misto lia a foto
velha (ou nada) em silêncio. Este módulo é o buscador.

Contrato:
- roda no começo da rodada, sob a trava do projeto, antes da leitura;
- ``modo: foto`` (padrão): só a extração mais recente vale — arquivo
  ``<fonte>.json`` trocado atomicamente, e só depois de a extração nova
  terminar inteira (falha no meio preserva a foto anterior);
- ``modo: acumular``: cada extração vira ``<fonte>_<carimbo>.json`` e
  todas valem (conteúdo idêntico é deduplicado pela leitura do Bronze);
- segredo nunca no YAML: token por ``token_env``, cabeçalho com
  ``{NOME_NO_ENV}``, conexão de banco por ``conexao`` (nome no .env com a
  URL, ou prefixo PG -> PG_HOST/PG_PORT/PG_DB/PG_USER/PG_PASSWORD);
- API: paginação por ``campo_proxima`` (caminho no JSON), cabeçalho
  ``Link: rel="next"``, ``parametro_pagina`` ou cursor opaco
  (``parametro_cursor`` + ``campo_cursor`` [+ ``campo_tem_proxima``]);
  GraphQL declarado (``graphql: {consulta, variaveis, campo_no}``) vai
  por POST, só ``query`` (mutation/subscription recusadas), com limite
  de profundidade e erro parcial recusado por padrão — publicar metade
  em silêncio é pior que parar nomeando o erro; retry com espera em
  429/5xx/timeout (respeita ``Retry-After``); autenticação só vai para o
  mesmo host do endereço declarado;
- banco: consulta declarada somente-leitura (mesma trava da fonte SQL),
  transação READ ONLY onde o servidor impõe, leitura em lotes;
- nuvem: ``{tipo: nuvem, endereco: s3://bucket/pasta/vendas.csv}`` (ou
  ``abfss://container@conta.dfs.core.windows.net/...``) baixa o arquivo
  para o Bronze preservando a extensão; credencial só pelo ambiente do
  provedor (AWS_*/AZURE_*), nunca no YAML nem no endereço. Tamanho é
  conferido objeto a objeto (download parcial tenta de novo e, se
  persistir, a foto anterior continua valendo), ``sha256`` declarado
  confere o conteúdo, arquivo vazio/corrompido para a extensão declarada
  não substitui a foto boa, e conteúdo idêntico ao já baixado não grava
  de novo (versão antiga igual não vira duplicada no acumular).
  Vários arquivos: ``endereco`` de prefixo (termina em ``/``) +
  ``padrao: "vendas_*.csv"`` baixa todos os objetos que casam, em ordem
  de nome (determinística), preservando subpastas (partição Hive vale);
  o conjunto só troca inteiro — um arquivo parcial/corrompido mantém a
  foto anterior completa, nunca metade nova metade velha. No ``foto``,
  arquivo que sumiu da origem some do Bronze e arquivo novo entra; no
  ``acumular`` o histórico fica e conteúdo idêntico não duplica
  (duplicada de linha entre arquivos é a chave declarada da tabela que
  resolve, como em qualquer Bronze com vários arquivos).
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import date, datetime, time as hora, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path
from uuid import UUID

LIMITE_RESPOSTA_BYTES = 200 * 1024 * 1024
STATUS_RETRY = {408, 425, 429, 500, 502, 503, 504}


class ErroFonteSistema(Exception):
    """Fonte de sistema não pôde ser extraída (mensagem para o usuário)."""


def _env(nome: str, raiz_projeto: Path) -> str | None:
    valor = os.getenv(nome)
    if valor:
        return valor
    try:
        from dotenv import dotenv_values
        return dotenv_values(Path(raiz_projeto) / ".env").get(nome) or None
    except ImportError:
        return None


def _resumo(texto, limite=200) -> str:
    limpo = "".join(c if c.isprintable() else "�" for c in str(texto))
    limpo = " ".join(limpo.split())
    return limpo[:limite] + ("…" if len(limpo) > limite else "")


# =========================================================================
# API HTTP
# =========================================================================

class _RedirecionamentoSeguro(urllib.request.HTTPRedirectHandler):
    """Segue redirecionamento, mas não leva a autenticação para outro host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        novo = super().redirect_request(req, fp, code, msg, headers, newurl)
        if novo is None:
            return novo
        origem = urllib.parse.urlsplit(req.full_url)
        destino = urllib.parse.urlsplit(newurl)
        if destino.netloc != origem.netloc or (
                origem.scheme == "https" and destino.scheme == "http"):
            for cabecalho in list(novo.headers):
                nome = cabecalho.casefold()
                if any(x in nome for x in ("auth", "token", "key",
                                           "secret", "cookie", "senha")):
                    novo.remove_header(cabecalho)
        return novo


_ENV_PROIBIDAS = ("AWS_", "AZURE_", "GOOGLE_", "GCP_", "GITHUB_",
                  "OPENAI_", "ANTHROPIC_", "DATABASE_", "PGPASSWORD",
                  "MYSQL_PWD", "SSH_", "HOME", "PATH")


def _env_permitida(nome_fonte, variavel):
    """Fonte não lê qualquer variável do ambiente: credencial de nuvem/
    sistema nunca vira cabeçalho para URL declarada."""
    if variavel.startswith(_ENV_PROIBIDAS) or variavel in _ENV_PROIBIDAS:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': variável {variavel} é credencial de "
            "sistema/nuvem e não pode ser enviada para a API; declare "
            "uma variável própria da fonte no .env")


def _cabecalhos(nome_fonte: str, fonte: dict, raiz_projeto: Path) -> dict:
    cabecalhos = {"Accept": "application/json", "Accept-Encoding": "gzip",
                  "User-Agent": "Dados-Plataforma (esteira de dados)"}
    for chave, valor in (fonte.get("cabecalhos") or {}).items():
        texto = str(valor)
        for variavel in re.findall(r"\{([A-Z][A-Z0-9_]*)\}", texto):
            _env_permitida(nome_fonte, variavel)
            segredo = _env(variavel, raiz_projeto)
            if not segredo:
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': cabeçalho '{chave}' pede a variável "
                    f"{variavel} no .env, que não está definida")
            texto = texto.replace("{" + variavel + "}", segredo)
        cabecalhos[str(chave)] = texto
    token_env = fonte.get("token_env")
    if token_env:
        _env_permitida(nome_fonte, str(token_env))
        token = _env(str(token_env), raiz_projeto)
        if not token:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': token_env '{token_env}' não está "
                "definido no .env (o token nunca vai no YAML)")
        cabecalhos.setdefault("Authorization", f"Bearer {token}")
    return cabecalhos


class _OAuth:
    """Token OAuth2 (client_credentials ou refresh_token) com renovação.

    Token estático (``token_env``) expira no meio de uma paginação longa e
    a extração inteira morria. Aqui o token é buscado no ``url_token``
    declarado, renovado antes de expirar (``expires_in`` com margem) e
    renovado na hora se a API responder 401 no meio das páginas. Segredo
    só pelo .env e nunca aparece em mensagem de erro.
    """

    def __init__(self, nome_fonte: str, oauth: dict, raiz_projeto: Path,
                 timeout: float):
        self.nome = nome_fonte
        self.url_token = str(oauth["url_token"])
        self.timeout = timeout
        self.escopo = oauth.get("escopo")
        self._client_id = self._segredo(oauth, "client_id_env", raiz_projeto)
        self._client_secret = self._segredo(oauth, "client_secret_env", raiz_projeto)
        self._refresh = None
        if oauth.get("refresh_token_env"):
            self._refresh = self._segredo(oauth, "refresh_token_env", raiz_projeto)
        self._token = None
        self._expira_em = 0.0
        self.renovacoes = 0
        self.refresh_rotacionado = False

    def _segredo(self, oauth, campo, raiz_projeto):
        variavel = str(oauth.get(campo) or "")
        valor = _env(variavel, raiz_projeto) if variavel else None
        if not valor:
            raise ErroFonteSistema(
                f"fonte '{self.nome}': oauth.{campo} '{variavel}' não está "
                "definido no .env (segredo nunca vai no YAML)")
        return valor

    @property
    def vencido(self) -> bool:
        return not self._token or time.monotonic() >= self._expira_em

    def cabecalho(self) -> str:
        if self.vencido:
            self.renovar()
        return f"Bearer {self._token}"

    def renovar(self) -> None:
        dados = {"grant_type": "refresh_token" if self._refresh
                 else "client_credentials"}
        if self._refresh:
            dados["refresh_token"] = self._refresh
        if self.escopo:
            dados["scope"] = str(self.escopo)
        basico = base64.b64encode(
            f"{self._client_id}:{self._client_secret}".encode()).decode()
        pedido = urllib.request.Request(
            self.url_token,
            data=urllib.parse.urlencode(dados).encode(),
            headers={"Authorization": f"Basic {basico}",
                     "Content-Type": "application/x-www-form-urlencoded",
                     "Accept": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(pedido, timeout=self.timeout) as resposta:
                corpo = json.loads(resposta.read().decode("utf-8-sig"))
        except Exception as erro:  # noqa: BLE001 - vira mensagem do usuário
            codigo = getattr(erro, "code", None)
            raise ErroFonteSistema(
                f"fonte '{self.nome}': não consegui obter/renovar o token "
                f"OAuth em {self.url_token}"
                + (f" (HTTP {codigo})" if codigo else
                   f" ({_resumo(getattr(erro, 'reason', erro), 120)})")
                + ". Confira oauth no YAML e as variáveis no .env.") from erro
        token = corpo.get("access_token") if isinstance(corpo, dict) else None
        if not token:
            raise ErroFonteSistema(
                f"fonte '{self.nome}': o servidor de token respondeu sem "
                "access_token; confira oauth.url_token e o grant declarado")
        self._token = str(token)
        try:
            validade = float(corpo.get("expires_in") or 3600)
        except (TypeError, ValueError):
            validade = 3600.0
        # margem: renova antes de vencer no meio da próxima página
        self._expira_em = time.monotonic() + max(1.0, validade - 30.0)
        novo_refresh = corpo.get("refresh_token")
        if novo_refresh and novo_refresh != self._refresh:
            # rotação: vale nesta rodada; o .env continua com o antigo,
            # então a próxima rodada pode precisar do novo valor
            self._refresh = str(novo_refresh)
            self.refresh_rotacionado = True
        self.renovacoes += 1


def _descomprimir_com_teto(corpo: bytes, codificacao: str) -> bytes:
    descompressor = zlib.decompressobj(
        16 + zlib.MAX_WBITS if codificacao == "gzip" else zlib.MAX_WBITS)
    saida = descompressor.decompress(corpo, LIMITE_RESPOSTA_BYTES + 1)
    return saida


def _buscar_pagina(nome_fonte: str, url: str, cabecalhos: dict,
                   timeout: float, tentativas: int,
                   oauth: _OAuth | None = None,
                   corpo_pedido: dict | None = None) -> tuple[object, dict]:
    """GET (ou POST JSON, no GraphQL) com retry em erro transitório;
    devolve (JSON, cabeçalhos). POST aqui só carrega ``query`` GraphQL
    (mutation é recusada na validação), então repetir é seguro."""
    abridor = urllib.request.build_opener(_RedirecionamentoSeguro)
    ultimo_erro = None
    tentativa = 0
    renovou_no_401 = False
    while tentativa < tentativas:
        tentativa += 1
        if oauth is not None:
            cabecalhos["Authorization"] = oauth.cabecalho()
        if corpo_pedido is not None:
            pedido = urllib.request.Request(
                url, data=json.dumps(corpo_pedido).encode("utf-8"),
                headers={**cabecalhos, "Content-Type": "application/json"},
                method="POST")
        else:
            pedido = urllib.request.Request(url, headers=cabecalhos, method="GET")
        try:
            with abridor.open(pedido, timeout=timeout) as resposta:
                corpo = resposta.read(LIMITE_RESPOSTA_BYTES + 1)
                esperado = resposta.headers.get("Content-Length")
                if esperado and esperado.isdigit() \
                        and len(corpo) < int(esperado) <= LIMITE_RESPOSTA_BYTES:
                    # conexão caiu no meio: resposta parcial é transitória,
                    # não "JSON inválido" — tenta de novo
                    raise ConnectionError(
                        f"resposta parcial ({len(corpo)} de {esperado} bytes)")
                if len(corpo) > LIMITE_RESPOSTA_BYTES:
                    raise ErroFonteSistema(
                        f"fonte '{nome_fonte}': resposta maior que "
                        f"{LIMITE_RESPOSTA_BYTES // (1024 * 1024)} MB numa página; "
                        "declare paginação (paginacao.parametro_pagina ou "
                        "campo_proxima) para buscar em partes")
                codificacao = (resposta.headers.get("Content-Encoding") or "").lower()
                try:
                    if codificacao == "gzip":
                        # teto na descompressão: gzip bomb não estoura RAM
                        corpo = _descomprimir_com_teto(corpo, "gzip")
                    elif codificacao == "deflate":
                        corpo = _descomprimir_com_teto(corpo, "deflate")
                    if len(corpo) > LIMITE_RESPOSTA_BYTES:
                        raise ErroFonteSistema(
                            f"fonte '{nome_fonte}': resposta descomprimida "
                            "passa do teto por página; declare paginação")
                except (OSError, EOFError, zlib.error) as erro:
                    raise ConnectionError(
                        f"corpo {codificacao} corrompido ({_resumo(erro, 80)})") from erro
                cabecalhos_resp = {k.lower(): v for k, v in resposta.headers.items()}
                charset = resposta.headers.get_content_charset() or "utf-8-sig"
            try:
                return json.loads(corpo.decode(charset)), cabecalhos_resp
            except (UnicodeDecodeError, LookupError, json.JSONDecodeError) as erro:
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': a resposta de {url} não é JSON "
                    f"válido ({_resumo(erro, 120)}). Confira o endereço — "
                    "página de erro/login em HTML cai aqui.") from erro
        except urllib.error.HTTPError as erro:
            detalhe = ""
            try:
                detalhe = _resumo(erro.read(500).decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001 - detalhe é enfeite do erro
                pass
            # token expirou no meio da paginação: renova UMA vez e repete
            # a mesma página, sem gastar tentativa nem perder as anteriores
            if erro.code == 401 and oauth is not None and not renovou_no_401:
                renovou_no_401 = True
                oauth.renovar()
                tentativa -= 1
                continue
            ultimo_erro = ErroFonteSistema(
                f"fonte '{nome_fonte}': a API respondeu HTTP {erro.code} "
                f"em {url}" + (f" — {detalhe}" if detalhe else "")
                + (" (autenticação recusada: confira o token no .env)"
                   if erro.code in (401, 403) else ""))
            if erro.code not in STATUS_RETRY or tentativa == tentativas:
                raise ultimo_erro from erro
            espera = _espera_retry(erro.headers, tentativa)
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.HTTPException) as erro:
            ultimo_erro = ErroFonteSistema(
                f"fonte '{nome_fonte}': não consegui falar com {url} "
                f"({_resumo(getattr(erro, 'reason', erro), 160)}). Confira "
                "endereço, rede e se o serviço está no ar.")
            if tentativa == tentativas:
                raise ultimo_erro from erro
            espera = min(0.5 * 2 ** (tentativa - 1), 8.0)
        time.sleep(espera)
    raise ultimo_erro  # pragma: no cover - o laço sempre sai por return/raise


def _espera_retry(cabecalhos, tentativa: int) -> float:
    """Retry-After em segundos OU data HTTP (as duas formas do RFC).

    Rate limit longo (ex.: 120s) com teto de 30s fazia a esteira voltar
    cedo demais, tomar 429 de novo e queimar as tentativas; o teto agora
    é 5 minutos — esperar é mais barato que publicar sem a fonte.
    """
    bruto = (cabecalhos or {}).get("Retry-After") if cabecalhos else None
    if bruto:
        try:
            return max(0.0, min(float(bruto), 300.0))
        except (TypeError, ValueError):
            pass
        try:
            quando = parsedate_to_datetime(str(bruto))
            if quando is not None:
                if quando.tzinfo is None:
                    quando = quando.replace(tzinfo=timezone.utc)
                espera = (quando - datetime.now(timezone.utc)).total_seconds()
                return max(0.0, min(espera, 300.0))
        except (TypeError, ValueError):
            pass
    return min(0.5 * 2 ** (tentativa - 1), 8.0)


def _caminho_json(dados, caminho: str):
    atual = dados
    for parte in str(caminho).split("."):
        if not isinstance(atual, dict) or parte not in atual:
            return None
        atual = atual[parte]
    return atual


def _registros_da_pagina(nome_fonte: str, dados, lista: str | None) -> list:
    if lista:
        registros = _caminho_json(dados, lista)
        if not isinstance(registros, list):
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': o caminho lista '{lista}' não é uma "
                "lista de registros na resposta da API")
        return registros
    if isinstance(dados, list):
        return dados
    if isinstance(dados, dict):
        listas = [chave for chave, valor in dados.items()
                  if isinstance(valor, list)]
        if len(listas) == 1:
            return dados[listas[0]]
        if len(listas) > 1:
            # anti-adivinhação: {"erros": [...], "dados": [...]} pegava a
            # primeira lista (a de erros) e publicava lixo como dado
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': a resposta tem várias listas "
                f"({', '.join(map(str, listas))}); declare 'lista' com o "
                "caminho da lista de registros (ex.: lista: dados)")
        return [dados]
    raise ErroFonteSistema(
        f"fonte '{nome_fonte}': a resposta da API não contém registros "
        f"(veio {type(dados).__name__}); declare 'lista' com o caminho da lista")


def _proxima_do_link(cabecalhos_resp: dict) -> str | None:
    # <url>; type="application/json"; rel="next" — rel nem sempre é o
    # primeiro parâmetro, e perder a página seguinte truncava a extração
    # em silêncio
    for parte in re.findall(r"<([^>]+)>([^,]*)", cabecalhos_resp.get("link") or ""):
        url, parametros = parte
        if re.search(r'rel\s*=\s*"?next"?(\s|;|$)', parametros):
            return url
    return None


def _sem_textos_graphql(consulta: str) -> str:
    """Consulta sem strings/comentários: profundidade e tipo de operação
    se medem na estrutura, não dentro de um literal ``"}"``."""
    texto = re.sub(r'"""(?:.|\n)*?"""', '""', str(consulta))
    texto = re.sub(r'"(?:\\.|[^"\\])*"', '""', texto)
    return re.sub(r"#[^\n]*", "", texto)


def profundidade_graphql(consulta: str) -> int:
    """Maior aninhamento de chaves da consulta (limite anti-abuso/erro)."""
    profundidade = maior = 0
    for ch in _sem_textos_graphql(consulta):
        if ch == "{":
            profundidade += 1
            maior = max(maior, profundidade)
        elif ch == "}":
            profundidade = max(0, profundidade - 1)
    return maior


def operacao_graphql(consulta: str) -> str:
    """'query' | 'mutation' | 'subscription' da operação declarada.

    Só palavra no nível zero conta: campo chamado ``mutation`` dentro da
    seleção é campo, não operação de escrita."""
    profundidade = 0
    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[{}]", _sem_textos_graphql(consulta)):
        if token == "{":
            profundidade += 1
        elif token == "}":
            profundidade = max(0, profundidade - 1)
        elif profundidade == 0 and token in ("query", "mutation", "subscription"):
            return token
    return "query"  # forma abreviada { ... } é query


def _variaveis_com_env(nome_fonte: str, valor, raiz_projeto: Path):
    """Variável GraphQL com ``{NOME_NO_ENV}``: segredo só pelo .env."""
    if isinstance(valor, dict):
        return {k: _variaveis_com_env(nome_fonte, v, raiz_projeto)
                for k, v in valor.items()}
    if isinstance(valor, list):
        return [_variaveis_com_env(nome_fonte, v, raiz_projeto) for v in valor]
    if isinstance(valor, str):
        texto = valor
        for variavel in re.findall(r"\{([A-Z][A-Z0-9_]*)\}", texto):
            _env_permitida(nome_fonte, variavel)
            segredo = _env(variavel, raiz_projeto)
            if not segredo:
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': variável GraphQL pede "
                    f"{variavel} no .env, que não está definida")
            texto = texto.replace("{" + variavel + "}", segredo)
        return texto
    return valor


def _extrair_api(nome_fonte: str, fonte: dict, raiz_projeto: Path) -> tuple[list, dict]:
    url_inicial = str(fonte["url"])
    cabecalhos = _cabecalhos(nome_fonte, fonte, raiz_projeto)
    tem_segredo = any(any(x in k.casefold() for x in
                          ("auth", "token", "key", "secret"))
                      for k in cabecalhos) or fonte.get("oauth")
    if tem_segredo and urllib.parse.urlsplit(url_inicial).scheme == "http" \
            and urllib.parse.urlsplit(url_inicial).hostname not in (
                "localhost", "127.0.0.1"):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': URL http com token/segredo expõe a "
            "credencial na rede; use https")
    timeout = float(fonte.get("timeout_segundos") or 30)
    tentativas = int(fonte.get("tentativas") or 3)
    paginacao = fonte.get("paginacao") or {}
    maximo_paginas = int(paginacao.get("maximo_paginas") or 1000)
    host_inicial = urllib.parse.urlsplit(url_inicial).netloc
    oauth = _OAuth(nome_fonte, fonte["oauth"], raiz_projeto, timeout) \
        if isinstance(fonte.get("oauth"), dict) else None
    chave_registro = fonte.get("chave_registro")
    chaves_vistas: set[str] = set()
    duplicados = 0
    graphql = fonte.get("graphql") if isinstance(fonte.get("graphql"), dict) else None
    if graphql is not None:
        consulta = str(graphql.get("consulta") or "")
        if operacao_graphql(consulta) != "query":
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': GraphQL de fonte é só leitura "
                "(query); mutation/subscription escrevem/assinam na origem "
                "e não entram na esteira")
        limite_profundidade = int(graphql.get("limite_profundidade") or 15)
        if profundidade_graphql(consulta) > limite_profundidade:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': consulta GraphQL com profundidade "
                f"{profundidade_graphql(consulta)} passa do limite "
                f"{limite_profundidade} (graphql.limite_profundidade); "
                "simplifique a consulta ou declare um limite maior")
    # cursor opaco (REST ou GraphQL/Relay): o valor não se interpreta,
    # só se devolve na próxima chamada; repetido = laço
    modo_cursor = bool(paginacao.get("campo_cursor"))
    cursor = None
    cursores_vistos: set[str] = set()
    erros_parciais = 0

    registros: list = []
    hashes_pagina: set[str] = set()
    urls_visitadas: set[str] = set()
    pagina = int(paginacao["pagina_inicial"]) \
        if paginacao.get("pagina_inicial") is not None else 1
    url: str | None = url_inicial
    if paginacao.get("parametro_pagina") and graphql is None:
        # primeira chamada já pede a página inicial declarada (0 inclusa)
        partes = urllib.parse.urlsplit(url_inicial)
        pares = [(k, v) for k, v in urllib.parse.parse_qsl(partes.query)
                 if k != str(paginacao["parametro_pagina"])]
        pares.append((str(paginacao["parametro_pagina"]), str(pagina)))
        url = urllib.parse.urlunsplit(
            partes._replace(query=urllib.parse.urlencode(pares)))
    paginas = 0
    while url:
        if paginas >= maximo_paginas:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': paginação passou de {maximo_paginas} "
                "páginas sem terminar; confira paginacao (a API pode estar "
                "ignorando o parâmetro de página)")
        if graphql is None and url in urls_visitadas:
            # campo_proxima apontando para a própria página (conteúdo muda
            # a cada chamada, ex.: carimbo) queimava 1.000 páginas.
            # GraphQL é POST no mesmo endereço: quem avança é a variável.
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': a paginação voltou para uma página "
                f"já buscada ({url}) — laço de paginação; nada foi gravado")
        urls_visitadas.add(url)
        corpo = None
        if graphql is not None:
            variaveis = _variaveis_com_env(
                nome_fonte, graphql.get("variaveis") or {}, raiz_projeto)
            if paginacao.get("variavel_cursor"):
                variaveis[str(paginacao["variavel_cursor"])] = cursor
            if paginacao.get("variavel_tamanho") and paginacao.get("tamanho"):
                variaveis[str(paginacao["variavel_tamanho"])] = \
                    int(paginacao["tamanho"])
            corpo = {"query": str(graphql.get("consulta") or ""),
                     "variables": variaveis}
        dados, cabecalhos_resp = _buscar_pagina(
            nome_fonte, url, cabecalhos, timeout, tentativas, oauth,
            corpo_pedido=corpo)
        paginas += 1
        if graphql is not None and isinstance(dados, dict) \
                and isinstance(dados.get("errors"), list) and dados["errors"]:
            # erro parcial: veio dado E erro. Publicar o pedaço em
            # silêncio entregaria total errado com cara de certo.
            mensagens = "; ".join(
                _resumo(e.get("message") if isinstance(e, dict) else e, 120)
                for e in dados["errors"][:3])
            if not graphql.get("aceitar_erros_parciais") \
                    or not isinstance(dados.get("data"), dict):
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': GraphQL respondeu com erro "
                    f"({mensagens}); nada foi gravado. Corrija a consulta/"
                    "variáveis — ou, se o pedaço que falta é aceitável, "
                    "declare graphql.aceitar_erros_parciais: true")
            erros_parciais += len(dados["errors"])
        da_pagina = _registros_da_pagina(nome_fonte, dados, fonte.get("lista"))
        if graphql is not None and graphql.get("campo_no"):
            # conexão Relay: lista de edges, registro dentro de node
            campo_no = str(graphql["campo_no"])
            da_pagina = [r[campo_no] if isinstance(r, dict)
                         and isinstance(r.get(campo_no), dict) else r
                         for r in da_pagina]
        assinatura = hashlib.sha256(
            json.dumps(da_pagina, sort_keys=True, default=str).encode()).hexdigest()
        if assinatura in hashes_pagina and da_pagina:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': a página {paginas} veio idêntica a "
                "uma anterior — a paginação não está avançando (parâmetro "
                "errado?); nada foi gravado")
        hashes_pagina.add(assinatura)
        quantidade_pagina = len(da_pagina)
        if chave_registro:
            # páginas sobrepostas (registro inserido no meio desloca a
            # janela) duplicavam em silêncio; com a chave declarada, a
            # primeira ocorrência vale e a repetida é contada
            campos = [chave_registro] if isinstance(chave_registro, str) \
                else list(chave_registro)
            unicos = []
            for registro in da_pagina:
                if isinstance(registro, dict) and \
                        all(campo in registro for campo in campos):
                    marca = json.dumps([registro[campo] for campo in campos],
                                       sort_keys=True, default=str)
                    if marca in chaves_vistas:
                        duplicados += 1
                        continue
                    chaves_vistas.add(marca)
                unicos.append(registro)
            da_pagina = unicos
        registros.extend(da_pagina)

        if modo_cursor:
            tem_proxima = _caminho_json(dados, paginacao["campo_tem_proxima"]) \
                if paginacao.get("campo_tem_proxima") else None
            novo_cursor = _caminho_json(dados, paginacao["campo_cursor"])
            if tem_proxima is False:
                break
            if not novo_cursor:
                if tem_proxima:
                    raise ErroFonteSistema(
                        f"fonte '{nome_fonte}': a API diz que há próxima "
                        "página, mas não mandou cursor "
                        f"({paginacao['campo_cursor']} vazio) — seguir "
                        "truncaria a extração em silêncio; nada foi gravado")
                break
            if str(novo_cursor) in cursores_vistos:
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': o cursor de paginação repetiu "
                    "— laço de paginação; nada foi gravado")
            cursores_vistos.add(str(novo_cursor))
            if not quantidade_pagina and tem_proxima is None:
                break  # página vazia sem hasNextPage: fim da lista
            cursor = novo_cursor
            if graphql is None:
                partes = urllib.parse.urlsplit(url_inicial)
                pares = [(k, v) for k, v in
                         urllib.parse.parse_qsl(partes.query)
                         if k not in (str(paginacao["parametro_cursor"]),
                                      str(paginacao.get("parametro_tamanho")
                                          or ""))]
                pares.append((str(paginacao["parametro_cursor"]),
                              str(cursor)))
                if paginacao.get("tamanho") and \
                        paginacao.get("parametro_tamanho"):
                    pares.append((str(paginacao["parametro_tamanho"]),
                                  str(paginacao["tamanho"])))
                url = urllib.parse.urlunsplit(
                    partes._replace(query=urllib.parse.urlencode(pares)))
            continue
        if graphql is not None:
            break  # sem cursor declarado, GraphQL é uma chamada só
        proxima = None
        if paginacao.get("campo_proxima"):
            proxima = _caminho_json(dados, paginacao["campo_proxima"])
        if not proxima:
            proxima = _proxima_do_link(cabecalhos_resp)
        if proxima:
            url = urllib.parse.urljoin(url, str(proxima))
            if urllib.parse.urlsplit(url).netloc != host_inicial:
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': a paginação apontou para outro "
                    f"host ({urllib.parse.urlsplit(url).netloc}); por "
                    "segurança a esteira só segue páginas do mesmo host do "
                    "endereço declarado")
            continue
        if paginacao.get("parametro_pagina"):
            tamanho = paginacao.get("tamanho")
            if not quantidade_pagina or (tamanho and quantidade_pagina < int(tamanho)):
                break
            pagina += 1
            partes = urllib.parse.urlsplit(url_inicial)
            # parâmetro repetido (?tag=a&tag=b) é filtro legítimo: dict
            # apagava um deles e a página 2 vinha de outra consulta
            pares = [(k, v) for k, v in urllib.parse.parse_qsl(partes.query)
                     if k not in (str(paginacao["parametro_pagina"]),
                                  str(paginacao.get("parametro_tamanho") or ""))]
            pares.append((str(paginacao["parametro_pagina"]), str(pagina)))
            if tamanho and paginacao.get("parametro_tamanho"):
                pares.append((str(paginacao["parametro_tamanho"]), str(tamanho)))
            url = urllib.parse.urlunsplit(
                partes._replace(query=urllib.parse.urlencode(pares)))
            continue
        break
    detalhe = {"paginas": paginas, "url": url_inicial}
    if duplicados:
        detalhe["duplicados_entre_paginas"] = duplicados
    if erros_parciais:
        detalhe["erros_parciais_graphql"] = erros_parciais
    if oauth is not None:
        detalhe["oauth_renovacoes"] = oauth.renovacoes
        if oauth.refresh_rotacionado:
            detalhe["oauth_refresh_rotacionado"] = True
    return registros, detalhe


# =========================================================================
# Banco de dados
# =========================================================================

def _url_do_banco(nome_fonte: str, fonte: dict, raiz_projeto: Path) -> str:
    if fonte.get("url"):
        url = str(fonte["url"])
        # caminho relativo do SQLite é relativo à pasta do projeto
        if url.startswith("sqlite:///") and not url.startswith("sqlite:////"):
            caminho = url[len("sqlite:///"):]
            if caminho and caminho != ":memory:" and not Path(caminho).is_absolute():
                url = "sqlite:///" + str((Path(raiz_projeto) / caminho).resolve())
        return url
    prefixo = str(fonte.get("conexao") or "")
    direta = _env(prefixo, raiz_projeto)
    if direta and "://" in direta:
        return direta
    host = _env(f"{prefixo}_HOST", raiz_projeto)
    if host:
        porta = _env(f"{prefixo}_PORT", raiz_projeto) or "5432"
        banco = _env(f"{prefixo}_DB", raiz_projeto) or ""
        usuario = _env(f"{prefixo}_USER", raiz_projeto) or ""
        senha = _env(f"{prefixo}_PASSWORD", raiz_projeto) or ""
        credencial = urllib.parse.quote(usuario, safe="")
        if senha:
            credencial += ":" + urllib.parse.quote(senha, safe="")
        return (f"postgresql://{credencial}@{host}:{porta}/"
                f"{urllib.parse.quote(banco, safe='')}")
    raise ErroFonteSistema(
        f"fonte '{nome_fonte}': conexão '{prefixo}' não encontrada no .env — "
        f"defina {prefixo} com a URL do banco ou {prefixo}_HOST/"
        f"{prefixo}_PORT/{prefixo}_DB/{prefixo}_USER/{prefixo}_PASSWORD")


def _celula_json(valor):
    if isinstance(valor, (bytes, bytearray, memoryview)):
        return f"<binário: {len(valor)} bytes>"
    if isinstance(valor, Decimal):
        # número no JSON (texto quebrava comparação numérica a jusante);
        # precisão de float é limitação declarada desta extração
        return int(valor) if valor == int(valor) else float(valor)
    if isinstance(valor, UUID):
        return str(valor)
    if isinstance(valor, (datetime, date, hora)):
        return valor.isoformat()
    if isinstance(valor, float) and not math.isfinite(valor):
        return None  # NaN/Infinity não são JSON válido
    return valor


def _extrair_banco(nome_fonte: str, fonte: dict, raiz_projeto: Path,
                   destino_tmp: Path) -> dict:
    """Escreve os registros em JSON no arquivo temporário, em lotes."""
    from motor.fontes import problema_consulta

    consulta = fonte.get("consulta")
    problema = problema_consulta(consulta)
    if problema:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': consulta recusada ({problema})")
    url = _url_do_banco(nome_fonte, fonte, raiz_projeto)
    for cru, com_driver in (("postgresql://", "postgresql+psycopg2://"),
                            ("postgres://", "postgresql+psycopg2://"),
                            ("mysql://", "mysql+pymysql://"),
                            ("mariadb://", "mysql+pymysql://")):
        if url.startswith(cru):
            url = com_driver + url[len(cru):]
            break
    try:
        from sqlalchemy import create_engine, text
        engine = create_engine(url, pool_pre_ping=True)
    except Exception as erro:  # driver ausente, URL inválida
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': não consegui preparar a conexão "
            f"({_resumo(erro, 160)})") from erro
    timeout = int(fonte.get("timeout_segundos") or 600)
    linhas = 0
    try:
        with engine.connect() as conn:
            dialeto = engine.dialect.name
            if dialeto == "postgresql":
                conn.execute(text("SET TRANSACTION READ ONLY"))
                conn.execute(text("SELECT set_config('statement_timeout', :ms, true)"),
                             {"ms": str(timeout * 1000)})
            elif dialeto == "mysql":
                conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
                # MySQL 8: MAX_EXECUTION_TIME (ms); MariaDB não tem essa
                # variável — lá é max_statement_time (segundos). Sem a
                # alternativa, fonte banco MariaDB quebrava inteira.
                for teto, parametros in (
                        ("SET SESSION MAX_EXECUTION_TIME = :ms",
                         {"ms": timeout * 1000}),
                        ("SET SESSION max_statement_time = :s",
                         {"s": timeout})):
                    try:
                        conn.execute(text(teto), parametros)
                        break
                    except Exception:  # noqa: BLE001 - grafia do outro servidor
                        conn.rollback()
                        conn.execute(text("SET SESSION TRANSACTION READ ONLY"))
            resultado = conn.execution_options(yield_per=10_000).execute(
                text(str(consulta)))
            colunas = []
            for nome in resultado.keys():
                candidato, sufixo = str(nome), 2
                while candidato in colunas:
                    candidato = f"{nome}_{sufixo}"
                    sufixo += 1
                colunas.append(candidato)
            with destino_tmp.open("w", encoding="utf-8") as fh:
                fh.write("[")
                primeiro = True
                for particao in resultado.partitions(10_000):
                    for linha in particao:
                        registro = {coluna: _celula_json(valor)
                                    for coluna, valor in zip(colunas, linha)}
                        fh.write(("" if primeiro else ",") + "\n"
                                 + json.dumps(registro, ensure_ascii=False,
                                              default=str))
                        primeiro = False
                        linhas += 1
                fh.write("\n]\n")
            conn.rollback()
    except ErroFonteSistema:
        raise
    except Exception as erro:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': a leitura do banco falhou "
            f"({_resumo(erro, 220)}). Confira conexão, consulta e permissão "
            "de leitura; a foto anterior continua no Bronze.") from erro
    finally:
        engine.dispose()
    return {"linhas": linhas}


# =========================================================================
# Fonte nuvem: arquivo no S3/ADLS vira foto no Bronze
# =========================================================================

EXTENSOES_NUVEM = {".xlsx", ".xlsm", ".xls", ".xltx", ".xltm", ".csv",
                   ".tsv", ".parquet", ".json", ".jsonl", ".ndjson", ".zip"}


def _conferir_arquivo_nuvem(nome_fonte: str, extensao: str, dados: bytes):
    """Arquivo parcial/corrompido não substitui a foto boa do Bronze."""
    def corrompido(motivo):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': arquivo da nuvem {motivo}; a foto "
            "anterior continua no Bronze (confira o objeto na origem)")
    if not dados:
        corrompido("veio vazio (0 bytes)")
    if extensao in (".xlsx", ".xlsm", ".xltx", ".xltm") \
            and not dados.startswith(b"PK\x03\x04"):
        corrompido("não é um Excel válido (assinatura ZIP ausente — "
                   "download parcial ou arquivo trocado)")
    if extensao == ".parquet" and not (
            dados.startswith(b"PAR1") and dados.endswith(b"PAR1")):
        corrompido("não é um Parquet válido (assinatura PAR1 ausente no "
                   "início/fim — download parcial)")
    if extensao == ".json":
        try:
            json.loads(dados.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            corrompido("não é um JSON válido (truncado ou trocado)")
    if extensao in (".jsonl", ".ndjson"):
        try:
            for linha in dados.decode("utf-8-sig").splitlines():
                if linha.strip():
                    json.loads(linha)
        except (UnicodeDecodeError, json.JSONDecodeError):
            corrompido("tem linha que não é JSON válido (truncado)")
    if extensao in (".csv", ".tsv") and b"\x00" in dados[:65536]:
        corrompido("tem bytes nulos — não é texto CSV (arquivo binário "
                   "com extensão trocada?)")
    if extensao == ".zip":
        import io
        import zipfile
        from pathlib import PurePosixPath

        from ingestao.leitor import EXTENSOES_SUPORTADAS
        try:
            with zipfile.ZipFile(io.BytesIO(dados)) as pacote:
                membros = [i for i in pacote.infolist() if not i.is_dir()]
                suportados = [
                    i for i in membros
                    if PurePosixPath(i.filename).suffix.lower()
                    in EXTENSOES_SUPORTADAS]
                if not suportados:
                    corrompido("é um ZIP sem arquivo suportado pela esteira")
                ruim = pacote.testzip()
                if ruim:
                    corrompido(f"tem membro corrompido ({ruim})")
        except ErroFonteSistema:
            raise
        except (zipfile.BadZipFile, OSError, RuntimeError):
            corrompido("não é um ZIP válido (download parcial ou trocado)")



def _conferir_criptografia_fonte(nome_fonte, fonte, cliente, chave,
                                 versao=None) -> dict:
    """Objeto com criptografia diferente da declarada não vira foto.

    Devolve o registro para a linhagem (modo + nome da variável, nunca
    o id/credencial da chave); sem declaração, devolve {}."""
    from motor_lake.criptografia import (ErroCriptografia, confere,
                                         criptografia_da_fonte, descrever,
                                         resolver)
    cfg = criptografia_da_fonte(fonte)
    if not cfg:
        return {}
    try:
        declarada = resolver(cfg, f"fonte '{nome_fonte}'")
    except ErroCriptografia as erro:
        raise ErroFonteSistema(str(erro)) from erro
    if not hasattr(cliente, "criptografia_objeto"):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': criptografia declarada, mas este "
            "cliente não sabe conferi-la; a foto anterior continua no "
            "Bronze")
    encontrada = cliente.criptografia_objeto(chave, versao=versao)
    if not confere(declarada, encontrada):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': o objeto está com "
            f"{descrever(encontrada)}, mas o declarado é "
            f"{'KMS (chave do cliente)' if declarada['modo'] == 'kms' else 'SSE do provedor'}; "
            "não substitui a foto boa — confira a política de "
            "criptografia do bucket na origem")
    return {"criptografia": {"modo": declarada["modo"],
                             "chave_env": declarada["chave_env"]}}



def _conferir_retencao_legal_fonte(nome_fonte, fonte, cliente, chave,
                                   versao=None) -> dict:
    """Objeto sem a retenção legal declarada não vira foto.

    Declarar legal hold/Object Lock e baixar objeto destravado é a
    foto que pode sumir da origem amanhã achando que estava guardada
    por obrigação legal. Devolve o registro para a linhagem."""
    from motor_lake.retencao_legal import (ErroRetencaoLegal, confere,
                                           descrever, registro,
                                           resolver,
                                           retencao_legal_da_fonte)
    cfg = retencao_legal_da_fonte(fonte)
    if not cfg:
        return {}
    try:
        declarada = resolver(cfg, f"fonte '{nome_fonte}'")
    except ErroRetencaoLegal as erro:
        raise ErroFonteSistema(str(erro)) from erro
    if not hasattr(cliente, "retencao_objeto"):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': retenção legal declarada, mas este "
            "cliente não sabe conferi-la; a foto anterior continua no "
            "Bronze")
    encontrada = cliente.retencao_objeto(chave, versao=versao)
    if not confere(declarada, encontrada):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': o objeto está com "
            f"{descrever(encontrada)}, mas o declarado é retenção "
            f"legal {declarada['modo']}"
            + (f" até {declarada['ate'].date().isoformat()}"
               if declarada.get("ate") else "")
            + "; não substitui a foto boa — ligue o Object Lock/legal "
            "hold no objeto na origem ou ajuste a declaração")
    return {"retencao_legal": registro(declarada)}


def _preparar_arquivamento_fonte(nome_fonte, fonte, cliente, chave,
                                 versao=None, restaurar=True) -> dict:
    """Classe declarada conferida; arquivado pede restauração.

    Objeto em classe de arquivo não baixa na hora: sem declarar
    ``arquivamento`` o download morria com erro genérico depois de
    retries; declarado, a restauração é pedida de propósito e, se
    ainda estiver em andamento, o erro nomeia a espera — a foto
    anterior continua no Bronze e nada é apagado na origem.
    Devolve o registro para a linhagem."""
    from motor_lake.arquivamento import (ErroArquivamento,
                                         arquivamento_da_fonte, confere,
                                         descrever, precisa_restauracao,
                                         registro, resolver)
    cfg = arquivamento_da_fonte(fonte)
    if not cfg:
        return {}
    try:
        declarada = resolver(cfg, f"fonte '{nome_fonte}'")
    except ErroArquivamento as erro:
        raise ErroFonteSistema(str(erro)) from erro
    if not hasattr(cliente, "classe_objeto"):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': arquivamento declarado, mas este "
            "cliente não sabe conferir a classe/restaurar; a foto "
            "anterior continua no Bronze")
    encontrada = cliente.classe_objeto(chave, versao=versao)
    if encontrada is None:
        return {"arquivamento": registro(declarada)}
    if not confere(declarada, encontrada):
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': o objeto está com "
            f"{descrever(encontrada)}, mas o declarado é classe "
            f"{declarada['classe']}; não substitui a foto boa — "
            "confira a regra de lifecycle do bucket na origem ou "
            "ajuste a declaração (nada foi apagado)")
    if not restaurar:
        # só confere a classe: pedir restauração (custo/estado na
        # origem) vem depois das outras conferências combinadas
        # (existência da versão, criptografia, retenção legal)
        return {"arquivamento": registro(declarada)}
    if precisa_restauracao(declarada["classe"]) \
            and not encontrada.get("restaurado_ate"):
        if not encontrada.get("restauracao_em_andamento"):
            if not hasattr(cliente, "restaurar"):
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': objeto em classe "
                    f"{declarada['classe']} precisa de restauração "
                    "antes de baixar, mas este cliente não sabe "
                    "pedi-la; restaure na origem e rode de novo — a "
                    "foto anterior continua no Bronze")
            try:
                cliente.restaurar(
                    chave,
                    dias=declarada["restauracao"]["dias"],
                    velocidade=declarada["restauracao"]["velocidade"],
                    versao=versao)
            except Exception as erro:  # noqa: BLE001 - código decide
                codigo = str((getattr(erro, "response", {}) or {})
                             .get("Error", {}).get("Code", ""))
                if codigo == "RestoreAlreadyInProgress":
                    pass  # já pedida: cai no erro de espera abaixo
                elif codigo in ("AccessDenied",
                                "UnauthorizedOperation"):
                    raise ErroFonteSistema(
                        f"fonte '{nome_fonte}': sem permissão para "
                        f"restaurar o objeto arquivado ({codigo}): "
                        "a credencial do ambiente precisa de "
                        "s3:RestoreObject (S3) / permissão de "
                        "rehydrate (Azure); a foto anterior "
                        "continua no Bronze e nada foi apagado"
                    ) from erro
                else:
                    raise ErroFonteSistema(
                        f"fonte '{nome_fonte}': não consegui pedir "
                        f"a restauração do objeto arquivado "
                        f"({type(erro).__name__}: "
                        f"{_resumo(erro, 160)}); a foto anterior "
                        "continua no Bronze") from erro
            encontrada = cliente.classe_objeto(chave, versao=versao) \
                or encontrada
        if not encontrada.get("restaurado_ate"):
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': o objeto está em classe "
                f"{declarada['classe']} e a restauração foi pedida "
                f"({declarada['restauracao']['velocidade']}, "
                f"{declarada['restauracao']['dias']} dia(s) de "
                "cópia restaurada), mas ainda não ficou pronta — "
                "arquivo frio leva de minutos a horas conforme a "
                "velocidade; rode de novo depois que restaurar. A "
                "foto anterior continua no Bronze e nada foi "
                "apagado na origem")
    return {"arquivamento": registro(declarada)}

def _conferir_existencia_nuvem(nome_fonte, cliente, chave, endereco,
                               versao=None):
    """Objeto/versão declarada existe? Antes de qualquer outra
    conferência combinada: versão inexistente com arquivamento +
    retenção legal pedia restauração na origem (custo/estado) e o
    erro saía como 'restauração não pronta'/'sem retenção legal',
    escondendo que a versão nem existe."""
    if versao:
        if not hasattr(cliente, "tamanho_versao"):
            return
        if cliente.tamanho_versao(chave, versao) is not None:
            return
        try:
            conhecidas = cliente.versoes(chave)
        except Exception:  # noqa: BLE001
            conhecidas = []
        if any(v.get("versao") == versao and v.get("apagado")
               for v in conhecidas):
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': a versão declarada "
                f"({versao}) é um marcador de exclusão "
                "(delete marker), não um arquivo; declare o "
                "id de uma versão com conteúdo — a foto "
                "anterior continua no Bronze e nenhuma "
                "restauração foi pedida na origem")
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': versão declarada "
            f"({versao}) não encontrada em {endereco}; "
            "confira se o versionamento do bucket está "
            "ligado e se o id é dessa chave — a foto "
            "anterior continua no Bronze e nenhuma "
            "restauração foi pedida na origem")
    if not hasattr(cliente, "tamanho"):
        return
    if cliente.tamanho(chave) is not None:
        return
    try:
        conhecidas = cliente.versoes(chave)
    except Exception:  # noqa: BLE001
        conhecidas = []
    atual = next((v for v in conhecidas if v.get("atual")), None)
    if atual and atual.get("apagado"):
        anterior = next(
            (v for v in conhecidas
             if not v.get("apagado")
             and v.get("versao") not in (None, "null")), None)
        dica = (f" A versão anterior com conteúdo é "
                f"'{anterior['versao']}': declare "
                f"versao: {anterior['versao']} na fonte "
                "para baixar a foto antiga de propósito, "
                "ou restaure o objeto na origem."
                if anterior else
                " Restaure o objeto na origem.")
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': o objeto foi apagado "
            f"na nuvem ({endereco} está com marcador de "
            "exclusão/delete marker na versão atual); "
            "as versões anteriores continuam no bucket."
            + dica + " A foto anterior continua no "
            "Bronze e nenhuma restauração foi pedida")
    raise ErroFonteSistema(
        f"fonte '{nome_fonte}': objeto não encontrado na "
        f"nuvem ({endereco}); confira bucket/caminho e a "
        "permissão da credencial do ambiente — a foto "
        "anterior continua no Bronze e nenhuma "
        "restauração foi pedida na origem")


def _extrair_nuvem(nome_fonte: str, fonte: dict, temporario: Path,
                   cliente=None) -> tuple[str, dict]:
    """Baixa o objeto declarado; devolve (extensão, detalhe).

    Só escreve no temporário depois de tamanho/hash/formato conferirem:
    quem chama troca a foto atomicamente, então falha aqui preserva a
    versão anterior inteira."""
    from motor_lake.nuvem import ErroNuvem, _cliente, destino_nuvem

    endereco = str(fonte.get("endereco") or "")
    try:
        destino = destino_nuvem(endereco)
    except ErroNuvem as erro:
        raise ErroFonteSistema(f"fonte '{nome_fonte}': {erro}") from erro
    if destino is None or not destino["prefixo"]:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': declare endereco com o arquivo, ex.: "
            "s3://bucket/pasta/vendas.csv")
    chave = destino["prefixo"]
    extensao = Path(chave).suffix.lower()
    if extensao not in EXTENSOES_NUVEM:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': extensão {extensao or '(sem)'} do "
            f"arquivo na nuvem não é lida pela esteira "
            f"({sorted(EXTENSOES_NUVEM)})")
    cliente = cliente if cliente is not None else _cliente(destino)
    tentativas = max(1, int(fonte.get("tentativas") or 3))
    # versão específica declarada (bucket versionado): foto antiga de
    # propósito, ex.: reproduzir o fechamento do mês passado. Sem
    # declaração vale a versão atual — e delete marker na atual é
    # nomeado, não vira "não encontrado" genérico
    versao = str(fonte.get("versao") or "").strip() or None
    # conferências combinadas na ordem barata->cara: existência da
    # versão/objeto, classe, criptografia e retenção legal ANTES de
    # pedir restauração ou baixar — versão inexistente/sem legal
    # hold não gera custo nem muda estado na origem
    _conferir_existencia_nuvem(nome_fonte, cliente, chave, endereco,
                               versao=versao)
    _preparar_arquivamento_fonte(nome_fonte, fonte, cliente, chave,
                                 versao=versao, restaurar=False)
    registro_cripto = _conferir_criptografia_fonte(
        nome_fonte, fonte, cliente, chave, versao=versao)
    registro_trava = _conferir_retencao_legal_fonte(
        nome_fonte, fonte, cliente, chave, versao=versao)
    registro_arq = _preparar_arquivamento_fonte(
        nome_fonte, fonte, cliente, chave, versao=versao)
    dados = _baixar_objeto_nuvem(nome_fonte, cliente, chave, endereco,
                                 tentativas, versao=versao)
    sha = hashlib.sha256(dados).hexdigest()
    declarado = str(fonte.get("sha256") or "").strip().lower()
    if declarado and declarado != sha:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': sha256 do arquivo baixado não confere "
            "com o declarado na configuração (arquivo trocado ou "
            "corrompido na origem); a foto anterior continua no Bronze")
    _conferir_arquivo_nuvem(nome_fonte, extensao, dados)
    detalhe = {"endereco": endereco, "bytes": len(dados), "sha256": sha,
               **registro_arq, **registro_cripto, **registro_trava}
    temporario.write_bytes(dados)
    if versao:
        detalhe["versao"] = versao
        detalhe["versao_declarada"] = True
    else:
        # linhagem: qual versão do bucket virou esta foto (se o bucket
        # é versionado) — sem isso, "a foto mudou" não tem explicação
        try:
            atuais = [v for v in cliente.versoes(chave) if v.get("atual")]
        except Exception:  # noqa: BLE001 - linhagem é best effort
            atuais = []
        if atuais and atuais[0].get("versao") not in (None, "null"):
            detalhe["versao_atual"] = atuais[0]["versao"]
    return extensao, detalhe


def _baixar_objeto_nuvem(nome_fonte, cliente, chave, endereco,
                         tentativas, versao=None) -> bytes:
    """Um objeto, tamanho conferido, com retry; parcial nunca passa.

    Com ``versao`` declarada baixa aquela versão do bucket versionado
    (foto antiga de propósito); sem declaração, delete marker na
    versão atual é nomeado com a versão anterior disponível, em vez
    de um "não encontrado" que esconde que o arquivo foi apagado."""
    ultimo = None
    for tentativa in range(1, tentativas + 1):
        try:
            if versao:
                tamanho = cliente.tamanho_versao(chave, versao)
                dados = cliente.get_versao(chave, versao) \
                    if tamanho is not None else None
                if tamanho is None or dados is None:
                    try:
                        conhecidas = cliente.versoes(chave)
                    except Exception:  # noqa: BLE001
                        conhecidas = []
                    if any(v.get("versao") == versao and v.get("apagado")
                           for v in conhecidas):
                        raise ErroFonteSistema(
                            f"fonte '{nome_fonte}': a versão declarada "
                            f"({versao}) é um marcador de exclusão "
                            "(delete marker), não um arquivo; declare o "
                            "id de uma versão com conteúdo — a foto "
                            "anterior continua no Bronze")
                    raise ErroFonteSistema(
                        f"fonte '{nome_fonte}': versão declarada "
                        f"({versao}) não encontrada em {endereco}; "
                        "confira se o versionamento do bucket está "
                        "ligado e se o id é dessa chave — a foto "
                        "anterior continua no Bronze")
            else:
                tamanho = cliente.tamanho(chave)
                if tamanho is None:
                    try:
                        conhecidas = cliente.versoes(chave)
                    except Exception:  # noqa: BLE001
                        conhecidas = []
                    atual = next((v for v in conhecidas
                                  if v.get("atual")), None)
                    if atual and atual.get("apagado"):
                        anterior = next(
                            (v for v in conhecidas
                             if not v.get("apagado")
                             and v.get("versao") not in (None, "null")),
                            None)
                        dica = (f" A versão anterior com conteúdo é "
                                f"'{anterior['versao']}': declare "
                                f"versao: {anterior['versao']} na fonte "
                                "para baixar a foto antiga de propósito, "
                                "ou restaure o objeto na origem."
                                if anterior else
                                " Restaure o objeto na origem.")
                        raise ErroFonteSistema(
                            f"fonte '{nome_fonte}': o objeto foi apagado "
                            f"na nuvem ({endereco} está com marcador de "
                            "exclusão/delete marker na versão atual); "
                            "as versões anteriores continuam no bucket."
                            + dica + " A foto anterior continua no "
                            "Bronze")
                    raise ErroFonteSistema(
                        f"fonte '{nome_fonte}': objeto não encontrado na "
                        f"nuvem ({endereco}); confira bucket/caminho e a "
                        "permissão da credencial do ambiente — a foto "
                        "anterior continua no Bronze")
                dados = cliente.get(chave)
            if dados is None or len(dados) != tamanho:
                raise _ParcialNuvem(
                    f"chegou parcial ({0 if dados is None else len(dados)} "
                    f"de {tamanho} bytes)")
            return dados
        except ErroFonteSistema:
            raise
        except Exception as erro:  # noqa: BLE001 - transitório/parcial
            codigo = str((getattr(erro, "response", {}) or {})
                         .get("Error", {}).get("Code", ""))
            if codigo in ("InvalidObjectState",
                          "RestoreAlreadyInProgress"):
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': o objeto está em classe "
                    "de arquivo (Glacier/Archive) e não baixa sem "
                    "restauração pronta; declare arquivamento: "
                    "{classe: arquivo, restauracao: {dias, "
                    "velocidade}} na fonte para a esteira pedir a "
                    "restauração de propósito, ou restaure na "
                    "origem e rode de novo — a foto anterior "
                    "continua no Bronze e nada foi apagado"
                ) from erro
            if codigo in ("AccessDenied", "KMSAccessDeniedException",
                          "UnauthorizedOperation") \
                    or "kms" in codigo.lower():
                raise ErroFonteSistema(
                    f"fonte '{nome_fonte}': sem permissão para baixar "
                    f"({codigo}): se o objeto está criptografado com "
                    "KMS, a credencial do ambiente precisa de "
                    "kms:Decrypt na chave dele (e de leitura no "
                    "bucket); a foto anterior continua no Bronze"
                ) from erro
            ultimo = erro
            if tentativa < tentativas:
                time.sleep(min(0.5 * 2 ** (tentativa - 1), 4))
    raise ErroFonteSistema(
        f"fonte '{nome_fonte}': download da nuvem falhou depois de "
        f"{tentativas} tentativas ({type(ultimo).__name__}: "
        f"{_resumo(ultimo, 160)}); a foto anterior continua no "
        "Bronze") from ultimo


def _extrair_nuvem_varios(nome_fonte: str, fonte: dict, pasta: Path,
                          cliente=None) -> dict:
    """Prefixo + padrão: baixa o conjunto inteiro ou não troca nada.

    Antes, ``endereco`` de pasta com vários arquivos não existia: quem
    recebia ``vendas_2026_01.csv``, ``vendas_2026_02.csv``... num bucket
    baixava um a um na mão, sem conferência e sem saber se arquivo
    removido na origem continuava valendo no Bronze. Agora o conjunto
    que casa com ``padrao`` desce conferido objeto a objeto para uma
    pasta de chegada fora da esteira e só troca inteiro: foto parcial
    (um arquivo corrompido/parcial no meio) mantém a foto anterior
    completa. Ordem é a do nome, sempre — a leitura do Bronze ordena
    por chegada, então a chegada é gravada nessa ordem."""
    import fnmatch
    import shutil

    from motor_lake.nuvem import ErroNuvem, _cliente, destino_nuvem

    endereco = str(fonte.get("endereco") or "")
    padrao = str(fonte.get("padrao") or "")
    try:
        destino = destino_nuvem(endereco)
    except ErroNuvem as erro:
        raise ErroFonteSistema(f"fonte '{nome_fonte}': {erro}") from erro
    if destino is None:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': declare endereco de prefixo com "
            "padrão, ex.: endereco s3://bucket/pasta/ e "
            "padrao 'vendas_*.csv'")
    prefixo = destino["prefixo"]
    cliente = cliente if cliente is not None else _cliente(destino)
    tentativas = max(1, int(fonte.get("tentativas") or 3))
    base = f"{prefixo}/" if prefixo else ""
    try:
        chaves = cliente.listar(base)
    except Exception as erro:  # noqa: BLE001 - nomeia e preserva a foto
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': não consegui listar {endereco} "
            f"({type(erro).__name__}: {_resumo(erro, 160)}); confira "
            "bucket/caminho e a permissão da credencial do ambiente — "
            "a foto anterior continua no Bronze") from erro
    selecionados = []
    for chave in chaves:
        if not chave.startswith(base) or chave.endswith("/"):
            continue
        relativo = chave[len(base):]
        # padrão sem pasta casa o nome do arquivo em qualquer subpasta;
        # padrão com pasta casa o caminho relativo inteiro
        alvo = relativo if "/" in padrao else relativo.rsplit("/", 1)[-1]
        if fnmatch.fnmatchcase(alvo.casefold(), padrao.casefold()):
            selecionados.append((relativo, chave))
    selecionados.sort(key=lambda item: item[0].casefold())
    if not selecionados:
        raise ErroFonteSistema(
            f"fonte '{nome_fonte}': nenhum arquivo em {endereco} casa "
            f"com o padrão {padrao!r}; confira prefixo/padrão — a foto "
            "anterior continua no Bronze (nada foi apagado)")
    vistos = {}
    for relativo, _chave in selecionados:
        partes = relativo.split("/")
        if any(parte in ("", ".", "..") for parte in partes) or \
                "\\" in relativo:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': objeto {relativo!r} tem caminho "
                "que sairia da pasta da fonte no Bronze; recusado sem "
                "tocar na foto anterior")
        if relativo.casefold() in vistos:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': '{relativo}' e "
                f"'{vistos[relativo.casefold()]}' só diferem na caixa — "
                "no disco seriam o mesmo arquivo; renomeie na origem")
        vistos[relativo.casefold()] = relativo
        extensao = Path(relativo).suffix.lower()
        if extensao not in EXTENSOES_NUVEM:
            raise ErroFonteSistema(
                f"fonte '{nome_fonte}': '{relativo}' casa com o padrão "
                f"mas a extensão {extensao or '(sem)'} não é lida pela "
                f"esteira ({sorted(EXTENSOES_NUVEM)}); ajuste o padrão "
                "— a foto anterior continua no Bronze")
    # baixa e confere TUDO antes de trocar qualquer arquivo do Bronze
    chegada = pasta / f"_chegando_{os.getpid()}"
    shutil.rmtree(chegada, ignore_errors=True)
    baixados = []
    try:
        # conferências combinadas do conjunto inteiro ANTES de pedir
        # restauração/baixar qualquer objeto: um arquivo sem retenção
        # legal no fim da lista não pode deixar restaurações pedidas
        # (custo/estado na origem) para os anteriores
        for relativo, chave in selecionados:
            _conferir_existencia_nuvem(
                nome_fonte, cliente, chave,
                endereco.rstrip("/") + "/" + relativo)
            _preparar_arquivamento_fonte(nome_fonte, fonte, cliente,
                                         chave, restaurar=False)
            _conferir_criptografia_fonte(nome_fonte, fonte, cliente,
                                         chave)
            _conferir_retencao_legal_fonte(nome_fonte, fonte, cliente,
                                           chave)
        for relativo, chave in selecionados:
            _preparar_arquivamento_fonte(nome_fonte, fonte, cliente,
                                         chave)
            dados = _baixar_objeto_nuvem(
                nome_fonte, cliente, chave,
                endereco.rstrip("/") + "/" + relativo, tentativas)
            _conferir_arquivo_nuvem(nome_fonte,
                                    Path(relativo).suffix.lower(), dados)
            destino_local = chegada / relativo
            destino_local.parent.mkdir(parents=True, exist_ok=True)
            destino_local.write_bytes(dados)
            baixados.append((relativo, destino_local, len(dados),
                             hashlib.sha256(dados).hexdigest()))
    except BaseException:
        shutil.rmtree(chegada, ignore_errors=True)
        raise
    modo = fonte.get("modo", "foto")
    anteriores = {p.relative_to(pasta).as_posix(): p
                  for p in pasta.rglob("*") if p.is_file()
                  and p.suffix.lower() in EXTENSOES_NUVEM
                  and not any(parte.startswith("_")
                              for parte in p.relative_to(pasta).parts[:-1])}
    novos = [rel for rel, *_ in baixados if rel not in anteriores]
    removidos = []
    gravados = []
    if modo == "acumular":
        # histórico fica; conteúdo idêntico ao já presente não duplica
        hashes = {hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in anteriores.values()}
        for relativo, caminho, _tam, sha in baixados:
            if sha in hashes:
                continue
            destino_local = pasta / relativo
            if destino_local.exists():  # mesmo nome, conteúdo novo
                carimbo = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                destino_local = destino_local.with_name(
                    f"{destino_local.stem}_{carimbo}"
                    f"{destino_local.suffix}")
            destino_local.parent.mkdir(parents=True, exist_ok=True)
            os.replace(caminho, destino_local)
            gravados.append(destino_local.relative_to(pasta).as_posix())
            hashes.add(sha)
    else:
        # foto: o conjunto novo é a foto inteira — removido na origem
        # some, novo entra; mtime crescente na ordem do nome para a
        # leitura (ordenada por chegada) ser determinística
        atuais = {rel for rel, *_ in baixados}
        removidos = sorted(set(anteriores) - atuais)
        for caminho in anteriores.values():
            caminho.unlink(missing_ok=True)
        base_tempo = time.time()
        for ordem, (relativo, caminho, _tam, _sha) in enumerate(baixados):
            destino_local = pasta / relativo
            destino_local.parent.mkdir(parents=True, exist_ok=True)
            os.replace(caminho, destino_local)
            os.utime(destino_local,
                     (base_tempo + ordem, base_tempo + ordem))
            gravados.append(relativo)
    shutil.rmtree(chegada, ignore_errors=True)
    from motor_lake.arquivamento import arquivamento_da_fonte
    from motor_lake.criptografia import criptografia_da_fonte
    from motor_lake.retencao_legal import retencao_legal_da_fonte
    cfg_cripto = criptografia_da_fonte(fonte)
    cfg_trava = retencao_legal_da_fonte(fonte)
    cfg_arq = arquivamento_da_fonte(fonte)
    return {"endereco": endereco, "padrao": padrao,
            **({"arquivamento": {"classe": cfg_arq.get("classe")}}
               if cfg_arq else {}),
            **({"retencao_legal": {"modo": cfg_trava.get("modo")
                                   or "legal_hold"}}
               if cfg_trava else {}),
            **({"criptografia": {"modo": cfg_cripto.get("modo") or "provedor",
                                 "chave_env": cfg_cripto.get("chave_env")}}
               if cfg_cripto else {}),
            "arquivos": [rel for rel, *_ in baixados],
            "bytes": sum(tam for _r, _c, tam, _s in baixados),
            "novos": novos, "removidos": removidos,
            "gravados": gravados,
            "_arquivo_registro": baixados[0][0]}


class _ParcialNuvem(Exception):
    """Download com tamanho divergente: transitório, tenta de novo."""


# =========================================================================
# Gravação no Bronze
# =========================================================================

def extrair_fontes(projeto: dict, pasta_bronze: Path,
                   raiz_projeto: Path, cliente_nuvem=None) -> list[dict]:
    """Extrai as fontes usadas pelas tabelas do projeto para o Bronze.

    Devolve um registro por fonte (nome, modo, arquivo, linhas/páginas).
    Fonte declarada e não usada por tabela nenhuma não é buscada (buscar
    à toa custaria rede/banco e a foto ficaria órfã no Bronze).
    """
    fontes = projeto.get("fontes") or {}
    usadas = []
    for tabela in (projeto.get("tabelas") or {}).values():
        nome = (tabela or {}).get("fonte")
        if nome and nome in fontes and nome not in usadas:
            usadas.append(nome)
    registros = []
    for nome in usadas:
        fonte = fontes[nome] or {}
        modo = fonte.get("modo", "foto")
        pasta = Path(pasta_bronze) / nome
        pasta.mkdir(parents=True, exist_ok=True)
        if fonte.get("tipo") == "nuvem" and (
                fonte.get("padrao")
                or str(fonte.get("endereco") or "").endswith("/")):
            detalhe = _extrair_nuvem_varios(nome, fonte, pasta,
                                            cliente=cliente_nuvem)
            registros.append({
                "fonte": nome, "tipo": fonte.get("tipo"), "modo": modo,
                "arquivo": detalhe.pop("_arquivo_registro"), **detalhe})
            continue
        # temporário sem extensão de dado: se a rodada morrer no meio, o
        # leitor do Bronze não lê metade como se fosse arquivo da tabela
        temporario = pasta / f".{nome}.{os.getpid()}.tmp"
        extensao = ".json"
        try:
            if fonte.get("tipo") == "api":
                dados, detalhe = _extrair_api(nome, fonte, raiz_projeto)
                temporario.write_text(
                    json.dumps(dados, ensure_ascii=False, default=str),
                    encoding="utf-8")
                detalhe = {**detalhe, "linhas": len(dados)}
            elif fonte.get("tipo") == "banco":
                detalhe = _extrair_banco(nome, fonte, raiz_projeto, temporario)
            elif fonte.get("tipo") == "nuvem":
                extensao, detalhe = _extrair_nuvem(
                    nome, fonte, temporario, cliente=cliente_nuvem)
            else:  # validação já barra; defesa em profundidade
                raise ErroFonteSistema(
                    f"fonte '{nome}': tipo {fonte.get('tipo')!r} desconhecido "
                    "(use api, banco ou nuvem)")
            if modo == "acumular":
                # versão antiga idêntica não vira duplicada: mesmo
                # conteúdo já no Bronze, nada novo a gravar
                sha_novo = hashlib.sha256(
                    temporario.read_bytes()).hexdigest()
                existente = next(
                    (p for p in sorted(pasta.glob(f"{nome}_*"))
                     if p.suffix.lower() in EXTENSOES_NUVEM
                     and hashlib.sha256(p.read_bytes()).hexdigest()
                     == sha_novo), None)
                if existente is not None:
                    destino = existente
                    detalhe = {**detalhe, "repetido": True}
                else:
                    carimbo = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                    destino = pasta / f"{nome}_{carimbo}{extensao}"
                    os.replace(temporario, destino)
            else:
                destino = pasta / f"{nome}{extensao}"
                os.replace(temporario, destino)
                # foto antiga (de acumular ou de outra extensão) não pode
                # continuar valendo junto e duplicar a leitura
                for antigo in pasta.glob(f"{nome}_*"):
                    if antigo.suffix.lower() in EXTENSOES_NUVEM:
                        antigo.unlink(missing_ok=True)
                for antigo in pasta.glob(f"{nome}.*"):
                    if antigo != destino and \
                            antigo.suffix.lower() in EXTENSOES_NUVEM:
                        antigo.unlink(missing_ok=True)
        finally:
            temporario.unlink(missing_ok=True)
        registros.append({"fonte": nome, "tipo": fonte.get("tipo"),
                          "modo": modo, "arquivo": destino.name, **detalhe})
    return registros
