# Cadastrar um negócio nunca visto

A plataforma não conhece o seu negócio de antemão — e não precisa conhecer.
Hospital, logística, educação, agro, SaaS ou qualquer outro entram **só com
configuração**, sem código novo. Cada projeto é um projeto: regra, persona e
vocabulário são declarados naquele projeto e não vazam para os outros.

## Passos simples

1. **Coloque os dados** em `datalake/1_bronze/<projeto>/` (planilha/CSV) ou
   declare a fonte (PostgreSQL, MySQL, SQLite, MongoDB, Databricks) em
   `config/bancos.yaml`, com a credencial só no `.env`.
2. **Descreva as tabelas** em `config/projetos.yaml`: colunas, tipos, chave,
   o que é obrigatório e os valores permitidos.
3. **Declare o modelo**: qual é o fato (os acontecimentos), o grão (o que é
   uma linha), a data que manda, as dimensões (quem/o quê/onde) e as medidas.
4. **Declare as regras do negócio** em `regras:` — faixa, domínio, fórmula,
   condicional, meta, fluxo de entrada/saída. Regra não declarada não vale:
   o sistema sugere hipóteses com evidência, e só aplica depois que você
   confirma colando na configuração.
5. **Dê nome às personas** em `analise.personas` (ex.: `gerencia: Gerência
   assistencial`, `fluxo: Secretaria acadêmica`). Sem declarar, os rótulos
   são genéricos — o sistema nunca presume que é comércio ou RH.
6. **Rode** `python lake.py rodar <projeto>` e abra o relatório completo.

## O que sai automaticamente

Relatório completo (executiva, dashboard, descritiva, descobertas, decisão),
relatório de erros humanizado, governança/rastreabilidade, dicionário DAX com
o máximo de medidas por persona, guia Power BI e, quando o histórico suporta,
Machine Learning validado contra baseline.

## Exemplo mínimo de personas e meta

```yaml
meu_negocio:
  nome_exibicao: "Meu Negócio"
  analise:
    destaques: [unidade, regiao]
    personas: {gerencia: "Gerência de operações", fluxo: "Gestão de capacidade"}
    metas: {"Total Valor (Eventos)": 1000000}
```

Prova viva: `tests/test_dominios_novos.py` roda hospital, logística,
educação, agro e SaaS de ponta a ponta só com YAML, conferindo que nenhum
vocabulário de outro domínio vaza na leitura.
