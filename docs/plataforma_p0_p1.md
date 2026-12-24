# Plataforma P0/P1 — fundação reutilizável (roadmap bigtech, 2026-12-24)

Módulo: `motor/plataforma.py` · Testes: `tests/test_plataforma_p0_p1.py`

## O que entrou
- **P1 Manifesto de projeto versionado (semver)** com os 5 portões de
  entendimento: sem nicho confirmado, personas/decisões, regras declaradas,
  inventário e confirmação explícita, o sistema só pergunta — não adivinha.
- **P0 Ambientes selados** dev/homologação/produção: sintético nunca entra
  em produção, dado real nunca desce; promoção um passo por vez, com
  aprovação nomeada.
- **P0 Segurança de base**: RBAC por projeto (menor privilégio, sem papel =
  negado, isolamento entre projetos) e varredura de segredo em texto/arquivos
  (placeholder de exemplo não gera falso positivo).
- **P0 Backup/restauração provados**: ZIP com manifesto SHA-256, restauração
  em pasta limpa conferindo hash arquivo a arquivo, proteção contra zip-slip.
- **P1 SDK/certificação de conector**: interface única (descobrir esquema,
  ler incremental, watermark) + somente leitura declarada na origem.
- **P1 Pacotes de domínio como configuração**: varejo, RH e pesquisa de
  mercado com vocabulário/KPI/denominador; nicho novo entra por configuração,
  sem tocar no motor.
- **P1 Template dourado**: do manifesto confirmado à estrutura do projeto
  (manifesto, README, checklist, contratos, testes) sem passo manual escondido.
- **P2 (contrato)**: chave de idempotência de execução e retry só idempotente.

## CI com PostgreSQL real — proposta completa, passo do Gustavo
Já temos CI (`testes.yml` roda a suíte em push na main e em PR). O limite
nomeado: sem PostgreSQL real, os testes de servidor pulam por falta de
`PG_TESTE_URL`. A proposta completa está em `docs/ci-postgres-proposta.yml`
(PostgreSQL 16 como serviço, healthcheck, `PG_TESTE_URL` apontando para ele).
Ela **não** foi aplicada em `.github/workflows/` porque o app do GitHub não
tem permissão `workflows`: colar o conteúdo em `.github/workflows/testes.yml`
direto na web do GitHub. CI verde prova a suíte; servidor real só prova com
esse workflow aplicado.

## Limites honestos
- RBAC aqui é a regra pura testável; autenticação, cofre de segredos e
  RLS/OLS reais vivem no ambiente de execução (notebook/servidor do Gustavo).
- Backup provado em volume de teste; exercício cronometrado com volume
  realista e retenção por projeto são o próximo passo (P0 item 4 completo).
- Databricks/Mongo real, Power BI Desktop e iPhone 8: só o ambiente do
  Gustavo confirma. Produção continua assistida, não autônoma.
- Merge só com aprovação expressa do Gustavo nomeando o PR.
