# Cadastrar um negócio nunca visto

A plataforma não conhece o seu negócio de antemão — e não precisa conhecer.
Hospital, logística, educação, agro, SaaS ou qualquer outro entram **só com
configuração**, sem código novo. Cada projeto é um projeto: regra, persona e
vocabulário são declarados naquele projeto e não vazam para os outros.

## Passos simples

1. **Coloque os dados** em `datalake/1_bronze/<projeto>/` (planilha/CSV) ou
   declare a fonte (PostgreSQL, MySQL, SQLite, MongoDB, Databricks) em
   `config/bancos.yaml`, com a credencial só no `.env`.
2. **Descreva as tabelas** em `config/projetos.yaml`: colunas, tipos, chave,
   o que é obrigatório e os valores permitidos.
3. **Declare o modelo**: qual é o fato (os acontecimentos), o grão (o que é
   uma linha), a data que manda, as dimensões (quem/o quê/onde) e as medidas.
4. **Declare as regras do negócio** em `regras:` — faixa, domínio, fórmula,
   condicional, meta, fluxo de entrada/saída. Regra não declarada não vale:
   o sistema sugere hipóteses com evidência, e só aplica depois que você
   confirma colando na configuração.
5. **Dê nome às personas** em `analise.personas` (ex.: `gerencia: Gerência
   assistencial`, `fluxo: Secretaria acadêmica`). Sem declarar, os rótulos
   são genéricos — o sistema nunca presume que é comércio ou RH.
6. **Rode** `python lake.py rodar <projeto>` e abra o relatório completo.

## O que sai automaticamente

Relatório completo (executiva, dashboard, descritiva, descobertas, decisão),
relatório de erros humanizado, governança/rastreabilidade, dicionário DAX com
o máximo de medidas por persona, guia Power BI e, quando o histórico suporta,
Machine Learning validado contra baseline.

## Exemplo mínimo completo (copiar, colar e ajustar)

Um projeto inteiro, do arquivo ao relatório — troque nomes, colunas e
valores pelos do seu negócio. `origem` é o nome como está no cabeçalho
da planilha; o nome da coluna no YAML é o nome limpo usado no resto.

```yaml
meu_negocio:
  nome_exibicao: "Meu Negócio"
  privacidade: {mascarar: [cliente]}
  tabelas:
    atendimentos:
      arquivos: "atendimentos.csv"
      chave: [codigo]
      colunas:
        codigo: {origem: "Código", tipo: inteiro}
        data_atendimento: {origem: "Data", tipo: data, obrigatoria: true}
        cliente: {origem: "Cliente", tipo: texto}
        unidade: {origem: "Unidade", tipo: texto, valores: [Centro, Norte]}
        valor: {origem: "Valor (R$)", tipo: numero, minimo: 0}
  modelo:
    dimensoes:
      dim_unidade: {tabela: atendimentos, chave: unidade}
    fatos:
      fato_atendimentos:
        tabela: atendimentos
        grao: [codigo]
        data: data_atendimento
        dimensoes: [dim_unidade]
        medidas: [valor]
        degeneradas: [unidade]
  relatorios:
    resumo:
      fato: fato_atendimentos
      medidas: {total: {soma: valor, formato: moeda}}
    por_unidade:
      fato: fato_atendimentos
      agrupar_por: [dim_unidade.unidade]
      medidas: {total: {soma: valor, formato: moeda}}
```

## Atributo que muda (SCD), dimensão em dois papéis e ponte M:N

Chave desconhecida em projeto, modelo, dimensão ou fato **reprova**
nomeando a chave, o caminho e as chaves conhecidas — declarar no
lugar errado não some em silêncio. As declarações certas:

```yaml
modelo:
  dimensoes:
    dim_cliente:
      tabela: vendas
      chave: cliente
      atributos: [cidade_cliente]
      # tipo 2: guarda cada versão com vigência; o fato liga na
      # versão vigente na data dele (histórico preservado).
      # tipo 1: sobrescreve pelo mais recente (histórico
      # reatribuído de propósito). Sem scd, atributo divergente
      # para a mesma chave reprova a publicação — nada de moda
      # silenciosa reatribuindo o passado.
      scd: {tipo: 2, vigencia_de: data}
    dim_cidade: {tabela: vendas, chave: cidade_origem}
    dim_categoria: {tabela: pedido_categorias, chave: categoria}
  fatos:
    fato_vendas:
      tabela: vendas
      grao: [pedido]
      data: data
      dimensoes: [dim_cliente]
      # mesma dimensão em dois papéis: sk_cidade_origem e
      # sk_cidade_destino, cada um da sua coluna do fato
      papeis_dimensao:
        - {dimensao: dim_cidade, papel: origem, coluna: cidade_origem}
        - {dimensao: dim_cidade, papel: destino, coluna: cidade_destino}
      medidas: [valor]
  # muitos-para-muitos fato × dimensão: a ponte publica o grão do
  # fato + sk da dimensão (+ peso, se declarado). Fato ligado direto
  # em outro fato reprova nomeado; snowflake (dimensão em dimensão)
  # não é declaração suportada nesta esteira e também reprova.
  pontes:
    ponte_pedido_categoria:
      tabela: pedido_categorias
      fato: fato_vendas
      dimensao: dim_categoria
      peso: peso
```

