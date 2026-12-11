# Regras, erros e governança — guia em linguagem simples

## A regra de ouro (anti-adivinhação)

**Só vale regra que uma pessoa declarou na configuração ou confirmou.**
O computador pode *perceber* padrões nos dados ("parece que o total é
quantidade × preço"), mas isso é **hipótese**: sai no arquivo de regras
sugeridas com a evidência e a confiança, e **não é aplicado** até alguém
confirmar. Nada é rejeitado, corrigido ou apresentado como fato por
adivinhação.

## Declarar uma regra

No projeto de planilhas (`config/projetos.yaml`), na fonte SQL/Mongo ou no
banco (`config/bancos.yaml`), adicione um bloco `regras:`:

```yaml
regras:
  - id: total_confere            # nome curto da regra (opcional)
    tipo: formula                # ver tipos abaixo
    tabela: vendas
    coluna: total
    expressao: "quantidade * preco_unitario"
    tolerancia: 0.01
    severidade: bloqueia         # bloqueia = linha sai da análise
                                 # alerta   = linha fica, mas é sinalizada
    mensagem: "O total não bate com quantidade × preço."
    acao: "Recalcular na fonte."
```

Tipos disponíveis: `obrigatoriedade`, `unicidade`, `dominio` (lista de
valores), `faixa` (mínimo/máximo), `formato` (padrão/regex), `referencial`
(existir em outra tabela), `comparacao` (coluna × coluna ou valor, ex.:
entrega depois da venda), `formula` (conta que precisa fechar), `frescor`
(dado mais novo com no máximo X dias), `volume` (quantidade de linhas) e
`condicional` (quando o status é "entregue", a data de entrega é
obrigatória).

As regras antigas das colunas (`obrigatoria`, `valores`, `minimo`/`maximo`,
`chave`, `obrigatorias`, `positivas`) continuam valendo e aparecem no
catálogo de regras aplicadas. A configuração é validada antes de rodar:
regra escrita errada falha em segundos, apontando o campo.

## Confirmar uma sugestão

1. Rode a esteira e abra `<nome>_regras_sugeridas.yaml` (ou a aba
   "6. Hipóteses pendentes" do relatório de governança). Cada sugestão traz
   a evidência ("total = quantidade × preço exato em 30 de 30 linhas") e a
   confiança (0 a 1).
2. Se fizer sentido para o negócio, copie o bloco para o `regras:` da
   configuração, **apague a linha `status: sugerida`**, ajuste a severidade
   e rode de novo. A partir daí é regra declarada — e a confirmação fica
   versionada no Git.
3. Se não fizer sentido, ignore: hipótese ignorada nunca vira regra.

## Ler o relatório de erros (`<nome>_relatorio_erros.xlsx`)

A primeira aba responde, sem jargão: quantas linhas chegaram, quantas
tinham problema, qual foi o problema mais comum e o que fazer agora. Cada
erro aparece primeiro como frase humana — *"Esta linha de vendas está sem
uf, então ela ficou fora da análise"* — com a gravidade em linguagem comum
(● precisa corrigir / ● vale conferir). O detalhe técnico (origem, linha,
campo, valor, regra esperada, ação) está na aba "2. Erros por linha" e nos
agrupamentos, duplicadas, órfãs e fora do padrão. Dado pessoal sai
mascarado. O arquivo `<nome>_devolucao_erros.xlsx` é a versão enxuta para
enviar a quem gerou os dados corrigir na origem.

## Ler o relatório de governança (`<nome>_governanca_rastreabilidade.xlsx`)

É o recibo da análise: **de onde cada número veio**. A capa resume em
linguagem simples; as abas mostram o caminho fonte → Bronze → Silver →
Gold → relatório com contagens e impressão digital (hash), o catálogo do
que cada coluna significa (**só o que foi declarado** — o resto aparece
como "(não declarado)"), o perfil de cada coluna (tipo declarado ×
inferido, vazios, distintos, faixa, formato), as regras que valeram de
verdade com a versão da configuração, as hipóteses pendentes, o
mascaramento aplicado, o histórico de execuções comparável e a auditoria
(quem rodou, quando, com qual comando). O mesmo registro vai para
`<nome>_auditoria.jsonl`, que só cresce.

Na esteira SQL (PostgreSQL), o relatório de governança abre com a aba
"0. Comece aqui" no mesmo espírito, e papel de tabela (FATO/DIM) não
declarado aparece como hipótese — nunca como fato.

## A nota de qualidade

A nota (0–100) da capa do relatório completo reflete as regras declaradas:
linha separada para revisão e duplicada pesam na cobertura; alerta de
regra e regra de conjunto (volume/frescor) pesam no componente "Dentro das
regras". Hipótese pendente **não** baixa a nota — ela ainda não é regra.
