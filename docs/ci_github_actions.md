# CI — testes automáticos no GitHub Actions

O workflow já vai no repositório (`.github/workflows/testes.yml`, criado na
correção da auditoria de maturidade). Se o GitHub recusar a criação pelo
app (403 em `.github/workflows/`), o passo manual abaixo resolve em 1 minuto:

1. No GitHub, abra o repositório → **Add file → Create new file**.
2. Nome do arquivo: `.github/workflows/testes.yml`
3. Cole o conteúdo abaixo e faça commit na `main`.

```yaml
name: Testes

on:
  push:
    branches: [main]
  pull_request:

jobs:
  pytest:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
      - name: Instalar dependências
        run: pip install -r requirements-dev.txt
      - name: Rodar a suíte completa
        run: python -m pytest -q
```

A partir daí, todo push na `main` e todo pull request rodam a suíte completa
sozinhos; o resultado aparece como um ✓/✗ verde/vermelho no PR.
