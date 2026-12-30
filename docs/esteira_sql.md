# Esteira SQL: arquitetura, seguranca e operacao

## Objetivo

Aplicar o mesmo ciclo Bronze → Silver → Gold usado nos arquivos a fontes SQL, preservando a origem e mantendo as transformacoes, regras de negocio, auditorias, relatorios e arquivos de consumo em uma area analitica separada.

## Fluxo implantado

```text
Origem SQL (credencial SELECT-only)
  └─ catalogo + snapshot REPEATABLE READ / READ ONLY (PostgreSQL)
       ├─ Bronze: Parquet versionado em 00_bronze/<run_id>/
       └─ PostgreSQL analitico isolado: schema temporario de ingestao
            └─ Silver staging: conversao, padronizacao, regras, duplicadas e revisao
                 └─ Gold staging: estrela configurada OU tabelas relacionais com suas relacoes
                      ├─ reconciliacao SQL + Parquet antes da publicacao
                      ├─ Parquet particionado para o Power BI
                      -> Excel executivo/analitico + Excel de governanca e rastreabilidade
```

O codigo de extracao da origem executa apenas consultas de metadados e `SELECT`. Em PostgreSQL, cada leitura de dados ocorre em uma transacao `REPEATABLE READ, READ ONLY`, para manter um mesmo snapshot entre as tabelas. DDL e DML da esteira usam exclusivamente o destino. O programa bloqueia a publicacao se origem e destino resolverem para a mesma instancia e banco.

O controle no cliente nao substitui o controle de acesso do servidor. Em fontes de producao, crie um usuario de leitura com acesso apenas aos schemas e tabelas autorizados; no SQL Server, conceda o menor escopo `SELECT` necessario. Nao conceda `CREATE`, `ALTER`, `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE` nem papel de proprietario ao usuario de extracao. Use TLS com verificacao do certificado quando a conexao atravessar a rede.

## Configuracao

1. Configure duas variaveis no `.env`, sem gravar segredos no YAML:

```dotenv
PG_TREINO_URL=postgresql+psycopg2://leitor:<SENHA_NO_ENV>@servidor-origem:5432/erp
PG_ANALYTICS_URL=postgresql+psycopg2://etl:<SENHA_NO_ENV>@servidor-analitico:5432/analytics
```

2. Em `config/bancos.yaml`, defina `conexao_origem_env`, `conexao_destino_env`, `schema_origem`, schemas gerenciados no destino, tabelas permitidas e regras. As tabelas podem ser uma lista explicita; `"*"` e filtrado por `ignorar`.

```yaml
bancos:
  meu_erp:
    conexao_origem_env: ERP_SQL_URL
    conexao_destino_env: PG_ANALYTICS_URL
    schema_origem: dbo
    schema_silver: dw_silver
    schema_gold: dw_gold
    tabelas: [pedidos, clientes, produtos]
    tamanho_lote_extracao: 10000
    limite_amostra_relatorio: 20000
    regras_tabelas:
      pedidos:
        papel: FATO
        chave: id_pedido
        obrigatorias: [id_pedido, data_pedido]
        positivas: [valor_total]
      clientes:
        papel: DIM
        chave: id_cliente
```

3. Rode primeiro as opcoes que nao publicam dados:

```powershell
python rodar_sql.py --banco meu_erp --listar
python rodar_sql.py --banco meu_erp --plano
```

4. A execucao integral exige `conexao_destino_env` e grava no banco analitico separado:

```powershell
python rodar_sql.py --banco meu_erp
python rodar_sql.py --banco meu_erp --tabelas pedidos,clientes,produtos
```

`--incremental` esta desativado. A versao atual captura um snapshot completo para garantir consistencia entre tabelas e evitar perdas por watermark. Para volumes que nao comportem uma leitura completa, use replica de leitura, janela de manutencao, ou implemente CDC/logical decoding com checkpoint duravel e replay idempotente antes de habilitar incremental.

## Camadas e artefatos

