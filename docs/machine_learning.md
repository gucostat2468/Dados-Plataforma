# Machine Learning validado — guia em linguagem simples

A aba **12. Inteligência Preditiva** do relatório completo só publica modelo
que provou valor. Este guia explica como ligar, como ler e quando desconfiar.

## O protocolo (por que dá para confiar)

1. **Baseline primeiro.** Antes de qualquer modelo "inteligente", calculamos o
   chute simples: média histórica, último valor, média móvel e mesmo período
   do ano anterior (série temporal); classe mais comum (classificação).
2. **Backtest temporal.** O modelo treina só com o passado e é testado no
   período seguinte, em várias janelas. Série temporal nunca é embaralhada:
   embaralhar vazaria o futuro para o treino e inflaria o resultado.
3. **Todos competem.** Regressão linear, floresta aleatória, gradient boosting
   e rede neural (quando há histórico suficiente) aparecem lado a lado com
   MAE, RMSE, MAPE, sMAPE e viés (ou AUC, precisão, revocação, F1, Brier e
   matriz de confusão, na classificação).
4. **Trava anti-sorte.** Para ser aprovado, o modelo precisa errar pelo menos
   5% menos que o melhor baseline **e** vencer na maioria das janelas. Se
   nenhum passar, o relatório diz isso e publica só a referência simples,
   rotulada como tal. Previsão ruim disfarçada de boa não sai.
5. **Faixa de incerteza.** Toda previsão vem com faixa de 80% e 95%,
   calibrada nos erros do backtest, com a cobertura medida fora da
   calibração impressa na aba. Leia assim: "o real tende a cair aqui dentro;
   se cair fora, algo mudou".
6. **Cartão de identidade.** Cada modelo aprovado declara dado e período de
   treino, variáveis, erro no backtest, para que serve, para que **não**
   serve e as premissas.
7. **Monitoramento.** Quando o valor real chega, previsto × realizado é
   comparado; erro muito acima do backtest ou mudança de distribuição (PSI)
   dispara o gatilho de retreino.
8. **Reprodutibilidade.** Semente fixa (42): mesmos dados, mesmo resultado.

## Deep learning entra?

Rede neural (MLP) entra como candidata quando há histórico/volume
suficiente e só é escolhida se vencer no backtest. Em dado tabular pequeno
ela costuma perder para gradient boosting e é mais difícil de explicar.
Deep learning pesado (transformers etc.) só se justifica com volume de
texto, imagem ou série muito longa — sem isso, é custo sem prova.

## Como ligar (no `config/projetos.yaml`, bloco do projeto)

```yaml
ml:
  serie:          # previsão de demanda/receita/fluxo
    tabela: fato_pedidos
    data: data
    valor: valor_item
    horizonte: 6        # quantos períodos prever
    periodo: 12         # sazonalidade (12 = mensal com ciclo anual)
    eventos: [2026-11-27]   # datas de evento conhecidas (opcional)
  classificacao:  # ex.: quem tende a cancelar
    alvo: cancelou
    tabela: clientes
    data: data_cadastro     # com data, a validação é temporal
    custo_fn: 5             # errar deixando passar custa 5x o alarme falso
  segmentacao:    # RFM + grupos com estabilidade testada
    tabela: fato_pedidos
    cliente: cliente_id
    data: data
    valor: valor_item
  anomalias:      # fora do esperado sazonal; evento conhecido não é anomalia
    tabela: fato_pedidos
    data: data
    valor: valor_item
    eventos: [2026-11-27]
  texto:          # temas e sentimento por dicionário auditável, sem API paga
    tabela: nps
    coluna: comentario
    rotulo: sentimento      # opcional: mede a acurácia numa amostra rotulada
    dicionario:
      positivo: [ótimo, excelente]
      negativo: [péssimo, atraso]
      temas: {entrega: [atraso, entregador]}
  monitoramento:  # previsto x realizado de previsões anteriores
    tabela: previsoes
    previsto: previsto
    realizado: realizado
```

Vale para as duas esteiras: planilha e SQL/fontes (PostgreSQL, MySQL,
SQLite, MongoDB, Databricks) alimentam o mesmo motor. O scikit-learn já
vem no `requirements.txt`; numa instalação mínima, ele está isolado em
`pip install -r requirements-ml.txt`. Sem ele, o resto da plataforma
funciona e a aba avisa.

## Como ler a aba 12

A aba abre com o **resultado atual ao lado do preditivo**: cartões com o
último valor que já aconteceu, a próxima previsão e a faixa provável;
gráfico com a linha azul contínua (aconteceu), a laranja tracejada
(previsão) e a sombra da faixa provável, com a marca de onde termina o
real e onde começa a previsão; tabela período a período com aconteceu,
previsão, faixa e diferença; e a parte descritiva em texto corrido.

**Número técnico nunca aparece sozinho.** Toda métrica vem com a tradução
em frase humana e a referência de comparação, no mesmo lugar:

- **Erro médio (MAE):** "errou em média pouco mais de 3 pessoas por mês; a
  conta simples errava quase 7 — o modelo erra menos da metade do chute".
- **AUC:** "pegando um que saiu e um que ficou, acerta quem tinha mais
  risco em cerca de 74 de cada 100 vezes; chutar acertaria 50".
- Precisão/revocação/F1, calibração, cobertura da faixa, silhueta dos
  grupos e drift (mudança de perfil) seguem o mesmo padrão: frase prática
  + o que é bom, ruim ou chute.

- **Teste com o passado (backtest):** tabela aconteceu × o que o modelo
  previu, janela a janela, e todos os modelos comparados com o chute
  simples — modelo que não ganha dele não é publicado.
- **Faixa provável:** planeje pelo intervalo, não pelo número do meio.
  Estoque/caixa se dimensiona perto do topo da faixa; meta se cobra perto
  da previsão central.
- **Cartão do modelo:** se o seu uso está no "não serve para", não use.
- **Associação não é causa.** "Recência pesa" não prova que mexer na recência
  muda o resultado; prova que ela ajuda a antecipar.

## Onde ficam registrados os testes de ML (três formatos)

| Formato | Onde | Para quem |
|---|---|---|
| **Excel** | Aba **12. Inteligência Preditiva**, seção *Panorama dos Modelos*, dentro do relatório completo (e aba *10. Panorama dos Modelos* no relatório de governança) | Leitura humana, diretoria, quem não programa |
| **Markdown (.md)** | `datalake/5_controle/modelos/` — um cartão por modelo aprovado (`<projeto>_<tarefa>_<modelo>.md`) + `panorama_modelos.md` | Ler no VS Code/GitHub, versionar junto da documentação |
| **JSONL** | `datalake/5_controle/registro_modelos.jsonl` — uma linha JSON por experimento e por monitoramento | Auditoria e histórico legível por máquina |

O JSONL só cresce: cada execução acrescenta os experimentos dela (modelo,
hiperparâmetros, semente, variáveis, janelas de backtest com métricas por
janela e agregadas, baseline, decisão e motivo, cartão, hash dos dados e da
configuração) e os registros de monitoramento (previsto × realizado, erro,
alertas de degradação e retreinos). O panorama em Excel/Markdown mostra a
última situação de cada modelo — aprovado, barrado, monitorando ou
degradado — com erro contra o baseline, quando treinou, com que dado e a
próxima revisão (padrão 30 dias; ajuste com `ml: {revisao_dias: 60}`).
