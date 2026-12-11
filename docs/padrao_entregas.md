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

## Organizacao de uma execucao sintetica

Os exemplos de teste ficam em `testes_sinteticos/<projeto>/`, espelhando as camadas e os artefatos do projeto real. Para SQL, uma simulacao em SQLite pode testar regras e agregacoes locais, mas nao substitui uma execucao integral em PostgreSQL nem prova suporte a outro banco. Essa limitacao precisa constar junto aos resultados.
