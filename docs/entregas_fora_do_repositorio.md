# Entregas fora do repositório e primeira prova ML tabular

O repositório é a fábrica: código, contrato e teste. Resultado de execução
fica fora dele, numa raiz separada apontada por `ENTREGAS_DIR` no `.env`
local. Gustavo só cria a pasta raiz no notebook; o motor cria o resto.

## No notebook (PowerShell, uma vez)

```powershell
New-Item -ItemType Directory -Force "C:\Users\leona\Dados-Plataforma-Entregas"
```

No `.env` local (nunca no Git nem no chat), deixe a linha assim:

```env
ENTREGAS_DIR=C:\Users\leona\Dados-Plataforma-Entregas
```

Não precisa criar subpasta nenhuma. Saída antiga não é movida nem apagada
sem inventário e decisão: esta regra vale para entrega nova.

## Estrutura automática

```text
Dados-Plataforma-Entregas/
  [cliente/]
    projeto/
      AAAA-MM-DD_versao-legivel/
        relatorio/  painel/  excel/  modelo/  evidencias/  dados/
        manifesto.json
        MANIFESTO.md
```

- Cliente só entra quando declarado; sem cliente, direto projeto/versão.
- Versão é legível (`v1-prova`), nunca só hash embaralhado.
- Manifesto lista projeto, versão, data, origem, modelo/IA usados sem
  segredo, arquivos com tamanho e SHA-256.
- Destino dentro do repositório reprova nomeado antes de escrever.

Código: `motor_lake/entregas.py`
(`criar_estrutura_entrega`, `registrar_manifesto`,
`validar_fora_do_repositorio`).

## Primeira prova ML tabular forte

`motor_lake/ml_tabular.py` roda a primeira prova da camada ML:

- dado sintético realista **rotulado** (não é treino de produção);
- baseline obrigatório (taxa histórica) e backtest temporal em janelas
  (treina no passado, testa no mês seguinte, sem embaralhar);
- scikit-learn quando instalado; LightGBM/XGBoost/CatBoost só quando o
  extra `requirements-ml-tabular.txt` estiver instalado — ausência é
  declarada no relatório, nunca fingida;
- Optuna/MLflow opcionais (`requirements-mlops.txt`); sem eles, o registro
  local JSON/Markdown na pasta de entregas continua valendo e o CI não
  exige instalação pesada;
- métrica traduzida em linguagem leiga, resultado real ao lado do
  preditivo em `evidencias/real_ao_lado_do_preditivo.csv` e faixa de
  incerteza pela variação entre janelas.

Saída da prova vai para a estrutura de entregas (relatório, modelo e
evidências), nunca para dentro do repositório.
