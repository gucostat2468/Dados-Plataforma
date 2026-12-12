"""Caça a defeitos, rodadas 11-15: regressões de cada frente."""
import copy

import pytest


def _projeto_base():
    return {"p": {
        "tabelas": {"t": {"arquivos": "t.csv", "chave": "id", "colunas": {
            "id": {"tipo": "inteiro"}, "valor": {"tipo": "numero"},
            "data": {"tipo": "data"}, "cat": {"tipo": "texto"}}}},
        "modelo": {
            "dimensoes": {"dim_cat": {"tabela": "t", "chave": "cat"}},
            "fatos": {"fato": {"tabela": "t", "grao": ["id"], "data": "data",
                               "dimensoes": ["dim_cat"], "medidas": ["valor"],
                               "degeneradas": ["cat"]}}},
        "relatorios": {"r": {"fato": "fato", "agrupar_por": ["dim_cat.cat"],
                             "medidas": {"total": {"soma": "valor",
                                                   "formato": "moeda"}}}}}}


# --- Rodada 11: configuração contraditória/typo/referência quebrada ---

def test_rodada11_config_valida_continua_valida_e_typos_reprovam():
    from motor_lake.validacao_config import validar_projetos
    assert validar_projetos(_projeto_base()) == []
    for mutacao in (
            lambda p: p.update(limite_quarentena=9),
            lambda p: p["tabelas"]["t"]["colunas"]["valor"].update(tippo="numero"),
            lambda p: p.update(privacidade={"mascarar_automaticoo": True}),
            lambda p: p.update(eventos={"herdar": "x.yaml", "feriados_brr": True})):
        projeto = _projeto_base()
        mutacao(projeto["p"])
        problemas = validar_projetos(projeto)
        assert any("você quis dizer" in x for x in problemas), problemas


def test_rodada11_referencias_quebradas_reprovam_com_campo_exato():
    from motor_lake.validacao_config import validar_projetos
    mutacoes = [
        lambda p: p["relatorios"]["r"].update(agrupar_por=["xyz"]),
        lambda p: p["relatorios"]["r"]["medidas"].update(total={"soma": "nao"}),
        lambda p: p["relatorios"]["r"]["medidas"].update(
            total={"soma": "valor", "media": "valor"}),
        lambda p: p["relatorios"]["r"].update(
            calculadas={"x": {"expressao": "total / nao +"}}),
        lambda p: p["relatorios"]["r"].update(filtro="status == 'x'"),
        lambda p: p["relatorios"]["r"].update(principal="nao"),
        lambda p: p["modelo"]["fatos"]["fato"].update(data="cat"),
        lambda p: p["modelo"]["fatos"]["fato"].update(medidas=["nao"]),
        lambda p: p["modelo"]["dimensoes"]["dim_cat"].update(atributos=["nao"]),
        lambda p: p.update(privacidade={"mascarar": ["nao_existe"]}),
        lambda p: p.update(ml={"serie": {"tabela": "nao", "data": "x",
                                         "valor": "y", "horizonte": True}}),
        lambda p: p.update(analise={"fluxo": {"tabela": "t", "entrada": "nao",
                                              "saida": "data"}}),
    ]
    for mutacao in mutacoes:
        projeto = _projeto_base()
        mutacao(projeto["p"])
        assert validar_projetos(projeto), mutacao


def test_rodada11_valores_impossiveis_reprovam():
    from motor_lake.validacao_config import validar_bancos, validar_projetos
    mutacoes = [
        lambda p: p["tabelas"]["t"]["colunas"]["valor"].update(minimo=float("nan")),
        lambda p: p["tabelas"]["t"]["colunas"]["cat"].update(valores=[]),
        lambda p: p["tabelas"]["t"].update(chave=["id", "id"]),
        lambda p: p.update(zonas={"medida": "nps", "faixas": [
            {"de": 50, "ate": 10, "rotulo": "A", "cor": "lixo"}]}),
        lambda p: p.update(analise={"qualidade": {"limiar_verde": 50,
                                                  "limiar_ambar": 90}}),
        lambda p: p.update(ml={"classificacao": {"alvo": "cat", "tabela": "t",
                                                 "custo_fn": -1}}),
    ]
    for mutacao in mutacoes:
        projeto = _projeto_base()
        mutacao(projeto["p"])
        assert validar_projetos(projeto), mutacao
    assert validar_bancos({"b": {"schema_silver": "x", "schema_gold": "x"}})
    assert validar_bancos({"b": {"schema_origem": "x", "schema_gold": "x"}})
    assert validar_bancos({"b": {"particionar_fato_acima_de": float("inf")}})
    assert validar_bancos({"b": {"tabelas": ["t"], "relacionamentos": [
        {"tabela_origem": "t", "coluna_origem": "id",
         "tabela_destino": "t", "coluna_destino": "id"}]}})


