"""Validação de entrada dos YAMLs de configuração (Fase 3).

A configuração é a porta de entrada de cada demanda nova: um erro de YAML
precisa falhar em segundos, apontando o campo exato, e não no meio da
execução depois de processar metade dos dados.

Princípios:
- Erros são devolvidos como lista de textos com o caminho completo do campo
  (ex.: ``projetos.aurora_vendas.tabelas.vendas.colunas.valor.tipo``).
- Chaves desconhecidas são aceitas (a plataforma evolui por configuração);
  o que se valida é estrutura, tipo, valores permitidos e referências
  entre blocos (dimensão aponta para tabela existente, relatório aponta
  para fato existente etc.).
- Nenhuma regra de negócio de um projeto específico mora aqui: os valores
  permitidos são os do motor, e projeto novo entra só com configuração.
"""
import math
import re

TIPOS_COLUNA = {"texto", "numero", "inteiro", "data", "email", "telefone", "cpf", "booleano"}
GRAFICOS = {"linha", "barras", "heatmap", "tabela", "empilhado", "mapa"}
FORMATOS = {"moeda", "percentual", "inteiro", "decimal"}
AGREGACOES = {"soma", "media", "minimo", "maximo", "contagem", "distintos", "percentual",
              "unico"}
TIPOS_FONTE = {"banco", "api"}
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


def _checar_pct(problemas, caminho, valor):
    if valor is not None and (not _eh_numero(valor) or not 0 <= valor <= 100):
        problemas.append(f"{caminho}: precisa ser um número entre 0 e 100 (veio {valor!r})")


def _checar_faixas(problemas, caminho, faixas):
    if not isinstance(faixas, list) or not faixas:
        problemas.append(f"{caminho}: precisa ser uma lista de faixas não vazia")
        return
    anterior = None
    for i, faixa in enumerate(faixas):
        if not isinstance(faixa, dict) or not faixa.get("rotulo"):
            problemas.append(f"{caminho}[{i}]: faixa precisa de 'rotulo'")
            continue
        ate = faixa.get("ate")
        if ate is not None:
            if not _eh_numero(ate):
                problemas.append(f"{caminho}[{i}].ate: precisa ser número (veio {ate!r})")
            elif anterior is not None and ate <= anterior:
                problemas.append(f"{caminho}[{i}].ate: faixas precisam estar em ordem crescente")
            else:
                anterior = ate


def _validar_regras(problemas, caminho, regras, tabelas=None):
    """Regras declarativas (anti-adivinhação): estrutura validada antes de rodar."""
    if regras is None:
        return
    from motor_lake.qualidade import validar_regras
    problemas += validar_regras(regras, tabelas=tabelas, caminho=caminho)


def validar_projetos(projetos) -> list[str]:
    """Valida o conteúdo de config/projetos.yaml. Devolve lista de problemas."""
    problemas = []
    if not isinstance(projetos, dict) or not projetos:
        return ["projetos: precisa ser um mapa de projetos não vazio"]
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
            for campo in ("senha", "password", "token", "secret"):
                if fonte.get(campo):
                    problemas.append(f"{cf}.{campo}: credencial não vai no YAML; "
                                     "use o nome da variável no .env")
            url_fonte = str(fonte.get("url") or "")
            if "://" in url_fonte and "@" in url_fonte.split("://", 1)[1].split("/", 1)[0]:
                problemas.append(f"{cf}.url: URL com usuário/senha não vai no YAML; "
                                 "use 'conexao' com o nome da variável no .env")
            for campo in ("conexao", "token_env"):
                if fonte.get(campo) and not _ENV.match(str(fonte[campo])):
                    problemas.append(f"{cf}.{campo}: precisa ser o NOME da variável no .env "
                                     "(maiúsculas), nunca a senha/URL com segredo")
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
                if valor is not None and (not isinstance(valor, int) or valor < 1):
                    problemas.append(f"{base}.ml.serie.{campo}: inteiro >= 1")
        tabelas = projeto.get("tabelas")
        if not isinstance(tabelas, dict) or not tabelas:
            problemas.append(f"{base}.tabelas: projeto precisa declarar pelo menos uma tabela")
            continue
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
                if texto_padrao.startswith(("/", "\\")) or ".." in texto_padrao.split("/"):
                    problemas.append(f"{ct}.arquivos: padrão {padrao!r} sai da pasta do "
                                     "projeto no Bronze; use só o nome/padrão do arquivo")
            if "remover_linha_total" in tabela and not isinstance(tabela["remover_linha_total"], bool):
                problemas.append(f"{ct}.remover_linha_total: precisa ser true ou false")
            if "lista" in tabela and not isinstance(tabela["lista"], str):
                problemas.append(f"{ct}.lista: precisa ser o caminho da lista no JSON (texto)")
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
            for nd, derivada in _mapa(problemas, f"{ct}.derivadas",
                                      tabela.get("derivadas")).items():
                cd = f"{ct}.derivadas.{nd}"
                if not isinstance(derivada, dict) or not derivada.get("coluna"):
                    problemas.append(f"{cd}: derivada precisa declarar 'coluna'")
                    continue
                if derivada["coluna"] not in colunas:
                    problemas.append(f"{cd}.coluna: '{derivada['coluna']}' não está em colunas")
                _checar_faixas(problemas, f"{cd}.faixas", derivada.get("faixas"))
        modelo = _mapa(problemas, f"{base}.modelo", projeto.get("modelo"))
        dimensoes = _mapa(problemas, f"{base}.modelo.dimensoes", modelo.get("dimensoes"))
        fatos = _mapa(problemas, f"{base}.modelo.fatos", modelo.get("fatos"))
        for nd, dim in dimensoes.items():
            cd = f"{base}.modelo.dimensoes.{nd}"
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
            if not isinstance(fato, dict) or fato.get("tabela") not in tabelas:
                problemas.append(f"{cf}.tabela: precisa apontar para uma tabela declarada "
                                 f"(veio {(fato or {}).get('tabela')!r})")
                continue
            if not _lista(fato.get("grao")):
                problemas.append(f"{cf}.grao: fato precisa declarar o grão (o que é uma linha)")
            for dim in _lista(fato.get("dimensoes")):
                if dim not in dimensoes:
                    problemas.append(f"{cf}.dimensoes: dimensão '{dim}' não declarada")
            _checar_pct(problemas, f"{cf}.limite_orfas_pct", fato.get("limite_orfas_pct"))
        for nr, relatorio in _mapa(problemas, f"{base}.relatorios",
                                   projeto.get("relatorios")).items():
            cr = f"{base}.relatorios.{nr}"
            if not isinstance(relatorio, dict):
                problemas.append(f"{cr}: relatório precisa ser um mapa")
                continue
            if relatorio.get("fato") and fatos and relatorio["fato"] not in fatos:
                problemas.append(f"{cr}.fato: fato '{relatorio['fato']}' não declarado no modelo")
            if relatorio.get("grafico") and relatorio["grafico"] not in GRAFICOS:
                problemas.append(f"{cr}.grafico: use um de {sorted(GRAFICOS)}")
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
        tabelas_conhecidas = {nt: list((t or {}).get("colunas") or {})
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
            if valor is not None and (not _eh_numero(valor) or valor <= 0):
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