```text
datalake_sql/<banco>/
  00_bronze/<run_id>/<tabela>/part-*.parquet       # snapshot imutavel da origem
  01_silver/<tabela>/part-*.parquet                 # dados tratados; colunas pessoais removidas
  01_silver/_quarentena/<tabela>_quarentena/        # linhas separadas e seus motivos
  02_gold/modelo/<tabela>.parquet                   # uma tabela Gold por arquivo, sem subpastas
  02_gold/modelo/<tabela>__part-*.parquet           # partes planas quando a tabela requer varios lotes
  02_gold/modelo/<tabela>__ano=AAAA__part-*.parquet # fatos grandes particionados por ano, ainda sem subpastas
  02_gold/relatorios/<run_id>/                      # dois Excel, guia HTML e JSON de governanca daquela execucao
  02_gold/_manifesto.json                           # estado mais recente publicado
  _controle/execucoes.csv                           # historico de execucoes
  _controle/reconciliacao.json                      # ultima reconciliacao
```

Cada execucao entrega dois arquivos Excel: `<banco>_relatorio_executivo_analitico.xlsx`, com analises, graficos e linguagem da esteira de planilhas; e `<banco>_governanca_rastreabilidade.xlsx`, com dados recebidos, regras e versoes, transformacoes, ocorrencias, linhas de revisao, validacoes, reconciliacao, linhagem, schema drift, historico e desempenho. O Excel de governanca mascara chaves pessoais, traz contagens completas e limita os exemplos por `limite_detalhes_governanca`.

Esse pacote e o padrao para execucoes SQL reais e sinteticas. Cada tabela Gold e um arquivo Parquet diretamente em `02_gold/modelo/`, no mesmo formato plano da pasta `modelo/` dos projetos de planilha. Tabelas que excedem um lote usam arquivos `__part-*` ou `__ano=AAAA__part-*`, tambem no nivel raiz, sem subpastas; o manifesto registra todos os arquivos de cada tabela. O Excel executivo segue o mesmo caderno de negocio da esteira de planilhas: visao executiva, indicadores, tendencias, segmentos, descobertas e inteligencia preditiva quando validada. Ele nao inclui abas de qualidade, erros, governanca ou modelagem; esses temas pertencem aos entregaveis correspondentes. O conteudo de negocio e declarado em `relatorios` no contrato do banco: configure um resumo geral, rankings de produtos/clientes/categorias, comparacoes temporais e cortes relevantes, com medidas, ordenacao e limite de exibicao. O motor calcula essas agregacoes na Gold completa; nao infere receita liquida, lucro, pedidos ou cancelamentos sem campos e regras que sustentem essas metricas. Quando nao ha alvo preditivo declarado e evidencia suficiente, a aba explica por que nao e possivel prever com credibilidade e quais definicoes sao necessarias. A planilha separada de governanca continua responsavel por linhagem, regras, validacoes e reconciliacao. Quando houver estrela declarada e validada, sao publicados fatos e todas as dimensoes configuradas. O HTML da execucao acompanha o mesmo padrao interativo da esteira de arquivos (tabelas moviveis, destaque das ligacoes e guia Power BI com os nomes do modelo), ou apresenta um guia relacional interativo quando a estrela nao for apropriada. A execucao tambem publica o dashboard SQL no indice comum de paineis, servido por `python lake.py servir`, apenas depois da Bronze e Gold terem sido publicadas. Consulte o contrato comum em [padrao_entregas.md](padrao_entregas.md).

Como ler tudo em Python para gerar graficos nao escala, estatisticas descritivas e graficos do Excel executivo usam `TABLESAMPLE SYSTEM`, amostragem reproduzivel por blocos fisicos (nao aleatoria uniforme por linha), limitada a `limite_amostra_relatorio` por tabela. Pode sub-representar grupos raros e o resultado depende do arranjo fisico da tabela. O relatorio identifica a amostra e, quando ha `coluna_data` configurada, informa o periodo observado nela. Contagens operacionais e reconciliacoes usam o conjunto completo. O historico passa a registrar `run_id`, responsavel e versao das regras; execucoes antigas sem identificador ficam marcadas como historico legado.

