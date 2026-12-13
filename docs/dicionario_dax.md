# Dicionário DAX completo de cada projeto

Toda rodada que publica um modelo fato/dimensões gera, junto do guia Power BI,
o catálogo completo de medidas DAX que aquele modelo suporta com sentido.

## Onde fica

Na pasta Gold do projeto:

- `<projeto>_dicionario_dax.md` — para ler e buscar: nome leigo, o que a
  medida responde, DAX, formato sugerido, exemplo de leitura e cuidado.
- `<projeto>_medidas.dax` — só as medidas oficiais, para colar no Power BI
  (Ferramentas de tabela → Nova medida, uma de cada vez).
- `<projeto>_star_schema.html`, aba **Dicionário DAX** — busca, filtro por
  família e copiar com um clique.
- `<projeto>_modelo.xlsx`, aba **Dicionário DAX** — o mesmo catálogo em tabela.

Na esteira SQL (`rodar_sql.py`), os mesmos arquivos `.md`/`.dax` saem na
mesma pasta do HTML do modelo (`02_gold/relatorios/<run_id>/`), gerados do
modelo Gold publicado e validados contra ele antes da publicação: referência
a tabela/coluna inexistente barra a rodada. O HTML (estrela ou guia
relacional) mostra o mesmo catálogo dos arquivos.

## Famílias de medidas

Base (total, média, menor, maior, preenchidos, distintos) · Participação e
concentração (% do total, % do selecionado, ranking e top 5 por dimensão) ·
Tempo (MTD, QTD, YTD, mês anterior, mesmo mês do ano anterior, variação,
média móvel 3/6/12) · Comparativos e metas · Dimensões · Fluxo de entrada e
saída (admitidos, demitidos, saldo, quadro, rotatividade, tempo de casa) ·
Qualidade (% sem par, % vazio, duplicadas do grão) · Machine Learning.

## Anti-adivinhação

Medida oficial só nasce de tabela/coluna declarada e presente no modelo
publicado. O que depende de regra de negócio não declarada sai marcado como
**sugestão a confirmar** e fica fora do arquivo `.dax`:

- **Meta**: declare em `analise.metas` no `config/projetos.yaml`, usando o
  nome exato da medida, ex.: `metas: {"Total Valor total (Vendas)": 100000}`.
  Aí a meta e o atingimento % viram oficiais.
- **Previsão de ML**: só vira medida oficial quando a tabela de previsões do
  modelo aprovado (data, previsao, min80, max80) estiver publicada no modelo.
- **Fluxo**: as datas de entrada/saída precisam estar numa tabela do modelo.
- **Agregação**: medida não-aditiva nunca ganha soma oficial. A agregação
  declarada manda (`medidas: {coluna: media|distintos|unico|minimo|maximo|
  contagem|soma}`; na esteira SQL, `agregacao:` no metadado da coluna).
  Sem declaração, nome de média (nota, preço, taxa, percentual) gera média,
  e estoque/saldo (snapshot semi-aditivo) sai como sugestão até declarar a
  regra de leitura.
- **Tempo**: MTD/QTD/YTD e comparativos oficiais só para fato com
  `sk_tempo` publicado e ligado ao `dim_calendario`. Fato sem `sk_tempo`
  recebe sugestão nomeada, nunca time intelligence oficial.

## Máximo por persona, robustez e regra por projeto

Cada medida traz a **persona que pede** (Diretoria, Gerência comercial,
Operação, RH, Financeiro). Participação, tempo e ranking são gerados para
todas as medidas de soma do fato, com extremos com nome (quem é o maior/
menor), médias por dia e por grão distinto, e tetos anti-explosão
configuráveis em `analise.dax.limite_rankings_por_fato`.

Regras deste projeto, declaradas em `analise` no `config/projetos.yaml`:

- `razoes`: ticket médio, margem etc. — `{ticket_medio: {numerador: "Total Valor (Vendas)", denominador: "Pedido id distintos (Vendas)", rotulo: "Ticket médio"}}`. Sem as medidas-base neste projeto, sai como sugestão.
- `condicoes`: contagens condicionais — `{entregues: {fato: fato_vendas, coluna: status, operador: "=", valor: Entregue, rotulo: "Pedidos entregues"}}`.
- `ano_fiscal_fim`: `"06-30"` gera o YTD fiscal ao lado do ano civil.
- `bidirecionais`: `[{dimensao: dim_loja, fato: fato_vendas}]` gera a medida
  com `CROSSFILTER(..., BOTH)` só nela — não mude a direção no modelo.
- `treatas`: `[{fato: fato_vendas, coluna_fato: loja_nome, dimensao: dim_loja,
  coluna_dimensao: loja}]` filtra o fato pelos valores selecionados da
  dimensão, mesmo sem relacionamento direto.