def test_rodada11_eventos_herdados_inexistentes_nao_somem_em_silencio(tmp_path):
    from motor_lake import config as cfg
    with pytest.raises(FileNotFoundError, match="eventos não encontrado"):
        cfg.carregar_eventos({"eventos": {"herdar": "nao_existe.yaml"}}, tmp_path)
    with pytest.raises(FileNotFoundError, match="eventos não encontrado"):
        cfg.carregar_eventos({"eventos": "nao_existe.yaml"}, tmp_path)


# --- Rodada 12: recuperação/concorrência ---

def test_rodada12_jsonl_truncado_nao_derruba_leitura(tmp_path):
    from ingestao.linhagem import ler_linhagem
    from motor_lake.qualidade import ler_historico_jsonl
    arquivo = tmp_path / "auditoria.jsonl"
    arquivo.write_text('{"a": 1}\n{"a": 2', encoding="utf-8")  # kill no append
    assert ler_historico_jsonl(arquivo) == [{"a": 1}]
    (tmp_path / "linhagem.jsonl").write_text('{"b": 1}\n{"b":', encoding="utf-8")
    assert ler_linhagem(tmp_path) == [{"b": 1}]


def test_rodada12_trava_de_processo_morto_recupera_e_tmp_limpa(tmp_path):
    import socket

    from motor_lake.motor import processar
    lake = tmp_path / "lake com espaço ção"
    (lake / "5_controle").mkdir(parents=True)
    (lake / "5_controle" / ".trava_p.lock").write_text(
        f"pid=999999 host={socket.gethostname()} token=velho", encoding="utf-8")
    resto = lake / ".tmp_p_123_abc"
    resto.mkdir()
    (resto / "lixo.txt").write_text("x")
    with pytest.raises(FileNotFoundError):  # passou da trava, quebrou na config
        processar("p", raiz_lake=str(lake),
                  arquivo_config=str(tmp_path / "nada.yaml"))
    assert not resto.exists()
    # rodada 27: a trava virou flock e o arquivo fica no lugar (vazio =
    # livre); apagá-lo reabriria a corrida de recuperação entre rodadas
    assert (lake / "5_controle" / ".trava_p.lock").read_text() == ""


def test_rodada12_trava_viva_continua_bloqueando(tmp_path):
    import os
    import socket

    from motor_lake.motor import PastaEmUso, processar
    lake = tmp_path / "lake"
    (lake / "5_controle").mkdir(parents=True)
    (lake / "5_controle" / ".trava_p.lock").write_text(
        f"pid={os.getpid()} host={socket.gethostname()} token=vivo",
        encoding="utf-8")
    with pytest.raises(PastaEmUso, match="em andamento"):
        processar("p", raiz_lake=str(lake),
                  arquivo_config=str(tmp_path / "nada.yaml"))
    # a trava alheia continua lá (não foi apagada por quem foi barrado)
    assert "token=vivo" in (lake / "5_controle" / ".trava_p.lock").read_text()


def test_rodada12_diario_nao_cola_em_linha_truncada(tmp_path):
    from motor_lake.motor import _registrar_execucao
    resultado = {"projeto": "p", "publicado": True, "tabelas": {},
                 "validacoes": [], "segundos": 1}
    _registrar_execucao(tmp_path, dict(resultado))
    arquivo = tmp_path / "5_controle" / "execucoes.csv"
    arquivo.write_bytes(arquivo.read_bytes().rstrip(b"\r\n")[:-3])  # truncado
    _registrar_execucao(tmp_path, dict(resultado))
    linhas = arquivo.read_text(encoding="utf-8-sig").strip().splitlines()
    assert len(linhas) == 3 and linhas[-1].endswith(";1")