### Escolha da modelagem Gold

`modelo_analitico` aceita `auto`, `estrela` ou `relacional`. Em `auto`, a estrela so e escolhida quando o projeto declara ao menos um papel `FATO`, um `DIM` e ha chaves estrangeiras entre as tabelas selecionadas ou relacoes explicitamente listadas em `relacionamentos`; sem isso, a Gold mantem tabelas relacionais e as relacoes encontradas, sem classificar tabelas por nomes ou suposicoes. Declare ali `tabela_origem`, `coluna_origem`, `tabela_destino` e `coluna_destino` quando o banco nao tiver constraints FK (para relacao composta declarada, use `colunas_origem`/`colunas_destino` como listas). No modelo relacional, a Gold recria PK, UNIQUE, FK (inclusive composta, role-playing e auto-relacionamento) e indices reais quando as colunas foram publicadas e os dados respeitam; orfa, destino nao unico ou coluna cortada por LGPD ficam registrados no guia com motivo e contagem, com cardinalidade, direcao de filtro e ativa/inativa por relacao. Antes de publicar, a esteira confere programaticamente banco x manifesto x HTML x DAX x FKs reais e barra a rodada se divergir. Use `estrela` quando os eventos, o grao, as dimensoes e as metricas forem apropriados para analise agregada. Use `relacional` para exploracao operacional, esquemas normalizados ou projetos cuja modelagem analitica ainda nao foi definida. O HTML de modelagem, separado do Excel executivo, reflete a escolha: estrela traz desenho interativo e guia para Power BI; relacional traz catalogo filtravel de entidades, chaves, relacoes e passos para escolher a modelagem do projeto.

O JSON `governanca_<run_id>.json` e apropriado para auditoria automatizada. O Excel de governanca nao inclui URL completa nem credenciais.

### Fato filho, calendario, hierarquias e seguranca (estrela)

Relacionamento fato->fato declarado (itens/pagamentos via pedidos, procedimentos via atendimentos, notas/mensalidades via matriculas) faz o fato filho **herdar as dimensoes conformadas ativas do pai** (tempo, cliente, paciente, aluno/curso), com `sk_*` e FK reais e a relacao listada no HTML. A chave do pai continua no filho como **chave degenerada** documentada (contar pais distintos com `DISTINCTCOUNT`; nunca ligar fato em fato no Power BI). Se o filho ja tem data propria, o tempo do pai vira relacao inativa nomeada (`sk_tempo_<pai>`). Heranca impossivel (chave do pai duplicada multiplicaria o filho) ou desligada (`herdar_dimensoes: false` na regra da tabela) fica registrada com motivo e instrucao manual no HTML e no manifesto; nada some sem registro.

O calendario tem **teto de data futura**: sem declaracao, hoje + 366 dias (`calendario.max_dias_futuros`); declare `calendario: {teto_data_futura: AAAA-MM-DD}` para teto fixo ou `sem_teto: true` para meta/previsao de longo prazo. Data acima do teto (ou abaixo de `piso_data_passada`, se declarado) nao estica o calendario nem some: a linha cai no membro `-1` e a quantidade fica contada no HTML/manifesto. As **demais datas declaradas do fato** (semantica `data_hora`/uso `temporal`, ou lista explicita `datas_papel` na regra da tabela) ganham `sk_tempo_<papel>` com relacao **inativa** nomeada para `dim_calendario` e instrucao `USERELATIONSHIP` no HTML (calendario role-playing).

**Hierarquias e RLS/OLS** declaram-se no banco, no mesmo vocabulario da esteira de arquivos, e sao conferidos contra as tabelas/colunas publicadas na Gold (referencia quebrada reprova nomeando o erro):

```yaml
hierarquias:
  geografia: {tabela: dim_clientes, niveis: [uf, cidade]}
seguranca:
  papeis:
    gerente_sul:
      filtros: [{tabela: dim_clientes, coluna: uf, valores: [PR, SC, RS]}]
      objetos_ocultos: [fato_pedidos.custo]
```

