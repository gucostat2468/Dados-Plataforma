# Guia offline gerado por projeto (2026-12-24)

Pedido do Gustavo: guia offline de um projeto só (ex.: Santander) não
serve. O Dados-Plataforma precisa **gerar** o guia completo de qualquer
projeto que aparecer, sabendo de qual projeto está falando mesmo sem ver
background — para ele continuar se o crédito do chat acabar.

## Como usar

```bash
python -m motor.guia_offline projeto_confirmado.json --saida guia-<projeto>/
# ou .yaml; exemplos em docs/exemplos-guia-offline/
```

Entra o **inventário confirmado**: empresa, projeto, nicho confirmado,
personas/decisões, regras de negócio declaradas, tabelas/colunas
(estrutura e contagens), modelo declarado, medidas DAX declaradas,
identidade e `confirmado: true`.

**Sem confirmação, não guia:** falta nicho/persona/regra/inventário/
confirmação → sai só `PERGUNTAS-ANTES-DE-GUIAR.md`, nada adivinhado.
Coluna sensível (LGPD) é bloqueada pelo nome/tipo, valor nunca lido.

## O que o gerador decide (pelo projeto, nunca receita fixa)

- **Abas** pelas decisões/personas e sinais dos dados (tempo, categoria,
  geo, funil) — ou `abas_declaradas`, se o projeto já decidiu.
- **Quadrados** pelas perguntas, formato pelo visual, coordenadas na
  grade 1920×1080 em `mapa-quadrados.json` (fonte da verdade).
- **Clique a clique** em linguagem natural pt-BR, do começo (preparar
  página) ao fim (conferir, salvar, publicar, celular), cada passo com
  print da interface do Power BI em português apontando onde apertar
  (`motor/assets/prints-powerbi-ptbr/`, render fiel declarado, não é
  captura do PC do Gustavo).

## Pacote offline (abre sem internet e sem chat)

`GUIA.html` autocontido (prints embutidos uma vez) · `GUIA.md` ·
`mapa-quadrados.json` · `tema.json` · `FONTES.md` · `CHECKPOINT.md` ·
`prints/` · ZIP ao lado da pasta.

## Limites honestos

Não lê banco/planilha (inventário vem da esteira/intake); não inventa
medida, regra, meta, denominador nem logo; background continua nascendo
no Figma com identidade oficial e entra como arquivo do projeto. Prova
final é montar no Power BI Desktop do Gustavo e conferir no aparelho.
