"""Genericidade de ponta a ponta: negócios nunca vistos, só configuração.

Hospital, logística, educação, agro e SaaS entram apenas com YAML + CSV:
nenhum código novo por domínio. O relatório, os erros/governança, o
dicionário DAX e o ML têm que falar a língua daquele negócio, sem vazar
vocabulário de e-commerce/RH.
"""
import random
import re

import pytest
import yaml
from openpyxl import load_workbook

from motor_lake.motor import processar

# vocabulário de outros domínios que NÃO pode aparecer na leitura
VAZAMENTOS = ("venda", "cliente", "funcionário", "funcionario", "turnover",
              "ticket", "faturamento", "pedido", "produto", "loja", "compra",
              "admitid", "demitid", "salário", "gerência comercial", "estoque",
              "promoção", "margem %")

DOMINIOS = {
    "hospital_vida": dict(
        exibicao="Hospital Vida", tabela="atendimentos", fato="fato_atendimentos",
        pessoa="paciente", data="data_atendimento",
        dims={"especialidade": ["Cardiologia", "Ortopedia", "Pediatria", "Neurologia"],
              "convenio": ["SUS", "Unimed", "Bradesco", "Particular"]},
        medidas={"custo_atendimento": (200, 9000), "tempo_espera_min": (5, 180)},
        personas={"gerencia": "Gerência assistencial", "fluxo": "Gestão hospitalar"},
        meta_medida="Total Custo atendimento (Atendimentos)"),
    "logistica_rapida": dict(
        exibicao="Logística Rápida", tabela="entregas", fato="fato_entregas",
        pessoa="motorista", data="data_entrega",
        dims={"rota": ["SP-Campinas", "SP-Santos", "SP-Sorocaba", "SP-Guarulhos"],
              "veiculo": ["Van", "Truck", "Moto", "Carreta"]},
        medidas={"custo_frete": (80, 2500), "peso_kg": (1, 900),
                 "atraso_horas": (0, 30)},
        personas={"gerencia": "Gerência de operações", "fluxo": "Gestão de frota"},
        meta_medida="Total Custo frete (Entregas)"),
    "escola_futuro": dict(
        exibicao="Escola Futuro", tabela="matriculas", fato="fato_matriculas",
        pessoa="aluno", data="data_matricula",
        dims={"curso": ["Matemática", "Português", "Inglês", "Programação"],
              "turma": ["Manhã A", "Manhã B", "Tarde A", "Noite A"]},
        medidas={"mensalidade": (300, 1800), "nota_media": (4, 10)},
        personas={"gerencia": "Coordenação pedagógica", "fluxo": "Secretaria acadêmica"},
        meta_medida="Total Mensalidade (Matriculas)"),
    "agro_vale": dict(
        exibicao="Agro Vale", tabela="colheitas", fato="fato_colheitas",
        pessoa="responsavel", data="data_colheita",
        dims={"cultura": ["Soja", "Milho", "Café", "Cana"],
              "fazenda": ["Fazenda Norte", "Fazenda Sul", "Fazenda Leste"]},
        medidas={"toneladas": (10, 400), "custo_operacao": (500, 20000)},
        personas={"gerencia": "Gerência agrícola", "fluxo": "Gestão de safra"},
        meta_medida="Total Toneladas (Colheitas)"),
    "saas_nuvem": dict(
        exibicao="SaaS Nuvem", tabela="assinaturas", fato="fato_assinaturas",
        pessoa="conta", data="data_inicio",
        dims={"plano": ["Essencial", "Profissional", "Empresarial"],
              "segmento": ["Pequena empresa", "Média empresa", "Grande empresa"]},
        medidas={"mrr": (49, 1999), "uso_mensal": (10, 5000)},
        personas={"gerencia": "Gerência de produto", "fluxo": "Sucesso do cliente"},
        meta_medida="Total Mrr (Assinaturas)"),
}