def test_rodada12_publicar_sem_temporaria_erro_claro(tmp_path):
    from motor_lake.motor import PastaEmUso, publicar
    destino = tmp_path / "gold" / "proj"
    destino.mkdir(parents=True)
    (destino / "velho.txt").write_text("velho")
    with pytest.raises(PastaEmUso, match="versão anterior continua"):
        publicar(tmp_path / "nao_existe", destino)
    assert (destino / "velho.txt").read_text() == "velho"


# --- Rodada 13: LGPD/privacidade ---

def test_rodada13_texto_livre_mascara_pii_dentro_da_frase():
    from motor_lake.privacidade import mascarar_texto_livre
    texto = ("ligar 11 98765-4321 ou +55 (11) 3456-7890, maria.secreta@empresa.com, "
             "cpf 123.456.789-09 e 12345678909, cnpj 12.345.678/0001-90, "
             "pedido 12345678901 continua")
    mascarado = mascarar_texto_livre(texto)
    for segredo in ("98765-4321", "3456-7890", "maria.secreta", "123.456.789",
                    "12345678909", "12.345.678"):
        assert segredo not in mascarado, mascarado
    assert "pedido 12345678901 continua" in mascarado  # não é CPF nem celular


def test_rodada13_pii_em_observacao_nao_vaza_em_nenhum_artefato(tmp_path):
    import zipfile

    import yaml

    from motor_lake.motor import processar
    proj = {"nome_exibicao": "Loja LGPD", "limite_quarentena_pct": 60,
            "privacidade": {"mascarar_automatico": True, "mascarar": ["nome"]},
            "tabelas": {"vendas": {"arquivos": "vendas.csv", "chave": ["id"],
                                   "colunas": {
                                       "id": {"tipo": "inteiro"},
                                       "nome": {"tipo": "texto", "padronizar": True},
                                       "email": {"tipo": "email"},
                                       "cpf": {"tipo": "cpf"},
                                       "observacao": {"tipo": "texto"},
                                       "data": {"tipo": "data", "obrigatoria": True},
                                       "canal": {"tipo": "texto"},
                                       "valor": {"tipo": "numero"}}}},
            "modelo": {"dimensoes": {"dim_cliente": {
                           "tabela": "vendas", "chave": "email",
                           "atributos": ["nome", "canal"]}},
                       "fatos": {"fato_vendas": {
                           "tabela": "vendas", "grao": ["id"], "data": "data",
                           "dimensoes": ["dim_cliente"], "medidas": ["valor"],
                           "degeneradas": ["canal", "nome"]}}},
            "relatorios": {"por_nome": {"fato": "fato_vendas",
                                        "agrupar_por": ["dim_cliente.nome"],
                                        "medidas": {"total": {"soma": "valor"}}}}}
    linhas = [f"{i};{'MARIA SECRETA SILVA' if i % 2 else 'Maria Secreta Silva'};"
              f"maria.secreta{i}@empresa.com;123.456.789-09;"
              f"ligar 11 98765-4321 maria.secreta@empresa.com cpf 123.456.789-09;"
              f"2024-{(i % 12) + 1:02d}-15;Loja;{i * 10}" for i in range(1, 61)]
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump({"loja": proj}, allow_unicode=True),
                       encoding="utf-8")
    bronze = tmp_path / "lake" / "1_bronze" / "loja"
    bronze.mkdir(parents=True)
    (bronze / "vendas.csv").write_text(
        "id;nome;email;cpf;observacao;data;canal;valor\n"
        + "\n".join(linhas) + "\n", encoding="utf-8")
    resultado = processar("loja", raiz_lake=str(tmp_path / "lake"),
                          arquivo_config=str(arquivo), raiz_projeto=tmp_path)
    assert resultado["publicado"]
    segredos = [b"Maria Secreta", b"MARIA SECRETA", b"maria.secreta",
                b"123.456.789", b"98765-4321"]
    for caminho in (tmp_path / "lake").rglob("*"):
        if not caminho.is_file() or "1_bronze" in caminho.parts:
            continue
        dados = caminho.read_bytes()
        if caminho.suffix == ".xlsx":
            with zipfile.ZipFile(caminho) as z:
                dados = b"".join(z.read(n) for n in z.namelist())
        for segredo in segredos:
            assert segredo not in dados, (caminho, segredo)


# --- Rodada 14: relatórios/HTML ---