Fato com mais de uma data (pedido, entrega, pagamento): a ativa vai em
`modelo.fatos.<fato>.data` e as outras em `datas_papel: [data_entrega,
data_pagamento]`. Elas entram no fato publicado, o calendário cobre o
período delas e o dicionário gera a medida por papel com `USERELATIONSHIP`
— no Power BI, crie a relação dessas colunas com o calendário como
**inativa** (linha tracejada); só uma data pode ter relação ativa. Data
extra sem declarar vira sugestão nomeando a coluna, nunca some em silêncio.

## Segurança de linha/coluna (RLS/OLS) declarada

Declare os papéis em `seguranca.papeis` no `config/projetos.yaml`:

```yaml
seguranca:
  papeis:
    gerente_sul:
      descricao: "Só a região Sul, sem ver custo"
      filtros:
        - {tabela: dim_loja, coluna: regiao, valores: [Sul]}
        - {tabela: dim_vendedor, coluna: email, usuario: true}
      colunas_ocultas: [fato_vendas.custo]
```

`filtros` é o RLS (uma expressão DAX por tabela; `usuario: true` compara
a coluna com `USERPRINCIPALNAME()`, quem está logado) e
`colunas_ocultas` é o OLS. A validação confere tabela/coluna no modelo
publicado, dimensão ligada a algum fato (senão o filtro não se propaga)
e contradições (ocultar chave de relacionamento, filtrar coluna oculta).
Valor de filtro que não existe nos dados vira aviso no guia — grafia
errada faria o papel não ver nada, em silêncio. O arquivo
`<projeto>_seguranca_rls.md` sai com as expressões e o passo a passo
(Modelagem → Gerenciar funções → publicar → atribuir pessoas/grupos).

**Limite importante:** papel só vale dentro do Power BI publicado. Excel,
HTML, painel e Parquet gerados pela esteira contêm todos os dados, sem
filtro de papel — não distribua esses artefatos para quem um papel
restringe.

Medidas de tempo só são oficiais com calendário contínuo (sem buracos) e
data ativa declarada no fato; várias datas sem declarar qual manda, ou
calendário furado, viram sugestão com o motivo. Nomes com apóstrofo,
colchete ou acento são escapados no DAX, e medida nunca colide com nome
de coluna. O arquivo `.dax` sai em ordem de dependência: medida citada
sempre aparece antes de quem a cita.

## Modelo composto / DirectQuery declarado

Tabela que fica no banco de origem e só é consultada pelo Power BI
(modelo composto) declara-se em `modelo.remotas`:

```yaml
modelo:
  remotas:
    dim_produto_remota:
      modo: directquery        # ou dual (cache + origem)
      origem: "SQL Server da empresa"   # descrição, nunca credencial
      tabela: dbo.produto
      colunas: [produto_id, nome, categoria]
      relacionamentos:
        - {tabela_local: fato_vendas, coluna_local: produto_id,
           coluna_remota: produto_id}
```

A validação confere nome sem colisão com tabela local, modo, colunas sem
repetir e relacionamento apontando para tabela/coluna local publicada e
coluna remota declarada; credencial na descrição reprova. O guia Power
BI ganha a seção do modelo composto e sai
`<projeto>_modelo_composto.md` com passo a passo e medidas DAX de
exemplo (só referenciam a remota; colar depois de conectar).

**Limite importante, em linguagem simples:** a remota não é copiada para
o lake — Parquet, Excel, HTML e painel não a contêm e as medidas oficiais
não a usam. No DirectQuery cada clique consulta o banco na hora (lento
ou fora do ar = relatório lento ou erro), a relação local↔remota é
limitada (filtro não propaga como numa relação comum, chave sem par pode
sumir do recorte) e há teto de 1 milhão de linhas por consulta do
Power BI. No modo dual há cache: mais rápido, podendo mostrar dado de
minutos atrás.

## Incremental refresh / hybrid table declarado

Partição por data do fato no Power BI declara-se em `modelo.incremental`:

```yaml
modelo:
  incremental:
    fato_vendas:
      coluna_data: data        # padrão: a data ativa do fato
      arquivar: {quantidade: 5, unidade: anos}
      atualizar: {quantidade: 30, unidade: dias}
      hibrido: false           # true: partição tempo real (Premium/PPU)
      detectar_mudancas: atualizado_em   # opcional
```

A validação confere fato declarado, coluna do tipo data, janelas
positivas em anos/meses/dias e janela de atualização não maior que a de
arquivo. O guia Power BI ganha a seção do incremental (com avisos
calculados dos dados: quantas linhas saem do modelo, quantas ficam na
partição arquivada, quantas estão sem data) e sai
`<projeto>_incremental_refresh.md` com parâmetros `RangeStart`/`RangeEnd`,
expressão M e passo a passo. As medidas DAX oficiais não mudam.

**Limite importante, em linguagem simples:** o incremental só existe no
Power BI publicado (Service) — Parquet, Excel, HTML e painel continuam
foto completa. A cada atualização só a janela `atualizar` é relida:
correção em linha mais antiga **não entra**, e linha mais velha que
`arquivar` **sai do modelo** e some do relatório. A primeira publicação
lê tudo. Hybrid table exige capacidade Premium/PPU.
