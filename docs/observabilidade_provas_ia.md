# Observabilidade e provas IA/ML/Big Data

Todas as bibliotecas citadas vivem em extras isolados por família; o
núcleo leve nunca importa pacote pesado na partida. Ausência é declarada,
erro é nomeado, e nenhuma biblioteca é chamada de instalada sem prova.

## Matriz

`motor_lake/provas_bibliotecas_ia.py` lista as 18 bibliotecas
(scikit-learn, XGBoost, LightGBM, CatBoost, Optuna, AutoGluon, FLAML,
MLflow, LangChain, LangGraph, LlamaIndex, Hugging Face, PyTorch,
TensorFlow, Keras, JAX, OpenCV, PySpark) com família, arquivo de extra,
frente, prova mínima e onde não usar. `estado_matriz()` confere
instalação/versão sem importar o pacote; `executar_prova()` importa de
forma preguiçosa só a biblioteca pedida.

Extras: `requirements-ml.txt`, `requirements-ml-tabular.txt`,
`requirements-automl.txt` (FLAML leve),
`requirements-automl-autogluon.txt` (AutoGluon isolado, pesado),
`requirements-mlops.txt`, `requirements-ia.txt`,
`requirements-deep-torch.txt`, `requirements-deep-tensorflow.txt`,
`requirements-deep-jax.txt`, `requirements-visao.txt`,
`requirements-bigdata.txt` (PySpark exige JDK 17).

## Comparação justa

Frentes tabulares/deep usam o mesmo protocolo público: UCI Wine Quality
(CC BY 4.0), alvo qualidade>=7, ordenação determinística, teste a cada
4, baseline da classe mais comum sempre ao lado, acurácia e AUC com
tradução leiga, tempo e memória registrados. RAG usa corpus público
curto com citação e recusa; agente LangGraph só executa após aprovação;
número de decisão nunca vem de LLM sozinho.

## Observabilidade

`motor_lake/observabilidade_ia.py`: log estruturado JSONL com redação
de segredo/prompt, registro por execução (biblioteca, versão, dataset
com hash, métrica, tempo, memória, limite), drift por PSI com leitura
leiga e alertas nomeados (erro, lentidão, drift). MLflow local registra
experimento/modelo sem servidor pago quando o extra está instalado.

## CI com teto

- CI rápido de PR: sem rede e sem extra pesado (matriz + observabilidade).
- `.github/workflows/treino-provas-ia.yml`: manual ou semanal, matriz por
  família isolada, timeout de 25 min por job, artefato pequeno com
  retenção de 14 dias, sem segredo. Treino repetido tem teto e gatilho
  nomeados; não roda a cada push nem consome minutos sem limite.
- Notebook de 4 GB não treina pesado local: prova pesada mora no CI ou
  em ambiente próprio, e o resultado volta como evidência fora do repo.

## Passo manual do workflow (permissão)

O app do GitHub não tem permissão `workflows` (push do arquivo em
`.github/workflows/` retorna 403). O workflow pronto está em
`docs/ci_treino_ia_workflow.yml`; para ativar, Gustavo copia esse
conteúdo para `.github/workflows/treino-provas-ia.yml` no GitHub ou no
notebook e commita. Sem esse passo, o treino agendado não roda — não
fingimos que está ativo.