No star schema HTML, no guia Power BI e no dicionário DAX, papel de
dimensão e ponte aparecem nomeados, não somem: cada papel é uma
relação `fato[sk_<dimensão>_<papel>]` → dimensão — a primeira
ligação com a dimensão fica ativa e os papéis seguintes entram
**inativos** (só uma relação por par fato-dimensão pode ficar ativa
no Power BI), ativados pela medida oficial com `USERELATIONSHIP`.
A ponte aparece como tabela entre fato e dimensão
(fato 1:* ponte *:1 dimensão, direção única nos dois lados, nunca
bidirecional), com peso e órfãs contadas; o recorte do fato pela
dimensão é pela medida oficial da ponte — ponderada pelo peso
quando declarado, `TREATAS` sem peso. Somar o fato direto por essa
dimensão duplicaria a linha em cada membro. A trava HTML ×
publicado e a garantia de entregas reprovam a publicação se ponte
ou papel declarado não estiver na página/catálogo.

## Exemplo mínimo de personas e meta

```yaml
meu_negocio:
  nome_exibicao: "Meu Negócio"
  analise:
    destaques: [unidade, regiao]
    personas: {gerencia: "Gerência de operações", fluxo: "Gestão de capacidade"}
    metas: {"Total Valor (Eventos)": 1000000}
```

Prova viva: `tests/test_dominios_novos.py` roda hospital, logística,
educação, agro e SaaS de ponta a ponta só com YAML, conferindo que nenhum
vocabulário de outro domínio vaza na leitura.

## Arquivo que já está na nuvem (S3/ADLS) como Bronze

Se o arquivo chega num bucket em vez de pasta local, declare a fonte e a
tabela lê dela; a esteira baixa para o Bronze no começo da rodada:

```yaml
meu_negocio:
  fontes:
    arquivo_nuvem:
      tipo: nuvem
      endereco: s3://meu-bucket/entrada/vendas.csv
      # sha256: <hash esperado, opcional>  # divergência não troca a foto
  tabelas:
    vendas:
      fonte: arquivo_nuvem
      chave: id
      colunas: {id: {tipo: inteiro}, valor: {tipo: numero}}
```

Credencial nunca no YAML nem no endereço (link assinado expira e vaza):
ela vem só do ambiente do provedor (`AWS_*`/`AZURE_*` no `.env`).
Download parcial tenta de novo e, se persistir, a foto anterior continua
valendo; arquivo vazio/corrompido para a extensão declarada não
substitui a foto boa; no `modo: acumular`, conteúdo idêntico ao já
baixado não vira duplicada.

Vários arquivos no mesmo prefixo (um por mês, por exemplo): endereço de
prefixo terminando em `/` + `padrao` de nomes. O conjunto baixa
conferido e só troca inteiro (um arquivo corrompido mantém a foto
anterior completa); a ordem de leitura é a do nome; subpastas são
preservadas (partição `ano=2026/` vira coluna). No `modo: foto`, arquivo
que sumiu da origem some do Bronze e arquivo novo entra; no
`acumular`, o histórico fica. Duplicada de linha entre arquivos é a
`chave` declarada da tabela que resolve.

```yaml
    arquivo_nuvem:
      tipo: nuvem
      endereco: s3://meu-bucket/entrada/
      padrao: "vendas_*.csv"
```

## Retenção e limpeza declaradas

Sem declarar, nada é apagado além do padrão do espelho (vigente +
anterior). Declarando `retencao`, só sai o que foi declarado — nunca o
rollback, nunca arquivo colocado à mão no Bronze:

```yaml
meu_negocio:
  retencao:
    versoes_nuvem: 3            # versões do espelho mantidas (mínimo 2)
    bronze_acumulado_dias: 90   # foto acumulada mais velha que isso sai
```

`versoes_nuvem` menor que 2 reprova: vigente + anterior (o rollback)
sempre ficam, e versão de publicação simultânea nunca é apagada.
`bronze_acumulado_dias` só apaga foto acumulada reconhecida de fonte em
`modo: acumular` vencida pelo prazo; a foto acumulada mais recente de
cada fonte fica sempre (rollback local). Toda limpeza é auditada em
`5_controle/limpeza.jsonl`: quando, regra declarada, o que apagou
(arquivo, tamanho, idade) e o que ficou como rollback.
A retenção do Bronze não apaga nada na origem: se o objeto continua no
bucket, a próxima rodada em `acumular` baixa de novo — para parar de
voltar, remova também na origem ou ajuste o `padrao`.
