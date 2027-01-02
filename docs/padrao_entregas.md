# Padrao de entregas dos projetos

Este contrato vale para todos os projetos e execucoes da plataforma, com dados reais ou ficticios. A origem pode ser arquivo ou banco SQL; a pasta, os nomes e as camadas variam conforme o projeto, mas o pacote de consumo e rastreabilidade permanece consistente. Dados ficticios devem estar claramente identificados como sinteticos e nunca apresentados como resultados de producao.

O padrao de hierarquia, acessibilidade, formatos numericos, graficos e impressao esta em [padroes_relatorios_excel.md](padroes_relatorios_excel.md).

## Projetos baseados em arquivos

Cada execucao entrega Silver, quatro relatorios Excel Gold, o modelo dimensional e o painel web do projeto:

- **Silver - dados tratados:** `<projeto>_dados.xlsx`.
- **Silver - qualidade:** `<projeto>_qualidade.xlsx`, com estado e validacoes das colunas.
- **Os quatro relatorios Gold:** `<projeto>_modelo.xlsx`, `<projeto>_relatorio_completo.xlsx`, `<projeto>_relatorios.xlsx` e `<projeto>_relatorio_erros.xlsx`. O modelo documenta as tabelas; o relatorio completo conta a historia do negocio em indicadores, tendencias, segmentos, descobertas e previsao; relatorios guarda os resultados detalhados; relatorio_erros registra problemas encontrados. Qualidade e governanca permanecem em entregaveis proprios.
- **Pasta Gold `modelo/`:** uma tabela Parquet por dimensao e fato publicados, incluindo calendario quando declarado. Ela e a fonte tabular do desenho e do consumo analitico.
- **Modelagem e Power BI:** HTML autonomo com desenho interativo, tabelas arrastaveis, relacionamentos selecionaveis e guia de implementacao com os nomes, campos e medidas daquele projeto.
- **Painel web:** dashboard do projeto e indice geral com os projetos recebidos em Bronze e ja disponiveis para analise. Projetos SQL publicados tambem aparecem nesse indice, com seus indicadores Gold e link para a modelagem.

O indice e servido junto com os paineis da esteira de arquivos por `python lake.py servir`; o projeto SQL e identificado como `SQL <banco>` para nao se confundir com um projeto de mesmo nome recebido por arquivo.

O arquivo original recebido fica preservado em Bronze segundo a configuracao e a politica de acesso do projeto. Dimensoes, fatos e calendario so sao publicados quando as regras de negocio e o grao permitem defini-los; a esteira nao inventa a modelagem.

## Projetos baseados em SQL

Cada execucao entrega dois arquivos Excel separados:

- **Relatorio executivo e analitico:** `<banco>_relatorio_executivo_analitico.xlsx`.
- **Governanca e rastreabilidade:** `<banco>_governanca_rastreabilidade.xlsx`.

A execucao tambem publica o snapshot Bronze, dados Silver e as tabelas Gold em Parquet diretamente em `02_gold/modelo/`, sem pastas por tabela. Se uma tabela precisar de varios lotes, os arquivos recebem o nome da tabela e o sufixo da parte ou do ano, permanecendo no nivel raiz; o manifesto lista os arquivos correspondentes a cada tabela. Quando o contrato de negocio declara uma estrela, a pasta contem um arquivo ou conjunto de partes por fato e dimensao; quando uma estrela nao e adequada ou nao pode ser sustentada pelas regras declaradas, preserva-se o modelo relacional e suas relacoes. A pasta de relatorios inclui o JSON de auditoria e o HTML do modelo. O projeto SQL tambem deve aparecer no indice do painel web quando sua Bronze estiver disponivel, com dashboard alimentado pelos indicadores Gold daquela execucao.

O HTML SQL segue o mesmo padrao de uso do HTML de arquivos: se houver estrela, traz desenho interativo que permite mover tabelas e destacar relacoes, alem de um guia Power BI especifico para o modelo. Se o modelo for relacional, traz o guia interativo de entidades e relacoes, com orientacoes para decidir e montar a modelagem sem rotular entidades incorretamente como fatos ou dimensoes.

## Requisitos comuns

