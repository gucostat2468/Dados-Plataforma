# Segurança: segredos só no .env, rate limit e PostgreSQL fechado

Regra do Gustavo (2026-12-24): nenhum segredo em código nem em arquivo —
tudo no `.env` local (ou cofre). Nem senha de mentira em exemplo: exemplo
usa marcador `<SENHA_NO_ENV>`. A varredura (`motor/plataforma.py`) reprova
senha em URL e atribuição de segredo, e teste de regressão varre o
repositório inteiro: achado novo quebra a suíte nomeando o arquivo.

Limite honesto: nenhuma trava promete "invasão nunca vai acontecer".
O que existe é defesa em profundidade — cada camada reduz a superfície e
o estrago se uma falhar. Segurança máxima é prática contínua, não um botão.

## Segredos

- URL com senha, token e chave só em variável do `.env` (ignorado pelo Git)
  ou cofre de segredos; YAML declara só o **nome** da variável.
- `.env.example` lista nomes, sem valor. Chave privada (`.pem/.key/id_*`)
  está no `.gitignore`.
- Vazou (commit, print, log)? Rotacionar na hora: trocar a senha/token na
  origem invalida o vazado; apagar do arquivo depois não basta.

## Rate limit (API gold)

- Servidor escuta só em `127.0.0.1`, token Bearer vindo do `.env`.
- Teto por IP + impressão do token: `API_GOLD_RATE_LIMIT_POR_MINUTO`
  no `.env` (padrão 60/min). Estourou: HTTP 429 com `Retry-After`.
- Cliente de fonte externa já respeita 429/`Retry-After` com espera —
  nunca martelar a origem.

## PostgreSQL: rede, usuário e sessão

1. **Rede fechada**: nunca expor a porta 5432 na internet. `listen_addresses`
   em localhost ou rede privada/VPN; firewall só para quem precisa.
2. **Autenticação forte** no `pg_hba.conf`: `scram-sha-256` (nunca `trust`
   fora de localhost de treino, nunca `md5` legado em produção).
3. **TLS em host remoto**: o motor reprova URL remota sem
   `?sslmode=verify-full` (ou require/verify-ca) — senha e dado não
   trafegam em claro.
4. **Usuário somente leitura na origem** (menor privilégio), com limite de
   conexões e timeouts no próprio papel. Modelo (senha digitada no psql,
   nunca escrita em arquivo):

   ```sql
   CREATE ROLE leitor LOGIN CONNECTION LIMIT 5;
   \password leitor
   GRANT CONNECT ON DATABASE <banco> TO leitor;
   GRANT USAGE ON SCHEMA <schema> TO leitor;
   GRANT SELECT ON ALL TABLES IN SCHEMA <schema> TO leitor;
   ALTER DEFAULT PRIVILEGES IN SCHEMA <schema>
     GRANT SELECT ON TABLES TO leitor;
   ALTER ROLE leitor SET default_transaction_read_only = on;
   ALTER ROLE leitor SET statement_timeout = '10min';
   ALTER ROLE leitor SET lock_timeout = '30s';
   ALTER ROLE leitor SET idle_in_transaction_session_timeout = '2min';
   ```

5. **Sessão do motor**: origem conecta com
   `default_transaction_read_only=on`, timeouts de consulta/lock/ocioso,
   pool pequeno (2, sem transbordo) e `connect_timeout` — abuso ou consulta
   travada morre nomeada, não prende nem derruba o banco.
6. **Destino separado**: analítico é outro banco/usuário; origem e destino
   iguais são bloqueados antes de gravar.
7. **Auditoria e backup**: log de conexão no servidor, backup com
   restauração provada por hash; sem prova, backup é só esperança.

## O que só o ambiente do Gustavo confirma

`pg_hba.conf`/`listen_addresses` do notebook, firewall, TLS com certificado
real e usuário SELECT-only criado no PostgreSQL dele. O código impõe o que
dá para impor; o servidor dele fecha o resto seguindo esta página.