O declarado vira passo no HTML do modelo e artefato `<banco>_hierarquias_seguranca.md` ao lado dele, com a expressao DAX de cada filtro. Sem declaracao, a ausencia e declarada explicitamente no HTML e no artefato. Hierarquia e papel so existem dentro do Power BI publicado; Excel, HTML e Parquet da execucao contem todos os dados. Dimensao so-chave por LGPD (sem descritivo, nao filtra) e medida morando em dimensao (somar repete por linha do fato; marcar "Nao resumir") geram aviso explicito no HTML. Coluna duplicada provada por igualdade (`valor_total_texto` = `valor_total`) sai da Gold com registro, para o Power BI nao somar o mesmo valor duas vezes; divergiu, fica e o registro avisa.

Bronze e uma copia dos dados recebidos e pode conter dados pessoais. O diretorio `00_bronze` precisa de ACL restrita, criptografia de disco/backup e uma politica de retencao aprovada pela organizacao. A esteira nao apaga snapshots Bronze automaticamente; cada captura recebe `_status.json` (capturado, publicado ou falha) e capturas incompletas sao removidas. Silver e quarentena no PostgreSQL podem manter colunas restritas e exigem ACL, criptografia e retencao no destino. Os Parquets Silver e Gold removem colunas reconhecidas/classificadas como pessoais, mas heuristicas por nome nao substituem classificacao completa por metadados. Revise as regras LGPD antes de ampliar a publicacao.

## Performance e escalabilidade

- Extracao e carga usam lotes ajustaveis, cursor de streaming no SQLAlchemy e `COPY FROM STDIN` no PostgreSQL analitico; a memoria fica limitada ao lote e nao a tabela inteira.
- A origem PostgreSQL usa estimativas de catalogo no plano; contagem exata acontece durante a captura. Outras origens podem nao ter estimativa de linhas.
- A verificacao IQR e limitada por `quarentena_max_linhas_iqr` e `max_colunas_iqr_por_tabela`, pois percentis exatos ordenam os dados. Volumes acima do limite ainda aparecem nas distribuicoes da amostra; o relatorio de governanca registra quando o IQR foi ignorado.
- Fatos grandes sao particionados por ano quando ha uma coluna de data e o volume passa de `particionar_fato_acima_de`.
- `COUNT(DISTINCT)`, `ORDER BY random()` e `EXPLAIN ANALYZE` nao sao executados automaticamente na producao. `EXPLAIN ANALYZE` executa a consulta; use apenas com `SELECT` controlado e janela aprovada.
- Para dezenas/centenas de milhoes de linhas, latencia baixa ou atualizacao frequente, prefira read replica/CDC e Parquet em object storage; PostgreSQL de destino pode continuar como serving layer, enquanto DuckDB/Spark/warehouse pode virar engine de transformacao por projeto.

## Suporte de bancos

As origens homologadas nesta versao devem ter adaptador de catalogo, snapshot/isolamento, leitura por lotes, mapeamento de tipos e reconciliacao documentados. Instalar um dialect/driver SQLAlchemy, por si so, nao homologa um banco nem garante comportamento seguro. PostgreSQL usa protecao transacional nativa `READ ONLY`; em outros servidores, limite as credenciais a `SELECT` e valide a semantica de snapshot do servidor.

A camada de transformacao/publicacao desta versao e PostgreSQL e usa SQL PostgreSQL (`PERCENTILE_CONT`, `CREATE SCHEMA`, `COPY`, constraints e troca transacional de schemas). PostgreSQL e o unico destino de processamento/publicacao implementado. MySQL/MariaDB, SQL Server, SQLite e Databricks estao previstos como pontos de configuracao de origem, mas cada um exige driver, adaptador de catalogo e validacao de leitura, tipos, consistencia e reconciliacao antes de ser tratado como suportado. Databricks SQL exige hostname, HTTP path e configuracao de autenticacao; seu dialect SQLAlchemy e um pacote separado. Portar Gold para outro destino requer adaptador proprio e validacao daquele warehouse.

