# Camada aditiva Universal Analytics Platform (itens 1 a 10)

Camada nova sobre o núcleo existente, sem mudar o que já funciona.
Módulo: `motor_lake/uap.py`. Testes: `tests/test_uap_itens_1_10.py`.

1. **IDs únicos** — projeto, análise, execução, extração, regra, insight,
   relatório e entregável com prefixo legível e sufixo único.
2. **Orquestrador de demandas** — `python lake.py demanda "texto" --projeto nome`
   classifica natureza, complexidade e risco, planeja só os motores
   necessários e declara pendência de período/fonte sem inventar.
3. **Regras com homologação** — dono, versão, aprovação, conflito entre
   critérios homologados e impacto por análise/execução. Versão nova
   nunca apaga a anterior nem altera histórico em silêncio.
4. **Banco interno de histórico** — SQLite em
   `5_controle/uap_historico.sqlite3`, consultável sem depender de Excel.
5. **Confiabilidade formal** — `VALIDATED`,
   `VALIDATED_WITH_LIMITATIONS`, `PENDING_APPROVAL`, `BLOCKED`, `FAILED`,
   por evidência, sem percentual genérico.
6. **Observabilidade** — duração, linhas, status e erro por etapa.
7. **Casos de referência** — `python lake.py casos-referencia` confere
   NPS, faturamento, conversão, deduplicação e join com resultado conhecido.
8. **Exportações do modelo** — TMDL, SVG e PNG (PNG exige Pillow;
   ausência é declarada, nunca fingida).
9. **Interface de produto** — `python lake.py gestao` gera HTML offline
   de gestão: projetos, frentes, execuções, aprovações, entregas,
   confiabilidade e histórico, com legenda dentro do cartão acima do
   gráfico e selo da biblioteca em cada visual.
10. **Motores opcionais** — DuckDB, Polars e Pandera em
    `requirements-fontes.txt`, só onde o volume justificar; ausência é
    nomeada com o comando de instalação.

Limites honestos: o orquestrador classifica por regras determinísticas,
não é IA generativa; a interface lê o banco interno local; TMDL gerado é
ponto de partida e a prova final é importar no Power BI Desktop.