- Os arquivos e o HTML devem corresponder a mesma execucao, ao mesmo escopo e a mesma versao das regras.
- Para arquivos, os quatro Excels Gold sao exatamente `modelo`, `relatorio_completo`, `relatorios` e `relatorio_erros`; o diretorio Gold `modelo/` contem as tabelas dimensionais e fatos em Parquet. Os Excels Silver de dados tratados e qualidade continuam entregas complementares.
- O indice do painel web deve refletir os projetos presentes em Bronze e publicar um dashboard para cada projeto processado. A entrada do painel nao deve listar projetos sem entrega analitica valida como se estivessem prontos.
- O mesmo contrato de painel vale para projetos SQL: o indice inclui o projeto quando o snapshot Bronze e os resultados correspondentes foram publicados, e seus graficos usam indicadores Gold reconciliados.
- O relatorio completo e a analise completa para diretoria: visao executiva com dashboard e nota de qualidade, indicadores, tendencias com comparativos, segmentos e rankings, cruzamentos e distribuicao (inclui fluxo entrada/saida quando declarado), descobertas e solucoes ranqueadas por impacto, qualidade e confianca (score auditavel), glossario leigo e inteligencia preditiva quando sustentada. Erros linha a linha, governanca e tabelas fato/dimensao ficam nos entregaveis proprios.
- As abas executivas apresentam uma previa curta e legivel; quando um agrupamento ultrapassa a previa, abas de detalhamento no mesmo arquivo preservam todos os grupos agregados que a consulta entregou. Limites aplicados no SQL precisam aparecer como aviso de truncamento, nunca como se fossem resultado completo.
- Insights devem apontar medida, recorte e periodo, mostrar extremos e variacoes quando comparaveis e declarar limitacoes. Medias nao podem ser somadas nem recombinadas entre grupos sem denominadores; associacao nao prova causa; receita bruta nao e lucro sem custos declarados.
- Cobertura analitica e definida pelas perguntas, medidas, dimensoes e regras declaradas; o motor de analise descritiva gera rankings, comparativos, cruzamentos, distribuicao, eventos e fluxo a partir dessas declaracoes (chave opcional `analise` no projeto: destaques, fluxo, qualidade). Nao cruza colunas sem semantica nem inventa causa: fato, hipotese e recomendacao sao separados.
- Formatos numericos seguem a semantica: anos e contagens inteiros, moeda com unidade, percentuais como percentuais e identificadores como texto. As abas usam titulos descritivos, contexto curto, hierarquia visual consistente, filtros nas tabelas e graficos escolhidos pela pergunta analitica.
- O Excel de governanca SQL deve permitir rastrear origem, regras, transformacoes, problemas, validacoes, reconciliacao e linhagem. O Excel executivo SQL segue as mesmas abas de negocio do relatorio completo de planilhas; modelagem fica no HTML proprio.
- A Gold deve ser sustentada pela Silver e reconciliada antes da publicacao. A modelagem e documentada com o grao, chaves e relacionamentos declarados.
- O desenho e o guia devem ser navegaveis sem depender de servicos externos e devem usar nomes e caminhos reais dos artefatos publicados.
- Entregas sinteticas seguem a mesma organizacao e apresentacao, mas identificam sua natureza ficticia, o mecanismo usado no teste e as limitacoes de compatibilidade ou escala.
- Uma origem real nunca e alterada pela analise. A captura SQL usa acesso de leitura; escrita e transformacao ocorrem em destino analitico separado.

## Trava de garantia das entregas (nenhuma entrega errada em silencio)

Antes de publicar, em todas as esteiras (arquivos, SQL e fontes) e em qualquer projeto, atual ou futuro, a trava transversal (`motor_lake/garantia_entregas.py`) confere as entregas contra o modelo publicado daquela esteira. Divergencia reprova a publicacao antes da troca e a entrega anterior fica intacta; falha de relatorio completo, erros/governanca, guia ou star schema nao e mais "aviso" com publicacao mesmo assim.