def _gerar(tmp_path, nome, spec):
    bronze = tmp_path / "datalake" / "1_bronze" / nome
    bronze.mkdir(parents=True)
    rng = random.Random(sum(nome.encode()) * 7919)  # semente fixa, sem hash()
    dims = list(spec["dims"])
    medidas = list(spec["medidas"])
    cab = ["id", spec["pessoa"], spec["data"]] + dims + medidas
    linhas = [";".join(cab)]
    i = 0
    for ano in (2024, 2025, 2026):
        for mes in range(1, 13):
            for _ in range(50):
                i += 1
                valores = [str(i), f"Pessoa {rng.randint(1, 300)} Silva",
                           f"{ano}-{mes:02d}-{rng.randint(1, 28):02d}"]
                valores += [rng.choice(spec["dims"][d]) for d in dims]
                valores += [str(rng.randint(*spec["medidas"][m])) for m in medidas]
                linhas.append(";".join(valores))
    (bronze / f"{spec['tabela']}.csv").write_text("\n".join(linhas), encoding="utf-8")
    colunas = {"id": {"origem": "id", "tipo": "inteiro"},
               spec["pessoa"]: {"origem": spec["pessoa"], "tipo": "texto"},
               spec["data"]: {"origem": spec["data"], "tipo": "data",
                              "obrigatoria": True}}
    for d in dims:
        colunas[d] = {"origem": d, "tipo": "texto", "valores": spec["dims"][d]}
    for m in medidas:
        colunas[m] = {"origem": m, "tipo": "numero"}
    principal = medidas[0]
    projeto = {
        "nome_exibicao": spec["exibicao"], "limite_quarentena_pct": 60,
        "privacidade": {"mascarar": [spec["pessoa"]]},
        "tabelas": {spec["tabela"]: {"arquivos": f"{spec['tabela']}.csv",
                                     "chave": ["id"], "colunas": colunas}},
        "regras": [{"id": "medida_positiva", "tipo": "faixa",
                    "tabela": spec["tabela"], "coluna": principal, "minimo": 0,
                    "mensagem": "Valor principal não pode ser negativo."}],
        "modelo": {"dimensoes": {}, "fatos": {spec["fato"]: {
            "tabela": spec["tabela"], "grao": ["id"], "data": spec["data"],
            "dimensoes": [], "medidas": medidas, "degeneradas": dims}}},
        "analise": {"destaques": dims, "personas": spec["personas"],
                    "metas": {spec["meta_medida"]: 1000000}},
        "ml": {"serie": {"tabela": spec["fato"], "data": spec["data"],
                         "valor": principal, "horizonte": 3, "periodo": 12}},
        "relatorios": {
            "resumo": {"fato": spec["fato"], "medidas": {
                "total_principal": {"soma": principal, "formato": "moeda"}}},
            "por_dimensao": {"fato": spec["fato"], "agrupar_por": [dims[0]],
                             "medidas": {"total_principal": {
                                 "soma": principal, "formato": "moeda"}}},
            "mensal": {"fato": spec["fato"], "agrupar_por": ["calendario.ano_mes"],
                       "medidas": {"total_principal": {
                           "soma": principal, "formato": "moeda"}}},
            "cruzamento": {"fato": spec["fato"], "agrupar_por": dims,
                           "medidas": {"total_principal": {
                               "soma": principal, "formato": "moeda"}}},
        },
    }
    arquivo = tmp_path / "projetos.yaml"
    arquivo.write_text(yaml.safe_dump({nome: projeto}, allow_unicode=True),
                       encoding="utf-8")
    resultado = processar(nome, raiz_lake=str(tmp_path / "datalake"),
                          arquivo_config=str(arquivo), raiz_projeto=tmp_path)
    return resultado, tmp_path / "datalake" / "3_gold" / nome


def _texto_xlsx(caminho):
    wb = load_workbook(caminho, data_only=True)
    return wb, " ".join(str(c.value) for ws in wb.worksheets
                        for row in ws.iter_rows() for c in row if c.value)