def test_rodada14_abas_longas_nao_colidem_nem_quebram(tmp_path):
    import pandas as pd

    from motor_lake.motor import escrever_excel
    caminho = tmp_path / "x.xlsx"
    escrever_excel({
        "relatorio_muito_longo_de_vendas_por_categoria": pd.DataFrame({"a": [1]}),
        "relatorio_muito_longo_de_vendas_por_canal": pd.DataFrame({"a": [2]}),
        "vendas/canal:2024": pd.DataFrame({"a": [3]}),
    }, caminho)
    xl = pd.ExcelFile(caminho)
    assert len(xl.sheet_names) == 3, xl.sheet_names
    assert sorted(pd.read_excel(xl, aba)["a"][0] for aba in xl.sheet_names) == [1, 2, 3]


def test_rodada14_paleta_de_series_contraste_aa_sobre_branco():
    from motor_lake.dashboards import PALETA_CATEGORICA
    from motor_lake.design import SERIE_GRAFICO

    def contraste(hex_cor):
        canais = [int(hex_cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        canais = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
                  for c in canais]
        luminancia = 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2]
        return 1.05 / (luminancia + 0.05)

    for cor in SERIE_GRAFICO + PALETA_CATEGORICA:
        assert contraste(cor) >= 4.5, cor


def test_rodada14_numeros_links_impressao_e_titulo_do_painel(tmp_path):
    import openpyxl
    import yaml

    from motor_lake.motor import processar
    from motor_lake.painel import gerar_painel
    proj = {"nome_exibicao": "Loja Números", "limite_quarentena_pct": 60,
            "tabelas": {"vendas": {"arquivos": "vendas.csv", "chave": ["id"],
                                   "colunas": {
                                       "id": {"tipo": "inteiro"},
                                       "data": {"tipo": "data", "obrigatoria": True},
                                       "canal": {"tipo": "texto"},
                                       "valor": {"tipo": "numero"}}}},
            "modelo": {"dimensoes": {"dim_canal": {"tabela": "vendas",
                                                   "chave": "canal"}},
                       "fatos": {"fato_vendas": {
                           "tabela": "vendas", "grao": ["id"], "data": "data",
                           "dimensoes": ["dim_canal"], "medidas": ["valor"],
                           "degeneradas": ["canal"]}}},
            "relatorios": {
                "resumo": {"fato": "fato_vendas", "medidas": {
                    "pedidos": {"contagem": True, "formato": "inteiro"},
                    "total": {"soma": "valor", "formato": "moeda"}}},
                "por_canal": {"fato": "fato_vendas",
                              "agrupar_por": ["dim_canal.canal"],
                              "medidas": {"total": {"soma": "valor",
                                                    "formato": "moeda"}}}}}
    linhas = [f"{i};2024-{(i % 12) + 1:02d}-15;{'Loja' if i % 2 else 'Site'};{i * 10}"
              for i in range(1, 121)]
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump({"loja": proj}, allow_unicode=True),
                       encoding="utf-8")
    bronze = tmp_path / "lake" / "1_bronze" / "loja"
    bronze.mkdir(parents=True)
    (bronze / "vendas.csv").write_text("id;data;canal;valor\n"
                                       + "\n".join(linhas) + "\n",
                                       encoding="utf-8")
    assert processar("loja", raiz_lake=str(tmp_path / "lake"),
                     arquivo_config=str(arquivo),
                     raiz_projeto=tmp_path)["publicado"]
    esperado = sum(i * 10 for i in range(1, 121))
    gold = tmp_path / "lake" / "3_gold" / "loja"
    for xlsx in gold.glob("*.xlsx"):
        wb = openpyxl.load_workbook(xlsx)
        for ws in wb.worksheets:
            assert ws.page_setup.paperSize == 9  # A4
            # dashboard é coluna única (celular): retrato; demais, paisagem
            assert ws.page_setup.orientation == (
                "portrait" if "Dashboard" in ws.title else "landscape")
            assert ws.print_title_rows
            for linha in ws.iter_rows():
                for celula in linha:
                    if celula.hyperlink and celula.hyperlink.location:
                        alvo = celula.hyperlink.location.split("!")[0].strip("'")
                        assert alvo in wb.sheetnames, (xlsx.name, alvo)
    wb = openpyxl.load_workbook(gold / "loja_relatorios.xlsx", data_only=True)
    valores = [c.value for ws in wb.worksheets for linha in ws.iter_rows()
               for c in linha if isinstance(c.value, (int, float))]
    assert esperado in valores  # total conferido contra o esperado
    painel = gerar_painel("loja", proj, tmp_path / "lake")
    html = painel.read_text(encoding="utf-8")
    assert "<title>Painel — Loja Números</title>" in html
    assert 'lang="pt-BR"' in html