- Dicionario DAX auditado em producao: toda medida oficial referencia tabela/coluna existente no publicado, a agregacao oficial respeita a declarada (somar medida declarada media/distintos/minimo/maximo/percentual reprova), formato presente e reconhecido, time intelligence so com calendario ligado ao fato, USERELATIONSHIP so sobre relacionamento existente, oficial x sugestao rotulado e contagens batendo; a escrita do dicionario rele o artefato e confere que sugestao nao vazou para o `.dax` oficial.
- Arquivo prometido existe e nao esta vazio, incluindo arquivo citado dentro do guia/HTML (a promessa `_dicionario_dax.md`/`_medidas.dax` "na mesma pasta" sem os arquivos reprova).
- Planilha abre, nenhuma aba vazia, grafico com titulo (no grafico ou na celula do bloco) e pelo menos uma serie com rotulo de dados visivel.
- HTML/JSON integros, painel com linhas/medidas iguais as do relatorio publicado, Parquet do modelo com as linhas do publicado, governanca reconciliando recebidas/aproveitadas e ML declarado com baseline e backtest/teste declarados na aba.
- Aprovada, a rodada publica `_garantia_entregas.json` junto das entregas: o que foi conferido por entrega e a lacuna declarada do que nao e automatizavel (ex.: colar o DAX no Power BI Desktop, leitura de negocio, desenho final na tela do celular), com o motivo. Lacuna nunca e fingida como conferencia.

## Organizacao de uma execucao sintetica

Os exemplos de teste ficam em `testes_sinteticos/<projeto>/`, espelhando as camadas e os artefatos do projeto real. Para SQL, uma simulacao em SQLite pode testar regras e agregacoes locais, mas nao substitui uma execucao integral em PostgreSQL nem prova suporte a outro banco. Essa limitacao precisa constar junto aos resultados.


## Visualização web (ECharts, D3, deck.gl)

Biblioteca de visualização web só entra quando o dado do projeto pede
(ECharts com gráfico, D3 com fluxo, deck.gl com latitude/longitude),
pode ser desligada por projeto em `visualizacao_web:` e a ausência é
declarada com motivo no manifesto e no painel. HTML carregando
biblioteca inativa, ou ativa sem script, reprova na trava do painel.
Detalhe: `docs/visualizacao_web.md`.

## Paridade 7+1 e inventário permanente executável (2026-12-22)

Todas as esteiras (arquivos/planilhas, fontes e SQL) entregam o mesmo
conjunto rastreável: 7 Excel base (`_dados`, `_qualidade`, `_modelo`,
`_relatorio_completo`, `_relatorio_erros`,
`_governanca_rastreabilidade`, `_devolucao_erros`) + 1 condicional
declarado (`_relatorios`, só com relatório de negócio declarado;
ausência nomeada no checklist). Não publicou: 3 Excel de controle
(`_qualidade`, `_relatorio_erros`, `_governanca_rastreabilidade`) em
qualquer esteira. Contrato executável em
`motor_lake/contrato_entregas.py`; arquivo faltando sem ausência
declarada reprova a publicação nomeando o arquivo.

O inventário permanente de 80 funcionalidades virou trava no motor:
cada projeto registra os 80 itens como entra (com evidência), não se
aplica (com motivo) ou bloqueado (com motivo), gravado em
`<projeto>_inventario_80.json` e na aba `checklist_inventario_80` do
`_qualidade.xlsx`. Item sem registro reprova nomeando o item.

Limites nomeados que continuam: snowflake dimensão→dimensão na
esteira de arquivos é reprovado nomeado (fontes/SQL publicam o
snowflake declarado); distintos oficial exige coluna original
publicada; Databricks/Mongo têm conector implementado com homologação
em servidor real pendente; MapLibre, Three.js, Vega-Lite/Deneb, GSAP,
Leaflet e Observable Plot estão provadas em vitrine/PRUMO e ainda fora
do painel deste motor (ECharts, D3 e deck.gl vendorizadas) — no
inventário entram como bloqueado nomeado, nunca como "entra" fingido.
O PRUMO é só gestão/leitura; quem gera e trava é este motor.


## Raiz de entregas fora do repositório

Resultado de execução mora fora do repositório, na raiz `ENTREGAS_DIR`
do `.env` local (pasta irmã do repo no notebook). O motor cria
`[cliente/]projeto/AAAA-MM-DD_versao-legivel/` com `relatorio/`,
`painel/`, `excel/`, `modelo/`, `evidencias/` e `dados/`, mais
`manifesto.json`/`MANIFESTO.md` com hash e tamanho de cada arquivo.
Destino dentro do repositório reprova nomeado. Guia curto e PowerShell:
[entregas_fora_do_repositorio.md](entregas_fora_do_repositorio.md).