@pytest.mark.parametrize("nome", sorted(DOMINIOS))
def test_dominio_nunca_visto_so_com_configuracao(tmp_path, nome):
    spec = DOMINIOS[nome]
    resultado, gold = _gerar(tmp_path, nome, spec)
    assert resultado["publicado"], resultado["validacoes"]
    for sufixo in ("relatorio_completo.xlsx", "relatorio_erros.xlsx",
                   "governanca_rastreabilidade.xlsx", "dicionario_dax.md",
                   "medidas.dax", "star_schema.html"):
        assert (gold / f"{nome}_{sufixo}").exists(), sufixo
    wb, texto = _texto_xlsx(gold / f"{nome}_relatorio_completo.xlsx")
    for aba in ("1. Visão Executiva", "2. Dashboard", "7. Análise Descritiva",
                "8. Descobertas e Soluções", "9. Tomada de Decisão",
                "10. Qualidade e Confiança", "12. Inteligência Preditiva"):
        assert aba in wb.sheetnames, aba
    # fala a língua do domínio, a partir da configuração
    assert spec["exibicao"] in texto
    assert list(spec["dims"])[0].replace("_", " ") in texto.lower()
    dax = (gold / f"{nome}_dicionario_dax.md").read_text(encoding="utf-8")
    oficiais = int(re.search(r"(\d+) medidas oficiais", dax).group(1))
    assert oficiais >= 30, oficiais
    assert spec["personas"]["gerencia"] in dax
    # persona visível também no HTML interativo e na aba do Excel do modelo
    html = (gold / f"{nome}_star_schema.html").read_text(encoding="utf-8")
    assert "Quem pede" in html and spec["personas"]["gerencia"] in html
    # exemplos didáticos do guia também falam neutro, sem domínio alheio
    for termo in ("uma venda", "o cliente", "a loja", "fato_vendas"):
        assert termo not in html.lower(), (nome, termo)
    _, texto_modelo = _texto_xlsx(gold / f"{nome}_modelo.xlsx")
    assert "Quem pede" in texto_modelo
    assert spec["personas"]["gerencia"] in texto_modelo
    # nenhum vocabulário de e-commerce/RH vazando na leitura
    # (SaaS declara "Sucesso do cliente" na configuração: aí é língua dele)
    permitidos = {"cliente", "produto"} if nome == "saas_nuvem" else set()
    for termo in VAZAMENTOS:
        if termo in permitidos:
            continue
        assert termo not in texto.lower(), (nome, termo)
        assert termo not in dax.lower(), (nome, termo)
    # dado pessoal mascarado em todo entregável
    assert "Pessoa 1 Silva" not in texto and "Pessoa 1 Silva" not in dax
    # ML da série declarada roda de verdade (data do fato vira 'data') e o
    # registro de modelos mora no 5_controle do lake, fora do Gold
    assert "erro inesperado" not in texto.lower()
    lake = gold.parents[1]
    assert (lake / "5_controle" / "registro_modelos.jsonl").exists()
    assert (lake / "5_controle" / "modelos" / "panorama_modelos.md").exists()
    assert not (gold / "5_controle").exists()
    _, texto_erros = _texto_xlsx(gold / f"{nome}_relatorio_erros.xlsx")
    _, texto_gov = _texto_xlsx(gold / f"{nome}_governanca_rastreabilidade.xlsx")
    assert "O QUE PRECISA SER CORRIGIDO?" in texto_erros
    assert "DE ONDE CADA NÚMERO VEIO?" in texto_gov


def test_persona_padrao_nao_presume_comercio_nem_rh():
    from motor_lake.dicionario_dax import _persona
    assert _persona("Participação e concentração", "Ranking X") == "Gerência"
    assert _persona("Fluxo (entrada e saída)", "Saldo") == "Gestão"
    assert _persona("Participação e concentração", "Ranking X",
                    {"gerencia": "Gerência assistencial"}) == "Gerência assistencial"
