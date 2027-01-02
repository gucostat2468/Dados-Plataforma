# Prova com dados públicos reais — mais de 5 frentes

Código: `motor_lake/fontes_publicas_reais.py`. Testes sem rede:
`tests/test_fontes_publicas_reais.py` (fixture mínima no formato de cada
fonte, transporte falso). Download real grava relatório, evidência e
manifesto fora do repositório, na estrutura de entregas (`ENTREGAS_DIR`).

Regras da prova: fonte oficial ou repositório público reconhecido, licença
e atribuição declaradas, sem chave, sem gasto, download limitado a 2 MB por
fonte, sem dado pessoal (cidade só agregada por categoria) e previsão só
com baseline + backtest, métrica traduzida em linguagem leiga.

| Frente | Empresa/órgão | Domínio | Licença/termos |
|---|---|---|---|
| IPCA mensal (SGS 433) | Banco Central do Brasil | macroeconomia/preços | ODbL v1.0 |
| PIB per capita do Brasil | Banco Mundial (WDI) | economia/desenvolvimento | CC BY 4.0 |
| Estados e regiões | IBGE | geografia/território | dados abertos federais, creditar IBGE |
| Receita anual da Apple | Apple Inc. via SEC EDGAR | empresa aberta/finanças | dados públicos SEC, acesso justo |
| Qualidade de vinho verde | UCI Machine Learning Repository | indústria/qualidade | CC BY 4.0, citar Cortez et al. (2009) |
| Reclamações 311 agregadas | Cidade de Nova York | serviço público/cidade | NYC Open Data Law, identificar fonte |
| Alvarás agregados | Cidade de Chicago | construção/cidade | termos da Cidade de Chicago, atribuir e exibir aviso |

## Rodar a prova real

No notebook (PowerShell), com a raiz de entregas criada e `ENTREGAS_DIR`
apontando para fora do repositório:

```powershell
python -m motor_lake.fontes_publicas_reais
```

Saída: `relatorio/fontes_publicas_reais.md`,
`evidencias/resultados_fontes_publicas.json` e `manifesto.json`/`MANIFESTO.md`
dentro de `ENTREGAS_DIR/fontes-publicas-reais/AAAA-MM-DD_v1-prova-real/`.
Cada resultado registra URL, data de acesso, bytes, SHA-256 do download,
licença, atribuição, limite e onde buscar fonte nova do mesmo domínio.

## Limites honestos

- Fixture de teste prova a lógica; número real só vem da execução com rede.
- Fonte que falhar fica declarada no relatório; a prova só é completa com
  mais de 5 resultados.
- Contagem de cidade é histórica acumulada e agregada: não é taxa por
  morador, não compara bairro e não traz linha pessoal.
- Previsão de série é baseline estatístico com erro de backtest declarado,
  não projeção oficial nem recomendação de investimento.

## Algoritmos e bibliotecas por resultado

| Frente | Algoritmo | Biblioteca |
|---|---|---|
| IPCA (BCB) | acumulado 12 meses por produto composto; baseline média móvel 6 meses; backtest expansivo, erro médio absoluto | Python padrão (`math`, `statistics`), coletor `urllib` |
| PIB per capita (Banco Mundial) | variação no período; baseline média 5 anos; backtest expansivo | Python padrão, `urllib` |
| Estados (IBGE) | só contagem/agrupamento por região — regra, sem modelo | Python padrão |
| Receita Apple (SEC) | filtro XBRL 10-K/FY sem duplicar; crescimento ano a ano — regra | Python padrão (`json`) |
| Vinho (UCI) | binário qualidade≥7; divisão determinística a cada 4; baseline classe comum; HistGradientBoosting; acurácia/AUC | scikit-learn; `zipfile`/`csv` padrão |
| NYC 311 / Chicago | agregação Socrata no servidor (top 10) + participação no topo — regra | Python padrão, `urllib` |

Comuns: coletor limitado a 2 MB com User-Agent identificado, SHA-256 via
`hashlib`, manifesto de entregas, pytest com transporte falso e seletor
determinístico das 32 bibliotecas visuais para o selo de cada dashboard.

## Dashboards comparativos

Código: `motor_lake/dashboards_fontes_publicas.py`; testes:
`tests/test_dashboards_fontes_publicas.py`. A partir do JSON de evidência,
gera `painel/dashboards_fontes_publicas.html` fora do repositório: cartão
comparativo das 7 frentes e um cartão por frente, real contra
baseline/modelo quando aplicável, ranking maior em cima, legenda acima do
gráfico, título-pergunta com período, como ler, leitura, decisão, selo da
biblioteca escolhida pelo seletor das 32, fonte/frescor e tabela com os
mesmos números. Renderização da evidência é SVG inline do motor (abre
offline no celular); o selo declara a biblioteca escolhida para o painel
vivo, sem fingir que ela desenhou o SVG.
