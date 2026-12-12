# Inventário de perspectivas — pesquisar antes de analisar

Regra permanente (definida pelo dono do projeto em 2026-12-12, condição de
confiança): **antes de qualquer análise, pesquisar todas as análises
possíveis para aquele projeto/domínio. Relatório completo é completo.**
Repetir o mesmo ângulo em vários gráficos disfarçado de análise é defeito.

## O processo, para qualquer projeto futuro

1. **Pesquisar o domínio antes de montar o relatório.** Buscar na web como o
   mercado analisa aquele assunto (dashboards de Power BI, relatórios do
   setor, indicadores que diretor/gerente/operação pedem, páginas e visuais
   usados). Registrar as fontes.
2. **Inventariar as perspectivas** em três baldes, sem misturar:
   - **Já temos:** o que o motor já gera a partir do declarado.
   - **Dá para derivar:** o que sai dos dados que já temos, só declarando
     configuração nova (nenhum dado inventado).
   - **Precisa de fonte nova:** o que exige dado que não temos — marcar
     explicitamente, dizer onde buscar dado público/legal e nunca fingir
     que a análise existe.
3. **Declarar a cobertura no relatório:** cada medida/dimensão/perspectiva
   aparece em algum ângulo, ou o relatório diz por que ficou fora.
4. **Visual pela pergunta:** cada página/painel responde uma pergunta de uma
   persona, com o visual certo (ranking = barra, evolução = linha,
   participação = pizza/rosca ou barra se a fatia for pequena, cruzamento =
   mapa de calor, composição = empilhado). Título é pergunta/frase completa,
   todo rótulo e toda fatia com número, termo técnico explicado junto.
5. **Espelho do Power BI:** o relatório ensina o que levantar no Power BI
   (páginas, visuais, medidas DAX pelo nome, segmentações), porque é lá que
   o dashboard vai ser criado, mantido e atualizado na empresa.

## Exemplo trabalhado — Campeonato Brasileiro (2026-12-12)

Pesquisa: dashboards de Power BI do Brasileirão e análises de futebol em
geral (classificação e aproveitamento por rodada, gols pró/contra como
mandante e visitante, posse de bola, chutes, faltas, cartões, escanteios,
artilharia, ocupação de estádio/público, valor de elenco, xG, forma recente,
confronto direto, probabilidade de título/rebaixamento).

- **Já tínhamos:** ranking e participação por mandante/visitante, tendência
  por temporada, cruzamento mandante × visitante, dispersão, distribuição,
  qualidade, ML com protocolo, dicionário DAX e roteiro Power BI.
- **Derivável dos dados que temos** (9.165 partidas, placares, datas, times,
  estádio/UF): classificação histórica (pontos, vitórias/empates/derrotas,
  saldo, aproveitamento), ataque × defesa, mandante × visitante, forma
  recente (últimos 5) e sequência/invicto, distribuição de resultados e de
  placares, ambos marcam, sem sofrer/sem marcar, confronto direto,
  evolução acumulada de pontos por temporada, eficiência (pontos por gol).
  Implementado de forma genérica em `analise.resultado` (confronto pareado
  declarado — serve para qualquer domínio com duas entidades e dois
  valores comparáveis, nada de regra de futebol fixa no motor).
- **Precisa de fonte nova:** posse de bola, chutes/chutes no alvo, passes,
  faltas, cartões, escanteios, impedimentos, artilharia/assistências,
  público e ocupação, arbitragem, xG e probabilidade de título/rebaixamento.
  Onde buscar dado público: FBref/StatsBomb (eventos e xG, cobertura
  parcial do Brasileirão), Kaggle (datasets abertos de estatísticas por
  partida), CBF (súmulas oficiais: público, arbitragem, cartões) e
  Transfermarkt (elenco/valor). Sem essa fonte ingerida e declarada, essas
  perspectivas ficam fora — declaradas como lacuna, nunca inventadas.

## Curadoria — uma análise de cada coisa (2026-12-12)

Completo não é exaustivo nem repetido. Regra sem exceção, definida pelo
dono após revisar um relatório de 146 páginas repetindo ranking de gols
casa por mandante/visitante/temporada/UF/confronto:

- **Nenhuma análise repetida.** Mesma pergunta, mesma medida ou mesma
  medida × dimensão já mostrada não aparece de novo em outra aba, painel
  ou tabela. Ranking, participação, colunas e tabela do mesmo par são
  UMA análise, não quatro. O motor mantém um registro único do relatório
  inteiro (`motor_lake/curadoria.py`); quem reivindica primeiro aparece,
  o resto é cortado e declarado na cobertura.
- **Tetos de curadoria:** dashboard com no máximo 12 painéis, segmentos
  com no máximo 3 análises, tendências com no máximo 2, cruzamentos com
  no máximo 2 (configurável em `analise.curadoria`). O que ficar de fora
  vai para o anexo de dados ou para a cobertura declarada.
