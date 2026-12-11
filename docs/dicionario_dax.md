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

Na esteira SQL, os mesmos arquivos `.md`/`.dax` saem na pasta Gold e o
catálogo entra no `star_schema.html` da execução.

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
