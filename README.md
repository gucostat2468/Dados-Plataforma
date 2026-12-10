# Plataforma de Dados

Plataforma local com duas esteiras independentes: arquivos no data lake e fontes PostgreSQL. Cada projeto de dados usa regras explícitas; nomes e cabeçalhos ajudam a organizar e validar fontes, mas não definem sozinhos as regras de negócio.

## Data lake de arquivos

O lake fica em `datalake/` por padrão. Para usar outra pasta, configure `DATALAKE_PASTA` no `.env`.

```text
datalake/
├── 1_bronze/    fontes recebidas, organizadas por projeto
├── 2_silver/    dados limpos, quarentena e qualidade
├── 3_gold/      modelo dimensional, Parquet e relatórios Excel
├── 4_painel/    painéis web locais
└── 5_controle/  inventários, relatórios de erros e histórico
```

Coloque uma planilha ou arquivo compatível na raiz de `1_bronze/`. Antes da publicação, a descoberta percorre as abas, linhas e colunas. Depois organiza fontes soltas em subpastas candidatas usando o nome do arquivo. Sufixos mensais com ano podem ser agrupados, por exemplo `Vendas_2026_jan` em `vendas_2026`; nomes de ondas como `Nps_Anglo_Onda1` permanecem separados. Cópias idênticas só são removidas quando o SHA-256 confere, e ficam registradas no controle.

```powershell
python lake.py descobrir          # inventário, erros e organização das fontes
python lake.py rodar todos        # valida e processa os projetos configurados
python lake.py rodar aurora_crm   # processa um projeto
python lake.py painel todos       # regenera os painéis
python lake.py servir             # abre http://localhost:8080
```

As regras por projeto, tabelas, cabeçalhos, limpeza, dimensões, fatos, relatórios e visuais ficam em [`config/projetos.yaml`](config/projetos.yaml). Um projeto novo ou uma alteração de estrutura pausa a publicação até haver configuração explícita. Cada publicação gera o relatório completo Excel com 12 abas e as tabelas Parquet do modelo em estrela quando o projeto está configurado e aprovado.

## Esteira PostgreSQL

O comando `rodar_sql.py` inspeciona e processa tabelas PostgreSQL em modo somente leitura na origem, publica as camadas Silver/Gold no banco e exporta Parquet para consumo no Power BI. As conexões ficam em `.env`; nomes e parâmetros de bancos ficam em [`config/bancos.yaml`](config/bancos.yaml).

```powershell
python rodar_sql.py --banco treino_erp --listar
python rodar_sql.py --banco treino_erp --plano
python rodar_sql.py --banco treino_erp
python rodar_sql.py --banco treino_erp --tabelas vendas,clientes,produtos
```

Regras SQL versionadas ficam em `sql/02_regras_negocio/`. O exemplo de banco de treino é criado por `python criar_banco_treino.py` depois de configurar o banco `treino_erp`.

## Dependências

No PowerShell, crie o ambiente e instale as dependências:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```
