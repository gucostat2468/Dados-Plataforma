"""Leitura segura dos YAMLs de configuração.

O ``yaml.safe_load`` cru tem três armadilhas para quem edita a configuração:

- erro de sintaxe sai como traceback técnico (``ScannerError``), sem dizer
  em linguagem simples o que corrigir;
- chave duplicada no mesmo mapa é aceita em silêncio e a última vence —
  um projeto/tabela declarado duas vezes some sem aviso;
- aninhamento profundo demais derruba com ``RecursionError`` e âncoras
  encadeadas (``&a``/``*a``) explodem quando a configuração é serializada
  depois (hash da versão, relatórios), mesmo o arquivo sendo pequeno.

Aqui a leitura devolve o mesmo objeto do ``safe_load``, mas qualquer um
desses casos vira :class:`YamlInvalido` com mensagem para a pessoa que
edita o arquivo. Tags ``!!python/...`` continuam recusadas (safe_load).
"""
from pathlib import Path

import yaml

PROFUNDIDADE_MAXIMA = 60
# nós expandidos (âncora conta a cada uso): configuração de verdade tem
# milhares; milhões é bomba de expansão, não configuração.
NOS_EXPANDIDOS_MAXIMO = 500_000
TAMANHO_MAXIMO_BYTES = 5_000_000


class YamlInvalido(ValueError):
    """YAML ilegível/inseguro, com mensagem em linguagem simples."""


class _LoaderSemDuplicadas(yaml.SafeLoader):
    """SafeLoader que recusa chave repetida no mesmo mapa."""


def _construir_mapa(loader, node, deep=False):
    chaves = []
    for chave_node, _ in node.value:
        if chave_node.tag == "tag:yaml.org,2002:merge":
            continue  # '<<' herda de âncora; sobrescrever herdado é legítimo
        chave = loader.construct_object(chave_node, deep=True)
        try:
            repetida = chave in chaves
        except TypeError:  # chave não-hasheável: o construtor padrão reclama
            repetida = False
        if repetida:
            raise YamlInvalido(
                f"chave {chave!r} declarada duas vezes no mesmo bloco "
                f"(linha {chave_node.start_mark.line + 1}): apague a "
                "declaração repetida — hoje a última venceria em silêncio")
        chaves.append(chave)
    loader.flatten_mapping(node)  # resolve o '<<' como o safe_load faz
    return yaml.SafeLoader.construct_mapping(loader, node, deep=deep)


_LoaderSemDuplicadas.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construir_mapa)


def _conferir_estrutura(dados, origem: str) -> None:
    """Profundidade, ciclo e expansão de âncoras, sem recursão."""
    # tamanho expandido por identidade, com memo: âncora compartilhada
    # conta a cada uso, mas o cálculo não reexpande o mesmo objeto.
    tamanhos: dict[int, int] = {}
    pilha = [(dados, 0, False)]
    em_curso: set[int] = set()
    while pilha:
        obj, profundidade, saindo = pilha.pop()
        if profundidade > PROFUNDIDADE_MAXIMA:
            raise YamlInvalido(
                f"{origem}: aninhamento fundo demais (mais de "
                f"{PROFUNDIDADE_MAXIMA} níveis) — confira a indentação")
        if not isinstance(obj, (dict, list)):
            continue
        oid = id(obj)
        if saindo:
            em_curso.discard(oid)
            filhos = obj.values() if isinstance(obj, dict) else obj
            total = 1 + sum(tamanhos.get(id(f), 1) for f in filhos
                            if isinstance(f, (dict, list)))
            total += sum(1 for f in filhos if not isinstance(f, (dict, list)))
            tamanhos[oid] = total
            if total > NOS_EXPANDIDOS_MAXIMO:
                raise YamlInvalido(
                    f"{origem}: âncoras (&nome/*nome) expandem a "
                    "configuração para milhões de itens — simplifique "
                    "as âncoras ou declare os blocos por extenso")
            continue
        if oid in tamanhos:
            continue
        if oid in em_curso:
            raise YamlInvalido(
                f"{origem}: âncora que aponta para ela mesma (ciclo) — "
                "quebre a referência circular")
        em_curso.add(oid)
        pilha.append((obj, profundidade, True))
        filhos = obj.values() if isinstance(obj, dict) else obj
        for filho in filhos:
            if isinstance(filho, (dict, list)):
                pilha.append((filho, profundidade + 1, False))


def carregar_yaml(caminho, *, padrao=None):
    """Lê um YAML de configuração; devolve ``padrao`` se o arquivo está vazio.

    Arquivo inexistente continua ``FileNotFoundError`` (quem chama decide);
    conteúdo inválido vira :class:`YamlInvalido` em linguagem simples.
    """
    p = Path(caminho)
    if p.stat().st_size > TAMANHO_MAXIMO_BYTES:
        raise YamlInvalido(
            f"{p}: arquivo de configuração grande demais "
            f"({p.stat().st_size // 1_000_000} MB) — configuração é texto "
            "curto; confira se o arquivo certo foi apontado")
    dados_brutos = p.read_bytes()
    if len(dados_brutos) > TAMANHO_MAXIMO_BYTES:
        raise YamlInvalido(
            f"{p}: arquivo de configuração grande demais "
            f"({len(dados_brutos) // 1_000_000} MB) — configuração é texto "
            "curto; confira se o arquivo certo foi apontado")
    try:
        texto = dados_brutos.decode("utf-8-sig")
    except UnicodeDecodeError as erro:
        raise YamlInvalido(
            f"{p}: não está em UTF-8 ({erro.reason} na posição "
            f"{erro.start}) — salve o arquivo como UTF-8 e rode de novo"
        ) from erro
    try:
        dados = yaml.load(texto, Loader=_LoaderSemDuplicadas)
    except YamlInvalido as erro:
        raise YamlInvalido(f"{p}: {erro}") from erro
    except RecursionError as erro:
        raise YamlInvalido(
            f"{p}: aninhamento fundo demais — confira a indentação"
        ) from erro
    except yaml.YAMLError as erro:
        marca = getattr(erro, "problem_mark", None)
        onde = f" (linha {marca.line + 1}, coluna {marca.column + 1})" if marca else ""
        problema = getattr(erro, "problem", None) or str(erro).splitlines()[0]
        raise YamlInvalido(
            f"{p}: YAML inválido{onde}: {problema}. Confira a indentação "
            "(espaços, nunca tabulação) e os dois-pontos de cada chave"
        ) from erro
    if dados is None:
        return padrao
    _conferir_estrutura(dados, str(p))
    return dados