# --- Rodada 15: domínios inéditos (imobiliária, oficina, telecom, seguros,
#     streaming) só com YAML + CSV, sem vazamento de vocabulário ---

_DOMINIOS_15 = {
    "imobiliaria_horizonte": dict(
        exibicao="Imobiliária Horizonte", tabela="contratos",
        fato="fato_contratos", pessoa="locatario", data="inicio_contrato",
        dims={"bairro": ["Moema", "Pinheiros", "Tatuapé", "Santana"],
              "tipo_imovel": ["Apartamento", "Casa", "Comercial"]},
        medidas={"aluguel_mensal": (900, 12000), "area_m2": (30, 400)},
        personas={"gerencia": "Gerência de locação", "fluxo": "Gestão de carteira"},
        meta="Total Aluguel mensal (Contratos)"),
    "oficina_precisao": dict(
        exibicao="Oficina Precisão", tabela="ordens_servico",
        fato="fato_ordens", pessoa="proprietario", data="data_entrada",
        dims={"servico": ["Revisão", "Freios", "Suspensão", "Elétrica"],
              "marca_veiculo": ["Fiat", "Volkswagen", "Toyota", "Honda"]},
        medidas={"valor_servico": (150, 6000), "horas_oficina": (1, 16)},
        personas={"gerencia": "Gerência da oficina", "fluxo": "Gestão de pátio"},
        meta="Total Valor servico (Ordens servico)"),
    "telecom_conecta": dict(
        exibicao="Telecom Conecta", tabela="linhas_ativas",
        fato="fato_linhas", pessoa="assinante", data="data_ativacao",
        dims={"plano_dados": ["10 GB", "30 GB", "Ilimitado"],
              "regiao": ["Capital", "Interior", "Litoral"]},
        medidas={"mensalidade_linha": (39, 199), "consumo_gb": (1, 120)},
        personas={"gerencia": "Gerência de rede", "fluxo": "Gestão de base"},
        meta="Total Mensalidade linha (Linhas ativas)"),
    "seguros_amparo": dict(
        exibicao="Seguros Amparo", tabela="apolices", fato="fato_apolices",
        pessoa="segurado", data="inicio_vigencia",
        dims={"ramo": ["Automóvel", "Residencial", "Vida", "Empresarial"],
              "canal_venda": ["Corretor", "Digital", "Agência"]},
        medidas={"premio_anual": (600, 18000), "indenizacao": (0, 90000)},
        personas={"gerencia": "Gerência de subscrição",
                  "fluxo": "Gestão de carteira segurada"},
        meta="Total Premio anual (Apolices)"),
    "streaming_tela": dict(
        exibicao="Streaming Tela", tabela="sessoes", fato="fato_sessoes",
        pessoa="espectador", data="data_sessao",
        dims={"genero": ["Drama", "Comédia", "Documentário", "Esporte"],
              "dispositivo": ["TV", "Celular", "Tablet", "Computador"]},
        medidas={"minutos_assistidos": (5, 240), "avaliacao_titulo": (1, 5)},
        personas={"gerencia": "Gerência de conteúdo",
                  "fluxo": "Gestão de audiência"},
        meta="Total Minutos assistidos (Sessoes)"),
}


