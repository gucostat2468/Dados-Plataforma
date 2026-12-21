# Funcionalidades 1–6 (painel, semântica, alertas, histórico e API)

O painel continua sendo **HTML que abre com dois cliques, offline, sem
servidor**. Painel vivo com porta/login (item 7) fica para depois, por
decisão registrada — nada aqui depende dele.

Tudo é genérico por projeto e declarativo no YAML (validado em
`motor_lake/validacao_config.py`, exemplo comentado em
`config/projetos.yaml`). Sem declaração, o recurso declara ausência;
nenhum número, meta ou limite é inventado.

## 1. Filtro cruzado completo + visão salva

- Clicar num gráfico (ECharts, chord/árvore D3, cidade no deck.gl)
  filtra **todos os cartões que têm aquela dimensão**.
- Vários filtros valem ao mesmo tempo (um por dimensão), com chips
  removíveis um a um e botão de limpar tudo. Os números são os
  publicados, só recortados — nada é recalculado no navegador.
- **Salvar visão** guarda filtros + medida de cada cartão na URL
  (`#visao=...`) e no navegador; reabrir restaura do mesmo jeito.
- Desligar: `funcionalidades: {filtro_cruzado: false, visoes_salvas: false}`.

## 2. Detalhe ao clicar

- Cada relatório publicado carrega uma **amostra limitada e declarada**
  das linhas por trás do agregado (padrão 100, teto 1000:
  `funcionalidades.detalhe_ao_clicar.limite`), capturada antes de
  agrupar e **mascarada pela mesma regra LGPD** dos relatórios.
- Clicar abre a gaveta no próprio painel mostrando as linhas do recorte
  clicado, o total real e o limite da amostra. Sem detalhe publicado,
  a gaveta declara a ausência em vez de fingir dado.
- Limite honesto: é amostra para investigar, não a base inteira; a
  base completa continua no Gold/Parquet.

## 3. Alerta de regra de negócio

```yaml
alertas_negocio:
  sla_estourado:
    titulo: "SLA estourado"
    metrica: receita        # métrica da camada semântica
    operador: "<"
    limite: 100000
    mensagem: "Confira o cartão antes de decidir."
```

A rodada avalia a regra sobre o número publicado e grava
`_alertas_negocio.json` com texto pronto para WhatsApp + resumo do
cartão. **Nada é enviado por conta própria**: `python lake.py alertas
<projeto>` mostra o aviso; quem envia é você (ou um agendamento que
você aprovar). Print do cartão: exportação PNG/PDF do painel já inclui
os filtros ativos no cabeçalho.

## 4. Camada semântica de métricas

```yaml
metricas_semanticas:
  receita:
    rotulo: Receita
    dono: Financeiro
    unidade: BRL
    formato: moeda
    agregacao: soma
    fato: fato_vendas
    coluna: valor
```

Indicador definido **uma vez** (dono, fórmula/agregação, unidade,
formato). A rodada calcula do fato publicado (ou do relatório já
agregado, só quando a agregação fecha sem inventar média de médias),
publica `_metricas_semanticas.json`, o painel lê o mesmo artefato, o
guia Power BI ganha a seção com o DAX da mesma definição e a API lê o
mesmo valor. **Divergência entre definição, painel e DAX reprova a
publicação** (`conferir_camada_semantica`). Sem fonte publicada, a
métrica declara ausência com motivo.

## 5. Agendamento com histórico (sem Airflow)

```yaml
agendamento:
  cron: "0 7 * * 1-5"
  variacao_relevante_percentual: 5
```

Cada rodada registra as métricas em
`5_controle/historico_rodadas_<projeto>.jsonl` e compara com a rodada
anterior: **aviso só quando a variação passa do limiar declarado** (ou
métrica nova/sumida). `python lake.py historico <projeto>` mostra a
comparação. Quem chama no horário é o relógio do sistema
(cron/Task Scheduler) ou o agendamento do Muse executando
`python lake.py rodar <projeto>` — desenho gravado em
`<projeto>_agendamento.json` no Gold. Airflow só quando houver volume
recorrente que justifique.

## 6. API da camada gold

```yaml
api_gold:
  habilitada: true
  token_env: API_GOLD_TOKEN   # nome da variável; segredo só no .env
  limite_pagina: 500
```

`python lake.py api-gold <projeto> --porta 8765` sobe leitura local dos
números conferidos: `GET /metricas`, `GET /metricas/<nome>`,
`GET /relatorios`, `GET /relatorios/<id>/linhas?pagina=&tamanho=`.
Autenticação `Authorization: Bearer <token>` (sem token configurado, a
API fecha com 503), paginação com total, erro padronizado
`{"erro": {"codigo", "mensagem", "status"}}` e **nenhuma coluna
pessoal crua** na resposta. Documentação gerada em
`<projeto>_api_gold.md` no Gold. Isto é leitura sobre artefato
publicado — não é o painel vivo do item 7.
