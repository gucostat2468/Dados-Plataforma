"""
ONDE MORA O DATA LAKE

Por padrão, na pasta 'datalake' dentro do projeto (como sempre foi).

Para separar DADOS de CÓDIGO (recomendado no dia a dia), ponha no .env:

    DATALAKE_PASTA=C:\\Users\\voce\\DadosPlataforma\\datalake

Assim a pasta do projeto guarda só o que vai para o Git (código, regras, documentação),
e todas as planilhas, Excel, Parquet e painéis ficam na outra pasta. Fora do OneDrive,
de preferência: a sincronização trava arquivos no meio da esteira.

Caminho relativo (ex.: DATALAKE_PASTA=../dados_lake) é relativo à pasta do projeto.

Nuvem NÃO vai aqui: ``DATALAKE_PASTA=s3://bucket/lake`` viraria uma pasta
local chamada ``s3:/bucket/lake`` em silêncio. Para espelhar o publicado
em S3/ADLS, declare ``DATALAKE_NUVEM=s3://bucket/lake`` no .env
(motor_lake/nuvem.py); o lake continua local e cada publicação sobe como
versão nova com manifesto.
"""

import os
import shutil
import time
import uuid
from pathlib import Path


def _nome_temporario(caminho: Path) -> Path:
    # nome de arquivo longo + sufixo do temporário estourava o limite de
    # 255 bytes do componente: encurta mantendo o começo reconhecível
    nome = caminho.name
    if len(nome.encode("utf-8")) > 200:
        nome = nome.encode("utf-8")[:180].decode("utf-8", "ignore")
    return caminho.with_name(f".{nome}.{uuid.uuid4().hex[:8]}.tmp")


def _trocar_com_paciencia(temporario: Path, destino: Path) -> None:
    """os.replace com retry curto: OneDrive/antivírus/rede seguram o
    arquivo por instantes (placeholder sincronizando, arquivo travado);
    falhar na primeira tentativa derrubava a rodada à toa."""
    for tentativa in range(6):
        try:
            os.replace(temporario, destino)
            return
        except PermissionError:
            if tentativa == 5:
                raise
            time.sleep(0.5)


def escrever_texto_atomico(caminho, texto, encoding="utf-8"):
    """Escreve via temporário + troca: quem lê ao mesmo tempo (painel
    servido, outra rodada gerando o índice) vê o arquivo velho inteiro ou
    o novo inteiro, nunca um truncado no meio."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = _nome_temporario(caminho)
    try:
        temporario.write_text(texto, encoding=encoding)
        _trocar_com_paciencia(temporario, caminho)
    finally:
        temporario.unlink(missing_ok=True)


def copiar_atomico(origem, destino):
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = _nome_temporario(destino)
    try:
        shutil.copy2(origem, temporario)
        _trocar_com_paciencia(temporario, destino)
    finally:
        temporario.unlink(missing_ok=True)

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
    valor = valor.strip().strip('"').strip("'")
    if not valor:
        return Path("datalake")
    if "://" in valor:
        raise ValueError(
            f"DATALAKE_PASTA={valor!r} é endereço de nuvem/rede, não pasta: "
            "como caminho local ele viraria uma pasta chamada assim no "
            "disco, em silêncio. O lake fica numa pasta (local ou montada, "
            "ex.: unidade de rede/OneDrive); para espelhar o publicado em "
            "S3/ADLS declare DATALAKE_NUVEM=s3://bucket/lake no .env")
    # %USERPROFILE%\dados (Windows) e $HOME/dados expandem como no
    # terminal; sem isto virava pasta literal chamada '%USERPROFILE%...'
    pasta = Path(os.path.expandvars(os.path.expanduser(valor)))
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
                    if not velha.exists() and nova.exists():
                        break  # outra rodada simultânea já migrou: sucesso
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
            # As duas com conteúdo (ex.: a trava criou 5_controle antes da
            # migração e o diário antigo ficou em _controle): move o que
            # não colide, para o histórico não sumir em silêncio; o que
            # colide fica e vira aviso nomeando o arquivo.
            restantes = _mesclar_sem_colisao(velha, nova)
            if restantes:
                mensagens.append(
                    f"[AVISO] existem '{antigo}' e '{novo}' ao mesmo tempo. "
                    f"Movi o que não colidia; ficaram em '{antigo}': "
                    f"{', '.join(restantes[:5])}. Confira à mão — arquivo que "
                    f"fica na pasta antiga NÃO entra na rodada.")
            else:
                mensagens.append(f"conteúdo de '{antigo}' movido para '{novo}'")
                try:
                    velha.rmdir()
                except OSError:
                    pass
    return mensagens


def _mesclar_sem_colisao(velha: Path, nova: Path, prefixo="") -> list[str]:
    """Move velha->nova recursivamente sem sobrescrever nada; devolve os
    caminhos relativos que colidiram e ficaram na pasta antiga."""
    restantes = []
    for item in sorted(velha.iterdir()):
        destino = nova / item.name
        relativo = f"{prefixo}{item.name}"
        if item.is_dir() and not item.is_symlink() and destino.is_dir():
            restantes += _mesclar_sem_colisao(item, destino, relativo + "/")
            try:
                item.rmdir()
            except OSError:
                pass
        elif not destino.exists():
            try:
                item.rename(destino)
            except OSError:
                restantes.append(relativo)
        else:
            restantes.append(relativo)
    return restantes
