# Plataforma de Dados

Plataforma local com duas esteiras independentes: arquivos no data lake e fontes PostgreSQL. Cada projeto de dados usa regras explícitas; nomes e cabeçalhos ajudam a organizar e validar fontes, mas não definem sozinhos as regras de negócio.

## Data lake de arquivos

O lake fica em `datalake/` por padrão. Para usar outra pasta, configure `DATALAKE_PASTA` no `.env`.

```text
datalake/
|-- 1_bronze/    fontes recebidas, organizadas por projeto
|-- 2_silver/    dados limpos, quarentena e qualidade
|-- 3_gold/      modelo dimensional, Parquet e relatorios Excel
|-- 4_painel/    paineis web locais
`-- 5_controle/  inventarios, relatorios de erros e historico
```

Coloque uma planilha ou arquivo compatível na raiz de `1_bronze/`. Antes da publicação, a descoberta percorre as abas, linhas e colunas. Depois organiza fontes soltas em subpastas candidatas usando o nome do arquivo. Sufixos mensais com ano podem ser agrupados, por exemplo `Vendas_2026_jan` em `vendas_2026`; nomes de ondas como `Nps_Anglo_Onda1` permanecem separados. Cópias idênticas só são removidas quando o SHA-256 confere, e ficam registradas no controle.

```powershell
python lake.py validar            # confere os YAMLs de configuração sem rodar
python lake.py descobrir          # inventário, erros e organização das fontes
python lake.py rodar todos        # valida e processa os projetos configurados
python lake.py rodar aurora_crm   # processa um projeto
python lake.py painel todos       # regenera os painéis
python lake.py servir             # abre http://localhost:8080
```

As regras por projeto, tabelas, cabeçalhos, limpeza, dimensões, fatos, relatórios e visuais ficam em [`config/projetos.yaml`](config/projetos.yaml). Um projeto novo ou uma alteração de estrutura pausa a publicação até haver configuração explícita. Cada publicação gera o relatório completo de negócio em doze abas: visão executiva, dashboard, indicadores, tendências, segmentos e rankings, cruzamentos e distribuição, análise descritiva, descobertas e soluções, tomada de decisão, qualidade e confiança, como ler e glossário e inteligência preditiva. Erros, qualidade, governança e modelagem são entregues em arquivos próprios; as tabelas Parquet do modelo são publicadas separadamente quando a configuração permite.

## Esteira PostgreSQL

O comando `rodar_sql.py` lê tabelas de origens SQL e publica Bronze/Silver/Gold em um PostgreSQL analítico separado. A conexão de origem é somente leitura; a origem e destino iguais são bloqueados. Configure `conexao_origem_env` e `conexao_destino_env` em [`config/bancos.yaml`](config/bancos.yaml), com URLs no `.env`. O Gold pode ser estrela (`modelo_analitico: estrela`), relacional (`relacional`) ou automático (`auto`, estrela somente com papéis fato/dimensão e relações declarados). O Excel executivo é exclusivamente de negócio; governança fica em outro Excel e a modelagem é entregue em HTML, com desenho estrela e guia Power BI ou, quando for relacional, guia de entidades e relações. Consulte o guia de [arquitetura, governança, performance e operação SQL](docs/esteira_sql.md) antes de conectar produção.

```powershell
python rodar_sql.py --banco treino_erp --listar
python rodar_sql.py --banco treino_erp --plano
python rodar_sql.py --banco treino_erp
python rodar_sql.py --banco treino_erp --tabelas vendas,clientes,produtos
```

Cada execucao grava Bronze versionado, Parquet Silver/Gold e entrega dois Excel: um relatorio executivo/analitico e outro de governanca/rastreabilidade, com erros, regras, linhagem, reconciliacao e historico. Estatisticas do primeiro usam uma amostra limitada; reconciliacoes e contagens operacionais usam o conjunto completo. O segundo inclui um JSON para auditoria automatizada. O projeto SQL publicado tambem entra no indice do painel web e recebe um dashboard com seus indicadores Gold. O exemplo de banco de treino e criado por `python criar_banco_treino.py`.

Guia rápido de uso, projeto novo e regra nova: [COMECE_AQUI](docs/COMECE_AQUI.md).

O [padrao de entregas](docs/padrao_entregas.md) e comum a todos os projetos, com dados reais ou ficticios: define as planilhas, o modelo Gold, os Parquets e o desenho/guia interativo de Power BI ou de modelagem relacional.

## Regras, erros e governança (anti-adivinhação)

Nas duas esteiras, só vale regra declarada na configuração ou confirmada
por uma pessoa. O perfilamento das tabelas sugere regras com evidência e
confiança (`<nome>_regras_sugeridas.yaml`), mas hipótese nunca é aplicada
em silêncio. Cada execução entrega, além do relatório completo:
`<nome>_relatorio_erros.xlsx` (humanizado: frase simples antes do detalhe
técnico, linha a linha), `<nome>_governanca_rastreabilidade.xlsx` (de onde
cada número veio: linhagem com hash/contagens, catálogo declarado, perfil,
regras aplicadas e versão da config, hipóteses pendentes, mascaramento,
histórico e auditoria), `<nome>_devolucao_erros.xlsx` para quem gerou a
fonte e `<nome>_auditoria.jsonl`. Guia em linguagem simples:
[`docs/regras_erros_governanca.md`](docs/regras_erros_governanca.md).

## Dependências

No PowerShell, crie o ambiente e instale as dependências:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Testes

Para desenvolvimento, instale também o `pytest` e rode a suíte automatizada:

```powershell
pip install -r requirements-dev.txt
python -m pytest -q
```

Os testes usam dados sintéticos pequenos e pastas temporárias; eles não precisam de banco externo nem de dados reais. Os dados gerados em `datalake/`, `dados/` e `saida/` não são versionados: o Git guarda código, regras, documentação e amostras sintéticas documentadas.

## Dados sintéticos e privacidade

`python gerador_sintetico.py varejo --linhas 1000 --semente 42 --sujeiras` recria dados de treino multi-domínio (varejo, nps, rh, supermercado) sem dado real e de forma reproduzível. O mascaramento de colunas sensíveis (CPF/e-mail/telefone/nome) nas saídas publicadas é opcional por projeto, via bloco `privacidade` no `config/projetos.yaml`; detalhes no [COMECE_AQUI](docs/COMECE_AQUI.md).
