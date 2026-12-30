# Acervo de 25 bibliotecas no motor e seletor por dashboard

Regra permanente (Gustavo, 2026-12-25): as 25 bibliotecas ficam
gravadas **no Dados-Plataforma**, não só na memória do agente. Para
cada dashboard de cada projeto, o seletor escolhe a melhor biblioteca
pela pergunta, forma do dado, volume e destino — e declara o motivo
(selo do cartão). Sem limite por projeto: painel pode usar quantas das 25 a demanda pedir — 30 dashboards, cada um com a melhor biblioteca.

## Como usar

```python
from motor_lake.catalogo_bibliotecas import escolher_biblioteca, escolher_para_projeto

escolher_biblioteca("telemetria", pontos=800_000)
# -> uPlot, motivo leigo, alternativas, status no motor, selo, anatomia

escolher_para_projeto([
    {"nome": "Receita no tempo", "forma": "serie_temporal"},
    {"nome": "Mapa de entregas", "forma": "geo_volume"},
])
# -> escolha por dashboard + resumo, sem limite de bibliotecas
```

Formas válidas: ver `FORMAS` em `motor_lake/catalogo_bibliotecas.py`.
Forma desconhecida é erro nomeado — nunca chute nem molde anterior.

## Status honesto no motor (main, 2026-12-25)

- **Vendorizadas (desenham offline hoje):** Apache ECharts, D3, deck.gl.
- **Catalogadas (escolhidas pelo seletor, renderizam após vendorizar):**
  as outras 22. MapLibre, Leaflet, Three.js, Vega-Lite/Deneb, GSAP e
  Observable Plot estão provadas em vitrine e no PR #61 (sem merge).
- Biblioteca catalogada nunca promete gráfico: até vendorizar com a
  licença ao lado, o cartão abre na tabela de valores e o selo declara.

## Anatomia obrigatória de todo cartão

Título-pergunta com período → como ler em frase leiga → legenda de
cor/forma/escala acima do gráfico → número com contexto → rótulo
visível → leitura só com evidência → decisão → selo biblioteca+motivo
→ fonte/frescor → tabela com os mesmos números. O seletor devolve
essa lista em `anatomia_obrigatoria` para a trava conferir.

## Próximos passos nomeados

1. Painel consumir `escolher_para_projeto` e gravar a escolha no manifesto.
2. Vendorizar sob demanda, uma por PR, quando um projeto chamar a
   especialista (licença conferida na versão instalada).
3. Trava: selo do cartão divergindo do manifesto reprova a publicação.

## Quantidade flexível de dashboards (2026-12-25)

Não existe número-alvo de dashboards — nem 5, nem 10, nem 30, nem 50.
`planejar_dashboards(variaveis, analises)` inventaria as variáveis do
projeto e as análises que elas sustentam; a quantidade é o **resultado**
desse inventário. Projeto enxuto gera poucos, projeto rico gera muitos,
e nenhum dashboard nasce só para encher painel: análise repetida (mesma
pergunta + variáveis + forma) reprova nomeando, análise sem variável
real reprova, variável fora do inventário reprova, e variável sem
análise volta declarada em `variaveis_sem_analise` — nunca vira
dashboard inventado. Cada dashboard planejado já sai com a melhor
biblioteca das 25 escolhida para ele, sem limite de bibliotecas.
