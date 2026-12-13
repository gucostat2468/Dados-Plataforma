# Comece aqui

Guia rápido da Plataforma de Dados: como rodar, como adicionar um projeto
novo e como adicionar uma regra nova. A ideia central: **projeto novo ou
regra nova é configuração + teste, sem mexer no motor.**

## 1. Instalar e conferir

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -r requirements-dev.txt   # só para rodar os testes
python lake.py validar                # confere os YAMLs sem rodar nada
python -m pytest -q                   # suíte de testes (dados sintéticos)
```

Segredos vão no `.env` (copie de `.env.example`); nunca no Git e nunca
dentro dos YAMLs — neles vai só o **nome** da variável.

## 2. Rodar a esteira de arquivos

```powershell
python lake.py descobrir       # inventário do Bronze e erros de leitura
python lake.py rodar todos     # valida e processa os projetos configurados
python lake.py rodar <projeto> # um projeto só
python lake.py painel todos    # regenera os painéis
python lake.py servir          # painéis em http://localhost:8080
```

Fluxo: fontes em `datalake/1_bronze/<projeto>/` → Silver limpo com
quarentena e qualidade → Gold com modelo (estrela ou relacional),
Parquet, relatórios Excel e guia Power BI. Cada arquivo lido gera um
registro de linhagem em `datalake/5_controle/linhagem.jsonl` (origem,
hash, quando, regra aplicada). Dados gerados não são versionados.
Dataset Parquet particionado (`ano=2024/regiao=Sul/*.parquet`, padrão
`arquivos: "vendas/**/*.parquet"`) tem a coluna da pasta lida como dado,
e dataset Delta (`_delta_log/`) é lido pelo log: arquivo removido na
origem não volta; protocolo não suportado (deletion vectors) para
nomeando o motivo, sem ler pela metade.

## 3. Rodar a esteira SQL (PostgreSQL)

```powershell
python rodar_sql.py --banco treino_erp --listar
python rodar_sql.py --banco treino_erp --plano   # dry-run, não grava
python rodar_sql.py --banco treino_erp
```

Detalhes em [esteira_sql.md](esteira_sql.md). Origem é somente leitura e
origem = destino é bloqueado.

## 4. Adicionar um projeto novo (qualquer domínio)

1. Crie a pasta `datalake/1_bronze/<meu_projeto>/` e coloque as fontes.
2. Declare o projeto em `config/projetos.yaml`: tabelas, colunas (tipo,
   obrigatória, faixa, valores permitidos), chave, modelo
   (dimensões/fatos) e relatórios. O cabeçalho do próprio arquivo
   documenta cada campo; copie o bloco de um projeto parecido e ajuste.
3. Rode `python lake.py validar` — erro de configuração aparece em
   segundos, apontando o campo exato.
4. Rode `python lake.py descobrir` e confira o inventário: aba sem
   tabela mapeada ou cabeçalho divergente pausa a publicação de propósito.
5. Rode `python lake.py rodar <meu_projeto>` e confira Silver, Gold,
   quarentena e o relatório completo. O comando imprime onde abrir cada
   entrega; o principal é
   `datalake/3_gold/<meu_projeto>/<meu_projeto>_relatorio_completo.xlsx`.
   Um exemplo mínimo completo, pronto para copiar e ajustar, está em
   [negocio_novo.md](negocio_novo.md).

Opções úteis por tabela: `aba` (nome ou índice), `cabecalho_linha`
(cabeçalho fora da 1ª linha), `remover_linha_total: true` (planilha com
linha de total), `lista: dados.itens` (JSON com a lista aninhada) e
`membro_zip: "*DRE*.csv"` (qual arquivo ler dentro de um ZIP com vários
candidatos; com um único arquivo suportado, não precisa declarar).
CSV com separador/codificação variados é detectado na leitura.

## 4.1 Regras de qualidade, erros e governança

Só vale regra declarada no YAML ou confirmada por uma pessoa: o
perfilamento sugere hipóteses com evidência e confiança, mas nunca aplica
sem confirmação. Cada execução entrega relatório de erros humanizado
(frase simples antes do detalhe técnico), governança/rastreabilidade
(de onde cada número veio), arquivo de devolução para a fonte, regras
sugeridas em YAML e auditoria em JSONL — nas duas esteiras. Guia:
[regras_erros_governanca.md](regras_erros_governanca.md).

## 5. Adicionar uma regra de evento nova

Eventos são declarativos em `regras/eventos.yaml`. Exemplos:

```yaml
- evento: Aniversário da loja
  tipo: campanha
  prioridade: 4
  regra: {tipo: data_fixa_anual, mes: 3, dia: 15}
  janela: {dias_antes: 7, dias_depois: 7}

- evento: Fechamento contábil
  tipo: calendario
  prioridade: 5
  regra: {tipo: ultimo_dia_util_mes, mes: 12}
```

Tipos de regra: `mes_inteiro`, `intervalo_anual` (pode cruzar o ano),
`data_fixa_anual`, `dia_da_semana_do_mes` (ocorrência `-1` = última),
`apos` (regra base + dias — é assim que a Black Friday é a sexta após a
4ª quinta de novembro), `pascoa` com deslocamento (Carnaval −47,
Corpus Christi +60), `ultimo_dia_util_mes` e `datas_fixas`. Cada evento
aceita `janela`, `vigencia: {de, ate}` e `excecoes` por ano.

Calendário por projeto, com herança:

```yaml
eventos:
  herdar: regras/eventos.yaml   # conjunto global/domínio
  feriados_br: true             # soma os feriados nacionais
  remover: [Black November]     # o que este projeto não usa
  eventos: [...]                # sobrescreve pelo nome / adiciona
```

Regra nova entra com teste em `tests/test_eventos_genericos.py`,
incluindo os casos de borda (ano bissexto, virada de mês/ano, evento em
fim de semana ou feriado).

## 6. Dados sintéticos para testar sem dado real

```powershell
python gerador_sintetico.py varejo --linhas 1000 --semente 42 --sujeiras
python gerador_sintetico.py nps --linhas 500
python gerador_sintetico.py rh --linhas 300
python gerador_sintetico.py supermercado --linhas 1000
```

Mesma semente = mesmos dados em qualquer máquina. `--sujeiras` injeta
espaços, caixa alta, valores faltantes e duplicadas para exercitar
limpeza e quarentena.

## 7. Privacidade (LGPD)

Por projeto, no `projetos.yaml`:

```yaml
privacidade:
  mascarar_automatico: true   # cpf/email/telefone + nome de pessoa/endereço
  mascarar: [observacao]      # colunas extras pelo nome
```

O mascaramento vale só para as cópias publicadas (Silver/Gold/
relatórios); fatos e relatórios são calculados com o dado íntegro antes.
Dado pessoal nunca é versionado: o `.gitignore` protege `datalake/`,
`dados/` e `saida/`.