@pytest.mark.parametrize("nome", sorted(_DOMINIOS_15))
def test_rodada15_dominio_inedito_so_com_configuracao(tmp_path, nome):
    import random
    import re

    import yaml
    from openpyxl import load_workbook

    from motor_lake.motor import processar
    spec = _DOMINIOS_15[nome]
    bronze = tmp_path / "lake" / "1_bronze" / nome
    bronze.mkdir(parents=True)
    rng = random.Random(sum(nome.encode()) * 104729)
    dims, medidas = list(spec["dims"]), list(spec["medidas"])
    cab = ["id", spec["pessoa"], spec["data"]] + dims + medidas
    linhas, i = [";".join(cab)], 0
    for ano in (2024, 2025, 2026):
        for mes in range(1, 13):
            for _ in range(50):
                i += 1
                valores = [str(i), f"Pessoa {rng.randint(1, 300)} Silva",
                           f"{ano}-{mes:02d}-{rng.randint(1, 28):02d}"]
                valores += [rng.choice(spec["dims"][d]) for d in dims]
                valores += [str(rng.randint(*spec["medidas"][m])) for m in medidas]
                linhas.append(";".join(valores))
    (bronze / f"{spec['tabela']}.csv").write_text("\n".join(linhas),
                                                  encoding="utf-8")
    colunas = {"id": {"tipo": "inteiro"},
               spec["pessoa"]: {"tipo": "texto"},
               spec["data"]: {"tipo": "data", "obrigatoria": True}}
    for d in dims:
        colunas[d] = {"tipo": "texto", "valores": spec["dims"][d]}
    for m in medidas:
        colunas[m] = {"tipo": "numero", "minimo": 0}
    principal = medidas[0]
    projeto = {
        "nome_exibicao": spec["exibicao"], "limite_quarentena_pct": 60,
        "privacidade": {"mascarar": [spec["pessoa"]]},
        "tabelas": {spec["tabela"]: {"arquivos": f"{spec['tabela']}.csv",
                                     "chave": ["id"], "colunas": colunas}},
        "modelo": {"dimensoes": {f"dim_{dims[0]}": {"tabela": spec["tabela"],
                                                    "chave": dims[0]}},
                   "fatos": {spec["fato"]: {
                       "tabela": spec["tabela"], "grao": ["id"],
                       "data": spec["data"], "dimensoes": [f"dim_{dims[0]}"],
                       "medidas": medidas, "degeneradas": [dims[1]]}}},
        "analise": {"destaques": dims, "personas": spec["personas"],
                    "metas": {spec["meta"]: 1000000}},
        "ml": {"serie": {"tabela": spec["fato"], "data": spec["data"],
                         "valor": principal, "horizonte": 3, "periodo": 12}},
        "relatorios": {
            "resumo": {"fato": spec["fato"], "medidas": {
                "total": {"soma": principal, "formato": "moeda"}}},
            "por_dimensao": {"fato": spec["fato"],
                             "agrupar_por": [f"dim_{dims[0]}.{dims[0]}"],
                             "medidas": {"total": {"soma": principal,
                                                   "formato": "moeda"}}},
            "mensal": {"fato": spec["fato"],
                       "agrupar_por": ["calendario.ano_mes"],
                       "medidas": {"total": {"soma": principal,
                                             "formato": "moeda"}}},
            "cruzamento": {"fato": spec["fato"],
                           "agrupar_por": [f"dim_{dims[0]}.{dims[0]}", dims[1]],
                           "medidas": {"total": {"soma": principal,
                                                 "formato": "moeda"}}},
        },
    }
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump({nome: projeto}, allow_unicode=True),
                       encoding="utf-8")
    resultado = processar(nome, raiz_lake=str(tmp_path / "lake"),
                          arquivo_config=str(arquivo), raiz_projeto=tmp_path)
    assert resultado["publicado"], resultado["validacoes"]
    gold = tmp_path / "lake" / "3_gold" / nome
    for sufixo in ("relatorio_completo.xlsx", "relatorio_erros.xlsx",
                   "governanca_rastreabilidade.xlsx", "dicionario_dax.md",
                   "medidas.dax", "star_schema.html"):
        assert (gold / f"{nome}_{sufixo}").exists(), sufixo
    wb = load_workbook(gold / f"{nome}_relatorio_completo.xlsx", data_only=True)
    texto = " ".join(str(c.value) for ws in wb.worksheets
                     for row in ws.iter_rows() for c in row if c.value)
    dax = (gold / f"{nome}_dicionario_dax.md").read_text(encoding="utf-8")
    assert spec["exibicao"] in texto
    assert int(re.search(r"(\d+) medidas oficiais", dax).group(1)) >= 30
    assert spec["personas"]["gerencia"] in dax
    assert "erro inesperado" not in texto.lower()
    assert "Pessoa 1 Silva" not in texto and "Pessoa 1 Silva" not in dax
    for termo in ("funcionário", "turnover", "ticket", "faturamento",
                  "pedido", "loja", "admitid", "demitid", "salário",
                  "estoque", "promoção"):
        assert termo not in texto.lower(), (nome, termo)
        assert termo not in dax.lower(), (nome, termo)
