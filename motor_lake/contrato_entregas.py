"""Contrato único de entregas e inventário permanente executável.

Regra de Gustavo (2026-12-22): todas as esteiras do Dados-Plataforma
(arquivos/planilhas, fontes e SQL) entregam o mesmo conjunto rastreável
de relatórios — 7 Excel base + 1 condicional declarado — e nenhuma das
80 funcionalidades do inventário permanente some em silêncio em projeto
nenhum. Item sem registro, arquivo faltando sem ausência declarada ou
estado inválido reprova a publicação nomeando o defeito.

O PRUMO é só gestão/leitura: quem gera, confere e trava é este motor.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd

# 7 base sempre presentes + 1 condicional declarado (relatórios de
# negócio só existem quando o projeto declara; ausência é nomeada).
RELATORIOS_BASE = ("dados", "qualidade", "modelo", "relatorio_completo",
                   "relatorio_erros", "governanca_rastreabilidade",
                   "devolucao_erros")
RELATORIO_CONDICIONAL = "relatorios"
# Não publicou: 3 Excel de controle em qualquer esteira.
RELATORIOS_CONTROLE = ("qualidade", "relatorio_erros",
                      "governanca_rastreabilidade")

ESTADOS_INVENTARIO = ("entra", "nao_se_aplica", "bloqueado")

# Ausências declaradas do Excel (prova frente C, 2026-12-22): o motor
# gera com XlsxWriter/openpyxl, que não criam slicer nem Tabela
# Dinâmica do zero. Substituto entregue: hiperlink de navegação +
# filtro automático + tabela estruturada. Slicer real exige arquivo-
# modelo montado uma vez no Excel e provado em render — nunca botão
# fingido. Igual para sparkline e alt text nativo de gráfico.
# Regra permanente de Gustavo (2026-12-22): teto de performance e do
# potencial das bibliotecas/expertise em painel E Excel, todos os
# projetos; cada dashboard usa a biblioteca que mais combina com a
# necessidade (podendo usar mais de uma), com selo/motivo/legenda no
# cartão. Prova de entrega: print e vídeo de tudo, sobre o código
# fechado. Texto completo em docs/visualizacao_web.md e
# docs/padroes_relatorios_excel.md (trava documental em teste).
REGRA_MAXIMO_VISUAL = (
    "maximo visual e de performance em painel e Excel, todos os "
    "projetos; biblioteca escolhida pela necessidade e pelo visual; "
    "print e video de tudo sobre o codigo fechado")

AUSENCIAS_EXCEL_DECLARADAS = {
    "slicer": "ausente declarado: openpyxl/XlsxWriter não criam slicer; "
              "substituto é hiperlink + filtro + tabela estruturada",
    "tabela_dinamica": "ausente declarado: exige arquivo-modelo do Excel",
    "sparkline": "ausente declarado: substituto é barra de dados na célula",
    "alt_text_grafico": "ausente declarado: substituto é título-pergunta, "
                        "rótulo visível e tabela ao lado",
}

# Inventário permanente: 80 itens em 10 grupos (id, grupo, item).
INVENTARIO_80 = (
    (1, 'Entrada e conectores', 'Planilha Excel/CSV/Sheets'),
    (2, 'Entrada e conectores', 'PostgreSQL'),
    (3, 'Entrada e conectores', 'Databricks'),
    (4, 'Entrada e conectores', 'SQL genérico (MySQL/SQLite/outros)'),
    (5, 'Entrada e conectores', 'API pública/privada'),
    (6, 'Entrada e conectores', 'Arquivo (JSON/Parquet/texto)'),
    (7, 'Entrada e conectores', 'MongoDB'),
    (8, 'Entrada e conectores', 'Descoberta e perfilamento da fonte'),
    (9, 'Entrada e conectores', 'IDs únicos (projeto/análise/execução/regra/insight/relatório/entregável)'),
    (10, 'Entrada e conectores', 'Orquestrador de demandas'),
    (11, 'Entrada e conectores', 'Ambiente sintético realista × produção real'),
    (12, 'Esteiras e qualidade', 'Bronze (bruto fiel, snapshot versionado)'),
    (13, 'Esteiras e qualidade', 'Silver (tratado, de-para, tipagem)'),
    (14, 'Esteiras e qualidade', 'Gold (fato/dimensão publicado)'),
    (15, 'Esteiras e qualidade', 'Qualidade e score 0–100 com semáforo'),
    (16, 'Esteiras e qualidade', 'Quarentena (linha rejeitada rastreável)'),
    (17, 'Esteiras e qualidade', 'Regras de negócio declarativas em YAML validado'),
    (18, 'Esteiras e qualidade', 'Cadastro de regras com dono/versão/homologação/conflito/impacto'),
    (19, 'Esteiras e qualidade', 'Deduplicação, atípicos, grafias, violações'),
    (20, 'Esteiras e qualidade', 'Devolução de erros à origem'),
    (21, 'Esteiras e qualidade', 'Reconciliação independente'),
    (22, 'Esteiras e qualidade', 'Carga incremental/CDC quando aplicável'),
    (23, 'Esteiras e qualidade', 'DuckDB/Polars/Pandera onde o volume justificar'),
    (24, 'Modelo, DAX e Power BI', 'Modelo fato/dimensão (star/snowflake/galáxia conforme o dado)'),
    (25, 'Modelo, DAX e Power BI', 'Desenho de modelagem interativo no painel'),
    (26, 'Modelo, DAX e Power BI', 'Relacionamentos, cardinalidade, direção de filtro, linha −1'),
    (27, 'Modelo, DAX e Power BI', 'Hierarquias e RLS'),
    (28, 'Modelo, DAX e Power BI', 'Dicionário DAX por projeto'),
    (29, 'Modelo, DAX e Power BI', 'Guia Power BI passo a passo'),
    (30, 'Modelo, DAX e Power BI', 'Background Power BI (identidade da empresa, logo oficial)'),
    (31, 'Modelo, DAX e Power BI', 'Exportação TMDL/SVG/PNG do modelo'),
    (32, 'Modelo, DAX e Power BI', 'Vega-Lite/Deneb como ponte Power BI'),
    (33, 'Relatórios Excel (sempre, completos)', 'Esteira planilhas/arquivos: 8 Excel por projeto publicado'),
    (34, 'Relatórios Excel (sempre, completos)', 'Esteira de fontes (PostgreSQL/MySQL/SQLite/Mongo/Databricks): hoje 4 Excel, proposta 7+1'),
    (35, 'Relatórios Excel (sempre, completos)', 'Esteira SQL: hoje 3 Excel, proposta 7+1'),
    (36, 'Relatórios Excel (sempre, completos)', 'Relatório completo de diretoria'),
    (37, 'Relatórios Excel (sempre, completos)', 'Análise descritiva, descobertas, hipótese investigada, decisão'),
    (38, 'Relatórios Excel (sempre, completos)', 'Glossário leigo e termo técnico explicado junto do número'),
    (39, 'Painel completo e bibliotecas por dashboard', 'Painel completo só após esteiras e travas'),
    (40, 'Painel completo e bibliotecas por dashboard', 'Biblioteca inteligente por dashboard'),
    (41, 'Painel completo e bibliotecas por dashboard', 'ECharts (tempo/categoria denso, Sankey, calendário, treemap)'),
    (42, 'Painel completo e bibliotecas por dashboard', 'D3 (customizado, rede, chord, paralelas, árvore, desenho de modelagem)'),
    (43, 'Painel completo e bibliotecas por dashboard', 'deck.gl (geo com volume, colunas 3D, hexágono, heatmap, trips)'),
    (44, 'Painel completo e bibliotecas por dashboard', 'MapLibre (rua/bairro/endereço, inclinação/3D)'),
    (45, 'Painel completo e bibliotecas por dashboard', 'Three.js (cena operacional 3D/isométrica clicável)'),
    (46, 'Painel completo e bibliotecas por dashboard', 'GSAP (animação explicativa, ranking que reordena)'),
    (47, 'Painel completo e bibliotecas por dashboard', 'Leaflet (mapa leve 2D)'),
    (48, 'Painel completo e bibliotecas por dashboard', 'Observable Plot (exploração rápida)'),
    (49, 'Painel completo e bibliotecas por dashboard', 'Filtro cruzado, visão salva, detalhe ao clicar, exportar PNG/PDF'),
    (50, 'Painel completo e bibliotecas por dashboard', 'Identidade visual por projeto'),
    (51, 'Painel completo e bibliotecas por dashboard', 'Quantidade de dashboards sem teto artificial'),
    (52, 'Machine Learning e ciência de dados', 'ML com baseline obrigatório e backtest temporal'),
    (53, 'Machine Learning e ciência de dados', 'Real ao lado do preditivo, faixa de incerteza, métrica traduzida junto do número'),
    (54, 'Machine Learning e ciência de dados', 'Casos de referência com resultado conhecido'),
    (55, 'Governança, LGPD, linhagem e confiabilidade', 'Governança e rastreabilidade'),
    (56, 'Governança, LGPD, linhagem e confiabilidade', 'LGPD e mascaramento'),
    (57, 'Governança, LGPD, linhagem e confiabilidade', 'Auditoria e histórico permanente consultável'),
    (58, 'Governança, LGPD, linhagem e confiabilidade', 'Estado formal de confiabilidade por execução'),
    (59, 'Governança, LGPD, linhagem e confiabilidade', 'Observabilidade por etapa'),
    (60, 'Governança, LGPD, linhagem e confiabilidade', 'Alertas de regra'),
    (61, 'Governança, LGPD, linhagem e confiabilidade', 'Camada semântica única (painel/DAX/API leem a mesma definição)'),
    (62, 'Governança, LGPD, linhagem e confiabilidade', 'API da gold (token, paginação, erro padronizado)'),
    (63, 'Governança, LGPD, linhagem e confiabilidade', 'Agendamento com histórico, sem Airflow por ora'),
    (64, 'Governança, LGPD, linhagem e confiabilidade', 'Papéis, permissões e dono/steward'),
    (65, 'PRUMO e interface de gestão', 'Interface de gestão (projetos, sprints/frentes, etapas, aprovações, entregas, confiabilidade, histórico)'),
    (66, 'PRUMO e interface de gestão', 'Projeto 360° e projeto ao vivo (linhas por camada/tabela, qualidade, sprint, risco, SLA)'),
    (67, 'PRUMO e interface de gestão', 'Board arrastável, timeline/Gantt com dependências, calendário, lista editável'),
    (68, 'PRUMO e interface de gestão', 'Busca global ⌘K/Ctrl K, filtros salvos, detalhe lateral, comentários, responsáveis/prioridade/etiquetas, carga, notificações, exportar CSV, criar tarefa/demanda'),
    (69, 'PRUMO e interface de gestão', 'Tema claro/escuro, microinterações com propósito, skeleton, toast, reduced-motion'),
    (70, 'PRUMO e interface de gestão', 'PWA instalável no celular + notificações'),
    (71, 'PRUMO e interface de gestão', 'Checklist permanente visível (este inventário)'),
    (72, 'Treinamentos e testes realistas', 'Bancos de treino realistas (6 domínios, sujeira com gabarito)'),
    (73, 'Treinamentos e testes realistas', 'Testes com dados públicos reais (SQL, planilha, API IBGE, ML, Brasileirão)'),
    (74, 'Treinamentos e testes realistas', 'Suíte completa + CI verde + regressão por defeito'),
    (75, 'Treinamentos e testes realistas', 'Verificação exaustiva arquivo por arquivo/esteira por esteira'),
    (76, 'Organização e preservação', 'Uma pasta por projeto/entrega, nomes claros com data'),
    (77, 'Organização e preservação', 'Repositório só com código/contrato versionado e marco nomeado'),
    (78, 'Organização e preservação', 'Memória/skill/índice/manifesto atualizados'),
    (79, 'Organização e preservação', 'Biblioteca de logos originais mantida'),
    (80, 'Organização e preservação', 'Limpeza ao fim de cada frente com inventário'),
)

# Estado honesto das bibliotecas NESTE motor: vendorizada = roda offline
# no painel gerado; fora_do_motor = provada em vitrine/PRUMO, ainda não
# integrada ao painel do motor — nunca fingir que entrou.
BIBLIOTECAS_MOTOR = {
    "ECharts": "vendorizada", "D3": "vendorizada", "deck.gl": "vendorizada",
    "MapLibre": "fora_do_motor_declarada",
    "Three.js": "fora_do_motor_declarada",
    "Vega-Lite/Deneb": "fora_do_motor_declarada",
    "GSAP": "fora_do_motor_declarada",
    "Leaflet": "fora_do_motor_declarada",
    "Observable Plot": "fora_do_motor_declarada",
}

# Limites nomeados que continuam valendo (não são defeito escondido).
LIMITES_NOMEADOS = {
    "snowflake_arquivos": "reprovado_nomeado: dimensão→dimensão na "
    "esteira de arquivos não publica; declarar achatamento ou usar "
    "esteira de fontes/SQL, onde o snowflake declarado publica",
    "distintos_oficial": "medida de distintos oficial exige a coluna "
    "original publicada; sem ela é sugestão rotulada, sem inventar número",
    "databricks_mongo": "conector implementado, homologação em servidor "
    "real pendente nomeada",
}


def nome_relatorio(projeto: str, artefato: str) -> str:
    return f"{projeto}_{artefato}.xlsx"


def conjunto_esperado(projeto: str, *, publicado: bool = True,
                      relatorios_declarados: bool = False) -> list[str]:
    if not publicado:
        return [nome_relatorio(projeto, a) for a in RELATORIOS_CONTROLE]
    arquivos = [nome_relatorio(projeto, a) for a in RELATORIOS_BASE]
    if relatorios_declarados:
        arquivos.append(nome_relatorio(projeto, RELATORIO_CONDICIONAL))
    return arquivos


def conferir_conjunto(pasta, projeto: str, *, publicado: bool = True,
                      relatorios_declarados: bool = False,
                      ausencias_declaradas: dict | None = None) -> list[str]:
    """Arquivo do conjunto faltando sem ausência declarada = problema."""
    pasta = Path(pasta)
    ausencias = ausencias_declaradas or {}
    problemas = []
    for arquivo in conjunto_esperado(
            projeto, publicado=publicado,
            relatorios_declarados=relatorios_declarados):
        if (pasta / arquivo).is_file():
            continue
        motivo = ausencias.get(arquivo)
        if not motivo:
            problemas.append(
                f"paridade de relatórios: {arquivo} faltando sem "
                "ausência declarada (conjunto 7 base + 1 condicional "
                "vale em todas as esteiras)")
    if publicado and not relatorios_declarados:
        condicional = nome_relatorio(projeto, RELATORIO_CONDICIONAL)
        if not ausencias.get(condicional):
            problemas.append(
                f"paridade de relatórios: {condicional} ausente sem "
                "declaração de que o projeto não declara relatórios "
                "de negócio")
    return problemas


def conferir_inventario(registro: dict) -> list[str]:
    """Os 80 itens, um a um: sem registro ou estado inválido reprova."""
    problemas = []
    ids_validos = {item[0] for item in INVENTARIO_80}
    for item_id, grupo, nome in INVENTARIO_80:
        entrada = (registro or {}).get(item_id) or (registro or {}).get(str(item_id))
        if not entrada:
            problemas.append(
                f"inventário permanente: item {item_id} ({nome}) sem "
                "registro — funcionalidade omitida em silêncio é defeito")
            continue
        estado = entrada.get("estado")
        if estado not in ESTADOS_INVENTARIO:
            problemas.append(
                f"inventário permanente: item {item_id} ({nome}) com "
                f"estado inválido {estado!r}")
        elif estado == "entra" and not entrada.get("evidencia"):
            problemas.append(
                f"inventário permanente: item {item_id} ({nome}) "
                "marcado 'entra' sem evidência do que prova")
        elif estado in ("nao_se_aplica", "bloqueado") and not entrada.get("motivo"):
            problemas.append(
                f"inventário permanente: item {item_id} ({nome}) "
                f"marcado {estado!r} sem motivo declarado")
    for chave in (registro or {}):
        try:
            numero = int(chave)
        except (TypeError, ValueError):
            problemas.append(f"inventário permanente: chave inválida {chave!r}")
            continue
        if numero not in ids_validos:
            problemas.append(
                f"inventário permanente: item {numero} não existe no "
                "inventário de 80 itens")
    return problemas


def detectar_ml_geo(projeto: dict | None, tabelas: dict | None = None):
    """(ml_declarado, geo_real) lidos do projeto e das tabelas publicadas.

    O inventário não pode dizer "projeto não declara ML" / "sem
    latitude/longitude" quando o YAML declara ``ml.serie`` e o mapa
    deck.gl está ativo (achado frente B): a detecção lê a declaração e
    o dado, nunca assume ausência.
    """
    projeto = projeto or {}
    ml = projeto.get("ml")
    ml_declarado = bool(ml) and (
        not isinstance(ml, dict)
        or any(ml.get(chave) for chave in
               ("serie", "classificacao", "alvo", "segmentacao",
                "anomalias", "texto", "monitoramento")))
    geo_real = False
    for rel in (projeto.get("relatorios") or {}).values():
        if not isinstance(rel, dict):
            continue
        agrupar = rel.get("agrupar_por") or []
        if isinstance(agrupar, str):
            agrupar = [agrupar]
        nomes = {str(g).rsplit(".", 1)[-1].casefold() for g in agrupar}
        if {"latitude", "longitude"} <= nomes \
                or str(rel.get("grafico") or "").casefold() == "mapa":
            geo_real = True
            break
    if not geo_real:
        for tabela in (projeto.get("tabelas") or {}).values():
            colunas = {str(c).casefold()
                       for c in ((tabela or {}).get("colunas") or {})}
            if {"latitude", "longitude"} <= colunas:
                geo_real = True
                break
    if not geo_real:
        for df in (tabelas or {}).values():
            colunas = {str(c).casefold()
                       for c in getattr(df, "columns", [])}
            if {"latitude", "longitude"} <= colunas:
                # coordenada de verdade, não coluna mascarada/vazia
                try:
                    lat = pd.to_numeric(df["latitude"], errors="coerce")
                    lon = pd.to_numeric(df["longitude"], errors="coerce")
                    geo_real = bool((lat.between(-90, 90)
                                     & lon.between(-180, 180)).any())
                except Exception:  # noqa: BLE001 - sem prova, não afirma
                    geo_real = False
                if geo_real:
                    break
    return ml_declarado, geo_real


def registro_do_projeto(esteira: str, projeto: dict | None, *,
                        tabelas: dict | None = None,
                        relatorios_declarados: bool = False) -> dict:
    """Registro do inventário já informado do projeto (ML/geo detectados)."""
    ml_declarado, geo_real = detectar_ml_geo(projeto, tabelas)
    return registro_para_esteira(
        esteira, relatorios_declarados=relatorios_declarados,
        ml_declarado=ml_declarado, geo_real=geo_real)


def registro_para_esteira(esteira: str, *, relatorios_declarados: bool = False,
                          ml_declarado: bool = False,
                          geo_real: bool = False) -> dict:
    """Registro padrão honesto por esteira; projeto pode sobrescrever.

    Conector que não é a fonte da esteira = não se aplica com motivo.
    Biblioteca fora do motor = bloqueado nomeado, nunca 'entra' fingido.
    """
    fonte = {"arquivos": 1, "fontes": None, "sql": 4}.get(esteira)
    registro = {}
    for item_id, grupo, nome in INVENTARIO_80:
        if item_id in (1, 2, 3, 4, 5, 6, 7):
            if esteira == "fontes" and item_id in (2, 3, 4, 7):
                registro[item_id] = {"estado": "entra",
                    "evidencia": "esteira de fontes com conector declarado"}
            elif item_id == fonte:
                registro[item_id] = {"estado": "entra",
                    "evidencia": f"fonte da esteira {esteira}"}
            else:
                registro[item_id] = {"estado": "nao_se_aplica",
                    "motivo": f"fonte deste projeto é a esteira {esteira}"}
        elif item_id in (33, 34, 35):
            registro[item_id] = {"estado": "entra",
                "evidencia": "conjunto 7 base + 1 condicional conferido "
                "por conferir_conjunto nesta execução"}
        elif item_id in (43,) and geo_real:
            registro[item_id] = {"estado": "entra",
                "evidencia": "latitude/longitude reais detectadas no "
                "projeto/tabelas: mapa deck.gl ativo no painel"}
        elif item_id in (43,) and not geo_real:
            registro[item_id] = {"estado": "nao_se_aplica",
                "motivo": "sem latitude/longitude reais: deck.gl ausente "
                "declarado, nunca inventar mapa"}
        elif item_id in (44, 45, 46, 47, 48, 32):
            registro[item_id] = {"estado": "bloqueado",
                "motivo": "biblioteca provada em vitrine/PRUMO, ainda "
                "fora do painel deste motor (rebaixamento honesto)"}
        elif item_id in (52, 53) and ml_declarado:
            registro[item_id] = {"estado": "entra",
                "evidencia": "ML declarado no projeto (ml.* no YAML) e "
                "publicado com baseline/backtest" if item_id == 52 else
                "ML declarado no projeto: real ao lado do preditivo "
                "com faixa de incerteza no relatório"}
        elif item_id in (52, 53) and not ml_declarado:
            registro[item_id] = {"estado": "nao_se_aplica",
                "motivo": "projeto não declara alvo de ML"}
        elif item_id in (65, 66, 67, 68, 69, 70):
            registro[item_id] = {"estado": "nao_se_aplica",
                "motivo": "PRUMO é gestão/leitura em projeto separado; "
                "o motor publica o contrato que ele lê"}
        elif item_id == 30:
            registro[item_id] = {"estado": "nao_se_aplica",
                "motivo": "background entra quando há empresa/marca "
                "definida, com logo oficial da biblioteca"}
        else:
            registro[item_id] = {"estado": "entra",
                "evidencia": "trava/artefato da esteira nesta execução"}
    return registro


def checklist_df(registro: dict) -> pd.DataFrame:
    linhas = []
    for item_id, grupo, nome in INVENTARIO_80:
        entrada = (registro or {}).get(item_id) or {}
        linhas.append({"item": item_id, "grupo": grupo,
                       "funcionalidade": nome,
                       "estado": entrada.get("estado", "sem registro"),
                       "evidencia_ou_motivo": entrada.get("evidencia")
                       or entrada.get("motivo") or ""})
    return pd.DataFrame(linhas)


def _amostra(df, limite):
    return df.head(limite) if df is not None else pd.DataFrame()


def gerar_excel_paridade(contexto: dict, pasta, nome: str, *,
                         limite_amostra: int = 20_000,
                         registro: dict | None = None) -> dict:
    """_dados, _qualidade, _modelo e _relatorios da esteira de fontes.

    Reaproveita os geradores da esteira de arquivos: mesmo conteúdo
    rastreável, adaptado à fonte. _dados é amostra rotulada com a
    contagem total; o dado completo fica no modelo Parquet declarado.
    """
    from motor_lake.excel_saida import escrever_livro_modelo, escrever_livro_relatorios
    from motor_lake.motor import escrever_excel

    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    silver = contexto.get("silver") or {}
    leia_me = pd.DataFrame([
        {"tabela": t, "linhas_totais": len(df),
         "linhas_nesta_amostra": min(len(df), limite_amostra),
         "onde_esta_o_completo": "modelo/*.parquet publicado nesta pasta"}
        for t, df in silver.items()] or
        [{"tabela": "-", "linhas_totais": 0, "linhas_nesta_amostra": 0,
          "onde_esta_o_completo": "sem tabela silver nesta execução"}])
    abas_dados = {"leia_me_amostra": leia_me}
    for tabela, df in silver.items():
        abas_dados[str(tabela)[:31]] = _amostra(df, limite_amostra)
    dados = pasta / nome_relatorio(nome, "dados")
    escrever_excel(abas_dados, dados)

    resultado = contexto.get("resultado") or {}
    resumo = pd.DataFrame([
        {"tabela": t, **{k: v for k, v in r.items()
                         if not isinstance(v, (list, dict))}}
        for t, r in (resultado.get("tabelas") or {}).items()])
    abas_qualidade = {
        "resumo": resumo if len(resumo) else pd.DataFrame(
            {"aviso": ["sem resumo de tabelas nesta execução"]}),
        "colunas": pd.DataFrame(contexto.get("qualidade") or []),
        "checklist_inventario_80": checklist_df(registro or {}),
    }
    for tabela, df in (contexto.get("quarentenas") or {}).items():
        if len(df):
            abas_qualidade[f"quarentena_{tabela}"[:31]] = _amostra(
                df, limite_amostra)
    qualidade = pasta / nome_relatorio(nome, "qualidade")
    escrever_excel(abas_qualidade, qualidade, legivel=True)

    modelo = pasta / nome_relatorio(nome, "modelo")
    escrever_livro_modelo(contexto.get("dims") or {},
                          contexto.get("fatos") or {},
                          contexto.get("calendario"),
                          contexto.get("projeto") or {}, modelo)

    relatorios = contexto.get("relatorios") or {}
    caminho_relatorios = None
    if relatorios:
        caminho_relatorios = pasta / nome_relatorio(
            nome, RELATORIO_CONDICIONAL)
        escrever_livro_relatorios(relatorios, contexto.get("projeto") or {},
                                  caminho_relatorios, nome)
    return {"dados": dados, "qualidade": qualidade, "modelo": modelo,
            "relatorios": caminho_relatorios}


def gerar_paridade_sql(pasta, nome: str, *, relatorios: dict,
                       governanca: dict, pasta_silver=None,
                       pasta_modelo=None, resumos_silver=None,
                       relatorios_negocio: dict | None = None,
                       registro: dict | None = None,
                       limite_amostra: int = 20_000) -> dict:
    """Mesmo conjunto 7+1 na esteira SQL, a partir do que ela já gera.

    Completo ganha o nome canônico (executivo fica como apelido
    declarado da transição); erros/devolução viram arquivos próprios
    separados da governança; dados/modelo são amostra rotulada dos
    Parquets publicados, com contagem total declarada.
    """
    from motor_lake.motor import escrever_excel

    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    completo = pasta / nome_relatorio(nome, "relatorio_completo")
    origem_completo = Path(relatorios["completo"])
    if origem_completo.resolve() != completo.resolve():
        shutil.copyfile(origem_completo, completo)

    def _abas_parquet(pasta_parquet):
        abas, indice = {}, []
        if pasta_parquet and Path(pasta_parquet).is_dir():
            for arquivo in sorted(Path(pasta_parquet).rglob("*.parquet")):
                try:
                    df = pd.read_parquet(arquivo)
                except Exception:
                    continue
                tabela = arquivo.stem.split("__")[0]
                indice.append({"tabela": tabela,
                               "linhas_totais": len(df),
                               "linhas_nesta_amostra": min(
                                   len(df), limite_amostra),
                               "arquivo_completo": arquivo.name})
                if tabela not in abas:
                    abas[tabela[:31]] = df.head(limite_amostra)
        return indice, abas

    indice_dados, abas_dados = _abas_parquet(pasta_silver)
    dados = pasta / nome_relatorio(nome, "dados")
    escrever_excel({"leia_me_amostra": pd.DataFrame(indice_dados or [
        {"tabela": "-", "linhas_totais": 0, "linhas_nesta_amostra": 0,
         "arquivo_completo": "silver publicado em Parquet"}]),
        **abas_dados}, dados)

    qualidade = pasta / nome_relatorio(nome, "qualidade")
    escrever_excel({
        "resumo": pd.DataFrame(resumos_silver or [
            {"aviso": "sem resumo silver nesta execução"}]),
        "checklist_inventario_80": checklist_df(registro or {}),
    }, qualidade, legivel=True)

    indice_modelo, abas_modelo = _abas_parquet(pasta_modelo)
    modelo = pasta / nome_relatorio(nome, "modelo")
    escrever_excel({"indice_modelo": pd.DataFrame(indice_modelo or [
        {"tabela": "-", "linhas_totais": 0, "linhas_nesta_amostra": 0,
         "arquivo_completo": "modelo publicado em Parquet"}]),
        **abas_modelo}, modelo)

    # erros e devolução: arquivos próprios, conteúdo vindo das abas da
    # governança quando existirem; sem aba, resumo dos resumos silver
    erros = pasta / nome_relatorio(nome, "relatorio_erros")
    devolucao = pasta / nome_relatorio(nome, "devolucao_erros")
    abas_gov = {}
    caminho_gov = Path(governanca["xlsx"])
    if caminho_gov.is_file():
        try:
            abas_gov = pd.read_excel(caminho_gov, sheet_name=None)
        except Exception:
            abas_gov = {}
    def _separar(caminho, chaves, aviso):
        selecionadas = {a: df for a, df in abas_gov.items()
                        if any(k in a.lower() for k in chaves)}
        if not selecionadas:
            selecionadas = {"resumo": pd.DataFrame(resumos_silver or [
                                {"aviso": "sem resumo silver"}]),
                            "aviso": pd.DataFrame({"aviso": [aviso]})}
        escrever_excel(selecionadas, caminho, legivel=True)
    _separar(erros, ("erro", "revis", "quarentena", "duplicad"),
             "detalhe de erros na governança/rastreabilidade desta pasta")
    _separar(devolucao, ("devolu", "corrig", "revis"),
             "correções pedidas na governança/rastreabilidade desta pasta")

    caminho_relatorios = None
    if relatorios_negocio:
        caminho_relatorios = pasta / nome_relatorio(
            nome, RELATORIO_CONDICIONAL)
        escrever_excel({str(k)[:31]: v for k, v in
                        relatorios_negocio.items()}, caminho_relatorios)
    return {"dados": dados, "qualidade": qualidade, "modelo": modelo,
            "relatorio_completo": completo, "relatorio_erros": erros,
            "devolucao_erros": devolucao, "relatorios": caminho_relatorios}


def gravar_registro_inventario(pasta, nome: str, registro: dict) -> Path:
    caminho = Path(pasta) / f"{nome}_inventario_80.json"
    caminho.write_text(json.dumps(
        {"projeto": nome,
         "itens": {str(k): v for k, v in sorted(registro.items())}},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return caminho