### Contrato semantico obrigatorio

Antes de ler os dados, `rodar_sql.py` valida objetivo e perguntas de negocio, escopo explicito das tabelas, descricao e regra de cada tabela, e descricao, semantica, uso analitico e classificacao de cada coluna. Relacionamentos precisam apontar para tabelas e colunas existentes. Relatorios configurados tambem precisam de titulo, descricao e interpretacao: por exemplo, deixar claro se receita e bruta ou liquida e qual o grao do indicador. O modo `--plano` lista lacunas; a execucao para antes de extrair dados se houver declaracoes ausentes. Nomes e tipos SQL nao sao usados para adivinhar significado ou papel.

O arquivo `.env.example` oferece campos vazios para credenciais locais de origens e destino PostgreSQL, MySQL/MariaDB, SQL Server, SQLite e Databricks. Copie para `.env` e preencha apenas os campos pertinentes. O template nao ativa nem homologa conectores; nesta versao apenas PostgreSQL analitico esta implementado como destino.

## Limites operacionais

- O `--plano` valida selecao e metadados; nao confirma espaco livre, permissoes de escrita no destino nem duracao real.
- Uma leitura consistente longa pode reter um snapshot MVCC no PostgreSQL de origem. Para tabelas enormes, prefira replica dedicada e limite de tempo aprovado.
- Escritas PostgreSQL e troca dos diretorios Parquet possuem rollback em erros durante a publicacao, mas filesystem e servidor SQL nao compartilham uma transacao distribuida. O manifesto e escrito depois das publicacoes; se uma etapa pos-publicacao falhar, a CLI informa explicitamente que os dados ja foram publicados. Confira o `run_id`, `_status.json` e manifesto antes do consumo. Um advisory lock no destino impede execucoes simultaneas do mesmo banco.
- Regras de negocio devem ficar em `config/bancos.yaml` e `sql/02_regras_negocio/`, versionadas e revisadas. Em modelo estrela, declare explicitamente `papel`, grao, chaves e relacionamentos; a esteira nao infere FATO/DIM a partir dos nomes das tabelas.

## Referencias tecnicas oficiais