- **Toda análise se explica:** o que está sendo analisado, período,
  exposição (temporadas/jogos/registros), como ler, o que conclui e o
  que não conclui. Rótulo de dados em todo gráfico; mapa de calor com
  legenda de cores explicada; ano/temporada sem separador de milhar.
- **Ranking de taxa exige exposição comparável:** eficiência, média e
  aproveitamento só ranqueiam quem tem pelo menos a mediana de
  exposição do grupo, com a base (confrontos e temporadas) visível na
  tabela. Quem lideraria sem o corte, com base pequena, é nomeado na
  leitura como não comparável — nunca lidera em silêncio.
- **Impressão enxuta:** área de impressão só nas colunas visíveis
  (coluna auxiliar de gráfico não vira página em branco), quebra de
  página antes de cada painel e anexo de dados imprimindo só a primeira
  página. Meta: dezenas de páginas no máximo, cada uma com propósito.

## Correção de inventário — as estatísticas JÁ estavam na fonte (2026-12-12)

Revisão cobrada pelo dono ("nada de posse de bola, escanteios, cartões —
você não pesquisou?"): o zip público já baixado do Kaggle
(`adaoduque/campeonato-brasileiro-de-futebol`, GPL 2) continha três
arquivos que a primeira extração ignorou. Inventário real das variáveis:

- **Partidas (9.165, 2003–2025):** temporada, rodada, data, hora,
  mandante, visitante, gols de cada lado, estádio, cidade (só 2025),
  UF de cada clube, formação e técnico (cobertura parcial) e
  arrecadação (só 2025).
- **Estatísticas por clube/partida:** chutes, chutes no alvo, posse de
  bola (%), passes, precisão de passe (%), faltas, cartões amarelos,
  cartões vermelhos, impedimentos e escanteios. Cobertura real:
  2015–2023 e 2025 completas, 2019 parcial (357 de 380 confrontos),
  2014 só 16 confrontos, **2024 sem registro** e 2003–2013 zerado na
  fonte (zero ali é ausência, não desempenho — vira lacuna, nunca
  entra como número). Precisão de passe só de 2018 em diante.
  Integradas via `analise.resultado.estatisticas` (colunas declaradas
  dos dois lados), cada variável analisada uma vez e em forma
  diferente: posse × aproveitamento (dispersão), escanteios por
  temporada (evolução), disciplina amarelo+vermelho por confronto
  (empilhado), chutes × gols por confronto (dispersão de conversão).
- **Gols por atleta (10.820 registros, 2014–2025)** e **cartões por
  atleta (20.953, 2014–2024):** artilharia e disciplina individual são
  deriváveis; entram quando declaradas como tabela própria.
- **Não temos, lacuna declarada:** público/ocupação (só arrecadação
  2025), xG, arbitragem, assistências e probabilidade de
  título/rebaixamento. Onde buscar: súmulas da CBF (público,
  arbitragem, cartões), FBref (cartões/faltas/cruzamentos por partida,
  sem escanteio), Kaggle público de público e renda, Transfermarkt
  (elenco/valor). Sem fonte ingerida, não se inventa número.

## Período explícito e fim do ranking repetido (2026-12-12)

- **Nenhuma pergunta vaga:** toda pergunta de painel carrega o período
  ("de 2003 a 2025") e janela móvel carrega a referência ("nos 5 jogos
  mais recentes de cada clube até 07/12/2025, último jogo da base"),
  com a coluna "Último confronto na base" mostrando até quando vai a
  janela de quem saiu da competição.
- **Ranking genérico cortado no confronto pareado:** com
  `analise.resultado` declarado, ranking/participação/colunas/rosca
  genéricos por medida×dimensão não entram — classificação, casa ×
  fora, forma, ataque × defesa e eficiência já cobrem; repetir seria
  a mesma análise com outro nome. Saldo e eficiência (rankings de
  taxa) são os primeiros cortados pelo teto de painéis (14).
- **Perspectivas que não são ranking:** ida × volta (1º × 2º turno),
  fase da temporada (quartos), década, distribuição de resultados e
  de placares, evolução acumulada, dispersões e evolução de
  estatística declarada — cada uma uma vez, com base e explicação.

## Todas as variáveis, rótulos sem amontoar (2026-12-12)

Regra: inventário completo de TODAS as variáveis de TODAS as tabelas da
fonte (`analise.resultado.inventario_variaveis`): cada uma entra em
alguma análise uma vez ou fica declarada fora com motivo (chave, derivado
do placar, espelho). Variável declarada em `estatisticas` sem forma
escolhida não some: ganha forma no rodízio evolução/dispersão (par de
empilhado não duplica). Seções de outras tabelas entram declaradas em
`secoes_extras` (pergunta, leitura, tabela, gráfico), uma vez cada.

Rótulo de dados nunca amontoa: linha/área longa só primeiro, último,
mínimo e máximo da série principal (série de apoio sem rótulo);
dispersão só nomes espaçados/extremos; empilhado sem rótulo em segmento
menor que 7% do total. O número completo fica na tabela de apoio.
