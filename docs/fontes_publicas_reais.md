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
