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
