"""
ONDE MORA O DATA LAKE

Por padrão, na pasta 'datalake' dentro do projeto (como sempre foi).

Para separar DADOS de CÓDIGO (recomendado no dia a dia), ponha no .env:

    DATALAKE_PASTA=C:\\Users\\voce\\DadosPlataforma\\datalake

Assim a pasta do projeto guarda só o que vai para o Git (código, regras, documentação),
e todas as planilhas, Excel, Parquet e painéis ficam na outra pasta. Fora do OneDrive,
de preferência: a sincronização trava arquivos no meio da esteira.

Caminho relativo (ex.: DATALAKE_PASTA=../dados_lake) é relativo à pasta do projeto.
"""

import os
import time
from pathlib import Path

RAIZ_PROJETO = Path(__file__).resolve().parents[1]


def raiz_do_lake():
    valor = os.getenv("DATALAKE_PASTA", "")
    if not valor:
        try:
            # lê SÓ esta variável do .env, sem carregar as outras no programa (senha fica onde está)
            from dotenv import dotenv_values
            valor = dotenv_values(RAIZ_PROJETO / ".env").get("DATALAKE_PASTA") or ""
        except ImportError:      # sem python-dotenv: vale só a variável de ambiente
            pass
    valor = valor.strip().strip('"')
    if not valor:
        return Path("datalake")
    pasta = Path(os.path.expanduser(valor))
    return pasta if pasta.is_absolute() else (RAIZ_PROJETO / pasta).resolve()


# =========================================================================
# AS PASTAS DO LAKE, NA ORDEM DA ESTEIRA
#
#   datalake/
#     1_bronze/      você solta as planilhas aqui (o lake leva cada uma para a pasta do projeto)
#     2_silver/      dado limpo, um projeto por pasta
#     3_gold/        star schema, Excel e relatórios
#     4_painel/      os painéis web (python lake.py servir)
#     5_controle/    o diário de bordo: toda rodada de todo projeto, publicada ou não
#     6_arquivados/  projetos guardados em .zip (python lake.py arquivar)
#
# O número na frente só serve para o VS Code e o Explorador mostrarem na ordem da esteira.
# Um nome mora AQUI e em mais nenhum lugar: para mudar, mude só esta lista.
# =========================================================================

BRONZE, SILVER, GOLD, PAINEL, CONTROLE, ARQUIVADOS = (
    "1_bronze", "2_silver", "3_gold", "4_painel", "5_controle", "6_arquivados")
CAMADAS = (BRONZE, SILVER, GOLD)
NOMES_ANTIGOS = {"bronze": BRONZE, "silver": SILVER, "gold": GOLD, "painel": PAINEL,
                 "_controle": CONTROLE, "_arquivo": ARQUIVADOS}


def migrar_pastas_antigas(raiz):
    """
    Lake criado antes da numeração (bronze, silver, gold...): renomeia cada pasta para o nome novo.
    Só renomeia (nada é copiado nem apagado com conteúdo). Roda sozinho no começo de todo comando;
    depois da 1ª vez, não acha mais nada para fazer. Devolve as mensagens do que fez.

    Se o Windows não deixar renomear (Excel, Power BI ou o Explorador/VS Code usando a pasta), a
    mensagem começa com [ERRO] e PARA ali: seguir com metade do lake no nome novo e metade no velho
    espalharia a mesma camada em duas pastas.
    """
    raiz, mensagens = Path(raiz), []
    if not raiz.exists():
        return mensagens
    for antigo, novo in NOMES_ANTIGOS.items():
        velha, nova = raiz / antigo, raiz / novo
        if not velha.is_dir():
            continue
        if not nova.exists():
            for tentativa in range(6):        # OneDrive/antivírus/VS Code seguram a pasta por instantes
                try:
                    velha.rename(nova)
                    break
                except OSError as erro:
                    if tentativa == 5:
                        mensagens.append(
                            f"[ERRO] não consegui renomear a pasta '{antigo}' para '{novo}' em {raiz} ({erro}). "
                            "Algum programa está usando um arquivo dela (Excel, Power BI, o Explorador de "
                            "Arquivos ou o VS Code com a pasta aberta). Feche e rode de novo: nada foi perdido.")
                        return mensagens
                    time.sleep(0.5)
            mensagens.append(f"pasta '{antigo}' agora se chama '{novo}'")
        elif not any(velha.iterdir()):
            try:
                velha.rmdir()                  # vazia: só sai do caminho
            except OSError:
                pass                           # presa por outro programa: tenta de novo na próxima vez
        else:
            mensagens.append(f"[AVISO] existem '{antigo}' e '{novo}' ao mesmo tempo, as duas com arquivos. "
                             f"Nada foi mexido: passe o conteúdo de '{antigo}' para '{novo}' à mão e apague '{antigo}'.")
    return mensagens