- [PostgreSQL: transacoes somente leitura e isolamento](https://www.postgresql.org/docs/current/sql-set-transaction.html)
- [PostgreSQL: amostras de estatisticas aproximadas](https://www.postgresql.org/docs/current/planner-stats.html)
- [PostgreSQL: COPY para carga de alto volume](https://www.postgresql.org/docs/current/sql-copy.html)
- [PostgreSQL: particionamento declarativo e pruning](https://www.postgresql.org/docs/current/ddl-partitioning.html)
- [SQLAlchemy: cursores de streaming e `yield_per`](https://docs.sqlalchemy.org/en/20/core/connections.html#using-server-side-cursors-a-k-a-stream-results)
- [Microsoft SQL Server: conceder a menor permissao necessaria](https://learn.microsoft.com/en-us/sql/relational-databases/security/authentication-access/getting-started-with-database-engine-permissions)

## Referencias de conectores

- [SQLAlchemy: dialects incluidos e externos](https://docs.sqlalchemy.org/en/21/dialects/)
- [Databricks: SQLAlchemy dialect e autenticacao](https://docs.databricks.com/aws/en/dev-tools/sqlalchemy)

## Relatório completo a partir de qualquer fonte (PostgreSQL, MySQL, SQLite, MongoDB, Databricks)

Além da esteira ELT completa (`rodar_sql.py`, destino PostgreSQL), qualquer
fonte declarada na seção `fontes` de `config/bancos.yaml` gera o **mesmo
relatório completo da esteira de planilhas** — Visão Executiva com score e
melhor caminho, Dashboard colorido, Indicadores, Tendências,
Segmentos/Rankings, Cruzamentos/Distribuição, Análise Descritiva,
Descobertas e Soluções, Tomada de Decisão, Qualidade e Confiança, Glossário
e Preditiva quando declarada — pelo mesmo motor, sem duplicação:

```powershell
pip install -r requirements-fontes.txt   # só o driver da sua fonte
python -m motor.relatorio_fonte --fonte loja_postgres
python -m motor.relatorio_fonte --fonte loja_sqlite --saida relatorios
```

Como configurar, em linguagem simples:

1. No `.env`, coloque a conexão (a credencial nunca vai no YAML):
   `LOJA_PG_URL=postgresql://leitor:<SENHA_NO_ENV>@host:5432/loja` — troque pelo
   formato da sua fonte (`mysql://...`, `mongodb://...`, URL do Databricks
   SQL). SQLite não precisa: informe `arquivo: dados/loja.db`.
2. Em `config/bancos.yaml`, na seção `fontes`, declare `tipo`
   (`postgresql`, `mysql`, `sqlite`, `mongodb` ou `databricks`),
   `conexao_env` com o nome da variável, e as `tabelas` com papel
   (`FATO`/`DIM`/`TABELA`), `chave` (simples ou lista, se composta) e
   `coluna_data`. Sem nenhum `FATO` declarado o relatório reprova
   nomeando o problema — a maior tabela nunca vira fato por tamanho.
   Exemplos de todas as fontes estão comentados no próprio arquivo.
3. Ligações: a dimensão liga pela chave com o mesmo nome no fato ou
   por `relacionamentos` declarados na fonte (mesmo formato da esteira
   SQL: `tabela_origem`, `coluna_origem`, `tabela_destino`,
   `coluna_destino`; coluna pode ser lista para chave composta). É
   assim que FK com nome diferente (ex.: `produto_cod` → `produto_id`)
   e papel (vendedor/gerente na mesma dimensão) ligam. O que não liga
   fica registrado com motivo no manifesto e nas validações.
   No fato, `dimensoes: [clientes, produtos]` declara quais dimensões
   ele usa e `medidas: {receita: {soma: valor_bruto}}` declara as
   medidas oficiais — medida sobre atributo de dimensão é proibida
   (somaria o valor repetido por linha do fato) e fica registrada.
   `limite_linhas` na fonte e/ou na tabela funciona (vale o menor) e
   o truncamento é avisado como amostra, nunca como base completa.
4. Opcional: `analise.destaques/fluxo/qualidade/decisao` e
   `privacidade.mascarar` funcionam igual ao projeto de planilha;
   colunas de nome/e-mail/CPF/telefone são mascaradas automaticamente.
5. Rode o comando. Saem `<fonte>_relatorio_completo.xlsx`,
   `<fonte>_relatorio_erros.xlsx`, governança/devolução/regras
   sugeridas e o **modelo dimensional publicado** em `modelo/`
   (um Parquet por fato/dimensão/calendário, com SK, membro -1
   "Não informado" e `modelo/_manifesto.json` listando tabelas,
   relacionamentos publicados e não publicados com motivo, tabelas
   soltas `TABELA` e conflitos de dimensão contados). O HTML de star
   schema e o DAX descrevem exatamente esses Parquets — importe a
   pasta `modelo/` no Power BI seguindo o passo a passo do HTML.
   Linhagem (fonte, banco, schema, tabela, linhas lidas) vai sem
   nenhuma credencial.

A leitura é somente leitura (`SELECT`/`find` nas tabelas declaradas;
consulta declarada precisa começar com SELECT/WITH). Use um usuário de
banco só com permissão de leitura. O score de qualidade usa checagens reais
da leitura: cobertura, completude, duplicidade de chave, obrigatórias,
ligações fato→dimensão sem órfãs e frescor quando declarado
(`analise.qualidade.frescor_max_dias`).

Nível de prova desta versão: SQLite provado vivo de ponta a ponta;
PostgreSQL/MySQL/Databricks/MongoDB com conector implementado e testes de
interface com dublê fiel ao driver — homologação em servidor real de cada
um continua sendo um passo de validação no ambiente do projeto (tipos,
permissões e volume), como já dizia a seção "Suporte de bancos" acima.
